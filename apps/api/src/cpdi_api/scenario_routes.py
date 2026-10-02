"""Authenticated deterministic previews and retained, source-labeled scenarios."""

# ruff: noqa: B008
from datetime import UTC, datetime

from fastapi import Depends, Request

from cpdi_api.document_routes import closed_query, private
from cpdi_api.security import require_idempotency
from cpdi_contracts import Principal
from cpdi_contracts.scenario_comparison import (
    CompareRetainedScenarios,
    ReviseScenario,
    ScenarioComparison,
    ScenarioEditPreview,
)
from cpdi_contracts.scenarios import ScenarioRequest, ScenarioResult, evaluate_scenario
from cpdi_contracts.workflows import CreateScenarioWorkRequest, WorkEvidence, WorkRevision


def register_scenario_routes(app, services, security):
    reader = security.require("case:read", resource_type="case")
    creator = security.require("case:create", resource_type="case")
    writer = security.require("case:write", resource_type="case")

    @app.post(
        "/v1/scenarios/evaluate", response_model=ScenarioResult, operation_id="scenarios.evaluate"
    )
    def evaluate(body: ScenarioRequest, request: Request, principal: Principal = Depends(reader)):
        closed_query(request)
        return private(evaluate_scenario(body))

    @app.post(
        "/v1/scenarios", response_model=WorkRevision, status_code=201, operation_id="scenarios.save"
    )
    def save(
        body: CreateScenarioWorkRequest,
        request: Request,
        principal: Principal = Depends(creator),
        key: str = Depends(require_idempotency),
    ):
        from cpdi_contracts import canonical_json_hash

        closed_query(request)
        context = security.mutation_context(
            request, principal, key, purpose_code="private_workflow"
        )
        result = evaluate_scenario(body.scenario)
        payload = result.model_dump(mode="json")
        with services.application_state.write(context) as session:
            evidence = WorkEvidence(
                evidence_id=f"scenario-{result.sha256}",
                kind="scenario",
                source_identity=f"scenario:{body.scenario.template}",
                source_revision=result.input_sha256,
                payload=payload,
                sha256=canonical_json_hash(payload),
                complete=True,
                observed_at=datetime.now(UTC),
            )
            return private(session.workflows.create(body, [evidence], context), status=201)

    @app.post(
        "/v1/workflows/{case_id}/scenario-preview",
        response_model=ScenarioComparison,
        operation_id="scenarios.edit_preview",
    )
    def preview(
        case_id: str,
        body: ScenarioEditPreview,
        request: Request,
        principal: Principal = Depends(reader),
    ):
        closed_query(request)
        context = security.read_context(request, principal)
        with services.application_state.read(context) as session:
            return private(session.workflows.scenario_preview(case_id, body, context))

    @app.post(
        "/v1/workflows/{case_id}/scenario-comparison",
        response_model=ScenarioComparison,
        operation_id="scenarios.compare_retained",
    )
    def compare(
        case_id: str,
        body: CompareRetainedScenarios,
        request: Request,
        principal: Principal = Depends(reader),
    ):
        closed_query(request)
        context = security.read_context(request, principal)
        with services.application_state.read(context) as session:
            return private(session.workflows.scenario_comparison(case_id, body, context))

    @app.post(
        "/v1/workflows/{case_id}/scenario",
        response_model=WorkRevision,
        operation_id="scenarios.revise",
    )
    def revise(
        case_id: str,
        body: ReviseScenario,
        request: Request,
        principal: Principal = Depends(writer),
        key: str = Depends(require_idempotency),
    ):
        closed_query(request)
        context = security.mutation_context(
            request, principal, key, purpose_code="private_workflow"
        )
        with services.application_state.write(context) as session:
            return private(session.workflows.revise_scenario(case_id, body, context))
