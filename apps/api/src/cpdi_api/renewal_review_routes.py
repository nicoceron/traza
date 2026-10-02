"""Fresh exact contract proof, then ordinary immutable workflow acceptance."""

# ruff: noqa: B008
from fastapi import Depends, Request
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool

from cpdi_api.security import require_idempotency
from cpdi_contracts import ContractViolation, DependencyUnavailable, Principal, canonical_json_hash
from cpdi_contracts.renewal_reviews import (
    ContractRevalidation,
    RenewalReviewPreview,
    RenewalReviewRequest,
    SaveRenewalReview,
)
from cpdi_contracts.workflows import WorkRevision


def register_renewal_review_routes(app, services, security):
    reader = security.require("case:read", resource_type="case")
    writer = security.require("case:write", resource_type="case")

    def private(value):
        return JSONResponse(
            value.model_dump(mode="json"), headers={"Cache-Control": "no-store, private"}
        )

    def closed(request):
        if request.query_params:
            raise ContractViolation("Unexpected query parameters.", code="QUERY_PARAMETER_INVALID")

    def source():
        if services.opportunity_reads is None:
            raise DependencyUnavailable(
                "Buyer reader unavailable.", code="BUYER_DISCOVERY_DISABLED"
            )
        return services.opportunity_reads

    @app.post(
        "/v1/workflows/{case_id}/renewal-review/preview",
        response_model=RenewalReviewPreview,
        operation_id="workflows.renewal_preview",
    )
    async def preview(
        case_id: str,
        body: RenewalReviewRequest,
        request: Request,
        principal: Principal = Depends(reader),
    ):
        closed(request)
        context = security.read_context(request, principal, purpose_code="private_workflow")

        def identity():
            with services.application_state.read(context) as session:
                return session.workflows.renewal_identity(case_id, body, context)

        selected = await run_in_threadpool(identity)
        proof = ContractRevalidation.model_validate(await source().revalidate_contract(selected))

        def validate():
            with services.application_state.read(context) as session:
                return session.workflows.renewal_preview(case_id, body, proof, context)

        return private(await run_in_threadpool(validate))

    @app.post(
        "/v1/workflows/{case_id}/renewal-review",
        response_model=WorkRevision,
        operation_id="workflows.review_renewal",
    )
    async def save(
        case_id: str,
        body: SaveRenewalReview,
        request: Request,
        principal: Principal = Depends(writer),
        key: str = Depends(require_idempotency),
    ):
        closed(request)
        context = security.mutation_context(
            request, principal, key, purpose_code="private_workflow"
        )
        digest = canonical_json_hash(
            {"action": f"renewal-review:{case_id}", "body": body.model_dump(mode="json")}
        )

        def replay():
            with services.application_state.read(context) as session:
                result = session.workflows.operation(key, digest, context)
                if result is None:
                    reviewed = RenewalReviewRequest.model_validate(
                        {
                            name: body.model_dump(mode="json")[name]
                            for name in RenewalReviewRequest.model_fields
                        }
                    )
                    session.workflows.renewal_identity(case_id, reviewed, context)
                return result

        prior = await run_in_threadpool(replay)
        if prior is not None:
            return private(prior)
        proof = ContractRevalidation.model_validate(
            await run_in_threadpool(source().resolve_contract, body.proof_id)
        )

        def accept():
            with services.application_state.write(context) as session:
                return session.workflows.review_renewal(case_id, body, proof, context)

        return private(await run_in_threadpool(accept))
