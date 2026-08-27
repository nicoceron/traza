from __future__ import annotations

import csv
import hashlib
import json
import sqlite3
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq
import pytest
from releases.native_stack_r1.corpus_registry import (
    CorpusVerificationError,
    MaterializedSocrataCorpus,
    install_duckdb_views,
    verify_registry,
)

from cpdi_lakehouse import inspect_external_parquet_dataset

ROOT = Path(__file__).resolve().parents[2]
RELEASE_REGISTRY = (
    ROOT / "releases" / "native_stack_r1" / "data" / "materialized-socrata-registry.json"
)


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _fixture(tmp_path: Path) -> tuple[Path, Path, Path]:
    corpus = tmp_path / "corpus"
    snapshot = corpus / "datasets" / "abcd-1234" / "snapshot-7"
    snapshot.mkdir(parents=True)
    parquet = snapshot / "part-000000.parquet"
    table = pa.table({"codigo_departamento": ["05", "11"], "correo": ["a", "b"]})
    pq.write_table(table, parquet)
    manifest = {
        "dataset_id": "abcd-1234",
        "selection_rank": 1,
        "status": "complete",
        "expected_rows": 2,
        "actual_rows": 2,
        "raw_api_pages_retained": False,
    }
    (snapshot / "snapshot-manifest.json").write_text(json.dumps(manifest))
    report = {
        "generated_at": "2026-08-27T00:00:00Z",
        "status": "pass",
        "selected_datasets": 1,
        "complete_datasets": 1,
        "materialized_rows": 2,
        "parquet_parts": 1,
        "parquet_bytes": parquet.stat().st_size,
    }
    (corpus / "validation-report.json").write_text(json.dumps(report))

    checkpoint = corpus / "materialization-checkpoint.sqlite"
    connection = sqlite3.connect(checkpoint)
    connection.executescript(
        """
        CREATE TABLE datasets(
            dataset_id TEXT PRIMARY KEY, selection_rank INTEGER, status TEXT,
            expected_rows INTEGER, actual_rows INTEGER, page_rows INTEGER,
            completed_pages INTEGER, parquet_bytes INTEGER,
            source_rows_updated_at_before TEXT, source_rows_updated_at_after TEXT,
            snapshot_dir TEXT, started_at TEXT, finished_at TEXT, error TEXT
        );
        CREATE TABLE pages(
            dataset_id TEXT, page_index INTEGER, offset_rows INTEGER, row_count INTEGER,
            response_bytes INTEGER, response_sha256 TEXT, parquet_path TEXT,
            parquet_bytes INTEGER, parquet_sha256 TEXT, retrieved_at TEXT,
            receipt_json TEXT, PRIMARY KEY(dataset_id, page_index)
        );
        """
    )
    stored_snapshot = "outputs/corpus/datasets/abcd-1234/snapshot-7"
    connection.execute(
        "INSERT INTO datasets VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            "abcd-1234",
            1,
            "complete",
            2,
            2,
            50_000,
            1,
            parquet.stat().st_size,
            "7",
            "7",
            stored_snapshot,
            "2026-08-27T00:00:00Z",
            "2026-08-27T00:00:01Z",
            None,
        ),
    )
    connection.execute(
        "INSERT INTO pages VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            "abcd-1234",
            0,
            0,
            2,
            100,
            "1" * 64,
            f"{stored_snapshot}/part-000000.parquet",
            parquet.stat().st_size,
            _sha256(parquet),
            "2026-08-27T00:00:00Z",
            "{}",
        ),
    )
    connection.commit()
    connection.close()

    selection = tmp_path / "selected.csv"
    fields = [
        "catalog_ordinal",
        "dataset_id",
        "title_untrusted",
        "publisher_untrusted",
        "category_untrusted",
        "license_untrusted",
        "privacy_level",
        "live_row_count",
        "observed_field_count",
        "observed_capabilities_json",
        "target_use_cases_json",
        "value_score",
        "score_reasons_json",
        "gate_reasons_json",
        "selected",
        "selection_rank",
        "selection_reason",
        "duplicate_representative_dataset_id",
    ]
    with selection.open("w", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader()
        writer.writerow(
            {
                "catalog_ordinal": 1,
                "dataset_id": "abcd-1234",
                "title_untrusted": "Untrusted title",
                "publisher_untrusted": "Untrusted publisher",
                "category_untrusted": "Untrusted category",
                "license_untrusted": "Untrusted license",
                "privacy_level": "none_observed",
                "live_row_count": 2,
                "observed_field_count": 2,
                "observed_capabilities_json": '["territorial_analysis"]',
                "target_use_cases_json": '["regional_investment_demand"]',
                "value_score": 80,
                "score_reasons_json": '["live evidence"]',
                "gate_reasons_json": "[]",
                "selected": "True",
                "selection_rank": 1,
                "selection_reason": "evidence-backed fixture",
                "duplicate_representative_dataset_id": "",
            }
        )
    return corpus, selection, checkpoint


def test_checked_in_registry_covers_every_materialized_snapshot_without_public_exposure() -> None:
    document = json.loads(RELEASE_REGISTRY.read_text())
    verify_registry(document)
    assert document["dataset_count"] == 213
    assert document["row_count"] == 32_305_529
    assert document["parquet_part_count"] == 918
    assert len({item["dataset_id"] for item in document["datasets"]}) == 213
    assert all(item["review_required"] for item in document["datasets"])
    assert not any(item["auto_queryable"] for item in document["datasets"])
    assert not any(item["public_api_exposed"] for item in document["datasets"])


def test_fixture_is_hash_verified_and_labels_remain_untrusted(tmp_path: Path) -> None:
    corpus, selection, _checkpoint = _fixture(tmp_path)
    verified = MaterializedSocrataCorpus(corpus, selection).verify()
    dataset = verified.datasets[0]
    assert dataset["title_untrusted"] == "Untrusted title"
    assert dataset["rows"] == 2
    assert dataset["sensitivity_signal_present"]
    assert dataset["sensitivity_field_name_signals"] == ["correo"]
    assert dataset["promotion_state"] == "external_bronze_only"


def test_fixture_hash_tampering_is_rejected(tmp_path: Path) -> None:
    corpus, selection, checkpoint = _fixture(tmp_path)
    connection = sqlite3.connect(checkpoint)
    connection.execute("UPDATE pages SET parquet_sha256 = ?", ("0" * 64,))
    connection.commit()
    connection.close()
    with pytest.raises(CorpusVerificationError, match="PART_HASH_MISMATCH"):
        MaterializedSocrataCorpus(corpus, selection).verify()


def test_checkpoint_path_traversal_is_rejected(tmp_path: Path) -> None:
    corpus, selection, checkpoint = _fixture(tmp_path)
    escape = tmp_path / "escape"
    escape.mkdir()
    connection = sqlite3.connect(checkpoint)
    connection.execute(
        "UPDATE datasets SET snapshot_dir = ?",
        ("outputs/corpus/../escape",),
    )
    connection.commit()
    connection.close()
    with pytest.raises(CorpusVerificationError, match="CORPUS_PATH_TRAVERSAL"):
        MaterializedSocrataCorpus(corpus, selection).verify()


def test_duckdb_install_is_external_bronze_and_queries_verified_parts(tmp_path: Path) -> None:
    corpus, selection, _checkpoint = _fixture(tmp_path)
    verified = MaterializedSocrataCorpus(corpus, selection).verify()
    database = tmp_path / "external.duckdb"
    receipt = install_duckdb_views(verified.document, corpus, database)
    assert receipt["dataset_count"] == 1
    inspection = inspect_external_parquet_dataset(database, "abcd-1234")
    assert inspection.row_count == 2
    assert inspection.auto_queryable is False
    assert inspection.review_required is True
