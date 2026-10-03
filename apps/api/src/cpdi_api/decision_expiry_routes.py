"""Signed P21 callback: record lapsed approvals through the ordinary workflow writer."""

from fastapi import Depends, Request
from starlette.concurrency import run_in_threadpool

from cpdi_contracts import ContractViolation, MutationContext, ReadContext
from cpdi_contracts.decision_expiry import (
    DecisionExpiryRequest,
    DecisionExpiryResult,
    expiry_operation_key,
)


def register_internal_decision_expiry_routes(app, services, verify_callback):
    def expire(body: DecisionExpiryRequest, trace_id: str) -> DecisionExpiryResult:
        poll = ReadContext(
            trace_id=trace_id,
            principal_id="dagster-callback",
            tenant_id=None,
            purpose_code="decision_expiry",
        )
        with services.application_state.read(poll) as session:
            tickets, next_cursor, index_pending = session.workflows.due_decision_expiries(
                poll, limit=body.limit, cursor=body.cursor
            )
        outcomes, codes = {"expired": 0, "superseded": 0, "blocked": 0}, set()
        for ticket in tickets:
            # P05 selected the tenant. Each case commits alone under a durable key for its
            # exact lapsed revision: a retried run replays the retained receipt, and one
            # refused case cannot hold back the others.
            context = MutationContext(
                trace_id=trace_id,
                principal_id="dagster-callback",
                tenant_id=ticket.tenant_id,
                purpose_code="decision_expiry",
                idempotency_key=expiry_operation_key(ticket),
            )
            with services.application_state.write(context) as session:
                receipt = session.workflows.expire_decision(ticket, context)
            outcomes[receipt.outcome] += 1
            if receipt.error_code:
                codes.add(receipt.error_code)
        return DecisionExpiryResult(
            **outcomes,
            blocked_codes=sorted(codes),
            next_cursor=next_cursor,
            index_pending=index_pending,
        )

    @app.post(
        "/internal/v1/decisions:expire",
        response_model=DecisionExpiryResult,
        operation_id="callbacks.decisions.expire",
        include_in_schema=False,
    )
    async def expire_lapsed(
        body: DecisionExpiryRequest, request: Request, run_id: str = Depends(verify_callback)
    ):
        del run_id  # Verified signature only; durable keys belong to each lapsed revision.
        if request.query_params:
            raise ContractViolation("Decision expiry callback query is not supported.")
        return await run_in_threadpool(expire, body, request.state.trace_id)
