#!/usr/bin/env python3
"""Build the API-safe 8,390-dataset Socrata metadata/count catalog.

The accepted snapshot preserves the full source response for audit purposes.
This release projection removes account/contact fields and value-bearing Socrata
``cachedContents`` samples while retaining catalog metadata, schema descriptions,
exact row counts, revision evidence, source omissions, and materialization status.
No dataset rows are copied.
"""

from __future__ import annotations

import argparse
import gzip
import hashlib
import io
import json
import re
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

from cpdi_contracts import canonical_json_dumps, canonical_json_hash

CONTRACT_VERSION = "socrata-public-metadata-catalog/1.0.0"
# Retain the deployed source identity so the former 213-item subset is upgraded
# in place instead of becoming a second, duplicate source in existing catalogs.
SOURCE_SYSTEM_ID = "source-socrata-materialized"
_SOCRATA_ID = re.compile(r"^[a-z0-9]{4}-[a-z0-9]{4}$")
_SENSITIVE_KEY_PARTS = frozenset(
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
_CACHED_SUMMARY_KEYS = frozenset({"cardinality", "count", "non_null", "null"})
_EMAIL = re.compile(r"(?i)\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b")


def canonical_json_bytes(value: object) -> bytes:
    return canonical_json_dumps(value).encode("utf-8")


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def read_jsonl_gz(path: Path) -> Iterable[dict[str, Any]]:
    with gzip.open(path, "rt", encoding="utf-8") as handle:
        for ordinal, line in enumerate(handle, start=1):
            try:
                value = json.loads(line)
            except json.JSONDecodeError as error:
                raise ValueError(f"JSONL_PARSE_ERROR:{path.name}:{ordinal}") from error
            if not isinstance(value, dict):
                raise ValueError(f"JSONL_RECORD_NOT_OBJECT:{path.name}:{ordinal}")
            yield value


def _normalized_key(value: object) -> str:
    return re.sub(r"[^a-z0-9]+", "", str(value).casefold())


def _is_sensitive_key(value: object) -> bool:
    normalized = _normalized_key(value)
    return any(part in normalized for part in _SENSITIVE_KEY_PARTS)


def sanitize_public_metadata(value: object, *, parent_key: str = "", depth: int = 0) -> object:
    """Remove account/contact and sampled-value metadata while preserving structure."""

    if depth > 20:
        raise ValueError("SOCRATA_PUBLIC_METADATA_DEPTH_EXCEEDED")
    if value is None or isinstance(value, (bool, int, float)):
        return value
    if isinstance(value, str):
        redacted = _EMAIL.sub("[redacted-email]", value)
        if len(redacted) > 1_000_000:
            raise ValueError("SOCRATA_PUBLIC_METADATA_STRING_TOO_LARGE")
        return redacted
    if isinstance(value, Mapping):
        if len(value) > 10_000:
            raise ValueError("SOCRATA_PUBLIC_METADATA_KEYS_EXCEEDED")
        if _normalized_key(parent_key) == "cachedcontents":
            return {
                str(key): sanitize_public_metadata(item, parent_key=str(key), depth=depth + 1)
                for key, item in sorted(value.items(), key=lambda pair: str(pair[0]))
                if str(key) in _CACHED_SUMMARY_KEYS
            }
        sanitized: dict[str, object] = {}
        for key, item in sorted(value.items(), key=lambda pair: str(pair[0])):
            key_text = str(key)
            if len(key_text) > 1_024:
                raise ValueError("SOCRATA_PUBLIC_METADATA_KEY_TOO_LARGE")
            if _is_sensitive_key(key_text):
                continue
            if key_text in sanitized:
                raise ValueError("SOCRATA_PUBLIC_METADATA_KEY_COLLISION")
            sanitized[key_text] = sanitize_public_metadata(
                item, parent_key=key_text, depth=depth + 1
            )
        return sanitized
    if isinstance(value, list):
        if len(value) > 100_000:
            raise ValueError("SOCRATA_PUBLIC_METADATA_ITEMS_EXCEEDED")
        return [
            sanitize_public_metadata(item, parent_key=parent_key, depth=depth + 1) for item in value
        ]
    redacted = _EMAIL.sub("[redacted-email]", str(value))
    if len(redacted) > 1_000_000:
        raise ValueError("SOCRATA_PUBLIC_METADATA_STRING_TOO_LARGE")
    return redacted


def _materialized_by_id(path: Path) -> tuple[str, dict[str, dict[str, Any]]]:
    document = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(document, Mapping) or not isinstance(document.get("datasets"), list):
        raise ValueError("MATERIALIZED_REGISTRY_INVALID")
    registry_hash = str(document.get("registry_sha256") or "")
    if not re.fullmatch(r"[0-9a-f]{64}", registry_hash):
        raise ValueError("MATERIALIZED_REGISTRY_HASH_INVALID")
    by_id: dict[str, dict[str, Any]] = {}
    for raw in document["datasets"]:
        if not isinstance(raw, dict) or not isinstance(raw.get("dataset_id"), str):
            raise ValueError("MATERIALIZED_REGISTRY_DATASET_INVALID")
        dataset_id = raw["dataset_id"].casefold()
        if dataset_id in by_id:
            raise ValueError(f"MATERIALIZED_REGISTRY_DUPLICATE:{dataset_id}")
        by_id[dataset_id] = raw
    return registry_hash, by_id


def _source_descriptor() -> dict[str, object]:
    return {
        "contract_version": "1.0",
        "source_system_id": SOURCE_SYSTEM_ID,
        "code": "socrata_materialized",
        "display_name": "Datos Abiertos Colombia public catalog and exact counts",
        "source_kind": "socrata",
        "base_urls": ["https://www.datos.gov.co/"],
        "authoritative_scope": (
            "Current public Socrata dataset metadata, schemas and exact row-count evidence; "
            "dataset rows remain on demand"
        ),
        "default_access_class": "PUBLIC_METADATA",
        "connector_version": "1.0.0",
        "supported_resource_kinds": ["dataset"],
    }


def project_snapshot_record(
    record: Mapping[str, Any],
    *,
    materialized_registry_sha256: str,
    materialized: Mapping[str, Mapping[str, Any]],
) -> dict[str, object]:
    dataset_id = str(record.get("source_dataset_id") or "").casefold()
    if _SOCRATA_ID.fullmatch(dataset_id) is None:
        raise ValueError(f"SOCRATA_PUBLIC_DATASET_ID_INVALID:{dataset_id}")
    if record.get("current") is not True:
        raise ValueError(f"SOCRATA_PUBLIC_DATASET_NOT_CURRENT:{dataset_id}")
    if (
        record.get("metadata_status") != "current_revision_snapshot"
        or record.get("count_status") != "exact"
    ):
        raise ValueError(f"SOCRATA_PUBLIC_EVIDENCE_NOT_EXACT:{dataset_id}")
    row_count = record.get("row_count")
    if not isinstance(row_count, int) or row_count < 0:
        raise ValueError(f"SOCRATA_PUBLIC_COUNT_INVALID:{dataset_id}")
    if record.get("sample_rows_included") is not False:
        raise ValueError(f"SOCRATA_PUBLIC_SAMPLE_ROWS_PRESENT:{dataset_id}")
    catalog = record.get("catalog")
    metadata = record.get("metadata")
    if not isinstance(catalog, Mapping) or not isinstance(metadata, Mapping):
        raise ValueError(f"SOCRATA_PUBLIC_METADATA_INVALID:{dataset_id}")
    resource = catalog.get("resource")
    resource = resource if isinstance(resource, Mapping) else {}
    title = resource.get("name") or metadata.get("name")
    source_url = str(record.get("source_url") or f"https://www.datos.gov.co/d/{dataset_id}")
    materialized_item = materialized.get(dataset_id)
    materialization: dict[str, object] = {
        "available": materialized_item is not None,
        "registry_sha256": materialized_registry_sha256,
    }
    if materialized_item is not None:
        materialization.update(
            {
                "selection_rank": materialized_item.get("selection_rank"),
                "snapshot_manifest_sha256": materialized_item.get("snapshot_manifest_sha256"),
                "parquet_bytes": materialized_item.get("parquet_bytes"),
                "target_use_cases": materialized_item.get("target_use_cases"),
            }
        )
    source_metadata = {
        "trust_status": "source_metadata_untrusted",
        "literal": {
            "catalog": sanitize_public_metadata(catalog, parent_key="catalog"),
            "socrata_view": sanitize_public_metadata(metadata, parent_key="socrata_view"),
        },
        "exact_count": row_count,
        "countability": "countable",
        "countability_reason": "current_socrata_dataset_resource",
        "count_status": record.get("count_status"),
        "count_observed_at": record.get("count_observed_at"),
        "count_response_sha256": record.get("count_response_sha256"),
        "count_evidence_source": record.get("count_evidence_source"),
        "count_revision_disposition": record.get("count_revision_disposition"),
        "metadata_status": record.get("metadata_status"),
        "metadata_observed_at": record.get("metadata_observed_at"),
        "metadata_response_sha256": record.get("metadata_response_sha256"),
        "metadata_evidence_source": record.get("metadata_evidence_source"),
        "metadata_completeness": record.get("metadata_completeness"),
        "metadata_missing_source_claims": record.get("metadata_missing_source_claims"),
        "catalog_data_updated_at": record.get("catalog_data_updated_at"),
        "catalog_metadata_updated_at": record.get("catalog_metadata_updated_at"),
        "catalog_observed_at": record.get("catalog_observed_at"),
        "materialized_snapshot": materialization,
        "review_required": True,
        "auto_queryable": False,
        "raw_rows_retained": False,
        "raw_pii_retained": False,
        "value_profiles_retained": False,
    }
    fingerprint = canonical_json_hash(
        {
            "dataset_id": dataset_id,
            "metadata_response_sha256": record.get("metadata_response_sha256"),
            "count_response_sha256": record.get("count_response_sha256"),
            "row_count": row_count,
        }
    )
    return {
        "source_system_id": SOURCE_SYSTEM_ID,
        "external_id": dataset_id,
        "canonical_url": source_url,
        "resource_kind": "dataset",
        "title_untrusted": str(title)[:2_000] if title is not None else None,
        "access_class": "PUBLIC_METADATA",
        "source_metadata": source_metadata,
        "fingerprint_sha256": fingerprint,
        "review_required": True,
        "auto_queryable": False,
        "materialization_tier": 0,
    }


def build_catalog(
    *,
    snapshot_path: Path,
    snapshot_manifest_path: Path,
    materialized_registry_path: Path,
    output_path: Path,
    output_manifest_path: Path,
) -> dict[str, object]:
    snapshot_manifest = json.loads(snapshot_manifest_path.read_text(encoding="utf-8"))
    expected = snapshot_manifest["counts"]
    if (
        expected.get("current_datasets") != 8_390
        or expected.get("current_metadata_gaps") != 0
        or expected.get("exact_count_gaps") != 0
    ):
        raise ValueError("SOCRATA_ACCEPTED_SNAPSHOT_COUNTS_INVALID")
    expected_snapshot_hash = (
        snapshot_manifest.get("outputs", {})
        .get("socrata-metadata-and-counts.jsonl.gz", {})
        .get("sha256")
    )
    if expected_snapshot_hash != sha256_file(snapshot_path):
        raise ValueError("SOCRATA_ACCEPTED_SNAPSHOT_HASH_MISMATCH")
    if snapshot_manifest.get("policies", {}).get("sample_rows_included") is not False:
        raise ValueError("SOCRATA_ACCEPTED_SNAPSHOT_SAMPLE_POLICY_INVALID")
    materialized_hash, materialized = _materialized_by_id(materialized_registry_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    record_count = 0
    exact_count_sum = 0
    materialized_count = 0
    previous_id: str | None = None
    with output_path.open("wb") as raw:
        with gzip.GzipFile(filename="", mode="wb", fileobj=raw, mtime=0) as compressed:
            with io.TextIOWrapper(compressed, encoding="utf-8", newline="\n") as text:
                for record in read_jsonl_gz(snapshot_path):
                    projected = project_snapshot_record(
                        record,
                        materialized_registry_sha256=materialized_hash,
                        materialized=materialized,
                    )
                    dataset_id = str(projected["external_id"])
                    if previous_id is not None and dataset_id <= previous_id:
                        raise ValueError("SOCRATA_PUBLIC_CATALOG_ORDER_INVALID")
                    previous_id = dataset_id
                    text.write(canonical_json_dumps(projected))
                    text.write("\n")
                    record_count += 1
                    source_metadata = projected["source_metadata"]
                    if not isinstance(source_metadata, Mapping):
                        raise ValueError("SOCRATA_PUBLIC_SOURCE_METADATA_INVALID")
                    exact_count_sum += int(source_metadata["exact_count"])
                    materialized_snapshot = source_metadata["materialized_snapshot"]
                    if not isinstance(materialized_snapshot, Mapping):
                        raise ValueError("SOCRATA_PUBLIC_MATERIALIZATION_INVALID")
                    materialized_count += int(materialized_snapshot["available"] is True)
    if record_count != 8_390 or materialized_count != len(materialized):
        raise ValueError("SOCRATA_PUBLIC_CATALOG_RECONCILIATION_FAILED")
    output_sha256 = sha256_file(output_path)
    core = {
        "contract_version": CONTRACT_VERSION,
        "source": _source_descriptor(),
        "assets": {
            "path": output_path.name,
            "records": record_count,
            "sha256": output_sha256,
        },
        "evidence": {
            "snapshot_sha256": sha256_file(snapshot_path),
            "snapshot_manifest_sha256": sha256_file(snapshot_manifest_path),
            "materialized_registry_sha256": materialized_hash,
        },
        "counts": {
            "datasets": record_count,
            "exact_counts": record_count,
            "metadata_records": record_count,
            "metadata_gaps": 0,
            "exact_count_gaps": 0,
            "materialized_snapshots": materialized_count,
            "exact_row_count_sum": exact_count_sum,
        },
        "invariants": {
            "sample_rows_included": False,
            "value_profiles_retained": False,
            "account_contact_fields_retained": False,
            "metadata_bounds_fail_closed": True,
            "all_review_required": True,
            "all_auto_queryable_false": True,
            "all_materialization_tier_zero": True,
        },
    }
    manifest = {**core, "registry_sha256": canonical_json_hash(core)}
    output_manifest_path.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    return manifest


def _parser() -> argparse.ArgumentParser:
    root = Path(__file__).resolve().parents[2]
    snapshot_root = root / "artifacts" / "registry-snapshot-20260831"
    release_data = root / "releases" / "native_stack_r1" / "data"
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--snapshot",
        type=Path,
        default=snapshot_root / "socrata-metadata-and-counts.jsonl.gz",
    )
    parser.add_argument("--snapshot-manifest", type=Path, default=snapshot_root / "manifest.json")
    parser.add_argument(
        "--materialized-registry",
        type=Path,
        default=release_data / "materialized-socrata-registry.json",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=release_data / "socrata-public-metadata-registry.jsonl.gz",
    )
    parser.add_argument(
        "--output-manifest",
        type=Path,
        default=release_data / "socrata-public-metadata-manifest.json",
    )
    return parser


def main() -> None:
    args = _parser().parse_args()
    manifest = build_catalog(
        snapshot_path=args.snapshot.resolve(),
        snapshot_manifest_path=args.snapshot_manifest.resolve(),
        materialized_registry_path=args.materialized_registry.resolve(),
        output_path=args.output.resolve(),
        output_manifest_path=args.output_manifest.resolve(),
    )
    print(json.dumps(manifest["counts"], sort_keys=True))


if __name__ == "__main__":
    main()
