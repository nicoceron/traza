"""Cross-source registry, metadata, and ontology coverage acceptance tests."""

from __future__ import annotations

import gzip
import importlib.util
import json
from datetime import datetime
from pathlib import Path
from types import ModuleType

import httpx
import polars as pl

ROOT = Path(__file__).resolve().parents[2]
MODULE_PATH = ROOT / "releases" / "native_stack_r1" / "registry_resolution.py"


def _module() -> ModuleType:
    spec = importlib.util.spec_from_file_location("registry_resolution", MODULE_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _write_jsonl(path: Path, rows: list[dict[str, object]]) -> None:
    with gzip.open(path, "wt", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row, sort_keys=True) + "\n")


def _read_jsonl(path: Path) -> list[dict[str, object]]:
    with gzip.open(path, "rt", encoding="utf-8") as handle:
        return [json.loads(line) for line in handle]


def _catalog_item(dataset_id: str, *, metadata_at: str, data_at: str) -> dict[str, object]:
    return {
        "resource": {
            "id": dataset_id,
            "type": "dataset",
            "metadata_updated_at": metadata_at,
            "data_updated_at": data_at,
        },
        "metadata": {"domain": "www.datos.gov.co"},
        "permalink": f"https://www.datos.gov.co/d/{dataset_id}",
    }


def _baseline_record(dataset_id: str, *, metadata_at: str, data_at: str) -> dict[str, object]:
    return {
        "dataset_id": dataset_id,
        "catalog": _catalog_item(dataset_id, metadata_at=metadata_at, data_at=data_at),
        "metadata": {"id": dataset_id, "columns": [{"fieldName": "value"}]},
        "rows": [{"value": "1"}],
        "ok": True,
        "retrieved_at": "2026-08-24T00:00:00Z",
    }


