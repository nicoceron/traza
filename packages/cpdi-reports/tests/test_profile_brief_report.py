"""Fetch-free DANE profile appendix and complete selected-field evidence group.

The HTML is rendered by the normal P18 renderer from the pinned saved revision; the
fixture is the exact real Bogotá/Arauca capture. PDF output needs native libraries
and is exercised by the release-integration report journey, not asserted here.
"""

import json
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

from cpdi_contracts import IntegrityFailure, canonical_json_hash
from cpdi_contracts.profile_briefs import ProfileBrief
from cpdi_contracts.workflows import WorkContent, WorkEvidence, WorkRevision
from cpdi_reports import JinjaReportRenderer
from cpdi_reports.profile_briefs import profile_brief_section
from cpdi_reports.retained import report_fields
from cpdi_reports.workflows import workflow_report_input, workflow_template

FIXTURE = Path(__file__).resolve().parents[3] / "fixtures/geography/dane-profile-brief-pair.json"


def saved_report():
    payload = json.loads(FIXTURE.read_text())
    brief = ProfileBrief.model_validate(payload)
    evidence = WorkEvidence(
        evidence_id=f"profile-brief-{brief.sha256}",
        kind="market",
        source_identity="dane:dane-profile-brief/1",
        source_revision=brief.sha256,
        observed_at=datetime(2026, 10, 2, tzinfo=UTC),
        complete=True,
        payload=payload,
        sha256=canonical_json_hash(payload),
    )
    content = WorkContent(
        owner="test-actor",
        scope={
            "question": brief.request.question,
            "geography": "BOGOTÁ, D.C. (11) · ARAUCA (81)",
            "as_of": "2026-10-02",
        },
        decision={"disposition": "needs_information", "rationale": "Contexto descriptivo."},
    )
    work = WorkRevision.model_construct(
        case_id="case-test",
        tenant_id="test-tenant",
        kind="market",
        revision=2,
        title=brief.request.title,
        content=content,
        evidence=[evidence],
        updated_by="test-actor",
        updated_at=datetime(2026, 10, 2, tzinfo=UTC),
        decision_by=None,
        decision_at=None,
        previous_sha256="b" * 64,
        reopened_reason=None,
        sha256="c" * 64,
    )
    request = SimpleNamespace(
        report_id="report-test",
        parameters={"case_id": work.case_id, "revision": 2, "sha256": work.sha256},
    )
    return brief, payload, evidence, workflow_report_input(request, work, workflow_template())


def test_html_appendix_keeps_values_units_states_scope_and_provenance():
    brief, _payload, _evidence, report = saved_report()
    section = next(item for item in report.sections if item["title"].startswith("Perfil económico"))
    text = "\n".join(entry["text"] for entry in section["entries"])
    gdp = next(row for row in brief.rows if row.period == "2025" and row.dimension is None)
    current = gdp.values[0]
    assert current.status == "comparable"
    assert f"A menos B={current.difference} miles de millones COP corrientes" in text
    for expected in (
        "BOGOTÁ, D.C.; DIVIPOLA 11",
        "ARAUCA; DIVIPOLA 81",
        "Comparación: A menos B, solo para medidas compatibles.",
        "Valor no disponible en la fila publicada",
        "No publicado para este territorio",
        "Contexto separado; sin diferencia territorial",
        "Sin par de valores disponibles; no comparable",
        "A = BOGOTÁ, D.C. (11001); B = sin ciudad capital publicada",
        "Contexto nacional o de mercados coincidentes",
        "matched_markets_not_national_estimate",
        "2025pr is preliminary; 2024p is provisional.",
        "method: median of same-product, same-market month-over-month changes; unweighted",
        "https://www.dane.gov.co/files/operaciones/PIB/anex-PIBDep-TotalDep-2025pr.xlsx",
        "registrada 2026-09-04",
        "no los archivos originales del DANE",
        brief.snapshots[0].catalog.artifact_sha256,
        brief.sha256,
    ):
        assert expected in text, expected
    assert "None" not in text
    # Complete rows occur once, in the ordinary retained-evidence section.
    assert all("rows_json" not in json.dumps(entry["record"]) for entry in section["entries"])
    rendered = JinjaReportRenderer().render(report, workflow_template())
    html = " ".join(rendered.content.decode().split())
    for expected in (
        "Perfil económico retenido",
        "No publicado para este territorio",
        brief.sha256,
    ):
        assert expected in html


def test_selected_field_derivative_keeps_the_complete_pack_inseparable():
    _brief, payload, evidence, report = saved_report()
    fields = {item.field_id: item for item in report_fields(report)}
    group = fields[f"evidence:{evidence.evidence_id}"]
    assert group.value["payload"] == payload
    assert group.value["sha256"] == evidence.sha256
    assert not any(key.startswith("profile_") for key in fields)


def test_changed_pack_is_refused_before_rendering():
    payload = json.loads(FIXTURE.read_text())
    payload["rows"][0]["values"][0]["left"] = "0"
    with pytest.raises(IntegrityFailure):
        profile_brief_section(payload)
