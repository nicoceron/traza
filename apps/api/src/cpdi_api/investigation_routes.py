"""Private durable investigations and their signed internal execution boundary."""

# ruff: noqa: B008
from fastapi import Depends, Path, Query, Request
from starlette.concurrency import run_in_threadpool

from cpdi_api.investigation_execution import InvestigationExecutor
from cpdi_api.security import require_idempotency
from cpdi_contracts import ContractViolation, MutationContext, Principal, canonical_json_hash
from cpdi_contracts.investigations import (
    ApproveInvestigation,
    AttachEvidence,
    AttachmentPage,
    AttachmentReceipt,
    CapabilityCatalog,
    Investigation,
    InvestigationOperation,
    InvestigationPage,
    InvestigationPoll,
    InvestigationRun,
    InvestigationSummary,
    InvestigationTicket,
    InvestigationTicketPage,
    InvestigationTicketReceipt,
    ObservationPage,
    PlanInput,
    PlanPreview,
    RevisePlan,
    RunCommand,
    StartRun,
    capability_catalog,
    plan_investigation,
)

PURPOSE = "private_investigation"
IDENTITY = r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,159}$"


def _closed(request, allowed=()):
    if set(request.query_params) - set(allowed) or len(request.query_params.multi_items()) != len(
        request.query_params
    ):
        raise ContractViolation("Unknown investigation query.", code="INVESTIGATION_QUERY_INVALID")


def register_investigation_routes(app, services, security):
    reader = security.require("investigation:read", resource_type="investigation")
    runner = security.require("investigation:run", resource_type="investigation")
    executor = InvestigationExecutor(services)

    def read(request, principal):
        return security.read_context(request, principal, purpose_code=PURPOSE)

    def write(request, principal, key):
        return security.mutation_context(request, principal, key, purpose_code=PURPOSE)

    def session_read(context, method, *args, **kwargs):
        with services.application_state.read(context) as session:
            return getattr(session.investigations, method)(*args, context, **kwargs)

    def session_write(context, method, *args, **kwargs):
        with services.application_state.write(context) as session:
            return getattr(session.investigations, method)(*args, context, **kwargs)

    @app.get(
        "/v1/investigation-capabilities",
        response_model=CapabilityCatalog,
        operation_id="investigations.capabilities",
    )
    def capabilities(request: Request, principal: Principal = Depends(reader)):
        _closed(request)
        del principal
        return capability_catalog(executor.plan_context())

    @app.post(
        "/v1/investigations/preview",
        response_model=PlanPreview,
        operation_id="investigations.preview",
    )
    def preview(body: PlanInput, request: Request, principal: Principal = Depends(reader)):
        _closed(request)
        del principal
        try:
            return plan_investigation(body, executor.plan_context())
        except ValueError as error:
            code = str(error) if str(error).startswith("INVESTIGATION_") else "INVESTIGATION_PLAN"
            raise ContractViolation("The investigation scope is unsupported.", code=code) from None

    @app.post(
        "/v1/investigations",
        status_code=201,
        response_model=Investigation,
        operation_id="investigations.create",
    )
    def create(
        body: ApproveInvestigation,
        request: Request,
        principal: Principal = Depends(runner),
        key: str = Depends(require_idempotency),
    ):
        _closed(request)
        context = write(request, principal, key)
        return session_write(context, "create", body, executor.plan_context())

    @app.get(
        "/v1/investigations", response_model=InvestigationPage, operation_id="investigations.list"
    )
    def listing(
        request: Request,
        cursor: str | None = Query(None, max_length=400),
        limit: int = Query(20, ge=1, le=50),
        principal: Principal = Depends(reader),
    ):
        _closed(request, {"cursor", "limit"})
        return session_read(read(request, principal), "list", cursor=cursor, limit=limit)

    @app.get(
        "/v1/investigations/{investigation_id}",
        response_model=Investigation,
        operation_id="investigations.get",
    )
    def get(
        request: Request,
        investigation_id: str = Path(pattern=IDENTITY),
        version: int | None = Query(None, ge=1),
        principal: Principal = Depends(reader),
    ):
        _closed(request, {"version"})
        return session_read(read(request, principal), "get", investigation_id, version=version)

    @app.post(
        "/v1/investigations/{investigation_id}/plans",
        response_model=Investigation,
        operation_id="investigations.revise",
    )
    def revise(
        body: RevisePlan,
        request: Request,
        investigation_id: str = Path(pattern=IDENTITY),
        principal: Principal = Depends(runner),
        key: str = Depends(require_idempotency),
    ):
        _closed(request)
        context = write(request, principal, key)
        return session_write(context, "revise", investigation_id, body, executor.plan_context())

    @app.post(
        "/v1/investigations/{investigation_id}/runs",
        status_code=201,
        response_model=InvestigationRun,
        operation_id="investigations.start",
    )
    def start(
        body: StartRun,
        request: Request,
        investigation_id: str = Path(pattern=IDENTITY),
        principal: Principal = Depends(runner),
        key: str = Depends(require_idempotency),
    ):
        _closed(request)
        return session_write(write(request, principal, key), "start", investigation_id, body)

    @app.get(
        "/v1/investigation-runs/{run_id}",
        response_model=InvestigationRun,
        operation_id="investigations.run",
    )
    def run(
        request: Request,
        run_id: str = Path(pattern=IDENTITY),
        principal: Principal = Depends(reader),
    ):
        _closed(request)
        return session_read(read(request, principal), "run", run_id)

    @app.get(
        "/v1/investigation-runs/{run_id}/observations",
        response_model=ObservationPage,
        operation_id="investigations.observations",
    )
    def observations(
        request: Request,
        run_id: str = Path(pattern=IDENTITY),
        step_id: str | None = Query(None, pattern=IDENTITY),
        cursor: str = Query("", max_length=40),
        limit: int = Query(100, ge=1, le=100),
        principal: Principal = Depends(reader),
    ):
        _closed(request, {"step_id", "cursor", "limit"})
        return session_read(
            read(request, principal),
            "observations",
            run_id,
            step_id=step_id,
            cursor=cursor,
            limit=limit,
        )

    @app.get(
        "/v1/investigation-runs/{run_id}/summary",
        response_model=InvestigationSummary,
        operation_id="investigations.summary",
    )
    def summary(
        request: Request,
        run_id: str = Path(pattern=IDENTITY),
        principal: Principal = Depends(reader),
    ):
        _closed(request)
        return session_read(read(request, principal), "summary", run_id)

    @app.get(
        "/v1/investigation-runs/{run_id}/attachments",
        response_model=AttachmentPage,
        operation_id="investigations.attachments",
    )
    def attachments(
        request: Request,
        run_id: str = Path(pattern=IDENTITY),
        principal: Principal = Depends(reader),
    ):
        _closed(request)
        return session_read(read(request, principal), "attachments", run_id)

    @app.post(
        "/v1/investigation-runs/{run_id}/cancel",
        response_model=InvestigationRun,
        operation_id="investigations.cancel",
    )
    def cancel(
        body: RunCommand,
        request: Request,
        run_id: str = Path(pattern=IDENTITY),
        principal: Principal = Depends(runner),
        key: str = Depends(require_idempotency),
    ):
        _closed(request)
        return session_write(write(request, principal, key), "cancel", run_id, body)

    @app.post(
        "/v1/investigation-runs/{run_id}/resume",
        response_model=InvestigationRun,
        operation_id="investigations.resume",
    )
    def resume(
        body: RunCommand,
        request: Request,
        run_id: str = Path(pattern=IDENTITY),
        principal: Principal = Depends(runner),
        key: str = Depends(require_idempotency),
    ):
        _closed(request)
        return session_write(write(request, principal, key), "resume", run_id, body)

    @app.post(
        "/v1/investigation-runs/{run_id}/execute",
        response_model=InvestigationRun,
        operation_id="investigations.execute",
    )
    async def execute(
        request: Request,
        run_id: str = Path(pattern=IDENTITY),
        principal: Principal = Depends(runner),
        key: str = Depends(require_idempotency),
    ):
        """Execute at most one next step in this API session under the same P05 lease."""
        _closed(request)
        value, _ = await executor.execute_next(
            run_id, write(request, principal, key), executor="api_session"
        )
        return value

    @app.post(
        "/v1/investigation-runs/{run_id}/attachments",
        status_code=201,
        response_model=AttachmentReceipt,
        operation_id="investigations.attach",
    )
    def attach(
        body: AttachEvidence,
        request: Request,
        run_id: str = Path(pattern=IDENTITY),
        principal: Principal = Depends(reader),
        key: str = Depends(require_idempotency),
    ):
        _closed(request)
        # Case write authority is enforced by the P05 case revision append itself.
        return session_write(write(request, principal, key), "attach", run_id, body)

    @app.get(
        "/v1/investigation-operations/{key}",
        response_model=InvestigationOperation,
        operation_id="investigations.operation",
    )
    def operation(
        request: Request,
        key: str = Path(pattern=IDENTITY),
        request_sha256: str = Query(pattern=r"^[a-f0-9]{64}$"),
        principal: Principal = Depends(reader),
    ):
        _closed(request, {"request_sha256"})
        return session_read(read(request, principal), "operation", key, request_sha256)


