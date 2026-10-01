from __future__ import annotations

import gzip
import json
from pathlib import Path

import pytest
from releases.native_stack_r1.source_foundation_semantic_contracts import (
    SUPERSOC_FINANCE_FIELDS,
    _reference_fact,
    build_semantic_contracts,
    load_contract_bundle,
    validate_financial_primitive,
    validate_join,
    validate_projection,
    validate_projection_rows,
)
from releases.native_stack_r1.source_foundation_verify import verify_component

REPO_ROOT = Path(__file__).resolve().parents[2]
DATA_ROOT = REPO_ROOT / "releases" / "native_stack_r1" / "data"


def _build(tmp_path: Path) -> tuple[Path, dict]:
    output = tmp_path / "semantic-contracts"
    return output, build_semantic_contracts(DATA_ROOT, output)


def _finance_primitive(contract: dict, field_name: str) -> dict:
    boundary = contract["finance_boundary"]
    binding = boundary["source_field_bindings"][field_name]
    primitive = dict(boundary["primitive_contract"])
    primitive.update(
        {
            "source_field": field_name,
            "evidence": {
                "catalog_record_sha256": contract["evidence"]["catalog_record_sha256"],
                "field_binding_sha256": binding["binding_evidence_sha256"],
                "field_record_sha256": binding["field_record_sha256"],
            },
        }
    )
    return primitive


def _context(*, currency: str = "COP", period_semantics: str = "year") -> dict:
    return {
        "currency": currency,
        "period": {"kind": "calendar_year", "semantics_id": period_semantics, "value": 2024},
        "geography": {
            "level": "department",
            "key_kind": "divipola_code",
            "code": "05",
            "reference_version": "divipola-2025",
        },
    }


@pytest.mark.retained_data("source-foundation")
def test_real_sidecar_is_deterministic_and_keeps_finance_gap_explicit(tmp_path):
    first_dir, first_manifest = _build(tmp_path / "first")
    second_dir, second_manifest = _build(tmp_path / "second")

    assert first_manifest == second_manifest
    assert (
        first_dir.joinpath("README.md").read_bytes()
        == second_dir.joinpath("README.md").read_bytes()
    )
    assert (
        first_dir.joinpath("projection-contracts.json").read_bytes()
        == second_dir.joinpath("projection-contracts.json").read_bytes()
    )
    assert first_manifest["status"] == "PASS"
    assert first_manifest["semantic_closure"] is False
    assert first_manifest["semantic_status"] == "bounded_with_explicit_unresolved_gaps"
    assert first_manifest["coverage"] == {
        "audited_fields": 131,
        "contracts": 4,
        "current_revision_verified": False,
        "excluded_fields": 105,
        "selected_resources": 4,
        "unresolved_items": 18,
        "used_fields": 26,
        "whole_resource_semantic_approval": False,
    }

    bundle = load_contract_bundle(first_dir)
    assert verify_component(first_dir)["status"] == "pass"
    assert set(bundle.contracts) == {
        "supersoc-organization-lookup/1",
        "eva-crop-supply/2",
        "rnt-registration-cohort/1",
        "secop2-buyer-contract-aggregates/1",
    }

    supersoc = bundle.contract("supersoc-organization-lookup/1")
    reconciliation = supersoc["reconciliation"]
    assert "ciudad_domicilio" in reconciliation["current_mapping_fields"]
    assert reconciliation["ontology_mapping_missing_implementation_field"] == []
    assert reconciliation["status"] == "reconciled"
    assert reconciliation["action"] == "none"
    boundary = supersoc["finance_boundary"]
    assert boundary["status"] == "excluded_from_selected_ontology_mapping"
    assert boundary["present_in_ontology_mapping"] == {
        field_name: False for field_name in SUPERSOC_FINANCE_FIELDS
    }
    assert boundary["primitive_contract"] == {
        "value_type": "source_numeric_literal_projection",
        "numeric_parsing": "syntax_only_no_locale_or_unit_inference",
        "unit": "source_unit_unspecified",
        "currency": None,
        "scale": None,
        "scale_factor": None,
        "semantic_status": "unresolved_source_unit_scale",
        "source_literal_preserved": True,
        "safe_for_currency_display": False,
        "safe_for_aggregation": False,
    }
    assert boundary["official_documentation_context"]["reported_scale"] == 1000
    assert (
        boundary["official_documentation_context"]["status"]
        == "documentation_only_not_bound_to_6cat"
    )
    assert boundary["source_specific_unit_scale_evidence"]["status"] == (
        "not_found_in_retained_source_description_or_field_metadata"
    )
    assert "unit/scale" in first_dir.joinpath("README.md").read_text(encoding="utf-8")
    assert "does not prove the unit or scale" in first_dir.joinpath("README.md").read_text(
        encoding="utf-8"
    )

    with gzip.open(first_dir / "field-use-audit.jsonl.gz", "rt", encoding="utf-8") as stream:
        audit = [json.loads(line) for line in stream]
    finance_audit = {
        row["api_field_name"]: row
        for row in audit
        if row["source_identity"] == "www.datos.gov.co:6cat-2gcs"
        and row["api_field_name"] in SUPERSOC_FINANCE_FIELDS
    }
    assert set(finance_audit) == set(SUPERSOC_FINANCE_FIELDS)
    assert all(row["field_decision"] == "excluded" for row in finance_audit.values())
    assert all(row["status"] == "excluded_unresolved_unit_scale" for row in finance_audit.values())
    assert all(row["raw_rows_retained"] is False for row in audit)
    assert all("sample_values" not in row for row in audit)


