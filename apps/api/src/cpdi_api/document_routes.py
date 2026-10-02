"""Private document intake, extraction review, declared ownership and processing callbacks."""

# FastAPI dependencies are evaluated once during registration.
# ruff: noqa: B008

from __future__ import annotations

import hashlib
import secrets
from collections.abc import Callable

from fastapi import Depends, Query, Request
from fastapi.responses import JSONResponse, Response
from starlette.concurrency import run_in_threadpool

from cpdi_api.security import require_idempotency
from cpdi_contracts import (
    ContractViolation,
    DependencyUnavailable,
    MutationContext,
    Principal,
    canonical_json_hash,
)
from cpdi_contracts.documents import (
    MEDIA_EXTENSIONS,
    CorrectExtraction,
    DeleteDocument,
    DocumentHistory,
    DocumentOperation,
    DocumentPage,
    DocumentServiceConfiguration,
    DocumentView,
    DocumentWorkPoll,
    DocumentWorkReceipt,
    DocumentWorkTicket,
    DocumentWorkTicketPage,
    ExtractionPage,
    ExtractionView,
    PageText,
    RecordExtraction,
    RescanDocument,
    ReviewExtraction,
)
from cpdi_contracts.ownership import (
    CreateOwnership,
    OwnershipPage,
    OwnershipRevision,
    OwnershipSummary,
    ReviewOwnership,
    ReviseOwnership,
    ValidateOwnership,
    ownership_summary,
)

_ID = r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,159}$"
UPLOAD_PATHS = frozenset({"/v1/documents", "/v1/submissions/current/documents"})
MULTIPART_BODY = {
    "requestBody": {
        "required": True,
        "content": {
            "multipart/form-data": {
                "schema": {
                    "type": "object",
                    "required": ["case_id", "provenance", "file"],
                    "properties": {
                        "case_id": {"type": "string", "pattern": _ID},
                        "provenance": {
                            "type": "string",
                            "enum": ["customer_record", "counterparty_declaration"],
                        },
                        "file": {"type": "string", "format": "binary"},
                    },
                }
            }
        },
    }
}


def private(value, status=200):
    payload = value.model_dump(mode="json") if hasattr(value, "model_dump") else value
    return JSONResponse(
        payload,
        status_code=status,
        headers={"Cache-Control": "no-store, private", "Referrer-Policy": "no-referrer"},
    )


def closed_query(request: Request, allowed=()):
    if set(request.query_params) - set(allowed) or len(request.query_params.multi_items()) != len(
        request.query_params
    ):
        raise ContractViolation("Unknown document query.", code="DOCUMENT_QUERY_INVALID")


def upload_digest(action: str, **body) -> str:
    return canonical_json_hash({"action": action, "body": body})


async def store_upload(services, context, received, reserve: Callable, bind: Callable, digest):
    """Reserve, store and commit one received file, compensating every failure path."""
    documents = services.tenant_documents
    store = documents.require_store()

    def reservation():
        with services.application_state.write(context) as session:
            replay = session.documents.upload_replay(digest, context, actor=context.principal_id)
            if replay is not None:
                return replay, None
            binding = reserve(session)
            return None, session.documents.reserve(
                binding,
                received.sha256,
                received.size,
                received.media_type,
                store.reference,
                context,
            )

    replay, reserved = await run_in_threadpool(reservation)
    if replay is not None:
        return replay
    upload_id, _, stored = reserved

    def compensate():
        try:
            store.purge(stored)
        except Exception:
            return  # The retained reservation is reconciled by the P21 abandon step.
        with services.application_state.write(context) as session:
            session.documents.discard_reservation(upload_id)

    try:
        await run_in_threadpool(store.put, received.path, stored, received.media_type)
    except BaseException:
        await run_in_threadpool(compensate)
        raise DependencyUnavailable(
            "The document could not be stored; nothing was recorded.",
            code="DOCUMENT_STORAGE_FAILED",
        ) from None

    def commit():
        with services.application_state.write(context) as session:
            return session.documents.commit_upload(
                upload_id,
                bind(session),
                received.display_name,
                digest,
                context,
                scanner_configured=documents.scanner is not None,
            )

    try:
        view, duplicate = await run_in_threadpool(commit)
    except BaseException:
        await run_in_threadpool(compensate)
        raise
    if duplicate:
        await run_in_threadpool(compensate)
    return view


