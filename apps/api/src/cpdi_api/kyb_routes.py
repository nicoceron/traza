"""KYB templates and requests for tenants, plus the capability-scoped counterparty portal."""

# FastAPI dependencies are evaluated once during registration.
# ruff: noqa: B008

from __future__ import annotations

import secrets

from fastapi import Depends, Query, Request
from fastapi.security import APIKeyCookie
from starlette.concurrency import run_in_threadpool

from cpdi_api.document_routes import closed_query, private, store_upload, upload_digest
from cpdi_api.security import require_idempotency
from cpdi_contracts import (
    ContractViolation,
    DependencyUnavailable,
    Forbidden,
    MutationContext,
    Principal,
    ReadContext,
    Unauthorized,
)
from cpdi_contracts.kyb import (
    CreateKybRequest,
    ExchangeKybToken,
    KybRequestPage,
    KybRequestView,
    PortalView,
    PublishTemplate,
    ResolvedRequirements,
    RevokeKybRequest,
    SaveDraft,
    SubmissionReceipt,
    SubmitKybRequest,
    TemplateContent,
    TemplatePage,
    TemplatePreview,
    TemplateRevision,
    UpdateTemplateDraft,
)

PORTAL_COOKIE = "__Host-cpdi-submit"
_ID = r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,159}$"
PORTAL_UPLOAD_BODY = {
    "requestBody": {
        "required": True,
        "content": {
            "multipart/form-data": {
                "schema": {
                    "type": "object",
                    "required": ["requirement_key", "file"],
                    "properties": {
                        "requirement_key": {"type": "string", "pattern": r"^[a-z][a-z0-9_]{0,63}$"},
                        "file": {"type": "string", "format": "binary"},
                    },
                }
            }
        },
    }
}


