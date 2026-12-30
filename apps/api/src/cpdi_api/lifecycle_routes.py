"""Private lifecycle commands and a separate, narrowly scoped report capability."""

# FastAPI dependencies are evaluated once during registration.
# ruff: noqa: B008

import hashlib
import secrets

from fastapi import Depends, Query, Request
from fastapi.responses import JSONResponse, Response
from fastapi.security import APIKeyCookie

from cpdi_api.identity_routes import require_same_origin
from cpdi_api.security import require_idempotency
from cpdi_contracts import (
    DependencyUnavailable,
    MutationContext,
    NotFound,
    Principal,
    ReadContext,
    Unauthorized,
)
from cpdi_contracts.lifecycle import (
    CaseLifecycle,
    CreateReportShare,
    ExchangeShare,
    HoldCommand,
    LifecycleCommand,
    OffboardWorkspace,
    ReportShare,
    RetentionPlan,
    RevokeShare,
    ShareKind,
)

SHARE_COOKIE = "__Host-cpdi-share"


def _json(value, status=200):
    return JSONResponse(
        value,
        status_code=status,
        headers={"Cache-Control": "no-store, private", "Referrer-Policy": "no-referrer"},
    )


def register_lifecycle_routes(app, services, security):
    share_session = APIKeyCookie(
        name=SHARE_COOKIE,
        scheme_name="ReportShareSession",
        description="Expiring capability for one exact report and its allowed artifacts; "
        "no workspace access.",
        auto_error=False,
    )
    manager = security.require("case:lifecycle", resource_type="case")
    sharer = security.require("report:share", resource_type="case")
    authenticated = security.principal_dependency()
    administrator = security.require("membership:manage", resource_type="workspace")

    def configuration():
        config = services.customer_identity
        if config is None:
            raise DependencyUnavailable(
                "Secure customer sharing is not configured.", code="SHARING_DISABLED"
            )
        return config

    def context(request, principal, key):
        return security.mutation_context(request, principal, key, purpose_code="private_lifecycle")

    def anonymous(request):
        return ReadContext(trace_id=request.state.trace_id)

    def visitor(request, share):
        return MutationContext(
            trace_id=request.state.trace_id,
            principal_id=f"share:{share.share_id}",
            tenant_id=share.tenant_id,
            purpose_code="report_share_capability",
            idempotency_key="share-access-" + secrets.token_urlsafe(24),
        )

    def current_share(request):
        configuration()
        with services.application_state.read(anonymous(request)) as session:
            return session.lifecycle.resolve_shared_session(request.cookies.get(SHARE_COOKIE, ""))

    @app.get(
        "/v1/lifecycle/cases/{case_id}", response_model=CaseLifecycle, operation_id="lifecycle.get"
    )
    def get(case_id: str, request: Request, principal: Principal = Depends(manager)):
        ctx = security.read_context(request, principal)
        with services.application_state.read(ctx) as session:
            return _json(session.lifecycle.get(case_id, ctx).model_dump(mode="json"))

    @app.post(
        "/v1/lifecycle/cases/{case_id}",
        response_model=CaseLifecycle,
        operation_id="lifecycle.update",
    )
    def update(
        case_id: str,
        body: LifecycleCommand,
        request: Request,
        principal: Principal = Depends(manager),
        key: str = Depends(require_idempotency),
    ):
        ctx = context(request, principal, key)
        with services.application_state.write(ctx) as session:
            return _json(session.lifecycle.update(case_id, body, ctx).model_dump(mode="json"))

    @app.post(
        "/v1/lifecycle/cases/{case_id}/holds",
        response_model=CaseLifecycle,
        operation_id="lifecycle.hold",
    )
    def hold(
        case_id: str,
        body: HoldCommand,
        request: Request,
        principal: Principal = Depends(manager),
        key: str = Depends(require_idempotency),
    ):
        ctx = context(request, principal, key)
        with services.application_state.write(ctx) as session:
            return _json(session.lifecycle.hold(case_id, body, ctx).model_dump(mode="json"))

    @app.post(
        "/v1/lifecycle/cases/{case_id}/holds/{hold_id}/release",
        response_model=CaseLifecycle,
        operation_id="lifecycle.hold_release",
    )
    def release(
        case_id: str,
        hold_id: str,
        body: HoldCommand,
        request: Request,
        principal: Principal = Depends(manager),
        key: str = Depends(require_idempotency),
    ):
        ctx = context(request, principal, key)
        with services.application_state.write(ctx) as session:
            return _json(
                session.lifecycle.hold(case_id, body, ctx, release_id=hold_id).model_dump(
                    mode="json"
                )
            )

    @app.get(
        "/v1/lifecycle/cases/{case_id}/retention-plan",
        response_model=RetentionPlan,
        operation_id="lifecycle.retention_plan",
    )
    def plan(case_id: str, request: Request, principal: Principal = Depends(manager)):
        ctx = security.read_context(request, principal)
        with services.application_state.read(ctx) as session:
            return _json(session.lifecycle.retention_plan(case_id, ctx).model_dump(mode="json"))

    @app.post("/v1/lifecycle/workspace/offboard", operation_id="lifecycle.offboard")
    def offboard(
        body: OffboardWorkspace,
        request: Request,
        principal: Principal = Depends(administrator),
        key: str = Depends(require_idempotency),
    ):
        ctx = context(request, principal, key)
        with services.application_state.write(ctx) as session:
            return _json(session.lifecycle.offboard(body, ctx))

    @app.get(
        "/v1/lifecycle/cases/{case_id}/shares",
        response_model=list[ReportShare],
        operation_id="lifecycle.shares",
    )
    def shares(
        case_id: str,
        request: Request,
        limit: int = Query(50, ge=1, le=100),
        offset: int = Query(0, ge=0, le=100_000),
        principal: Principal = Depends(sharer),
    ):
        ctx = security.read_context(request, principal)
        with services.application_state.read(ctx) as session:
            return _json(
                [
                    share.model_dump(mode="json")
                    for share in session.lifecycle.shares(case_id, ctx, limit=limit, offset=offset)
                ]
            )

    @app.get(
        "/v1/lifecycle/shares/{share_id}",
        response_model=ReportShare,
        operation_id="lifecycle.share_get",
    )
    def get_share(share_id: str, request: Request, principal: Principal = Depends(sharer)):
        ctx = security.read_context(request, principal)
        with services.application_state.read(ctx) as session:
            return _json(session.lifecycle.share(share_id, ctx).model_dump(mode="json"))

    @app.get("/v1/lifecycle/operations/{key}", operation_id="lifecycle.operation")
    def operation(key: str, request: Request, principal: Principal = Depends(authenticated)):
        ctx = security.read_context(request, principal)
        with services.application_state.read(ctx) as session:
            return _json(session.lifecycle.operation(key, ctx))

    @app.post("/v1/lifecycle/cases/{case_id}/shares", operation_id="lifecycle.share_create")
    def share(
        case_id: str,
        body: CreateReportShare,
        request: Request,
        principal: Principal = Depends(sharer),
        key: str = Depends(require_idempotency),
    ):
        configuration()
        ctx = context(request, principal, key)
        with services.application_state.write(ctx) as session:
            created = session.lifecycle.create_share(case_id, body, ctx)
        return _json(
            {
                "share": created.share.model_dump(mode="json"),
                "token": created.token.get_secret_value(),
            },
            201,
        )

    @app.post(
        "/v1/lifecycle/shares/{share_id}/revoke",
        response_model=ReportShare,
        operation_id="lifecycle.share_revoke",
    )
    def revoke(
        share_id: str,
        body: RevokeShare,
        request: Request,
        principal: Principal = Depends(sharer),
        key: str = Depends(require_idempotency),
    ):
        ctx = context(request, principal, key)
        with services.application_state.write(ctx) as session:
            return _json(
                session.lifecycle.revoke_share(share_id, body.reason, ctx).model_dump(mode="json")
            )

    @app.post("/v1/shared/exchange", operation_id="shared.exchange")
    def exchange(body: ExchangeShare, request: Request):
        require_same_origin(request, configuration())
        with services.application_state.read(anonymous(request)) as session:
            share = session.lifecycle.resolve_secret(body.token.get_secret_value())
        ctx = visitor(request, share)
        with services.application_state.write(ctx) as session:
            share, token, expires = session.lifecycle.exchange(body.token.get_secret_value(), ctx)
            view = session.lifecycle.shared_view(share)
        response = _json(view.model_dump(mode="json"))
        response.set_cookie(
            SHARE_COOKIE,
            token,
            expires=expires,
            secure=True,
            httponly=True,
            samesite="lax",
            path="/",
        )
        return response

    @app.get("/v1/shared/session", operation_id="shared.session")
    def shared_session(request: Request, _capability: str | None = Depends(share_session)):
        share = current_share(request)
        with services.application_state.read(anonymous(request)) as session:
            return _json(session.lifecycle.shared_view(share).model_dump(mode="json"))

    @app.post("/v1/shared/close", operation_id="shared.close")
    def close(request: Request, _capability: str | None = Depends(share_session)):
        require_same_origin(request, configuration())
        try:
            share = current_share(request)
        except Unauthorized:
            share = None
        if share:
            ctx = visitor(request, share)
            with services.application_state.write(ctx) as session:
                session.lifecycle.close_shared_session(request.cookies.get(SHARE_COOKIE, ""), ctx)
        response = _json({"closed": True})
        if share:
            response.headers["X-Traza-State-Mutated"] = "1"
        response.delete_cookie(SHARE_COOKIE, secure=True, httponly=True, samesite="lax", path="/")
        return response

    @app.get("/v1/shared/artifacts/{kind}", operation_id="shared.artifact")
    def artifact(
        kind: ShareKind, request: Request, _capability: str | None = Depends(share_session)
    ):
        share = current_share(request)
        expected = next((item for item in share.artifacts if item.kind == kind), None)
        if expected is None:
            raise NotFound("Shared artifact not found.")
        with services.application_state.read(anonymous(request)) as session:
            grantor = session.lifecycle.grantor_context(share, request.state.trace_id)
        limit = 25_000_000 if kind == "pdf" else 2_000_000
        if expected.size_bytes > limit:
            raise DependencyUnavailable(
                "Shared artifact exceeds the supported download bound.", code="SHARE_ARTIFACT_BOUND"
            )
        reader = services.reports.open_artifact(share.report_id, kind, grantor)
        try:
            chunks = []
            received = 0
            while received <= limit:
                chunk = reader.read(min(65_536, limit + 1 - received))
                if not chunk:
                    break
                chunks.append(chunk)
                received += len(chunk)
            contents = b"".join(chunks)
        finally:
            reader.close()
        if (
            len(contents) != expected.size_bytes
            or hashlib.sha256(contents).hexdigest() != expected.sha256
        ):
            raise DependencyUnavailable(
                "Shared artifact failed verification.", code="SHARE_ARTIFACT_INTEGRITY"
            )
        # Re-check expiry, revocation, retention and permissions after object retrieval.
        ctx = visitor(request, share)
        with services.application_state.write(ctx) as session:
            session.lifecycle.record_shared_access(request.cookies.get(SHARE_COOKIE, ""), kind, ctx)
        return Response(
            contents,
            media_type="application/pdf" if kind == "pdf" else "text/html; charset=utf-8",
            headers={
                "Cache-Control": "no-store, private",
                "Referrer-Policy": "no-referrer",
                "Content-Disposition": f'attachment; filename="shared-report.{kind}"',
                "Content-Security-Policy": "sandbox; default-src 'none'; style-src 'unsafe-inline'",
                "X-Content-Type-Options": "nosniff",
                "ETag": f'"{expected.sha256}"',
            },
        )
