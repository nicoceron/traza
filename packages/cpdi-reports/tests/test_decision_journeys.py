from __future__ import annotations

import json
from pathlib import Path

import pytest
from conftest import FixedClock, query_evidence, read_context

from cpdi_contracts import (
    AnalyticalQueryResponse,
    EvidenceRef,
    HashRef,
    QueryColumn,
    ReportRequest,
)
from cpdi_reports import (
    APPROVED_QUERY_VIEWS,
    ClaimVerifier,
    InMemoryEvidenceResolver,
    JinjaReportRenderer,
    ReportInputBuilder,
    default_report_registry,
    report_journey_registry,
)


class JourneyQueryService:
    def __init__(self, *, evidence: list[EvidenceRef] | None = None) -> None:
        self.calls: list[str] = []
        self.evidence = (
            evidence
            if evidence is not None
            else [
                query_evidence().model_copy(update={"source_revision_id": "revision-synthetic-001"})
            ]
        )

    def execute_by_id(self, approved_query_id, parameters, context):
        del parameters, context
        self.calls.append(approved_query_id)
        return AnalyticalQueryResponse(
            query_execution_id=f"query-{len(self.calls):04d}",
            query_hash=HashRef(hex_digest="1" * 64),
            columns=[
                QueryColumn(name="geography_code", logical_type="string"),
                QueryColumn(name="value", logical_type="double"),
            ],
            rows=[["05001", 12.5]],
            row_count=1,
            truncated=False,
            result_hash=HashRef(hex_digest="2" * 64),
            evidence=self.evidence,
            duration_ms=4,
            warnings=[],
        )


def request(template_code: str) -> ReportRequest:
    parameters = {
        "geography_version_id": "divipola-2025",
        "geography_code": "05001",
        "period_start": "2025-01-01",
        "period_end": "2025-12-31",
        "unit": "percent",
        "source_revision_id": "revision-synthetic-001",
        "entity_id": "entity-synthetic-001",
    }
    if template_code == "company-counterparty-review":
        parameters.pop("source_revision_id")
        parameters["materialization_id"] = "company-materialization-synthetic-001"
    return ReportRequest(
        report_id=f"report-{template_code}",
        template_code=template_code,
        template_version=1,
        tenant_id="tenant-a",
        requested_by="analyst-a",
        locale="es-CO",
        parameters=parameters,
        idempotency_key=f"idempotency-{template_code}-001",
    )


@pytest.mark.parametrize(
    ("template_code", "expected_count"),
    [
        ("territorial-investment-brief", 7),
        ("company-counterparty-review", 5),
        ("market-monitoring", 4),
    ],
)
def test_real_decision_journeys_bind_only_approved_gold_queries(
    template_code: str, expected_count: int
) -> None:
    query = JourneyQueryService()
    report = ReportInputBuilder(default_report_registry(), query, clock=FixedClock()).build(
        request(template_code), read_context()
    )
    assert len(report.sections) == expected_count
    assert len(report.claims) == expected_count
    assert all(section["approved_view_name"].startswith("gold.") for section in report.sections)
    assert all(
        section["source_revision_ids"] == ["revision-synthetic-001"] for section in report.sections
    )
    assert all(section["evidence_ids"] == ["evidence-query-0001"] for section in report.sections)
    assert all(
        section["legal_compliance_conclusion"].startswith("No emitida")
        for section in report.sections
    )
    assert report.generated_for["journey_code"]
    assert len(query.calls) == expected_count


def test_company_journey_exposes_unpromoted_secop_detail_without_fabricating_a_view() -> None:
    journey = report_journey_registry()["company-counterparty-review"]
    coverage = {item[0]: item[1] for item in journey.coverage}
    assert coverage["SECOP contratos/procesos/sanciones a nivel de registro"] == "not_promoted"
    assert all(view in set(APPROVED_QUERY_VIEWS.values()) for view in journey.approved_gold_views)


@pytest.mark.parametrize(
    "template_code",
    ["territorial-investment-brief", "company-counterparty-review", "market-monitoring"],
)
def test_each_journey_template_renders_deterministically(template_code: str) -> None:
    query = JourneyQueryService()
    report = ReportInputBuilder(default_report_registry(), query, clock=FixedClock()).build(
        request(template_code), read_context()
    )
    template = default_report_registry().get(template_code, 1)
    first = JinjaReportRenderer().render(report, template)
    second = JinjaReportRenderer().render(report, template)
    assert first == second
    assert first.content.startswith(b"<!doctype html>")
    assert b"autom" in first.content


def test_missing_section_provenance_fails_verification() -> None:
    query = JourneyQueryService(evidence=[])
    report = ReportInputBuilder(default_report_registry(), query, clock=FixedClock()).build(
        request("market-monitoring"), read_context()
    )
    result = ClaimVerifier(InMemoryEvidenceResolver([])).verify(report, read_context())
    assert not result.passed
    assert "SECTION_SOURCE_REVISION_MISSING" in {failure.code for failure in result.failures}
    assert "SECTION_EVIDENCE_MISSING" in {failure.code for failure in result.failures}


def test_section_preserves_suppression_warnings_and_unresolved_joins() -> None:
    class StatusQueryService(JourneyQueryService):
        def execute_by_id(self, approved_query_id, parameters, context):
            del parameters, context
            self.calls.append(approved_query_id)
            return AnalyticalQueryResponse(
                query_execution_id=f"query-{len(self.calls):04d}",
                query_hash=HashRef(hex_digest="3" * 64),
                columns=[
                    QueryColumn(name="estimate_status", logical_type="string"),
                    QueryColumn(name="quality_status", logical_type="string"),
                    QueryColumn(name="join_status", logical_type="string"),
                ],
                rows=[["suppressed", "warning", "ambiguous"]],
                row_count=1,
                truncated=False,
                result_hash=HashRef(hex_digest="4" * 64),
                evidence=[
                    query_evidence().model_copy(
                        update={"source_revision_id": "revision-synthetic-001"}
                    )
                ],
                duration_ms=4,
                warnings=["UPSTREAM_PARTIAL"],
            )

    report = ReportInputBuilder(
        default_report_registry(), StatusQueryService(), clock=FixedClock()
    ).build(request("market-monitoring"), read_context())
    assert all(section["source_status"] == "warning" for section in report.sections)
    assert all(section["observation_status"] == "suppressed" for section in report.sections)
    assert all(section["source_errors"] == ["UPSTREAM_PARTIAL"] for section in report.sections)
    assert all(
        section["unresolved_joins"] == ["join_status=ambiguous"] for section in report.sections
    )


def test_fixture_is_explicitly_synthetic_and_covers_all_journeys() -> None:
    root = Path(__file__).resolve().parents[3]
    fixture = json.loads(
        (root / "fixtures/reports/decision-journeys.json").read_text(encoding="utf-8")
    )
    assert fixture["fixture_status"] == "SYNTHETIC_TEST_DATA_NOT_OFFICIAL_OBSERVATIONS"
    assert fixture["raw_pii_included"] is False
    assert {item["template_code"] for item in fixture["journeys"]} == {
        "territorial-investment-brief",
        "company-counterparty-review",
        "market-monitoring",
    }