def register_internal_investigation_routes(app, services, verify_callback):
    executor = InvestigationExecutor(services)

    def context(request, run_id, body):
        if request.query_params:
            raise ContractViolation(
                "Investigation callback query is not supported.",
                code="INVESTIGATION_QUERY_INVALID",
            )
        return MutationContext(
            trace_id=request.state.trace_id,
            principal_id="dagster-callback",
            tenant_id=None,
            purpose_code="investigation_execution",
            idempotency_key="investigation:"
            + canonical_json_hash([run_id, body.model_dump(mode="json")]),
        )

    def transaction(ctx, method, *args):
        with services.application_state.write(ctx) as session:
            return getattr(session.investigations, method)(*args, ctx)

    @app.post(
        "/internal/v1/investigations:due",
        response_model=InvestigationTicketPage,
        operation_id="callbacks.investigations.due",
        include_in_schema=False,
    )
    async def due(
        body: InvestigationPoll, request: Request, run_id: str = Depends(verify_callback)
    ):
        ctx = context(request, run_id, body)

        def poll():
            # Polling recovers expired leases, so it runs in a P05 write transaction.
            with services.application_state.write(ctx) as session:
                return session.investigations.due(ctx, limit=body.limit, cursor=body.cursor)

        return await run_in_threadpool(poll)

    @app.post(
        "/internal/v1/investigations:execute",
        response_model=InvestigationTicketReceipt,
        operation_id="callbacks.investigations.execute",
        include_in_schema=False,
    )
    async def execute(
        body: InvestigationTicket, request: Request, run_id: str = Depends(verify_callback)
    ):
        ctx = context(request, run_id, body)
        # Only P05 can bind the ticket to its run creator's current tenant authority.
        owner = await run_in_threadpool(transaction, ctx, "authorize_ticket", body)
        if owner is not None:
            await executor.execute_next(body.run_id, owner, executor="p21_dagster", ticket=body)

        def receipt():
            with services.application_state.read(ctx) as session:
                return session.investigations.ticket_receipt(body, ctx)

        return await run_in_threadpool(receipt)
