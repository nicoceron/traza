"""Signed scheduling executes server-bound identities outside the scheduler transaction."""

import json
from dataclasses import replace
from datetime import UTC, date, datetime

from fastapi.testclient import TestClient

from cpdi_api import CallbackSigner, create_internal_callback_app
from cpdi_contracts import MutationContext, canonical_json_hash
from cpdi_contracts.repeated_work import RefreshResult, SnapshotCollection, WatchContent
from cpdi_contracts.workflows import CreateWorkRequest, WorkContent, WorkEvidence, WorkScope


def signed(client, path, payload, run_id="isolated-dagster-run"):
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
    return client.post(
        path,
        content=raw,
        headers={
            "Content-Type": "application/json",
            "X-CPDI-Run-Id": run_id,
            "X-CPDI-Internal-Signature": CallbackSigner(b"c" * 32).sign(run_id, "POST", path, raw),
        },
    )


def make_watch(state):
    ctx = MutationContext(
        trace_id="setup-watch",
        principal_id="admin-a",
        tenant_id="tenant-a",
        purpose_code="test",
        idempotency_key="test-watch-case-0001",
    )
    evidence = WorkEvidence(
        evidence_id="source-one",
        kind="directory",
        source_identity="test",
        source_revision="r1",
        observed_at=datetime(2026, 8, 27, tzinfo=UTC),
        complete=True,
        payload={"fixture": True, "name": "Isolated scheduled subject"},
        sha256=canonical_json_hash({"fixture": True, "name": "Isolated scheduled subject"}),
    )
    with state.write(ctx) as session:
        case = session.workflows.create(
            CreateWorkRequest(
                kind="relationship",
                title="Isolated scheduled case",
                candidate_ids=["company-candidate-" + "a" * 64],
                content=WorkContent(
                    owner="admin-a",
                    scope=WorkScope(
                        question="Isolated review",
                        geography="National",
                        as_of=date(2026, 8, 27),
                        policy_name="Fixture",
                        policy_version="test-v1",
                    ),
                ),
            ),
            [evidence],
            ctx,
        )
    ctx = ctx.model_copy(update={"idempotency_key": "test-watch-create-0001"})
    with state.write(ctx) as session:
        return session.repeated_work.create_watch(
            WatchContent(
                title="Isolated watch",
                case_id=case.case_id,
                owner="admin-a",
                policy_version="test-v1",
                interval_hours=1,
                freshness_hours=2,
            ),
            ctx,
        )


def test_signed_poll_execute_replay_and_private_boundary(api_bundle):
    watch = make_watch(api_bundle.state)
    calls = []

    class Executor:
        async def execute_watch(self, watch_id, context):
            calls.append((watch_id, context.principal_id, context.tenant_id))
            # A second independent writer can claim immediately: no source
            # operation is invoked under the scheduler's SQLite transaction.
            with api_bundle.state.write(context) as session:
                claim = session.repeated_work.claim_watch(watch_id, context)
            result = RefreshResult(
                case_id=watch.case_id,
                case_revision=claim.case_revision,
                observed_at=api_bundle.state._clock.now_utc(),
                policy_version="test-v1",
                collections=[
                    SnapshotCollection(
                        source_identity="test",
                        comparison_key="scope-v1",
                        revision="r2",
                        accepted=True,
                        complete=True,
                        records={},
                    )
                ],
                source_calls=1,
            )
            with api_bundle.state.write(context) as session:
                return session.repeated_work.complete_watch(claim, result, None, context)

    private = TestClient(
        create_internal_callback_app(
            api_bundle.settings, replace(api_bundle.services, repeated_work=Executor())
        )
    )
    path = "/internal/v1/repeated-work:due"
    assert TestClient(api_bundle.public).post(path, json={}).status_code == 404
    assert private.post(path, json={}).status_code == 422
    assert (
        private.post(
            path,
            json={},
            headers={
                "X-CPDI-Run-Id": "test-run",
                "X-CPDI-Internal-Signature": "v1=" + "0" * 64,
            },
        ).status_code
        == 401
    )
    polled = signed(private, path, {})
    assert polled.status_code == 200, polled.text
    item = polled.json()["items"][0]
    assert set(item) == {"dispatch_id", "attempt"}
    assert signed(private, path, {}).json() == polled.json()
    execute = "/internal/v1/repeated-work:execute"
    body = {"dispatch_id": item["dispatch_id"], "attempt": 1}
    first = signed(private, execute, body)
    assert first.status_code == 200 and first.json()["state"] == "completed", first.text
    assert signed(private, execute, body).json() == first.json()
    assert calls == [(watch.watch_id, "admin-a", "tenant-a")]
    assert signed(private, path, {}).json()["items"] == []
    assert signed(private, execute, {**body, "tenant_id": "tenant-b"}).status_code == 422


def test_revoked_authorizer_cancels_ticket_without_execution(api_bundle):
    watch = make_watch(api_bundle.state)

    class NeverExecutor:
        async def execute_watch(self, *args):
            raise AssertionError("Revoked owner must not execute")

    client = TestClient(
        create_internal_callback_app(
            api_bundle.settings, replace(api_bundle.services, repeated_work=NeverExecutor())
        )
    )
    ticket = signed(client, "/internal/v1/repeated-work:due", {}).json()["items"][0]
    # Trusted fixture revocation models a membership withdrawal between ticks.
    with api_bundle.state._database.connection() as connection:
        connection.execute("UPDATE identity_principal SET active=0 WHERE principal_id='admin-a'")
    response = signed(
        client,
        "/internal/v1/repeated-work:execute",
        {"dispatch_id": ticket["dispatch_id"], "attempt": 1},
    )
    assert response.status_code == 200, response.text
    assert response.json()["state"] == "cancelled"
    assert response.json()["error_code"] == "WATCH_AUTHORIZER_REVOKED"
    assert watch.watch_id not in response.text