def register_document_routes(app, services, security):
    reader = security.require("case:read", resource_type="tenant_document")
    writer = security.require("case:write", resource_type="tenant_document")
    reviewer = security.require("case:review", resource_type="tenant_document")
    lifecycle = security.require("case:lifecycle", resource_type="tenant_document")

    def configured():
        if services.tenant_documents is None:
            raise DependencyUnavailable(
                "Document intake is not configured.", code="DOCUMENT_STORAGE_NOT_CONFIGURED"
            )
        return services.tenant_documents

    def mutation(request, principal, key):
        return security.mutation_context(request, principal, key, purpose_code="private_documents")

    def read(request, principal):
        return security.read_context(request, principal, purpose_code="private_documents")

    @app.get(
        "/v1/documents/config",
        response_model=DocumentServiceConfiguration,
        operation_id="documents.config",
    )
    def config(request: Request, principal: Principal = Depends(reader)):
        closed_query(request)
        documents = services.tenant_documents
        return private(
            DocumentServiceConfiguration(
                storage_configured=bool(documents and documents.store is not None),
                scanner_configured=bool(documents and documents.scanner is not None),
                portal_configured=bool(documents and documents.portal is not None),
            )
        )

    @app.get("/v1/documents", response_model=DocumentPage, operation_id="documents.list")
    def listing(
        request: Request,
        case_id: str = Query(pattern=_ID),
        cursor: str = Query("", max_length=160),
        limit: int = Query(20, ge=1, le=50),
        principal: Principal = Depends(reader),
    ):
        closed_query(request, {"case_id", "cursor", "limit"})
        ctx = read(request, principal)
        with services.application_state.read(ctx) as session:
            return private(session.documents.list(case_id, ctx, after=cursor, limit=limit))

    @app.post(
        "/v1/documents",
        status_code=201,
        response_model=DocumentView,
        operation_id="documents.upload",
        openapi_extra=MULTIPART_BODY,
    )
    async def upload(
        request: Request,
        principal: Principal = Depends(writer),
        key: str = Depends(require_idempotency),
    ):
        closed_query(request)
        documents = configured()
        documents.require_store()
        ctx = mutation(request, principal, key)
        async with documents.intake.receive(request, frozenset({"case_id", "provenance"})) as item:
            case_id, provenance = item.fields["case_id"], item.fields["provenance"]
            if provenance not in {"customer_record", "counterparty_declaration"}:
                raise ContractViolation("Choose the document origin.", code="UPLOAD_FIELD_INVALID")
            digest = upload_digest(
                "document.upload",
                case_id=case_id,
                provenance=provenance,
                sha256=item.sha256,
                size_bytes=item.size,
                media_type=item.media_type,
            )

            def bind(session):
                return session.documents.tenant_binding(case_id, provenance, ctx)

            view = await store_upload(services, ctx, item, bind, bind, digest)
        return private(view, 201)

    @app.get(
        "/v1/document-operations/{key}",
        response_model=DocumentOperation,
        operation_id="documents.operation",
    )
    def operation(
        key: str,
        request: Request,
        request_sha256: str = Query(pattern=r"^[a-f0-9]{64}$"),
        principal: Principal = Depends(reader),
    ):
        closed_query(request, {"request_sha256"})
        ctx = read(request, principal)
        with services.application_state.read(ctx) as session:
            return private(session.documents.operation(key, request_sha256, ctx))

    @app.get(
        "/v1/documents/{document_id}", response_model=DocumentView, operation_id="documents.get"
    )
    def get(
        document_id: str,
        request: Request,
        revision: int | None = Query(None, ge=1),
        principal: Principal = Depends(reader),
    ):
        closed_query(request, {"revision"})
        ctx = read(request, principal)
        with services.application_state.read(ctx) as session:
            return private(session.documents.get(document_id, ctx, revision))

    @app.get(
        "/v1/documents/{document_id}/history",
        response_model=DocumentHistory,
        operation_id="documents.history",
    )
    def history(
        document_id: str,
        request: Request,
        before: int | None = Query(None, ge=1),
        limit: int = Query(20, ge=1, le=50),
        principal: Principal = Depends(reader),
    ):
        closed_query(request, {"before", "limit"})
        ctx = read(request, principal)
        with services.application_state.read(ctx) as session:
            return private(session.documents.history(document_id, ctx, before=before, limit=limit))

    @app.get(
        "/v1/documents/{document_id}/pages/{page_number}",
        response_model=PageText,
        operation_id="documents.page",
    )
    def page(
        document_id: str, page_number: int, request: Request, principal: Principal = Depends(reader)
    ):
        closed_query(request)
        ctx = read(request, principal)
        with services.application_state.read(ctx) as session:
            return private(session.documents.page(document_id, page_number, ctx))

    @app.get("/v1/documents/{document_id}/content", operation_id="documents.content")
    def content(document_id: str, request: Request, principal: Principal = Depends(reader)):
        closed_query(request)
        store = configured().require_store()
        access = security.mutation_context(
            request,
            principal,
            "document-access-" + secrets.token_urlsafe(18),
            purpose_code="private_documents",
        )
        with services.application_state.write(access) as session:
            value = session.documents.record_access(document_id, access)
        with store.open(value.object) as reader_stream:
            body = reader_stream.read(value.object.size_bytes + 1)
        if (
            len(body) != value.object.size_bytes
            or hashlib.sha256(body).hexdigest() != value.object.sha256
        ):
            raise DependencyUnavailable(
                "Stored document failed verification.", code="DOCUMENT_INTEGRITY_FAILED"
            )
        filename = f"documento-{value.document_id}{MEDIA_EXTENSIONS[value.media_type][0]}"
        return Response(
            body,
            media_type=value.media_type,
            headers={
                "Cache-Control": "no-store, private",
                "Referrer-Policy": "no-referrer",
                "Content-Disposition": f'attachment; filename="{filename}"',
                "Content-Security-Policy": "sandbox; default-src 'none'",
                "X-Content-Type-Options": "nosniff",
                "ETag": f'"{value.object.sha256}"',
            },
        )

    @app.post(
        "/v1/documents/{document_id}/rescan",
        response_model=DocumentView,
        operation_id="documents.rescan",
    )
    def rescan(
        document_id: str,
        body: RescanDocument,
        request: Request,
        principal: Principal = Depends(writer),
        key: str = Depends(require_idempotency),
    ):
        closed_query(request)
        documents = configured()
        if documents.scanner is None:
            raise DependencyUnavailable(
                "The malware scanner is not configured.", code="SCANNER_NOT_CONFIGURED"
            )
        ctx = mutation(request, principal, key)
        with services.application_state.write(ctx) as session:
            return private(session.documents.rescan(document_id, body, ctx))

    @app.post(
        "/v1/documents/{document_id}/delete",
        response_model=DocumentView,
        operation_id="documents.delete",
    )
    def delete(
        document_id: str,
        body: DeleteDocument,
        request: Request,
        principal: Principal = Depends(lifecycle),
        key: str = Depends(require_idempotency),
    ):
        closed_query(request)
        documents = configured()
        ctx = mutation(request, principal, key)
        with services.application_state.write(ctx) as session:
            session.documents.request_deletion(document_id, body, ctx)
        # Completing the purge is best effort here; P21 retries a pending receipt.
        documents.processor.purge_now(document_id, ctx)
        with services.application_state.read(read(request, principal)) as session:
            return private(session.documents.get(document_id, read(request, principal)))

    @app.get("/v1/extractions", response_model=ExtractionPage, operation_id="extractions.list")
    def extractions(
        request: Request,
        case_id: str | None = Query(None, pattern=_ID),
        document_id: str | None = Query(None, pattern=_ID),
        cursor: str = Query("", max_length=160),
        limit: int = Query(20, ge=1, le=50),
        principal: Principal = Depends(reader),
    ):
        closed_query(request, {"case_id", "document_id", "cursor", "limit"})
        ctx = read(request, principal)
        with services.application_state.read(ctx) as session:
            return private(
                session.documents.extractions(
                    ctx, case_id=case_id, document_id=document_id, after=cursor, limit=limit
                )
            )

    @app.post(
        "/v1/extractions",
        status_code=201,
        response_model=ExtractionView,
        operation_id="extractions.record",
    )
    def record(
        body: RecordExtraction,
        request: Request,
        principal: Principal = Depends(writer),
        key: str = Depends(require_idempotency),
    ):
        closed_query(request)
        ctx = mutation(request, principal, key)
        with services.application_state.write(ctx) as session:
            return private(session.documents.record_extraction(body, ctx), 201)

    @app.get(
        "/v1/extractions/{extraction_id}",
        response_model=ExtractionView,
        operation_id="extractions.get",
    )
    def extraction(
        extraction_id: str,
        request: Request,
        revision: int | None = Query(None, ge=1),
        principal: Principal = Depends(reader),
    ):
        closed_query(request, {"revision"})
        ctx = read(request, principal)
        with services.application_state.read(ctx) as session:
            return private(session.documents.get_extraction(extraction_id, ctx, revision))

    @app.get(
        "/v1/extractions/{extraction_id}/history",
        response_model=ExtractionPage,
        operation_id="extractions.history",
    )
    def extraction_history(
        extraction_id: str,
        request: Request,
        before: int | None = Query(None, ge=1),
        limit: int = Query(20, ge=1, le=50),
        principal: Principal = Depends(reader),
    ):
        closed_query(request, {"before", "limit"})
        ctx = read(request, principal)
        with services.application_state.read(ctx) as session:
            return private(
                session.documents.extraction_history(extraction_id, ctx, before=before, limit=limit)
            )

    @app.post(
        "/v1/extractions/{extraction_id}/correct",
        response_model=ExtractionView,
        operation_id="extractions.correct",
    )
    def correct(
        extraction_id: str,
        body: CorrectExtraction,
        request: Request,
        principal: Principal = Depends(writer),
        key: str = Depends(require_idempotency),
    ):
        closed_query(request)
        ctx = mutation(request, principal, key)
        with services.application_state.write(ctx) as session:
            return private(session.documents.correct_extraction(extraction_id, body, ctx))

    @app.post(
        "/v1/extractions/{extraction_id}/review",
        response_model=ExtractionView,
        operation_id="extractions.review",
    )
    def review(
        extraction_id: str,
        body: ReviewExtraction,
        request: Request,
        principal: Principal = Depends(reviewer),
        key: str = Depends(require_idempotency),
    ):
        closed_query(request)
        ctx = mutation(request, principal, key)
        with services.application_state.write(ctx) as session:
            return private(session.documents.review_extraction(extraction_id, body, ctx))

    @app.get("/v1/ownership", response_model=OwnershipPage, operation_id="ownership.list")
    def ownership_list(
        request: Request,
        case_id: str = Query(pattern=_ID),
        cursor: str = Query("", max_length=160),
        limit: int = Query(20, ge=1, le=50),
        principal: Principal = Depends(reader),
    ):
        closed_query(request, {"case_id", "cursor", "limit"})
        ctx = read(request, principal)
        with services.application_state.read(ctx) as session:
            return private(session.ownership.list(case_id, ctx, after=cursor, limit=limit))

    @app.post(
        "/v1/ownership",
        status_code=201,
        response_model=OwnershipRevision,
        operation_id="ownership.create",
    )
    def ownership_create(
        body: CreateOwnership,
        request: Request,
        principal: Principal = Depends(writer),
        key: str = Depends(require_idempotency),
    ):
        closed_query(request)
        ctx = mutation(request, principal, key)
        with services.application_state.write(ctx) as session:
            return private(session.ownership.create(body, ctx), 201)

    @app.post(
        "/v1/ownership/validate",
        response_model=OwnershipSummary,
        operation_id="ownership.validate",
    )
    def ownership_validate(
        body: ValidateOwnership, request: Request, principal: Principal = Depends(reader)
    ):
        closed_query(request)
        try:
            return private(ownership_summary(body.table))
        except ValueError as error:
            raise ContractViolation("Ownership table is inconsistent.", code=str(error)) from None

    @app.get(
        "/v1/ownership/{declaration_id}",
        response_model=OwnershipRevision,
        operation_id="ownership.get",
    )
    def ownership_get(
        declaration_id: str,
        request: Request,
        revision: int | None = Query(None, ge=1),
        principal: Principal = Depends(reader),
    ):
        closed_query(request, {"revision"})
        ctx = read(request, principal)
        with services.application_state.read(ctx) as session:
            return private(session.ownership.get(declaration_id, ctx, revision))

    @app.get(
        "/v1/ownership/{declaration_id}/history",
        response_model=OwnershipPage,
        operation_id="ownership.history",
    )
    def ownership_history(
        declaration_id: str,
        request: Request,
        before: int | None = Query(None, ge=1),
        limit: int = Query(20, ge=1, le=50),
        principal: Principal = Depends(reader),
    ):
        closed_query(request, {"before", "limit"})
        ctx = read(request, principal)
        with services.application_state.read(ctx) as session:
            return private(
                session.ownership.history(declaration_id, ctx, before=before, limit=limit)
            )

    @app.post(
        "/v1/ownership/{declaration_id}/revise",
        response_model=OwnershipRevision,
        operation_id="ownership.revise",
    )
    def ownership_revise(
        declaration_id: str,
        body: ReviseOwnership,
        request: Request,
        principal: Principal = Depends(writer),
        key: str = Depends(require_idempotency),
    ):
        closed_query(request)
        ctx = mutation(request, principal, key)
        with services.application_state.write(ctx) as session:
            return private(session.ownership.revise(declaration_id, body, ctx))

    @app.post(
        "/v1/ownership/{declaration_id}/review",
        response_model=OwnershipRevision,
        operation_id="ownership.review",
    )
    def ownership_review(
        declaration_id: str,
        body: ReviewOwnership,
        request: Request,
        principal: Principal = Depends(reviewer),
        key: str = Depends(require_idempotency),
    ):
        closed_query(request)
        ctx = mutation(request, principal, key)
        with services.application_state.write(ctx) as session:
            return private(session.ownership.review(declaration_id, body, ctx))


