#!/usr/bin/env python3
"""Offline, metadata-only reconciliation of current and historical Socrata evidence.

Historical field identity is bound only by an exact API fieldName hash witness:
the current canonical SHA-256(fieldName UTF-8) key or a recovered legacy
SHA-256(json.dumps(fieldName, ensure_ascii=False) UTF-8) key.  Labels,
descriptions, candidate meanings, and observed joins are untrusted review
inputs, never approvals.
"""

from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import os
import re
import sqlite3
import tempfile
from collections import Counter
from collections.abc import Iterable, Iterator, Mapping
from pathlib import Path
from typing import Any

from cpdi_contracts import canonical_json_dumps, canonical_json_hash

CONTRACT_VERSION = "source-foundation-socrata/1.0.0"
SOURCE_IDENTITY_KEY = "source_identity"
SOURCE_IDENTITY_PREFIX = "www.datos.gov.co"
FIELD_KEY_HASH_ALGORITHM = "SHA-256(fieldName UTF-8)"
LEGACY_JSON_STRING_HASH_ALGORITHM = "SHA-256(json.dumps(fieldName, ensure_ascii=False) UTF-8)"
SHA256_PATTERN = re.compile(r"^[0-9a-f]{64}$")
DATASET_ID_PATTERN = re.compile(r"^[a-z0-9][a-z0-9_-]{0,255}$")
SAFE_REFERENCE_PATTERN = re.compile(r"^[A-Za-z0-9_.:-]{1,192}$")
AUDIT_ARTIFACTS = {
    "datasets": "normalized-datasets.jsonl.gz",
    "fields": "normalized-fields.jsonl.gz",
    "candidates": "normalized-semantic-candidates.jsonl.gz",
    "joins": "normalized-joins.jsonl.gz",
}
OUTPUT_ARTIFACTS = (
    "source-resource-ledger.jsonl.gz",
    "source-historical-orphan-resource-ledger.jsonl.gz",
    "source-field-ledger.jsonl.gz",
    "source-semantic-candidate-refs.jsonl.gz",
    "source-observed-join-refs.jsonl.gz",
    "source-reconciliation-issues.jsonl.gz",
)


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def field_key_sha256(field_name: str) -> str:
    """The canonical current source key hash; no normalization is applied."""

    if not isinstance(field_name, str) or not field_name:
        raise ValueError("CURRENT_FIELD_NAME_INVALID")
    return hashlib.sha256(field_name.encode("utf-8")).hexdigest()


def legacy_json_string_field_key_sha256(field_name: str) -> str:
    """The recovered batch 1/3/7 legacy JSON-string preimage convention."""

    if not isinstance(field_name, str) or not field_name:
        raise ValueError("CURRENT_FIELD_NAME_INVALID")
    return hashlib.sha256(json.dumps(field_name, ensure_ascii=False).encode("utf-8")).hexdigest()


def field_id(dataset_id: str, source_field_key_sha256: str) -> str:
    return f"field:{dataset_id}:{source_field_key_sha256}"


def source_identity(dataset_id: str) -> str:
    return f"{SOURCE_IDENTITY_PREFIX}:{dataset_id}"


def _read_jsonl(path: Path) -> Iterator[dict[str, Any]]:
    if path.name.endswith(".gz"):
        stream = gzip.open(path, "rt", encoding="utf-8")
    else:
        stream = path.open("r", encoding="utf-8")
    with stream:
        for ordinal, line in enumerate(stream, 1):
            if not line.endswith("\n") or not line.strip():
                raise ValueError(f"JSONL_FRAMING_INVALID:{path.name}:{ordinal}")
            try:
                value = json.loads(line)
            except json.JSONDecodeError as error:
                raise ValueError(f"JSONL_PARSE_ERROR:{path.name}:{ordinal}") from error
            if not isinstance(value, dict):
                raise ValueError(f"JSONL_RECORD_NOT_OBJECT:{path.name}:{ordinal}")
            yield value


class _JsonlGzipWriter:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.count = 0
        self._raw = None
        self._compressed = None

    def __enter__(self) -> _JsonlGzipWriter:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._raw = self.path.open("wb")
        self._compressed = gzip.GzipFile(filename="", mode="wb", fileobj=self._raw, mtime=0)
        return self

    def write(self, value: Mapping[str, Any]) -> None:
        if self._compressed is None:
            raise RuntimeError("JSONL_WRITER_NOT_OPEN")
        self._compressed.write((canonical_json_dumps(dict(value)) + "\n").encode("utf-8"))
        self.count += 1

    def __exit__(self, exc_type, exc, traceback) -> None:
        if self._compressed is not None:
            self._compressed.close()
        if self._raw is not None:
            self._raw.close()


def _valid_sha(value: object) -> bool:
    return isinstance(value, str) and SHA256_PATTERN.fullmatch(value) is not None


def _optional_sha(value: object) -> str | None:
    return value if _valid_sha(value) else None


