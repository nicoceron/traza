"""Private review-policy authoring; publishing never grants source access."""

# ruff: noqa: B008
from fastapi import Depends, Query, Request

from cpdi_api.security import require_idempotency
from cpdi_contracts import ContractViolation, Principal
from cpdi_contracts.policy import (
    PolicyContent,
    PolicyPage,
    PolicyPreview,
    PolicyRevision,
    PublishPolicy,
    UpdatePolicyDraft,
    preview_policy,
)


def register_policy_routes(app, services, security):
    reader = security.require("case:read", resource_type="review_policy")
    manager = security.require("policy:manage", resource_type="review_policy")

    def query(request, allowed):
        if set(request.query_params) - set(allowed):
            raise ContractViolation("Unknown policy query parameter.", code="POLICY_QUERY_INVALID")

    def mutation(request, principal, key):
        return security.mutation_context(request, principal, key, purpose_code="review_policy")

    @app.get("/v1/policies", response_model=PolicyPage, operation_id="policies.list")
    def policies(
        request: Request,
        principal: Principal = Depends(reader),
        published_only: bool = True,
        cursor: str = Query("", max_length=160),
        limit: int = Query(20, ge=1, le=50),
    ):
        query(request, {"published_only", "cursor", "limit"})
        context = security.read_context(request, principal)
        with services.application_state.read(context) as session:
            return session.policies.list(
                context, published_only=published_only, after=cursor, limit=limit
            )

    @app.post("/v1/policies/test", response_model=PolicyPreview, operation_id="policies.test")
    def test(body: PolicyContent, request: Request, principal: Principal = Depends(manager)):
        query(request, set())
        return preview_policy(body)

    @app.post(
        "/v1/policies",
        status_code=201,
        response_model=PolicyRevision,
        operation_id="policies.create",
    )
    def create(
        body: PolicyContent,
        request: Request,
        principal: Principal = Depends(manager),
        key: str = Depends(require_idempotency),
    ):
        query(request, set())
        context = mutation(request, principal, key)
        with services.application_state.write(context) as session:
            return session.policies.create(body, context)

    @app.get(
        "/v1/policy-operations/{operation_key}",
        response_model=PolicyRevision,
        operation_id="policies.operation",
    )
    def operation(
        operation_key: str,
        request: Request,
        request_sha256: str = Query(pattern=r"^[a-f0-9]{64}$"),
        principal: Principal = Depends(manager),
    ):
        query(request, {"request_sha256"})
        context = security.read_context(request, principal)
        with services.application_state.read(context) as session:
            return session.policies.operation(operation_key, request_sha256, context)

    @app.get("/v1/policies/{policy_id}", response_model=PolicyRevision, operation_id="policies.get")
    def policy(
        policy_id: str,
        request: Request,
        principal: Principal = Depends(reader),
        revision: int | None = Query(None, ge=1),
        published_only: bool = True,
    ):
        query(request, {"revision", "published_only"})
        context = security.read_context(request, principal)
        with services.application_state.read(context) as session:
            return session.policies.get(policy_id, context, revision, published_only=published_only)

    @app.get(
        "/v1/policies/{policy_id}/history",
        response_model=PolicyPage,
        operation_id="policies.history",
    )
    def history(
        policy_id: str,
        request: Request,
        principal: Principal = Depends(reader),
        before: int | None = Query(None, ge=1),
        limit: int = Query(20, ge=1, le=50),
        published_only: bool = True,
    ):
        query(request, {"before", "limit", "published_only"})
        context = security.read_context(request, principal)
        with services.application_state.read(context) as session:
            return session.policies.history(
                policy_id, context, before=before, limit=limit, published_only=published_only
            )

    @app.post(
        "/v1/policies/{policy_id}/draft",
        response_model=PolicyRevision,
        operation_id="policies.draft",
    )
    def draft(
        policy_id: str,
        body: UpdatePolicyDraft,
        request: Request,
        principal: Principal = Depends(manager),
        key: str = Depends(require_idempotency),
    ):
        query(request, set())
        context = mutation(request, principal, key)
        with services.application_state.write(context) as session:
            return session.policies.draft(policy_id, body, context)

    @app.post(
        "/v1/policies/{policy_id}/publish",
        response_model=PolicyRevision,
        operation_id="policies.publish",
    )
    def publish(
        policy_id: str,
        body: PublishPolicy,
        request: Request,
        principal: Principal = Depends(manager),
        key: str = Depends(require_idempotency),
    ):
        query(request, set())
        context = mutation(request, principal, key)
        with services.application_state.write(context) as session:
            return session.policies.publish(policy_id, body, context)
