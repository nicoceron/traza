"""Retained-table manifests and refresh records are signed and fully accounted."""

from __future__ import annotations

import copy
from datetime import UTC, datetime, timedelta

import pytest
from pydantic import ValidationError

from cpdi_contracts.retained_tables import (
    RetainedTableManifest,
    TableRefreshRecord,
    TableRevisionRef,
)

NOW = datetime(2026, 10, 3, 9, 30, tzinfo=UTC)
DIGEST = "c" * 64


def body() -> dict:
    return {
        "table_id": "secop.bids",
        "revision_id": "20261003T093000Z-0123456789ab",
        "definition_sha256": DIGEST,
        "normalisers_sha256": DIGEST,
        "definition": {"table_id": "secop.bids"},
        "source": {
            "kind": "socrata",
            "dataset_id": "hgi6-6wh3",
            "host": "www.datos.gov.co",
            "title": "Proponentes por Proceso SECOP II",
            "publisher": "ANCP - Colombia Compra Eficiente",
            "licence": "CC-BY-SA-4.0",
            "licence_id": "CC_40_BY_SA",
            "landing_page": "https://www.datos.gov.co/d/hgi6-6wh3",
            "rows_updated_at": 1791008886,
            "view_last_modified": 1779126760,
            "truth_last_modified": "Sat, 03 Oct 2026 06:28:04 GMT",
            "schema_sha256": DIGEST,
            "unclassified_fields": [],
        },
        "acquisition": {
            "mode": "full",
            "scope": None,
            "updated_since": None,
            "pages": 3,
            "rows_fetched": 10,
            "page_receipts_sha256": DIGEST,
            "high_water_mark": NOW - timedelta(hours=3),
            "last_full_at": NOW - timedelta(minutes=9),
            "retrieved_from": NOW - timedelta(minutes=9),
            "retrieved_to": NOW - timedelta(minutes=2),
            "attempts": 1,
        },
        "windows": [
            {"window_id": "2025", "source_rows": 6, "rows": 6, "sha256": DIGEST},
            {"window_id": "null", "source_rows": 4, "rows": 4, "sha256": DIGEST},
        ],
        "references": {"divipola": {"version": "x"}},
        "quality": {
            "source_rows": 10,
            "raw_rows": 10,
            "rows": 8,
            "superseded": 1,
            "rejected": 1,
            "rejected_by_column": {"process_id": 1},
            "missing": {"published_on": 4},
            "invalid": {},
            "nit_forms": {"bidder_nit": {"nit": 9, "other_id": 1}},
            "divipola_unmatched": {},
        },
        "changes": {"previous_revision_id": None, "added": 8, "changed": 0, "removed": 0},
        "serving": {"tables": {"bids": 8}, "full_text": False},
        "files": {
            "raw.parquet": {"bytes": 10, "sha256": DIGEST, "rows": 10},
            "rows.parquet": {"bytes": 10, "sha256": DIGEST, "rows": 8},
            "serving.duckdb": {"bytes": 10, "sha256": DIGEST, "rows": None},
            "changes.parquet": {"bytes": 10, "sha256": DIGEST, "rows": None},
        },
        "built_at": NOW,
    }


def test_signed_manifest_round_trips_and_detects_any_edit():
    manifest = RetainedTableManifest.sign(body())
    assert RetainedTableManifest.model_validate_json(manifest.model_dump_json()) == manifest
    edited = manifest.model_dump(mode="json")
    edited["quality"]["missing"]["published_on"] = 3
    with pytest.raises(ValidationError, match="TABLE_MANIFEST_HASH_MISMATCH"):
        RetainedTableManifest.model_validate(edited)


@pytest.mark.parametrize(
    ("path", "value", "error"),
    [
        (("quality", "raw_rows"), 9, "TABLE_QUALITY_SOURCE_MISMATCH"),
        (("quality", "superseded"), 0, "TABLE_QUALITY_UNACCOUNTED_ROWS"),
        (("windows", 0, "rows"), 5, "TABLE_WINDOW_UNRECONCILED"),
        (("files", "rows.parquet", "rows"), 7, "TABLE_MANIFEST_ROWS_MISMATCH"),
        (("acquisition", "mode"), "incremental", "TABLE_ACQUISITION_MODE_INVALID"),
        (("changes", "previous_revision_id"), "20261003T093000Z-0123456789ab", "CHANGES_INVALID"),
    ],
)
def test_unaccounted_or_inconsistent_manifests_are_rejected(path, value, error):
    payload = copy.deepcopy(body())
    target = payload
    for key in path[:-1]:
        target = target[key]
    target[path[-1]] = value
    with pytest.raises(ValidationError, match=error):
        RetainedTableManifest.sign(payload)


def test_windows_must_add_up_to_the_source_count():
    payload = body()
    payload["windows"] = payload["windows"][:1]
    with pytest.raises(ValidationError, match="TABLE_MANIFEST_WINDOWS_UNRECONCILED"):
        RetainedTableManifest.sign(payload)


def test_refresh_records_bind_the_table_the_chain_and_failure_codes():
    admitted = TableRefreshRecord.sign(
        run_id="tables-secop.bids-0123456789ab",
        table_id="secop.bids",
        definition_sha256=DIGEST,
        started_at=NOW,
        recorded_at=NOW,
        phase="admitted",
        prior=None,
        candidate=None,
        previous_sha256=None,
        code=None,
    )
    body = admitted.model_dump(mode="json", exclude={"sha256"})
    failed = TableRefreshRecord.sign(
        **{**body, "phase": "failed", "previous_sha256": admitted.sha256, "code": "TABLE_X"}
    )
    assert failed.code == "TABLE_X"
    with pytest.raises(ValidationError, match="TABLE_REFRESH_FAILURE_CODE_REQUIRED"):
        TableRefreshRecord.sign(**{**body, "phase": "failed", "previous_sha256": admitted.sha256})
    with pytest.raises(ValidationError, match="TABLE_REFRESH_RUN_BINDING"):
        TableRefreshRecord.sign(**{**body, "run_id": "tables-secop.plans-0123456789ab"})
    with pytest.raises(ValidationError, match="TABLE_REFRESH_CANDIDATE_REQUIRED"):
        TableRefreshRecord.sign(
            **{**body, "phase": "published", "previous_sha256": admitted.sha256}
        )
    reference = TableRevisionRef(
        table_id="secop.plans", revision_id="20261003T093000Z-0123456789ab", manifest_sha256=DIGEST
    )
    with pytest.raises(ValidationError, match="TABLE_REFRESH_TABLE_BINDING"):
        TableRefreshRecord.sign(**{**body, "prior": reference.model_dump(mode="json")})
