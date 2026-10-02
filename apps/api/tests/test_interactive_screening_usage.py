"""Real P05 admission/leases around isolated source parsing; no live source writes."""

import asyncio
import sqlite3
from datetime import timedelta

import pytest
from ops.runtime import organization_reads as runtime
from tests.e2e.test_multisource_organization_screening import SourceFetcher
from tests.e2e.test_policy_source_selection import case_with_policy, context, refresh_request

from cpdi_api.workflow_screening import ScreeningRefreshService
from cpdi_contracts import Conflict, PolicyRejected
from cpdi_contracts.screening_usage import screening_request_hash
from cpdi_contracts.usage import SetUsageBudget
from cpdi_contracts.workflows import RefreshWorkRequest


def attempts(state):
    ctx = context("usage-inspection")
    with state.read(ctx) as session:
        return session.usage.attempts(ctx).items


def budget(state, limit):
    ctx = context("interactive-budget")
    with state.write(ctx) as session:
        session.usage.set_budget(
            SetUsageBudget(
                scope="workspace",
                metric="billable_units",
                limit=limit,
                reason="Isolated test workspace budget",
            ),
            ctx,
        )


def reads(tmp_path):
    fetch = SourceFetcher()
    return runtime.OrganizationReads(tmp_path / "isolated-sources", fetcher=fetch), fetch


class PausedReads:
    def __init__(self, delegate):
        self.delegate = delegate
        self.entered, self.proceed = asyncio.Event(), asyncio.Event()
        self.calls = 0

    async def screening_sources(self, *args):
        self.calls += 1
        self.entered.set()
        await self.proceed.wait()
        return await self.delegate.screening_sources(*args)


def test_route_completion_replay_and_cached_new_check_bill_once(api_bundle, tmp_path):
    state = api_bundle.state
    work = case_with_policy(state)
    source, fetch = reads(tmp_path)
    first = refresh_request(api_bundle, source, work, "interactive-completed")
    assert first.status_code == 200, first.text
    replay = refresh_request(api_bundle, source, work, "interactive-completed")
    assert replay.json() == first.json()
    assert len(fetch.calls) == 2  # One selected OFAC check reads two publication files.
    ledger = attempts(state)
    assert len(ledger) == 1 and ledger[0].workflow == "interactive_screening"
    assert (ledger[0].units, ledger[0].source_calls, ledger[0].outcome) == (1, 1, "completed")
    ctx = context("current-work")
    with state.read(ctx) as session:
        current = session.workflows.get(work.case_id, ctx)
    cached = refresh_request(api_bundle, source, current, "interactive-cached")
    assert cached.status_code == 200, cached.text
    assert len(fetch.calls) == 2  # One selected OFAC check reads two publication files.
    assert sorted((item.outcome, item.units, item.source_calls) for item in attempts(state)) == [
        ("completed", 1, 1),
        ("reused", 0, 0),
    ]


def test_budget_refusal_is_retained_before_fetch_and_never_refetched_on_replay(
    api_bundle, tmp_path
):
    work = case_with_policy(api_bundle.state)
    budget(api_bundle.state, 0)
    source, fetch = reads(tmp_path)
    for _ in range(2):
        response = refresh_request(api_bundle, source, work, "interactive-refused")
        assert response.status_code == 422, response.text
    assert not fetch.calls
    ledger = attempts(api_bundle.state)
    assert len(ledger) == 1 and ledger[0].outcome == "refused" and ledger[0].source_calls == 0


def test_concurrent_commands_cannot_both_take_one_unit_budget(api_bundle, tmp_path):
    state = api_bundle.state
    work = case_with_policy(state)
    budget(state, 1)
    delegate, fetch = reads(tmp_path)
    body = RefreshWorkRequest(expected_revision=work.revision)

    async def scenario():
        source = PausedReads(delegate)
        service = ScreeningRefreshService(state, source)
        first = asyncio.create_task(
            service.interactive(work.case_id, body, context("first-command"))
        )
        await source.entered.wait()
        with pytest.raises(PolicyRejected):
            await service.interactive(work.case_id, body, context("second-command"))
        with pytest.raises(Conflict, match="reconciliation"):
            await service.interactive(work.case_id, body, context("first-command"))
        assert source.calls == 1
        source.proceed.set()
        await first

    asyncio.run(scenario())
    assert len(fetch.calls) == 2  # One selected OFAC check reads two publication files.
    assert sorted((item.outcome, item.units) for item in attempts(state)) == [
        ("completed", 1),
        ("refused", 0),
    ]


