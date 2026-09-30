"""Measured usage, pre-run admission preview and administrator budget controls."""

# ruff: noqa: B008
from fastapi import Depends, Query, Request

from cpdi_api.security import require_idempotency
from cpdi_contracts import ContractViolation, Principal
from cpdi_contracts.usage import (
    SetUsageBudget,
    UsageAdmission,
    UsageAttemptPage,
    UsageBudgetPage,
    UsageBudgetRevision,
    UsageSummary,
)

PERIOD = r"^20[0-9]{2}-(?:0[1-9]|1[0-2])$"
OUTCOMES = r"^(?:all|unsuccessful|completed|partial|failed|cancelled|interrupted|reused|refused)$"


def register_usage_routes(app, services, security):
    reader = security.require("usage:read", resource_type="usage")
    manager = security.require("usage:manage", resource_type="usage")
    runner = security.require("case:write", resource_type="usage")

    def query(request, allowed=()):
        if set(request.query_params) - set(allowed) or len(
            request.query_params.multi_items()
        ) != len(request.query_params):
            raise ContractViolation("Unknown usage query.", code="USAGE_QUERY_INVALID")

    def read(request, principal):
        return security.read_context(request, principal, purpose_code="workspace_usage")

    @app.get("/v1/usage/summary", response_model=UsageSummary, operation_id="usage.summary")
    def summary(
        request: Request,
        period: str | None = Query(None, pattern=PERIOD),
        principal: Principal = Depends(reader),
    ):
        query(request, {"period"})
        context = read(request, principal)
        with services.application_state.read(context) as session:
            return session.usage.summary(context, period)

    @app.get("/v1/usage/attempts", response_model=UsageAttemptPage, operation_id="usage.attempts")
    def attempts(
        request: Request,
        period: str | None = Query(None, pattern=PERIOD),
        outcome: str = Query("all", pattern=OUTCOMES),
        cursor: str | None = Query(None, max_length=400),
        limit: int = Query(50, ge=1, le=100),
        principal: Principal = Depends(reader),
    ):
        query(request, {"period", "outcome", "cursor", "limit"})
        context = read(request, principal)
        with services.application_state.read(context) as session:
            return session.usage.attempts(
                context, period=period, outcome=outcome, cursor=cursor, limit=limit
            )

    @app.get("/v1/usage/admission", response_model=UsageAdmission, operation_id="usage.admission")
    def admission(
        request: Request,
        units: int = Query(1, ge=1, le=100),
        principal: Principal = Depends(runner),
    ):
        query(request, {"units"})
        context = read(request, principal)
        with services.application_state.read(context) as session:
            return session.usage.admission(context, units)

    @app.get("/v1/usage/budgets", response_model=UsageBudgetPage, operation_id="usage.budgets")
    def budgets(
        request: Request,
        cursor: str = Query("", max_length=200),
        limit: int = Query(50, ge=1, le=50),
        principal: Principal = Depends(reader),
    ):
        query(request, {"cursor", "limit"})
        context = read(request, principal)
        with services.application_state.read(context) as session:
            return session.usage.budgets(context, after=cursor, limit=limit)

    @app.post(
        "/v1/usage/budgets",
        response_model=UsageBudgetRevision,
        operation_id="usage.budgets.set",
    )
    def set_budget(
        body: SetUsageBudget,
        request: Request,
        principal: Principal = Depends(manager),
        key: str = Depends(require_idempotency),
    ):
        query(request)
        context = security.mutation_context(request, principal, key, purpose_code="workspace_usage")
        with services.application_state.write(context) as session:
            return session.usage.set_budget(body, context)

    @app.get(
        "/v1/usage/budgets/{budget_id}/history",
        response_model=UsageBudgetPage,
        operation_id="usage.budgets.history",
    )
    def budget_history(
        budget_id: str,
        request: Request,
        before: int | None = Query(None, ge=1),
        limit: int = Query(20, ge=1, le=50),
        principal: Principal = Depends(reader),
    ):
        query(request, {"before", "limit"})
        context = read(request, principal)
        with services.application_state.read(context) as session:
            return session.usage.budget_history(budget_id, context, before=before, limit=limit)

    @app.get(
        "/v1/usage-operations/{key}",
        response_model=UsageBudgetRevision,
        operation_id="usage.operation",
    )
    def operation(
        key: str,
        request: Request,
        request_sha256: str = Query(pattern=r"^[a-f0-9]{64}$"),
        principal: Principal = Depends(reader),
    ):
        query(request, {"request_sha256"})
        context = read(request, principal)
        with services.application_state.read(context) as session:
            return session.usage.operation(key, request_sha256, context)
