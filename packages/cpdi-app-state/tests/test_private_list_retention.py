"""Private-list removal operates only on isolated P05 fixtures."""

import shutil
import sqlite3
from datetime import UTC, datetime, timedelta

import pytest
from test_app_state import MIGRATIONS, NOW, initialized_state, make_state, read
from test_interactive_screening_migration import retained_snapshot
from test_private_lists import (
    NIT,
    api_client,
    case_with_list_policy,
    create_list,
    edit,
    entries,
    mutation,
    run_lists,
)

from cpdi_app_state.private_list_retention import TOMBSTONE
from cpdi_contracts import Conflict, Forbidden, NotFound, canonical_json_hash
from cpdi_contracts.lifecycle import HoldCommand
from cpdi_contracts.private_list_retention import PurgePrivateList
from cpdi_contracts.private_lists import ChangePrivateList


def retire(state, head):
    context = mutation(key="retire")
    with state.write(context) as session:
        return session.private_lists.change(
            head.list_id,
            ChangePrivateList(
                expected_revision=head.revision, action="retire", reason="Retención de prueba"
            ),
            context,
        ).list


def fixture(state):
    head = create_list(state, retain_until=NOW.date().isoformat())
    saved = edit(
        state,
        head,
        "add",
        primary_name="Empresa Sintética Eliminable",
        identifier=NIT,
        aliases=["Alias Aislado Eliminable"],
        private_note="PRIVATE-PURGE-ISOLATED-918cd341-DO-NOT-RETAIN",
    )
    first = entries(state, saved.list).items[0]
    second = edit(
        state,
        saved.list,
        "edit",
        entry_id=first.entry_id,
        primary_name="Empresa Sintética Eliminable",
        identifier=NIT,
        private_note="PRIVATE-PURGE-ISOLATED-OTHER-c816f3aa",
    )
    return second.list, first


def plan(state, head, context=None):
    context = context or read()
    with state.read(context) as session:
        return session.private_list_retention.plan(head.list_id, context)


def command(value):
    return PurgePrivateList(
        expected_revision=value.list_revision,
        confirm_list_id=value.list_id,
        plan_sha256=value.sha256,
        entry_content_only_acknowledged=True,
    )


def purge(state, head, body, context=None):
    context = context or mutation(key="purge")
    with state.write(context) as session:
        return session.private_list_retention.purge(head.list_id, body, context)


def expired(state, head):
    head = retire(state, head)
    state._clock.value = NOW + timedelta(days=1)
    return head


def test_exact_removal_restart_replay_and_minimal_receipt(tmp_path):
    state = initialized_state(tmp_path)
    head, first = fixture(state)
    head = expired(state, head)
    value = plan(state, head)
    assert value.eligible and value.entry_revisions == 2 and value.match_keys == 5
    body = command(value)
    with state._database.connection() as db:
        before = [
            tuple(row)
            for row in db.execute(
                "SELECT tenant_id,list_id,entry_id,revision,list_version,status,key_sha256,sha256 "
                "FROM private_list_entry_revision ORDER BY revision"
            )
        ]
    receipt = purge(state, head, body)
    assert receipt.entry_payloads_removed == 2 and receipt.match_keys_removed == 5
    assert receipt.wal_scrub_verified is receipt.backups_erased is False
    assert receipt.governance_and_case_evidence_retained is True
    assert purge(state, head, body) == receipt
    reopened = make_state(tmp_path)
    reopened._clock.value = NOW + timedelta(days=2)
    assert purge(reopened, head, body) == receipt
    with reopened.read(read()) as session:
        assert session.private_list_retention.receipt(head.list_id, read()) == receipt
        digest = canonical_json_hash(
            {"action": f"purge:{head.list_id}", "body": body.model_dump(mode="json")}
        )
        assert (
            session.private_list_retention.operation(
                mutation(key="purge").idempotency_key, digest, read()
            )
            == receipt
        )
        assert session.private_lists.get(head.list_id, read()).sha256 == head.sha256
        assert session.audit.verify_chain("tenant-a").status == "pass"
    with pytest.raises(Forbidden, match="removed"):
        entries(reopened, head, version=1)
    assert plan(reopened, head).blockers == ["ALREADY_PURGED"]
    with reopened._database.connection() as db:
        after = [
            tuple(row)
            for row in db.execute(
                "SELECT tenant_id,list_id,entry_id,revision,list_version,status,key_sha256,sha256 "
                "FROM private_list_entry_revision ORDER BY revision"
            )
        ]
        assert after == before and after[0][-1] == first.sha256
        assert {
            row[0] for row in db.execute("SELECT payload_json FROM private_list_entry_revision")
        } == {TOMBSTONE}
        assert db.execute("SELECT count(*) FROM private_list_match_key").fetchone()[0] == 0
        assert db.execute("PRAGMA foreign_key_check").fetchall() == []
        retained = " ".join(
            row[0] for row in db.execute("SELECT payload_json FROM private_list_purge")
        )
        retained += " ".join(
            row[0] for row in db.execute("SELECT payload_json FROM audit_audit_event")
        )
        assert "PRIVATE-PURGE-ISOLATED" not in retained and NIT not in retained
        assert tuple(db.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()) == (0, 0, 0)
    # Proof covers this scratch main file only, not backups or physical media.
    raw = (tmp_path / "app.sqlite").read_bytes()
    assert b"PRIVATE-PURGE-ISOLATED" not in raw
    assert b"Alias Aislado Eliminable" not in raw