def test_cancelled_fetch_records_zero_and_reconciliation_is_actor_bound(api_bundle, tmp_path):
    state = api_bundle.state
    work = case_with_policy(state)
    delegate, fetch = reads(tmp_path)
    body = RefreshWorkRequest(expected_revision=work.revision)
    ctx = context("cancelled-command")

    async def scenario():
        source = PausedReads(delegate)
        service = ScreeningRefreshService(state, source)
        task = asyncio.create_task(service.interactive(work.case_id, body, ctx))
        await source.entered.wait()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(scenario())
    assert not fetch.calls
    ledger = attempts(state)
    assert len(ledger) == 1 and (ledger[0].outcome, ledger[0].units, ledger[0].source_calls) == (
        "cancelled",
        0,
        None,
    )
    digest = screening_request_hash(work.case_id, body)
    with state.read(ctx) as session:
        receipt = session.screening_usage.operation(ctx.idempotency_key, digest, ctx)
        assert receipt.state == "cancelled"
        assert session.workflows.get(work.case_id, ctx).revision == work.revision
    state.bootstrap_tenant("tenant-a", "other-admin-a")
    other = ctx.model_copy(update={"principal_id": "other-admin-a"})
    with state.read(other) as session, pytest.raises(Conflict, match="another request or actor"):
        session.screening_usage.operation(ctx.idempotency_key, digest, other)


def test_expired_lease_cannot_commit_fetched_evidence(api_bundle, tmp_path):
    state = api_bundle.state
    work = case_with_policy(state)
    delegate, _ = reads(tmp_path)
    body = RefreshWorkRequest(expected_revision=work.revision)
    ctx = context("expired-command")

    async def scenario():
        source = PausedReads(delegate)
        service = ScreeningRefreshService(state, source)
        task = asyncio.create_task(service.interactive(work.case_id, body, ctx))
        await source.entered.wait()
        state._clock.value += timedelta(minutes=6)
        with state.write(ctx) as session:
            operation = session.screening_usage.reconcile(
                ctx.idempotency_key, screening_request_hash(work.case_id, body), ctx
            )
            assert operation.state == "interrupted"
        source.proceed.set()
        with pytest.raises(Conflict, match="reconciliation"):
            await task

    asyncio.run(scenario())
    ledger = attempts(state)
    assert len(ledger) == 1 and (ledger[0].outcome, ledger[0].units) == ("interrupted", 0)
    with state.read(ctx) as session:
        assert session.workflows.get(work.case_id, ctx).revision == work.revision


def test_capture_and_usage_insert_rollback_together(api_bundle, tmp_path):
    state = api_bundle.state
    work = case_with_policy(state)
    source, fetch = reads(tmp_path)
    ctx = context("atomic-failure")
    # A database failure after capture must roll the workflow and operation back;
    # the independent failure finalizer is allowed to record only a zero-unit result.
    with sqlite3.connect(api_bundle.settings.app_db_path) as db:
        db.execute(
            "CREATE TRIGGER test_fail_usage BEFORE INSERT ON usage_attempt "
            "WHEN NEW.outcome='completed' BEGIN SELECT RAISE(ABORT,'isolated failure'); END"
        )
    with pytest.raises(sqlite3.IntegrityError):
        asyncio.run(
            ScreeningRefreshService(state, source).interactive(
                work.case_id, RefreshWorkRequest(expected_revision=work.revision), ctx
            )
        )
    assert len(fetch.calls) == 2  # One selected OFAC check reads two publication files.
    with state.read(ctx) as session:
        assert session.workflows.get(work.case_id, ctx).revision == work.revision
        assert (
            session.workflows.operation(
                ctx.idempotency_key,
                screening_request_hash(
                    work.case_id, RefreshWorkRequest(expected_revision=work.revision)
                ),
                ctx,
            )
            is None
        )
    assert [(item.outcome, item.units) for item in attempts(state)] == [("failed", 0)]


def test_preadmission_validation_has_no_receipt_but_failed_fetch_has_terminal_receipt(api_bundle):
    from dataclasses import replace

    from tests.e2e.asgi_client import ASGIClient

    from cpdi_api import create_app
    from cpdi_contracts import DependencyUnavailable

    class UnavailableReads:
        calls = 0

        async def screening_sources(self, *_):
            self.calls += 1
            raise DependencyUnavailable(
                "Isolated provider failure.", code="TEST_SOURCE_UNAVAILABLE"
            )

    state = api_bundle.state
    work = case_with_policy(state)
    source = UnavailableReads()
    client = ASGIClient(
        create_app(api_bundle.settings, replace(api_bundle.services, organization_reads=source))
    )
    invalid = RefreshWorkRequest(expected_revision=work.revision + 1)
    key = "pre-admission-invalid"
    response = client.post(
        f"/v1/workflows/{work.case_id}/screening",
        json=invalid.model_dump(),
        headers={**api_bundle.auth, "Idempotency-Key": key},
    )
    assert response.status_code == 409 and response.json()["error"]["code"] == "VERSION_CONFLICT"
    operation = client.get(
        f"/v1/screening-operations/{key}",
        params={"request_sha256": screening_request_hash(work.case_id, invalid)},
        headers=api_bundle.auth,
    )
    assert operation.status_code == 404 and not attempts(state) and source.calls == 0
    body = RefreshWorkRequest(expected_revision=work.revision)
    key = "post-admission-failed"
    response = client.post(
        f"/v1/workflows/{work.case_id}/screening",
        json=body.model_dump(),
        headers={**api_bundle.auth, "Idempotency-Key": key},
    )
    assert response.status_code == 503
    digest = screening_request_hash(work.case_id, body)
    operation = client.get(
        f"/v1/screening-operations/{key}",
        params={"request_sha256": digest},
        headers=api_bundle.auth,
    )
    assert operation.status_code == 200, operation.text
    receipt = operation.json()
    assert receipt["state"] == "failed" and receipt["usage"]["units"] == 0
    assert receipt["usage"]["source_calls"] is None and receipt["work_revision"] is None
    assert source.calls == 1
    replay = client.post(
        f"/v1/workflows/{work.case_id}/screening",
        json=body.model_dump(),
        headers={**api_bundle.auth, "Idempotency-Key": key},
    )
    assert (
        replay.status_code == 409 and replay.json()["error"]["code"] == "SCREENING_OPERATION_FAILED"
    )
    reconciled = client.post(
        f"/v1/screening-operations/{key}/reconcile",
        json={"request_sha256": digest, "action": "reconcile"},
        headers=api_bundle.auth,
    )
    assert reconciled.status_code == 200 and reconciled.json() == receipt
    assert source.calls == 1 and len(attempts(state)) == 1


