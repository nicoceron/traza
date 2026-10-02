"""Read current unfinished owners and exact authorized destination records."""

# ruff: noqa: B008
from fastapi import Depends, Query, Request
from fastapi.responses import JSONResponse

from cpdi_contracts import ContractViolation, Principal
from cpdi_contracts.unfinished_work import (
    CaseReportRun,
    RunFilters,
    RunKind,
    UnfinishedWorkPage,
    WatchOccurrence,
)


def register_unfinished_work_routes(app, services, security):
    authenticated = security.principal_dependency()
    reader = security.require("case:read", resource_type="case_collection")

    def query(request, allowed=()):
        values = request.query_params
        if set(values) - set(allowed) or len(values.multi_items()) != len(values):
            raise ContractViolation("Unsupported run query.", code="WORKSPACE_RUN_QUERY_INVALID")

    def private(value):
        return JSONResponse(
            value.model_dump(mode="json"), headers={"Cache-Control": "no-store, private"}
        )

    @app.get(
        "/v1/unfinished-work",
        response_model=UnfinishedWorkPage,
        operation_id="workspace.unfinished",
    )
    def unfinished(
        request: Request,
        kind: RunKind | None = None,
        limit: int = Query(5, ge=1, le=50),
        cursor: str | None = Query(None, max_length=2000),
        principal: Principal = Depends(authenticated),
    ):
        query(request, {"kind", "limit", "cursor"})
        context = security.read_context(request, principal, purpose_code="unfinished_work")
        with services.application_state.read(context) as session:
            return private(
                session.unfinished_work.list(
                    RunFilters(kind=kind), context, limit=limit, cursor=cursor
                )
            )

    @app.get(
        "/v1/watches/{watch_id}/occurrences/{dispatch_id}",
        response_model=WatchOccurrence,
        operation_id="repeat.watch_occurrence",
    )
    def occurrence(
        watch_id: str,
        dispatch_id: str,
        request: Request,
        principal: Principal = Depends(reader),
    ):
        query(request)
        context = security.read_context(request, principal, purpose_code="unfinished_work")
        with services.application_state.read(context) as session:
            return private(
                session.repeated_work.scheduled_occurrence(dispatch_id, context, watch_id=watch_id)
            )

    @app.get(
        "/v1/workflows/{case_id}/reports/{report_id}",
        response_model=CaseReportRun,
        operation_id="workflows.report",
    )
    def report(
        case_id: str,
        report_id: str,
        request: Request,
        principal: Principal = Depends(reader),
    ):
        query(request)
        context = security.read_context(request, principal, purpose_code="unfinished_work")
        with services.application_state.read(context) as session:
            return private(session.workflows.report(case_id, report_id, context))