def test_retirement_and_inclusive_deadline_are_both_required(tmp_path):
    state = initialized_state(tmp_path)
    head, _ = fixture(state)
    assert plan(state, head).blockers == ["LIST_NOT_RETIRED", "RETENTION_NOT_DUE"]
    head = retire(state, head)
    value = plan(state, head)
    assert value.blockers == ["RETENTION_NOT_DUE"]
    with pytest.raises(Conflict, match="blockers"):
        purge(state, head, command(value))
    state._clock.value = datetime(2026, 8, 28, tzinfo=UTC)
    with pytest.raises(Conflict, match="plan changed"):
        purge(state, head, command(value))
    assert plan(state, head).eligible


def test_historical_case_hold_blocks_and_retained_case_evidence_is_unchanged(tmp_path):
    state = initialized_state(tmp_path)
    head, _ = fixture(state)
    work = run_lists(state, case_with_list_policy(state, head), "screen")
    head = expired(state, head)
    before = plan(state, head)
    assert before.linked_cases == 1 and before.case_uses == 1
    context = mutation(key="hold")
    with state.write(context) as session:
        held = session.lifecycle.hold(
            work.case_id, HoldCommand(expected_version=0, reason="Preservación de prueba"), context
        )
    assert plan(state, head).blockers == ["ACTIVE_CASE_HOLD"]
    with pytest.raises(Conflict, match="plan changed"):
        purge(state, head, command(before))
    context = mutation(key="release-hold")
    with state.write(context) as session:
        session.lifecycle.hold(
            work.case_id,
            HoldCommand(
                expected_version=held.version,
                reason="Preservación finalizada de prueba",
            ),
            context,
            release_id=held.holds[0].hold_id,
        )
    purge(state, head, command(plan(state, head)))
    with state.read(read()) as session:
        retained = session.workflows.get(work.case_id, read(), revision=work.revision)
        assert retained.sha256 == work.sha256 and retained.evidence == work.evidence
        assert (
            session.private_lists.use_states("tenant-a", work.content, work.evidence)[0].state
            == "list_retired"
        )


def test_tenant_current_permission_and_actor_key_binding(tmp_path):
    state = initialized_state(tmp_path)
    head, _ = fixture(state)
    reviewer = api_client(state, "reviewer", "reviewer")
    head = expired(state, head)
    with pytest.raises(Forbidden):
        plan(state, head, read(principal=reviewer))
    with pytest.raises(NotFound):
        plan(state, head, read(principal="admin-b", tenant="tenant-b"))
    body = command(plan(state, head))
    purge(state, head, body)
    with pytest.raises(Conflict, match="differs"):
        purge(state, head, body.model_copy(update={"plan_sha256": "b" * 64}))
    with state._database.connection() as db:
        db.execute(
            "UPDATE identity_principal SET permissions_json='[]' WHERE principal_id='admin-a'"
        )
    with pytest.raises(Forbidden):
        purge(state, head, body)


