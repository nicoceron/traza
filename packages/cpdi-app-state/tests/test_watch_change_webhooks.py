"""Meaningful watch events retain exact immutable history in the existing outbox."""

# ruff: noqa: S608 -- static fixture/schema table identifiers only.
import hashlib
import json
import sqlite3
from datetime import timedelta

import pytest
from test_app_state import initialized_state, make_state, mutation, read
from test_change_inbox import command
from test_repeated_work import create_watch, result, watch_run, work
from test_webhooks import claim, complete, due, scheduler

from cpdi_contracts import Conflict, ContractViolation, canonical_json_hash
from cpdi_contracts.lifecycle import LifecycleCommand
from cpdi_contracts.webhooks import CreateWebhook, HookOutcome


def subscribe(state, case, *, event_type="watch.change.detected", key="change-hook"):
    ctx = mutation(key=key)
    body = CreateWebhook(
        case_id=case.case_id,
        endpoint_key="receiver",
        title="Isolated receiver",
        acknowledged=True,
        event_type=event_type,
    )
    with state.write(ctx) as session:
        value = session.webhooks.create(
            body, "https://receiver.example.com/events", "sealed-fixture", ctx
        )
    return value, body


@pytest.fixture
def setup(tmp_path):
    state = initialized_state(tmp_path)
    state.register_internal_service("dagster-callback")
    case = work(state)
    subscription, _ = subscribe(state, case)
    watch = create_watch(state, case)
    watch = watch_run(state, watch, result(state, case))
    return state, case, watch, subscription


def advance(state, case, watch, value="b", **kwargs):
    state._clock.value += timedelta(hours=1, seconds=1)
    return watch_run(
        state,
        watch,
        result(state, case, records={"native-a": canonical_json_hash(value)}, **kwargs),
    )


def deliveries(state, change_id=None, ctx=None, **kwargs):
    ctx = ctx or read()
    with state.read(ctx) as session:
        return (
            session.webhooks.change_deliveries(change_id, ctx, **kwargs)
            if change_id
            else session.webhooks.deliveries(ctx, **kwargs)
        )


def test_only_meaningful_detected_or_recurred_versions_enqueue_exact_payload(setup, tmp_path):
    state, case, watch, _ = setup
    assert deliveries(state) == []
    watch = advance(state, case, watch, "a")  # Unchanged refresh is silent.
    state._clock.value += timedelta(hours=1, seconds=1)
    watch = watch_run(state, watch, result(state, case, records={}, complete=False))
    assert deliveries(state) == []
    watch = advance(state, case, watch)
    original = deliveries(state)[0]
    assert original.event_type == "watch.change.detected"
    change_id = original.change.change_id
    with state.read(read()) as session:
        change = session.repeated_work.change(change_id, read())
        retained = session.repeated_work.change_revision(change_id, 1, read())
    assert original.change.change_sha256 == canonical_json_hash(change)
    assert original.change.history_sha256 == retained.entry.sha256
    command(state, change)
    assert deliveries(state) == [original]  # Review itself is not a detected event.
    watch = advance(state, case, watch, "a")
    watch = advance(state, case, watch, "b")
    rows = deliveries(state, change_id)
    assert [value.change.version for value in rows] == [1, 3]
    assert [value.change.reason for value in rows] == ["detected", "recurred"]
    assert rows[0].event_id != rows[1].event_id
    assert deliveries(state, change_id, limit=1) == rows[:1]
    assert deliveries(state, change_id, after=rows[0].delivery_id) == rows[1:]
    reopened = make_state(tmp_path)
    reopened._clock.value = state._clock.value
    reopened.initialize()
    first = claim(reopened, due(reopened).items[0])
    payload = json.loads(first.payload)
    assert payload["data"] == original.change.model_dump(mode="json")
    assert set(payload) == {"type", "timestamp", "data"}
    assert hashlib.sha256(first.payload.encode()).hexdigest() == original.payload_sha256
    assert "native-a" not in first.payload and "Reviewed" not in first.payload
    ctx = scheduler()
    with reopened.read(ctx) as session:
        assert session.webhooks.authorize_claim(first, ctx)
    complete(reopened, first)
    reopened._clock.value += timedelta(seconds=61)
    retried = claim(
        reopened, next(v for v in due(reopened).items if v.delivery_id == first.delivery_id)
    )
    assert retried.payload == first.payload and retried.event_id == first.event_id
    with reopened.write(ctx) as session:
        with pytest.raises(Conflict):
            session.webhooks.complete(
                first,
                HookOutcome(accepted=True, retryable=False),
                ctx,
            )


