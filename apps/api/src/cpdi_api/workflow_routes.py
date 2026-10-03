"""Closed private workflow commands. Only producers supply source observations."""

# Dependencies are constructed once during app composition.
# ruff: noqa: B008

from datetime import UTC, datetime

from fastapi import Depends, Query, Request

from cpdi_api.security import require_idempotency
from cpdi_contracts import (
    DependencyUnavailable,
    NotFound,
    Principal,
    ReportRequestState,
    canonical_json_hash,
)
from cpdi_contracts.policy import ApplyPolicyRequest
from cpdi_contracts.screening_usage import ReconcileScreening, ScreeningOperation
from cpdi_contracts.workflow_policy import pinned_policy, policy_gaps
from cpdi_contracts.workflows import (
    CreateWorkRequest,
    IssueWorkReport,
    RefreshWorkRequest,
    UpdateWorkRequest,
    WorkEvidence,
    WorkHistoryPage,
    WorkPage,
    WorkRevision,
    approval_gaps,
    quote_comparison,
)


def _evidence(
    kind: str, identity: str, revision: str, payload: dict, *, complete: bool, observed_at=None
) -> WorkEvidence:
    digest = canonical_json_hash(payload)
    return WorkEvidence(
        evidence_id=f"we-{canonical_json_hash([kind, identity])}",
        kind=kind,
        source_identity=identity,
        source_revision=revision,
        payload=payload,
        sha256=digest,
        complete=complete,
        observed_at=observed_at or datetime.now(UTC),
    )


