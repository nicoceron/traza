"""Exactly-once metering, pre-run budget admission and credential quota tests."""

import shutil
import sqlite3
from datetime import timedelta

import pytest
from test_app_state import MIGRATIONS, initialized_state, make_state, mutation, read
from test_repeated_work import batch, claim, create_watch, finish, result, work

from cpdi_contracts import (
    Conflict,
    ContractViolation,
    CreateApiClientRequest,
    Forbidden,
    IntegrityFailure,
    MutationContext,
    NotFound,
)
from cpdi_contracts.service_accounts import CreateServiceAccount
from cpdi_contracts.usage import SetUsageBudget, UsageRefusal, usage_period, usage_period_bounds


@pytest.fixture
def state(tmp_path):
    return initialized_state(tmp_path)


def attempts(state, **filters):
    with state.read(read()) as session:
        return session.usage.attempts(read(), **filters).items


def set_budget(state, key, principal="admin-a", **body):
    ctx = mutation(key=key, principal=principal)
    with state.write(ctx) as session:
        return session.usage.set_budget(SetUsageBudget(**body), ctx)


def fail(state, lease, code="SOURCE_REFRESH_FAILED", key="fail-batch-0001"):
    ctx = mutation(key=key)
    with state.write(ctx) as session:
        return session.repeated_work.complete_item(lease, None, code, ctx)


def resume(state, value, key):
    ctx = mutation(key=key)
    with state.write(ctx) as session:
        current = session.repeated_work.batch(value.batch_id, ctx)
        return session.repeated_work.command_batch(value.batch_id, "resume", current.version, ctx)


def test_period_bounds_use_bogota_calendar_months():
    start, end = usage_period_bounds("2026-12")
    assert start.isoformat() == "2026-12-01T00:00:00-05:00"
    assert end.isoformat() == "2027-01-01T00:00:00-05:00"
    assert usage_period(start - timedelta(microseconds=1)) == "2026-11"


def test_failed_transport_retry_bills_one_unit_with_immutable_receipts(state, tmp_path):
    case = work(state)
    value = batch(state, [case])
    failed = fail(state, claim(state, value))
    assert failed.items[0].state == "failed"
    resume(state, failed, "resume-after-failure")
    finish(state, claim(state, value), result(state, case))
    first, second = sorted(attempts(state), key=lambda item: item.attempt_number)
    assert (first.outcome, first.units, first.source_calls) == ("failed", 0, None)
    assert first.error_code == "SOURCE_REFRESH_FAILED"
    assert (second.outcome, second.units, second.source_calls) == ("completed", 1, 1)
    assert first.logical_key == second.logical_key and second.attempt_number == 2
    with state.read(read()) as session:
        summary = session.usage.summary(read())
    assert (summary.totals.units, summary.totals.retries, summary.totals.failed) == (1, 1, 1)
    assert summary.totals.unknown_source_call_attempts == 1
    assert summary.totals.known_source_calls == 1
    assert [row.key for row in summary.by_workflow] == ["batch_refresh"]
    assert [row.key for row in summary.by_initiator] == ["member:admin-a"]
    assert summary.by_source[0].key == "test-source"
    assert summary.by_source[0].known_source_calls is None
    assert summary.pricing.configured is False
    reopened = make_state(tmp_path)
    reopened.initialize()
    with reopened.read(read()) as session:
        assert session.usage.attempts(read()).items == attempts(state)
    with sqlite3.connect(tmp_path / "app.sqlite") as db:
        with pytest.raises(sqlite3.IntegrityError):
            db.execute("UPDATE usage_attempt SET units=1")
        with pytest.raises(sqlite3.IntegrityError):
            db.execute("DELETE FROM usage_attempt")
        # The storage layer itself refuses a second billed attempt of one logical unit.
        row = db.execute("SELECT * FROM usage_attempt WHERE units=1").fetchone()
        with pytest.raises(sqlite3.IntegrityError):
            db.execute(
                "INSERT INTO usage_attempt VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (row[0], "attempt-duplicate", row[2], 99, *row[4:]),
            )


def test_partial_reuse_and_cancel_account_only_completed_units(state):
    one, two, three = work(state), work(state, "usage-case-2"), work(state, "usage-case-3")
    value = batch(state, [one, two, three])
    partial = finish(state, claim(state, value), result(state, one, complete=False))
    assert partial.state in {"queued", "partial"}
    finish(state, claim(state, value), result(state, two, shared_reuse=True))
    claim(state, value)  # third row is in flight when the batch is cancelled
    ctx = mutation(key="cancel-usage-batch")
    with state.write(ctx) as session:
        current = session.repeated_work.batch(value.batch_id, ctx)
        session.repeated_work.command_batch(value.batch_id, "cancel", current.version, ctx)
    outcomes = {item.outcome: item for item in attempts(state)}
    assert set(outcomes) == {"partial", "reused", "cancelled"}
    assert sum(item.units for item in outcomes.values()) == 0
    assert outcomes["cancelled"].source_calls is None
    assert outcomes["cancelled"].error_code == "RUN_CANCELLED"
    assert outcomes["reused"].source_calls == 0
    assert [item.outcome for item in attempts(state, outcome="unsuccessful")] == [
        "cancelled",
        "partial",
    ]


