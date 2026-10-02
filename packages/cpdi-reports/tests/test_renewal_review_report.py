"""Historical hypotheses are an inseparable report group, never an open-tender badge."""

import json
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

from cpdi_contracts.renewal_reviews import RenewalReview
from cpdi_contracts.workflows import WorkContent, WorkRevision
from cpdi_reports.retained import report_fields
from cpdi_reports.workflows import workflow_report_input, workflow_template

FIXTURE = Path(__file__).parents[3] / "fixtures/opportunities/contract-renewal-review.json"


def test_whole_proof_rule_actor_and_limits_are_one_selectable_group():
    record = RenewalReview.model_validate(json.loads(FIXTURE.read_text())["review"])
    content = WorkContent.model_validate(
        {
            "owner": "actor-test",
            "scope": {
                "question": "Isolated renewal review",
                "geography": "Colombia",
                "as_of": "2026-10-02",
            },
            "qualification": {},
            "decision": {
                "disposition": "needs_information",
                "rationale": "Review official notices",
            },
            "renewal_reviews": [record.model_dump(mode="json")],
        }
    )
    work = WorkRevision.model_construct(
        case_id="case-test",
        tenant_id="tenant-test",
        kind="opportunity",
        revision=2,
        title="Isolated historical hypothesis",
        content=content,
        evidence=[],
        updated_by="actor-test",
        updated_at=datetime(2026, 10, 2, tzinfo=UTC),
        decision_by="actor-test",
        decision_at=datetime(2026, 10, 2, tzinfo=UTC),
        previous_sha256="a" * 64,
        reopened_reason=None,
        sha256="c" * 64,
    )
    request = SimpleNamespace(
        report_id="report-test",
        parameters={"case_id": work.case_id, "revision": 2, "sha256": work.sha256},
    )
    report = workflow_report_input(request, work, workflow_template())
    group = next(
        section
        for section in report.sections
        if section["title"] == "Hipótesis de renovación sin confirmar"
    )
    entry = group["entries"][0]
    assert entry["record"] == [record.model_dump(mode="json")]
    for literal in [
        record.preview.proof.row.source_status,
        record.preview.proof.proof_id,
        record.preview.request.planning_date.isoformat(),
        record.preview.principal_id,
        record.rationale,
        *record.preview.limitations,
    ]:
        assert literal in entry["text"]
    assert "no licitación abierta" in entry["label"]
    fields = [
        field for field in report_fields(report) if field.field_id.startswith("renewal_reviews")
    ]
    assert len(fields) == 1 and fields[0].field_id == "renewal_reviews"
    assert fields[0].value == [record.model_dump(mode="json")]
    assert "límites" in fields[0].context

    # This optional section never rewrites previous adapter rows or payload keys.
    legacy = work.model_copy(update={"content": content.model_copy(update={"renewal_reviews": []})})
    prior = workflow_report_input(request, legacy, workflow_template())
    assert prior.sections == [section for section in report.sections if section is not group]
    assert "renewal_reviews" not in legacy.content.model_dump(mode="json")
    assert "renewal_reviews" not in prior.model_dump_json()