def _evidence_catalog(path: Path) -> None:
    path.mkdir()

    def write(name: str, rows: list[dict[str, object]], schema: dict[str, pl.DataType]) -> None:
        pl.DataFrame(rows, schema=schema).write_parquet(path / f"{name}.parquet")

    write(
        "assets",
        [
            {
                "asset_id": "asset:socrata:datos.gov.co:aaaa-0001",
                "family": "datos_gov_co_socrata",
                "role": "dataset_catalog",
                "record_kind": "dataset",
                "record_sha256": "a" * 64,
                "source_external_id_claim": "aaaa-0001",
                "evidence_locator": "baseline#record=0",
                "table_count": 1,
                "observed_row_count": 1,
                "evidence_status": "observed_rows",
            },
            {
                "asset_id": "asset:socrata:datos.gov.co:bbbb-0002",
                "family": "datos_gov_co_socrata",
                "role": "dataset_catalog",
                "record_kind": "dataset",
                "record_sha256": "d" * 64,
                "source_external_id_claim": "bbbb-0002",
                "evidence_locator": "baseline#record=1",
                "table_count": 1,
                "observed_row_count": 1,
                "evidence_status": "observed_rows",
            },
            {
                "asset_id": "asset:dane:study:1",
                "family": "dane_anda",
                "role": "study_catalog",
                "record_kind": "study",
                "record_sha256": "b" * 64,
                "source_external_id_claim": "study-1",
                "evidence_locator": "anda#record=0",
                "table_count": 1,
                "observed_row_count": 0,
                "evidence_status": "metadata_or_structure_only",
            },
        ],
        {
            "asset_id": pl.String,
            "family": pl.String,
            "role": pl.String,
            "record_kind": pl.String,
            "record_sha256": pl.String,
            "source_external_id_claim": pl.String,
            "evidence_locator": pl.String,
            "table_count": pl.Int64,
            "observed_row_count": pl.Int64,
            "evidence_status": pl.String,
        },
    )
    write(
        "tables",
        [
            {"table_id": "table:a", "asset_id": "asset:socrata:datos.gov.co:aaaa-0001"},
            {"table_id": "table:b", "asset_id": "asset:socrata:datos.gov.co:bbbb-0002"},
            {"table_id": "table:d", "asset_id": "asset:dane:study:1"},
        ],
        {"table_id": pl.String, "asset_id": pl.String},
    )
    write(
        "columns",
        [
            {
                "column_id": "column:a",
                "table_id": "table:a",
                "ordinal": 0,
                "observed_type": "integer",
                "observed_non_null_count": 1,
                "observed_distinct_count": 1,
                "observed_value_fingerprint": "7" * 64,
                "inference_confidence": 0.9,
                "evidence_status": "observed_values",
            },
            {
                "column_id": "column:b",
                "table_id": "table:b",
                "ordinal": 0,
                "observed_type": "text",
                "observed_non_null_count": 1,
                "observed_distinct_count": 1,
                "observed_value_fingerprint": "8" * 64,
                "inference_confidence": 0.7,
                "evidence_status": "observed_values",
            },
            {
                "column_id": "column:d",
                "table_id": "table:d",
                "ordinal": 0,
                "observed_type": "text",
                "observed_non_null_count": 0,
                "observed_distinct_count": 0,
                "observed_value_fingerprint": "9" * 64,
                "inference_confidence": 0.2,
                "evidence_status": "metadata_only",
            },
        ],
        {
            "column_id": pl.String,
            "table_id": pl.String,
            "ordinal": pl.Int64,
            "observed_type": pl.String,
            "observed_non_null_count": pl.Int64,
            "observed_distinct_count": pl.Int64,
            "observed_value_fingerprint": pl.String,
            "inference_confidence": pl.Float64,
            "evidence_status": pl.String,
        },
    )
    write(
        "graph_nodes",
        [
            {"node_id": "asset:socrata:datos.gov.co:aaaa-0001"},
            {"node_id": "asset:socrata:datos.gov.co:bbbb-0002"},
            {"node_id": "asset:dane:study:1"},
        ],
        {"node_id": pl.String},
    )
    write(
        "graph_edges",
        [
            {
                "edge_id": "edge:1",
                "from_node": "artifact:a",
                "to_node": "asset:socrata:datos.gov.co:aaaa-0001",
            },
            {
                "edge_id": "edge:3",
                "from_node": "artifact:a",
                "to_node": "asset:socrata:datos.gov.co:bbbb-0002",
            },
            {
                "edge_id": "edge:2",
                "from_node": "artifact:b",
                "to_node": "asset:dane:study:1",
            },
        ],
        {"edge_id": pl.String, "from_node": pl.String, "to_node": pl.String},
    )
    write(
        "semantic_assertions",
        [
            {
                "assertion_id": "assertion:1",
                "subject_id": "asset:dane:study:1",
                "predicate": "candidate_kind",
                "object_id": "concept:study",
            },
            {
                "assertion_id": "assertion:2",
                "subject_id": "column:b",
                "predicate": "potential_pii",
                "object_id": "concept:pii:identifier",
            },
        ],
        {
            "assertion_id": pl.String,
            "subject_id": pl.String,
            "predicate": pl.String,
            "object_id": pl.String,
        },
    )
    write(
        "issues",
        [],
        {"issue_id": pl.String, "subject_id": pl.String, "code": pl.String},
    )


def _ontology(path: Path) -> None:
    path.mkdir()
    pl.DataFrame(
        [
            {
                "object_id": "dataset:socrata:aaaa-0001",
                "object_type": "Dataset",
                "layer": "catalog",
                "state": "ok",
                "trust_class": "source_observation",
                "auto_usable": True,
            }
        ]
    ).write_parquet(path / "objects.parquet")
    pl.DataFrame(
        [
            {
                "subject_object_id": "dataset:socrata:aaaa-0001",
                "status": "ok",
                "response_sha256": "d" * 64,
                "rows_observed": 1,
                "raw_values_retained": False,
                "observed_at": datetime(2026, 8, 26),
            }
        ]
    ).write_parquet(path / "evidence.parquet")


