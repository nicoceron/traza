"""Private webhook management and signed scheduler commands, never arbitrary HTTP."""

# FastAPI dependency declarations are evaluated at route registration.
# ruff: noqa: B008

from fastapi import Depends, Query, Request
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool

from cpdi_api.security import require_idempotency
from cpdi_contracts import (
    ContractViolation,
    DependencyUnavailable,
    MutationContext,
    Principal,
    canonical_json_hash,
)
from cpdi_contracts.webhooks import (
    CreateWebhook,
    HookAttempt,
    HookPoll,
    HookReason,
    HookReceipt,
    HookTicket,
    HookTicketPage,
    WebhookConfiguration,
    WebhookDelivery,
    WebhookSecretOnce,
    WebhookSubscription,
)


def register_webhook_routes(app, services, security):
    authorized = security.require("webhook:manage", resource_type="webhook")

    def manager(request: Request, principal: Principal = Depends(authorized)):
        allowed = (
            {"after", "limit"}
            if request.method == "GET"
            and (
                request.url.path in {"/v1/webhooks", "/v1/webhooks/deliveries"}
                or request.scope.get("route").path == "/v1/webhooks/changes/{identity}/deliveries"
            )
            else set()
        )
        if set(request.query_params) - allowed or any(
            len(request.query_params.getlist(key)) != 1 for key in request.query_params
        ):
            raise ContractViolation(
                "Unknown or duplicate webhook query.", code="WEBHOOK_QUERY_INVALID"
            )
        return principal

    def service():
        if services.webhooks is None:
            raise DependencyUnavailable(
                "Webhook delivery is not configured.", code="WEBHOOKS_DISABLED"
            )
        return services.webhooks

    def answer(value, status=200):
        if hasattr(value, "model_dump"):
            value = value.model_dump(mode="json")
        return JSONResponse(
            value, status_code=status, headers={"Cache-Control": "no-store, private"}
        )

    def context(request, principal, key):
        return security.mutation_context(request, principal, key, purpose_code="customer_webhooks")

    @app.get(
        "/v1/webhooks/config",
        response_model=WebhookConfiguration,
        operation_id="webhooks.configuration",
    )
    def configuration(principal: Principal = Depends(manager)):
        return answer(
            service().configuration(principal.tenant_id)
            if services.webhooks
            else {"configured": False, "endpoints": []}
        )

    @app.get("/v1/webhooks", response_model=list[WebhookSubscription], operation_id="webhooks.list")
    def listing(
        request: Request,
        after: str = Query("", max_length=160),
        limit: int = Query(50, ge=1, le=100),
        principal: Principal = Depends(manager),
    ):
        ctx = security.read_context(request, principal)
        with services.application_state.read(ctx) as session:
            return answer(
                [
                    v.model_dump(mode="json")
                    for v in session.webhooks.subscriptions(ctx, after=after, limit=limit)
                ]
            )

    @app.post(
        "/v1/webhooks",
        response_model=WebhookSecretOnce,
        status_code=201,
        operation_id="webhooks.create",
    )
    def create(
        body: CreateWebhook,
        request: Request,
        principal: Principal = Depends(manager),
        key: str = Depends(require_idempotency),
    ):
        created = service().create(body, context(request, principal, key))
        return answer(
            {
                "subscription": created.subscription.model_dump(mode="json"),
                "signing_secret": created.signing_secret.get_secret_value(),
            },
            201,
        )

    @app.get(
        "/v1/webhooks/operations/{key}",
        response_model=WebhookSubscription | WebhookDelivery,
        operation_id="webhooks.operation",
    )
    def operation(key: str, request: Request, principal: Principal = Depends(manager)):
        ctx = security.read_context(request, principal)
        with services.application_state.read(ctx) as session:
            return answer(session.webhooks.operation(key, ctx))

    @app.get(
        "/v1/webhooks/subscriptions/{identity}",
        response_model=WebhookSubscription,
        operation_id="webhooks.get",
    )
    def get(identity: str, request: Request, principal: Principal = Depends(manager)):
        ctx = security.read_context(request, principal)
        with services.application_state.read(ctx) as session:
            return answer(session.webhooks.subscription(identity, ctx))

    @app.post(
        "/v1/webhooks/subscriptions/{identity}/revoke",
        response_model=WebhookSubscription,
        operation_id="webhooks.revoke",
    )
    def revoke(
        identity: str,
        body: HookReason,
        request: Request,
        principal: Principal = Depends(manager),
        key: str = Depends(require_idempotency),
    ):
        ctx = context(request, principal, key)
        with services.application_state.write(ctx) as session:
            return answer(session.webhooks.revoke(identity, body.reason, ctx))

    @app.get(
        "/v1/webhooks/deliveries",
        response_model=list[WebhookDelivery],
        operation_id="webhooks.deliveries",
    )
    def deliveries(
        request: Request,
        after: str = Query("", max_length=160),
        limit: int = Query(50, ge=1, le=100),
        principal: Principal = Depends(manager),
    ):
        ctx = security.read_context(request, principal)
        with services.application_state.read(ctx) as session:
            return answer(
                [
                    v.model_dump(mode="json")
                    for v in session.webhooks.deliveries(ctx, after=after, limit=limit)
                ]
            )

    @app.get(
        "/v1/webhooks/changes/{identity}/deliveries",
        response_model=list[WebhookDelivery],
        operation_id="webhooks.change_deliveries",
    )
    def change_deliveries(
        identity: str,
        request: Request,
        after: str = Query("", max_length=160),
        limit: int = Query(50, ge=1, le=100),
        principal: Principal = Depends(manager),
    ):
        ctx = security.read_context(request, principal)
        with services.application_state.read(ctx) as session:
            return answer(
                [
                    value.model_dump(mode="json")
                    for value in session.webhooks.change_deliveries(
                        identity, ctx, after=after, limit=limit
                    )
                ]
            )

    @app.get(
        "/v1/webhooks/deliveries/{identity}",
        response_model=WebhookDelivery,
        operation_id="webhooks.delivery",
    )
    def delivery(identity: str, request: Request, principal: Principal = Depends(manager)):
        ctx = security.read_context(request, principal)
        with services.application_state.read(ctx) as session:
            return answer(session.webhooks.delivery(identity, ctx))

    @app.get(
        "/v1/webhooks/deliveries/{identity}/attempts",
        response_model=list[HookAttempt],
        operation_id="webhooks.attempts",
    )
    def attempts(identity: str, request: Request, principal: Principal = Depends(manager)):
        ctx = security.read_context(request, principal)
        with services.application_state.read(ctx) as session:
            return answer(
                [v.model_dump(mode="json") for v in session.webhooks.attempts(identity, ctx)]
            )

    @app.post(
        "/v1/webhooks/deliveries/{identity}/redrive",
        response_model=WebhookDelivery,
        operation_id="webhooks.redrive",
    )
    def redrive(
        identity: str,
        body: HookReason,
        request: Request,
        principal: Principal = Depends(manager),
        key: str = Depends(require_idempotency),
    ):
        ctx = context(request, principal, key)
        with services.application_state.write(ctx) as session:
            return answer(session.webhooks.redrive(identity, body.reason, ctx))


