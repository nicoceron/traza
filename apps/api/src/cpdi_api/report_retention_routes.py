"""Current lifecycle authority for exact, durable report-family artifact removal."""

# ruff: noqa: B008
from fastapi import Depends, Query, Request

from cpdi_api.document_routes import closed_query, private
from cpdi_api.security import require_idempotency
from cpdi_contracts import DependencyUnavailable, Principal
from cpdi_contracts.report_retention import (
    ReportRemovalAdmission,
    ReportRemovalStatus,
    ReportRetentionPage,
    ReportRetentionPlan,
    ResumeReportRemoval,
    RetireReportFamily,
)


def register_report_retention_routes(app, services, security):
    manager = security.require("case:lifecycle", resource_type="case")

    def owner():
        if services.report_retention is None:
            raise DependencyUnavailable(
                "Shared report publication and purge storage are required.",
                code="REPORT_RETENTION_UNAVAILABLE",
            )
        return services.report_retention

    @app.get(
        "/v1/lifecycle/cases/{case_id}/reports",
        response_model=ReportRetentionPage,
        operation_id="report_retention.reports",
    )
    def reports(
        case_id: str,
        request: Request,
        after: str = Query("", max_length=160),
        limit: int = Query(20, ge=1, le=50),
        principal: Principal = Depends(manager),
    ):
        closed_query(request, ("after", "limit"))
        context = security.read_context(request, principal)
        with services.application_state.read(context) as session:
            return private(
                session.report_retention.reports(case_id, context, after=after, limit=limit)
            )

    @app.get(
        "/v1/lifecycle/reports/{report_id}/retention-plan",
        response_model=ReportRetentionPlan,
        operation_id="report_retention.plan",
    )
    def plan(report_id: str, request: Request, principal: Principal = Depends(manager)):
        closed_query(request)
        return private(owner().plan(report_id, security.read_context(request, principal)))

    @app.post(
        "/v1/lifecycle/reports/{report_id}/retire",
        response_model=ReportRemovalAdmission,
        operation_id="report_retention.retire",
    )
    def retire(
        report_id: str,
        body: RetireReportFamily,
        request: Request,
        principal: Principal = Depends(manager),
        key: str = Depends(require_idempotency),
    ):
        closed_query(request)
        context = security.mutation_context(
            request, principal, key, purpose_code="private_lifecycle"
        )
        # The immutable admission is the command result. Physical progress is a separate receipt.
        return private(owner().retire(report_id, body, context))

    @app.get(
        "/v1/lifecycle/report-operations/{operation_key}",
        response_model=ReportRemovalAdmission,
        operation_id="report_retention.operation",
    )
    def operation(
        operation_key: str,
        request: Request,
        request_sha256: str = Query(..., pattern=r"^[a-f0-9]{64}$"),
        principal: Principal = Depends(manager),
    ):
        closed_query(request, ("request_sha256",))
        context = security.read_context(request, principal)
        with services.application_state.read(context) as session:
            return private(
                session.report_retention.operation(operation_key, request_sha256, context)
            )

    @app.get(
        "/v1/lifecycle/report-removals/{admission_sha256}",
        response_model=ReportRemovalStatus,
        operation_id="report_retention.status",
    )
    def status(admission_sha256: str, request: Request, principal: Principal = Depends(manager)):
        closed_query(request)
        context = security.read_context(request, principal)
        with services.application_state.read(context) as session:
            return private(session.report_retention.status(admission_sha256, context))

    @app.post(
        "/v1/lifecycle/report-removals/{admission_sha256}/resume",
        response_model=ReportRemovalStatus,
        operation_id="report_retention.resume",
    )
    def resume(
        admission_sha256: str,
        body: ResumeReportRemoval,
        request: Request,
        principal: Principal = Depends(manager),
        key: str = Depends(require_idempotency),
    ):
        closed_query(request)
        context = security.mutation_context(
            request, principal, key, purpose_code="private_lifecycle"
        )
        return private(owner().resume(admission_sha256, context))