def register_internal_document_routes(app, services, verify_callback):
    def context(request, run_id, body):
        if request.query_params:
            raise ContractViolation(
                "Document callback query is not supported.", code="DOCUMENT_QUERY_INVALID"
            )
        return MutationContext(
            trace_id=request.state.trace_id,
            principal_id="dagster-callback",
            tenant_id=None,
            purpose_code="document_processing",
            idempotency_key="document:"
            + canonical_json_hash([run_id, body.model_dump(mode="json")]),
        )

    def configured():
        if services.tenant_documents is None:
            raise DependencyUnavailable(
                "Document processing is not configured.", code="DOCUMENTS_DISABLED"
            )
        return services.tenant_documents

    def poll(ctx, body):
        with services.application_state.write(ctx) as session:
            session.kyb.reconcile_expired(ctx)
            return session.documents.due(ctx, limit=body.limit, cursor=body.cursor)

    @app.post(
        "/internal/v1/documents:due",
        response_model=DocumentWorkTicketPage,
        operation_id="callbacks.documents.due",
        include_in_schema=False,
    )
    async def due(body: DocumentWorkPoll, request: Request, run_id: str = Depends(verify_callback)):
        configured()
        return await run_in_threadpool(poll, context(request, run_id, body), body)

    @app.post(
        "/internal/v1/documents:execute",
        response_model=DocumentWorkReceipt,
        operation_id="callbacks.documents.execute",
        include_in_schema=False,
    )
    async def execute(
        body: DocumentWorkTicket, request: Request, run_id: str = Depends(verify_callback)
    ):
        return await configured().processor.execute(body, context(request, run_id, body))


__all__ = [
    "UPLOAD_PATHS",
    "private",
    "register_document_routes",
    "register_internal_document_routes",
    "store_upload",
    "upload_digest",
]