def _safe_dataset_id(value: object, *, source: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{source}_DATASET_ID_MISSING")
    normalized = value.strip().casefold()
    if DATASET_ID_PATTERN.fullmatch(normalized) is None:
        raise ValueError(f"{source}_DATASET_ID_INVALID")
    return normalized


def _optional_int(value: object) -> int | None:
    if value is None or isinstance(value, bool) or not isinstance(value, int):
        return None
    return value if value >= 0 else None


def _optional_float(value: object) -> float | None:
    if value is None or isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    result = float(value)
    return result if result == result and abs(result) != float("inf") else None


def _json_type_counts(value: object) -> str:
    """Retain type/count summaries only; never retain observed values."""

    if not isinstance(value, Mapping):
        return "{}"
    safe: dict[str, int] = {}
    for key, item in sorted(value.items(), key=lambda pair: str(pair[0])):
        count = _optional_int(item)
        if isinstance(key, str) and key and count is not None:
            safe[key] = count
    return canonical_json_dumps(safe)


def _decode_type_counts(value: str | None) -> dict[str, int]:
    if not value:
        return {}
    decoded = json.loads(value)
    return decoded if isinstance(decoded, dict) else {}


def _safe_reference(value: object, prefix: str) -> str:
    if isinstance(value, str) and SAFE_REFERENCE_PATTERN.fullmatch(value):
        return value
    return f"{prefix}:{hashlib.sha256(str(value).encode('utf-8')).hexdigest()}"


def _safe_confidence(value: object) -> float | str | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        result = float(value)
        return result if result == result and abs(result) != float("inf") else None
    if isinstance(value, str) and SAFE_REFERENCE_PATTERN.fullmatch(value):
        return value
    return None


def _current_columns(record: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    source_metadata = record.get("source_metadata")
    if isinstance(source_metadata, Mapping):
        literal = source_metadata.get("literal")
        if isinstance(literal, Mapping):
            view = literal.get("socrata_view")
            if isinstance(view, Mapping) and isinstance(view.get("columns"), list):
                return [item for item in view["columns"] if isinstance(item, Mapping)]
    for key in ("columns", "fields"):
        if isinstance(record.get(key), list):
            return [item for item in record[key] if isinstance(item, Mapping)]
    return []


def _current_projection(
    record: Mapping[str, Any], ordinal: int
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    dataset_id = _safe_dataset_id(
        record.get("external_id") or record.get("dataset_id"), source="CURRENT"
    )
    identity = source_identity(dataset_id)
    source_system_id = record.get("source_system_id")
    if not isinstance(source_system_id, str) or not source_system_id:
        source_system_id = "source-socrata"
    catalog_record_sha256 = canonical_json_hash(dict(record))
    source_metadata = record.get("source_metadata")
    source_metadata = source_metadata if isinstance(source_metadata, Mapping) else {}
    resource = {
        "dataset_id": dataset_id,
        "source_identity": identity,
        "source_system_id": source_system_id,
        "catalog_record_sha256": catalog_record_sha256,
        "binding_evidence_sha256": canonical_json_hash(
            {
                "binding": "socrata-current-resource",
                "source_identity": identity,
                "catalog_record_sha256": catalog_record_sha256,
            }
        ),
        "current_record_fingerprint_sha256": _optional_sha(record.get("fingerprint_sha256")),
        "metadata_evidence_sha256": _optional_sha(source_metadata.get("metadata_response_sha256")),
        "count_evidence_sha256": _optional_sha(source_metadata.get("count_response_sha256")),
        "current_exact_row_count": _optional_int(
            source_metadata.get("exact_count", record.get("row_count"))
        ),
        "current_record_ordinal": ordinal,
        "declared_field_count": len(_current_columns(record)),
    }
    fields: list[dict[str, Any]] = []
    for field_ordinal, column in enumerate(_current_columns(record)):
        api_field_name = column.get("fieldName")
        if not isinstance(api_field_name, str) or not api_field_name:
            raise ValueError(f"CURRENT_FIELD_NAME_MISSING:{dataset_id}:{field_ordinal}")
        key_hash = field_key_sha256(api_field_name)
        declared_type = column.get("dataTypeName")
        if not isinstance(declared_type, str) or not declared_type:
            declared_type = None
        fields.append(
            {
                "dataset_id": dataset_id,
                "source_identity": identity,
                "source_system_id": source_system_id,
                "catalog_record_sha256": catalog_record_sha256,
                "field_id": field_id(dataset_id, key_hash),
                "source_field_key_sha256": key_hash,
                "legacy_json_string_sha256": legacy_json_string_field_key_sha256(api_field_name),
                "api_field_name": api_field_name,
                "declared_type": declared_type,
                "field_ordinal": field_ordinal,
                "binding_evidence_sha256": canonical_json_hash(
                    {
                        "binding": "socrata-api-fieldName",
                        "source_identity": identity,
                        "catalog_record_sha256": catalog_record_sha256,
                        "dataset_id": dataset_id,
                        "source_field_key_sha256": key_hash,
                        "api_field_name": api_field_name,
                        "declared_type": declared_type,
                    }
                ),
            }
        )
    return resource, fields


def _resolve_data_path(data: Path) -> Path:
    if data.is_dir():
        for candidate in (
            data / "socrata-public-metadata-registry.jsonl.gz",
            data / "registry.jsonl.gz",
        ):
            if candidate.is_file():
                return candidate
        raise ValueError("CURRENT_DATA_ARTIFACT_MISSING")
    if not data.is_file():
        raise ValueError("CURRENT_DATA_ARTIFACT_MISSING")
    return data


def _resolve_audit_root(audit: Path) -> Path:
    candidates = (
        [audit.parent]
        if audit.is_file()
        else [
            audit,
            audit / "outputs/normalized-intelligence-20260826",
        ]
    )
    for candidate in candidates:
        if all((candidate / name).is_file() for name in AUDIT_ARTIFACTS.values()):
            return candidate
    raise ValueError("AUDIT_NORMALIZED_ARTIFACTS_MISSING")


def _hash_and_count(path: Path) -> tuple[str, int]:
    digest = sha256_file(path)
    return digest, sum(1 for _ in _read_jsonl(path))


def _audit_receipt(audit_root: Path) -> dict[str, Any]:
    manifest_path = audit_root / "manifest.json"
    report_path = audit_root / "NORMALIZATION_REPORT.md"
    validation_path = audit_root / "validation-report.json"
    manifest = (
        json.loads(manifest_path.read_text(encoding="utf-8")) if manifest_path.is_file() else None
    )
    if manifest is not None and not isinstance(manifest, Mapping):
        raise ValueError("AUDIT_MANIFEST_INVALID")
    artifacts: dict[str, dict[str, Any]] = {}
    for logical_name, filename in AUDIT_ARTIFACTS.items():
        path = audit_root / filename
        actual_sha256, actual_records = _hash_and_count(path)
        expected_sha256 = None
        expected_records = None
        if isinstance(manifest, Mapping):
            merged = manifest.get("merged_outputs")
            entry = merged.get(logical_name) if isinstance(merged, Mapping) else None
            if isinstance(entry, Mapping):
                expected_sha256, expected_records = entry.get("sha256"), entry.get("count")
            declared = manifest.get("artifacts")
            entry = declared.get(filename) if isinstance(declared, Mapping) else None
            if isinstance(entry, Mapping):
                expected_sha256 = expected_sha256 or entry.get("sha256")
        if expected_sha256 is not None and expected_sha256 != actual_sha256:
            raise ValueError(f"AUDIT_ARTIFACT_HASH_MISMATCH:{filename}")
        if expected_records is not None and expected_records != actual_records:
            raise ValueError(f"AUDIT_ARTIFACT_COUNT_MISMATCH:{filename}")
        artifacts[filename] = {
            "path": filename,
            "sha256": actual_sha256,
            "records": actual_records,
        }
    return {
        "root": audit_root.name,
        "integrity_status": "verified" if manifest is not None else "unverified_manifest_missing",
        "manifest": {
            "path": manifest_path.name,
            "sha256": sha256_file(manifest_path),
        }
        if manifest_path.is_file()
        else None,
        "report": {
            "path": report_path.name,
            "sha256": sha256_file(report_path),
        }
        if report_path.is_file()
        else None,
        "validation_report": {
            "path": validation_path.name,
            "sha256": sha256_file(validation_path),
        }
        if validation_path.is_file()
        else None,
        "artifacts": artifacts,
    }


def _create_index(connection: sqlite3.Connection) -> None:
    connection.executescript(
        """
        PRAGMA journal_mode=OFF;
        PRAGMA synchronous=OFF;
        PRAGMA temp_store=FILE;
        CREATE TABLE current_resources (
            dataset_id TEXT PRIMARY KEY,
            source_identity TEXT NOT NULL UNIQUE,
            source_system_id TEXT NOT NULL,
            catalog_record_sha256 TEXT NOT NULL,
            binding_evidence_sha256 TEXT NOT NULL,
            current_record_fingerprint_sha256 TEXT,
            metadata_evidence_sha256 TEXT,
            count_evidence_sha256 TEXT,
            current_exact_row_count INTEGER,
            current_record_ordinal INTEGER NOT NULL,
            declared_field_count INTEGER NOT NULL
        );
        CREATE TABLE current_fields (
            dataset_id TEXT NOT NULL,
            source_identity TEXT NOT NULL,
            source_system_id TEXT NOT NULL,
            catalog_record_sha256 TEXT NOT NULL,
            field_id TEXT NOT NULL,
            source_field_key_sha256 TEXT NOT NULL,
            legacy_json_string_sha256 TEXT NOT NULL,
            api_field_name TEXT NOT NULL,
            declared_type TEXT,
            field_ordinal INTEGER NOT NULL,
            binding_evidence_sha256 TEXT NOT NULL,
            PRIMARY KEY (dataset_id, source_field_key_sha256),
            UNIQUE (field_id)
        );
        CREATE TABLE current_field_hashes (
            dataset_id TEXT NOT NULL,
            historical_source_field_key_sha256 TEXT NOT NULL,
            current_source_field_key_sha256 TEXT NOT NULL,
            api_field_name TEXT NOT NULL,
            binding_method TEXT NOT NULL,
            PRIMARY KEY (
                dataset_id,
                historical_source_field_key_sha256,
                current_source_field_key_sha256,
                binding_method
            )
        );
        CREATE TABLE old_datasets (
            dataset_id TEXT PRIMARY KEY,
            evidence_status TEXT,
            sample_rows_observed INTEGER,
            observed_field_count INTEGER,
            historical_source_record_sha256 TEXT
        );
        CREATE TABLE old_fields (
            dataset_id TEXT NOT NULL,
            source_field_key_sha256 TEXT NOT NULL,
            field_id TEXT NOT NULL,
            declared_type TEXT,
            observed_type TEXT,
            observed_type_counts_json TEXT NOT NULL,
            non_null_values INTEGER,
            distinct_values INTEGER,
            null_fraction REAL,
            historical_evidence_sha256 TEXT,
            field_ordinal INTEGER,
            resolved_current_field_key_sha256 TEXT,
            binding_method TEXT NOT NULL,
            binding_status TEXT NOT NULL,
            PRIMARY KEY (dataset_id, source_field_key_sha256),
            UNIQUE (field_id)
        );
        CREATE TABLE candidates (
            candidate_key INTEGER PRIMARY KEY,
            raw_candidate_id TEXT NOT NULL UNIQUE,
            output_candidate_id TEXT NOT NULL,
            dataset_id TEXT NOT NULL,
            raw_field_id TEXT,
            source_field_key_sha256 TEXT,
            resolved_current_field_key_sha256 TEXT,
            binding_method TEXT NOT NULL,
            linked_field INTEGER NOT NULL,
            candidate_type TEXT,
            trust_class TEXT,
            confidence_json TEXT,
            evidence_count INTEGER,
            evidence_sha256 TEXT,
            canonical_value_sha256 TEXT
        );
        CREATE TABLE joins (
            join_key INTEGER PRIMARY KEY,
            raw_join_id TEXT NOT NULL UNIQUE,
            output_join_id TEXT NOT NULL,
            left_dataset_id TEXT NOT NULL,
            raw_left_field_id TEXT,
            source_field_key_sha256 TEXT,
            resolved_current_field_key_sha256 TEXT,
            binding_method TEXT NOT NULL,
            linked_field INTEGER NOT NULL,
            right_reference TEXT,
            output_right_reference TEXT,
            join_kind TEXT,
            tested_count INTEGER,
            matched_count INTEGER,
            observed_match_ratio REAL,
            confidence_json TEXT,
            evidence_sha256 TEXT,
            legacy_reviewed INTEGER NOT NULL
        );
        CREATE INDEX old_fields_by_dataset ON old_fields(dataset_id);
        CREATE INDEX old_fields_by_resolved_field
            ON old_fields(dataset_id, resolved_current_field_key_sha256);
        CREATE INDEX current_field_hashes_by_hash
            ON current_field_hashes(dataset_id, historical_source_field_key_sha256);
        CREATE INDEX candidates_by_field ON candidates(dataset_id, source_field_key_sha256);
        CREATE INDEX joins_by_field ON joins(left_dataset_id, source_field_key_sha256);
        """
    )


def _load_current(connection: sqlite3.Connection, data_path: Path) -> tuple[int, int, str]:
    data_sha256 = sha256_file(data_path)
    resources, fields = 0, 0
    for ordinal, record in enumerate(_read_jsonl(data_path), 1):
        resource, current_fields = _current_projection(record, ordinal)
        try:
            connection.execute(
                """
                INSERT INTO current_resources VALUES
                (:dataset_id, :source_identity, :source_system_id,
                 :catalog_record_sha256, :binding_evidence_sha256,
                 :current_record_fingerprint_sha256, :metadata_evidence_sha256,
                 :count_evidence_sha256, :current_exact_row_count,
                 :current_record_ordinal, :declared_field_count)
                """,
                resource,
            )
        except sqlite3.IntegrityError as error:
            raise ValueError("CURRENT_DUPLICATE_RESOURCE_IDENTITY") from error
        resources += 1
        for current in current_fields:
            try:
                connection.execute(
                    """
                    INSERT INTO current_fields VALUES
                    (:dataset_id, :source_identity, :source_system_id,
                     :catalog_record_sha256, :field_id,
                     :source_field_key_sha256, :legacy_json_string_sha256,
                     :api_field_name,
                     :declared_type, :field_ordinal,
                     :binding_evidence_sha256)
                    """,
                    current,
                )
            except sqlite3.IntegrityError as error:
                raise ValueError("CURRENT_DUPLICATE_FIELD_IDENTITY") from error
            connection.execute(
                """
                INSERT INTO current_field_hashes VALUES
                (?, ?, ?, ?, ?)
                """,
                (
                    current["dataset_id"],
                    current["source_field_key_sha256"],
                    current["source_field_key_sha256"],
                    current["api_field_name"],
                    "legacy_utf8_field_name",
                ),
            )
            connection.execute(
                """
                INSERT INTO current_field_hashes VALUES
                (?, ?, ?, ?, ?)
                """,
                (
                    current["dataset_id"],
                    current["legacy_json_string_sha256"],
                    current["source_field_key_sha256"],
                    current["api_field_name"],
                    "legacy_json_string_field_name",
                ),
            )
            fields += 1
    connection.commit()
    return resources, fields, data_sha256


def _parse_field_identity(
    raw_field_id: object, dataset_id: str, key_hash: str | None
) -> tuple[str | None, str | None]:
    supplied = raw_field_id if isinstance(raw_field_id, str) else ""
    parsed_hash = None
    if supplied.startswith("field:"):
        parts = supplied.split(":")
        if len(parts) == 3 and _valid_sha(parts[2]):
            if parts[1].casefold() != dataset_id:
                return None, None
            parsed_hash = parts[2]
    if key_hash is not None and parsed_hash is not None and key_hash != parsed_hash:
        raise ValueError("AUDIT_FIELD_KEY_HASH_ID_MISMATCH")
    resolved_hash = key_hash or parsed_hash
    if resolved_hash is None or not _valid_sha(resolved_hash):
        return None, None
    expected = field_id(dataset_id, resolved_hash)
    if supplied and supplied != expected:
        raise ValueError("AUDIT_FIELD_ID_MISMATCH")
    return expected, resolved_hash


def _resolve_hash_binding(
    connection: sqlite3.Connection, dataset_id: str, historical_hash: str | None
) -> tuple[str | None, str]:
    """Resolve an old hash to a current API key without semantic inference.

    Both legacy preimages are indexed against the current API fieldName.  A
    hash that resolves to more than one current API key is deliberately left
    unbound; a hash match is evidence of identity only when it is unambiguous.
    """

    if historical_hash is None:
        return None, "invalid_historical_field_identity"
    rows = connection.execute(
        """
        SELECT current_source_field_key_sha256, binding_method
        FROM current_field_hashes
        WHERE dataset_id = ? AND historical_source_field_key_sha256 = ?
        ORDER BY current_source_field_key_sha256, binding_method
        """,
        (dataset_id, historical_hash),
    ).fetchall()
    current_keys = sorted({row[0] for row in rows})
    if not current_keys:
        return None, "no_exact_api_field_hash_match"
    if len(current_keys) > 1:
        return None, "ambiguous_exact_hash_multiple_api_keys"
    methods = sorted({row[1] for row in rows})
    if methods == ["legacy_json_string_field_name"]:
        return current_keys[0], methods[0]
    if methods == ["legacy_utf8_field_name"]:
        return current_keys[0], methods[0]
    return current_keys[0], "legacy_utf8_and_json_string_field_name"


def _load_old_datasets(connection: sqlite3.Connection, path: Path) -> int:
    count = 0
    for row in _read_jsonl(path):
        dataset_id = _safe_dataset_id(row.get("dataset_id"), source="AUDIT")
        status = row.get("evidence_status")
        record = {
            "dataset_id": dataset_id,
            "evidence_status": status
            if isinstance(status, str) and SAFE_REFERENCE_PATTERN.fullmatch(status)
            else None,
            "sample_rows_observed": _optional_int(row.get("sample_rows_observed")),
            "observed_field_count": _optional_int(row.get("observed_field_count")),
            "historical_source_record_sha256": _optional_sha(row.get("source_record_sha256")),
        }
        try:
            connection.execute(
                """
                INSERT INTO old_datasets VALUES
                (:dataset_id, :evidence_status, :sample_rows_observed,
                 :observed_field_count, :historical_source_record_sha256)
                """,
                record,
            )
        except sqlite3.IntegrityError as error:
            raise ValueError("AUDIT_DUPLICATE_DATASET_IDENTITY") from error
        count += 1
    connection.commit()
    return count


def _load_old_fields(connection: sqlite3.Connection, path: Path) -> int:
    count = 0
    for ordinal, row in enumerate(_read_jsonl(path)):
        dataset_id = _safe_dataset_id(row.get("dataset_id"), source="AUDIT")
        raw_key = row.get("source_field_key_sha256")
        key_hash = raw_key if _valid_sha(raw_key) else None
        resolved_id, resolved_hash = _parse_field_identity(
            row.get("field_id"), dataset_id, key_hash
        )
        if resolved_id is None or resolved_hash is None:
            raise ValueError("AUDIT_FIELD_IDENTITY_INVALID")
        resolved_current_hash, binding_method = _resolve_hash_binding(
            connection, dataset_id, resolved_hash
        )
        binding_status = (
            "exact"
            if resolved_current_hash is not None
            else "ambiguous"
            if binding_method == "ambiguous_exact_hash_multiple_api_keys"
            else "unmatched"
        )
        declared_type = row.get("declared_type_untrusted")
        observed_type = row.get("observed_type")
        record = {
            "dataset_id": dataset_id,
            "source_field_key_sha256": resolved_hash,
            "field_id": resolved_id,
            "declared_type": declared_type
            if isinstance(declared_type, str) and declared_type
            else None,
            "observed_type": observed_type
            if isinstance(observed_type, str) and observed_type
            else None,
            "observed_type_counts_json": _json_type_counts(row.get("observed_type_counts")),
            "non_null_values": _optional_int(row.get("non_null_values")),
            "distinct_values": _optional_int(row.get("distinct_values")),
            "null_fraction": _optional_float(row.get("null_fraction")),
            "historical_evidence_sha256": _optional_sha(row.get("evidence_hash")),
            "field_ordinal": _optional_int(row.get("field_ordinal")) or ordinal,
            "resolved_current_field_key_sha256": resolved_current_hash,
            "binding_method": binding_method,
            "binding_status": binding_status,
        }
        try:
            connection.execute(
                """
                INSERT INTO old_fields VALUES
                (:dataset_id, :source_field_key_sha256, :field_id,
                 :declared_type, :observed_type, :observed_type_counts_json,
                 :non_null_values, :distinct_values, :null_fraction,
                 :historical_evidence_sha256, :field_ordinal,
                 :resolved_current_field_key_sha256, :binding_method,
                 :binding_status)
                """,
                record,
            )
        except sqlite3.IntegrityError as error:
            raise ValueError("AUDIT_DUPLICATE_FIELD_IDENTITY") from error
        count += 1
    connection.commit()
    return count


def _load_old_candidates(connection: sqlite3.Connection, path: Path) -> int:
    count = 0
    for row in _read_jsonl(path):
        dataset_id = _safe_dataset_id(row.get("dataset_id"), source="AUDIT")
        raw_candidate_id = row.get("candidate_id")
        if not isinstance(raw_candidate_id, str) or not raw_candidate_id:
            raise ValueError("AUDIT_CANDIDATE_ID_MISSING")
        _, key_hash = _parse_field_identity(row.get("field_id"), dataset_id, None)
        resolved_current_hash, binding_method = _resolve_hash_binding(
            connection, dataset_id, key_hash
        )
        linked = int(resolved_current_hash is not None)
        record = {
            "raw_candidate_id": raw_candidate_id,
            "output_candidate_id": _safe_reference(raw_candidate_id, "candidate-ref"),
            "dataset_id": dataset_id,
            "raw_field_id": row.get("field_id") if isinstance(row.get("field_id"), str) else None,
            "source_field_key_sha256": key_hash,
            "resolved_current_field_key_sha256": resolved_current_hash,
            "binding_method": binding_method,
            "linked_field": linked,
            "candidate_type": row.get("candidate_type")
            if isinstance(row.get("candidate_type"), str)
            and SAFE_REFERENCE_PATTERN.fullmatch(row["candidate_type"])
            else None,
            "trust_class": row.get("trust_class")
            if isinstance(row.get("trust_class"), str)
            and SAFE_REFERENCE_PATTERN.fullmatch(row["trust_class"])
            else None,
            "confidence_json": canonical_json_dumps(_safe_confidence(row.get("confidence"))),
            "evidence_count": _optional_int(row.get("evidence_count")),
            "evidence_sha256": _optional_sha(row.get("evidence_hash")),
            "canonical_value_sha256": canonical_json_hash(row["canonical_value"])
            if "canonical_value" in row
            else None,
        }
        try:
            connection.execute(
                """
                INSERT INTO candidates
                (raw_candidate_id, output_candidate_id, dataset_id, raw_field_id,
                 source_field_key_sha256, resolved_current_field_key_sha256,
                 binding_method, linked_field, candidate_type,
                 trust_class, confidence_json, evidence_count, evidence_sha256,
                 canonical_value_sha256)
                VALUES
                (:raw_candidate_id, :output_candidate_id, :dataset_id,
                 :raw_field_id, :source_field_key_sha256,
                 :resolved_current_field_key_sha256, :binding_method,
                 :linked_field, :candidate_type, :trust_class,
                 :confidence_json,
                 :evidence_count, :evidence_sha256, :canonical_value_sha256)
                """,
                record,
            )
        except sqlite3.IntegrityError as error:
            raise ValueError("AUDIT_DUPLICATE_CANDIDATE_IDENTITY") from error
        count += 1
    connection.commit()
    return count


def _load_old_joins(connection: sqlite3.Connection, path: Path) -> int:
    count = 0
    for row in _read_jsonl(path):
        dataset_id = _safe_dataset_id(row.get("left_dataset_id"), source="AUDIT")
        raw_join_id = row.get("join_id")
        if not isinstance(raw_join_id, str) or not raw_join_id:
            raise ValueError("AUDIT_JOIN_ID_MISSING")
        _, key_hash = _parse_field_identity(row.get("left_field_id"), dataset_id, None)
        resolved_current_hash, binding_method = _resolve_hash_binding(
            connection, dataset_id, key_hash
        )
        linked = int(resolved_current_hash is not None)
        right_reference = row.get("right_reference")
        right_reference = right_reference if isinstance(right_reference, str) else None
        record = {
            "raw_join_id": raw_join_id,
            "output_join_id": _safe_reference(raw_join_id, "join-ref"),
            "left_dataset_id": dataset_id,
            "raw_left_field_id": row.get("left_field_id")
            if isinstance(row.get("left_field_id"), str)
            else None,
            "source_field_key_sha256": key_hash,
            "resolved_current_field_key_sha256": resolved_current_hash,
            "binding_method": binding_method,
            "linked_field": linked,
            "right_reference": right_reference,
            "output_right_reference": _safe_reference(right_reference, "join-reference")
            if right_reference is not None
            else None,
            "join_kind": row.get("join_kind")
            if isinstance(row.get("join_kind"), str)
            and SAFE_REFERENCE_PATTERN.fullmatch(row["join_kind"])
            else None,
            "tested_count": _optional_int(row.get("tested_count")),
            "matched_count": _optional_int(row.get("matched_count")),
            "observed_match_ratio": _optional_float(row.get("observed_match_ratio")),
            "confidence_json": canonical_json_dumps(_safe_confidence(row.get("confidence"))),
            "evidence_sha256": _optional_sha(row.get("evidence_hash")),
            "legacy_reviewed": int(row.get("reviewed") is True),
        }
        try:
            connection.execute(
                """
                INSERT INTO joins
                (raw_join_id, output_join_id, left_dataset_id,
                 raw_left_field_id, source_field_key_sha256,
                 resolved_current_field_key_sha256, binding_method,
                 linked_field,
                 right_reference, output_right_reference, join_kind,
                 tested_count, matched_count, observed_match_ratio,
                 confidence_json, evidence_sha256, legacy_reviewed)
                VALUES
                (:raw_join_id, :output_join_id, :left_dataset_id,
                 :raw_left_field_id, :source_field_key_sha256,
                 :resolved_current_field_key_sha256, :binding_method,
                 :linked_field,
                 :right_reference, :output_right_reference, :join_kind,
                 :tested_count, :matched_count, :observed_match_ratio,
                 :confidence_json, :evidence_sha256, :legacy_reviewed)
                """,
                record,
            )
        except sqlite3.IntegrityError as error:
            raise ValueError("AUDIT_DUPLICATE_JOIN_IDENTITY") from error
        count += 1
    connection.commit()
    return count


def _resource_stats(connection: sqlite3.Connection, dataset_id: str) -> dict[str, Any]:
    current = connection.execute(
        """
        SELECT
          COUNT(*) AS current_count,
          SUM(CASE WHEN EXISTS (
            SELECT 1 FROM old_fields historical
            WHERE historical.dataset_id = current_fields.dataset_id
              AND historical.resolved_current_field_key_sha256 =
                  current_fields.source_field_key_sha256
              AND historical.binding_status = 'exact'
          ) THEN 1 ELSE 0 END) AS matched_count,
          SUM(CASE WHEN EXISTS (
            SELECT 1 FROM old_fields historical
            WHERE historical.dataset_id = current_fields.dataset_id
              AND historical.resolved_current_field_key_sha256 =
                  current_fields.source_field_key_sha256
              AND historical.binding_status = 'exact'
              AND historical.declared_type IS NOT NULL
              AND current_fields.declared_type IS NOT NULL
              AND historical.declared_type != current_fields.declared_type
          ) THEN 1 ELSE 0 END) AS declared_type_difference_count,
          SUM(CASE WHEN EXISTS (
            SELECT 1 FROM old_fields historical
            WHERE historical.dataset_id = current_fields.dataset_id
              AND historical.resolved_current_field_key_sha256 =
                  current_fields.source_field_key_sha256
              AND historical.binding_status = 'exact'
              AND historical.observed_type IS NOT NULL
              AND current_fields.declared_type IS NOT NULL
              AND lower(historical.observed_type) !=
                  lower(current_fields.declared_type)
          ) THEN 1 ELSE 0 END) AS observed_type_difference_count
        FROM current_fields
        WHERE dataset_id = ?
        """,
        (dataset_id,),
    ).fetchone()
    old = connection.execute(
        """
        SELECT
          COUNT(*) AS old_count,
          SUM(CASE WHEN NOT EXISTS (
            SELECT 1 FROM current_fields current
            WHERE current.dataset_id = old_fields.dataset_id
              AND current.source_field_key_sha256 =
                  old_fields.resolved_current_field_key_sha256
              AND old_fields.binding_status = 'exact'
          ) THEN 1 ELSE 0 END) AS orphan_count
        FROM old_fields
        WHERE dataset_id = ?
        """,
        (dataset_id,),
    ).fetchone()
    old_dataset = connection.execute(
        """
        SELECT evidence_status, sample_rows_observed, observed_field_count,
               historical_source_record_sha256
        FROM old_datasets WHERE dataset_id = ?
        """,
        (dataset_id,),
    ).fetchone()
    return {
        "current_count": int(current["current_count"] or 0),
        "matched_count": int(current["matched_count"] or 0),
        "missing_count": int(current["current_count"] or 0) - int(current["matched_count"] or 0),
        "old_count": int(old["old_count"] or 0),
        "orphan_count": int(old["orphan_count"] or 0),
        "declared_type_difference_count": int(current["declared_type_difference_count"] or 0),
        "observed_type_difference_count": int(current["observed_type_difference_count"] or 0),
        "candidate_count": int(
            connection.execute(
                """
                SELECT COUNT(*) FROM candidates
                WHERE dataset_id = ? AND linked_field = 1
                """,
                (dataset_id,),
            ).fetchone()[0]
        ),
        "join_count": int(
            connection.execute(
                """
                SELECT COUNT(*) FROM joins
                WHERE left_dataset_id = ? AND linked_field = 1
                """,
                (dataset_id,),
            ).fetchone()[0]
        ),
        "old_dataset": old_dataset,
    }


def _schema_status(stats: Mapping[str, Any]) -> tuple[str, bool]:
    if stats["old_dataset"] is None:
        return "historical_evidence_missing", True
    if stats["missing_count"] or stats["orphan_count"]:
        return "field_key_evidence_set_differs_schema_revision_unknown", True
    return "field_key_set_matches_revision_unproven", True


def _type_relation(declared_type: str | None, observed_type: str | None) -> str:
    if not declared_type or not observed_type:
        return "unknown"
    return (
        "equal"
        if declared_type.casefold() == observed_type.casefold()
        else "different_label_not_incompatibility"
    )


def _current_candidate_refs(
    connection: sqlite3.Connection, dataset_id: str, current_key_hash: str
) -> list[str]:
    return [
        row[0]
        for row in connection.execute(
            """
            SELECT output_candidate_id FROM candidates
            WHERE dataset_id = ?
              AND resolved_current_field_key_sha256 = ?
              AND linked_field = 1
            ORDER BY output_candidate_id
            """,
            (dataset_id, current_key_hash),
        )
    ]


def _historical_candidate_refs(
    connection: sqlite3.Connection, dataset_id: str, historical_key_hash: str
) -> list[str]:
    return [
        row[0]
        for row in connection.execute(
            """
            SELECT output_candidate_id FROM candidates
            WHERE dataset_id = ?
              AND source_field_key_sha256 = ?
              AND linked_field = 0
            ORDER BY output_candidate_id
            """,
            (dataset_id, historical_key_hash),
        )
    ]


def _current_join_refs(
    connection: sqlite3.Connection, dataset_id: str, current_key_hash: str
) -> list[str]:
    return [
        row[0]
        for row in connection.execute(
            """
            SELECT output_join_id FROM joins
            WHERE left_dataset_id = ?
              AND resolved_current_field_key_sha256 = ?
              AND linked_field = 1
            ORDER BY output_join_id
            """,
            (dataset_id, current_key_hash),
        )
    ]


def _historical_join_refs(
    connection: sqlite3.Connection, dataset_id: str, historical_key_hash: str
) -> list[str]:
    return [
        row[0]
        for row in connection.execute(
            """
            SELECT output_join_id FROM joins
            WHERE left_dataset_id = ?
              AND source_field_key_sha256 = ?
              AND linked_field = 0
            ORDER BY output_join_id
            """,
            (dataset_id, historical_key_hash),
        )
    ]


def _historical_binding_hash(dataset_id: str, key_hash: str, evidence_sha256: str | None) -> str:
    return canonical_json_hash(
        {
            "binding": "legacy-normalized-field-hash-only",
            "dataset_id": dataset_id,
            "source_field_key_sha256": key_hash,
            "historical_evidence_sha256": evidence_sha256,
        }
    )


def _historical_hash_algorithm(binding_method: str) -> str:
    if binding_method == "legacy_utf8_field_name":
        return FIELD_KEY_HASH_ALGORITHM
    if binding_method == "legacy_json_string_field_name":
        return LEGACY_JSON_STRING_HASH_ALGORITHM
    if binding_method == "legacy_utf8_and_json_string_field_name":
        return "multiple_exact_legacy_preimage_conventions"
    return "unknown"


def _current_field_row(connection: sqlite3.Connection, current: sqlite3.Row) -> dict[str, Any]:
    dataset_id = current["dataset_id"]
    stats = _resource_stats(connection, dataset_id)
    bindings = connection.execute(
        """
        SELECT source_field_key_sha256, field_id, binding_method,
               declared_type, observed_type, observed_type_counts_json,
               non_null_values, distinct_values, null_fraction,
               historical_evidence_sha256
        FROM old_fields
        WHERE dataset_id = ?
          AND resolved_current_field_key_sha256 = ?
          AND binding_status = 'exact'
        ORDER BY field_id
        """,
        (dataset_id, current["source_field_key_sha256"]),
    ).fetchall()
    old_dataset = stats["old_dataset"]
    schema_status, schema_uncertain = _schema_status(stats)
    candidates = _current_candidate_refs(connection, dataset_id, current["source_field_key_sha256"])
    joins = _current_join_refs(connection, dataset_id, current["source_field_key_sha256"])
    evidence_hashes = sorted(
        {
            binding["historical_evidence_sha256"]
            for binding in bindings
            if binding["historical_evidence_sha256"] is not None
        }
    )
    observed_types = sorted(
        {binding["observed_type"] for binding in bindings if binding["observed_type"] is not None}
    )
    observed_type = observed_types[0] if len(observed_types) == 1 else None
    observed_type_counts: Counter[str] = Counter()
    for binding in bindings:
        observed_type_counts.update(_decode_type_counts(binding["observed_type_counts_json"]))
    historical_bindings = [
        {
            "historical_field_id": binding["field_id"],
            "historical_source_field_key_sha256": binding["source_field_key_sha256"],
            "binding_method": binding["binding_method"],
            "historical_field_key_hash_algorithm": _historical_hash_algorithm(
                binding["binding_method"]
            ),
            "declared_type": binding["declared_type"],
            "observed_type": binding["observed_type"],
            "observed_type_counts": _decode_type_counts(binding["observed_type_counts_json"]),
            "row_sample_count": old_dataset["sample_rows_observed"] if old_dataset else None,
            "field_non_null_value_count": binding["non_null_values"],
            "field_distinct_value_count": binding["distinct_values"],
            "field_null_fraction": binding["null_fraction"],
            "historical_evidence_sha256": binding["historical_evidence_sha256"],
            "historical_evidence_available": binding["historical_evidence_sha256"] is not None,
        }
        for binding in bindings
    ]
    single_binding = bindings[0] if len(bindings) == 1 else None
    return {
        "record_type": "field",
        "source_identity": current["source_identity"],
        "dataset_id": dataset_id,
        "source_system_id": current["source_system_id"],
        "catalog_record_sha256": current["catalog_record_sha256"],
        "field_id": current["field_id"],
        "source_field_key_sha256": current["source_field_key_sha256"],
        "api_field_name": current["api_field_name"],
        "api_field_name_sha256": current["source_field_key_sha256"],
        "field_name_trust": "api_field_key_untrusted_semantic_claim",
        "field_key_hash_algorithm": FIELD_KEY_HASH_ALGORITHM,
        "historical_source_field_key_sha256": single_binding["source_field_key_sha256"]
        if single_binding
        else None,
        "historical_field_id": single_binding["field_id"] if single_binding else None,
        "binding_method": single_binding["binding_method"]
        if single_binding
        else "multiple_exact_historical_bindings"
        if bindings
        else "no_exact_historical_binding",
        "historical_field_key_hash_algorithms": sorted(
            {_historical_hash_algorithm(binding["binding_method"]) for binding in bindings}
        ),
        "historical_binding_count": len(bindings),
        "historical_bindings": historical_bindings,
        "declared_type": current["declared_type"],
        "observed_type": observed_type,
        "declared_vs_observed_type": _type_relation(current["declared_type"], observed_type),
        "observed_type_counts": dict(sorted(observed_type_counts.items())),
        "row_sample_count": old_dataset["sample_rows_observed"] if old_dataset else None,
        "field_non_null_value_count": single_binding["non_null_values"] if single_binding else None,
        "field_distinct_value_count": single_binding["distinct_values"] if single_binding else None,
        "field_null_fraction": single_binding["null_fraction"] if single_binding else None,
        "historical_field_evidence_sha256": evidence_hashes[0]
        if len(evidence_hashes) == 1
        else None,
        "historical_field_evidence_sha256s": evidence_hashes,
        "historical_evidence_available": bool(evidence_hashes),
        "observed_evidence_status": "matched"
        if evidence_hashes
        else "matched_evidence_hash_missing"
        if bindings
        else "missing",
        "current_field_present": True,
        "orphan_evidence": False,
        "binding_evidence_sha256": current["binding_evidence_sha256"],
        "semantic_candidate_refs": candidates,
        "observed_join_refs": joins,
        "semantic_candidate_ref_count": len(candidates),
        "observed_join_ref_count": len(joins),
        "schema_revision_status": schema_status,
        "schema_revision_uncertain": schema_uncertain,
        "semantic_approval_status": "not_approved",
        "review_required": True,
        "auto_usable": False,
        "semantic_auto_promoted": False,
        "raw_rows_retained": False,
    }


def _orphan_field_row(connection: sqlite3.Connection, old: sqlite3.Row) -> dict[str, Any]:
    dataset_id = old["dataset_id"]
    current_resource = connection.execute(
        """
        SELECT source_system_id, catalog_record_sha256
        FROM current_resources WHERE dataset_id = ?
        """,
        (dataset_id,),
    ).fetchone()
    if connection.execute(
        """
        SELECT 1 FROM current_fields
        WHERE dataset_id = ?
          AND source_field_key_sha256 = ?
          AND ? = 'exact'
        """,
        (
            dataset_id,
            old["resolved_current_field_key_sha256"],
            old["binding_status"],
        ),
    ).fetchone():
        raise ValueError("ORPHAN_FIELD_QUERY_CONFLICT")
    old_dataset = connection.execute(
        "SELECT sample_rows_observed FROM old_datasets WHERE dataset_id = ?",
        (dataset_id,),
    ).fetchone()
    candidates = _historical_candidate_refs(connection, dataset_id, old["source_field_key_sha256"])
    joins = _historical_join_refs(connection, dataset_id, old["source_field_key_sha256"])
    return {
        "record_type": "field",
        "source_identity": source_identity(dataset_id),
        "dataset_id": dataset_id,
        "source_system_id": current_resource["source_system_id"]
        if current_resource
        else "source-socrata-historical",
        "catalog_record_sha256": current_resource["catalog_record_sha256"]
        if current_resource
        else None,
        "field_id": old["field_id"],
        "source_field_key_sha256": old["source_field_key_sha256"],
        "api_field_name": None,
        "api_field_name_sha256": None,
        "field_name_trust": "historical_hash_only_no_current_api_field",
        "field_key_hash_algorithm": "historical_hash_convention_unknown",
        "historical_source_field_key_sha256": old["source_field_key_sha256"],
        "historical_field_id": old["field_id"],
        "binding_method": old["binding_method"],
        "historical_field_key_hash_algorithm": _historical_hash_algorithm(old["binding_method"]),
        "historical_binding_count": 0,
        "historical_bindings": [
            {
                "historical_field_id": old["field_id"],
                "historical_source_field_key_sha256": old["source_field_key_sha256"],
                "binding_method": old["binding_method"],
                "historical_field_key_hash_algorithm": _historical_hash_algorithm(
                    old["binding_method"]
                ),
                "historical_evidence_sha256": old["historical_evidence_sha256"],
                "historical_evidence_available": old["historical_evidence_sha256"] is not None,
            }
        ],
        "historical_binding_status": old["binding_status"],
        "declared_type": old["declared_type"],
        "observed_type": old["observed_type"],
        "declared_vs_observed_type": _type_relation(old["declared_type"], old["observed_type"]),
        "observed_type_counts": _decode_type_counts(old["observed_type_counts_json"]),
        "row_sample_count": old_dataset["sample_rows_observed"] if old_dataset else None,
        "field_non_null_value_count": old["non_null_values"],
        "field_distinct_value_count": old["distinct_values"],
        "field_null_fraction": old["null_fraction"],
        "historical_field_evidence_sha256": old["historical_evidence_sha256"],
        "historical_evidence_available": old["historical_evidence_sha256"] is not None,
        "observed_evidence_status": "historical_orphan",
        "current_field_present": False,
        "orphan_evidence": True,
        "binding_evidence_sha256": _historical_binding_hash(
            dataset_id,
            old["source_field_key_sha256"],
            old["historical_evidence_sha256"],
        ),
        "semantic_candidate_refs": candidates,
        "observed_join_refs": joins,
        "semantic_candidate_ref_count": len(candidates),
        "observed_join_ref_count": len(joins),
        "schema_revision_status": "orphan_historical_field_evidence",
        "schema_revision_uncertain": True,
        "semantic_approval_status": "not_approved",
        "review_required": True,
        "auto_usable": False,
        "semantic_auto_promoted": False,
        "raw_rows_retained": False,
    }


def _resource_row(
    connection: sqlite3.Connection, current: sqlite3.Row
) -> tuple[dict[str, Any], Counter[str]]:
    stats = _resource_stats(connection, current["dataset_id"])
    schema_status, schema_uncertain = _schema_status(stats)
    old_dataset = stats["old_dataset"]
    if old_dataset is not None and stats["missing_count"] == 0 and stats["orphan_count"] == 0:
        structural_status = "complete"
    elif old_dataset is not None and (stats["matched_count"] or stats["orphan_count"]):
        structural_status = "partial"
    else:
        structural_status = "missing"
    field_keys = [
        row[0]
        for row in connection.execute(
            """
            SELECT source_field_key_sha256 FROM current_fields
            WHERE dataset_id = ? ORDER BY source_field_key_sha256
            """,
            (current["dataset_id"],),
        )
    ]
    row = {
        "record_type": "resource",
        "source_identity": current["source_identity"],
        "dataset_id": current["dataset_id"],
        "source_system_id": current["source_system_id"],
        "catalog_record_sha256": current["catalog_record_sha256"],
        "binding_evidence_sha256": current["binding_evidence_sha256"],
        "current_inventory_present": True,
        "current_record_fingerprint_sha256": current["current_record_fingerprint_sha256"],
        "metadata_evidence_sha256": current["metadata_evidence_sha256"],
        "count_evidence_sha256": current["count_evidence_sha256"],
        "current_exact_row_count": current["current_exact_row_count"],
        "current_declared_field_count": current["declared_field_count"],
        "declared_field_count": current["declared_field_count"],
        "matched_historical_field_count": stats["matched_count"],
        "missing_historical_field_count": stats["missing_count"],
        "orphan_historical_field_count": stats["orphan_count"],
        "field_keys": field_keys,
        "field_evidence": {
            "matched": stats["matched_count"],
            "missing": stats["missing_count"],
            "orphan": stats["orphan_count"],
        },
        "old_dataset_evidence_present": old_dataset is not None,
        "old_dataset_evidence_status": old_dataset["evidence_status"] if old_dataset else None,
        "historical_source_record_sha256": old_dataset["historical_source_record_sha256"]
        if old_dataset
        else None,
        "row_sample_count": old_dataset["sample_rows_observed"] if old_dataset else None,
        "old_observed_field_count": old_dataset["observed_field_count"] if old_dataset else None,
        "structural_evidence_status": structural_status,
        "structural_evidence_complete": structural_status == "complete",
        "schema_revision_status": schema_status,
        "schema_revision_uncertain": schema_uncertain,
        "field_key_evidence_difference_field_count": stats["missing_count"] + stats["orphan_count"],
        "schema_revision_change_proven": False,
        "declared_type_label_difference_field_count": stats["declared_type_difference_count"],
        "observed_vs_declared_type_label_difference_field_count": stats[
            "observed_type_difference_count"
        ],
        "type_label_differences_not_incompatibilities": True,
        "semantic_candidate_ref_count": stats["candidate_count"],
        "observed_join_ref_count": stats["join_count"],
        "semantic_approval_status": "not_approved",
        "review_required": True,
        "auto_usable": False,
        "semantic_auto_promoted": False,
        "raw_rows_retained": False,
    }
    counters = Counter(
        {
            "structural_complete": int(structural_status == "complete"),
            "structural_complete_legacy_status": int(
                structural_status == "complete"
                and old_dataset is not None
                and old_dataset["evidence_status"] == "complete"
            ),
            "structural_partial": int(structural_status == "partial"),
            "structural_missing": int(structural_status == "missing"),
            "schema_revision_uncertain": int(schema_uncertain),
            "field_key_evidence_difference": int(
                bool(stats["missing_count"] or stats["orphan_count"])
            ),
            "declared_type_label_difference": stats["declared_type_difference_count"],
            "observed_vs_declared_type_label_difference": stats["observed_type_difference_count"],
            "semantic_approved": 0,
        }
    )
    return row, counters


def _historical_orphan_resource_row(
    connection: sqlite3.Connection, old: sqlite3.Row
) -> dict[str, Any]:
    dataset_id = old["dataset_id"]
    field_count = int(
        connection.execute(
            "SELECT COUNT(*) FROM old_fields WHERE dataset_id = ?", (dataset_id,)
        ).fetchone()[0]
    )
    candidate_count = int(
        connection.execute(
            "SELECT COUNT(*) FROM candidates WHERE dataset_id = ?", (dataset_id,)
        ).fetchone()[0]
    )
    join_count = int(
        connection.execute(
            "SELECT COUNT(*) FROM joins WHERE left_dataset_id = ?", (dataset_id,)
        ).fetchone()[0]
    )
    field_keys = [
        row[0]
        for row in connection.execute(
            """
            SELECT source_field_key_sha256 FROM old_fields
            WHERE dataset_id = ? ORDER BY source_field_key_sha256
            """,
            (dataset_id,),
        )
    ]
    identity = source_identity(dataset_id)
    return {
        "record_type": "resource",
        "source_identity": identity,
        "dataset_id": dataset_id,
        "source_system_id": "source-socrata-historical",
        "catalog_record_sha256": None,
        "binding_evidence_sha256": canonical_json_hash(
            {
                "binding": "legacy-normalized-resource-orphan",
                "source_identity": identity,
                "historical_source_record_sha256": old["historical_source_record_sha256"],
            }
        ),
        "current_inventory_present": False,
        "current_record_fingerprint_sha256": None,
        "metadata_evidence_sha256": None,
        "count_evidence_sha256": None,
        "current_exact_row_count": None,
        "current_declared_field_count": None,
        "declared_field_count": None,
        "matched_historical_field_count": 0,
        "missing_historical_field_count": 0,
        "orphan_historical_field_count": field_count,
        "field_keys": field_keys,
        "field_evidence": {"matched": 0, "missing": 0, "orphan": field_count},
        "old_dataset_evidence_present": True,
        "old_dataset_evidence_status": old["evidence_status"],
        "historical_source_record_sha256": old["historical_source_record_sha256"],
        "row_sample_count": old["sample_rows_observed"],
        "old_observed_field_count": old["observed_field_count"],
        "structural_evidence_status": "historical_orphan",
        "structural_evidence_complete": False,
        "schema_revision_status": "current_inventory_missing",
        "schema_revision_uncertain": True,
        "field_key_evidence_difference_field_count": field_count,
        "schema_revision_change_proven": False,
        "declared_type_difference_field_count": 0,
        "observed_type_difference_field_count": 0,
        "semantic_candidate_ref_count": candidate_count,
        "observed_join_ref_count": join_count,
        "semantic_approval_status": "not_approved",
        "review_required": True,
        "auto_usable": False,
        "semantic_auto_promoted": False,
        "raw_rows_retained": False,
    }


def _current_resources(connection: sqlite3.Connection) -> Iterator[sqlite3.Row]:
    yield from connection.execute("SELECT * FROM current_resources ORDER BY dataset_id")


def _historical_orphan_resources(
    connection: sqlite3.Connection,
) -> Iterator[sqlite3.Row]:
    yield from connection.execute(
        """
        SELECT old_datasets.*
        FROM old_datasets
        LEFT JOIN current_resources
          ON current_resources.dataset_id = old_datasets.dataset_id
        WHERE current_resources.dataset_id IS NULL
        ORDER BY old_datasets.dataset_id
        """
    )


def _current_fields(connection: sqlite3.Connection) -> Iterator[sqlite3.Row]:
    yield from connection.execute(
        """
        SELECT * FROM current_fields
        ORDER BY dataset_id, source_field_key_sha256
        """
    )


def _orphan_fields(connection: sqlite3.Connection) -> Iterator[sqlite3.Row]:
    yield from connection.execute(
        """
        SELECT old_fields.*
        FROM old_fields
        WHERE old_fields.binding_status != 'exact'
           OR old_fields.resolved_current_field_key_sha256 IS NULL
        ORDER BY old_fields.dataset_id, old_fields.source_field_key_sha256
        """
    )


def _candidate_row(connection: sqlite3.Connection, row: sqlite3.Row) -> dict[str, Any]:
    dataset_scope = row["raw_field_id"] in (None, "")
    historical_resource = connection.execute(
        "SELECT historical_source_record_sha256 FROM old_datasets WHERE dataset_id = ?",
        (row["dataset_id"],),
    ).fetchone()
    resource = connection.execute(
        "SELECT source_identity FROM current_resources WHERE dataset_id = ?",
        (row["dataset_id"],),
    ).fetchone()
    current_field = connection.execute(
        """
        SELECT field_id, api_field_name FROM current_fields
        WHERE dataset_id = ? AND source_field_key_sha256 = ?
        """,
        (row["dataset_id"], row["resolved_current_field_key_sha256"]),
    ).fetchone()
    historical_field = connection.execute(
        """
        SELECT field_id, historical_evidence_sha256 FROM old_fields
        WHERE dataset_id = ? AND source_field_key_sha256 = ?
        """,
        (row["dataset_id"], row["source_field_key_sha256"]),
    ).fetchone()
    linked = bool(row["linked_field"] and current_field is not None)
    output_key = (
        row["resolved_current_field_key_sha256"] if linked else row["source_field_key_sha256"]
    )
    return {
        "record_type": "semantic_candidate_ref",
        "candidate_id": row["output_candidate_id"],
        "source_identity": resource["source_identity"]
        if resource
        else source_identity(row["dataset_id"]),
        "dataset_id": row["dataset_id"],
        "field_id": current_field["field_id"]
        if linked
        else historical_field["field_id"]
        if historical_field
        else None,
        "source_field_key_sha256": output_key,
        "historical_source_field_key_sha256": row["source_field_key_sha256"],
        "historical_field_id": historical_field["field_id"]
        if historical_field
        else row["raw_field_id"],
        "binding_method": "exact_historical_dataset_identity"
        if dataset_scope and historical_resource
        else row["binding_method"],
        "candidate_scope": "dataset" if dataset_scope else "field",
        "historical_dataset_evidence_sha256": historical_resource[0]
        if historical_resource
        else None,
        "historical_field_key_hash_algorithm": _historical_hash_algorithm(row["binding_method"]),
        "api_field_name": current_field["api_field_name"] if linked else None,
        "current_field_present": linked,
        "historical_field_present": historical_field is not None,
        "historical_evidence_available": bool(
            historical_resource and historical_resource[0]
            if dataset_scope
            else historical_field and historical_field["historical_evidence_sha256"]
        ),
        "candidate_type": row["candidate_type"],
        "trust_class": row["trust_class"],
        "confidence": json.loads(row["confidence_json"]),
        "evidence_count": row["evidence_count"],
        "evidence_sha256": row["evidence_sha256"],
        "canonical_value_sha256": row["canonical_value_sha256"],
        "orphan_evidence": not (linked or (dataset_scope and historical_resource)),
        "semantic_review_status": "review_required",
        "review_required": True,
        "auto_usable": False,
        "semantic_auto_promoted": False,
        "raw_rows_retained": False,
    }


def _join_row(connection: sqlite3.Connection, row: sqlite3.Row) -> dict[str, Any]:
    resource = connection.execute(
        "SELECT source_identity FROM current_resources WHERE dataset_id = ?",
        (row["left_dataset_id"],),
    ).fetchone()
    current_field = connection.execute(
        """
        SELECT field_id, api_field_name FROM current_fields
        WHERE dataset_id = ? AND source_field_key_sha256 = ?
        """,
        (row["left_dataset_id"], row["resolved_current_field_key_sha256"]),
    ).fetchone()
    historical_field = connection.execute(
        """
        SELECT field_id, historical_evidence_sha256 FROM old_fields
        WHERE dataset_id = ? AND source_field_key_sha256 = ?
        """,
        (row["left_dataset_id"], row["source_field_key_sha256"]),
    ).fetchone()
    linked = bool(row["linked_field"] and current_field is not None)
    output_key = (
        row["resolved_current_field_key_sha256"] if linked else row["source_field_key_sha256"]
    )
    return {
        "record_type": "observed_join_ref",
        "join_id": row["output_join_id"],
        "source_identity": resource["source_identity"]
        if resource
        else source_identity(row["left_dataset_id"]),
        "dataset_id": row["left_dataset_id"],
        "left_field_id": current_field["field_id"]
        if linked
        else historical_field["field_id"]
        if historical_field
        else None,
        "left_field_key_sha256": output_key,
        "historical_source_field_key_sha256": row["source_field_key_sha256"],
        "historical_field_id": historical_field["field_id"]
        if historical_field
        else row["raw_left_field_id"],
        "binding_method": row["binding_method"],
        "historical_field_key_hash_algorithm": _historical_hash_algorithm(row["binding_method"]),
        "api_field_name": current_field["api_field_name"] if linked else None,
        "current_field_present": linked,
        "historical_field_present": historical_field is not None,
        "historical_evidence_available": bool(
            historical_field and historical_field["historical_evidence_sha256"]
        ),
        "right_reference": row["output_right_reference"],
        "join_kind": row["join_kind"],
        "tested_count": row["tested_count"],
        "matched_count": row["matched_count"],
        "observed_match_ratio": row["observed_match_ratio"],
        "confidence": json.loads(row["confidence_json"]),
        "evidence_sha256": row["evidence_sha256"],
        "reviewed_in_legacy_audit": bool(row["legacy_reviewed"]),
        "orphan_evidence": not linked,
        "join_review_status": "review_required_observed_reference",
        "review_required": True,
        "auto_usable": False,
        "semantic_auto_promoted": False,
        "raw_rows_retained": False,
    }


def _issue(
    issue_type: str,
    dataset_id: str,
    source_field_key_sha256: str | None = None,
    details: Mapping[str, Any] | None = None,
    *,
    blocking: bool = True,
) -> dict[str, Any]:
    record: dict[str, Any] = {
        "record_type": "reconciliation_issue",
        "issue_type": issue_type,
        "source_identity": source_identity(dataset_id),
        "dataset_id": dataset_id,
        "source_field_key_sha256": source_field_key_sha256,
        "review_status": "review_required",
        "blocking": blocking,
        "semantic_auto_promoted": False,
        "raw_rows_retained": False,
    }
    if details:
        record["details"] = dict(details)
    record["issue_sha256"] = canonical_json_hash(record)
    return record


def _iter_issues(connection: sqlite3.Connection) -> Iterator[dict[str, Any]]:
    for current in _current_resources(connection):
        stats = _resource_stats(connection, current["dataset_id"])
        if stats["old_dataset"] is None:
            yield _issue(
                "missing_historical_resource_evidence",
                current["dataset_id"],
                details={"current_field_count": stats["current_count"]},
            )
        if current["metadata_evidence_sha256"] is None:
            yield _issue("missing_current_metadata_evidence", current["dataset_id"])
        if current["count_evidence_sha256"] is None:
            yield _issue("missing_current_count_evidence", current["dataset_id"])
        if current["current_exact_row_count"] is None:
            yield _issue("missing_current_row_count_evidence", current["dataset_id"])
        for row in connection.execute(
            """
            SELECT source_field_key_sha256 FROM current_fields
            WHERE dataset_id = ?
              AND NOT EXISTS (
                SELECT 1 FROM old_fields
                WHERE old_fields.dataset_id = current_fields.dataset_id
                  AND old_fields.resolved_current_field_key_sha256 =
                      current_fields.source_field_key_sha256
                  AND old_fields.binding_status = 'exact'
              )
            ORDER BY source_field_key_sha256
            """,
            (current["dataset_id"],),
        ):
            yield _issue(
                "missing_historical_field_evidence",
                current["dataset_id"],
                source_field_key_sha256=row[0],
            )
        if stats["missing_count"] or stats["orphan_count"]:
            yield _issue(
                "field_key_evidence_difference_schema_revision_unknown",
                current["dataset_id"],
                details={
                    "missing_current_field_evidence": stats["missing_count"],
                    "orphan_historical_field_evidence": stats["orphan_count"],
                    "schema_revision_change_proven": False,
                },
            )
        if stats["declared_type_difference_count"]:
            yield _issue(
                "declared_type_label_difference_review_only",
                current["dataset_id"],
                details={
                    "field_count": stats["declared_type_difference_count"],
                    "comparison": "current_declared_vs_historical_declared",
                    "type_label_differences_not_incompatibilities": True,
                    "incompatibility_proven": False,
                    "schema_revision_change_proven": False,
                },
                blocking=False,
            )
        if stats["observed_type_difference_count"]:
            yield _issue(
                "observed_vs_declared_type_label_difference_review_only",
                current["dataset_id"],
                details={
                    "field_count": stats["observed_type_difference_count"],
                    "comparison": "current_declared_vs_historical_observed",
                    "type_label_differences_not_incompatibilities": True,
                    "incompatibility_proven": False,
                    "schema_revision_change_proven": False,
                },
                blocking=False,
            )
        yield _issue(
            "schema_revision_uncertain",
            current["dataset_id"],
            details={"status": _schema_status(stats)[0]},
        )
    for old in _orphan_fields(connection):
        yield _issue(
            "orphan_historical_field_evidence",
            old["dataset_id"],
            source_field_key_sha256=old["source_field_key_sha256"],
        )
    for old in connection.execute(
        """
        SELECT dataset_id, source_field_key_sha256, binding_method
        FROM old_fields
        WHERE binding_status = 'ambiguous'
        ORDER BY dataset_id, source_field_key_sha256
        """
    ):
        yield _issue(
            "ambiguous_exact_historical_hash_binding",
            old["dataset_id"],
            source_field_key_sha256=old["source_field_key_sha256"],
            details={
                "binding_method": old["binding_method"],
                "schema_revision_change_proven": False,
            },
        )
    for row in connection.execute(
        """
        SELECT dataset_id, source_field_key_sha256
        FROM old_fields
        WHERE historical_evidence_sha256 IS NULL
        ORDER BY dataset_id, source_field_key_sha256
        """
    ):
        yield _issue(
            "missing_historical_field_evidence_hash",
            row["dataset_id"],
            source_field_key_sha256=row["source_field_key_sha256"],
        )
    for row in connection.execute(
        """
        SELECT dataset_id FROM old_datasets
        WHERE historical_source_record_sha256 IS NULL
        ORDER BY dataset_id
        """
    ):
        yield _issue("missing_historical_resource_evidence_hash", row[0])
    for row in connection.execute(
        """
        SELECT dataset_id, source_field_key_sha256
        FROM candidates
        WHERE linked_field = 0
          AND NOT (
            (raw_field_id IS NULL OR raw_field_id = '')
            AND EXISTS (
                SELECT 1 FROM old_datasets
                WHERE old_datasets.dataset_id = candidates.dataset_id
            )
          )
        ORDER BY dataset_id, source_field_key_sha256, output_candidate_id
        """
    ):
        yield _issue(
            "orphan_semantic_candidate_reference",
            row["dataset_id"],
            source_field_key_sha256=row["source_field_key_sha256"],
        )
    for row in connection.execute(
        """
        SELECT dataset_id, source_field_key_sha256
        FROM candidates
        WHERE evidence_sha256 IS NULL
        ORDER BY dataset_id, source_field_key_sha256, output_candidate_id
        """
    ):
        yield _issue(
            "missing_semantic_candidate_evidence_hash",
            row["dataset_id"],
            source_field_key_sha256=row["source_field_key_sha256"],
        )
    for row in connection.execute(
        """
        SELECT left_dataset_id, source_field_key_sha256
        FROM joins
        WHERE linked_field = 0
        ORDER BY left_dataset_id, source_field_key_sha256, output_join_id
        """
    ):
        yield _issue(
            "orphan_observed_join_reference",
            row["left_dataset_id"],
            source_field_key_sha256=row["source_field_key_sha256"],
        )
    for row in connection.execute(
        """
        SELECT left_dataset_id, source_field_key_sha256
        FROM joins
        WHERE evidence_sha256 IS NULL
        ORDER BY left_dataset_id, source_field_key_sha256, output_join_id
        """
    ):
        yield _issue(
            "missing_observed_join_evidence_hash",
            row["left_dataset_id"],
            source_field_key_sha256=row["source_field_key_sha256"],
        )
    for row in connection.execute(
        """
        SELECT dataset_id FROM old_datasets
        WHERE sample_rows_observed IS NULL
        ORDER BY dataset_id
        """
    ):
        yield _issue("historical_row_sample_count_unknown", row[0])
    for old in _historical_orphan_resources(connection):
        yield _issue("orphan_historical_resource_evidence", old["dataset_id"])


def _write_artifact(
    output: Path, filename: str, records: Iterable[Mapping[str, Any]]
) -> dict[str, Any]:
    path = output / filename
    file_descriptor, temporary_name = tempfile.mkstemp(
        prefix=f".{filename}.", suffix=".tmp", dir=output
    )
    os.close(file_descriptor)
    temporary_path = Path(temporary_name)
    try:
        with _JsonlGzipWriter(temporary_path) as writer:
            for record in records:
                writer.write(record)
        os.replace(temporary_path, path)
        return {"sha256": sha256_file(path), "records": writer.count}
    finally:
        if temporary_path.exists():
            temporary_path.unlink()


def build(data: Path, audit: Path, output: Path) -> dict[str, Any]:
    """Build all current resources and historical evidence without network access."""

    data_path = _resolve_data_path(Path(data))
    audit_root = _resolve_audit_root(Path(audit))
    output = Path(output)
    output.mkdir(parents=True, exist_ok=True)
    audit_receipt = _audit_receipt(audit_root)

    with tempfile.TemporaryDirectory(prefix="source-foundation-socrata-") as temp_dir:
        connection = sqlite3.connect(Path(temp_dir) / "index.sqlite3")
        connection.row_factory = sqlite3.Row
        try:
            _create_index(connection)
            current_resource_count, current_field_count, data_sha256 = _load_current(
                connection, data_path
            )
            old_dataset_count = _load_old_datasets(
                connection, audit_root / AUDIT_ARTIFACTS["datasets"]
            )
            old_field_count = _load_old_fields(connection, audit_root / AUDIT_ARTIFACTS["fields"])
            old_candidate_count = _load_old_candidates(
                connection, audit_root / AUDIT_ARTIFACTS["candidates"]
            )
            old_join_count = _load_old_joins(connection, audit_root / AUDIT_ARTIFACTS["joins"])
            binding_method_counts: Counter[str] = Counter()
            binding_status_counts: Counter[str] = Counter()
            for binding in connection.execute(
                "SELECT binding_method, binding_status FROM old_fields"
            ):
                binding_method_counts[binding["binding_method"]] += 1
                binding_status_counts[binding["binding_status"]] += 1

            resource_counters: Counter[str] = Counter()

            def resource_records() -> Iterator[dict[str, Any]]:
                for current in _current_resources(connection):
                    record, counters = _resource_row(connection, current)
                    resource_counters.update(counters)
                    yield record

            def historical_orphan_resource_records() -> Iterator[dict[str, Any]]:
                for old in _historical_orphan_resources(connection):
                    resource_counters["historical_orphan_resources"] += 1
                    yield _historical_orphan_resource_row(connection, old)

            artifacts: dict[str, dict[str, Any]] = {}
            artifacts["source-resource-ledger.jsonl.gz"] = _write_artifact(
                output, "source-resource-ledger.jsonl.gz", resource_records()
            )
            artifacts["source-historical-orphan-resource-ledger.jsonl.gz"] = _write_artifact(
                output,
                "source-historical-orphan-resource-ledger.jsonl.gz",
                historical_orphan_resource_records(),
            )

            field_counters: Counter[str] = Counter()

            def field_records() -> Iterator[dict[str, Any]]:
                for current in _current_fields(connection):
                    record = _current_field_row(connection, current)
                    field_counters["current"] += 1
                    field_counters["matched"] += int(record["historical_binding_count"] > 0)
                    field_counters["historical_evidence_hash_missing"] += int(
                        record["historical_binding_count"] > 0
                        and not record["historical_evidence_available"]
                    )
                    field_counters["missing"] += int(record["historical_binding_count"] == 0)
                    yield record
                for old in _orphan_fields(connection):
                    field_counters["orphan"] += 1
                    yield _orphan_field_row(connection, old)

            artifacts["source-field-ledger.jsonl.gz"] = _write_artifact(
                output, "source-field-ledger.jsonl.gz", field_records()
            )

            candidate_counters: Counter[str] = Counter()

            def candidate_records() -> Iterator[dict[str, Any]]:
                for row in connection.execute(
                    "SELECT * FROM candidates ORDER BY output_candidate_id"
                ):
                    record = _candidate_row(connection, row)
                    candidate_counters["orphan"] += int(record["orphan_evidence"])
                    candidate_counters["linked"] += int(not record["orphan_evidence"])
                    candidate_counters["dataset_scoped"] += int(
                        record["candidate_scope"] == "dataset"
                    )
                    candidate_counters["field_linked"] += int(record["current_field_present"])
                    yield record

            artifacts["source-semantic-candidate-refs.jsonl.gz"] = _write_artifact(
                output,
                "source-semantic-candidate-refs.jsonl.gz",
                candidate_records(),
            )

            join_counters: Counter[str] = Counter()

            def join_records() -> Iterator[dict[str, Any]]:
                for row in connection.execute("SELECT * FROM joins ORDER BY output_join_id"):
                    record = _join_row(connection, row)
                    join_counters["orphan"] += int(record["orphan_evidence"])
                    join_counters["linked"] += int(not record["orphan_evidence"])
                    yield record

            artifacts["source-observed-join-refs.jsonl.gz"] = _write_artifact(
                output, "source-observed-join-refs.jsonl.gz", join_records()
            )

            issue_counters: Counter[str] = Counter()
            issue_blocking_count = 0
            issue_review_only_count = 0

            def issue_records() -> Iterator[dict[str, Any]]:
                nonlocal issue_blocking_count, issue_review_only_count
                for record in _iter_issues(connection):
                    issue_counters[record["issue_type"]] += 1
                    if record["blocking"]:
                        issue_blocking_count += 1
                    else:
                        issue_review_only_count += 1
                    yield record

            artifacts["source-reconciliation-issues.jsonl.gz"] = _write_artifact(
                output, "source-reconciliation-issues.jsonl.gz", issue_records()
            )
        finally:
            connection.close()

    manifest: dict[str, Any] = {
        "version": CONTRACT_VERSION,
        "status": "review_required",
        "input_sha256": data_sha256,
        "inputs": {
            "data": {
                "path": data_path.name,
                "sha256": data_sha256,
                "records": current_resource_count,
            },
            "audit": audit_receipt,
        },
        "artifacts": artifacts,
        "counts": {
            "current_resources": current_resource_count,
            "resource_ledger_records": artifacts["source-resource-ledger.jsonl.gz"]["records"],
            "historical_orphan_resources": resource_counters["historical_orphan_resources"],
            "historical_orphan_resource_ledger_records": artifacts[
                "source-historical-orphan-resource-ledger.jsonl.gz"
            ]["records"],
            "current_declared_fields": current_field_count,
            "current_fields_matched_historical": field_counters["matched"],
            "current_fields_missing_historical": field_counters["missing"],
            "current_fields_matched_historical_evidence_hash_missing": field_counters[
                "historical_evidence_hash_missing"
            ],
            "orphan_historical_fields": field_counters["orphan"],
            "historical_fields_bound_total": binding_status_counts["exact"],
            "historical_fields_bound_utf8": binding_method_counts["legacy_utf8_field_name"],
            "historical_fields_bound_json_string": binding_method_counts[
                "legacy_json_string_field_name"
            ],
            "historical_fields_bound_multiple_conventions": binding_method_counts[
                "legacy_utf8_and_json_string_field_name"
            ],
            "historical_fields_unmatched": binding_status_counts["unmatched"],
            "historical_fields_ambiguous": binding_status_counts["ambiguous"],
            "historical_binding_method_counts": dict(sorted(binding_method_counts.items())),
            "historical_binding_status_counts": dict(sorted(binding_status_counts.items())),
            "historical_resources": old_dataset_count,
            "historical_fields": old_field_count,
            "historical_semantic_candidates": old_candidate_count,
            "historical_observed_joins": old_join_count,
            "semantic_candidates_linked": candidate_counters["linked"],
            "semantic_candidates_dataset_scoped": candidate_counters["dataset_scoped"],
            "semantic_candidates_current_field_linked": candidate_counters["field_linked"],
            "semantic_candidates_orphan": candidate_counters["orphan"],
            "observed_joins_linked": join_counters["linked"],
            "observed_joins_orphan": join_counters["orphan"],
            "resources_complete_structural_evidence": resource_counters["structural_complete"],
            "resources_complete_structural_and_legacy_complete": resource_counters[
                "structural_complete_legacy_status"
            ],
            "resources_partial_structural_evidence": resource_counters["structural_partial"],
            "resources_missing_structural_evidence": resource_counters["structural_missing"],
            "resources_schema_revision_uncertain": resource_counters["schema_revision_uncertain"],
            "resources_field_key_evidence_difference": resource_counters[
                "field_key_evidence_difference"
            ],
            "fields_declared_type_label_differences_not_incompatibilities": resource_counters[
                "declared_type_label_difference"
            ],
            "fields_observed_vs_declared_type_label_differences_not_incompatibilities": (
                resource_counters["observed_vs_declared_type_label_difference"]
            ),
            "fields_type_label_differences_not_incompatibilities": resource_counters[
                "declared_type_label_difference"
            ]
            + resource_counters["observed_vs_declared_type_label_difference"],
            "semantic_approved_resources": 0,
            "reconciliation_issues": sum(issue_counters.values()),
            "reconciliation_blocking_issues": issue_blocking_count,
            "reconciliation_review_only_issues": issue_review_only_count,
            "reconciliation_issue_types": dict(sorted(issue_counters.items())),
            "duplicate_current_resource_identities": 0,
            "duplicate_current_field_identities": 0,
        },
        "raw_rows_retained": False,
        "raw_pii_retained": False,
        "semantic_auto_promoted": False,
        "semantic_approved_resources": 0,
        "resource_ledger_filename": "source-resource-ledger.jsonl.gz",
        "historical_orphan_resource_ledger_filename": (
            "source-historical-orphan-resource-ledger.jsonl.gz"
        ),
        "source_identity_key": SOURCE_IDENTITY_KEY,
        "source_identity_format": f"{SOURCE_IDENTITY_PREFIX}:{{dataset_id}}",
        "field_identity": {
            "field_id": "field:{dataset_id}:{source_field_key_sha256}",
            "source_field_key_sha256": "SHA-256(API fieldName encoded as UTF-8)",
            "hash_algorithm": FIELD_KEY_HASH_ALGORITHM,
            "api_field_binding_key": "fieldName",
            "historical_source_field_key_sha256": "preserved original historical hash",
            "historical_binding_methods": {
                "legacy_utf8_field_name": FIELD_KEY_HASH_ALGORITHM,
                "legacy_json_string_field_name": LEGACY_JSON_STRING_HASH_ALGORITHM,
                "legacy_utf8_and_json_string_field_name": (
                    "both exact conventions resolve to one current API fieldName"
                ),
            },
            "candidate_join_remap_key": "resolved_current_field_key_sha256",
        },
        "coverage": {
            "fail_closed": True,
            "current_resources_exact": True,
            "resource_ledger_current_inventory_exact": True,
            "current_fields_exact": True,
            "orphan_evidence_preserved": True,
            "semantic_approval_count": 0,
            "valid": False,
            "reason": "historical_source_evidence_and_semantic_approval_require_review",
        },
        "policies": {
            "metadata_labels_untrusted": True,
            "metadata_descriptions_untrusted": True,
            "semantic_candidates_review_only": True,
            "observed_joins_review_only": True,
            "schema_revision_match_not_proof_of_unchanged_semantics": True,
            "no_network": True,
        },
    }
    manifest_path = output / "manifest.json"
    manifest_descriptor, temporary_manifest_name = tempfile.mkstemp(
        prefix=".manifest.", suffix=".tmp", dir=output
    )
    os.close(manifest_descriptor)
    temporary_manifest_path = Path(temporary_manifest_name)
    try:
        temporary_manifest_path.write_text(canonical_json_dumps(manifest) + "\n", encoding="utf-8")
        os.replace(temporary_manifest_path, manifest_path)
    finally:
        if temporary_manifest_path.exists():
            temporary_manifest_path.unlink()
    return manifest


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, required=True)
    parser.add_argument("--audit", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    print(canonical_json_dumps(build(args.data, args.audit, args.output)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
