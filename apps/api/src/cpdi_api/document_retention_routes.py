"""Explicit submitted-document retention, using existing durable document receipts."""

# FastAPI dependencies are evaluated once during registration.
# ruff: noqa: B008

from fastapi import Depends, Query, Request

from cpdi_api.document_routes import closed_query, private
from cpdi_api.security import require_idempotency
from cpdi_contracts import Principal
from cpdi_contracts.document_retention import DocumentRetentionPlan, RetireSubmittedDocument
from cpdi_contracts.documents import DocumentOperation, DocumentPage, DocumentView


def register_document_retention_routes(app, services, security):
    manager = security.require("case:lifecycle", resource_type="case")

    @app.get(
        "/v1/lifecycle/cases/{case_id}/documents",
        response_model=DocumentPage,
        operation_id="document_retention.documents",
    )
    def documents(
        case_id: str,
        request: Request,
        after: str = Query("", max_length=160),
        limit: int = Query(20, ge=1, le=50),
        principal: Principal = Depends(manager),
    ):
        closed_query(request, ("after", "limit"))
        ctx = security.read_context(request, principal)
        with services.application_state.read(ctx) as session:
            return private(
                session.document_retention.documents(case_id, ctx, after=after, limit=limit)
            )

    @app.get(
        "/v1/lifecycle/documents/{document_id}",
        response_model=DocumentView,
        operation_id="document_retention.metadata",
    )
    def metadata(
        document_id: str,
        request: Request,
        revision: int | None = Query(None, ge=1),
        principal: Principal = Depends(manager),
    ):
        closed_query(request, ("revision",))
        ctx = security.read_context(request, principal)
        with services.application_state.read(ctx) as session:
            return private(session.document_retention.metadata(document_id, ctx, revision))

    @app.get(
        "/v1/lifecycle/documents/{document_id}/retention-plan",
        response_model=DocumentRetentionPlan,
        operation_id="document_retention.plan",
    )
    def plan(document_id: str, request: Request, principal: Principal = Depends(manager)):
        closed_query(request)
        ctx = security.read_context(request, principal)
        with services.application_state.read(ctx) as session:
            return private(session.document_retention.plan(document_id, ctx))

    @app.post(
        "/v1/lifecycle/documents/{document_id}/retire",
        response_model=DocumentView,
        operation_id="document_retention.retire",
    )
    def retire(
        document_id: str,
        body: RetireSubmittedDocument,
        request: Request,
        principal: Principal = Depends(manager),
        key: str = Depends(require_idempotency),
    ):
        closed_query(request)
        ctx = security.mutation_context(request, principal, key, purpose_code="private_lifecycle")
        with services.application_state.write(ctx) as session:
            value = session.document_retention.retire(document_id, body, ctx)
        if services.tenant_documents is not None:
            # P03 I/O remains outside SQLite. The durable queue retains failures/retries.
            services.tenant_documents.processor.purge_now(document_id, ctx)
        # Replay/readback binds the original admission, never a mutable latest revision.
        return private(value)

    @app.get(
        "/v1/lifecycle/document-operations/{operation_key}",
        response_model=DocumentOperation,
        operation_id="document_retention.operation",
    )
    def operation(
        operation_key: str,
        request: Request,
        request_sha256: str = Query(..., pattern=r"^[a-f0-9]{64}$"),
        principal: Principal = Depends(manager),
    ):
        closed_query(request, ("request_sha256",))
        ctx = security.read_context(request, principal)
        with services.application_state.read(ctx) as session:
            return private(session.document_retention.operation(operation_key, request_sha256, ctx))
