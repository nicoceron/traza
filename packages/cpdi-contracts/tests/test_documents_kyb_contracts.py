"""Contract invariants for documents, KYB templates and declared ownership."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from pydantic import ValidationError

from cpdi_contracts import canonical_json_hash
from cpdi_contracts.documents import (
    DocumentRevision,
    ExtractionOutcome,
    ExtractionRevision,
    ExtractionSummary,
    ExtractionView,
    PageLocator,
    PageText,
    ScanOutcome,
    ScanResult,
)
from cpdi_contracts.kyb import (
    Condition,
    RequestContext,
    TemplateContent,
    field_problems,
    normalize_context,
    resolve_requirements,
)
from cpdi_contracts.ownership import OwnershipContent, OwnershipTable, ownership_summary

NOW = datetime(2026, 9, 30, 12, tzinfo=UTC)
SHA = "a" * 64
STAMP = "2026-09-30T12:00:00Z"


def _document(**changes):
    raw = dict(
        schema_version="tenant-document/1",
        tenant_id="tenant-a",
        document_id="document_1",
        revision=1,
        case_id="case_1",
        case_revision=1,
        origin="customer_upload",
        provenance="customer_record",
        display_name_sha256=canonical_json_hash("contrato.pdf"),
        media_type="application/pdf",
        object={
            "bucket": "test",
            "key": f"tenant-documents/tenant-a/document_1/{SHA}.bin",
            "sha256": SHA,
            "size_bytes": 10,
        },
        uploaded_by="admin-a",
        uploaded_at=STAMP,
        quarantine="received",
        scan=None,
        extraction={"status": "not_started"},
        deletion=None,
        request_id=None,
        requirement_key=None,
        updated_by="admin-a",
        updated_at=STAMP,
        previous_sha256=None,
    )
    raw.update(changes)
    for key, model in (("extraction", ExtractionSummary), ("scan", ScanResult)):
        if raw[key] is not None:
            raw[key] = model.model_validate(raw[key]).model_dump(mode="json")
    return DocumentRevision.model_validate({**raw, "sha256": canonical_json_hash(raw)})


def test_quarantine_states_require_matching_scan_results_and_scope() -> None:
    assert _document().releasable is False
    with pytest.raises(ValidationError, match="DOCUMENT_SCAN_INCONSISTENT"):
        _document(quarantine="clean")
    clean = _document(
        quarantine="clean",
        scan={"outcome": "clean", "engine": "ClamAV", "attempt": 1, "scanned_at": STAMP},
    )
    assert clean.releasable is True
    with pytest.raises(ValidationError, match="DOCUMENT_EXTRACTION_REQUIRES_CLEAN"):
        _document(extraction={"status": "queued"})
    with pytest.raises(ValidationError, match="DOCUMENT_OBJECT_SCOPE_INVALID"):
        _document(
            object={
                "bucket": "test",
                "key": f"tenant-documents/tenant-b/document_1/{SHA}.bin",
                "sha256": SHA,
                "size_bytes": 10,
            }
        )
    with pytest.raises(ValidationError, match="DOCUMENT_ORIGIN_INCONSISTENT"):
        _document(origin="counterparty_submission")
    with pytest.raises(ValidationError, match="SCAN_SIGNATURE_INCONSISTENT"):
        ScanOutcome(outcome="infected")
    with pytest.raises(ValidationError, match="SCAN_REASON_INCONSISTENT"):
        ScanOutcome(outcome="unavailable")


def test_page_text_and_extraction_views_are_hash_bound_and_exact() -> None:
    text = "  Razón social: <script>alert(1)</script>\n"
    page = PageText(
        document_id="document_1",
        object_sha256=SHA,
        page_number=1,
        page_count=1,
        text=text,
        text_sha256=canonical_json_hash(text),
        truncated=False,
        available=True,
    )
    assert page.text == text
    with pytest.raises(ValidationError, match="PAGE_TEXT_HASH_MISMATCH"):
        PageText(**{**page.model_dump(), "text": text.strip()})
    with pytest.raises(ValidationError, match="LOCATOR_SPAN_INCONSISTENT"):
        PageLocator(
            document_id="document_1",
            object_sha256=SHA,
            page_number=1,
            method="manual_transcription",
            start=0,
            end=4,
            quote_sha256=SHA,
        )
    locator = PageLocator(
        document_id="document_1",
        object_sha256=SHA,
        page_number=1,
        method="text_layer_span",
        start=2,
        end=15,
        page_text_sha256=canonical_json_hash(text),
        quote_sha256=canonical_json_hash("Razón social:"),
    )
    raw = dict(
        schema_version="document-extraction/1",
        tenant_id="tenant-a",
        extraction_id="extraction_1",
        revision=2,
        case_id="case_1",
        document_id="document_1",
        provenance="counterparty_declaration",
        processing="extracted_value",
        locator=locator.model_dump(mode="json"),
        label="Razón social",
        value_sha256=canonical_json_hash("Ejemplo SAS"),
        value_kind="text",
        request_field_id=None,
        review="accepted",
        corroboration="corroborated",
        links=[{"kind": "case_evidence", "reference_id": "evidence-1", "reference_sha256": SHA}],
        rationale="Coincide con la observación del directorio retenida en el caso.",
        recorded_by="analyst-a",
        updated_by="reviewer-a",
        updated_at=STAMP,
        previous_sha256=SHA,
    )
    value = ExtractionRevision.model_validate({**raw, "sha256": canonical_json_hash(raw)})
    # Review and corroboration never alter the declared origin.
    assert value.provenance == "counterparty_declaration"
    assert "official" not in ExtractionRevision.model_fields["provenance"].annotation.__args__
    view = ExtractionView(extraction=value, quote="Razón social:", value="Ejemplo SAS")
    assert view.value == "Ejemplo SAS"
    with pytest.raises(ValidationError, match="EXTRACTION_CONTENT_HASH_MISMATCH"):
        ExtractionView(extraction=value, quote="Razón social:", value="Otro")
    bad = {**raw, "links": []}
    with pytest.raises(ValidationError, match="CORROBORATION_EVIDENCE_REQUIRED"):
        ExtractionRevision.model_validate({**bad, "sha256": canonical_json_hash(bad)})
    with pytest.raises(ValidationError, match="EXTRACTION_OUTCOME_INCONSISTENT"):
        ExtractionOutcome(status="completed", page_count=2, pages=[])


def _template(**changes) -> TemplateContent:
    return TemplateContent.model_validate(
        {
            "name": "Proveedor nacional",
            "purpose_notice": "Usamos esta información para evaluar la relación comercial.",
            "retention_notice": "Conservamos la respuesta según la política de retención del caso.",
            "attestation_text": "Declaro que la información entregada es veraz y completa.",
            "fields": [
                {"field_id": "legal_name", "label": "Razón social"},
                {
                    "field_id": "import_license",
                    "label": "Licencia de importación",
                    "when": [{"field": "activity", "operator": "in", "values": ["Importación"]}],
                },
            ],
            "documents": [
                {
                    "document_key": "chamber_certificate",
                    "label": "Certificado de existencia",
                    "when": [
                        {"field": "jurisdiction", "operator": "equals", "values": ["Colombia"]}
                    ],
                }
            ],
            "change_reason": "Versión inicial para proveedores nacionales.",
            **changes,
        }
    )


def test_conditions_are_closed_and_resolution_is_deterministic() -> None:
    assert normalize_context("  IMPORTACIÓN   de bienes ") == "importación de bienes"
    with pytest.raises(ValidationError, match="CONDITION_EQUALS_SINGLE_VALUE"):
        Condition(field="activity", operator="equals", values=["a", "b"])
    with pytest.raises(ValidationError, match="CONDITION_VALUES_DUPLICATE"):
        Condition(field="activity", operator="in", values=["Importación", "importación"])
    with pytest.raises(ValidationError):
        Condition(field="tenant_id", operator="in", values=["x"])
    template = _template()
    national = resolve_requirements(template, RequestContext(jurisdiction="colombia"))
    assert [f.field_id for f in national.fields] == ["legal_name"]
    assert national.excluded_field_ids == ["import_license"]
    assert [d.document_key for d in national.documents] == ["chamber_certificate"]
    importer = resolve_requirements(
        template, RequestContext(jurisdiction="Perú", activity="importación")
    )
    assert [f.field_id for f in importer.fields] == ["legal_name", "import_license"]
    assert importer.excluded_document_keys == ["chamber_certificate"]
    # Unaccented text never matches an accented value by accident.
    assert [
        f.field_id
        for f in resolve_requirements(
            template, RequestContext(jurisdiction="Colombia", activity="importacion")
        ).fields
    ] == ["legal_name"]
    with pytest.raises(ValidationError, match="TEMPLATE_FIELD_DUPLICATE"):
        _template(fields=[{"field_id": "a", "label": "A"}, {"field_id": "a", "label": "B"}])
    problems = field_problems(national, {"legal_name": "", "other": "x"})
    assert problems == ["other:FIELD_NOT_REQUESTED", "legal_name:FIELD_REQUIRED"]


def test_ownership_totals_gaps_and_chains_never_claim_registry_facts() -> None:
    table = OwnershipTable.model_validate(
        {
            "parties": [
                {
                    "party_id": "holdco",
                    "kind": "entity",
                    "name": "Holding",
                    "chain_complete": False,
                },
                {"party_id": "ana", "kind": "natural_person", "name": "Ana"},
            ],
            "holdings": [
                {
                    "holder": "holdco",
                    "directness": "direct",
                    "measure": "economic",
                    "percentage": "60",
                },
                {
                    "holder": "holdco",
                    "directness": "direct",
                    "measure": "voting",
                    "percentage": "70",
                },
                {
                    "holder": "ana",
                    "target": "holdco",
                    "directness": "direct",
                    "measure": "economic",
                    "percentage": "50",
                },
            ],
        }
    )
    summary = ownership_summary(table)
    assert summary.disclosure == "declared_not_registry_verified"
    subject = next(t for t in summary.totals if t.target is None and t.measure == "economic")
    assert (subject.declared, subject.undeclared) == ("60", "40")
    assert [g.reason for g in summary.chain_gaps] == ["declared_incomplete"]
    assert [(e.party_id, e.percentage) for e in summary.effective] == [("ana", "30")]
    over = table.model_copy(deep=True)
    over.holdings.append(
        over.holdings[0].model_copy(update={"holder": "ana", "target": None, "percentage": 41})
    )
    with pytest.raises(ValueError, match="OWNERSHIP_TOTAL_EXCEEDS_100"):
        ownership_summary(over)
    cycle = OwnershipTable.model_validate(
        {
            "parties": [
                {"party_id": "a", "kind": "entity", "name": "A", "chain_complete": True},
                {"party_id": "b", "kind": "entity", "name": "B", "chain_complete": True},
            ],
            "holdings": [
                {
                    "holder": "a",
                    "target": "b",
                    "directness": "direct",
                    "measure": "voting",
                    "percentage": 10,
                },
                {
                    "holder": "b",
                    "target": "a",
                    "directness": "direct",
                    "measure": "voting",
                    "percentage": 10,
                },
            ],
        }
    )
    with pytest.raises(ValueError, match="OWNERSHIP_CYCLE"):
        ownership_summary(cycle)
    with pytest.raises(ValidationError, match="OWNERSHIP_CITATION_REQUIRED"):
        OwnershipContent(
            subject_name="Sujeto",
            as_of="2026-09-01",
            provenance="official_record_reference",
            source={"kind": "document", "reference_id": "document_1", "reference_sha256": SHA},
            table=table,
        )
