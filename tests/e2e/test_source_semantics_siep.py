"""Synthetic values exercise contracts; no retained public observation values."""

from __future__ import annotations

import copy
import gzip
import hashlib
import json
from decimal import Decimal
from pathlib import Path

import pytest
from releases.native_stack_r1.source_semantics_siep import (
    COMMON,
    EVIDENCE,
    FLOW_IDS,
    FOUNDATION,
    GENERIC,
    GEO,
    MAX_BYTES,
    MESSAGE,
    SUPPLEMENTAL_PATH,
    SURVIVAL,
    export_mappings,
    inspect_observation_xml,
    load_contracts,
    verify_supplemental_binding,
)


@pytest.fixture(scope="module")
def bundle():
    return load_contracts()


def fact(bundle, flow=GEO, value=42):
    contract = bundle.contract(flow)
    return {
        "context": contract["context"],
        "fields": {
            **contract["fixed_codes"],
            "TIME_PERIOD": contract["periods"][0],
            "OBS_VALUE": value,
        },
    }


def xml_body(bundle, flow=GEO, *, value="42", periods=None):
    contract = bundle.contract(flow)
    dimensions = {
        k: v for k, v in contract["fixed_codes"].items() if k not in {"UNIT_MEASURE", "OBS_STATUS"}
    }
    flow_name = flow.split(":")[1]
    key = "".join(f'<g:Value id="{k}" value="{v}"/>' for k, v in dimensions.items())
    rows = "".join(
        f'<g:Obs><g:ObsDimension value="{p}"/><g:ObsValue value="{value}"/>'
        '<g:Attributes><g:Value id="OBS_STATUS" value="A"/>'
        f'<g:Value id="UNIT_MEASURE" value="{contract["unit"]["source_code"]}"/>'
        "</g:Attributes></g:Obs>"
        for p in (periods or contract["periods"])
    )
    return (
        f'<m:GenericData xmlns:m="{MESSAGE}" xmlns:g="{GENERIC}" xmlns:c="{COMMON}">'
        "<m:Header><m:Test>true</m:Test>"
        f'<m:Structure structureID="DANE_{flow_name}_1_0">'
        f'<c:StructureUsage><Ref agencyID="DANE" id="{flow_name}" version="1.0"/>'
        "</c:StructureUsage></m:Structure></m:Header>"
        '<m:DataSet action="Information"><g:Series><g:SeriesKey>'
        + key
        + "</g:SeriesKey>"
        + rows
        + "</g:Series></m:DataSet></m:GenericData>"
    ).encode()


@pytest.mark.retained_data("source-foundation")
def test_ui_export_exact_scope_roles_units_and_warning_boundary(bundle):
    mappings = bundle.export_mappings()
    assert len(mappings) == 2
    json.dumps(mappings, allow_nan=False)
    assert {m["pins"]["flow_id"] for m in mappings} == set(FLOW_IDS)
    for m in mappings:
        assert {"mapping_id", "source_identity", "grain", "fields", "warnings"} <= m.keys()
        c = m["contract"]
        assert len(m["fields"]) == len(c["field_keys"])
        assert {f["source"] for f in m["fields"]} == set(c["field_keys"])
        assert all(f["rule"] and f["role"] for f in m["fields"])
        assert c["statistical_projection_approved"] is False
        assert c["whole_resource_approved"] is False
        assert c["statistical_universe"]["fully_resolved"] is False
        assert m["warnings"]
    value = next(f for f in mappings[1]["fields"] if f["source"] == "OBS_VALUE")
    assert value["unit"] == "percent"
    assert value["measure_identity"] == SURVIVAL + "/M_DEUE_UE_TS_EA"


@pytest.mark.retained_data("source-foundation")
def test_special_keys_status_and_survival_are_documented_not_guessed(bundle):
    geo, survival = (bundle.contract(f) for f in FLOW_IDS)
    assert geo["geography"]["source_code"] == "_T"
    assert survival["geography"]["source_code"] == "_Z"
    assert geo["geography"]["canonical_geography_id"] is None
    assert survival["geography"]["divipola_join_allowed"] is False
    assert survival["categories"]["TASA_SV"]["names"][0]["value"] == "t+1"
    assert survival["categories"]["ACTIVIDAD"]["code"] == "B"
    assert "supervision" not in json.dumps(survival)
    assert survival["unit"]["denominator"]["computable_from_this_series"] is False
    assert "survival_period_anchor" in {g["id"] for g in survival["unresolved"]}
    assert geo["unit"]["denominator"]["status"] == "not_a_rate"
    assert "Valor predeterminado" in geo["status"]["names"][0]["value"]


