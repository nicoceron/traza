"""Focused acceptance tests for the dated registry-resolution receipts."""

from __future__ import annotations

import gzip
import importlib.util
import json
import sys
from pathlib import Path
from types import ModuleType

import pytest

ROOT = Path(__file__).resolve().parents[2]
MODULE_PATH = ROOT / "releases" / "native_stack_r1" / "registry_acceptance.py"
RECEIPT_PATH = ROOT / "releases" / "native_stack_r1" / "registry_acceptance_receipt.json"


def _module() -> ModuleType:
    spec = importlib.util.spec_from_file_location("registry_acceptance", MODULE_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _paths() -> dict[str, Path]:
    return {
        "registry_root": ROOT / "artifacts" / "registry-resolution-20260830",
        "source_root": ROOT / "artifacts" / "source-portfolio-resolution-20260904",
        "portfolio_path": (
            ROOT / "releases" / "native_stack_r1" / "data" / "priority-source-portfolio.json"
        ),
        "prior_receipt_path": (
            ROOT / "releases" / "native_stack_r1" / "source-live-verification-2026-09-04.json"
        ),
        "materialized_registry_path": (
            ROOT / "releases" / "native_stack_r1" / "data" / "materialized-socrata-registry.json"
        ),
    }


def _require_local_evidence() -> None:
    paths = _paths()
    required = (
        paths["registry_root"] / "bundle" / "manifest.json",
        paths["registry_root"] / "live-socrata-manifest.json",
        paths["source_root"] / "manifest.json",
    )
    if not all(path.is_file() for path in required):
        pytest.skip(
            "ignored registry evidence bundle is unavailable; only the committed summary receipt "
            "can be checked in this checkout"
        )


def test_committed_receipt_is_a_summary_not_a_clean_checkout_recomputation() -> None:
    """The tracked receipt is readable even when ignored recomputation evidence is absent."""

    receipt = json.loads(RECEIPT_PATH.read_text(encoding="utf-8"))

    assert receipt["status"] == "pass"
    assert receipt["failed_checks"] == []
    assert receipt["human_semantic_approval"] == "not_asserted"
    assert receipt["evidence_recomputation"]["at_generation"] == (
        "performed_against_ignored_local_bundle"
    )
    assert receipt["evidence_recomputation"]["clean_checkout"] == (
        "not_evaluated_without_ignored_bundle"
    )
    assert receipt["ignored_bundle_required_for_recomputation"] is True
    assert receipt["counts"]["socrata_current"] == 8390
    assert receipt["counts"]["cross_source_columns"] == 1637751
    assert receipt["counts"]["resolution_gaps"] == 0
    assert "https://" not in json.dumps(receipt, sort_keys=True)


def test_dated_resolution_receipt_recomputes_only_with_ignored_evidence() -> None:
    _require_local_evidence()
    module = _module()
    receipt = module.check_resolution_artifacts(**_paths())

    assert receipt["status"] == "pass"
    assert receipt["human_semantic_approval"] == "not_asserted"
    assert receipt["evidence_recomputation"]["at_generation"] == (
        "performed_against_ignored_local_bundle"
    )
    receipt_text = json.dumps(receipt, sort_keys=True)
    assert "https://" not in receipt_text
    assert "source_external_id_claim" not in receipt_text
    assert "raw_response" not in receipt_text
    assert receipt["counts"] == {
        "asset_metadata_gaps": 0,
        "asset_ontology_gaps": 0,
        "canonical_candidate_ids": 128456,
        "canonical_join_ids": 9107,
        "canonical_reference_gaps": 0,
        "cross_source_asset_families": 22,
        "cross_source_assets": 13783,
        "cross_source_column_disposition_gaps": 0,
        "cross_source_columns": 1637751,
        "cross_source_family_coverage_gaps": 0,
        "cross_source_family_coverage_records": 22,
        "current_exact_count_gaps": 0,
        "current_exact_count_records": 8390,
        "current_field_disposition_gaps": 0,
        "current_resolution_gaps": 0,
        "current_source_metadata_gaps": 0,
        "current_source_metadata_records": 8390,
        "duplicate_review_candidates": 2342,
        "duplicate_representatives": 0,
        "field_dispositions": 104006,
        "field_dispositions_current": 103964,
        "joins": 9107,
        "materialized_external_datasets": 213,
        "metadata_absence_rows_current": 3259,
        "metadata_claim_disposition_gaps": 0,
        "metadata_full_path_rows": 8394,
        "metadata_key_disposition_gaps": 0,
        "metadata_keyset_hash_only_rows": 0,
        "resolution_gaps": 0,
        "semantic_candidates": 128456,
        "socrata_current": 8390,
        "socrata_added": 7,
        "socrata_frozen": 8387,
        "socrata_historical": 8394,
        "socrata_withdrawn": 4,
        "source_families": 21,
    }
    assert receipt["review_dispositions"]["joins"]["reviewed_true"] == 0
    assert receipt["review_dispositions"]["joins"]["reviewed_false"] == 9107
    assert receipt["review_dispositions"]["joins"]["reviewed_missing"] == 0
    assert receipt["review_dispositions"]["joins"]["canonical_id_unique"] is True
    assert receipt["review_dispositions"]["joins"]["dispositions"] == {"review_required": 9107}
    assert receipt["review_dispositions"]["candidates"]["canonical_id_unique"] is True
    assert sum(receipt["review_dispositions"]["candidates"]["semantic"].values()) == 128456
    assert receipt["cross_source_family_dispositions"] == {"observed_in_evidence_catalog": 22}
    assert receipt["endpoint_classifications"] == {
        "dane_cenu|api_inventory|endpoint": 92,
        "dane_sipsa|api_inventory|endpoint": 4,
        "registry_direct_endpoints|registry_evidence|endpoint": 42,
        "terridata_alternate|authoritative_alternate|endpoint": 4,
    }


def test_checker_fails_closed_on_tampered_source_receipt(tmp_path: Path) -> None:
    _require_local_evidence()
    module = _module()
    paths = _paths()
    source_root = tmp_path / "source"
    source_root.mkdir()
    source_manifest = paths["source_root"] / "manifest.json"
    source_manifest_copy = json.loads(source_manifest.read_text(encoding="utf-8"))
    source_manifest_copy["counts"]["resolution_gaps"] = 1
    (source_root / "manifest.json").write_text(
        json.dumps(source_manifest_copy, sort_keys=True), encoding="utf-8"
    )
    source_output = paths["source_root"] / "source-family-resolution.jsonl.gz"
    (source_root / source_output.name).write_bytes(source_output.read_bytes())

    receipt = module.check_resolution_artifacts(
        registry_root=paths["registry_root"],
        source_root=source_root,
        portfolio_path=paths["portfolio_path"],
        prior_receipt_path=paths["prior_receipt_path"],
        materialized_registry_path=paths["materialized_registry_path"],
    )

    assert receipt["status"] == "fail"
    assert "manifests_and_output_hashes" in receipt["failed_checks"]
    assert all("portfolio" not in json.dumps(value).lower() for value in receipt["failed_checks"])


def test_jsonl_input_is_streamed(tmp_path: Path) -> None:
    module = _module()
    path = tmp_path / "rows.jsonl.gz"
    with gzip.open(path, "wt", encoding="utf-8") as stream:
        for index in range(3):
            stream.write(json.dumps({"ordinal": index}) + "\n")

    assert [row["ordinal"] for row in module._iter_jsonl_gz(path)] == [0, 1, 2]
