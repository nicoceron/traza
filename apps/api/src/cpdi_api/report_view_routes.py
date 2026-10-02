"""Private retained report views and explicit redacted derivatives, never source fetches."""

# ruff: noqa: B008
from fastapi import Depends, Query, Request

from cpdi_api.security import require_idempotency
from cpdi_contracts import ContractViolation, DependencyUnavailable, Principal
from cpdi_contracts.report_views import (
    CreateReportDerivative,
    RedactionPreview,
    ReportDerivative,
    RetainedReportView,
    SelectReportFields,
)


def _closed(request, keys):
    names = [name for name, _ in request.query_params.multi_items()]
    if len(names) != len(set(names)) or set(names) - keys:
        raise ContractViolation("Unknown or duplicate query.", code="REQUEST_VALIDATION_FAILED")


def register_report_view_routes(app, services, security):
    reader = security.require("report:read", resource_type="case")
    creator = security.require("report:create", resource_type="case")

    def retained():
        if services.report_views is None:
            raise DependencyUnavailable(
                "Retained report reader is unavailable.", code="REPORT_VIEW_DISABLED"
            )
        return services.report_views

    @app.get(
        "/v1/workflows/{case_id}/reports/{report_id}/view",
        response_model=RetainedReportView,
        operation_id="workflows.reports.view",
    )
    def view(
        case_id: str,
        report_id: str,
        request: Request,
        version: int = Query(ge=0),
        principal: Principal = Depends(reader),
    ):
        _closed(request, {"version"})
        return retained().view(
            case_id, report_id, version, security.read_context(request, principal)
        )

    @app.post(
        "/v1/workflows/{case_id}/reports/{report_id}/redaction-preview",
        response_model=RedactionPreview,
        operation_id="workflows.reports.redaction_preview",
    )
    def preview(
        case_id: str,
        report_id: str,
        body: SelectReportFields,
        request: Request,
        principal: Principal = Depends(creator),
    ):
        _closed(request, set())
        return retained().preview(
            case_id, report_id, body, security.read_context(request, principal)
        )

    @app.post(
        "/v1/workflows/{case_id}/reports/{report_id}/derivatives",
        response_model=ReportDerivative,
        status_code=201,
        operation_id="workflows.reports.derivative_create",
    )
    def create(
        case_id: str,
        report_id: str,
        body: CreateReportDerivative,
        request: Request,
        principal: Principal = Depends(creator),
        key: str = Depends(require_idempotency),
    ):
        _closed(request, set())
        context = security.mutation_context(
            request, principal, key, purpose_code="report_generation"
        )
        return retained().create(case_id, report_id, body, context)

    @app.get(
        "/v1/report-derivatives/{report_id}",
        response_model=ReportDerivative,
        operation_id="reports.derivative_get",
    )
    def derivative(report_id: str, request: Request, principal: Principal = Depends(reader)):
        _closed(request, set())
        context = security.read_context(request, principal)
        with services.application_state.read(context) as session:
            return session.report_views.get(report_id, context)

    @app.get(
        "/v1/report-derivative-operations/{key}",
        response_model=ReportDerivative,
        operation_id="reports.derivative_reconcile",
    )
    def operation(
        key: str,
        request: Request,
        request_sha256: str = Query(pattern="^[a-f0-9]{64}$"),
        principal: Principal = Depends(creator),
    ):
        _closed(request, {"request_sha256"})
        context = security.read_context(request, principal)
        with services.application_state.read(context) as session:
            return session.report_views.operation(key, request_sha256, context)