@pytest.mark.retained_data("source-foundation")
@pytest.mark.parametrize("flow,value", [(GEO, 0), (GEO, 42)])
def test_valid_source_fact_projects_only_proven_meanings(bundle, flow, value):
    output = bundle.project_fact(flow, fact(bundle, flow, value))
    json.dumps(output, allow_nan=False)
    assert output["value"] == float(value)
    assert output["statistical_projection_approved"] is False
    assert output["canonical_entity_join_allowed"] is False
    assert output["unresolved"]
    assert "cohort_year" not in output
    assert "follow_up_year" not in output


@pytest.mark.retained_data("source-foundation")
@pytest.mark.parametrize("value", [0, 100, Decimal("42.5")])
def test_declared_percent_bounds_do_not_approve_inconsistent_source_content(bundle, value):
    candidate = fact(bundle, SURVIVAL, value)
    bundle.validate_field_values(SURVIVAL, candidate["fields"])
    with pytest.raises(ValueError, match="SOURCE_CONTENT_DOMAIN_CONFLICT"):
        bundle.project_fact(SURVIVAL, candidate)


@pytest.mark.retained_data("source-foundation")
@pytest.mark.parametrize(
    "flow,value",
    [
        (GEO, True),
        (GEO, "42"),
        (GEO, None),
        (GEO, -1),
        (GEO, 0.5),
        (GEO, float("nan")),
        (GEO, float("inf")),
        (SURVIVAL, -0.1),
        (SURVIVAL, 100.001),
        (SURVIVAL, Decimal("NaN")),
    ],
)
def test_invalid_numbers_fail_closed(bundle, flow, value):
    with pytest.raises(ValueError, match="SIEP_SEMANTICS"):
        bundle.validate_fact(flow, fact(bundle, flow, value))


@pytest.mark.retained_data("source-foundation")
@pytest.mark.parametrize(
    "key,value",
    [
        ("UNIT_MEASURE", "RO"),
        ("FREQ", "M"),
        ("OBS_STATUS", "B"),
        ("LOCAL_GEOGR", "_T"),
        ("SEXO", "_T"),
        ("TAMANO", "_T"),
        ("NIV_EP", "_T"),
        ("TASA_SV", "Y2"),
        ("ACTIVIDAD", "05"),
        ("MEASURE", "M_DEUE_UE_EA"),
        ("TIME_PERIOD", "2025"),
        ("TIME_PERIOD", 2021),
    ],
)
def test_valid_dictionary_codes_from_other_series_still_rejected(bundle, key, value):
    candidate = fact(bundle, SURVIVAL)
    candidate["fields"][key] = value
    with pytest.raises(ValueError, match="SIEP_SEMANTICS"):
        bundle.validate_fact(SURVIVAL, candidate)


@pytest.mark.retained_data("source-foundation")
@pytest.mark.parametrize(
    "key",
    [
        "flow_id",
        "dsd_ref",
        "measure_code",
        "series_key",
        "flow_mapping_sha256",
        "dsd_mapping_sha256",
        "dictionary_cache_sha256",
        "content_body_sha256",
        "documentation_sha256",
        "recovery_body_sha256",
    ],
)
def test_context_drift_rejected(bundle, key):
    candidate = fact(bundle)
    candidate["context"][key] = "changed"
    with pytest.raises(ValueError, match="PINNED_CONTEXT_MISMATCH"):
        bundle.validate_fact(GEO, candidate)


@pytest.mark.retained_data("source-foundation")
def test_missing_extra_fields_and_false_zero_substitution_rejected(bundle):
    for change in ("missing", "extra", "zero", "extra_envelope"):
        candidate = fact(bundle)
        if change == "missing":
            del candidate["fields"]["OBS_STATUS"]
        if change == "extra":
            candidate["fields"]["private_field"] = "synthetic"
        if change == "zero":
            candidate["context"]["whole_resource_approved"] = 0
        if change == "extra_envelope":
            candidate["raw_values"] = []
        with pytest.raises(ValueError, match="SIEP_SEMANTICS") as error:
            bundle.validate_fact(GEO, candidate)
        assert "synthetic" not in str(error.value)


