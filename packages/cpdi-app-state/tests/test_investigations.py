"""Durable investigation state: immutable plans, leases, restart, cancel, resume, attach.

Observations below are isolated test drafts, never product records or source data.
"""

import sqlite3
from datetime import timedelta

import pytest
from test_app_state import initialized_state, make_state, mutation, read
from test_workflows import create as create_case

from cpdi_contracts import (
    Conflict,
    ContractViolation,
    CreateApiClientRequest,
    Forbidden,
    MutationContext,
    NotFound,
    canonical_json_hash,
)
from cpdi_contracts.investigations import (
    CAPABILITIES,
    ApproveInvestigation,
    AttachEvidence,
    InvestigationTicket,
    ObservationDraft,
    RunCommand,
    StartRun,
    StepOutcome,
    plan_investigation,
)

CONTEXT = {
    "available": list(CAPABILITIES),
    "departments": {"05": "Antioquia", "08": "Atlántico"},
}
SCOPE = {
    "question": "Compara la producción agrícola de Antioquia frente a Atlántico",
    "year": 2024,
    "department": "05",
    "comparator_department": "08",
}


def approve(
    state, scope=SCOPE, key="investigation-create-1", principal="admin-a", tenant="tenant-a"
):
    preview = plan_investigation(scope, CONTEXT)
    ctx = mutation(key=key, principal=principal, tenant=tenant)
    with state.write(ctx) as session:
        return session.investigations.create(
            ApproveInvestigation(input=preview.input, preview_sha256=preview.preview_sha256),
            preview.context.model_copy(update={"departments": CONTEXT["departments"]}),
            ctx,
        )


def start(state, investigation, key="investigation-start-1"):
    ctx = mutation(key=key)
    with state.write(ctx) as session:
        return session.investigations.start(
            investigation.investigation_id,
            StartRun(
                plan_version=investigation.plan.version, plan_sha256=investigation.plan.sha256
            ),
            ctx,
        )


def claim(state, run_id, key="investigation-execute", executor="api_session", ticket=None):
    ctx = mutation(key=key)
    with state.write(ctx) as session:
        return session.investigations.claim(run_id, ctx, executor=executor, ticket=ticket)


def complete(state, claimed, outcome, key="investigation-execute"):
    ctx = mutation(key=key)
    with state.write(ctx) as session:
        return session.investigations.complete(claimed, outcome, ctx)


def group(label, value, department="05", name="Antioquia"):
    return ObservationDraft.model_validate(
        {
            "kind": "aggregate_group",
            "processing": "original_observation",
            "label": label,
            "facts": [
                {
                    "field": "value",
                    "label": "Producción",
                    "kind": "number",
                    "value": value,
                    "unit": "toneladas",
                },
                {"field": "year", "label": "Año", "kind": "number", "value": "2024"},
            ],
            "geography": {"code": department, "name": name, "basis": "Departamento del registro"},
            "period": "2024",
            "locator": {
                "source_id": "socrata:uejq-wxrr",
                "source_url": "https://www.datos.gov.co/d/uejq-wxrr",
                "source_revision": "isolated-revision",
                "retrieved_at": "2026-08-27T00:00:00Z",
                "record": f"group:{department}:{label}",
            },
        }
    )


def test_plan_version_is_immutable_replayable_and_bound_to_preview(tmp_path):
    state = initialized_state(tmp_path)
    first = approve(state)
    assert first.plan.version == 1 and first.plan.previous_sha256 is None
    assert approve(state) == first  # same key and body replays the committed receipt
    with pytest.raises(Conflict):
        approve(state, {**SCOPE, "year": 2023})
    preview = plan_investigation({**SCOPE, "year": 2023}, CONTEXT)
    ctx = mutation(key="investigation-stale-preview")
    with state.write(ctx) as session, pytest.raises(Conflict) as stale:
        session.investigations.create(
            ApproveInvestigation(input=preview.input, preview_sha256="0" * 64), CONTEXT, ctx
        )
    assert stale.value.to_error_detail().code == "INVESTIGATION_PREVIEW_CHANGED"
    ctx = mutation(key="investigation-empty")
    empty = plan_investigation({"question": "hola que tal amigo", "year": 2024}, CONTEXT)
    with state.write(ctx) as session, pytest.raises(ContractViolation) as blocked:
        session.investigations.create(
            ApproveInvestigation(input=empty.input, preview_sha256=empty.preview_sha256),
            CONTEXT,
            ctx,
        )
    assert blocked.value.to_error_detail().code == "INVESTIGATION_PLAN_EMPTY"
    with sqlite3.connect(tmp_path / "app.sqlite") as db, pytest.raises(sqlite3.IntegrityError):
        db.execute("UPDATE investigation_plan_revision SET sha256=sha256")
    with state.read(read("tenant-b", "admin-b")) as session, pytest.raises(NotFound):
        session.investigations.get(first.investigation_id, read("tenant-b", "admin-b"))


