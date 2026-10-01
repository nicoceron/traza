"""Independent negative and real-artifact checks for the DANE ontology bridge."""

import copy
import json
from pathlib import Path

import pytest
from releases.native_stack_r1.source_foundation_dane_contracts import (
    PREFIX,
    build,
    read_profile,
    register,
    validate_rows,
)

DATA = Path(__file__).resolve().parents[2] / "releases/native_stack_r1/data"


def fixture():
    definition = {
        "scope": "department",
        "data_path": ["gdp"],
        "columns": [
            {"name": "period", "logical_type": "year", "nullable": False},
            {"name": "current_price_cop_billions", "logical_type": "decimal", "nullable": False},
            {"name": "annual_real_growth_percent", "logical_type": "decimal", "nullable": True},
        ],
    }
    payload = {
        "departments": {"05": {"gdp": [{"period": "2005", "current_price_cop_billions": 12.0}]}}
    }
    return payload, definition


def test_nullable_missing_is_scoped_not_zero():
    payload, definition = fixture()
    result = validate_rows(payload, definition)
    assert result["omitted_nullable_counts"] == {"annual_real_growth_percent": 1}
    assert result["observations_checked"] == 1
    assert "annual_real_growth_percent" not in payload["departments"]["05"]["gdp"][0]


@pytest.mark.parametrize("value", [True, "12", float("inf"), float("nan")])
def test_invalid_measure_rejected(value):
    payload, definition = fixture()
    payload["departments"]["05"]["gdp"][0]["current_price_cop_billions"] = value
    with pytest.raises(ValueError, match="MEASURE_TYPE_INVALID"):
        validate_rows(payload, definition)


def test_unknown_column_is_not_automatically_mapped_from_name():
    payload, definition = fixture()
    definition["columns"].append(
        {"name": "revenue_cop", "logical_type": "decimal", "nullable": True}
    )
    with pytest.raises(ValueError, match="COLUMN_UNMAPPED"):
        validate_rows(payload, definition)


@pytest.mark.parametrize("mutation", ["extra", "missing", "duplicate"])
def test_no_silent_projection_or_duplicate_grain(mutation):
    payload, definition = fixture()
    rows = payload["departments"]["05"]["gdp"]
    if mutation == "extra":
        rows[0]["unreviewed_field"] = 1
    elif mutation == "missing":
        del rows[0]["current_price_cop_billions"]
    else:
        rows.append(copy.deepcopy(rows[0]))
    with pytest.raises(ValueError, match=r"FIELD_SET_MISMATCH|DUPLICATE_GRAIN"):
        validate_rows(payload, definition)


def test_same_period_different_geography_is_not_duplicate():
    payload, definition = fixture()
    payload["departments"]["25"] = copy.deepcopy(payload["departments"]["05"])
    assert validate_rows(payload, definition)["geographic_scopes"] == 2


@pytest.mark.retained_data("source-foundation")
def test_real_artifact_all_definitions_and_fields_accounted(tmp_path):
    document = build(DATA, tmp_path)
    payload, source_hash = read_profile(DATA)
    assert document["projection_count"] == 13
    assert document["source_count"] == 10
    assert document["normalized_field_bindings"] == 62
    assert document["source_artifact_sha256"] == source_hash
    assert document["whole_dataset_approval"] is False
    expected = {
        d["metric_version_id"]: {c["name"] for c in d["columns"]}
        for d in payload["metric_definitions"]
    }
    for mapping in document["source_extensions"]:
        assert {field["source"] for field in mapping["fields"]} == expected[
            mapping["metric_version_id"]
        ]
        assert mapping["mapping_id"] == PREFIX + mapping["metric_version_id"]
        assert mapping["auto_create_canonical_entities"] is False
        assert mapping["whole_resource_usable"] is False
        assert mapping["current_source_verified"] is False
        assert all(s["locator_match_proves_revision_identity"] is False for s in mapping["sources"])
    assert all(row["observations_checked"] > 0 for row in document["validation"])
    encoded = json.dumps(document)
    assert '"raw_rows"' not in encoded and '"raw_values"' not in encoded


def test_register_preserves_socrata_sanctions_and_denominators(tmp_path, monkeypatch):
    original = {
        "concepts": [{"id": "Evidence"}],
        "mappings": [{"mapping_id": "existing"}],
        "source_extensions": [{"mapping_id": "ofac-existing"}],
    }
    (tmp_path / "ontology-mappings.json").write_text(json.dumps(original))
    (tmp_path / "ontology-coverage-manifest.json").write_text(
        json.dumps({"records": 45454, "workflow_statuses": {"executable_projection": 4}})
    )
    document = {"source_extensions": [{"mapping_id": PREFIX + "fixture"}]}
    monkeypatch.setattr(
        "releases.native_stack_r1.source_foundation_dane_contracts.build", lambda _: document
    )
    register(tmp_path, document)
    first = (tmp_path / "ontology-mappings.json").read_bytes()
    register(tmp_path, document)
    assert (tmp_path / "ontology-mappings.json").read_bytes() == first
    result = json.loads(first)
    assert result["mappings"] == original["mappings"]
    assert result["source_extensions"][0] == original["source_extensions"][0]
    assert (
        json.loads((tmp_path / "ontology-coverage-manifest.json").read_text())["records"] == 45454
    )


def test_registration_rejects_mutated_contract_before_writes(tmp_path, monkeypatch):
    monkeypatch.setattr(
        "releases.native_stack_r1.source_foundation_dane_contracts.build", lambda _: {"valid": True}
    )
    with pytest.raises(ValueError, match="REGISTRATION_EVIDENCE_MISMATCH"):
        register(tmp_path, {"valid": False})
    assert not list(tmp_path.iterdir())


def test_registration_rejects_numeric_zero_substituted_for_false(tmp_path, monkeypatch):
    monkeypatch.setattr(
        "releases.native_stack_r1.source_foundation_dane_contracts.build", lambda _: {"flag": False}
    )
    with pytest.raises(ValueError, match="REGISTRATION_EVIDENCE_MISMATCH"):
        register(tmp_path, {"flag": 0})
    assert not list(tmp_path.iterdir())


def test_registration_rolls_back_if_manifest_publication_fails(tmp_path, monkeypatch):
    import os

    original = b'{"source_extensions": []}'
    manifest = b'{"records": 12}'
    (tmp_path / "ontology-mappings.json").write_bytes(original)
    (tmp_path / "ontology-coverage-manifest.json").write_bytes(manifest)
    document = {"source_extensions": [{"mapping_id": PREFIX + "test"}]}
    monkeypatch.setattr(
        "releases.native_stack_r1.source_foundation_dane_contracts.build", lambda _: document
    )
    replace = os.replace

    def fail_manifest(source, target):
        if Path(target).name == "ontology-coverage-manifest.json":
            raise OSError("injected publication failure")
        replace(source, target)

    monkeypatch.setattr(
        "releases.native_stack_r1.source_foundation_dane_contracts.os.replace", fail_manifest
    )
    with pytest.raises(OSError, match="injected"):
        register(tmp_path, document)
    assert (tmp_path / "ontology-mappings.json").read_bytes() == original
    assert (tmp_path / "ontology-coverage-manifest.json").read_bytes() == manifest
