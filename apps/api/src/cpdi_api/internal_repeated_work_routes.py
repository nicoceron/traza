"""HMAC-only scheduled work boundary; clients never select an execution identity."""

from fastapi import Depends, Request
from starlette.concurrency import run_in_threadpool

from cpdi_contracts import DependencyUnavailable, MutationContext, canonical_json_hash
from cpdi_contracts.repeated_work import (
    ScheduledDispatchPage,
    ScheduledDispatchResult,
    ScheduledExecuteRequest,
    ScheduledPollRequest,
)


def register_internal_repeated_work_routes(app, services, verify_callback):
    def context(request, run_id, payload):
        digest = canonical_json_hash([run_id, payload.model_dump(mode="json")])
        return MutationContext(
            trace_id=request.state.trace_id,
            principal_id="dagster-callback",
            tenant_id=None,
            purpose_code="scheduled_watch_dispatch",
            idempotency_key=f"schedule:{digest}",
        )

    def transaction(ctx, method, *args, **kwargs):
        with services.application_state.write(ctx) as session:
            return getattr(session.repeated_work, method)(*args, ctx, **kwargs)

    def executor():
        if services.repeated_work is None:
            raise DependencyUnavailable(
                "Scheduled source execution is not configured.", code="REPEATED_WORK_DISABLED"
            )
        return services.repeated_work

    @app.post(
        "/internal/v1/repeated-work:due",
        response_model=ScheduledDispatchPage,
        operation_id="callbacks.repeated_work.due",
        include_in_schema=False,
    )
    async def due(
        body: ScheduledPollRequest, request: Request, run_id: str = Depends(verify_callback)
    ):
        executor()
        return await run_in_threadpool(
            transaction,
            context(request, run_id, body),
            "discover_scheduled",
            limit=body.limit,
            cursor=body.cursor,
        )

    @app.post(
        "/internal/v1/repeated-work:execute",
        response_model=ScheduledDispatchResult,
        operation_id="callbacks.repeated_work.execute",
        include_in_schema=False,
    )
    async def execute(
        body: ScheduledExecuteRequest, request: Request, run_id: str = Depends(verify_callback)
    ):
        service = executor()
        scheduler_context = context(request, run_id, body)
        start = await run_in_threadpool(
            transaction,
            scheduler_context,
            "begin_scheduled",
            body.dispatch_id,
            body.attempt,
            run_id,
        )
        if isinstance(start, ScheduledDispatchResult):
            return start
        owner_context, watch_id = start
        error = None
        try:
            # Only P05 can return this owner/tenant binding. No source call is
            # made while the scheduler's SQLite transaction remains open.
            from cpdi_api.commerce import require_workspace_subscription

            await run_in_threadpool(
                require_workspace_subscription, request, services.application_state, owner_context
            )
            await service.execute_watch(watch_id, owner_context)
        except Exception:
            error = "SCHEDULED_EXECUTION_FAILED"
        return await run_in_threadpool(
            transaction,
            scheduler_context,
            "finish_scheduled",
            body.dispatch_id,
            body.attempt,
            run_id,
            error_code=error,
        )