def test_capability_refusal_precedes_reservation(api_bundle, tmp_path):
    from cpdi_contracts import DependencyUnavailable

    class DeniedGate:
        async def require_async(self, capability):
            assert capability == "organization_screening"
            raise DependencyUnavailable(
                "Isolated disabled capability.", code="CAPABILITY_QUARANTINED"
            )

    work = case_with_policy(api_bundle.state)
    source, fetch = reads(tmp_path)
    body = RefreshWorkRequest(expected_revision=work.revision)
    ctx = context("disabled-capability")
    with pytest.raises(DependencyUnavailable):
        asyncio.run(
            ScreeningRefreshService(api_bundle.state, source).interactive(
                work.case_id, body, ctx, DeniedGate()
            )
        )
    assert not fetch.calls and not attempts(api_bundle.state)
    with api_bundle.state.read(ctx) as session:
        assert (
            session.screening_usage.operation(
                ctx.idempotency_key, screening_request_hash(work.case_id, body), ctx
            )
            is None
        )


def test_partial_scope_records_zero_units_with_only_fetched_check_count(api_bundle, tmp_path):
    from cpdi_contracts import DependencyUnavailable

    work = case_with_policy(api_bundle.state, additional_source="UN_SECURITY_COUNCIL")
    source, fetch = reads(tmp_path)
    fetch.errors[runtime.UN_CONSOLIDATED_URL] = DependencyUnavailable(
        "Isolated unavailable source.", code="TEST_UN_UNAVAILABLE"
    )
    response = refresh_request(api_bundle, source, work, "partial-interactive")
    assert response.status_code == 200, response.text
    ledger = attempts(api_bundle.state)
    assert len(ledger) == 1
    assert (ledger[0].outcome, ledger[0].units, ledger[0].source_calls) == ("partial", 0, 1)
    assert len(fetch.calls) == 3


def test_old_accepted_unmetered_operation_replays_without_new_usage(api_bundle, tmp_path):
    work = case_with_policy(api_bundle.state)
    source, fetch = reads(tmp_path)
    service = ScreeningRefreshService(api_bundle.state, source)
    body = RefreshWorkRequest(expected_revision=work.revision)
    ctx = context("legacy-accepted-operation")
    accepted = asyncio.run(service.refresh(work.case_id, body, ctx))
    assert attempts(api_bundle.state) == []
    replay = asyncio.run(service.interactive(work.case_id, body, ctx))
    assert replay == accepted and len(fetch.calls) == 2
    assert attempts(api_bundle.state) == []


def test_wrong_lease_or_actor_cannot_release_another_command_reservation(api_bundle):
    state = api_bundle.state
    work = case_with_policy(state)
    body = RefreshWorkRequest(expected_revision=work.revision)
    ctx = context("lease-bound-command")
    digest = screening_request_hash(work.case_id, body)
    with state.write(ctx) as session:
        _, lease = session.screening_usage.begin(work, body, ["OFAC_SDN"], ctx)
    with state.write(ctx) as session, pytest.raises(Conflict, match="lease changed"):
        session.screening_usage.finish(
            ctx.idempotency_key, digest, lease + "-stale", ctx, cancelled=True
        )
    state.bootstrap_tenant("tenant-a", "other-admin-a")
    other = ctx.model_copy(update={"principal_id": "other-admin-a"})
    with state.write(other) as session, pytest.raises(Conflict, match="another request or actor"):
        session.screening_usage.reconcile(ctx.idempotency_key, digest, other, cancel=True)
    with state.read(ctx) as session:
        assert (
            session.screening_usage.operation(ctx.idempotency_key, digest, ctx).state == "running"
        )
    assert not attempts(state)
    foreign = ctx.model_copy(update={"tenant_id": "tenant-b", "principal_id": "admin-b"})
    with state.read(foreign) as session:
        assert session.screening_usage.operation(ctx.idempotency_key, digest, foreign) is None
    with state.write(ctx) as session:
        cancelled = session.screening_usage.reconcile(ctx.idempotency_key, digest, ctx, cancel=True)
    assert cancelled.state == "cancelled" and cancelled.usage.units == 0
