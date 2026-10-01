from __future__ import annotations

import gzip
import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from releases.native_stack_r1.source_foundation_siep_mapping import (
    OFFICIAL_CODELIST_TARGETS,
    OFFICIAL_METADATA_CACHE_FILENAME,
    OFFICIAL_METADATA_VERSION,
    _load_official_metadata_cache,
    _matching_official_codelists,
    _official_label_resolution,
    _write_official_metadata_cache,
    build,
)

ROOT = Path(__file__).parents[2]
HELD_ROOT = ROOT / "releases/native_stack_r1/data/source-foundation"


def _rows(path: Path) -> list[dict[str, object]]:
    with gzip.open(path, "rt", encoding="utf-8") as stream:
        return [json.loads(line) for line in stream]


def _assert_no_raw_content(value: object) -> None:
    if isinstance(value, dict):
        for key, child in value.items():
            assert key not in {
                "raw_rows",
                "raw_values",
                "sample_values",
                "sample_records",
                "first_rows",
                "example_values",
                "observed_values",
            } or child in (None, [], {})
            _assert_no_raw_content(child)
    elif isinstance(value, list):
        for child in value:
            _assert_no_raw_content(child)


@pytest.mark.retained_data("source-foundation")
def test_held_siep_build_emits_exact_230_flows_and_10_reusable_dsds(tmp_path: Path) -> None:
    output = tmp_path / "siep-mapping"
    manifest = build(HELD_ROOT, output)

    assert manifest["counts"]["dataflow_candidates"] == 230
    assert manifest["counts"]["dsd_candidates"] == 10
    assert manifest["counts"]["codelist_references"] == 14
    assert manifest["counts"]["field_candidates"] == 1628
    assert manifest["readiness"]["status"] == "candidate_only"
    assert manifest["readiness"]["semantic_approval"] is False
    assert manifest["retention"]["network_used"] is False

    flow_rows = _rows(output / "dataflow-mapping-candidates.jsonl.gz")
    dsd_rows = _rows(output / "dsd-mapping-candidates.jsonl.gz")
    assert len(flow_rows) == 230
    assert len(dsd_rows) == 10
    assert len({row["source_identity"] for row in flow_rows}) == 230
    assert len({row["structure_ref"] for row in dsd_rows}) == 10
    assert all(row["semantic_approval_status"] == "not_approved" for row in flow_rows)
    assert all(row["auto_usable"] is False for row in flow_rows)
    assert all("resource_ledger_entry_missing" not in row["unresolved"] for row in flow_rows)
    assert manifest["resource_ledger_required"] is False
    _assert_no_raw_content(manifest)
    for path in output.glob("*.jsonl.gz"):
        for row in _rows(path):
            _assert_no_raw_content(row)


@pytest.mark.retained_data("source-foundation")
def test_official_codelist_metadata_closes_definition_gap_without_approving_semantics(
    tmp_path: Path,
) -> None:
    receipt = {
        "request_url": "https://siep.dane.gov.co/nsi-jax-ws/rest/codelist/DANE/CL_UNIT_MEASURE/1.0",
        "final_url": "https://siep.dane.gov.co/nsi-jax-ws/rest/codelist/DANE/CL_UNIT_MEASURE/1.0",
        "method": "GET",
        "query": [],
        "host_policy_id": "dane-siep-sdmx-v1",
        "status_code": 200,
        "retrieved_at": "2026-09-07T00:00:00+00:00",
        "body_sha256": "a" * 64,
        "response_bytes": 100,
        "detected_content_type": "application/vnd.sdmx.structure+xml;version=2.1",
        "classification": "expected_data",
        "warning_codes": [],
    }
    official = {
        "DANE:CL_UNIT_MEASURE(1.0)": {
            "codelist_ref": "DANE:CL_UNIT_MEASURE(1.0)",
            "resolution_role": "unit",
            "definition_status": "official_metadata_resolved",
            "official_reference": {
                "agency_id": "DANE",
                "id": "CL_UNIT_MEASURE",
                "version": "1.0",
                "urn": None,
            },
            "names": [{"value": "Unidad de medida", "language": "es"}],
            "entry_count": 1,
            "codes": [
                {
                    "id": "PT",
                    "parent_id": None,
                    "names": [{"value": "Porcentaje", "language": "es"}],
                }
            ],
            "source_receipt": receipt,
            "semantic_approval_status": "not_approved",
            "review_required": True,
        }
    }

    output = tmp_path / "siep-mapping"
    manifest = build(HELD_ROOT, output, official_metadata=official)
    codelists = _rows(output / "codelist-gaps.jsonl.gz")
    flows = _rows(output / "dataflow-mapping-candidates.jsonl.gz")
    unit = next(row for row in codelists if row["codelist_ref"].endswith("CL_UNIT_MEASURE(1.0)"))
    mappings = _rows(output / "official-codelist-mappings.jsonl.gz")

    assert unit["definition_status"] == "official_metadata_resolved"
    assert unit["codes_retained"] is True
    assert unit["labels_retained"] is True
    assert unit["observation_values_retained"] is False
    assert "codelist_contents_unresolved" not in {
        row["gap_code"]
        for row in _rows(output / "semantic-gaps.jsonl.gz")
        if row["scope_identity"] == unit["codelist_ref"]
    }
    assert mappings[0]["source_code"] == "PT"
    assert mappings[0]["canonical_target_candidate"] == "percent"
    assert mappings[0]["semantic_approval_status"] == "not_approved"
    assert len(flows) == 230
    assert all(row["semantic_resolution_status"] == "partial_metadata_resolution" for row in flows)
    assert flows[0]["official_codelist_resolutions"][0]["entry_count"] == 1
    assert manifest["readiness"]["semantic_approval"] is False
    _assert_no_raw_content(unit)

    _write_official_metadata_cache(output, official, {})
    offline_manifest = build(HELD_ROOT, output)
    assert offline_manifest["counts"]["official_codelists_resolved"] == 1
    assert offline_manifest["counts"]["official_code_mappings"] == 1
    assert offline_manifest["retention"]["network_used"] is False


