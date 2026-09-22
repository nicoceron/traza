"""Private identity assertions over source observations already retained in cases."""

# ruff: noqa: B008
from fastapi import Depends, Query, Request

from cpdi_api.security import require_idempotency
from cpdi_contracts import ContractViolation, Principal
from cpdi_contracts.identity_mapping import (
    CreateIdentityMapping,
    IdentityMappingHistory,
    IdentityMappingPage,
    IdentityMappingRevision,
    IdentityMappingView,
    ReplaceIdentityObservations,
    ReviewIdentityMapping,
)


def register_identity_mapping_routes(app, services, security):
    reader = security.require("case:read", resource_type="identity_mapping")
    writer = security.require("case:write", resource_type="identity_mapping")
    reviewer = security.require("identity:review", resource_type="identity_mapping")

    def query(request, allowed):
        if set(request.query_params) - set(allowed):
            raise ContractViolation(
                "Unknown identity mapping query.", code="IDENTITY_QUERY_INVALID"
            )

    def mutation(request, principal, key):
        return security.mutation_context(
            request, principal, key, purpose_code="identity_adjudication"
        )

    @app.get(
        "/v1/identity-mappings",
        response_model=IdentityMappingPage,
        operation_id="identity_mappings.list",
    )
    def mappings(
        request: Request,
        subject_case_id: str = Query(min_length=1, max_length=160),
        cursor: str = Query("", max_length=160),
        limit: int = Query(20, ge=1, le=20),
        principal: Principal = Depends(reader),
    ):
        query(request, {"subject_case_id", "cursor", "limit"})
        context = security.read_context(request, principal)
        with services.application_state.read(context) as session:
            return session.identity_mappings.list(
                subject_case_id, context, after=cursor, limit=limit
            )

    @app.post(
        "/v1/identity-mappings",
        response_model=IdentityMappingRevision,
        status_code=201,
        operation_id="identity_mappings.create",
    )
    def create(
        body: CreateIdentityMapping,
        request: Request,
        principal: Principal = Depends(writer),
        key: str = Depends(require_idempotency),
    ):
        query(request, set())
        context = mutation(request, principal, key)
        with services.application_state.write(context) as session:
            return session.identity_mappings.create(body, context)

    @app.get(
        "/v1/identity-mapping-operations/{operation_key}",
        response_model=IdentityMappingRevision,
        operation_id="identity_mappings.operation",
    )
    def operation(
        operation_key: str,
        request: Request,
        request_sha256: str = Query(pattern=r"^[a-f0-9]{64}$"),
        principal: Principal = Depends(reader),
    ):
        query(request, {"request_sha256"})
        context = security.read_context(request, principal)
        with services.application_state.read(context) as session:
            return session.identity_mappings.operation(operation_key, request_sha256, context)

    @app.get(
        "/v1/identity-mappings/{mapping_id}",
        response_model=IdentityMappingView,
        operation_id="identity_mappings.get",
    )
    def get(
        mapping_id: str,
        request: Request,
        revision: int | None = Query(None, ge=1),
        principal: Principal = Depends(reader),
    ):
        query(request, {"revision"})
        context = security.read_context(request, principal)
        with services.application_state.read(context) as session:
            return session.identity_mappings.view(mapping_id, context, revision)

    @app.get(
        "/v1/identity-mappings/{mapping_id}/history",
        response_model=IdentityMappingHistory,
        operation_id="identity_mappings.history",
    )
    def history(
        mapping_id: str,
        request: Request,
        before: int | None = Query(None, ge=1),
        limit: int = Query(20, ge=1, le=20),
        principal: Principal = Depends(reader),
    ):
        query(request, {"before", "limit"})
        context = security.read_context(request, principal)
        with services.application_state.read(context) as session:
            return session.identity_mappings.history(
                mapping_id, context, before=before, limit=limit
            )

    @app.get(
        "/v1/identity-mappings/{mapping_id}/conflicts",
        response_model=IdentityMappingPage,
        operation_id="identity_mappings.conflicts",
    )
    def conflicts(
        mapping_id: str,
        request: Request,
        cursor: str = Query("", max_length=160),
        limit: int = Query(20, ge=1, le=20),
        principal: Principal = Depends(reader),
    ):
        query(request, {"cursor", "limit"})
        context = security.read_context(request, principal)
        with services.application_state.read(context) as session:
            return session.identity_mappings.conflicts(
                mapping_id, context, after=cursor, limit=limit
            )

    @app.post(
        "/v1/identity-mappings/{mapping_id}/observations",
        response_model=IdentityMappingRevision,
        operation_id="identity_mappings.replace",
    )
    def observations(
        mapping_id: str,
        body: ReplaceIdentityObservations,
        request: Request,
        principal: Principal = Depends(writer),
        key: str = Depends(require_idempotency),
    ):
        query(request, set())
        context = mutation(request, principal, key)
        with services.application_state.write(context) as session:
            return session.identity_mappings.replace(mapping_id, body, context)

    @app.post(
        "/v1/identity-mappings/{mapping_id}/review",
        response_model=IdentityMappingRevision,
        operation_id="identity_mappings.review",
    )
    def review(
        mapping_id: str,
        body: ReviewIdentityMapping,
        request: Request,
        principal: Principal = Depends(reviewer),
        key: str = Depends(require_idempotency),
    ):
        query(request, set())
        context = mutation(request, principal, key)
        with services.application_state.write(context) as session:
            return session.identity_mappings.review(mapping_id, body, context)
