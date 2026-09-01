from __future__ import annotations

import gzip
import hashlib
import json
import re
from collections import Counter
from pathlib import Path
from typing import Any

from cpdi_contracts import canonical_json_hash

ROOT = Path(__file__).resolve().parents[2]
MANIFEST = ROOT / "releases/native_stack_r1/data/external-metadata-manifest.json"
RECOVERY_OVERRIDES = ROOT / "releases/native_stack_r1/data/priority-source-recovery-overrides.json"
SHA256 = re.compile(r"^[0-9a-f]{64}$")
EMAIL = re.compile(r"(?i)\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b")
FORBIDDEN_KEYS = {
    "contact",
    "contactForResource",
    "owner",
    "raw_rows",
    "sample_rows",
    "sample_values",
    "userSavedCount",
    "userinfo",
}


def _walk_keys(value: Any):
    if isinstance(value, dict):
        for key, item in value.items():
            yield key
            yield from _walk_keys(item)
    elif isinstance(value, list):
        for item in value:
            yield from _walk_keys(item)


def _walk_strings(value: Any):
    if isinstance(value, dict):
        for item in value.values():
            yield from _walk_strings(item)
    elif isinstance(value, list):
        for item in value:
            yield from _walk_strings(item)
    elif isinstance(value, str):
        yield value


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def test_external_metadata_registry_is_exact_deduplicated_and_metadata_only() -> None:
    registry = json.loads(MANIFEST.read_text(encoding="utf-8"))
    stable_core = {
        key: registry[key]
        for key in (
            "contract_version",
            "sources",
            "assets",
            "errors",
            "evidence",
            "counts",
            "invariants",
        )
    }
    assert canonical_json_hash(stable_core) == registry["registry_sha256"]
    assert registry["evidence"]["icde_geonetwork_exact_count"] == 10_003
    assert registry["evidence"]["csw_exact_count"] == 10_003
    assert registry["evidence"]["sitemap_exact_count"] == 10_003
    assert registry["evidence"]["icde_geoservice_listing_exact_count"] == 4_340
    assert registry["counts"]["sources"] == 3
    assert registry["counts"]["assets"] == 13_730
    assert registry["counts"]["by_source"] == {
        "icde-geonetwork": 10_003,
        "icde-geoservices": 3_655,
        "priority-public-source-seeds": 72,
    }

    assets_path = (MANIFEST.parent / registry["assets"]["path"]).resolve(strict=True)
    assert assets_path.parent == MANIFEST.parent.resolve(strict=True)
    assert _sha256(assets_path) == registry["assets"]["sha256"]
    assert _sha256(RECOVERY_OVERRIDES) == registry["evidence"]["recovery_overrides_sha256"]

    errors_path = (MANIFEST.parent / registry["errors"]["path"]).resolve(strict=True)
    assert errors_path.parent == MANIFEST.parent.resolve(strict=True)
    assert _sha256(errors_path) == registry["errors"]["sha256"]
    errors = [json.loads(line) for line in errors_path.read_text(encoding="utf-8").splitlines()]
    assert len(errors) == registry["errors"]["records"] == 26
    assert all(item["blocks_catalog_coverage"] is False for item in errors)
    assert FORBIDDEN_KEYS.isdisjoint(_walk_keys(errors))
    assert all(EMAIL.search(value) is None for value in _walk_strings(errors))

    identities: set[tuple[str, str]] = set()
    by_source: Counter[str] = Counter()
    geoservice_occurrences = 0
    geoservice_duplicates = 0
    geoservice_count = 0
    seed_basis: Counter[str] = Counter()
    seed_count = 0
    with gzip.open(assets_path, "rt", encoding="utf-8") as handle:
        for line in handle:
            item = json.loads(line)
            identity = (item["source_system_id"], item["external_id"])
            assert identity not in identities
            identities.add(identity)
            by_source[item["source_system_id"]] += 1
            assert item["materialization_tier"] == 0
            assert item["review_required"] is True
            assert item["auto_queryable"] is False
            assert SHA256.fullmatch(item["fingerprint_sha256"])
            metadata = item["source_metadata"]
            assert metadata["raw_rows_retained"] is False
            assert metadata["raw_pii_retained"] is False
            assert metadata["countability"] == "non_countable"
            assert metadata["exact_count"] is None
            assert FORBIDDEN_KEYS.isdisjoint(_walk_keys(item))
            assert all(not str(key).startswith("_cpdi_") for key in _walk_keys(item))
            assert all(EMAIL.search(value) is None for value in _walk_strings(item))
            assert all("cpdi-truncated" not in value for value in _walk_strings(item))
            if item["source_system_id"] == "icde-geoservices":
                geoservice_count += 1
                geoservice_occurrences += metadata["source_listing_occurrences"]
                geoservice_duplicates += metadata["duplicate_listing_occurrences"]
                assert (
                    len(metadata["source_listing_pages"]) == metadata["source_listing_occurrences"]
                )
            elif item["source_system_id"] == "priority-public-source-seeds":
                seed_count += 1
                assert metadata["dedupe"]["disposition"] == "exact_existing_locator"
                seed_basis[metadata["dedupe"]["match_basis"]] += 1

    assert len(identities) == registry["assets"]["records"] == 13_730
    assert by_source == {
        "icde-geonetwork": 10_003,
        "icde-geoservices": 3_655,
        "priority-public-source-seeds": 72,
    }
    assert geoservice_count == 3_655
    assert geoservice_occurrences == 4_340
    assert geoservice_duplicates == 685
    assert seed_count == 72
    overrides = json.loads(RECOVERY_OVERRIDES.read_text(encoding="utf-8"))["overrides"]
    superseded = sum(bool(item.get("replacement_url")) for item in overrides)
    assert seed_basis == {
        "canonical_url": 72 - superseded,
        "superseded_canonical_url": superseded,
    }