def test_leased_steps_restart_without_redoing_completed_work(tmp_path):
    state = initialized_state(tmp_path)
    investigation = approve(state)
    run = start(state, investigation)
    assert run.state == "queued" and [step.state for step in run.steps] == ["queued"] * 3
    assert start(state, investigation) == run
    with pytest.raises(Conflict):
        start(state, investigation, "investigation-start-2")  # one active run per investigation
    first = claim(state, run.run_id)
    assert first.step_id == "decision-crop-supply-05" and first.attempt == 1
    assert claim(state, run.run_id) is None  # a live lease blocks a second executor
    ctx = mutation(key="investigation-execute")
    with state.write(ctx) as session:
        beat = session.investigations.heartbeat(first, ctx)
    assert beat.lease_until > first.lease_until
    outcome = StepOutcome(
        state="succeeded",
        observations=[group("Café", "1200.5"), group("Maíz", "80")],
        source_calls=2,
    )
    done = complete(state, first, outcome)
    assert [step.state for step in done.steps][:2] == ["succeeded", "queued"]
    assert done.observation_count == 2 and done.used.source_calls == 2
    assert complete(state, first, outcome) == done  # idempotent completion replay
    stale = first.model_copy(update={"lease_token": "lease_other"})
    with pytest.raises(Conflict):
        complete(state, stale, outcome.model_copy(update={"source_calls": 1}))
    # A worker dies holding the second lease; after a restart and expiry it is reclaimed.
    second = claim(state, run.run_id)
    assert second.step_id == "decision-crop-supply-08"
    state = make_state(tmp_path)
    state.initialize()
    state._clock.value += timedelta(seconds=301)
    state._id_factory.value = 100_000  # a restarted process never reuses identifiers
    with state.read(read()) as session:
        assert session.investigations.run(run.run_id, read()).steps[1].lease_expired
    again = claim(state, run.run_id, "investigation-after-restart", executor="p21_dagster")
    assert again.step_id == second.step_id and again.attempt == 2
    with pytest.raises(Conflict):
        complete(state, second, StepOutcome(state="failed", error_code="SOURCE_READ_FAILED"))
    finished = complete(
        state,
        again,
        StepOutcome(state="succeeded", observations=[group("Café", "900", "08", "Atlántico")]),
        "investigation-after-restart",
    )
    assert finished.steps[0].observation_count == 2 and finished.steps[0].attempts == 1
    comparison = claim(state, run.run_id, "investigation-compare")
    ctx = mutation(key="investigation-compare")
    with state.write(ctx) as session:
        inputs = session.investigations.dependency_observations(comparison, ctx)
    assert {item.step_id for item in inputs} == {
        "decision-crop-supply-05",
        "decision-crop-supply-08",
    }
    left = next(item for item in inputs if item.label == "Café" and item.geography.code == "05")
    right = next(item for item in inputs if item.geography.code == "08")
    derived = ObservationDraft.model_validate(
        {
            "kind": "comparison_row",
            "processing": "deterministic_calculation",
            "label": "Café",
            "facts": [
                {
                    "field": "left_value",
                    "label": "A",
                    "kind": "number",
                    "value": "1200.5",
                    "unit": "t",
                },
                {
                    "field": "right_value",
                    "label": "B",
                    "kind": "number",
                    "value": "900",
                    "unit": "t",
                },
                {"field": "left_name", "label": "A", "kind": "text", "value": "Antioquia"},
                {"field": "right_name", "label": "B", "kind": "text", "value": "Atlántico"},
            ],
            "derived_from": [left.observation_id, right.observation_id],
            "locator": {
                "source_id": "investigation-observations",
                "source_url": None,
                "source_revision": canonical_json_hash([left.sha256, right.sha256])[:32],
                "retrieved_at": "2026-08-27T00:00:00Z",
                "record": "crop-supply:Café",
            },
        }
    )
    final = complete(
        state,
        comparison,
        StepOutcome(state="succeeded", observations=[derived]),
        "investigation-compare",
    )
    assert final.state == "succeeded" and final.observation_count == 4
    with state.read(read()) as session:
        summary = session.investigations.summary(run.run_id, read())
        page = session.investigations.observations(run.run_id, read(), limit=3)
        rest = session.investigations.observations(run.run_id, read(), cursor=page.next_cursor)
    assert [item.ordinal for item in page.items + rest.items] == [1, 2, 1, 1]
    assert summary.claims and summary.removed_claims == 0
    assert any("Atlántico" in claim.text for claim in summary.claims)
    with sqlite3.connect(tmp_path / "app.sqlite") as db, pytest.raises(sqlite3.IntegrityError):
        db.execute("DELETE FROM investigation_observation")
    with state.read(read()) as session:
        assert session.audit.verify_chain("tenant-a").status == "pass"