def test_legacy_create_hash_and_default_replay_unchanged(setup):
    state, case, _, _ = setup
    sub, body = subscribe(state, case, event_type="case.revision.changed", key="legacy-create")
    with state._database.connection() as db:
        saved = db.execute(
            "SELECT request_hash FROM webhook_operation WHERE key_hash=?",
            (canonical_json_hash("legacy-create"),),
        ).fetchone()[0]
    assert saved == canonical_json_hash(
        ["create", body.model_dump(mode="json", exclude={"event_type"})]
    )
    ctx = mutation(key="legacy-create")
    with state.write(ctx) as session:
        with pytest.raises(Conflict, match="Secret already issued"):
            session.webhooks.create(
                body, "https://receiver.example.com/events", "sealed-fixture", ctx
            )
        assert (
            session.webhooks.operation("legacy-create", ctx)["subscription_id"]
            == sub.subscription_id
        )
    body.event_type = "watch.change.detected"
    with state.write(ctx) as session:
        with pytest.raises(Conflict, match="key conflicts"):
            session.webhooks.create(
                body, "https://receiver.example.com/events", "sealed-fixture", ctx
            )


@pytest.mark.parametrize("target", ["webhook_change_binding", "audit_audit_event"])
def test_failed_outbox_binding_or_audit_rolls_back_history_usage_and_watch(setup, target):
    state, case, watch, _ = setup
    state._clock.value += timedelta(hours=1, seconds=1)
    ctx = mutation(key="run-watch-0001")
    with state.write(ctx) as session:
        lease = session.repeated_work.claim_watch(watch.watch_id, ctx)
    with state._database.connection() as db:
        names = [
            "repeat_change",
            "repeat_change_revision",
            "repeat_usage",
            "webhook_delivery",
            "webhook_change_binding",
            "audit_audit_event",
        ]
        before = {
            name: [tuple(row) for row in db.execute(f"SELECT * FROM {name}")] for name in names
        }
        db.execute(
            f"CREATE TRIGGER fail_watch_event BEFORE INSERT ON {target} "
            "BEGIN SELECT RAISE(ABORT,'injected webhook failure'); END"
        )
    with state.write(ctx) as session:
        with pytest.raises(sqlite3.IntegrityError, match="injected webhook failure"):
            session.repeated_work.complete_watch(
                lease,
                result(state, case, records={"native-a": canonical_json_hash("b")}),
                None,
                ctx,
            )
    with state._database.connection() as db:
        assert before == {
            name: [tuple(row) for row in db.execute(f"SELECT * FROM {name}")] for name in names
        }
        db.execute("DROP TRIGGER fail_watch_event")
    with state.write(ctx) as session:
        session.repeated_work.complete_watch(
            lease, result(state, case, records={"native-a": canonical_json_hash("b")}), None, ctx
        )
    assert len(deliveries(state)) == 1


