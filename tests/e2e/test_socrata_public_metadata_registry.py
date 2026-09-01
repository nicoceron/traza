from __future__ import annotations

import gzip
import hashlib
import json
import re
from pathlib import Path
from typing import Any

import pytest
from releases.native_stack_r1.socrata_public_catalog import sanitize_public_metadata

from cpdi_contracts import canonical_json_hash

ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT / "releases/native_stack_r1/data"
MANIFEST = DATA / "socrata-public-metadata-manifest.json"
EMAIL = re.compile(r"(?i)\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b")
SENSITIVE_KEY_PARTS = frozenset(
    {
        "approval",
        "contact",
        "contacto",
        "correo",
        "createdby",
        "creator",
        "email",
        "mail",
        "owner",
        "phone",
        "profileimage",
        "reviewer",
        "screenname",
        "submitter",
        "telephone",
        "telefono",
        "updatedby",
        "user",
    }
)


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _normalized_key(value: object) -> str:
    return re.sub(r"[^a-z0-9]+", "", str(value).casefold())


def _assert_safe_literal(value: Any, *, parent_key: str = "") -> None:
    if isinstance(value, dict):
        for key, item in value.items():
            normalized = _normalized_key(key)
            assert not any(part in normalized for part in SENSITIVE_KEY_PARTS)
            if parent_key == "cachedcontents":
                assert normalized in {"cardinality", "count", "nonnull", "null"}
            _assert_safe_literal(item, parent_key=normalized)
    elif isinstance(value, list):
        for item in value:
            _assert_safe_literal(item, parent_key=parent_key)
    elif isinstance(value, str):
        assert EMAIL.search(value) is None


def test_socrata_public_registry_is_complete_exact_and_safe() -> None:
    manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
    stable_core = {
        key: manifest[key]
        for key in (
            "contract_version",
            "source",
            "assets",
            "evidence",
            "counts",
            "invariants",
        )
    }
    assert canonical_json_hash(stable_core) == manifest["registry_sha256"]
    assert manifest["counts"] == {
        "datasets": 8_390,
        "exact_count_gaps": 0,
        "exact_counts": 8_390,
        "exact_row_count_sum": 3_258_355_766,
        "materialized_snapshots": 213,
        "metadata_gaps": 0,
        "metadata_records": 8_390,
    }
    assert manifest["invariants"] == {
        "account_contact_fields_retained": False,
        "all_auto_queryable_false": True,
        "all_materialization_tier_zero": True,
        "all_review_required": True,
        "metadata_bounds_fail_closed": True,
        "sample_rows_included": False,
        "value_profiles_retained": False,
    }

    registry = (MANIFEST.parent / manifest["assets"]["path"]).resolve(strict=True)
    assert registry.parent == MANIFEST.parent.resolve(strict=True)
    assert _sha256(registry) == manifest["assets"]["sha256"]

    ids: set[str] = set()
    exact_row_count_sum = 0
    materialized = 0
    records = 0
    with gzip.open(registry, "rt", encoding="utf-8") as handle:
        for line in handle:
            item = json.loads(line)
            records += 1
            dataset_id = item["external_id"]
            assert dataset_id not in ids
            ids.add(dataset_id)
            assert item["source_system_id"] == "source-socrata-materialized"
            assert item["materialization_tier"] == 0
            assert item["review_required"] is True
            assert item["auto_queryable"] is False
            assert item["access_class"] == "PUBLIC_METADATA"
            metadata = item["source_metadata"]
            assert metadata["countability"] == "countable"
            assert metadata["count_status"] == "exact"
            assert metadata["raw_rows_retained"] is False
            assert metadata["raw_pii_retained"] is False
            assert metadata["value_profiles_retained"] is False
            exact_row_count_sum += metadata["exact_count"]
            materialized += int(metadata["materialized_snapshot"]["available"])
            _assert_safe_literal(metadata["literal"])
            assert EMAIL.search(line) is None

    assert records == manifest["assets"]["records"] == 8_390
    assert len(ids) == records
    assert exact_row_count_sum == manifest["counts"]["exact_row_count_sum"]
    assert materialized == manifest["counts"]["materialized_snapshots"] == 213


def test_socrata_public_sanitizer_fails_closed_on_oversized_metadata() -> None:
    with pytest.raises(ValueError, match="SOCRATA_PUBLIC_METADATA_STRING_TOO_LARGE"):
        sanitize_public_metadata("x" * 1_000_001)


def test_socrata_public_sanitizer_fails_closed_on_excessive_depth() -> None:
    value: object = "leaf"
    for _ in range(22):
        value = {"nested": value}

    with pytest.raises(ValueError, match="SOCRATA_PUBLIC_METADATA_DEPTH_EXCEEDED"):
        sanitize_public_metadata(value)