def test_budget_excess_fails_closed_and_cancel_resume_keep_completed_steps(tmp_path):
    state = initialized_state(tmp_path)
    run = start(state, approve(state))
    first = claim(state, run.run_id)
    too_many = StepOutcome(state="succeeded", observations=[group("A", "1")], source_calls=3)
    failed = complete(state, first, too_many)
    assert (
        failed.steps[0].state == "failed" and failed.steps[0].error_code == "STEP_BUDGET_EXCEEDED"
    )
    assert failed.observation_count == 0
    running = claim(state, run.run_id)
    ctx = mutation(key="investigation-cancel")
    with state.write(ctx) as session:
        cancelled = session.investigations.cancel(
            run.run_id, RunCommand(expected_control_version=1), ctx
        )
    assert cancelled.cancel_requested and cancelled.state == "running"
    assert [step.state for step in cancelled.steps] == ["failed", "running", "cancelled"]
    # The in-flight read may finish; its evidence is retained and nothing new starts.
    after = complete(
        state,
        running,
        StepOutcome(state="succeeded", observations=[group("B", "2", "08", "Atlántico")]),
    )
    assert after.state == "cancelled" and after.observation_count == 1
    assert claim(state, run.run_id) is None
    stale = mutation(key="investigation-resume-stale")
    with state.write(stale) as session, pytest.raises(Conflict):
        session.investigations.resume(run.run_id, RunCommand(expected_control_version=1), stale)
    ctx = mutation(key="investigation-resume")
    with state.write(ctx) as session:
        resumed = session.investigations.resume(
            run.run_id, RunCommand(expected_control_version=2), ctx
        )
    assert [step.state for step in resumed.steps] == ["queued", "succeeded", "queued"]
    assert resumed.steps[0].generation == 2 and resumed.steps[1].generation == 1
    retry = claim(state, run.run_id, "investigation-execute-2")
    assert retry.step_id == first.step_id and retry.generation == 2


def test_dependency_failure_skips_derived_step_and_summary_says_unanswered(tmp_path):
    state = initialized_state(tmp_path)
    run = start(state, approve(state))
    first = claim(state, run.run_id)
    complete(state, first, StepOutcome(state="failed", error_code="SOURCE_READ_FAILED"))
    second = claim(state, run.run_id)
    complete(
        state,
        second,
        StepOutcome(state="succeeded", observations=[group("Café", "3", "08", "Atlántico")]),
    )
    assert claim(state, run.run_id) is None
    with state.read(read()) as session:
        done = session.investigations.run(run.run_id, read())
        summary = session.investigations.summary(run.run_id, read())
    assert done.state == "partial"
    assert [step.state for step in done.steps] == ["failed", "succeeded", "skipped"]
    statuses = {item.item_id: item.status for item in summary.unanswered}
    assert statuses["step-decision-crop-supply-05"] == "sin_respuesta"
    assert statuses["step-comparison-crop-supply"] == "sin_respuesta"


