"""Citation-bound human commercial assessments inside ordinary workflow ownership."""
# ruff: noqa: B008

from fastapi import Depends, Query, Request

from cpdi_api.security import require_idempotency
from cpdi_contracts import ContractViolation, Principal
from cpdi_contracts.commercial_assessments import (
    CommercialAssessmentView,
    RecordCommercialAssessment,
)
from cpdi_contracts.workflows import WorkRevision


def _query(request, allowed):
    keys = list(request.query_params)
    if set(keys) - allowed or len(request.query_params.multi_items()) != len(keys):
        raise ContractViolation(
            "Unsupported or repeated query parameter.", code="QUERY_PARAMETER_INVALID"
        )


def register_commercial_assessment_routes(app, services, security):
    reader = security.require("case:read", resource_type="case")
    writer = security.require("case:write", resource_type="case")

    @app.get(
        "/v1/workflows/{case_id}/commercial-assessments",
        response_model=CommercialAssessmentView,
        operation_id="workflows.commercial_assessments",
    )
    def get(
        case_id: str,
        request: Request,
        revision: int = Query(..., ge=1),
        principal: Principal = Depends(reader),
    ):
        _query(request, {"revision"})
        context = security.read_context(request, principal, purpose_code="private_workflow")
        with services.application_state.read(context) as session:
            return session.workflows.commercial_assessments(case_id, context, revision)

    @app.post(
        "/v1/workflows/{case_id}/commercial-assessments",
        response_model=WorkRevision,
        operation_id="workflows.assess_commercial",
    )
    def record(
        case_id: str,
        body: RecordCommercialAssessment,
        request: Request,
        principal: Principal = Depends(writer),
        key: str = Depends(require_idempotency),
    ):
        _query(request, set())
        context = security.mutation_context(
            request, principal, key, purpose_code="private_workflow"
        )
        with services.application_state.write(context) as session:
            return session.workflows.assess_commercial(case_id, body, context)
