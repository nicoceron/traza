"""Accountable finding review through the ordinary immutable workflow owner."""
# ruff: noqa: B008

from fastapi import Depends, Request

from cpdi_api.document_routes import closed_query, private
from cpdi_api.security import require_idempotency
from cpdi_contracts import Principal
from cpdi_contracts.review_escalations import ChangeEscalation, RequestEscalation
from cpdi_contracts.workflows import WorkRevision


def register_review_escalation_routes(app, services, security):
    writer = security.require("case:write", resource_type="case")

    @app.post(
        "/v1/workflows/{case_id}/review-escalations",
        response_model=WorkRevision,
        operation_id="workflows.escalation_request",
    )
    def request_review(
        case_id: str,
        body: RequestEscalation,
        request: Request,
        principal: Principal = Depends(writer),
        key: str = Depends(require_idempotency),
    ):
        closed_query(request)
        context = security.mutation_context(
            request, principal, key, purpose_code="private_workflow"
        )
        with services.application_state.write(context) as session:
            return private(session.workflows.request_escalation(case_id, body, context))

    @app.post(
        "/v1/workflows/{case_id}/review-escalations/{task_id}",
        response_model=WorkRevision,
        operation_id="workflows.escalation_change",
    )
    def change_review(
        case_id: str,
        task_id: str,
        body: ChangeEscalation,
        request: Request,
        principal: Principal = Depends(writer),
        key: str = Depends(require_idempotency),
    ):
        closed_query(request)
        context = security.mutation_context(
            request, principal, key, purpose_code="private_workflow"
        )
        with services.application_state.write(context) as session:
            return private(session.workflows.change_escalation(case_id, task_id, body, context))