def register_workflow_routes(app, services, security):
    reader = security.require("case:read", resource_type="case")
    writer = security.require("case:write", resource_type="case")
    creator = security.require("case:create", resource_type="case")
    reporter = security.require("report:create", resource_type="case")

    @app.get("/v1/workflows", response_model=WorkPage, operation_id="workflows.list")
    def work_list(
        request: Request,
        principal: Principal = Depends(reader),
        limit: int = Query(20, ge=1, le=50),
        cursor: str | None = None,
        query: str = Query("", max_length=120),
        kind: str = "",
        candidate_id: str = Query("", pattern=r"^(?:company-candidate-[a-f0-9]{64})?$"),
    ):
        context = security.read_context(request, principal)
        with services.application_state.read(context) as session:
            return session.workflows.list(
                context,
                limit=limit,
                cursor=cursor,
                query=query,
                kind=kind,
                candidate_id=candidate_id,
            )

    @app.get("/v1/workspace/members", operation_id="workflows.members")
    def members(request: Request, principal: Principal = Depends(reader)):
        context = security.read_context(request, principal)
        with services.application_state.read(context) as session:
            return {"items": session.workflows.members(context)}

    @app.get(
        "/v1/workflow-operations/{operation_key}",
        response_model=WorkRevision,
        operation_id="workflows.operation",
    )
    def operation(
        operation_key: str,
        request: Request,
        request_sha256: str = Query(pattern=r"^[a-f0-9]{64}$"),
        principal: Principal = Depends(reader),
    ):
        context = security.read_context(request, principal)
        with services.application_state.read(context) as session:
            result = session.workflows.operation(operation_key, request_sha256, context)
        if result is None:
            raise NotFound("Operation not yet committed.", code="WORK_OPERATION_NOT_FOUND")
        return result

    @app.post(
        "/v1/workflows",
        response_model=WorkRevision,
        status_code=201,
        operation_id="workflows.create",
    )
    def create(
        body: CreateWorkRequest,
        request: Request,
        principal: Principal = Depends(creator),
        key: str = Depends(require_idempotency),
    ):
        context = security.mutation_context(
            request, principal, key, purpose_code="private_workflow"
        )
        with services.application_state.read(context) as session:
            replay = session.workflows.operation(
                key,
                canonical_json_hash({"action": "create", "body": body.model_dump(mode="json")}),
                context,
            )
            if replay is not None:
                return replay
        evidence = []
        if body.kind == "opportunity":
            with services.application_state.read(context) as session:
                saved = session.cases.get_opportunity(body.opportunity_case_id, context)
            evidence.append(
                _evidence(
                    "procurement",
                    saved.snapshot.snapshot_id,
                    saved.snapshot.source_revision,
                    saved.model_dump(mode="json"),
                    complete=not saved.snapshot.truncated,
                    observed_at=saved.snapshot.observed_at,
                )
            )
        elif body.kind in {"shortlist", "relationship"}:
            if services.company_directory is None:
                raise DependencyUnavailable(
                    "Directory unavailable.", code="COMPANY_DIRECTORY_DISABLED"
                )
            for identifier in body.candidate_ids:
                candidate = services.company_directory.lookup_candidate(identifier)
                # Internal enrichment fields do not belong in the persisted product DTO.
                candidate = {
                    k: v
                    for k, v in candidate.items()
                    if k not in {"nit_base", "calculated_check_digit"}
                }
                evidence.append(
                    _evidence(
                        "directory",
                        identifier,
                        candidate["revision_id"],
                        candidate,
                        complete=True,
                        observed_at=candidate["observed_at"],
                    )
                )
        elif body.kind == "market":
            if services.survey_briefs is None:
                raise DependencyUnavailable(
                    "Reviewed market briefs unavailable.", code="SURVEY_BRIEF_DISABLED"
                )
            from cpdi_api.survey_brief_models import SurveyBrief

            result = SurveyBrief.model_validate(
                services.survey_briefs.build(body.market_query, body.market_family, 20)
            ).model_dump(mode="json", exclude_unset=True)
            evidence.append(
                _evidence(
                    "survey",
                    canonical_json_hash([body.market_query, body.market_family]),
                    canonical_json_hash(result),
                    result,
                    complete=False,
                )
            )
        with services.application_state.write(context) as session:
            return session.workflows.create(body, evidence, context)

    @app.get("/v1/workflows/{case_id}", response_model=WorkRevision, operation_id="workflows.get")
    def get(
        case_id: str,
        request: Request,
        principal: Principal = Depends(reader),
        revision: int | None = Query(None, ge=1),
    ):
        context = security.read_context(request, principal)
        with services.application_state.read(context) as session:
            return session.workflows.get(case_id, context, revision)

    @app.get(
        "/v1/workflows/{case_id}/history",
        response_model=WorkHistoryPage,
        operation_id="workflows.history",
    )
    def history(
        case_id: str,
        request: Request,
        principal: Principal = Depends(reader),
        limit: int = Query(20, ge=1, le=50),
        cursor: str | None = None,
    ):
        context = security.read_context(request, principal)
        with services.application_state.read(context) as session:
            return session.workflows.history(case_id, context, limit=limit, cursor=cursor)

    @app.post(
        "/v1/workflows/{case_id}", response_model=WorkRevision, operation_id="workflows.update"
    )
    def update(
        case_id: str,
        body: UpdateWorkRequest,
        request: Request,
        principal: Principal = Depends(writer),
        key: str = Depends(require_idempotency),
    ):
        context = security.mutation_context(
            request, principal, key, purpose_code="private_workflow"
        )
        with services.application_state.write(context) as session:
            return session.workflows.update(case_id, body, context)

    @app.post(
        "/v1/workflows/{case_id}/policy",
        response_model=WorkRevision,
        operation_id="workflows.apply_policy",
    )
    def apply_policy(
        case_id: str,
        body: ApplyPolicyRequest,
        request: Request,
        principal: Principal = Depends(writer),
        key: str = Depends(require_idempotency),
    ):
        context = security.mutation_context(
            request, principal, key, purpose_code="private_workflow"
        )
        with services.application_state.write(context) as session:
            return session.workflows.apply_policy(case_id, body, context)

    @app.get("/v1/workflows/{case_id}/readiness", operation_id="workflows.readiness")
    def readiness(case_id: str, request: Request, principal: Principal = Depends(reader)):
        context = security.read_context(request, principal)
        with services.application_state.read(context) as session:
            work = session.workflows.get(case_id, context)
            # Read-time state of retained private-list matches against each list head.
            lists = session.private_lists.use_states(context.tenant_id, work.content, work.evidence)
            relationship_gaps = session.workflows.relationship_gaps(work, context)
        return {
            "revision": work.revision,
            "approval_gaps": approval_gaps(
                work.content,
                max(work.content.scope.as_of, datetime.now(UTC).date()),
                has_published_policy=pinned_policy(work.evidence) is not None,
            )
            + policy_gaps(work.content, work.evidence, datetime.now(UTC))
            + relationship_gaps
            + (
                ["PUBLISHED_POLICY_REQUIRED"]
                if work.kind == "relationship" and pinned_policy(work.evidence) is None
                else []
            )
            + [
                "PRIVATE_LIST_RECHECK_REQUIRED:" + use.check_id
                for use in lists
                if use.required and use.state != "current"
            ],
            "private_lists": [use.model_dump(mode="json") for use in lists],
            "quotes": quote_comparison(work.content.shortlist, work.content.scope.as_of)
            if work.content.shortlist
            else None,
        }

    @app.post(
        "/v1/workflows/{case_id}/screening",
        response_model=WorkRevision,
        operation_id="workflows.screening",
    )
    async def screening(
        case_id: str,
        body: RefreshWorkRequest,
        request: Request,
        principal: Principal = Depends(writer),
        key: str = Depends(require_idempotency),
    ):
        from cpdi_api.workflow_screening import ScreeningRefreshService

        context = security.mutation_context(
            request, principal, key, purpose_code="organization_due_diligence"
        )
        return await ScreeningRefreshService(
            services.application_state, services.organization_reads
        ).interactive(case_id, body, context, services.capability_gate)

    @app.get(
        "/v1/screening-operations/{operation_key}",
        response_model=ScreeningOperation,
        operation_id="workflows.screening.operation",
    )
    def screening_operation(
        operation_key: str,
        request: Request,
        request_sha256: str = Query(pattern=r"^[a-f0-9]{64}$"),
        principal: Principal = Depends(reader),
    ):
        context = security.read_context(request, principal)
        with services.application_state.read(context) as session:
            result = session.screening_usage.operation(operation_key, request_sha256, context)
        if result is None:
            raise NotFound("Screening operation not found.", code="SCREENING_OPERATION_NOT_FOUND")
        return result

    @app.post(
        "/v1/screening-operations/{operation_key}/reconcile",
        response_model=ScreeningOperation,
        operation_id="workflows.screening.reconcile",
    )
    def reconcile_screening(
        operation_key: str,
        body: ReconcileScreening,
        request: Request,
        principal: Principal = Depends(writer),
    ):
        context = security.mutation_context(
            request, principal, operation_key, purpose_code="screening_reconciliation"
        )
        with services.application_state.write(context) as session:
            return session.screening_usage.reconcile(
                operation_key, body.request_sha256, context, cancel=body.action == "cancel"
            )

    @app.post(
        "/v1/workflows/{case_id}/reports",
        response_model=ReportRequestState,
        status_code=202,
        operation_id="workflows.reports.create",
    )
    def issue(
        case_id: str,
        body: IssueWorkReport,
        request: Request,
        principal: Principal = Depends(reporter),
        key: str = Depends(require_idempotency),
    ):
        context = security.mutation_context(
            request, principal, key, purpose_code="report_generation"
        )
        with services.application_state.write(context) as session:
            return session.workflows.request_report(case_id, body, context)

    @app.get("/v1/workflows/{case_id}/reports", operation_id="workflows.reports.list")
    def reports(case_id: str, request: Request, principal: Principal = Depends(reader)):
        context = security.read_context(request, principal)
        with services.application_state.read(context) as session:
            return {"items": session.workflows.reports(case_id, context)}

    @app.post(
        "/v1/workflows/{case_id}/reports/{report_id}/execute",
        response_model=ReportRequestState,
        operation_id="workflows.reports.execute",
    )
    def execute(
        case_id: str,
        report_id: str,
        request: Request,
        principal: Principal = Depends(reporter),
        key: str = Depends(require_idempotency),
    ):
        del key
        context = security.read_context(request, principal)
        with services.application_state.read(context) as session:
            session.workflows.get(case_id, context)
            ids = {
                str(item["state"].report_id) for item in session.workflows.reports(case_id, context)
            }
        if report_id not in ids:
            raise NotFound("Report is outside this case.")
        if services.case_reports is None:
            raise DependencyUnavailable(
                "Report executor unavailable.", code="CASE_REPORT_EXECUTOR_DISABLED"
            )
        return services.case_reports.run(report_id, context)
