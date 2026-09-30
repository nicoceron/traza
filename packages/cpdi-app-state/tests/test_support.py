"""Tenant-private support requests, trace binding and bounded failure receipts."""

import sqlite3

import pytest
from test_app_state import initialized_state, make_state, mutation, read
from test_repeated_work import batch, claim, work
from test_usage import fail

from cpdi_app_state.support import FAILURE_RECEIPTS_PER_DAY
from cpdi_contracts import (
    Conflict,
    ContractViolation,
    CreateApiClientRequest,
    Forbidden,
    MutationContext,
    NotFound,
)
from cpdi_contracts.support import (
    AddSupportInformation,
    RespondSupportRequest,
    SubmitSupportRequest,
)


@pytest.fixture
def state(tmp_path):
    return initialized_state(tmp_path)


def member(state, role="analyst", key="support-member"):
    ctx = mutation(key=key)
    with state.write(ctx) as session:
        return session.principals.create_api_client(
            CreateApiClientRequest(tenant_id="tenant-a", display_name="Member", roles=[role]),
            ctx,
        ).client.api_client_id


def submit(state, body, principal="admin-a", key="support-submit"):
    ctx = mutation(key=key, principal=principal)
    with state.write(ctx) as session:
        return session.support.submit(body, ctx)


def failure(state, principal, trace, code="DEPENDENCY_UNAVAILABLE"):
    ctx = MutationContext(
        trace_id=trace,
        principal_id=principal,
        tenant_id="tenant-a",
        purpose_code="support_failure_receipt",
        idempotency_key=f"failure:{trace}",
    )
    with state.write(ctx) as session:
        return session.support.record_failure(
            ctx,
            method="POST",
            route="/v1/batches/{batch_id}/execute",
            status_code=503,
            error_code=code,
        )


def test_request_binds_case_trace_and_keeps_append_only_thread(state, tmp_path):
    case = work(state)
    analyst = member(state)
    failure(state, analyst, "trace-analyst-failure")
    body = SubmitSupportRequest(
        category="service_error",
        summary="La ejecución del lote no respondió",
        description="El lote de proveedores devolvió un error del servicio.",
        trace_id="trace-analyst-failure",
        case_id=case.case_id,
    )
    first = submit(state, body, analyst)
    assert submit(state, body, analyst) == first
    assert first.trace_binding.status == "workspace_record"
    assert first.trace_binding.record_kinds == ["request_failure"]
    assert (first.case_binding.revision, first.case_binding.sha256) == (case.revision, case.sha256)
    with pytest.raises(Conflict):
        submit(state, body.model_copy(update={"summary": "Otro resumen"}), analyst)
    ctx = mutation(key="support-respond")
    with state.write(ctx) as session:
        answered = session.support.respond(
            first.request_id,
            RespondSupportRequest(
                expected_revision=1,
                status="waiting_on_customer",
                message="Necesitamos la hora aproximada del intento.",
            ),
            ctx,
        )
        assert session.workflows.get(case.case_id, ctx) == case
    ctx = mutation(key="support-inform", principal=analyst)
    with state.write(ctx) as session:
        informed = session.support.inform(
            first.request_id,
            AddSupportInformation(expected_revision=2, message="Fue a las 10:15."),
            ctx,
        )
    assert informed.status == "open" and informed.previous_sha256 == answered.sha256
    reopened = make_state(tmp_path)
    reopened.initialize()
    analyst_read = read(principal=analyst)
    with reopened.read(analyst_read) as session:
        history = session.support.history(first.request_id, analyst_read).items
    assert [item.entry.kind for item in history] == [
        "requester_information",
        "operator_response",
        "submission",
    ]
    with sqlite3.connect(tmp_path / "app.sqlite") as db:
        with pytest.raises(sqlite3.IntegrityError):
            db.execute("UPDATE support_request_revision SET status='closed'")