@pytest.mark.retained_data("source-foundation")
def test_projection_reference_facts_and_finance_metadata_are_fail_closed(tmp_path):
    output, _ = _build(tmp_path)
    bundle = load_contract_bundle(output)
    for contract in bundle.contracts.values():
        assert validate_projection(contract, _reference_fact(contract)).accepted

    supersoc = bundle.contract("supersoc-organization-lookup/1")
    accepted = validate_financial_primitive(
        supersoc,
        "ingresos_operacionales",
        _finance_primitive(supersoc, "ingresos_operacionales"),
    )
    assert accepted.accepted

    unit_claim = _finance_primitive(supersoc, "ingresos_operacionales")
    unit_claim["unit"] = "peso"
    unit_claim["currency"] = "COP"
    unit_claim["scale"] = 1000
    rejected = validate_financial_primitive(supersoc, "ingresos_operacionales", unit_claim)
    assert not rejected.accepted
    assert "FINANCE_UNIT_UNPROVEN" in {issue["code"] for issue in rejected.issues}

    missing_binding = _finance_primitive(supersoc, "ingresos_operacionales")
    missing_binding["evidence"]["field_binding_sha256"] = "0" * 64
    rejected = validate_financial_primitive(supersoc, "ingresos_operacionales", missing_binding)
    assert not rejected.accepted
    assert "FINANCE_EVIDENCE_MISMATCH" in {issue["code"] for issue in rejected.issues}


