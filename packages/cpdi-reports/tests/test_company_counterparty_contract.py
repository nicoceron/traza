from __future__ import annotations

from conftest import FixedClock, query_evidence, read_context

from cpdi_contracts import AnalyticalQueryResponse, HashRef, QueryColumn, ReportRequest
from cpdi_reports import JinjaReportRenderer, ReportInputBuilder, default_report_registry


class CompanyQueryService:
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, str]]] = []

    def execute_by_id(self, approved_query_id, parameters, context):
        del context
        self.calls.append((approved_query_id, dict(parameters)))
        return AnalyticalQueryResponse(
            query_execution_id=f"query-{len(self.calls):04d}",
            query_hash=HashRef(hex_digest="1" * 64),
            columns=[
                QueryColumn(name="source_revision_id", logical_type="string"),
                QueryColumn(name="quality_status", logical_type="string"),
                QueryColumn(name="join_status", logical_type="string"),
            ],
            rows=[["revision-company-001", "warning", "review_required"]],
            row_count=1,
            truncated=False,
            result_hash=HashRef(hex_digest="2" * 64),
            evidence=[
                query_evidence().model_copy(update={"source_revision_id": "revision-company-001"})
            ],
            duration_ms=1,
            warnings=[],
        )


def test_company_report_binds_entity_revision_and_renders_review_signal_section() -> None:
    query = CompanyQueryService()
    request = ReportRequest(
        report_id="report-company-001",
        template_code="company-counterparty-review",
        template_version=1,
        tenant_id="tenant-a",
        requested_by="analyst-a",
        locale="es-CO",
        parameters={
            "entity_id": "entity-company-001",
            "materialization_id": "company-counterparty-run-001",
        },
        idempotency_key="idempotency-company-001",
    )
    registry = default_report_registry()
    report = ReportInputBuilder(registry, query, clock=FixedClock()).build(request, read_context())
    rendered = JinjaReportRenderer().render(report, registry.get("company-counterparty-review", 1))

    assert len(query.calls) == 5
    assert all(
        parameters
        == {
            "entity_id": "entity-company-001",
            "materialization_id": "company-counterparty-run-001",
        }
        for _query_id, parameters in query.calls
    )
    text = rendered.content.decode("utf-8")
    assert 'id="review-required-signals"' in text
    assert "review_required" in text
    assert "opinión legal" in text.casefold()
    assert "fraud" not in text.casefold()
    assert "compliance" in text.casefold()
