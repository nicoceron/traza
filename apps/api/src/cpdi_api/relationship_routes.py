"""Private case relationship commands through the existing workflow owner."""
# ruff: noqa: B008

from fastapi import Depends, Query, Request
from fastapi.responses import JSONResponse

from cpdi_api.security import require_idempotency
from cpdi_contracts import ContractViolation, Principal
from cpdi_contracts.relationship_assertions import (
    RecordRelationship,
    RelationshipView,
    ReviewRelationship,
    WithdrawRelationship,
)
from cpdi_contracts.workflows import WorkRevision


def _query(request, allowed):
    if set(request.query_params) - allowed or len(request.query_params.multi_items()) != len(
        request.query_params
    ):
        raise ContractViolation("Unknown or repeated query.", code="QUERY_PARAMETER_INVALID")


def _private(value):
    return JSONResponse(
        value.model_dump(mode="json"), headers={"Cache-Control": "no-store, private"}
    )


def register_relationship_routes(app, services, security):
    reader = security.require("case:read", resource_type="case")
    writer = security.require("case:write", resource_type="case")

    @app.get(
        "/v1/workflows/{case_id}/relationships",
        response_model=RelationshipView,
        operation_id="workflows.relationships",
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
            return _private(session.workflows.relationship_assertions(case_id, context, revision))

    @app.post(
        "/v1/workflows/{case_id}/relationships",
        response_model=WorkRevision,
        operation_id="workflows.relationship_record",
    )
    def record(
        case_id: str,
        body: RecordRelationship,
        request: Request,
        principal: Principal = Depends(writer),
        key: str = Depends(require_idempotency),
    ):
        _query(request, set())
        context = security.mutation_context(
            request, principal, key, purpose_code="private_workflow"
        )
        with services.application_state.write(context) as session:
            return _private(session.workflows.record_relationship(case_id, body, context))

    @app.post(
        "/v1/workflows/{case_id}/relationships/{assertion_id}/review",
        response_model=WorkRevision,
        operation_id="workflows.relationship_review",
    )
    def review(
        case_id: str,
        assertion_id: str,
        body: ReviewRelationship,
        request: Request,
        principal: Principal = Depends(writer),
        key: str = Depends(require_idempotency),
    ):
        _query(request, set())
        context = security.mutation_context(
            request, principal, key, purpose_code="private_workflow"
        )
        with services.application_state.write(context) as session:
            return _private(
                session.workflows.review_relationship(case_id, assertion_id, body, context)
            )

    @app.post(
        "/v1/workflows/{case_id}/relationships/{assertion_id}/withdraw",
        response_model=WorkRevision,
        operation_id="workflows.relationship_withdraw",
    )
    def withdraw(
        case_id: str,
        assertion_id: str,
        body: WithdrawRelationship,
        request: Request,
        principal: Principal = Depends(writer),
        key: str = Depends(require_idempotency),
    ):
        _query(request, set())
        context = security.mutation_context(
            request, principal, key, purpose_code="private_workflow"
        )
        with services.application_state.write(context) as session:
            return _private(
                session.workflows.review_relationship(
                    case_id, assertion_id, body, context, withdraw=True
                )
            )
