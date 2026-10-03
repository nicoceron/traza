"""Private assertion report groups retain the whole declaration, never document quote bytes."""

from datetime import UTC, datetime
from types import SimpleNamespace

from cpdi_contracts import canonical_json_hash
from cpdi_contracts.relationship_assertions import RelationshipAssertion
from cpdi_contracts.report_views import SelectReportFields
from cpdi_contracts.workflows import WorkContent, WorkRevision
from cpdi_reports.retained import report_fields
from cpdi_reports.workflows import workflow_report_input, workflow_template


def assertion():
    selection = {
        "kind": "document_extraction",
        "document_id": "document-one",
        "document_revision": 3,
        "document_sha256": "d" * 64,
        "extraction_id": "extraction-one",
        "extraction_revision": 2,
        "extraction_sha256": "e" * 64,
    }
    quote_hash = canonical_json_hash("Synthetic private quoted bytes excluded from reports.")
    citation = {
        "selection": selection,
        "provenance": "customer_record",
        "processing": "extracted_value",
        "source_identity": "document-one",
        "source_revision": "3",
        "artifact_sha256": "f" * 64,
        "locator": {
            "document_id": "document-one",
            "object_sha256": "f" * 64,
            "page_number": 1,
            "method": "text_layer_span",
            "start": 0,
            "end": 53,
            "page_text_sha256": "a" * 64,
            "quote_sha256": quote_hash,
        },
        "extraction_review": "accepted",
        "quote_sha256": quote_hash,
    }
    source = {"kind": "directory", "evidence_id": "directory-one", "evidence_sha256": "b" * 64}
    target = {"kind": "document", "entity_kind": "site", "citation": selection}
    raw = dict(
        schema_version="private-relationship/1",
        assertion_id="site-one",
        version=1,
        terms={
            "source": source,
            "target": target,
            "relation": "operates_at",
            "as_of": "2026-10-02",
            "valid_from": None,
            "valid_to": None,
            "date_basis": "reviewer_declared",
        },
        source={
            "selection": source,
            "label_sha256": canonical_json_hash("Synthetic company"),
            "citation": None,
        },
        target={
            "selection": target,
            "label_sha256": canonical_json_hash("Synthetic site"),
            "citation": citation,
        },
        citations=[citation],
        scope_sha256="c" * 64,
        rationale="Human declaration, no title or ownership verification.",
        material_authors=["actor-test"],
        review="proposed",
        review_reason="",
        reviewed_by=None,
        reviewed_at=None,
        updated_by="actor-test",
        updated_at="2026-10-02T12:00:00Z",
        previous_sha256=None,
    )
    return RelationshipAssertion.model_validate({**raw, "sha256": canonical_json_hash(raw)})


def test_report_group_and_redaction_selector_preserve_exact_assertion_without_document_text():
    record = assertion()
    content = WorkContent(
        owner="actor-test",
        scope={
            "question": "Isolated relationships",
            "geography": "National",
            "as_of": "2026-10-02",
        },
        decision={
            "disposition": "needs_information",
            "rationale": "Human review remains incomplete.",
        },
        relationship_assertions=[record],
    )
    work = WorkRevision.model_construct(
        case_id="case-test",
        tenant_id="tenant-test",
        kind="relationship",
        revision=2,
        title="Isolated assertion",
        content=content,
        evidence=[],
        updated_by="actor-test",
        updated_at=datetime(2026, 10, 2, tzinfo=UTC),
        decision_by=None,
        decision_at=None,
        previous_sha256="b" * 64,
        reopened_reason=None,
        sha256="c" * 64,
    )
    request = SimpleNamespace(
        report_id="report-test",
        parameters={
            "case_id": work.case_id,
            "revision": 2,
            "sha256": work.sha256,
        },
    )
    report = workflow_report_input(request, work, workflow_template())
    section = next(
        item for item in report.sections if item["title"] == "Relaciones privadas declaradas"
    )
    assert section["entries"][0]["record"] == [record.model_dump(mode="json")]
    assert "no verifica identidad" in section["entries"][0]["label"]
    assert "Synthetic private quoted bytes" not in report.model_dump_json()
    assert "Synthetic site" not in report.model_dump_json()
    fields = report_fields(report)
    group = next(item for item in fields if item.field_id == "relationship_assertions")
    assert group.value == [record.model_dump(mode="json")]
    assert "referencias inseparables" in group.context
    assert not any(item.field_id.startswith("relationship_assertions.") for item in fields)
    # This exercises the exact public selector allowlist, not just the adapter branch.
    selected = SelectReportFields(
        parent_version=1, parent_input_sha256="a" * 64, field_ids=["relationship_assertions"]
    )
    assert selected.field_ids == ["relationship_assertions"]
    legacy = work.model_copy(
        update={"content": content.model_copy(update={"relationship_assertions": []})}
    )
    assert "relationship_assertions" not in legacy.content.model_dump(mode="json")
    assert (
        len(workflow_report_input(request, legacy, workflow_template()).sections)
        == len(report.sections) - 1
    )
