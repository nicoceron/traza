"""Tenant-safe review queue; acknowledgements never approve or modify workflow content."""

# ruff: noqa: B008
from typing import Literal

from fastapi import Depends, Query, Request
from fastapi.responses import JSONResponse

from cpdi_api.security import require_idempotency
from cpdi_contracts import ContractViolation, Principal
from cpdi_contracts.review_queue import (
    AcknowledgeReview,
    Kind,
    QueueFilters,
    QueuePage,
    ReviewAcknowledgement,
    ReviewState,
)


def register_review_queue_routes(app, services, security):
    reader = security.require("case:read", resource_type="case_collection")
    writer = security.require("case:write", resource_type="case")

    def query(request, allowed=()):
        values = request.query_params
        if set(values) - set(allowed) or len(values.multi_items()) != len(values):
            raise ContractViolation(
                "Unknown or repeated review queue query parameter.",
                code="REVIEW_QUEUE_QUERY_INVALID",
            )

    def response(value):
        return JSONResponse(
            value.model_dump(mode="json"), headers={"Cache-Control": "no-store, private"}
        )

    @app.get("/v1/review-queue", response_model=QueuePage, operation_id="review_queue.list")
    def listing(
        request: Request,
        query_text: str = Query("", alias="query", max_length=120),
        kind: Kind | Literal[""] = "",
        assignment: Literal["all", "mine", "owned", "assigned"] = "mine",
        owner: str = Query("", max_length=160, pattern=r"^[A-Za-z0-9._:-]*$"),
        review_state: ReviewState | Literal[""] = "",
        overdue: bool = False,
        freshness: Literal["all", "missing", "stale", "current"] = "all",
        acknowledged: Literal["all", "hide", "only"] = "hide",
        limit: int = Query(20, ge=1, le=50),
        cursor: str | None = Query(None, max_length=2000),
        principal: Principal = Depends(reader),
    ):
        query(
            request,
            {
                "query",
                "kind",
                "assignment",
                "owner",
                "review_state",
                "overdue",
                "freshness",
                "acknowledged",
                "limit",
                "cursor",
            },
        )
        context = security.read_context(request, principal)
        filters = QueueFilters(
            query=query_text,
            kind=kind,
            assignment=assignment,
            owner=owner,
            review_state=review_state,
            overdue=overdue,
            freshness=freshness,
            acknowledged=acknowledged,
        )
        with services.application_state.read(context) as session:
            return response(session.review_queue.list(filters, context, limit=limit, cursor=cursor))

    @app.post(
        "/v1/review-queue/{case_id}/acknowledge",
        response_model=ReviewAcknowledgement,
        operation_id="review_queue.acknowledge",
    )
    def acknowledge(
        case_id: str,
        body: AcknowledgeReview,
        request: Request,
        principal: Principal = Depends(writer),
        key: str = Depends(require_idempotency),
    ):
        query(request)
        context = security.mutation_context(
            request, principal, key, purpose_code="review_attention"
        )
        with services.application_state.write(context) as session:
            return response(session.review_queue.acknowledge(case_id, body, context))