def register_internal_webhook_routes(app, services, verify_callback):
    def context(request, run_id, body):
        if request.query_params:
            raise ContractViolation(
                "Webhook callback query is not supported.", code="WEBHOOK_QUERY_INVALID"
            )
        return MutationContext(
            trace_id=request.state.trace_id,
            principal_id="dagster-callback",
            tenant_id=None,
            purpose_code="webhook_dispatch",
            idempotency_key="hook:" + canonical_json_hash([run_id, body.model_dump(mode="json")]),
        )

    def configured():
        if services.webhooks is None:
            raise DependencyUnavailable(
                "Webhook delivery is not configured.", code="WEBHOOKS_DISABLED"
            )
        return services.webhooks

    def poll(ctx, limit, cursor):
        with services.application_state.write(ctx) as session:
            return session.webhooks.due(ctx, limit=limit, cursor=cursor)

    @app.post(
        "/internal/v1/webhooks:due",
        response_model=HookTicketPage,
        operation_id="callbacks.webhooks.due",
        include_in_schema=False,
    )
    async def due(body: HookPoll, request: Request, run_id: str = Depends(verify_callback)):
        configured()
        return await run_in_threadpool(
            poll, context(request, run_id, body), body.limit, body.cursor
        )

    @app.post(
        "/internal/v1/webhooks:execute",
        response_model=HookReceipt,
        operation_id="callbacks.webhooks.execute",
        include_in_schema=False,
    )
    async def execute(body: HookTicket, request: Request, run_id: str = Depends(verify_callback)):
        return await configured().execute(body, context(request, run_id, body))