def test_expired_lease_is_recorded_as_interrupted_not_dropped(state):
    case = work(state)
    value = batch(state, [case])
    claim(state, value)
    state._clock.value += timedelta(minutes=6)
    with state.read(read()) as session:
        assert session.usage.summary(read()).expired_reservations == 1
    finish(state, claim(state, value), result(state, case))
    outcomes = sorted((item.attempt_number, item.outcome) for item in attempts(state))
    assert outcomes == [(1, "interrupted"), (2, "completed")]


def test_budget_refuses_before_run_and_counts_live_reservations(state):
    one, two = work(state), work(state, "usage-case-2")
    value = batch(state, [one, two])
    budget = set_budget(
        state,
        "budget-units-1",
        scope="workspace",
        metric="billable_units",
        limit=1,
        reason="Pilot cap agreed for this workspace",
    )
    first = claim(state, value)
    refused = claim(state, value)
    assert isinstance(refused, UsageRefusal)
    assert (refused.limit, refused.consumed, refused.reserved) == (1, 0, 1)
    with state.read(read()) as session:
        assert session.repeated_work.batch(value.batch_id, read()).items[1].state == "pending"
        preview = session.usage.admission(read(), 1)
    assert preview.admitted is False and preview.refusal.budget_id == budget.budget_id
    finish(state, first, result(state, one))
    again = claim(state, value)
    assert isinstance(again, UsageRefusal) and again.consumed == 1
    refusals = [item for item in attempts(state) if item.outcome == "refused"]
    assert len(refusals) == 2 and all(item.source_calls == 0 for item in refusals)
    raised = set_budget(
        state,
        "budget-units-2",
        expected_revision=1,
        scope="workspace",
        metric="billable_units",
        limit=2,
        reason="Raised after reviewing measured usage",
    )
    assert raised.previous_sha256 == budget.sha256
    assert not isinstance(claim(state, value), UsageRefusal)
    with state.read(read()) as session:
        status = session.usage.summary(read()).budgets[0]
    assert (status.consumed, status.reserved, status.remaining, status.state) == (
        1,
        1,
        0,
        "exhausted",
    )


def test_attempt_budget_bounds_retries_and_zero_blocks_every_run(state):
    case = work(state)
    value = batch(state, [case])
    set_budget(
        state,
        "attempt-cap",
        scope="workspace",
        metric="run_attempts",
        limit=1,
        reason="Bound retries during the pilot",
    )
    fail(state, claim(state, value))
    resume(state, value, "resume-attempt-cap")
    refusal = claim(state, value)
    assert isinstance(refusal, UsageRefusal) and refusal.metric == "run_attempts"
    set_budget(
        state,
        "attempt-zero",
        expected_revision=1,
        scope="workspace",
        metric="run_attempts",
        limit=0,
        reason="Pause every new run immediately",
    )
    watch = create_watch(state, work(state, "usage-case-watch"))
    ctx = mutation(key="watch-blocked")
    with state.write(ctx) as session:
        assert isinstance(session.repeated_work.claim_watch(watch.watch_id, ctx), UsageRefusal)


def test_credential_quota_applies_only_to_that_service_account(state):
    ctx = mutation(key="issue-quota-account")
    with state.write(ctx) as session:
        issued = session.service_accounts.create(
            CreateServiceAccount(
                display_name="Integration runner",
                scopes=["case:read", "case:write", "entity:read"],
                expires_in_days=30,
                reason="Scheduled supplier refresh integration",
            ),
            ctx,
        )
    account = issued.receipt.account.api_client_id
    set_budget(
        state,
        "quota-account",
        scope="service_account",
        credential_id=account,
        metric="billable_units",
        limit=0,
        reason="Credential disabled from paid work",
    )
    case = work(state)
    value = batch(state, [case])
    service = MutationContext(
        trace_id="trace-service",
        principal_id=account,
        tenant_id="tenant-a",
        purpose_code="private_repeated_work",
        idempotency_key="service-claim",
    )
    with state.write(service) as session:
        refusal = session.repeated_work.claim_item(value.batch_id, service)
    assert isinstance(refusal, UsageRefusal) and refusal.credential_id == account
    member = claim(state, value)
    assert member.row_id == "1"
    finish(state, member, result(state, case))
    with state.read(read()) as session:
        summary = session.usage.summary(read())
    keys = {row.key: row for row in summary.by_initiator}
    assert keys[f"service_account:{account}"].refused == 1
    assert keys["member:admin-a"].units == 1
    with pytest.raises(ContractViolation, match="service accounts"):
        set_budget(
            state,
            "quota-unknown",
            scope="service_account",
            credential_id="client_not_in_workspace",
            metric="billable_units",
            limit=1,
            reason="Unknown credential must be rejected",
        )


