"""Workspace search, the authorized case library and actor-private recoverable drafts."""

# ruff: noqa: B008
import re
from datetime import date

from fastapi import Depends, Query, Request
from fastapi.responses import JSONResponse
from pydantic import ValidationError
from starlette.concurrency import run_in_threadpool

from cpdi_api.security import require_idempotency
from cpdi_api.workspace_search import WorkspaceSearchService
from cpdi_contracts import ContractViolation, MutationContext, Principal, canonical_json_hash
from cpdi_contracts.workspace import (
    DiscardDraft,
    DraftPage,
    DraftPurgeRequest,
    DraftPurgeResult,
    DraftReceipt,
    DraftRecord,
    LibraryFilters,
    LibraryPage,
    SaveDraft,
    WorkspaceSearch,
)

_DRAFT_ID = r"^draft-[a-f0-9]{40}$"


def register_workspace_routes(app, services, security):
    searcher = security.require("search:read", resource_type="workspace_search")
    library_reader = security.require("case:read", resource_type="case_collection")
    draft_reader = security.require("case:read", resource_type="workspace_draft")
    draft_writer = security.require("case:write", resource_type="workspace_draft")
    search = WorkspaceSearchService(services)

    def query(request, allowed=()):
        values = request.query_params
        if set(values) - set(allowed) or len(values.multi_items()) != len(values):
            raise ContractViolation(
                "Unknown or repeated workspace query parameter.", code="WORKSPACE_QUERY_INVALID"
            )

    def private(value):
        return JSONResponse(
            value.model_dump(mode="json"), headers={"Cache-Control": "no-store, private"}
        )

    @app.get("/v1/search", response_model=WorkspaceSearch, operation_id="workspace.search")
    async def private_search(
        request: Request,
        text: str = Query(alias="query", min_length=2, max_length=120),
        principal: Principal = Depends(searcher),
    ):
        query(request, {"query"})
        context = security.read_context(request, principal, purpose_code="workspace_search")
        return private(await search.search(text.strip(), principal, context, private=True))

    @app.get(
        "/v1/search/public", response_model=WorkspaceSearch, operation_id="workspace.search_public"
    )
    async def public_search(
        request: Request,
        text: str = Query(alias="query", min_length=2, max_length=120),
        principal: Principal = Depends(searcher),
    ):
        # Public groups only: the tenant case library is never consulted here, even
        # when the gateway's service identity could read cases.
        query(request, {"query"})
        context = security.read_context(request, principal, purpose_code="public_workspace_search")
        result = await search.search(text.strip(), principal, context, private=False)
        return JSONResponse(result.model_dump(mode="json"), headers={"Cache-Control": "no-store"})

    @app.get("/v1/case-library", response_model=LibraryPage, operation_id="workspace.case_library")
    def case_library(
        request: Request,
        text: str = Query("", alias="query", max_length=120),
        kind: str = Query("", max_length=20),
        owner: str = Query("", max_length=160),
        assignee: str = Query("", max_length=160),
        reviewer: str = Query("", max_length=160),
        review: str = Query("", max_length=40),
        disposition: str = Query("", max_length=40),
        freshness: str = Query("all", max_length=20),
        updated_from: date | None = None,
        updated_to: date | None = None,
        limit: int = Query(20, ge=1, le=50),
        cursor: str | None = Query(None, max_length=2000),
        principal: Principal = Depends(library_reader),
    ):
        query(
            request,
            {
                "query",
                "kind",
                "owner",
                "assignee",
                "reviewer",
                "review",
                "disposition",
                "freshness",
                "updated_from",
                "updated_to",
                "limit",
                "cursor",
            },
        )
        try:
            filters = LibraryFilters(
                query=text,
                kind=kind,
                owner=owner,
                assignee=assignee,
                reviewer=reviewer,
                review=review,
                disposition=disposition,
                freshness=freshness,
                updated_from=updated_from,
                updated_to=updated_to,
            )
        except ValidationError:
            raise ContractViolation(
                "Unsupported case library filter.", code="CASE_LIBRARY_QUERY_INVALID"
            ) from None
        context = security.read_context(request, principal, purpose_code="case_library")
        with services.application_state.read(context) as session:
            return private(session.case_library.list(filters, context, limit=limit, cursor=cursor))

    @app.get("/v1/drafts", response_model=DraftPage, operation_id="drafts.list")
    def drafts(
        request: Request,
        limit: int = Query(20, ge=1, le=50),
        cursor: str | None = Query(None, max_length=2000),
        principal: Principal = Depends(draft_reader),
    ):
        query(request, {"limit", "cursor"})
        context = security.read_context(request, principal, purpose_code="recoverable_draft")
        with services.application_state.read(context) as session:
            return private(session.drafts.list(context, limit=limit, cursor=cursor))

    @app.get(
        "/v1/draft-operations/{key}", response_model=DraftReceipt, operation_id="drafts.operation"
    )
    def draft_operation(
        key: str,
        request: Request,
        request_sha256: str = Query(pattern=r"^[a-f0-9]{64}$"),
        principal: Principal = Depends(draft_reader),
    ):
        query(request, {"request_sha256"})
        context = security.read_context(request, principal, purpose_code="recoverable_draft")
        with services.application_state.read(context) as session:
            return private(session.drafts.operation(key, request_sha256, context))

    @app.get("/v1/drafts/{draft_id}", response_model=DraftRecord, operation_id="drafts.get")
    def draft(
        request: Request,
        draft_id: str,
        principal: Principal = Depends(draft_reader),
    ):
        query(request)
        _draft_id(draft_id)
        context = security.read_context(request, principal, purpose_code="recoverable_draft")
        with services.application_state.read(context) as session:
            return private(session.drafts.get(draft_id, context))

    @app.post("/v1/drafts/{draft_id}", response_model=DraftReceipt, operation_id="drafts.save")
    def save(
        draft_id: str,
        body: SaveDraft,
        request: Request,
        principal: Principal = Depends(draft_writer),
        key: str = Depends(require_idempotency),
    ):
        query(request)
        _draft_id(draft_id)
        context = security.mutation_context(
            request, principal, key, purpose_code="recoverable_draft"
        )
        with services.application_state.write(context) as session:
            return private(session.drafts.save(draft_id, body, context))

    @app.post(
        "/v1/drafts/{draft_id}/discard",
        response_model=DraftReceipt,
        operation_id="drafts.discard",
    )
    def discard(
        draft_id: str,
        body: DiscardDraft,
        request: Request,
        principal: Principal = Depends(draft_writer),
        key: str = Depends(require_idempotency),
    ):
        query(request)
        _draft_id(draft_id)
        context = security.mutation_context(
            request, principal, key, purpose_code="recoverable_draft"
        )
        with services.application_state.write(context) as session:
            return private(session.drafts.discard(draft_id, body, context))


def _draft_id(value: str) -> None:
    if re.fullmatch(_DRAFT_ID, value) is None:
        raise ContractViolation("Invalid draft identity.", code="DRAFT_ID_INVALID")


def register_internal_workspace_routes(app, services, verify_callback):
    """Signed P21 callback: bounded physical deletion of expired private draft text."""

    def purge(body, run_id, trace_id):
        context = MutationContext(
            trace_id=trace_id,
            principal_id="dagster-callback",
            tenant_id=None,
            purpose_code="draft_expiry",
            idempotency_key="drafts:" + canonical_json_hash([run_id, body.model_dump(mode="json")]),
        )
        with services.application_state.write(context) as session:
            return session.drafts.purge_expired(context, limit=body.limit)

    @app.post(
        "/internal/v1/drafts:purge",
        response_model=DraftPurgeResult,
        operation_id="callbacks.drafts.purge",
        include_in_schema=False,
    )
    async def purge_expired(
        body: DraftPurgeRequest, request: Request, run_id: str = Depends(verify_callback)
    ):
        if request.query_params:
            raise ContractViolation("Draft callback query is not supported.")
        return await run_in_threadpool(purge, body, run_id, request.state.trace_id)
