"""Finite case-owner assignment and actor-bound receipt recovery."""

# ruff: noqa: B008
from fastapi import Depends, Query, Request
from fastapi.responses import JSONResponse

from cpdi_api.security import require_idempotency
from cpdi_contracts import ContractViolation, Principal
from cpdi_contracts.case_assignment import (
    AssignmentInput,
    AssignmentPreview,
    AssignmentReceipt,
    ConfirmAssignment,
)


def register_case_assignment_routes(app, services, security):
    writer = security.require("case:write", resource_type="case_collection")

    def query(request, allowed=()):
        params = request.query_params
        if set(params) - set(allowed) or len(params) != len(params.multi_items()):
            raise ContractViolation(
                "Unknown or repeated assignment query.", code="REQUEST_VALIDATION_FAILED"
            )

    def private(value):
        return JSONResponse(
            value.model_dump(mode="json"), headers={"Cache-Control": "no-store, private"}
        )

    @app.post(
        "/v1/case-assignments/preview",
        response_model=AssignmentPreview,
        operation_id="case_assignments.preview",
    )
    def preview(request: Request, body: AssignmentInput, principal: Principal = Depends(writer)):
        query(request)
        context = security.read_context(request, principal, purpose_code="case_owner_assignment")
        with services.application_state.read(context) as session:
            return private(session.case_assignments.preview(body, context))

    @app.post(
        "/v1/case-assignments",
        response_model=AssignmentReceipt,
        operation_id="case_assignments.assign",
    )
    def assign(
        request: Request,
        body: ConfirmAssignment,
        principal: Principal = Depends(writer),
        key: str = Depends(require_idempotency),
    ):
        query(request)
        context = security.mutation_context(
            request, principal, key, purpose_code="case_owner_assignment"
        )
        with services.application_state.write(context) as session:
            return private(session.case_assignments.assign(body, context))

    @app.get(
        "/v1/case-assignment-operations/{key}",
        response_model=AssignmentReceipt,
        operation_id="case_assignments.operation",
    )
    def operation(
        key: str,
        request: Request,
        request_sha256: str = Query(pattern="^[a-f0-9]{64}$"),
        principal: Principal = Depends(writer),
    ):
        query(request, {"request_sha256"})
        context = security.read_context(request, principal, purpose_code="case_owner_assignment")
        with services.application_state.read(context) as session:
            return private(session.case_assignments.operation(key, request_sha256, context))