def register_kyb_routes(app, services, security):
    reader = security.require("case:read", resource_type="kyb")
    manager = security.require("kyb:template", resource_type="kyb")
    requester = security.require("kyb:request", resource_type="kyb")

    def mutation(request, principal, key):
        return security.mutation_context(request, principal, key, purpose_code="kyb_request")

    def read(request, principal):
        return security.read_context(request, principal, purpose_code="kyb_request")

    @app.get("/v1/kyb/templates", response_model=TemplatePage, operation_id="kyb.templates")
    def templates(
        request: Request,
        published_only: bool = Query(True),
        cursor: str = Query("", max_length=160),
        limit: int = Query(20, ge=1, le=50),
        principal: Principal = Depends(reader),
    ):
        closed_query(request, {"published_only", "cursor", "limit"})
        ctx = read(request, principal)
        with services.application_state.read(ctx) as session:
            return private(
                session.kyb.list_templates(
                    ctx, published_only=published_only, after=cursor, limit=limit
                )
            )

    @app.post(
        "/v1/kyb/templates",
        status_code=201,
        response_model=TemplateRevision,
        operation_id="kyb.template_create",
    )
    def create_template(
        body: TemplateContent,
        request: Request,
        principal: Principal = Depends(manager),
        key: str = Depends(require_idempotency),
    ):
        closed_query(request)
        ctx = mutation(request, principal, key)
        with services.application_state.write(ctx) as session:
            return private(session.kyb.create_template(body, ctx), 201)

    @app.post(
        "/v1/kyb/templates/preview",
        response_model=ResolvedRequirements,
        operation_id="kyb.template_preview",
    )
    def preview(body: TemplatePreview, request: Request, principal: Principal = Depends(reader)):
        closed_query(request)
        ctx = read(request, principal)
        with services.application_state.read(ctx) as session:
            return private(session.kyb.preview(body, ctx))

    @app.get(
        "/v1/kyb/templates/{template_id}",
        response_model=TemplateRevision,
        operation_id="kyb.template",
    )
    def template(
        template_id: str,
        request: Request,
        revision: int | None = Query(None, ge=1),
        published_only: bool = Query(True),
        principal: Principal = Depends(reader),
    ):
        closed_query(request, {"revision", "published_only"})
        ctx = read(request, principal)
        with services.application_state.read(ctx) as session:
            return private(
                session.kyb.get_template(template_id, ctx, revision, published_only=published_only)
            )

    @app.get(
        "/v1/kyb/templates/{template_id}/history",
        response_model=TemplatePage,
        operation_id="kyb.template_history",
    )
    def template_history(
        template_id: str,
        request: Request,
        before: int | None = Query(None, ge=1),
        limit: int = Query(20, ge=1, le=50),
        principal: Principal = Depends(manager),
    ):
        closed_query(request, {"before", "limit"})
        ctx = read(request, principal)
        with services.application_state.read(ctx) as session:
            return private(
                session.kyb.template_history(template_id, ctx, before=before, limit=limit)
            )

    @app.post(
        "/v1/kyb/templates/{template_id}/draft",
        response_model=TemplateRevision,
        operation_id="kyb.template_draft",
    )
    def draft_template(
        template_id: str,
        body: UpdateTemplateDraft,
        request: Request,
        principal: Principal = Depends(manager),
        key: str = Depends(require_idempotency),
    ):
        closed_query(request)
        ctx = mutation(request, principal, key)
        with services.application_state.write(ctx) as session:
            return private(session.kyb.draft_template(template_id, body, ctx))

    @app.post(
        "/v1/kyb/templates/{template_id}/publish",
        response_model=TemplateRevision,
        operation_id="kyb.template_publish",
    )
    def publish_template(
        template_id: str,
        body: PublishTemplate,
        request: Request,
        principal: Principal = Depends(manager),
        key: str = Depends(require_idempotency),
    ):
        closed_query(request)
        ctx = mutation(request, principal, key)
        with services.application_state.write(ctx) as session:
            return private(session.kyb.publish_template(template_id, body, ctx))

    @app.get("/v1/kyb/requests", response_model=KybRequestPage, operation_id="kyb.requests")
    def requests(
        request: Request,
        case_id: str = Query(pattern=_ID),
        cursor: str = Query("", max_length=160),
        limit: int = Query(20, ge=1, le=50),
        principal: Principal = Depends(reader),
    ):
        closed_query(request, {"case_id", "cursor", "limit"})
        ctx = read(request, principal)
        with services.application_state.read(ctx) as session:
            return private(session.kyb.list_requests(case_id, ctx, after=cursor, limit=limit))

    @app.post("/v1/kyb/requests", status_code=201, operation_id="kyb.request_create")
    def create_request(
        body: CreateKybRequest,
        request: Request,
        principal: Principal = Depends(requester),
        key: str = Depends(require_idempotency),
    ):
        closed_query(request)
        documents = services.tenant_documents
        if documents is None or documents.portal is None:
            raise DependencyUnavailable(
                "The counterparty portal is not configured.", code="COUNTERPARTY_PORTAL_DISABLED"
            )
        documents.require_store()
        ctx = mutation(request, principal, key)
        with services.application_state.write(ctx) as session:
            issued = session.kyb.create_request(body, documents.portal.public_origin, ctx)
        return private(
            {
                "request": issued.request.model_dump(mode="json"),
                "link": issued.link.get_secret_value(),
                "case_revision": issued.case_revision,
            },
            201,
        )

    @app.get(
        "/v1/kyb/requests/{request_id}", response_model=KybRequestView, operation_id="kyb.request"
    )
    def get_request(
        request_id: str,
        request: Request,
        revision: int | None = Query(None, ge=1),
        principal: Principal = Depends(reader),
    ):
        closed_query(request, {"revision"})
        ctx = read(request, principal)
        with services.application_state.read(ctx) as session:
            return private(session.kyb.get_request(request_id, ctx, revision))

    @app.get(
        "/v1/kyb/requests/{request_id}/submission",
        response_model=SubmissionReceipt,
        operation_id="kyb.submission",
    )
    def submission(request_id: str, request: Request, principal: Principal = Depends(reader)):
        closed_query(request)
        ctx = read(request, principal)
        with services.application_state.read(ctx) as session:
            return private(session.kyb.submission(request_id, ctx))

    @app.post(
        "/v1/kyb/requests/{request_id}/revoke",
        response_model=KybRequestView,
        operation_id="kyb.request_revoke",
    )
    def revoke(
        request_id: str,
        body: RevokeKybRequest,
        request: Request,
        principal: Principal = Depends(requester),
        key: str = Depends(require_idempotency),
    ):
        closed_query(request)
        ctx = mutation(request, principal, key)
        with services.application_state.write(ctx) as session:
            return private(session.kyb.revoke(request_id, body, ctx))


