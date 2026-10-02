"""Real immutable history, snapshot pagination and current authorization."""

# ruff: noqa: S608 -- isolated fixture table names only.
import sqlite3
from datetime import timedelta

import pytest
from test_app_state import initialized_state, make_state, mutation, read
from test_repeated_work import create_watch, result, watch_run, work

from cpdi_contracts import (
    Conflict,
    ContractViolation,
    Forbidden,
    NotFound,
    Unauthorized,
    canonical_json_hash,
)
from cpdi_contracts.lifecycle import LifecycleCommand
from cpdi_contracts.repeated_work import ChangeCommand


@pytest.fixture
def inbox(tmp_path):
    state = initialized_state(tmp_path)
    case = work(state)
    watch = create_watch(state, case)
    watch = watch_run(state, watch, result(state, case))
    state._clock.value += timedelta(hours=1, seconds=1)
    watch = watch_run(
        state, watch, result(state, case, records={"native-a": canonical_json_hash("b")})
    )
    with state.read(read()) as session:
        change = session.repeated_work.changes(read())["items"][0]
    return state, case, watch, change


def command(
    state, change, *, key="review-change", status="acknowledged", receipt="Reviewed this occurrence"
):
    ctx = mutation(key=key)
    body = ChangeCommand(
        expected_version=change.version, state=status, owner="admin-a", receipt=receipt
    )
    with state.write(ctx) as session:
        return session.repeated_work.command_change(change.change_id, body, ctx)


def history(state, change, **kwargs):
    with state.read(read()) as session:
        return session.repeated_work.change_history(change.change_id, read(), **kwargs)


def test_acknowledgement_reopen_replay_and_restart_preserve_exact_versions(inbox, tmp_path):
    state, _, _, change = inbox
    reviewed = command(state, change)
    reopened = command(
        state, reviewed, key="reopen-change", status="open", receipt="New review requested"
    )
    assert command(state, change) == reviewed  # Replay before stale expected version.
    page = history(state, change)
    assert [v.version for v in page["items"]] == [3, 2, 1]
    assert [v.receipt for v in page["items"]] == [
        "New review requested",
        "Reviewed this occurrence",
        None,
    ]
    assert page["items"][1].acknowledged_by == "admin-a"
    assert page["items"][0].acknowledged_by is None
    reopened_state = make_state(tmp_path)
    reopened_state.initialize()
    with reopened_state.read(read()) as session:
        for value in [change, reviewed, reopened]:
            retained = session.repeated_work.change_revision(value.change_id, value.version, read())
            assert retained.value == value
            assert retained.entry.change_sha256 == canonical_json_hash(value)
            assert retained.entry.sha256 == canonical_json_hash(
                retained.entry.model_dump(mode="json", exclude={"sha256"})
            )
    with pytest.raises(Conflict):
        command(state, change, key="stale-review")
    assert history(state, change) == page


def test_recurrence_retains_review_receipt_but_does_not_accept_new_occurrence(inbox):
    state, case, watch, change = inbox
    command(state, change)
    state._clock.value += timedelta(hours=1, seconds=1)
    watch = watch_run(state, watch, result(state, case))
    state._clock.value += timedelta(hours=1, seconds=1)
    watch_run(state, watch, result(state, case, records={"native-a": canonical_json_hash("b")}))
    page = history(state, change)
    assert [v.event for v in page["items"]] == ["recurred", "reviewed", "detected"]
    assert page["items"][0].receipt is None and page["items"][0].acknowledged_at is None
    assert page["items"][1].receipt == "Reviewed this occurrence"
    with state.read(read()) as session:
        assert session.repeated_work.change(change.change_id, read()).state == "open"


def test_snapshot_cursor_does_not_move_when_an_older_change_is_reviewed(inbox):
    state, case, watch, one = inbox
    for value in ["c", "d"]:
        state._clock.value += timedelta(hours=1, seconds=1)
        watch = watch_run(
            state, watch, result(state, case, records={"native-a": canonical_json_hash(value)})
        )
    with state.read(read()) as session:
        first = session.repeated_work.changes(read(), state="open", limit=1)
    reviewed = command(state, one)
    with state.read(read()) as session:
        second = session.repeated_work.changes(
            read(), state="open", limit=1, after=first["next_cursor"]
        )
        third = session.repeated_work.changes(
            read(), state="open", limit=1, after=second["next_cursor"]
        )
        assert third["items"] == [one] and third["next_cursor"] is None
        fresh = session.repeated_work.changes(read(), state="open")
        assert len(fresh["items"]) == 2
        assert session.repeated_work.changes(read(), state="acknowledged", case_id=case.case_id)[
            "items"
        ] == [reviewed]
        assert session.repeated_work.changes(read(), owner="admin-b")["items"] == []
        with pytest.raises(ContractViolation, match="cursor"):
            session.repeated_work.changes(read(), after=first["next_cursor"], state="all")
    command(state, reviewed, key="third-history", status="open")
    page = history(state, one, limit=1)
    current = page["items"][0]
    command(state, one, key="review-change")  # Old replay adds no history.
    later = history(state, one, limit=1, after=page["next_cursor"])
    assert later["items"][0].version == current.version - 1