def test_failure_rolls_back_receipt_content_keys_and_audit(tmp_path, monkeypatch):
    from cpdi_app_state.state import ApplicationRepositories

    state = initialized_state(tmp_path)
    head, _ = fixture(state)
    head = expired(state, head)
    value = plan(state, head)
    before = retained_snapshot(state)

    def fail(*_):
        raise RuntimeError("isolated audit failure")

    with monkeypatch.context() as patch:
        patch.setattr(ApplicationRepositories, "append_audit", fail)
        with pytest.raises(RuntimeError, match="isolated audit"):
            purge(state, head, command(value))
    assert retained_snapshot(state) == before
    assert purge(state, head, command(value)).entry_payloads_removed == 2


def test_inventory_limit_and_changed_entry_bytes_refuse_confirmation(tmp_path, monkeypatch):
    import cpdi_app_state.private_list_retention as retention

    state = initialized_state(tmp_path)
    head, _ = fixture(state)
    head = expired(state, head)
    value = plan(state, head)
    with monkeypatch.context() as patch:
        patch.setattr(retention, "MAX_PURGE_BYTES", 10)
        oversized = plan(state, head)
        assert oversized.blockers == ["INVENTORY_LIMIT"]
        assert oversized.inventory_sha256 is None
        with pytest.raises(Conflict, match="blockers"):
            purge(state, head, command(oversized))
    with state._database.connection() as db:
        db.execute("DROP TRIGGER private_list_entry_no_update")
        db.execute("UPDATE private_list_entry_revision SET payload_json=payload_json || ' '")
    with pytest.raises(Conflict, match="plan changed"):
        purge(state, head, command(value))


def test_ordinary_immutability_and_purged_content_cannot_return(tmp_path):
    state = initialized_state(tmp_path)
    head, _ = fixture(state)
    head = expired(state, head)
    with state._database.connection() as db:
        row = tuple(db.execute("SELECT * FROM private_list_entry_revision LIMIT 1").fetchone())
        key = tuple(db.execute("SELECT * FROM private_list_match_key LIMIT 1").fetchone())
        with pytest.raises(sqlite3.IntegrityError):
            db.execute("UPDATE private_list_entry_revision SET payload_json=?", (TOMBSTONE,))
        with pytest.raises(sqlite3.IntegrityError):
            db.execute("DELETE FROM private_list_match_key")
    purge(state, head, command(plan(state, head)))
    with state._database.connection() as db:
        for sql, args in (
            ("UPDATE private_list_entry_revision SET payload_json=?", (row[-1],)),
            ("UPDATE private_list_entry_revision SET sha256=?", ("b" * 64,)),
            ("DELETE FROM private_list_entry_revision", ()),
            ("INSERT INTO private_list_entry_revision VALUES(?,?,?,?,?,?,?,?,?)", row),
            ("INSERT INTO private_list_match_key VALUES(?,?,?,?,?,?)", key),
            ("UPDATE private_list_purge SET sha256=sha256", ()),
            ("DELETE FROM private_list_purge", ()),
        ):
            with pytest.raises(sqlite3.IntegrityError):
                db.execute(sql, args)


def test_populated_migration_preserves_every_existing_row(tmp_path):
    legacy = tmp_path / "legacy"
    legacy.mkdir()
    for path in MIGRATIONS.glob("p05_*.sql"):
        if path.name.split("__", 1)[0] <= "p05_0035":
            shutil.copy2(path, legacy / path.name)
    state = make_state(tmp_path, migrations_dir=legacy)
    state.initialize()
    state.bootstrap_tenant("tenant-a", "admin-a")
    head = create_list(state)
    head = edit(state, head, "legacy-entry", primary_name="Empresa Histórica").list
    before = retained_snapshot(state)
    path = MIGRATIONS / "p05_0036__private_list_entry_retention.sql"
    shutil.copy2(path, legacy / path.name)
    assert [item.migration_id for item in state.initialize().applied] == ["p05_0036"]
    after = retained_snapshot(state)
    for table, rows in before.items():
        if table != "schema_migration":
            assert after[table] == rows, table
    assert entries(state, head).items[0].content.primary_name == "Empresa Histórica"
    assert state.integrity_check().status == "pass"
    assert state.initialize().applied == []