def test_budget_commands_are_idempotent_versioned_authorized_and_isolated(state):
    body = dict(
        scope="workspace", metric="billable_units", limit=5, reason="Initial monthly allowance"
    )
    first = set_budget(state, "budget-idem", **body)
    assert set_budget(state, "budget-idem", **body) == first
    with pytest.raises(Conflict):
        set_budget(state, "budget-idem", **{**body, "limit": 6})
    with pytest.raises(Conflict):
        set_budget(state, "budget-stale", **{**body, "limit": 6})
    with pytest.raises(ContractViolation):
        set_budget(state, "budget-same", expected_revision=1, **body)
    ctx = mutation(key="analyst-identity")
    with state.write(ctx) as session:
        analyst = session.principals.create_api_client(
            CreateApiClientRequest(
                tenant_id="tenant-a", display_name="Test analyst", roles=["analyst"]
            ),
            ctx,
        ).client.api_client_id
    with pytest.raises(Forbidden):
        set_budget(
            state,
            "budget-analyst",
            principal=analyst,
            expected_revision=1,
            limit=9,
            scope="workspace",
            metric="billable_units",
            reason="Analysts cannot set caps",
        )
    analyst_read = read(principal=analyst)
    with state.read(analyst_read) as session:
        assert session.usage.budgets(analyst_read).items == [first]
    other = read("tenant-b", "admin-b")
    with state.read(other) as session:
        assert session.usage.budgets(other).items == []
        with pytest.raises(NotFound):
            session.usage.budget(first.budget_id, other)
    with state.read(read()) as session:
        assert session.usage.operation("budget-idem", _digest(body), read()) == first
        with pytest.raises(ContractViolation, match="YYYY-MM"):
            session.usage.summary(read(), "2026-13")


def _digest(body):
    from cpdi_contracts import canonical_json_hash

    return canonical_json_hash(
        {"action": "set_budget", "body": SetUsageBudget(**body).model_dump(mode="json")}
    )


def test_tampered_budget_or_attempt_fails_closed(state, tmp_path):
    set_budget(
        state,
        "budget-tamper",
        scope="workspace",
        metric="billable_units",
        limit=3,
        reason="Integrity checked allowance",
    )
    with sqlite3.connect(tmp_path / "app.sqlite") as db:
        db.execute("DROP TRIGGER usage_budget_revision_no_update")
        db.execute("UPDATE usage_budget_revision SET limit_value=300")
    with state.read(read()) as session:
        with pytest.raises(IntegrityFailure):
            session.usage.budgets(read())


def test_migration_grants_new_privileges_to_existing_roles(tmp_path):
    legacy = tmp_path / "legacy-migrations"
    legacy.mkdir()
    for path in MIGRATIONS.glob("p05_*.sql"):
        if path.name < "p05_0020":
            shutil.copy(path, legacy / path.name)
    old = make_state(tmp_path, migrations_dir=legacy)
    old.initialize()
    old.bootstrap_tenant("tenant-a", "admin-a")
    with sqlite3.connect(tmp_path / "app.sqlite") as db:
        for principal, role in (
            ("legacy-admin", "workspace_admin"),
            ("legacy-viewer", "viewer"),
            ("legacy-steward", "data_steward"),
        ):
            db.execute(
                "INSERT INTO identity_principal VALUES (?, 'user', 'tenant-a', ?, '[]', 1, "
                "'2026-08-27T12:00:00Z')",
                (principal, f'["{role}"]'),
            )
    make_state(tmp_path).initialize()
    with sqlite3.connect(tmp_path / "app.sqlite") as db:
        granted = {
            row[0]: set(__import__("json").loads(row[1]))
            for row in db.execute("SELECT principal_id, permissions_json FROM identity_principal")
        }
    assert {"usage:read", "usage:manage", "support:write"} <= granted["legacy-admin"]
    # Other migrations in the chain may grant viewers unrelated read privileges;
    # these migrations must add support access and nothing operational.
    assert "support:write" in granted["legacy-viewer"]
    assert (
        not {"usage:read", "usage:manage", "source:operate", "semantics:review"}
        & granted["legacy-viewer"]
    )
    assert {"source:operate", "semantics:review", "support:write"} <= granted["legacy-steward"]
    assert "source:operate" not in granted["legacy-admin"]