def test_channel_refusals_persist_with_the_plan_and_summary_says_no_capability(tmp_path):
    state = initialized_state(tmp_path)
    scope = {
        **SCOPE,
        "question": "Compara la producción agrícola y las compras públicas de Antioquia frente a "
        "Atlántico",
        "buyer_channel": "private_businesses",
    }
    investigation = approve(state, scope, key="investigation-channel")
    plan = investigation.plan.plan
    assert plan.answerability.verdict == "not_answerable_with_current_sources"
    assert [step.step_id for step in plan.steps] == [
        "decision-crop-supply-05",
        "decision-crop-supply-08",
        "comparison-crop-supply",
    ]
    refused = [
        item.item_id for item in plan.unsupported if item.disposition == "channel_incompatible"
    ]
    assert refused == [
        "channel-procurement_stage_lookup",
        "channel-decision-procurement-methods",
        "channel-decision-procurement-sectors",
    ]
    with state.read(read()) as session:
        reopened = session.investigations.get(investigation.investigation_id, read())
    assert reopened.plan.sha256 == investigation.plan.sha256
    assert reopened.plan.plan.answerability == plan.answerability
    run = start(state, investigation, "investigation-channel-start")
    for _ in range(2):
        claimed = claim(state, run.run_id, "investigation-channel-execute")
        complete(
            state,
            claimed,
            StepOutcome(state="failed", error_code="SOURCE_READ_FAILED"),
            "investigation-channel-execute",
        )
    assert claim(state, run.run_id, "investigation-channel-execute") is None
    with state.read(read()) as session:
        summary = session.investigations.summary(run.run_id, read())
    statuses = {item.item_id: item.status for item in summary.unanswered}
    assert {statuses[item] for item in refused} == {"sin_capacidad_aprobada"}


def test_attach_is_tenant_scoped_immutable_and_replayable(tmp_path):
    state = initialized_state(tmp_path)
    case = create_case(state)
    run = start(state, approve(state))
    first = claim(state, run.run_id)
    done = complete(
        state, first, StepOutcome(state="succeeded", observations=[group("Café", "10")])
    )
    with state.read(read()) as session:
        item = session.investigations.observations(run.run_id, read()).items[0]
    body = AttachEvidence(
        case_id=case.case_id,
        expected_case_revision=case.revision,
        observation_ids=[item.observation_id],
    )
    ctx = mutation(key="investigation-attach")
    with state.write(ctx) as session:
        receipt = session.investigations.attach(run.run_id, body, ctx)
    assert receipt.case_revision == case.revision + 1
    with state.write(ctx) as session:
        assert session.investigations.attach(run.run_id, body, ctx) == receipt
    with state.read(read()) as session:
        work = session.workflows.get(case.case_id, read())
        attachments = session.investigations.attachments(run.run_id, read()).items
    evidence = next(entry for entry in work.evidence if entry.kind == "investigation")
    assert evidence.sha256 == receipt.attached[0].evidence_sha256
    assert evidence.payload["reference"]["observation_sha256"] == item.sha256
    assert evidence.payload["observation"]["locator"]["record"] == "group:05:Café"
    assert attachments[0].case_revision == work.revision and done.run_id == run.run_id
    ctx = mutation(key="investigation-attach-again")
    with state.write(ctx) as session, pytest.raises(ContractViolation):
        session.investigations.attach(
            run.run_id, body.model_copy(update={"expected_case_revision": work.revision}), ctx
        )
    other = mutation(tenant="tenant-b", principal="admin-b", key="investigation-attach-b")
    with state.write(other) as session, pytest.raises(NotFound):
        session.investigations.attach(run.run_id, body, other)


