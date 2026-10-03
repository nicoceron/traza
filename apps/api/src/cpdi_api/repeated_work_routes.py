"""Private repeated-work commands; external refresh runs outside SQLite transactions."""

# ruff: noqa: B008
import secrets
from typing import Literal

from fastapi import Depends, Path, Query, Request
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse, Response

from cpdi_api.security import require_idempotency
from cpdi_contracts import ContractViolation, DependencyUnavailable, Principal
from cpdi_contracts.repeated_work import (
    Batch,
    BatchFile,
    BatchFilePreview,
    BatchInput,
    BatchPreview,
    BatchResultsExport,
    Change,
    ChangeCommand,
    ChangeHistoryEntry,
    ChangeRevision,
    ConfirmBatch,
    ExecuteBatch,
    Portfolio,
    PortfolioContent,
    PortfolioWatchCoverage,
    RepeatPage,
    UpdatePortfolio,
    UpdateWatch,
    UsagePage,
    VersionCommand,
    Watch,
    WatchContent,
    preview_batch_file,
)


def register_repeated_work_routes(app, services, security):
    reader = security.require("case:read", resource_type="case")
    writer = security.require("case:write", resource_type="case")

    def read_context(request, principal):
        return security.read_context(request, principal)

    def mutation_context(request, principal, key):
        return security.mutation_context(
            request, principal, key, purpose_code="private_repeated_work"
        )

    def executor():
        service = getattr(services, "repeated_work", None)
        if service is None:
            raise DependencyUnavailable(
                "Repeated-work execution is not configured.", code="REPEATED_WORK_DISABLED"
            )
        return service

    def change_query(request, allowed=()):
        params = request.query_params
        if set(params) - set(allowed) or len(params) != len(params.multi_items()):
            raise ContractViolation(
                "Unknown or repeated change query.", code="REQUEST_VALIDATION_FAILED"
            )

    def private_change(value):
        return JSONResponse(jsonable_encoder(value), headers={"Cache-Control": "no-store, private"})

    @app.get(
        "/v1/repeat-operations/{operation_key}",
        response_model=Portfolio | Batch | Watch | Change,
        operation_id="repeated_work.operation",
    )
    def operation(
        operation_key: str,
        request: Request,
        request_sha256: str = Query(pattern=r"^[a-f0-9]{64}$"),
        principal: Principal = Depends(reader),
    ):
        context = read_context(request, principal)
        with services.application_state.read(context) as session:
            return session.repeated_work.operation(operation_key, request_sha256, context)

    @app.get("/v1/portfolios", response_model=RepeatPage[Portfolio], operation_id="portfolios.list")
    def portfolios(
        request: Request,
        principal: Principal = Depends(reader),
        cursor: str = Query("", max_length=200),
        limit: int = Query(20, ge=1, le=50),
    ):
        context = read_context(request, principal)
        with services.application_state.read(context) as session:
            return session.repeated_work.portfolios(context, after=cursor, limit=limit)

    @app.post(
        "/v1/portfolios",
        status_code=201,
        response_model=Portfolio,
        operation_id="portfolios.create",
    )
    def create_portfolio(
        body: PortfolioContent,
        request: Request,
        principal: Principal = Depends(writer),
        key: str = Depends(require_idempotency),
    ):
        context = mutation_context(request, principal, key)
        with services.application_state.write(context) as session:
            return session.repeated_work.create_portfolio(body, context)

    @app.get(
        "/v1/portfolios/{portfolio_id}", response_model=Portfolio, operation_id="portfolios.get"
    )
    def portfolio(portfolio_id: str, request: Request, principal: Principal = Depends(reader)):
        context = read_context(request, principal)
        with services.application_state.read(context) as session:
            return session.repeated_work.portfolio(portfolio_id, context)

    @app.post(
        "/v1/portfolios/{portfolio_id}", response_model=Portfolio, operation_id="portfolios.update"
    )
    def update_portfolio(
        portfolio_id: str,
        body: UpdatePortfolio,
        request: Request,
        principal: Principal = Depends(writer),
        key: str = Depends(require_idempotency),
    ):
        context = mutation_context(request, principal, key)
        with services.application_state.write(context) as session:
            return session.repeated_work.update_portfolio(portfolio_id, body, context)

    @app.get(
        "/v1/portfolios/{portfolio_id}/watches",
        response_model=PortfolioWatchCoverage,
        operation_id="portfolios.watches",
    )
    def portfolio_watches(
        portfolio_id: str, request: Request, principal: Principal = Depends(reader)
    ):
        change_query(request)
        context = read_context(request, principal)
        with services.application_state.read(context) as session:
            return private_change(session.repeated_work.portfolio_watches(portfolio_id, context))

    @app.post(
        "/v1/batches/import/preview",
        response_model=BatchFilePreview,
        operation_id="batches.import_preview",
    )
    def import_preview(body: BatchFile, principal: Principal = Depends(reader)):
        return preview_batch_file(body)

    @app.post("/v1/batches/preview", response_model=BatchPreview, operation_id="batches.preview")
    def preview(body: BatchInput, request: Request, principal: Principal = Depends(reader)):
        context = read_context(request, principal)
        with services.application_state.read(context) as session:
            return session.repeated_work.preview_batch(body, context)

    @app.post("/v1/batches", response_model=Batch, status_code=201, operation_id="batches.create")
    def create_batch(
        body: ConfirmBatch,
        request: Request,
        principal: Principal = Depends(writer),
        key: str = Depends(require_idempotency),
    ):
        context = mutation_context(request, principal, key)
        with services.application_state.write(context) as session:
            return session.repeated_work.create_batch(body, context)

    @app.get("/v1/batches", response_model=RepeatPage[Batch], operation_id="batches.list")
    def batches(
        request: Request,
        principal: Principal = Depends(reader),
        cursor: str = Query("", max_length=200),
        limit: int = Query(20, ge=1, le=50),
    ):
        context = read_context(request, principal)
        with services.application_state.read(context) as session:
            return session.repeated_work.batches(context, after=cursor, limit=limit)

    @app.get("/v1/batches/{batch_id}", response_model=Batch, operation_id="batches.get")
    def batch(batch_id: str, request: Request, principal: Principal = Depends(reader)):
        context = read_context(request, principal)
        with services.application_state.read(context) as session:
            return session.repeated_work.batch(batch_id, context)

    @app.get(
        "/v1/batches/{batch_id}/export",
        response_class=Response,
        operation_id="batches.export",
        responses={
            200: {
                "model": BatchResultsExport,
                "description": "Every persisted row of the exact batch version as an attachment.",
                "content": {"text/csv": {"schema": {"type": "string"}}},
            }
        },
    )
    def export_batch(
        batch_id: str,
        request: Request,
        version: int = Query(ge=1, le=2_147_483_647),
        export_format: Literal["csv", "json"] = Query(alias="format"),
        principal: Principal = Depends(reader),
    ):
        change_query(request, {"version", "format"})
        # A download is a read, but its audit event needs a write transaction. The
        # middleware adds nosniff and no-referrer to every response.
        access = security.mutation_context(
            request,
            principal,
            "batch-export-" + secrets.token_urlsafe(18),
            purpose_code="private_repeated_work",
        )
        with services.application_state.write(access) as session:
            value = session.repeated_work.export_batch(batch_id, version, export_format, access)
        return Response(
            value.body.encode("utf-8"),
            media_type=value.content_type,
            headers={
                "Cache-Control": "no-store, private",
                "Content-Disposition": f'attachment; filename="{value.filename}"',
                "Content-Security-Policy": "sandbox; default-src 'none'",
                "ETag": f'"{value.sha256}"',
            },
        )

    @app.post("/v1/batches/{batch_id}/cancel", response_model=Batch, operation_id="batches.cancel")
    def cancel_batch(
        batch_id: str,
        body: VersionCommand,
        request: Request,
        principal: Principal = Depends(writer),
        key: str = Depends(require_idempotency),
    ):
        context = mutation_context(request, principal, key)
        with services.application_state.write(context) as session:
            return session.repeated_work.command_batch(
                batch_id, "cancel", body.expected_version, context
            )

    @app.post("/v1/batches/{batch_id}/resume", response_model=Batch, operation_id="batches.resume")
    def resume_batch(
        batch_id: str,
        body: VersionCommand,
        request: Request,
        principal: Principal = Depends(writer),
        key: str = Depends(require_idempotency),
    ):
        context = mutation_context(request, principal, key)
        with services.application_state.write(context) as session:
            return session.repeated_work.command_batch(
                batch_id, "resume", body.expected_version, context
            )

    @app.post(
        "/v1/batches/{batch_id}/execute", response_model=Batch, operation_id="batches.execute"
    )
    async def execute_batch(
        batch_id: str,
        request: Request,
        body: ExecuteBatch | None = None,
        principal: Principal = Depends(writer),
        key: str = Depends(require_idempotency),
    ):
        context = mutation_context(request, principal, key)
        if body is None:
            return await executor().execute_batch(batch_id, context)
        return await executor().execute_batch(
            batch_id, context, max_items=body.max_items, expected_version=body.expected_version
        )

    @app.get("/v1/watches", response_model=RepeatPage[Watch], operation_id="watches.list")
    def watches(
        request: Request,
        principal: Principal = Depends(reader),
        cursor: str = Query("", max_length=200),
        limit: int = Query(20, ge=1, le=50),
        due_only: bool = False,
    ):
        context = read_context(request, principal)
        with services.application_state.read(context) as session:
            return session.repeated_work.watches(
                context, after=cursor, limit=limit, due_only=due_only
            )

    @app.post("/v1/watches", response_model=Watch, status_code=201, operation_id="watches.create")
    def create_watch(
        body: WatchContent,
        request: Request,
        principal: Principal = Depends(writer),
        key: str = Depends(require_idempotency),
    ):
        context = mutation_context(request, principal, key)
        with services.application_state.write(context) as session:
            return session.repeated_work.create_watch(body, context)

    @app.get("/v1/watches/{watch_id}", response_model=Watch, operation_id="watches.get")
    def watch(watch_id: str, request: Request, principal: Principal = Depends(reader)):
        context = read_context(request, principal)
        with services.application_state.read(context) as session:
            return session.repeated_work.watch(watch_id, context)

    @app.post("/v1/watches/{watch_id}", response_model=Watch, operation_id="watches.update")
    def update_watch(
        watch_id: str,
        body: UpdateWatch,
        request: Request,
        principal: Principal = Depends(writer),
        key: str = Depends(require_idempotency),
    ):
        context = mutation_context(request, principal, key)
        with services.application_state.write(context) as session:
            return session.repeated_work.update_watch(watch_id, body, context)

    @app.post(
        "/v1/watches/{watch_id}/execute", response_model=Watch, operation_id="watches.execute"
    )
    async def execute_watch(
        watch_id: str,
        request: Request,
        principal: Principal = Depends(writer),
        key: str = Depends(require_idempotency),
    ):
        return await executor().execute_watch(watch_id, mutation_context(request, principal, key))

    @app.get("/v1/changes", response_model=RepeatPage[Change], operation_id="changes.list")
    def changes(
        request: Request,
        principal: Principal = Depends(reader),
        cursor: str = Query("", max_length=1000),
        limit: int = Query(20, ge=1, le=50),
        state: Literal["all", "open", "acknowledged"] = "all",
        owner: str = Query("", max_length=160),
        case_id: str = Query("", max_length=160),
    ):
        change_query(request, {"cursor", "limit", "state", "owner", "case_id"})
        context = read_context(request, principal)
        with services.application_state.read(context) as session:
            return private_change(
                session.repeated_work.changes(
                    context, after=cursor, limit=limit, state=state, owner=owner, case_id=case_id
                )
            )

    @app.get(
        "/v1/changes/{change_id}/history",
        response_model=RepeatPage[ChangeHistoryEntry],
        operation_id="changes.history",
    )
    def change_history(
        change_id: str,
        request: Request,
        principal: Principal = Depends(reader),
        cursor: str = Query("", max_length=1000),
        limit: int = Query(10, ge=1, le=20),
    ):
        change_query(request, {"cursor", "limit"})
        context = read_context(request, principal)
        with services.application_state.read(context) as session:
            return private_change(
                session.repeated_work.change_history(change_id, context, after=cursor, limit=limit)
            )

    @app.get(
        "/v1/changes/{change_id}/history/{version}",
        response_model=ChangeRevision,
        operation_id="changes.revision",
    )
    def change_revision(
        change_id: str,
        request: Request,
        version: int = Path(ge=1, le=2_147_483_647),
        principal: Principal = Depends(reader),
    ):
        change_query(request)
        context = read_context(request, principal)
        with services.application_state.read(context) as session:
            return private_change(
                session.repeated_work.change_revision(change_id, version, context)
            )

    @app.get("/v1/changes/{change_id}", response_model=Change, operation_id="changes.get")
    def change(change_id: str, request: Request, principal: Principal = Depends(reader)):
        context = read_context(request, principal)
        with services.application_state.read(context) as session:
            return session.repeated_work.change(change_id, context)

    @app.post("/v1/changes/{change_id}", response_model=Change, operation_id="changes.update")
    def update_change(
        change_id: str,
        body: ChangeCommand,
        request: Request,
        principal: Principal = Depends(writer),
        key: str = Depends(require_idempotency),
    ):
        context = mutation_context(request, principal, key)
        with services.application_state.write(context) as session:
            return session.repeated_work.command_change(change_id, body, context)

    @app.get("/v1/usage", response_model=UsagePage, operation_id="usage.list")
    def usage(
        request: Request,
        principal: Principal = Depends(reader),
        cursor: str = Query("", max_length=200),
        limit: int = Query(50, ge=1, le=100),
    ):
        context = read_context(request, principal)
        with services.application_state.read(context) as session:
            return session.repeated_work.usage(context, after=cursor, limit=limit)