@pytest.mark.retained_data("source-foundation")
def test_joins_are_only_exact_observation_reconciliation(bundle):
    a = fact(bundle)
    bundle.validate_join(a, copy.deepcopy(a))
    with pytest.raises(ValueError, match="SOURCE_CONTENT_DOMAIN_CONFLICT"):
        bundle.validate_join(a, fact(bundle, SURVIVAL))
    b = copy.deepcopy(a)
    b["fields"]["TIME_PERIOD"] = "2023"
    with pytest.raises(ValueError, match="DIFFERENT_OBSERVATION_PERIOD"):
        bundle.validate_join(a, b)


@pytest.mark.retained_data("source-foundation")
def test_returned_contract_mutation_cannot_weaken_validator(bundle):
    returned = bundle.contract(GEO)
    returned["fixed_codes"]["LOCAL_GEOGR"] = "00"
    returned["unresolved"].clear()
    assert bundle.contract(GEO)["unresolved"]
    changed = fact(bundle)
    changed["fields"]["LOCAL_GEOGR"] = "00"
    with pytest.raises(ValueError, match="FIXED_CODE_MISMATCH"):
        bundle.validate_fact(GEO, changed)
    with pytest.raises(ValueError, match="FLOW_OUTSIDE_SCOPE"):
        bundle.contract("DANE:M_DEUE_EA_CIIU:1.0")


@pytest.mark.retained_data("source-foundation")
@pytest.mark.parametrize("flow", FLOW_IDS)
def test_xml_checks_actual_bytes_and_retains_no_numbers(bundle, flow):
    receipt = inspect_observation_xml(bundle, flow, xml_body(bundle, flow))
    assert receipt["rows_validated"] == 3
    assert receipt["numeric_constraints_passed"] is True
    assert receipt["raw_values_retained"] is False
    assert "OBS_VALUE" not in json.dumps(receipt)


@pytest.mark.retained_data("source-foundation")
@pytest.mark.parametrize(
    "old,new",
    [
        (b' id="M_DEUE_EA_GEO"', b' id="M_DEUE_EA_CIIU"'),
        (b' agencyID="DANE"', b' agencyID="OTHER"'),
        (b' version="1.0"', b' version="2.0"'),
        (b'<g:Value id="LOCAL_GEOGR" value="_T"/>', b""),
        (b'value="NUMBER"', b'value="_EMPR"'),
        (b'value="42"', b'value="-1"'),
        (b'value="42"', b'value="1,000"'),
        (b'value="42"', b'value="NaN"'),
        (b'<g:ObsValue value="42"/>', b'<g:ObsValue value="42"/><g:ObsValue value="42"/>'),
        (
            b'<g:Value id="OBS_STATUS" value="A"/>',
            b'<g:Value id="OBS_STATUS" value="A"/><g:Value id="OBS_STATUS" value="A"/>',
        ),
    ],
)
def test_xml_rejects_identity_shape_and_numeric_drift(bundle, old, new):
    with pytest.raises(ValueError, match="SIEP_SEMANTICS"):
        inspect_observation_xml(bundle, GEO, xml_body(bundle).replace(old, new))


@pytest.mark.retained_data("source-foundation")
def test_xml_duplicate_period_caps_and_entity_expansion(bundle):
    for body in (
        xml_body(bundle, periods=["2022", "2022"]),
        xml_body(bundle, periods=["2021", "2022", "2023", "2024"]),
        b"x" * (MAX_BYTES + 1),
        b'<!DOCTYPE doc [<!ENTITY x "x">]><doc>&x;</doc>',
    ):
        with pytest.raises(ValueError, match="SIEP_SEMANTICS"):
            inspect_observation_xml(bundle, GEO, body)


@pytest.mark.retained_data("source-foundation")
@pytest.mark.parametrize("flow", FLOW_IDS)
def test_source_test_flags_are_preserved_and_block_production(bundle, flow):
    candidate = fact(bundle, flow)
    assert candidate["context"]["source_message_test"] is True
    if flow == GEO:
        output = bundle.project_fact(flow, candidate)
        assert output["source_message_test"] is True
        assert output["production_statistic_eligible"] is False
    with pytest.raises(
        ValueError, match=r"SOURCE_MESSAGE_MARKED_TEST|SOURCE_CONTENT_DOMAIN_CONFLICT"
    ):
        bundle.validate_production_fact(flow, candidate)
    candidate["context"]["source_message_test"] = False
    with pytest.raises(ValueError, match="PINNED_CONTEXT_MISMATCH"):
        bundle.validate_fact(flow, candidate)


