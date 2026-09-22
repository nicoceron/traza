"""Customer service accounts over the existing versioned tenant authorization engine."""

# ruff: noqa: B008
from fastapi import Depends, Query, Request
from fastapi.responses import JSONResponse

from cpdi_api.security import require_idempotency
from cpdi_contracts import ContractViolation, Principal
from cpdi_contracts.service_accounts import (
    CreateServiceAccount,
    RevokeServiceAccount,
    ServiceAccountReceipt,
    ServiceAccountRecord,
    ServiceAccountSecretOnce,
)


def register_service_account_routes(app, services, security):
    manager = security.require("service_account:manage", resource_type="workspace")

    def query(request, allowed=()):
        values = request.query_params
        if set(values) - set(allowed) or len(values.multi_items()) != len(values):
            raise ContractViolation(
                "Unknown or repeated service-account query parameter.",
                code="SERVICE_ACCOUNT_QUERY_INVALID",
            )

    def response(value, status=200):
        return JSONResponse(
            value,
            status_code=status,
            headers={"Cache-Control": "no-store, private", "Referrer-Policy": "no-referrer"},
        )

    @app.get(
        "/v1/service-accounts",
        response_model=list[ServiceAccountRecord],
        operation_id="service_accounts.list",
    )
    def listing(
        request: Request,
        limit: int = Query(50, ge=1, le=100),
        offset: int = Query(0, ge=0, le=100_000),
        principal: Principal = Depends(manager),
    ):
        query(request, {"limit", "offset"})
        context = security.read_context(request, principal)
        with services.application_state.read(context) as session:
            return response(
                [
                    value.model_dump(mode="json")
                    for value in session.service_accounts.list(context, limit=limit, offset=offset)
                ]
            )

    @app.get(
        "/v1/service-accounts/{client_id}",
        response_model=ServiceAccountRecord,
        operation_id="service_accounts.get",
    )
    def get(client_id: str, request: Request, principal: Principal = Depends(manager)):
        query(request)
        context = security.read_context(request, principal)
        with services.application_state.read(context) as session:
            return response(
                session.service_accounts.get(client_id, context).model_dump(mode="json")
            )

    @app.get(
        "/v1/service-account-operations/{key}",
        response_model=ServiceAccountReceipt,
        operation_id="service_accounts.operation",
    )
    def operation(key: str, request: Request, principal: Principal = Depends(manager)):
        query(request)
        context = security.read_context(request, principal)
        with services.application_state.read(context) as session:
            return response(
                session.service_accounts.operation(key, context).model_dump(mode="json")
            )

    @app.post(
        "/v1/service-accounts",
        response_model=ServiceAccountSecretOnce,
        status_code=201,
        responses={200: {"model": ServiceAccountSecretOnce}},
        operation_id="service_accounts.create",
    )
    def create(
        body: CreateServiceAccount,
        request: Request,
        principal: Principal = Depends(manager),
        key: str = Depends(require_idempotency),
    ):
        query(request)
        context = security.mutation_context(
            request, principal, key, purpose_code="service_account_management"
        )
        with services.application_state.write(context) as session:
            issued = session.service_accounts.create(body, context)
        return response(
            {
                "receipt": issued.receipt.model_dump(mode="json"),
                "bearer_token": issued.bearer_token.get_secret_value()
                if issued.bearer_token
                else None,
            },
            200 if issued.receipt.replayed else 201,
        )

    @app.post(
        "/v1/service-accounts/{client_id}/revoke",
        response_model=ServiceAccountReceipt,
        operation_id="service_accounts.revoke",
    )
    def revoke(
        client_id: str,
        body: RevokeServiceAccount,
        request: Request,
        principal: Principal = Depends(manager),
        key: str = Depends(require_idempotency),
    ):
        query(request)
        context = security.mutation_context(
            request, principal, key, purpose_code="service_account_management"
        )
        with services.application_state.write(context) as session:
            return response(
                session.service_accounts.revoke(client_id, body.reason, context).model_dump(
                    mode="json"
                )
            )