def register_counterparty_routes(app, services):
    session_cookie = APIKeyCookie(
        name=PORTAL_COOKIE,
        scheme_name="CounterpartySubmission",
        description="Short session exchanged from one request link; it can read and complete "
        "only that request. No workspace access.",
        auto_error=False,
    )

    def portal():
        documents = services.tenant_documents
        if documents is None or documents.portal is None:
            raise DependencyUnavailable(
                "The counterparty portal is not configured.", code="COUNTERPARTY_PORTAL_DISABLED"
            )
        return documents

    def same_origin(request):
        origin = portal().portal.public_origin
        if request.headers.get("origin") != origin or (
            request.headers.get("sec-fetch-site") == "cross-site"
        ):
            raise Forbidden("A same-origin request is required.", code="PORTAL_ORIGIN_DENIED")

    def anonymous(request):
        return ReadContext(trace_id=request.state.trace_id)

    def actor(request, tenant, request_id, key):
        return MutationContext(
            trace_id=request.state.trace_id,
            principal_id="kyb-request:" + request_id,
            tenant_id=tenant,
            purpose_code="kyb_counterparty_capability",
            idempotency_key=key,
        )

    def token(request) -> str:
        return request.cookies.get(PORTAL_COOKIE, "")

    def scope(request):
        with services.application_state.read(anonymous(request)) as session:
            return session.kyb.session_scope(token(request))

    def disclose(view: PortalView) -> PortalView:
        return view.model_copy(update={"scanner_configured": portal().scanner is not None})

    @app.post("/v1/submissions/exchange", response_model=PortalView, operation_id="portal.exchange")
    def exchange(body: ExchangeKybToken, request: Request):
        closed_query(request)
        same_origin(request)
        secret = body.token.get_secret_value()
        with services.application_state.read(anonymous(request)) as session:
            tenant, request_id = session.kyb.resolve_link(secret)
        ctx = actor(request, tenant, request_id, "portal-open-" + secrets.token_urlsafe(18))
        with services.application_state.write(ctx) as session:
            view, session_token, until = session.kyb.exchange(secret, ctx)
        response = private(disclose(view))
        response.set_cookie(
            PORTAL_COOKIE,
            session_token,
            expires=until,
            secure=True,
            httponly=True,
            samesite="strict",
            path="/",
        )
        return response

    @app.get("/v1/submissions/current", response_model=PortalView, operation_id="portal.current")
    def current(request: Request, _capability: str | None = Depends(session_cookie)):
        closed_query(request)
        portal()
        with services.application_state.read(anonymous(request)) as session:
            return private(disclose(session.kyb.portal_view(token(request))))

    @app.post(
        "/v1/submissions/current/draft", response_model=PortalView, operation_id="portal.draft"
    )
    def draft(
        body: SaveDraft,
        request: Request,
        key: str = Depends(require_idempotency),
        _capability: str | None = Depends(session_cookie),
    ):
        closed_query(request)
        same_origin(request)
        tenant, request_id = scope(request)
        ctx = actor(request, tenant, request_id, key)
        with services.application_state.write(ctx) as session:
            return private(disclose(session.kyb.save_draft(token(request), body, ctx)))

    @app.post(
        "/v1/submissions/current/documents",
        status_code=201,
        response_model=PortalView,
        operation_id="portal.upload",
        openapi_extra=PORTAL_UPLOAD_BODY,
    )
    async def upload(
        request: Request,
        key: str = Depends(require_idempotency),
        _capability: str | None = Depends(session_cookie),
    ):
        closed_query(request)
        same_origin(request)
        documents = portal()
        documents.require_store()
        tenant, request_id = await run_in_threadpool(scope, request)
        ctx = actor(request, tenant, request_id, key)
        secret = token(request)
        async with documents.intake.receive(request, frozenset({"requirement_key"})) as item:
            requirement = item.fields["requirement_key"]
            digest = upload_digest(
                "portal.upload",
                request_id=request_id,
                requirement_key=requirement,
                sha256=item.sha256,
                size_bytes=item.size,
                media_type=item.media_type,
            )

            def reserve(session):
                binding = session.kyb.upload_binding(secret, requirement, item.media_type, ctx)
                session.kyb.count_upload(tenant, request_id)
                return binding

            def bind(session):
                return session.kyb.upload_binding(secret, requirement, item.media_type, ctx)

            await store_upload(services, ctx, item, reserve, bind, digest)
        with services.application_state.read(anonymous(request)) as session:
            return private(disclose(session.kyb.portal_view(secret)), 201)

    @app.post(
        "/v1/submissions/current/documents/{document_id}/remove",
        response_model=PortalView,
        operation_id="portal.remove_document",
    )
    def remove(
        document_id: str,
        request: Request,
        key: str = Depends(require_idempotency),
        _capability: str | None = Depends(session_cookie),
    ):
        closed_query(request)
        same_origin(request)
        tenant, request_id = scope(request)
        ctx = actor(request, tenant, request_id, key)
        with services.application_state.write(ctx) as session:
            view = session.kyb.remove_document(token(request), document_id, ctx)
        portal().processor.purge_now(document_id, ctx)
        return private(disclose(view))

    @app.post(
        "/v1/submissions/current/submit",
        response_model=SubmissionReceipt,
        operation_id="portal.submit",
    )
    def submit(
        body: SubmitKybRequest,
        request: Request,
        key: str = Depends(require_idempotency),
        _capability: str | None = Depends(session_cookie),
    ):
        closed_query(request)
        same_origin(request)
        tenant, request_id = scope(request)
        ctx = actor(request, tenant, request_id, key)
        with services.application_state.write(ctx) as session:
            return private(session.kyb.submit(token(request), body, ctx))

    @app.post("/v1/submissions/current/close", operation_id="portal.close")
    def close(request: Request, _capability: str | None = Depends(session_cookie)):
        closed_query(request)
        same_origin(request)
        try:
            tenant, request_id = scope(request)
        except (Unauthorized, ContractViolation):
            tenant = None
        if tenant is not None:
            ctx = actor(request, tenant, request_id, "portal-close-" + secrets.token_urlsafe(18))
            with services.application_state.write(ctx) as session:
                session.kyb.close_session(token(request), ctx)
        response = private({"closed": True})
        response.delete_cookie(
            PORTAL_COOKIE, secure=True, httponly=True, samesite="strict", path="/"
        )
        return response


__all__ = ["PORTAL_COOKIE", "register_counterparty_routes", "register_kyb_routes"]
