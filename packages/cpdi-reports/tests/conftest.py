from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path

import pytest

from cpdi_contracts import (
    AnalyticalQueryResponse,
    EvidenceRef,
    HashRef,
    QueryColumn,
    ReadContext,
    ReportRequest,
    ReportRequestState,
    canonical_json_hash,
)
from cpdi_reports import DECISION_BRIEF_V1, ReportInputBuilder, ReportTemplateRegistry

NOW = datetime(2026, 8, 27, 15, 0, tzinfo=UTC)


class FixedClock:
    def now_utc(self) -> datetime:
        return NOW


class FixtureQueryService:
    def __init__(self, *, evidence: list[EvidenceRef] | None = None) -> None:
        self.evidence = evidence if evidence is not None else [query_evidence()]
        self.calls: list[tuple[str, dict, ReadContext]] = []

    def execute_by_id(self, approved_query_id, parameters, context):
        self.calls.append((approved_query_id, dict(parameters), context))
        return AnalyticalQueryResponse(
            query_execution_id="query-0001",
            query_hash=HashRef(hex_digest="1" * 64),
            columns=[
                QueryColumn(name="department_code", logical_type="string"),
                QueryColumn(name="demand_index", logical_type="double"),
            ],
            rows=[["11", 1.7]],
            row_count=1,
            truncated=False,
            result_hash=HashRef(hex_digest="2" * 64),
            evidence=self.evidence,
            duration_ms=7,
            warnings=[],
        )


def executable_report_registry() -> ReportTemplateRegistry:
    """Use an actually executable P17 query for offline P18 unit fixtures."""

    query = replace(
        DECISION_BRIEF_V1.queries[0],
        approved_query_id="organization-profile-v1",
    )
    return ReportTemplateRegistry([replace(DECISION_BRIEF_V1, queries=(query,))])


class FakeReportState:
    def __init__(self) -> None:
        self.records: dict[str, ReportRequestState] = {}

    def create(self, request, context):
        if request.report_id in self.records:
            return self.records[str(request.report_id)]
        state = ReportRequestState(
            report_id=request.report_id,
            tenant_id=request.tenant_id,
            requested_by=request.requested_by,
            template_code=request.template_code,
            template_version=request.template_version,
            parameters_hash=HashRef(hex_digest=canonical_json_hash(request.parameters)),
            status="pending",
            created_at=NOW,
            updated_at=NOW,
            version=0,
        )
        self.records[str(request.report_id)] = state
        return state

    def get(self, report_id, context):
        return self.records[str(report_id)]

    def mark_running(self, report_id, dagster_run_id, context):
        prior = self.records[str(report_id)]
        state = prior.model_copy(
            update={
                "status": "running",
                "dagster_run_id": dagster_run_id,
                "version": prior.version + 1,
            }
        )
        self.records[str(report_id)] = state
        return state

    def complete(self, result, dagster_run_id, context):
        prior = self.records[str(result.report_id)]
        state = prior.model_copy(
            update={
                "status": result.status,
                "dagster_run_id": dagster_run_id,
                "result": result,
                "version": prior.version + 1,
            }
        )
        self.records[str(result.report_id)] = state
        return state

    def fail(self, report_id, safe_code, dagster_run_id, context):
        prior = self.records[str(report_id)]
        state = prior.model_copy(
            update={
                "status": "failed",
                "dagster_run_id": dagster_run_id,
                "safe_error_code": safe_code,
                "version": prior.version + 1,
            }
        )
        self.records[str(report_id)] = state
        return state


def query_evidence(*, object_id: str = "query-0001") -> EvidenceRef:
    return EvidenceRef(
        evidence_id=f"evidence-{object_id}",
        evidence_type="query_execution",
        object_id=object_id,
        source_revision_id="revision-0001",
        label="Approved territorial query",
        access_class="authorized",
        as_of=NOW,
    )


def read_context(*, tenant: str = "tenant-a", principal: str = "analyst-a") -> ReadContext:
    return ReadContext(
        trace_id="trace-report",
        principal_id=principal,
        tenant_id=tenant,
        purpose_code="decision_support",
        as_of=NOW,
    )


def full_request(*, report_id: str = "report-001") -> ReportRequest:
    return ReportRequest(
        report_id=report_id,
        template_code="decision-brief",
        template_version=1,
        tenant_id="tenant-a",
        requested_by="analyst-a",
        locale="es-CO",
        parameters={"department_code": "11"},
        idempotency_key=f"idempotency-{report_id}",
    )


@pytest.fixture
def built_input():
    query = FixtureQueryService()
    builder = ReportInputBuilder(executable_report_registry(), query, clock=FixedClock())
    return builder.build(full_request(), read_context())


@pytest.fixture
def repository_root() -> Path:
    return Path(__file__).resolve().parents[3]