def test_deep_scroll_uses_last_resource_id_and_reconciles_total() -> None:
    module = _module()
    calls: list[str] = []

    def fetch(scroll_id: str, _limit: int) -> dict[str, object]:
        calls.append(scroll_id)
        if scroll_id == "0":
            return {
                "resultSetSize": 3,
                "results": [
                    _catalog_item("aaaa-0001", metadata_at="m1", data_at="d1"),
                    _catalog_item("bbbb-0002", metadata_at="m1", data_at="d1"),
                ],
            }
        return {
            "resultSetSize": 3,
            "results": [_catalog_item("cccc-0003", metadata_at="m1", data_at="d1")],
        }

    rows, reported = module.deep_scroll_catalog(fetch, page_size=2)
    assert calls == ["0", "bbbb-0002"]
    assert reported == 3
    assert [row["resource"]["id"] for row in rows] == [
        "aaaa-0001",
        "bbbb-0002",
        "cccc-0003",
    ]


def test_refresh_checkpoint_reuses_successful_stages_and_retries_only_failure(
    tmp_path: Path,
) -> None:
    module = _module()
    catalog = _catalog_item("aaaa-0001", metadata_at="m2", data_at="d2")
    reasons = ["new", "recheck"]
    previous = {
        "dataset_id": "aaaa-0001",
        "catalog_record_sha256": module.canonical_hash(catalog),
        "refresh_reasons": reasons,
        "metadata": {
            "status": "ok",
            "http_status": 200,
            "response_sha256": "a" * 64,
            "column_count": 1,
            "columns": [],
            "metadata_keyset_sha256": "c" * 64,
            "missing_claims": [],
        },
        "sample": {"status": "error", "http_status": 429},
        "count": {
            "status": "ok",
            "http_status": 200,
            "response_sha256": "b" * 64,
            "row_count": 10,
        },
    }

    class Client:
        def __init__(self) -> None:
            self.urls: list[str] = []

        def get(self, url: str, *, params: dict[str, str] | None = None) -> httpx.Response:
            del params
            self.urls.append(url)
            return httpx.Response(
                200,
                request=httpx.Request("GET", url),
                json=[{":id": "row-1", "value": "1"}],
            )

    client = Client()
    record = module._refresh_dataset(
        client,
        "aaaa-0001",
        catalog,
        reasons,
        previous,
    )
    assert client.urls == ["https://www.datos.gov.co/resource/aaaa-0001.json"]
    assert record["checkpoint_reused"] is True
    assert record["metadata"] == previous["metadata"]
    assert record["count"] == {
        "status": "not_requested",
        "disposition": "delegated_to_revision_checked_exact_count_snapshot",
    }
    assert record["sample"]["status"] == "ok"

    checkpoint = tmp_path / "refresh-checkpoint" / "aaaa-0001.json"
    module._write_checkpoint(checkpoint, record)
    assert module._read_checkpoint(checkpoint) == record


def test_nonempty_sample_never_substitutes_for_an_exact_count() -> None:
    module = _module()
    catalog = _catalog_item(
        "aaaa-0001",
        metadata_at="2026-08-24T00:00:00Z",
        data_at="2026-08-24T00:00:00Z",
    )
    rows = module._socrata_resolution_rows(
        {
            "aaaa-0001": {
                "catalog": catalog,
                "complete": True,
                "metadata_sha256": "a" * 64,
                "sample_sha256": "b" * 64,
                "metadata_profile": {
                    "metadata_key_count": 1,
                    "metadata_keyset_sha256": "c" * 64,
                    "metadata_key_path_count": 1,
                    "metadata_key_dispositions": [
                        {
                            "key_hash": "d" * 64,
                            "hash_kind": "key_path",
                            "disposition": "observed_path",
                        }
                    ],
                    "column_count": 1,
                    "missing_claims": [],
                },
            }
        },
        {"aaaa-0001": catalog},
        {
            "aaaa-0001": {
                "sample": {
                    "status": "ok",
                    "response_sha256": "e" * 64,
                    "row_count": 3,
                },
                "count": {"status": "not_requested"},
            }
        },
        {
            "aaaa-0001": {
                "metadata": {"name": "Example", "columns": [{"fieldName": "value"}]},
                "metadata_response_sha256": "f" * 64,
            }
        },
        {
            "aaaa-0001": {
                "contract_version": "socrata-exact-count/1.0.0",
                "status": "unavailable",
            }
        },
        {
            "aaaa-0001": {
                "evidence_status": "complete",
                "semantic_disposition": "catalog_only",
                "privacy_level": "none_observed",
            }
        },
        {},
    )

    assert rows[0]["count_status"] == "unavailable"
    assert rows[0]["count_resolution"] == "exact_count_missing"
    assert rows[0]["row_count"] is None
    assert rows[0]["resolution_status"] == "gap"