def test_label_resolution_does_not_guess_compound_units_or_mixed_frequency_labels() -> None:
    assert (
        _official_label_resolution(
            role="unit",
            names=[{"value": "Por 100.000 personas aseguradas", "language": "es"}],
        )["canonical_target_candidate"]
        is None
    )
    assert (
        _official_label_resolution(
            role="unit",
            names=[{"value": "Toneladas por hectárea", "language": "es"}],
        )["canonical_target_candidate"]
        is None
    )
    assert (
        _official_label_resolution(
            role="frequency",
            names=[{"value": "Diaria - semana laboral", "language": "es"}],
        )["canonical_target_candidate"]
        is None
    )
    assert (
        _official_label_resolution(
            role="unit",
            names=[{"value": "Índice", "language": "es"}],
        )["canonical_target_candidate"]
        == "index_points"
    )


def test_official_matching_uses_target_agency_and_cache_rejects_wrong_agency(
    tmp_path: Path,
) -> None:
    codelist_ref = "SDMX:CL_OBS_STATUS(2.2)"
    target = OFFICIAL_CODELIST_TARGETS[codelist_ref]

    def descriptor(agency_id: str) -> SimpleNamespace:
        return SimpleNamespace(
            reference=SimpleNamespace(
                agency_id=agency_id,
                id=target["id"],
                version=target["version"],
            )
        )

    assert len(_matching_official_codelists([descriptor("SDMX")], target)) == 1
    assert _matching_official_codelists([descriptor("DANE")], target) == []

    bad_cache = tmp_path / "bad-cache"
    bad_cache.mkdir()
    (bad_cache / OFFICIAL_METADATA_CACHE_FILENAME).write_text(
        json.dumps(
            {
                "version": OFFICIAL_METADATA_VERSION,
                "codelists": {
                    codelist_ref: {
                        "codelist_ref": codelist_ref,
                        "definition_status": "official_metadata_resolved",
                        "official_reference": {
                            "agency_id": "DANE",
                            "id": target["id"],
                            "version": target["version"],
                        },
                    }
                },
                "failures": {},
                "failure_history": {},
            }
        )
        + "\n"
    )
    with pytest.raises(ValueError, match="SIEP_OFFICIAL_CACHE_REFERENCE_MISMATCH"):
        _load_official_metadata_cache(bad_cache, [codelist_ref])

    good_cache = tmp_path / "good-cache"
    good_metadata = {
        "codelist_ref": codelist_ref,
        "definition_status": "official_metadata_resolved",
        "official_reference": {
            "agency_id": "SDMX",
            "id": target["id"],
            "version": target["version"],
        },
    }
    historical_failure = {
        "codelist_ref": codelist_ref,
        "status": "blocked",
        "code": "SIEP_OFFICIAL_CODELIST_REFERENCE_MISMATCH",
    }
    _write_official_metadata_cache(
        good_cache,
        {codelist_ref: good_metadata},
        {},
        {codelist_ref: [historical_failure]},
    )
    successes, failures, failure_history = _load_official_metadata_cache(good_cache, [codelist_ref])
    assert successes[codelist_ref]["official_reference"]["agency_id"] == "SDMX"
    assert failures == {}
    assert failure_history == {codelist_ref: [historical_failure]}