@pytest.mark.retained_data("source-foundation")
@pytest.mark.parametrize(
    "old,new",
    [
        (b"<m:Test>true</m:Test>", b"<m:Test>false</m:Test>"),
        (b"<m:Test>true</m:Test>", b""),
        (b'action="Information"', b'action="Delete"'),
        (b'action="Information"', b'action="Replace"'),
    ],
)
def test_message_disposition_drift_rejected(bundle, old, new):
    with pytest.raises(ValueError, match="SIEP_SEMANTICS"):
        inspect_observation_xml(bundle, GEO, xml_body(bundle).replace(old, new))


@pytest.mark.retained_data("source-foundation")
def test_documentation_tampering_cannot_be_self_approved(tmp_path: Path):
    doc = json.loads((EVIDENCE / "documentation.json").read_text())
    doc["review_date"] = "changed"
    (tmp_path / "documentation.json").write_text(json.dumps(doc))
    with pytest.raises(ValueError, match="DOCUMENTATION_REVISION_CHANGED"):
        load_contracts(FOUNDATION, tmp_path)


def test_upstream_revision_drift_requires_review(tmp_path: Path):
    first = tmp_path / "siep-mapping/dataflow-mapping-candidates.jsonl.gz"
    first.parent.mkdir()
    first.write_bytes(b"changed")
    with pytest.raises(ValueError, match="INPUT_REVISION_CHANGED"):
        load_contracts(tmp_path, EVIDENCE)


@pytest.mark.retained_data("source-foundation")
def test_export_is_self_contained_in_release_evidence():
    assert EVIDENCE == FOUNDATION.parent / "source-semantics/siep"
    result = export_mappings()
    assert len(result) == 2
    assert all(m["pins"]["source_message_test"] is True for m in result)
    assert "artifacts/" not in json.dumps(result)
    assert any("source_percentage_domain_conflict" in w for w in result[1]["warnings"])


def _supplemental_fixture(tmp_path, mutation=None):
    with gzip.open(FOUNDATION / SUPPLEMENTAL_PATH, "rt") as stream:
        rows = [json.loads(line) for line in stream]
    if mutation:
        mutation(rows)
    target = tmp_path / SUPPLEMENTAL_PATH
    target.parent.mkdir(parents=True)
    with gzip.open(target, "wt") as stream:
        for row in rows:
            stream.write(json.dumps(row) + "\n")
    manifest = {
        "artifacts": {
            target.name: {
                "sha256": hashlib.sha256(target.read_bytes()).hexdigest(),
                "records": len(rows),
            }
        }
    }
    (target.parent / "manifest.json").write_text(json.dumps(manifest))
    return target


@pytest.mark.retained_data("source-foundation")
def test_unrelated_append_preserves_exact_siep_binding(tmp_path):
    _supplemental_fixture(
        tmp_path,
        lambda rows: rows.append({"source_family": "anda", "source_identity": "anda:test"}),
    )
    binding = verify_supplemental_binding(tmp_path)
    assert binding["source_records"] == 461
    assert binding["source_records_unchanged"] is True
    assert binding["historical_artifact_sha256"] != binding["current_artifact_sha256"]


@pytest.mark.retained_data("source-foundation")
@pytest.mark.parametrize("mutation", ["change", "add", "delete", "reorder", "relabel"])
def test_changed_source_sequence_cannot_be_self_rehashed(tmp_path, mutation):
    def mutate(rows):
        indices = [i for i, row in enumerate(rows) if row.get("source_family") == "dane_siep_sdmx"]
        first, second = indices[:2]
        if mutation == "change":
            rows[first]["review_required"] = not rows[first]["review_required"]
        elif mutation == "add":
            rows.append(copy.deepcopy(rows[first]))
        elif mutation == "delete":
            rows.pop(first)
        elif mutation == "reorder":
            rows[first], rows[second] = rows[second], rows[first]
        else:
            rows[first]["source_family"] = "anda"

    _supplemental_fixture(tmp_path, mutate)
    with pytest.raises(ValueError, match="INPUT_REVISION_CHANGED"):
        verify_supplemental_binding(tmp_path)


@pytest.mark.retained_data("source-foundation")
@pytest.mark.parametrize("field,value", [("sha256", "0" * 64), ("records", 1)])
def test_shared_container_manifest_must_match(tmp_path, field, value):
    target = _supplemental_fixture(tmp_path)
    path = target.parent / "manifest.json"
    manifest = json.loads(path.read_text())
    manifest["artifacts"][target.name][field] = value
    path.write_text(json.dumps(manifest))
    with pytest.raises(ValueError, match="INPUT_REVISION_CHANGED"):
        verify_supplemental_binding(tmp_path)
