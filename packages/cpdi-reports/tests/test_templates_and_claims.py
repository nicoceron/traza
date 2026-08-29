from __future__ import annotations

import hashlib
from dataclasses import replace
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

from cpdi_contracts import ContractViolation, ReportClaim
from cpdi_reports import (
    DECISION_BRIEF_V1,
    ClaimVerifier,
    InMemoryEvidenceResolver,
    ReportInputBuilder,
    ReportParameterSpec,
    ReportTemplateDefinition,
    ReportTemplateRegistry,
    default_report_registry,
)


def error_code(error: ContractViolation) -> str:
    return error.to_error_detail().code


def test_frozen_default_template_and_schema_are_loaded() -> None:
    loaded = default_report_registry().get("decision-brief", 1)
    assert (
        loaded.composite_hash == "4e70782346033f1d0fb05793bab90cd2f8d00a942cc287c10a40dc5fed2c63a5"
    )
    assert "@page" in loaded.source
    assert "/*__CPDI_PINNED_STYLESHEET__*/" not in loaded.source


def test_template_hash_tampering_is_rejected(tmp_path: Path) -> None:
    template = tmp_path / "template.html"
    style = tmp_path / "style.css"
    template.write_text("<p>changed</p>", encoding="utf-8")
    style.write_text("body{}", encoding="utf-8")
    definition = replace(
        DECISION_BRIEF_V1,
        template_path=template,
        stylesheet_path=style,
    )
    with pytest.raises(ContractViolation) as caught:
        ReportTemplateRegistry([definition])
    assert error_code(caught.value) == "REPORT_TEMPLATE_INTEGRITY_FAILURE"


@pytest.mark.parametrize(
    "parameters",
    [
        {},
        {"department_code": "11", "unexpected": True},
        {"department_code": 11},
        {"department_code": "1"},
        {"department_code": "1" * 6},
    ],
)
def test_closed_parameter_schema_rejects_missing_unknown_wrong_or_oversized(parameters) -> None:
    builder = ReportInputBuilder(
        executable_report_registry(), FixtureQueryService(), clock=FixedClock()
    )
    with pytest.raises(ContractViolation):
        builder.build(full_request().model_copy(update={"parameters": parameters}), read_context())


def test_builder_calls_only_approved_query_and_binds_closed_parameters() -> None:
    query = FixtureQueryService()
    builder = ReportInputBuilder(executable_report_registry(), query, clock=FixedClock())
    result = builder.build(full_request(), read_context())
    assert [(call[0], call[1]) for call in query.calls] == [
        ("organization-profile-v1", {"department_code": "11"})
    ]
    assert result.contract_version == "1.0"
    assert result.sections[0]["rows"] == [["11", 1.7]]
    assert result.claims[0].query_execution_id == "query-0001"
    assert result.source_revision_ids == ["revision-0001"]


def test_builder_is_deterministic_for_same_receipts() -> None:
    first = ReportInputBuilder(
        executable_report_registry(), FixtureQueryService(), clock=FixedClock()
    ).build(full_request(), read_context())
    second = ReportInputBuilder(
        executable_report_registry(), FixtureQueryService(), clock=FixedClock()
    ).build(full_request(), read_context())
    assert first == second


def test_builder_enforces_tenant_principal_and_locale() -> None:
    builder = ReportInputBuilder(
        executable_report_registry(), FixtureQueryService(), clock=FixedClock()
    )
    with pytest.raises(ContractViolation) as tenant:
        builder.build(full_request(), read_context(tenant="tenant-b"))
    assert error_code(tenant.value) == "REPORT_CONTEXT_MISMATCH"
    with pytest.raises(ContractViolation) as locale:
        builder.build(full_request().model_copy(update={"locale": "en-US"}), read_context())
    assert error_code(locale.value) == "REPORT_LOCALE_MISMATCH"


def test_claim_verifier_accepts_resolved_matching_query_evidence(built_input) -> None:
    verifier = ClaimVerifier(InMemoryEvidenceResolver([query_evidence()]))
    result = verifier.verify(built_input, read_context())
    assert result.passed
    assert result.verified_claim_ids == ["territorial-demand-signal"]
    assert len(result.evidence_hash.hex_digest) == 64


def test_claim_verifier_blocks_missing_unresolved_and_mismatched_evidence(built_input) -> None:
    missing = built_input.model_copy(
        update={"claims": [built_input.claims[0].model_copy(update={"evidence": []})]}
    )
    missing_result = ClaimVerifier(InMemoryEvidenceResolver([])).verify(missing, read_context())
    assert not missing_result.passed
    assert {item.code for item in missing_result.failures} == {
        "MATERIAL_CLAIM_EVIDENCE_MISSING",
        "CLAIM_QUERY_EVIDENCE_MISMATCH",
    }

    wrong = query_evidence(object_id="query-other")
    unresolved = built_input.model_copy(
        update={"claims": [built_input.claims[0].model_copy(update={"evidence": [wrong]})]}
    )
    result = ClaimVerifier(InMemoryEvidenceResolver([])).verify(unresolved, read_context())
    assert {item.code for item in result.failures} == {
        "CLAIM_EVIDENCE_UNRESOLVED",
        "CLAIM_QUERY_EVIDENCE_MISMATCH",
    }


def test_limitation_claim_may_be_evidence_free(built_input) -> None:
    limitation = ReportClaim(
        claim_id="limitation-one",
        claim_type="limitation",
        text="La serie observada tiene cobertura parcial.",
        evidence=[],
        query_execution_id=None,
        verified=False,
        verification_codes=[],
    )
    report = built_input.model_copy(update={"claims": [limitation]})
    result = ClaimVerifier(InMemoryEvidenceResolver([])).verify(report, read_context())
    assert result.passed


def test_template_definition_rejects_duplicates_and_bad_marker(tmp_path: Path) -> None:
    template = tmp_path / "bad.html"
    style = tmp_path / "style.css"
    template.write_text("<p>no marker</p>", encoding="utf-8")
    style.write_text("body{}", encoding="utf-8")
    definition = ReportTemplateDefinition(
        template_code="bad",
        template_version=1,
        input_schema_version="1.0",
        locale="es-CO",
        template_path=template,
        template_sha256=hashlib.sha256(template.read_bytes()).hexdigest(),
        stylesheet_path=style,
        stylesheet_sha256=hashlib.sha256(style.read_bytes()).hexdigest(),
        parameters=(ReportParameterSpec("x", "string"),),
        queries=(),
    )
    with pytest.raises(ValueError, match="REPORT_STYLESHEET_MARKER_INVALID"):
        ReportTemplateRegistry([definition])


def test_golden_fixture_is_exactly_bound(repository_root: Path) -> None:
    import json

    fixture = json.loads(
        (repository_root / "fixtures/reports/golden-report.json").read_text(encoding="utf-8")
    )
    assert fixture["expected_claim_id"] == DECISION_BRIEF_V1.queries[0].claim_id
    assert fixture["expected_section_key"] == DECISION_BRIEF_V1.queries[0].section_key