@pytest.mark.retained_data("source-foundation")
def test_projection_rows_enforce_exact_grain_and_measure_null_withholding(tmp_path):
    output, _ = _build(tmp_path)
    bundle = load_contract_bundle(output)
    company = bundle.contract("supersoc-organization-lookup/1")
    company_row = {
        "nit": "900123456",
        "name": "Synthetic source name",
        "department_label": None,
        "municipality_label": None,
        "ciiu_literal": None,
        "source_year": 2024,
        "identifier_scheme": "NIT_CO_BASE",
        "identity_status": "source_observation_not_canonical",
    }
    assert validate_projection_rows(company, [company_row]).accepted

    crop = bundle.contract("eva-crop-supply/2")
    complete = {
        "kind": "crop-supply",
        "year": 2024,
        "crop_code": "101",
        "crop": "synthetic crop label",
        "physical_state": "fresh",
        "cycle": "annual",
        "records": 2,
        "production_tonnes": 10.0,
        "harvested_hectares": 2.0,
        "production_count": 2,
        "area_count": 2,
        "yield_t_ha": 5.0,
        "warnings": [],
    }
    assert validate_projection_rows(crop, [complete]).accepted

    incomplete = dict(complete)
    incomplete["production_count"] = 1
    incomplete["production_tonnes"] = None
    incomplete["yield_t_ha"] = None
    incomplete["warnings"] = ["INCOMPLETE_PRODUCTION_TONNES_WITHHELD"]
    assert validate_projection_rows(crop, [incomplete]).accepted

    unsafe = dict(incomplete)
    unsafe["production_tonnes"] = 10.0
    rejected = validate_projection_rows(crop, [unsafe])
    assert not rejected.accepted
    assert "NULL_WITHHOLDING_REQUIRED" in {issue["code"] for issue in rejected.issues}

    duplicate = validate_projection_rows(crop, [complete, dict(complete)])
    assert not duplicate.accepted
    assert "DUPLICATE_PROJECTION_GRAIN" in {issue["code"] for issue in duplicate.issues}


def test_join_validator_rejects_currency_period_geo_name_and_cardinality_errors():
    left = _context(currency="COP", period_semantics="eva_evaluation_year")
    right = _context(currency="USD", period_semantics="eva_evaluation_year")
    currency = validate_join(
        left,
        right,
        join_kind="exact_identifier",
        left_key="id",
        right_key="id",
        require_same_period=False,
        require_same_geography=False,
    )
    assert not currency.accepted
    assert "CURRENCY_MISMATCH" in {issue["code"] for issue in currency.issues}

    period = validate_join(
        _context(currency="COP", period_semantics="eva_evaluation_year"),
        _context(currency="COP", period_semantics="secop_contract_signature_year"),
        join_kind="exact_identifier",
        left_key="id",
        right_key="id",
        require_same_currency=False,
        require_same_geography=False,
    )
    assert not period.accepted
    assert "PERIOD_SEMANTICS_MISMATCH" in {issue["code"] for issue in period.issues}

    geography_right = _context()
    geography_right["geography"] = {
        "level": "municipality",
        "key_kind": "divipola_code",
        "code": "05001",
        "reference_version": "divipola-2025",
    }
    geography = validate_join(
        _context(),
        geography_right,
        join_kind="divipola_code",
        left_key="id",
        right_key="id",
        require_same_currency=False,
        require_same_period=False,
    )
    assert not geography.accepted
    assert "GEOGRAPHY_LEVEL_MISMATCH" in {issue["code"] for issue in geography.issues}

    name_only = validate_join(
        {},
        {},
        join_kind="name_only",
        left_key="name",
        right_key="name",
        require_same_currency=False,
        require_same_period=False,
        require_same_geography=False,
    )
    assert not name_only.accepted
    assert "NAME_ONLY_JOIN" in {issue["code"] for issue in name_only.issues}

    cardinality = validate_join(
        _context(),
        _context(),
        join_kind="exact_identifier",
        left_key="id",
        right_key="id",
        left_rows=[{"id": "A"}, {"id": "A"}],
        right_rows=[{"id": "A"}, {"id": "A"}],
        require_same_currency=True,
        require_same_period=True,
        require_same_geography=True,
    )
    assert not cardinality.accepted
    assert "RIGHT_KEY_NOT_UNIQUE" in {issue["code"] for issue in cardinality.issues}


def test_divipola_join_requires_reference_version():
    left = _context()
    right = _context()
    right["geography"] = {
        "level": "department",
        "key_kind": "divipola_code",
        "code": "05",
        "reference_version": None,
    }
    result = validate_join(
        left,
        right,
        join_kind="divipola_code",
        left_key="id",
        right_key="id",
        require_same_currency=False,
        require_same_period=False,
    )
    assert not result.accepted
    assert "GEOGRAPHY_CODE_AND_VERSION_REQUIRED" in {issue["code"] for issue in result.issues}
