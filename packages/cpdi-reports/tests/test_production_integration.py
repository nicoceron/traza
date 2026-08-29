from __future__ import annotations

import hashlib
from datetime import UTC, datetime
from pathlib import Path

import pytest
from conftest import (
    FixedClock,
    FixtureQueryService,
    executable_report_registry,
    full_request,
    query_evidence,
    read_context,
)

from cpdi_contracts import (
    DependencyUnavailable,
    HashRef,
    PolicyRejected,
    ReadContext,
    ReportResult,
    RunContext,
)
from cpdi_object_store import LocalFilesystemObjectStore
from cpdi_reports import (
    APPROVED_QUERY_VIEWS,
    ClaimVerifier,
    DurableQueryAuditSink,
    DurableQueryEvidenceResolver,
    InMemoryEvidenceResolver,
    RenderedHtml,
    RenderedPdf,
    ReportExecutionService,
    ReportInputBuilder,
    build_production_report_runtime,
)


def test_query_receipts_are_durable_and_scope_checked(tmp_path: Path) -> None:
    path = tmp_path / "query-audit" / "events.jsonl"
    DurableQueryAuditSink(path).record(
        {
            "event_type": "analytical_query",
            "status": "succeeded",
            "purpose_code": "report_generation",
            "query_execution_id": "query-0001",
            "tenant_id": "tenant-a",
            "principal_id": "analyst-a",
            "request_fingerprint": "a" * 64,
        }
    )
    evidence = query_evidence().model_copy(update={"evidence_id": "evidence_query_query-0001"})
    resolver = DurableQueryEvidenceResolver(path)
    report_context = read_context().model_copy(update={"purpose_code": "report_generation"})
    assert resolver.resolve(evidence, report_context)
    assert not resolver.resolve(
        evidence,
        read_context(tenant="tenant-b").model_copy(update={"purpose_code": "report_generation"}),
    )
    assert not resolver.resolve(
        evidence,
        ReadContext(
            trace_id="trace-report",
            principal_id="other-analyst",
            tenant_id="tenant-a",
            purpose_code="report_generation",
        ),
    )


def test_query_receipts_reject_raw_execution_payload(tmp_path: Path) -> None:
    with pytest.raises(DependencyUnavailable):
        DurableQueryAuditSink(tmp_path / "events.jsonl").record(
            {
                "event_type": "analytical_query",
                "status": "succeeded",
                "rows": [["must-not-persist"]],
            }
        )


class _HtmlRenderer:
    def render(self, report_input, template):
        del report_input, template
        content = b"<html><body>report</body></html>"
        return RenderedHtml(content=content, sha256=hashlib.sha256(content).hexdigest())


class _PdfRenderer:
    def render(self, html, workspace):
        del html, workspace
        content = b"%PDF-1.7\n%%EOF"
        return RenderedPdf(
            content=content,
            sha256=hashlib.sha256(content).hexdigest(),
            page_count=1,
        )


class _Artifacts:
    def __init__(self) -> None:
        self.calls = []

    def finalize(self, request, report_input, html, pdf, context):
        self.calls.append((request, report_input, html, pdf, context))
        return ReportResult(
            report_id=request.report_id,
            status="ready_for_review",
            input_hash=HashRef(hex_digest="1" * 64),
            artifacts=[],
            warnings=[],
            completed_at=datetime(2026, 8, 27, 15, tzinfo=UTC),
        )


def test_execution_service_builds_typed_input_before_rendering(tmp_path: Path) -> None:
    registry = executable_report_registry()
    query = FixtureQueryService()
    verifier = ClaimVerifier(InMemoryEvidenceResolver([query_evidence()]))
    artifacts = _Artifacts()
    service = ReportExecutionService(
        registry=registry,
        input_builder=ReportInputBuilder(registry, query, clock=FixedClock()),
        verifier=verifier,
        html_renderer=_HtmlRenderer(),
        pdf_renderer=_PdfRenderer(),
        artifacts=artifacts,
        workspace=tmp_path,
    )
    result = service.execute(
        full_request(),
        read_context(),
        RunContext(
            trace_id="trace-report",
            pipeline_run_id="run-report-001",
            package_id="P18",
            idempotency_key="report-finalize-001",
            requested_by="analyst-a",
        ),
    )
    assert result.status == "ready_for_review"
    assert len(artifacts.calls) == 1
    report_input = artifacts.calls[0][1]
    assert report_input.__class__.__name__ == "ReportInput"
    assert all(claim.verified for claim in report_input.claims)


def test_execution_service_never_renders_unresolved_claims(tmp_path: Path) -> None:
    registry = executable_report_registry()
    query = FixtureQueryService(evidence=[])
    verifier = ClaimVerifier(InMemoryEvidenceResolver([]))
    artifacts = _Artifacts()
    service = ReportExecutionService(
        registry=registry,
        input_builder=ReportInputBuilder(registry, query, clock=FixedClock()),
        verifier=verifier,
        html_renderer=_HtmlRenderer(),
        pdf_renderer=_PdfRenderer(),
        artifacts=artifacts,
        workspace=tmp_path,
    )
    with pytest.raises(PolicyRejected, match="evidence"):
        service.execute(
            full_request(),
            read_context(),
            RunContext(
                trace_id="trace-report",
                pipeline_run_id="run-report-002",
                package_id="P18",
                idempotency_key="report-finalize-002",
                requested_by="analyst-a",
            ),
        )
    assert not artifacts.calls


def test_production_runtime_refuses_p17_unavailable_report_query(tmp_path: Path) -> None:
    assert "territorial-demand-by-department" not in APPROVED_QUERY_VIEWS
    store = LocalFilesystemObjectStore(tmp_path / "objects")
    runtime = build_production_report_runtime(
        reader_factory=object(),
        object_store=store,
        workspace=tmp_path / "reports",
        audit_path=tmp_path / "query-audit" / "events.jsonl",
        clock=FixedClock(),
    )
    with pytest.raises(DependencyUnavailable) as caught:
        runtime.execution.execute(
            full_request(),
            read_context(),
            RunContext(
                trace_id="trace-report",
                pipeline_run_id="run-report-unavailable",
                package_id="P18",
                idempotency_key="report-finalize-unavailable",
                requested_by="analyst-a",
            ),
        )
    assert caught.value.to_error_detail().code == "P15_DEPARTMENT_DEMAND_CONTRACT_MISSING"
    assert list(store.list_prefix("reports/", limit=100)) == []