def test_roles_internal_tickets_and_revoked_creator(tmp_path):
    state = initialized_state(tmp_path)
    ctx = mutation(key="issue-viewer")
    with state.write(ctx) as session:
        viewer = session.principals.create_api_client(
            CreateApiClientRequest(tenant_id="tenant-a", display_name="Viewer", roles=["viewer"]),
            ctx,
        )
        analyst = session.principals.create_api_client(
            CreateApiClientRequest(tenant_id="tenant-a", display_name="Analyst", roles=["analyst"]),
            ctx.model_copy(update={"idempotency_key": "issue-analyst"}),
        )
    viewer_id, analyst_id = viewer.client.api_client_id, analyst.client.api_client_id
    with pytest.raises(Forbidden):
        approve(state, key="viewer-create", principal=viewer_id)
    investigation = approve(state, key="analyst-create", principal=analyst_id)
    with state.read(read(principal=viewer_id)) as session:
        assert session.investigations.get(investigation.investigation_id, read(principal=viewer_id))
    ctx = mutation(key="analyst-start", principal=analyst_id)
    with state.write(ctx) as session:
        run = session.investigations.start(
            investigation.investigation_id,
            StartRun(plan_version=1, plan_sha256=investigation.plan.sha256),
            ctx,
        )
    internal = MutationContext(
        trace_id="trace-test",
        principal_id="report-callback",
        tenant_id=None,
        purpose_code="investigation_execution",
        idempotency_key="internal-due",
    )
    with state.write(internal) as session:
        page = session.investigations.due(internal)
        ticket = page.items[0]
        owner = session.investigations.authorize_ticket(ticket, internal)
    assert ticket == InvestigationTicket(run_id=run.run_id, step_id=run.steps[0].step_id, attempt=1)
    assert (owner.principal_id, owner.tenant_id) == (analyst_id, "tenant-a")
    with pytest.raises(Forbidden):
        with state.write(mutation(key="tenant-due")) as session:
            session.investigations.due(mutation(key="tenant-due"))
    stale = InvestigationTicket(run_id=run.run_id, step_id=run.steps[1].step_id, attempt=1)
    ctx = owner.model_copy(update={"idempotency_key": "owner-claim"})
    with state.write(ctx) as session:
        assert (
            session.investigations.claim(run.run_id, ctx, executor="p21_dagster", ticket=stale)
            is None
        )
    revoke = mutation(key="revoke-analyst")
    with state.write(revoke) as session:
        session.principals.revoke_api_client(analyst_id, revoke)
    with state.write(
        internal.model_copy(update={"idempotency_key": "internal-revoked"})
    ) as session:
        assert (
            session.investigations.authorize_ticket(
                ticket, internal.model_copy(update={"idempotency_key": "internal-revoked"})
            )
            is None
        )
    with state.read(read()) as session:
        stopped = session.investigations.run(run.run_id, read())
    assert stopped.state == "cancelled"
    assert {step.error_code for step in stopped.steps} == {"RUN_AUTHORIZER_REVOKED"}


def test_scheduler_recovers_expired_leases_and_fails_exhausted_steps_visibly(tmp_path):
    state = initialized_state(tmp_path)
    run = start(state, approve(state))
    internal = MutationContext(
        trace_id="trace-test",
        principal_id="report-callback",
        tenant_id=None,
        purpose_code="investigation_execution",
        idempotency_key="internal-due-recovery",
    )
    for attempt in (1, 2, 3):
        with state.write(internal) as session:
            ticket = session.investigations.due(internal).items[0]
        assert (ticket.step_id, ticket.attempt) == ("decision-crop-supply-05", attempt)
        assert (
            claim(state, run.run_id, f"scheduler-claim-{attempt}", "p21_dagster", ticket).attempt
            == attempt
        )
        state._clock.value += timedelta(seconds=301)  # the worker dies holding the lease
    with state.write(internal) as session:
        page = session.investigations.due(internal)
    assert [(item.step_id, item.attempt) for item in page.items] == [("decision-crop-supply-08", 1)]
    with state.read(read()) as session:
        value = session.investigations.run(run.run_id, read())
    assert value.steps[0].state == "failed" and value.steps[0].error_code == "ATTEMPT_LIMIT"
    assert value.state == "running"
    assert [event.event_type for event in value.events].count("step_lease_expired") == 3