def test_members_see_only_their_requests_and_operators_triage(state):
    one, two = member(state, key="support-one"), member(state, key="support-two")
    body = SubmitSupportRequest(
        category="usage",
        summary="Duda de consumo",
        description="No entiendo el límite mensual aplicado.",
        trace_id="trace-not-retained",
    )
    request = submit(state, body, one, key="support-own")
    assert request.trace_binding.status == "reported_only"
    other = read(principal=two)
    with state.read(other) as session:
        with pytest.raises(NotFound):
            session.support.get(request.request_id, other)
        assert session.support.list(other).items == []
    with state.read(read()) as session:
        assert session.support.list(read()).items == [request]
    ctx = mutation(key="support-member-respond", principal=one)
    with state.write(ctx) as session:
        with pytest.raises(Forbidden):
            session.support.respond(
                request.request_id,
                RespondSupportRequest(
                    expected_revision=1, status="resolved", message="Self resolution"
                ),
                ctx,
            )
    ctx = mutation(key="support-other-inform", principal=two)
    with state.write(ctx) as session:
        with pytest.raises(NotFound):
            session.support.inform(
                request.request_id,
                AddSupportInformation(expected_revision=1, message="Not mine"),
                ctx,
            )
    tenant_b = read("tenant-b", "admin-b")
    with state.read(tenant_b) as session:
        with pytest.raises(NotFound):
            session.support.get(request.request_id, tenant_b)
    with pytest.raises(ValueError):
        SubmitSupportRequest(category="other", summary="Sin vínculo", description="Sin traza.")


def test_closed_request_cannot_continue_and_stale_versions_conflict(state):
    body = SubmitSupportRequest(
        category="access",
        summary="Acceso a la cola",
        description="No puedo ver la cola de revisión.",
        trace_id="trace-access",
    )
    request = submit(state, body)
    ctx = mutation(key="support-close")
    with state.write(ctx) as session:
        session.support.respond(
            request.request_id,
            RespondSupportRequest(expected_revision=1, status="closed", message="Resuelto."),
            ctx,
        )
    ctx = mutation(key="support-after-close")
    with state.write(ctx) as session:
        with pytest.raises(ContractViolation):
            session.support.inform(
                request.request_id,
                AddSupportInformation(expected_revision=2, message="Aún falla."),
                ctx,
            )
        with pytest.raises(Conflict):
            session.support.respond(
                request.request_id,
                RespondSupportRequest(expected_revision=1, status="open", message="Stale."),
                ctx,
            )


def test_failures_merge_run_attempts_and_request_receipts_with_bounds(state):
    case = work(state)
    value = batch(state, [case])
    fail(state, claim(state, value))
    for index in range(3):
        assert failure(state, "admin-a", f"trace-request-{index}")
    assert not failure(state, "admin-a", "trace-request-0")  # one receipt per trace
    with state.read(read()) as session:
        first = session.support.failures(read(), limit=2)
        second = session.support.failures(read(), cursor=first.next_cursor, limit=2)
    items = first.items + second.items
    assert second.next_cursor is None
    assert [item.source for item in items].count("run_attempt") == 1
    assert {item.trace_id for item in items if item.source == "request"} == {
        "trace-request-0",
        "trace-request-1",
        "trace-request-2",
    }
    assert [item.occurred_at for item in items] == sorted(
        (item.occurred_at for item in items), reverse=True
    )
    run = next(item for item in items if item.source == "run_attempt")
    assert (run.operation, run.error_code, run.case_id) == (
        "batch_refresh",
        "SOURCE_REFRESH_FAILED",
        case.case_id,
    )
    assert failure(state, "admin-a", "trace-unsafe", code="not a code") is True
    with state.read(read()) as session:
        latest = session.support.failures(read(), limit=1).items[0]
    assert latest.error_code == "REQUEST_FAILED"
    for index in range(FAILURE_RECEIPTS_PER_DAY):
        failure(state, "admin-a", f"trace-flood-{index}")
    with state.read(read()) as session:
        count = len(session.support.failures(read(), limit=50).items)
    assert count == 50
    with sqlite3.connect(state._database.path) as db:
        stored = db.execute("SELECT COUNT(*) FROM support_request_failure").fetchone()[0]
    assert stored == FAILURE_RECEIPTS_PER_DAY
