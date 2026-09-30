"""A customer's private-list evidence is labelled as a customer record in case reports."""

from datetime import UTC, datetime
from types import SimpleNamespace

from cpdi_contracts import canonical_json_hash
from cpdi_contracts.workflows import WorkContent, WorkEvidence, WorkRevision
from cpdi_reports.workflows import workflow_report_input, workflow_template


def test_private_list_observation_is_labelled_with_list_and_version():
    payload = {"list": {"name": "Lista aislada de prueba", "version": 3}, "status": "unavailable"}
    evidence = WorkEvidence(
        evidence_id="we-list",
        kind="private_list",
        source_identity="test-only:plist_test",
        source_revision="v3",
        observed_at=datetime(2026, 9, 30, tzinfo=UTC),
        complete=False,
        payload=payload,
        sha256=canonical_json_hash(payload),
    )
    content = WorkContent.model_validate(
        {
            "owner": "actor-test",
            "scope": {"question": "Prueba", "geography": "Nacional", "as_of": "2026-09-30"},
            "decision": {"disposition": "needs_information", "rationale": "Falta información"},
        }
    )
    draft = WorkRevision.model_construct(
        case_id="case-test",
        tenant_id="tenant-test",
        kind="relationship",
        revision=1,
        title="Revisión aislada",
        content=content,
        evidence=[evidence],
        updated_by="actor-test",
        updated_at=datetime(2026, 9, 30, tzinfo=UTC),
        decision_by="actor-test",
        decision_at=datetime(2026, 9, 30, tzinfo=UTC),
        previous_sha256=None,
        reopened_reason=None,
        sha256="",
    )
    digest = canonical_json_hash(draft.model_dump(mode="json", exclude={"sha256"}))
    work = WorkRevision.model_validate({**draft.model_dump(mode="json"), "sha256": digest})
    request = SimpleNamespace(
        report_id="report-test",
        parameters={"case_id": work.case_id, "revision": 1, "sha256": work.sha256},
    )
    report = workflow_report_input(request, work, workflow_template())
    labels = [entry["label"] for section in report.sections for entry in section["entries"]]
    assert "Lista privada del cliente · Lista aislada de prueba · versión 3" in labels
    assert "private_list" not in labels
