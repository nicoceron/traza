"""Buyer intent is retained in report records with declaration limits, not source claims."""

from datetime import UTC, datetime
from types import SimpleNamespace

from cpdi_contracts import canonical_json_hash
from cpdi_contracts.workflows import WorkContent, WorkRevision
from cpdi_reports.workflows import workflow_report_input, workflow_template


def test_report_keeps_industry_version_channel_and_offering_separate():
    commercial = {
        "schema_version": "buyer-intent/1",
        "buyer_channel": "public_institutions",
        "buyer_industry": {
            "status": "declared",
            "scheme": "CIIU",
            "version": "isolated-test",
            "code": "0000",
        },
    }
    content = WorkContent.model_validate(
        {
            "owner": "test-actor",
            "scope": {
                "question": "Isolated report",
                "geography": "National",
                "as_of": "2026-10-02",
                "offering_kind": "service",
                "commercial_context": commercial,
            },
            "qualification": {},
            "decision": {
                "disposition": "needs_information",
                "rationale": "Missing real classification evidence",
            },
        }
    )
    draft = WorkRevision.model_construct(
        case_id="test-buyer-case",
        tenant_id="test-tenant",
        kind="opportunity",
        revision=1,
        title="Isolated buyer report",
        content=content,
        evidence=[],
        updated_by="test-actor",
        updated_at=datetime(2026, 10, 2, tzinfo=UTC),
        decision_by="test-actor",
        decision_at=datetime(2026, 10, 2, tzinfo=UTC),
        previous_sha256=None,
        reopened_reason=None,
        sha256="",
    )
    digest = canonical_json_hash(draft.model_dump(mode="json", exclude={"sha256"}))
    work = WorkRevision.model_validate({**draft.model_dump(mode="json"), "sha256": digest})
    request = SimpleNamespace(
        report_id="test-buyer-report",
        parameters={"case_id": work.case_id, "revision": 1, "sha256": digest},
    )
    report = workflow_report_input(request, work, workflow_template())
    entry = next(
        entry
        for section in report.sections
        for entry in section["entries"]
        if entry["label"] == "Alcance explícito"
    )
    assert entry["record"]["commercial_context"] == commercial
    assert entry["record"]["offering_kind"] == "service"
    assert "Instituciones públicas" in entry["text"]
    assert "Servicios" in entry["text"]
    assert "isolated-test" in entry["text"]
    assert "pendiente de verificación" in entry["text"]
    assert "no filtro fuente ni cruce sectorial" in entry["text"]