def test_data_change_delegates_exact_count_to_snapshot() -> None:
    module = _module()
    catalog = _catalog_item("aaaa-0001", metadata_at="m1", data_at="d2")

    class Client:
        def __init__(self) -> None:
            self.params: list[dict[str, str]] = []

        def get(self, url: str, *, params: dict[str, str] | None = None) -> httpx.Response:
            assert url.endswith("/resource/aaaa-0001.json")
            assert params is not None
            self.params.append(params)
            payload = [{"value": "1"}]
            return httpx.Response(
                200,
                request=httpx.Request("GET", url),
                json=payload,
            )

    client = Client()
    record = module._refresh_dataset(
        client,
        "aaaa-0001",
        catalog,
        ["data_changed"],
    )

    assert record["sample"]["status"] == "ok"
    assert record["count"] == {
        "status": "not_requested",
        "disposition": "delegated_to_revision_checked_exact_count_snapshot",
    }
    assert all("$select" not in params for params in client.params)


def test_build_resolution_covers_current_withdrawn_assets_and_fields(tmp_path: Path) -> None:
    module = _module()
    baseline = tmp_path / "baseline.jsonl.gz"
    live = tmp_path / "live.jsonl.gz"
    refresh = tmp_path / "refresh.jsonl.gz"
    metadata_snapshot = tmp_path / "metadata-and-counts.jsonl.gz"
    count_receipts = tmp_path / "counts.jsonl.gz"
    normalized = tmp_path / "normalized.jsonl.gz"
    fields = tmp_path / "fields.jsonl.gz"
    candidates = tmp_path / "candidates.jsonl.gz"
    joins = tmp_path / "joins.jsonl.gz"
    issues = tmp_path / "issues.jsonl.gz"
    evidence_db = tmp_path / "evidence-catalog"
    ontology_db = tmp_path / "ontology"
    output = tmp_path / "output"

    old_time = "2026-08-24T00:00:00.000Z"
    _write_jsonl(
        baseline,
        [
            _baseline_record("aaaa-0001", metadata_at=old_time, data_at=old_time),
            _baseline_record("bbbb-0002", metadata_at=old_time, data_at=old_time),
        ],
    )
    _write_jsonl(
        live,
        [
            _catalog_item("aaaa-0001", metadata_at=old_time, data_at=old_time),
            _catalog_item("cccc-0003", metadata_at="2026-08-30", data_at="2026-08-30"),
        ],
    )
    _write_jsonl(
        refresh,
        [
            {
                "dataset_id": "cccc-0003",
                "catalog_record_sha256": "e" * 64,
                "refresh_reasons": ["new"],
                "metadata": {
                    "status": "ok",
                    "http_status": 200,
                    "response_sha256": "f" * 64,
                    "metadata_key_count": 1,
                    "metadata_keyset_sha256": "a" * 64,
                    "missing_claims": [],
                    "column_count": 1,
                    "columns": [
                        {
                            "field_key_sha256": "1" * 64,
                            "declared_type": "number",
                            "privacy_signals": [],
                        }
                    ],
                },
                "sample": {
                    "status": "ok",
                    "http_status": 200,
                    "response_sha256": "2" * 64,
                    "row_count": 1,
                    "fields": [
                        {
                            "field_key_sha256": "1" * 64,
                            "non_null_values": 1,
                            "observed_types": ["integer"],
                            "distinct_values": 1,
                        }
                    ],
                },
                "count": {"status": "ok", "http_status": 200, "row_count": 1},
                "retrieved_at": "2026-08-30T00:00:00Z",
            }
        ],
    )
    _write_jsonl(
        count_receipts,
        [
            {
                "contract_version": "socrata-exact-count/1.0.0",
                "dataset_id": dataset_id,
                "canonical_dataset_id": f"datos_gov_co:{dataset_id}",
                "status": "exact",
                "row_count": 1,
                "count_observed_at": "2026-08-30T00:00:00Z",
                "count_response_sha256": digest * 64,
                "count_evidence_source": "test_receipt",
                "count_source_artifact_sha256": None,
                "catalog_data_updated_at": data_updated_at,
                "revision_disposition": ("count_observed_at_or_after_catalog_data_revision"),
                "raw_response_retained": False,
            }
            for dataset_id, digest, data_updated_at in (
                ("aaaa-0001", "a", old_time),
                ("cccc-0003", "b", "2026-08-30"),
            )
        ],
    )
    _write_jsonl(
        metadata_snapshot,
        [
            {
                "contract_version": "socrata-registry-snapshot/1.0.0",
                "dataset_id": f"datos_gov_co:{dataset_id}",
                "source_dataset_id": dataset_id,
                "metadata_status": "current_revision_snapshot",
                "metadata": {
                    "name": dataset_id,
                    "description": "test",
                    "columns": [{"fieldName": "value", "dataTypeName": "number"}],
                    "category": "test",
                    "license": "test",
                    "attribution": "test",
                    "attributionLink": "https://example.test",
                    "owner": {"id": "test"},
                },
                "metadata_response_sha256": "c" * 64,
                "count_status": "exact",
                "row_count": 1,
                "count_response_sha256": digest * 64,
                "sample_rows_included": False,
            }
            for dataset_id, digest in (("aaaa-0001", "a"), ("cccc-0003", "b"))
        ],
    )
    _write_jsonl(
        normalized,
        [
            {
                "dataset_id": "aaaa-0001",
                "evidence_status": "complete",
                "semantic_disposition": "use_case_candidate",
                "privacy_level": "none_observed",
                "confidence": "high",
                "source_record_sha256": "3" * 64,
                "auto_usable": False,
            },
            {
                "dataset_id": "bbbb-0002",
                "evidence_status": "complete",
                "semantic_disposition": "catalog_only",
                "privacy_level": "none_observed",
                "confidence": "medium",
                "source_record_sha256": "4" * 64,
                "auto_usable": False,
            },
        ],
    )
    _write_jsonl(
        fields,
        [
            {
                "dataset_id": "aaaa-0001",
                "field_id": "field:a",
                "source_field_key_sha256": "5" * 64,
                "non_null_values": 1,
                "observed_type": "integer",
                "privacy_signals": [],
                "quality_flags": [],
                "roles": ["measure_candidate"],
                "confidence": "high",
                "evidence_hash": "6" * 64,
                "auto_usable": False,
            },
            {
                "dataset_id": "bbbb-0002",
                "field_id": "field:b",
                "source_field_key_sha256": "7" * 64,
                "non_null_values": 1,
                "observed_type": "text",
                "privacy_signals": ["personal_identifier_candidate"],
                "quality_flags": [],
                "roles": [],
                "confidence": "medium",
                "evidence_hash": "8" * 64,
                "auto_usable": False,
            },
        ],
    )
    _write_jsonl(
        candidates,
        [
            {
                "field_id": "field:a",
                "dataset_id": "aaaa-0001",
                "candidate_id": "candidate:a",
                "candidate_type": "field_role",
                "canonical_value": "measure_candidate",
                "confidence": 0.8,
                "evidence_count": 1,
                "evidence_hash": "9" * 64,
                "trust_class": "machine_candidate",
            }
        ],
    )
    _write_jsonl(
        joins,
        [
            {
                "join_id": "join:a",
                "left_dataset_id": "aaaa-0001",
                "left_field_id": "field:a",
                "right_reference": "generic_identifier",
                "join_kind": "reference_match",
                "tested_count": 1,
                "matched_count": 1,
                "observed_match_ratio": 1.0,
                "confidence": 0.8,
                "evidence_hash": "a" * 64,
            }
        ],
    )
    _write_jsonl(issues, [])
    _evidence_catalog(evidence_db)
    _ontology(ontology_db)

    manifest = module.build_resolution_bundle(
        baseline_path=baseline,
        live_catalog_path=live,
        live_refresh_path=refresh,
        metadata_snapshot_path=metadata_snapshot,
        count_receipts_path=count_receipts,
        normalized_datasets_path=normalized,
        normalized_fields_path=fields,
        semantic_candidates_path=candidates,
        joins_path=joins,
        normalization_issues_path=issues,
        evidence_catalog_path=evidence_db,
        ontology_path=ontology_db,
        output_dir=output,
        observed_at="2026-08-30T00:00:00Z",
        live_reported_total=2,
    )

    assert manifest["status"] == "pass"
    assert manifest["counts"]["socrata_current"] == 2
    assert manifest["counts"]["socrata_added"] == 1
    assert manifest["counts"]["socrata_withdrawn"] == 1
    assert manifest["counts"]["current_resolution_gaps"] == 0
    assert manifest["counts"]["current_source_metadata_records"] == 2
    assert manifest["counts"]["current_source_metadata_gaps"] == 0
    assert manifest["counts"]["current_exact_count_records"] == 2
    assert manifest["counts"]["current_exact_count_gaps"] == 0
    assert manifest["counts"]["broad_assets_captured"] == 3
    assert manifest["counts"]["broad_assets_current_union"] == 3
    assert manifest["counts"]["broad_assets_historical_union"] == 4
    assert manifest["counts"]["cross_source_column_dispositions"] == 3
    assert manifest["counts"]["cross_source_column_disposition_gaps"] == 0
    assert manifest["counts"]["cross_source_asset_families"] == 2
    assert manifest["counts"]["cross_source_family_coverage_records"] == 2
    assert manifest["counts"]["cross_source_family_coverage_gaps"] == 0
    assert manifest["counts"]["metadata_claim_disposition_gaps"] == 0
    assert manifest["counts"]["metadata_key_disposition_gaps"] == 0
    assert manifest["counts"]["legacy_ontology_policy_conflicts"] == 1
    assert manifest["counts"]["unresolved_ontology_policy_conflicts"] == 0
    assert manifest["counts"]["legacy_dataset_id_contract_mismatches"] == 2
    assert manifest["counts"]["canonicalized_dataset_records"] == 2
    assert manifest["counts"]["canonicalized_field_records"] == 2
    assert manifest["counts"]["canonicalization_reference_gaps"] == 0

    datasets = _read_jsonl(output / "socrata-dataset-resolution.jsonl.gz")
    by_id = {row["dataset_id"]: row for row in datasets}
    assert by_id["datos_gov_co:aaaa-0001"]["metadata_status"] == "current_source_snapshot"
    assert by_id["datos_gov_co:bbbb-0002"]["inventory_state"] == "withdrawn"
    assert by_id["datos_gov_co:cccc-0003"]["metadata_status"] == "current_source_snapshot"
    assert by_id["datos_gov_co:aaaa-0001"]["row_count"] == 1
    assert by_id["datos_gov_co:cccc-0003"]["count_resolution"] == ("exact_count_observed")
    assert by_id["datos_gov_co:bbbb-0002"]["count_resolution"] == ("not_applicable_withdrawn")
    assert all(row["resolution_status"] == "resolved" for row in datasets)

    field_rows = _read_jsonl(output / "field-ontology-dispositions.jsonl.gz")
    current_fields = [row for row in field_rows if row["current"]]
    assert {row["dataset_id"] for row in current_fields} == {
        "datos_gov_co:aaaa-0001",
        "datos_gov_co:cccc-0003",
    }
    assert (
        next(row for row in field_rows if row["legacy_field_id"] == "field:b")[
            "semantic_disposition"
        ]
        == "privacy_review"
    )
    assert all(row["auto_usable"] is False for row in field_rows)

    assets = _read_jsonl(output / "cross-source-asset-resolution.jsonl.gz")
    assert len(assets) == 4
    assert all(row["metadata_receipt"] == "evidence_receipt_present" for row in assets)
    assert all(row["ontology_disposition"] for row in assets)
    dispositions = dict(
        pl.read_parquet(output / "cross-source-field-ontology.parquet")
        .group_by("semantic_disposition")
        .len()
        .iter_rows()
    )
    assert dispositions == {"catalog_only": 1, "insufficient_evidence": 1, "privacy_review": 1}
    families = _read_jsonl(output / "cross-source-family-coverage.jsonl.gz")
    assert {row["family_label"] for row in families} == {
        "datos_gov_co_socrata",
        "dane_anda",
    }
    assert all(
        row["family_disposition"] == "observed_in_evidence_catalog"
        and row["live_reachability"] == "not_asserted"
        and row["review_required"] is True
        and row["auto_usable"] is False
        for row in families
    )
    corrections = _read_jsonl(output / "ontology-policy-corrections.jsonl.gz")
    assert corrections == [
        {
            "authoritative_auto_usable": False,
            "authoritative_review_required": True,
            "contract_version": "registry-resolution/1.1.0",
            "correction_code": "SOURCE_OBSERVATION_REQUIRES_REVIEW",
            "dataset_id": "datos_gov_co:aaaa-0001",
            "layer": "catalog",
            "legacy_auto_usable": True,
            "legacy_state": "ok",
            "legacy_trust_class": "source_observation",
            "object_id": "dataset:socrata:aaaa-0001",
            "object_type": "Dataset",
            "resolution_ledger_covered": True,
            "source_dataset_id": "aaaa-0001",
        }
    ]

    canonical_datasets = _read_jsonl(output / "canonical-normalized-datasets.jsonl.gz")
    assert {row["dataset_id"] for row in canonical_datasets} == {
        "datos_gov_co:aaaa-0001",
        "datos_gov_co:bbbb-0002",
    }
    assert {row["source_dataset_id"] for row in canonical_datasets} == {
        "aaaa-0001",
        "bbbb-0002",
    }
    canonical_fields = _read_jsonl(output / "canonical-normalized-fields.jsonl.gz")
    assert {row["field_id"] for row in canonical_fields} == {
        f"field:datos_gov_co:aaaa-0001:{'5' * 64}",
        f"field:datos_gov_co:bbbb-0002:{'7' * 64}",
    }
    canonical_candidates = _read_jsonl(output / "canonical-normalized-semantic-candidates.jsonl.gz")
    assert canonical_candidates[0]["dataset_id"] == "datos_gov_co:aaaa-0001"
    assert canonical_candidates[0]["field_id"] == f"field:datos_gov_co:aaaa-0001:{'5' * 64}"
    assert canonical_candidates[0]["semantic_disposition"] == "semantic_review"
    assert canonical_candidates[0]["review_required"] is True
    assert canonical_candidates[0]["auto_usable"] is False
    assert canonical_candidates[0]["candidate_id"].startswith("candidate:")
    assert (
        canonical_candidates[0]["canonical_candidate_id"] == canonical_candidates[0]["candidate_id"]
    )
    assert len({row["candidate_id"] for row in canonical_candidates}) == len(canonical_candidates)
    canonical_joins = _read_jsonl(output / "canonical-normalized-joins.jsonl.gz")
    assert len(canonical_joins) == 1
    assert canonical_joins[0]["reviewed"] is False
    assert canonical_joins[0]["join_disposition"] == "review_required"
    assert canonical_joins[0]["right_reference"] == {
        "reference_id": "ref:generic:identifier",
        "reference_kind": "generic_identifier",
    }
    assert canonical_joins[0]["canonical_join_id"] == canonical_joins[0]["join_id"]
