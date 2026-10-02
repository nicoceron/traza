"""Reports preserve the whole historical assessment, never currently withheld quote bytes."""

from datetime import UTC, datetime
from types import SimpleNamespace

from cpdi_contracts import canonical_json_hash
from cpdi_contracts.commercial_assessments import CommercialAssessment
from cpdi_contracts.workflows import WorkContent, WorkRevision
from cpdi_reports.retained import report_fields
from cpdi_reports.workflows import workflow_report_input, workflow_template


def test_human_assessment_group_keeps_refs_scope_dates_and_no_citation_text():
    raw = dict(
        schema_version="commercial-assessment/1",
        assessment_id="test-fit",
        kind="specification_fit",
        candidate_evidence_id=None,
        scope_sha256="a" * 64,
        requirement="Isolated requirement",
        conclusion="unknown",
        rationale="Requires a current authorized documentary review.",
        citations=[],
        certificate=None,
        assessed_by="actor-test",
        assessed_at="2026-10-02T12:00:00Z",
    )
    assessment = CommercialAssessment.model_validate({**raw, "sha256": canonical_json_hash(raw)})
    content = WorkContent.model_validate(
        {
            "owner": "actor-test",
            "scope": {"question": "Isolated fit", "geography": "National", "as_of": "2026-10-02"},
            "qualification": {},
            "decision": {
                "disposition": "needs_information",
                "rationale": "Needs authorized evidence",
            },
            "commercial_assessments": [assessment.model_dump(mode="json")],
        }
    )
    work = WorkRevision.model_construct(
        case_id="case-test",
        tenant_id="tenant-test",
        kind="opportunity",
        revision=2,
        title="Isolated assessment",
        content=content,
        evidence=[],
        updated_by="actor-test",
        updated_at=datetime(2026, 10, 2, tzinfo=UTC),
        decision_by="actor-test",
        decision_at=datetime(2026, 10, 2, tzinfo=UTC),
        previous_sha256="b" * 64,
        reopened_reason=None,
        sha256="c" * 64,
    )
    request = SimpleNamespace(
        report_id="report-test",
        parameters={"case_id": work.case_id, "revision": 2, "sha256": work.sha256},
    )
    report = workflow_report_input(request, work, workflow_template())
    section = next(
        s for s in report.sections if s["title"] == "Evaluaciones comerciales con referencias"
    )
    assert section["entries"][0]["record"] == [assessment.model_dump(mode="json")]
    assert "no autenticación del emisor" in section["entries"][0]["label"]
    fields = report_fields(report)
    grouped = [f for f in fields if f.field_id == "commercial_assessments"]
    assert len(grouped) == 1
    assert grouped[0].value == [assessment.model_dump(mode="json")]
    assert not any(f.field_id.startswith("commercial_assessments.") for f in fields)
    assert "vigencia actuales" in grouped[0].context
    # No added section or content key for old reports; original label formatting stays intact.
    legacy = work.model_copy(
        update={"content": content.model_copy(update={"commercial_assessments": []})}
    )
    legacy_report = workflow_report_input(request, legacy, workflow_template())
    assert len(legacy_report.sections) == len(report.sections) - 1
    assert "commercial_assessments" not in legacy.content.model_dump(mode="json")