@pytest.mark.parametrize("restriction", ["tenant", "revoked", "case"])
def test_every_history_page_and_revision_requires_current_access(inbox, restriction):
    state, case, _, change = inbox
    command(state, change)
    page = history(state, change, limit=1)
    ctx = read()
    if restriction == "tenant":
        ctx = read("tenant-b", "admin-b")
    elif restriction == "revoked":
        with state._database.connection() as db:
            db.execute("UPDATE identity_principal SET active=0 WHERE principal_id='admin-a'")
    else:
        mutation_ctx = mutation(key="restrict-change-case")
        with state.write(mutation_ctx) as session:
            session.lifecycle.update(
                case.case_id,
                LifecycleCommand(
                    access="restricted",
                    expected_version=0,
                    retain_until=None,
                    reason="Test current authorization",
                ),
                mutation_ctx,
            )
    for operation in [
        lambda session: session.repeated_work.change_history(
            change.change_id, ctx, after=page["next_cursor"]
        ),
        lambda session: session.repeated_work.change_revision(change.change_id, 1, ctx),
    ]:
        with pytest.raises((Forbidden, NotFound, Unauthorized)):
            with state.read(ctx) as session:
                operation(session)


@pytest.mark.parametrize(
    "target", ["repeat_change_revision", "audit_audit_event", "repeat_operation"]
)
def test_failed_history_audit_or_receipt_rolls_back_the_entire_review(inbox, target):
    state, _, _, change = inbox
    with state._database.connection() as db:
        counts = {
            name: db.execute(f"SELECT COUNT(*) FROM {name}").fetchone()[0]
            for name in ["repeat_change_revision", "audit_audit_event", "repeat_operation"]
        }
        db.execute(
            f"CREATE TRIGGER injected_change_failure BEFORE INSERT ON {target} "
            "BEGIN SELECT RAISE(ABORT,'injected change failure'); END"
        )
    ctx = mutation(key="injected-change-review")
    with state.write(ctx) as session:
        with pytest.raises(sqlite3.IntegrityError, match="injected change failure"):
            session.repeated_work.command_change(
                change.change_id,
                ChangeCommand(
                    expected_version=1,
                    state="acknowledged",
                    owner="admin-a",
                    receipt="Should roll back",
                ),
                ctx,
            )
        assert session.repeated_work.change(change.change_id, ctx) == change
    with state._database.connection() as db:
        assert counts == {
            name: db.execute(f"SELECT COUNT(*) FROM {name}").fetchone()[0] for name in counts
        }


def test_additive_migration_preserves_old_bytes_and_labels_only_known_baseline(inbox):
    state, _, _, change = inbox
    reviewed = command(state, change)
    with state._database.connection() as db:
        db.execute("DROP TABLE repeat_change_revision")
        db.execute("DELETE FROM schema_migration WHERE migration_id='p05_0032'")
        before = {
            name: [tuple(row) for row in db.execute(f"SELECT * FROM {name}")]
            for name in [
                "repeat_change",
                "repeat_operation",
                "repeat_usage",
                "audit_audit_event",
                "schema_migration",
            ]
        }
    applied = state.initialize()
    assert [item.migration_id for item in applied.applied] == ["p05_0032"]
    with state._database.connection() as db:
        for name, rows in before.items():
            actual = [
                tuple(row)
                for row in db.execute(
                    f"SELECT * FROM {name}"
                    + (" WHERE migration_id!='p05_0032'" if name == "schema_migration" else "")
                )
            ]
            assert actual == rows
        with pytest.raises(sqlite3.IntegrityError, match="CHANGE_HISTORY_IMMUTABLE"):
            db.execute("UPDATE repeat_change_revision SET owner='other'")
        with pytest.raises(sqlite3.IntegrityError, match="CHANGE_HISTORY_IMMUTABLE"):
            db.execute("DELETE FROM repeat_change_revision")
    entry = history(state, change)["items"]
    assert len(entry) == 1 and entry[0].event == "legacy_baseline"
    assert (
        entry[0].version == reviewed.version
        and entry[0].principal_id is None
        and entry[0].recorded_at is None
    )
    assert entry[0].receipt == reviewed.receipt
    command(state, reviewed, key="review-after-migration", status="open")
    assert len(history(state, change)["items"]) == 2


def test_history_hash_corruption_fails_closed(inbox):
    state, _, _, change = inbox
    with state._database.connection() as db:
        db.execute("DROP TRIGGER repeat_change_revision_immutable_update")
        db.execute("UPDATE repeat_change_revision SET sha256=?", ("0" * 64,))
    with pytest.raises(ContractViolation, match="hash"):
        history(state, change)
