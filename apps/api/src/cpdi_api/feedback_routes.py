"""Evidence-bound feedback intake and review; no automatic correction endpoints."""

# ruff: noqa: B008
from fastapi import Depends, Query, Request

from cpdi_api.security import require_idempotency
from cpdi_contracts import ContractViolation, Principal
from cpdi_contracts.feedback import FeedbackPage, FeedbackRevision, SubmitFeedback, TriageFeedback


def register_feedback_routes(app, services, security):
    reader = security.require("case:read", resource_type="product_feedback")
    writer = security.require("case:write", resource_type="product_feedback")
    reviewer = security.require("quality:review", resource_type="product_feedback")

    def query(request, allowed=()):
        if set(request.query_params) - set(allowed) or len(
            request.query_params.multi_items()
        ) != len(request.query_params):
            raise ContractViolation("Unknown feedback query.", code="FEEDBACK_QUERY_INVALID")

    @app.get("/v1/feedback", response_model=FeedbackPage, operation_id="feedback.list")
    def listing(
        request: Request,
        case_id: str = Query(min_length=1, max_length=160),
        cursor: str = Query("", max_length=160),
        limit: int = Query(20, ge=1, le=50),
        principal: Principal = Depends(reader),
    ):
        query(request, {"case_id", "cursor", "limit"})
        context = security.read_context(request, principal)
        with services.application_state.read(context) as session:
            return session.feedback.list(case_id, context, after=cursor, limit=limit)

    @app.post(
        "/v1/feedback",
        status_code=201,
        response_model=FeedbackRevision,
        operation_id="feedback.submit",
    )
    def submit(
        body: SubmitFeedback,
        request: Request,
        principal: Principal = Depends(writer),
        key: str = Depends(require_idempotency),
    ):
        query(request)
        context = security.mutation_context(
            request, principal, key, purpose_code="product_feedback"
        )
        with services.application_state.write(context) as session:
            return session.feedback.submit(body, context)

    @app.get(
        "/v1/feedback-operations/{key}",
        response_model=FeedbackRevision,
        operation_id="feedback.operation",
    )
    def operation(
        key: str,
        request: Request,
        request_sha256: str = Query(pattern=r"^[a-f0-9]{64}$"),
        principal: Principal = Depends(reader),
    ):
        query(request, {"request_sha256"})
        context = security.read_context(request, principal)
        with services.application_state.read(context) as session:
            return session.feedback.operation(key, request_sha256, context)

    @app.get(
        "/v1/feedback/{feedback_id}", response_model=FeedbackRevision, operation_id="feedback.get"
    )
    def get(
        feedback_id: str,
        request: Request,
        revision: int | None = Query(None, ge=1),
        principal: Principal = Depends(reader),
    ):
        query(request, {"revision"})
        context = security.read_context(request, principal)
        with services.application_state.read(context) as session:
            return session.feedback.get(feedback_id, context, revision)

    @app.get(
        "/v1/feedback/{feedback_id}/history",
        response_model=FeedbackPage,
        operation_id="feedback.history",
    )
    def history(
        feedback_id: str,
        request: Request,
        before: int | None = Query(None, ge=1),
        limit: int = Query(20, ge=1, le=50),
        principal: Principal = Depends(reader),
    ):
        query(request, {"before", "limit"})
        context = security.read_context(request, principal)
        with services.application_state.read(context) as session:
            return session.feedback.history(feedback_id, context, before=before, limit=limit)

    @app.post(
        "/v1/feedback/{feedback_id}/triage",
        response_model=FeedbackRevision,
        operation_id="feedback.triage",
    )
    def triage(
        feedback_id: str,
        body: TriageFeedback,
        request: Request,
        principal: Principal = Depends(reviewer),
        key: str = Depends(require_idempotency),
    ):
        query(request)
        context = security.mutation_context(
            request, principal, key, purpose_code="product_feedback"
        )
        with services.application_state.write(context) as session:
            return session.feedback.triage(feedback_id, body, context)