@pytest.mark.parametrize("corruption", ["history", "binding", "payload", "digest", "event_id"])
def test_exact_retained_change_integrity_fails_closed_at_read_and_presend(setup, corruption):
    state, case, watch, _ = setup
    advance(state, case, watch)
    current = deliveries(state)[0]
    value = claim(state, due(state).items[0])
    with state._database.connection() as db:
        if corruption == "history":
            db.execute("DROP TRIGGER repeat_change_revision_immutable_update")
            db.execute("UPDATE repeat_change_revision SET sha256=?", ("0" * 64,))
        elif corruption == "binding":
            db.execute("DROP TRIGGER webhook_change_binding_immutable_delete")
            db.execute("DELETE FROM webhook_change_binding")
        elif corruption == "payload":
            body = json.loads(value.payload)
            body["timestamp"] = "2020-01-01T00:00:00Z"
            changed = json.dumps(body)
            db.execute(
                "UPDATE webhook_delivery SET payload=?,payload_sha256=?",
                (changed, hashlib.sha256(changed.encode()).hexdigest()),
            )
        elif corruption == "digest":
            db.execute("UPDATE webhook_delivery SET payload_sha256=?", ("0" * 64,))
        else:
            db.execute("UPDATE webhook_delivery SET event_id='other'")
    ctx = scheduler()
    with state.read(ctx) as session, pytest.raises(ContractViolation):
        session.webhooks.authorize_claim(value, ctx)
    with state.read(read()) as session, pytest.raises(ContractViolation):
        session.webhooks.delivery(current.delivery_id, read())


@pytest.mark.parametrize("cause", ["tenant", "creator", "case", "retention"])
def test_current_authority_checks_every_page_and_attempt(setup, cause):
    state, case, watch, _ = setup
    advance(state, case, watch)
    current = deliveries(state)[0]
    value = claim(state, due(state).items[0])
    ctx = read()
    if cause == "tenant":
        ctx = read("tenant-b", "admin-b")
    elif cause == "creator":
        with state._database.connection() as db:
            db.execute("UPDATE identity_principal SET active=0 WHERE principal_id='admin-a'")
    else:
        update = mutation(key="restrict-hook-case")
        with state.write(update) as session:
            session.lifecycle.update(
                case.case_id,
                LifecycleCommand(
                    expected_version=0,
                    access="restricted" if cause == "case" else "active",
                    retain_until=state._clock.value - timedelta(seconds=1)
                    if cause == "retention"
                    else None,
                    reason="No current case access allowed",
                ),
                update,
            )
    with pytest.raises(ContractViolation):
        deliveries(state, current.change.change_id, ctx, after=current.delivery_id)
    if cause != "tenant":
        ctx = scheduler()
        with state.read(ctx) as session, pytest.raises(ContractViolation):
            session.webhooks.authorize_claim(value, ctx)
        assert complete(state, value).state == "cancelled"


def test_same_transaction_backpressure_does_not_drop_meaningful_change(setup):
    state, case, watch, _ = setup
    watch = advance(state, case, watch)
    with state._database.connection() as db:
        db.execute(
            "WITH RECURSIVE n(i) AS (SELECT 1 UNION ALL SELECT i+1 FROM n WHERE i<999) "
            "INSERT INTO webhook_delivery(delivery_id,subscription_id,tenant_id,case_id,event_id,"
            "revision,payload,payload_sha256,state,next_attempt_at) "
            "SELECT 'delivery_filled_'||n.i,d.subscription_id,d.tenant_id,d.case_id,'event_'||n.i,"
            "d.revision,d.payload,d.payload_sha256,'pending',d.next_attempt_at "
            "FROM n CROSS JOIN (SELECT * FROM webhook_delivery LIMIT 1) d"
        )
        before = db.execute("SELECT count(*) FROM repeat_change_revision").fetchone()[0]
    with pytest.raises(ContractViolation) as failure:
        advance(state, case, watch, "c")
    assert failure.value.to_error_detail().code == "WEBHOOK_BACKPRESSURE"
    with state._database.connection() as db:
        assert db.execute("SELECT count(*) FROM repeat_change_revision").fetchone()[0] == before


def test_additive_migration_keeps_old_rows_and_failure_is_transactional(tmp_path):
    import shutil

    from test_app_state import MIGRATIONS
    from test_webhooks import setup as legacy_setup

    state, _, _, _ = legacy_setup(tmp_path)
    with state._database.connection() as db:
        db.execute("DROP TABLE webhook_change_binding")
        db.execute("DELETE FROM schema_migration WHERE migration_id='p05_0035'")
        tables = [
            row[0]
            for row in db.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
            )
        ]
        before = {
            name: [tuple(row) for row in db.execute(f'SELECT * FROM "{name}"')] for name in tables
        }
        indexes = [
            tuple(row)
            for row in db.execute(
                "SELECT name,sql FROM sqlite_master WHERE type IN ('index','trigger') ORDER BY name"
            )
        ]
    directory = tmp_path / "copied-migrations"
    shutil.copytree(MIGRATIONS, directory)
    target = directory / "p05_0035__watch_change_webhooks.sql"
    exact = target.read_text()
    target.write_text(exact + "\nINSERT INTO table_that_does_not_exist VALUES(1);\n")
    failed = make_state(tmp_path, migrations_dir=directory)
    with pytest.raises(sqlite3.OperationalError, match="table_that_does_not_exist"):
        failed.initialize()
    with state._database.connection() as db:
        assert (
            db.execute(
                "SELECT name FROM sqlite_master WHERE name='webhook_change_binding'"
            ).fetchone()
            is None
        )
    target.write_text(exact)
    assert [item.migration_id for item in failed.initialize().applied] == ["p05_0035"]
    with state._database.connection() as db:
        for name in tables:
            actual = [
                tuple(row)
                for row in db.execute(
                    f'SELECT * FROM "{name}"'
                    + (" WHERE migration_id!='p05_0035'" if name == "schema_migration" else "")
                )
            ]
            assert actual == before[name]
        current = [
            tuple(row)
            for row in db.execute(
                "SELECT name,sql FROM sqlite_master WHERE type IN ('index','trigger') ORDER BY name"
            )
        ]
        assert all(value in current for value in indexes)
        assert db.execute("PRAGMA foreign_key_check").fetchall() == []
        with pytest.raises(sqlite3.IntegrityError):
            db.execute("INSERT INTO webhook_change_binding VALUES('missing','tenant-a','absent',1)")


def test_binding_is_immutable_and_no_subscription_backfill(setup):
    state, case, watch, _ = setup
    advance(state, case, watch)
    before = deliveries(state)
    subscribe(state, case, key="second-hook")
    assert deliveries(state) == before
    with state._database.connection() as db:
        for command in [
            "UPDATE webhook_change_binding SET version=version",
            "DELETE FROM webhook_change_binding",
        ]:
            with pytest.raises(sqlite3.IntegrityError, match="WEBHOOK_CHANGE_BINDING_IMMUTABLE"):
                db.execute(command)


def test_composed_private_refresh_rolls_back_work_usage_change_and_outbox_on_binding_failure(
    tmp_path,
):
    from test_private_lists import edit
    from test_repeat_refresh_atomic import (
        advance as refresh_advance,
        claim as refresh_claim,
        complete as refresh_complete,
        retained,
        setup as refresh_setup,
    )

    state, head, case, _watch = fixture = refresh_setup.__wrapped__(tmp_path)
    subscribe(state, case)
    first, ctx = refresh_claim(fixture)
    refresh_complete(state, first, ctx)
    saved, used = retained(state, case)
    candidate = next(e for e in saved.evidence if e.kind == "private_list").payload["candidates"][0]
    edit(state, head, "withdraw-for-watch", remove=candidate["entry_id"])
    second, ctx = refresh_advance(fixture)
    with state._database.connection() as db:
        db.execute(
            "CREATE TRIGGER fail_composed_binding BEFORE INSERT ON webhook_change_binding "
            "BEGIN SELECT RAISE(ABORT,'composed binding failure'); END"
        )
    with pytest.raises(sqlite3.IntegrityError, match="composed binding failure"):
        refresh_complete(state, second, ctx)
    after, usage = retained(state, case)
    assert after == saved and usage.totals == used.totals
    with state._database.connection() as db:
        for name in [
            "repeat_change",
            "repeat_change_revision",
            "webhook_delivery",
            "webhook_change_binding",
        ]:
            assert db.execute(f"SELECT COUNT(*) FROM {name}").fetchone()[0] == 0
        db.execute("DROP TRIGGER fail_composed_binding")
    refresh_complete(state, second, ctx)
    after, usage = retained(state, case)
    assert after.revision == saved.revision + 1 and usage.totals.units == used.totals.units + 1
    delivery = deliveries(state)[0]
    assert delivery.change.after_revision == after.revision
    assert delivery.change.before_revision == saved.revision
