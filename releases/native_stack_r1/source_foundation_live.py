#!/usr/bin/env python3
"""Bounded, resumable live Socrata value-profile evidence collection.

This release-owned runner deliberately keeps the source layer narrow.  It
uses the P07 ``ManagedHttpClient`` for every request, reads only bounded JSON
responses, and removes P07's temporary spool as soon as the response has been
reduced to safe aggregate evidence.  It does not infer meaning, units, grain,
or identifier semantics from names or values.
"""

from __future__ import annotations

import argparse
import asyncio
import copy
import gzip
import hashlib
import json
import math
import os
import re
import tempfile
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field as dataclass_field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from cpdi_contracts import (
    FetchRequest,
    HostPolicy,
    RunContext,
    canonical_json_dumps,
    canonical_json_hash,
    fetch_request_fingerprint,
    utc_now,
)
from cpdi_ingest import FetchedResponse, HostPolicyRegistry, ManagedHttpClient

SOURCE_SYSTEM_ID = "socrata-www-datos-gov-co"
HOST = "www.datos.gov.co"
HOST_POLICY_ID = "socrata-www-datos-gov-co-v1"
WINDOW_LIMIT = 20
MAX_RESPONSE_BYTES = 2 * 1024 * 1024
MAX_ATTEMPTS = 2
SAMPLE_SELECT = ":*, *"
SAMPLE_ORDER = ":id ASC"
VALUE_PROFILE_SCHEMA = "source-foundation-value-profile/1"
CHECKPOINT_SCHEMA = "source-foundation-checkpoint/1"
ERROR_SCHEMA = "source-foundation-errors/1"
MANIFEST_SCHEMA = "source-foundation-live-manifest/1"
RETRY_SCHEMA = "source-foundation-retry-receipt/1"

LIVE_DATASET_IDS = (
    "3mr9-57sy",
    "5gmy-ge7j",
    "64r8-vxxz",
    "7ukm-gc2c",
    "qyik-pnfk",
    "r2ve-zvce",
    "tq63-itzr",
)

_DATASET_ID_RE = re.compile(r"^[a-z0-9]{4}-[a-z0-9]{4}$")
_SAFE_CODE_RE = re.compile(r"[^A-Z0-9_.-]+")
_SAFE_CACHED_CONTENTS = frozenset({"cardinality", "count", "non_null", "null"})
_REVISION_KEY_PARTS = frozenset(
    {
        "checksum",
        "created",
        "lastmodified",
        "metadataupdated",
        "published",
        "revision",
        "timestamp",
        "updated",
        "version",
    }
)


def _now_iso() -> str:
    return utc_now().isoformat()


def _safe_code(error: BaseException) -> str:
    code = getattr(error, "code", None)
    if not code:
        to_error_detail = getattr(error, "to_error_detail", None)
        if callable(to_error_detail):
            try:
                code = getattr(to_error_detail(), "code", None)
            except Exception:
                code = None
    candidate = str(code or type(error).__name__).upper()
    candidate = _SAFE_CODE_RE.sub("_", candidate).strip("_")
    return candidate[:100] or "UNKNOWN_ERROR"


def _safe_retry_details(error: BaseException) -> dict[str, int | float]:
    to_error_detail = getattr(error, "to_error_detail", None)
    if not callable(to_error_detail):
        return {}
    try:
        detail = to_error_detail()
    except Exception:
        return {}
    raw_details = getattr(detail, "details", None)
    if not isinstance(raw_details, Mapping):
        return {}
    status_code = raw_details.get("status_code")
    attempt = raw_details.get("attempt")
    retry_after = raw_details.get("retry_after_seconds")
    if (
        isinstance(status_code, bool)
        or not isinstance(status_code, int)
        or status_code < 100
        or status_code > 599
        or isinstance(attempt, bool)
        or not isinstance(attempt, int)
        or attempt < 1
        or isinstance(retry_after, bool)
        or not isinstance(retry_after, (int, float))
        or not math.isfinite(float(retry_after))
        or retry_after < 0
    ):
        return {}
    return {
        "status_code": status_code,
        "attempt": attempt,
        "retry_after_seconds": float(retry_after),
    }


def _file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _atomic_write_bytes(path: Path, payload: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(
        mode="wb", dir=path.parent, prefix=f".{path.name}.", suffix=".part", delete=False
    ) as temporary:
        temporary.write(payload)
        temporary.flush()
        os.fsync(temporary.fileno())
        temporary_name = temporary.name
    os.replace(temporary_name, path)


def _atomic_write_json(path: Path, value: Any) -> None:
    _atomic_write_bytes(path, (canonical_json_dumps(value) + "\n").encode("utf-8"))


def _atomic_write_jsonl_gzip(path: Path, records: Sequence[Mapping[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary_name: str | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="wb", dir=path.parent, prefix=f".{path.name}.", suffix=".part", delete=False
        ) as raw:
            temporary_name = raw.name
            with gzip.GzipFile(fileobj=raw, mode="wb", mtime=0) as compressed:
                for record in records:
                    compressed.write((canonical_json_dumps(record) + "\n").encode("utf-8"))
            raw.flush()
            os.fsync(raw.fileno())
        os.replace(temporary_name, path)
        temporary_name = None
    finally:
        if temporary_name is not None:
            Path(temporary_name).unlink(missing_ok=True)


def _read_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as error:
        raise ValueError("JSON_INPUT_INVALID") from error


def _non_negative_int(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value if value >= 0 else None
    if isinstance(value, str) and value.isascii() and value.isdigit():
        return int(value)
    return None


def _sha256_text(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _value_kind(value: Any) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, int):
        return "integer"
    if isinstance(value, float):
        return "number"
    if isinstance(value, str):
        return "string"
    if isinstance(value, list):
        return "array"
    if isinstance(value, Mapping):
        return "object"
    return "other"


def _shape_bucket(value: Any) -> str:
    if value is None:
        return "null"
    if isinstance(value, str):
        length = len(value)
        if length == 0:
            return "string:empty"
        if length <= 8:
            return "string:1-8"
        if length <= 32:
            return "string:9-32"
        if length <= 128:
            return "string:33-128"
        return "string:129+"
    if isinstance(value, (list, Mapping)):
        length = len(value)
        if length == 0:
            return f"{_value_kind(value)}:empty"
        if length <= 4:
            return f"{_value_kind(value)}:1-4"
        if length <= 16:
            return f"{_value_kind(value)}:5-16"
        return f"{_value_kind(value)}:17+"
    return _value_kind(value)


def _distinct_key(value: Any) -> str:
    # This key exists only in transient process memory.  It is never written
    # to a receipt, and :id values are never individually hashed or emitted.
    return canonical_json_dumps(value)


def _response_summary(response: FetchedResponse) -> dict[str, Any]:
    return {
        "body_sha256": response.sha256.hex_digest,
        "content_type": response.detected_content_type,
        "size_bytes": response.size_bytes,
        "status_code": response.observation.status_code,
    }


@dataclass(frozen=True)
class _SafeFetchFailure(Exception):
    safe_code: str
    request_sha256: str
    status_code: int | None = None
    body_sha256: str | None = None
    size_bytes: int | None = None
    safe_details: dict[str, int | float] = dataclass_field(default_factory=dict)
    deferred_until: str | None = None
    retry_after: float | None = None

    def __post_init__(self) -> None:
        Exception.__init__(self, self.safe_code)

    def as_dict(self, dataset_id: str, stage: str) -> dict[str, Any]:
        result: dict[str, Any] = {
            "dataset_id": dataset_id,
            "stage": stage,
            "safe_code": self.safe_code,
            "request_sha256": self.request_sha256,
        }
        if self.status_code is not None:
            result["status_code"] = self.status_code
        if self.body_sha256 is not None:
            result["body_sha256"] = self.body_sha256
        if self.size_bytes is not None:
            result["size_bytes"] = self.size_bytes
        if self.safe_details:
            result["details"] = dict(self.safe_details)
        if self.deferred_until is not None:
            result["deferred_until"] = self.deferred_until
        if self.retry_after is not None:
            result["retry_after"] = self.retry_after
        return result


def _failure_from_exception(
    error: BaseException,
    request_sha256: str,
    now_utc: Callable[[], datetime],
) -> _SafeFetchFailure:
    safe_code = _safe_code(error)
    safe_details = _safe_retry_details(error)
    retry_after = safe_details.get("retry_after_seconds")
    deferred_until = None
    if safe_code == "HTTP_RETRY_DEFERRED" and isinstance(retry_after, float):
        deferred_until = (now_utc() + timedelta(seconds=retry_after)).isoformat()
    status_code = safe_details.get("status_code")
    return _SafeFetchFailure(
        safe_code,
        request_sha256,
        status_code=status_code if isinstance(status_code, int) else None,
        safe_details=safe_details,
        deferred_until=deferred_until,
        retry_after=retry_after if isinstance(retry_after, float) else None,
    )


@dataclass(frozen=True)
class _JsonResult:
    payload: Any
    response: dict[str, Any]


class _WallClock:
    def now_utc(self):
        return utc_now()


class RetryWaitRecorder:
    """P07 sleep hook retaining only bounded retry/wait receipt facts."""

    def __init__(self) -> None:
        self.events: list[dict[str, Any]] = []
        self._context: dict[str, str] | None = None
        self._checkpoint_callback: Callable[[], None] | None = None

    def bind(
        self,
        *,
        dataset_id: str,
        stage: str,
        request_sha256: str,
        checkpoint_callback: Callable[[], None] | None = None,
    ) -> None:
        self._context = {
            "dataset_id": dataset_id,
            "stage": stage,
            "request_sha256": request_sha256,
        }
        self._checkpoint_callback = checkpoint_callback

    def unbind(self) -> None:
        self._context = None
        self._checkpoint_callback = None

    async def __call__(self, delay_seconds: float) -> None:
        if self._context is not None:
            self.events.append(
                {
                    "schema_version": RETRY_SCHEMA,
                    **self._context,
                    "delay_seconds": round(max(0.0, float(delay_seconds)), 6),
                    "safe_code": "MANAGED_RETRY_WAIT",
                    "wait_kind": "unclassified_throttle_or_retry",
                    "observed_at": _now_iso(),
                }
            )
            if self._checkpoint_callback is not None:
                self._checkpoint_callback()
        await asyncio.sleep(delay_seconds)


def socrata_host_policy() -> HostPolicy:
    return HostPolicy(
        host_policy_id=HOST_POLICY_ID,
        allowed_schemes={"https"},
        allowed_hosts={HOST},
        allowed_redirect_hosts=set(),
        allowed_methods={"GET"},
        retryable_methods={"GET"},
        max_concurrency=1,
        requests_per_second=1000.0,
        burst=1000,
        connect_timeout_seconds=15.0,
        read_timeout_seconds=45.0,
        max_response_bytes=MAX_RESPONSE_BYTES,
        retryable_status_codes={429, 500, 502, 503, 504},
        max_attempts=MAX_ATTEMPTS,
        user_agent="cpdi-native-stack/source-foundation-live/1.0",
    )


def _metadata_path(dataset_id: str) -> str:
    return f"/api/views/{dataset_id}"


def _data_path(dataset_id: str) -> str:
    return f"/resource/{dataset_id}.json"


def _source_identity(dataset_id: str) -> str:
    return f"{HOST}:{dataset_id}"


def _safe_revision_markers(payload: Mapping[str, Any]) -> tuple[list[str], str | None]:
    candidates: dict[str, Any] = {}
    containers: list[Mapping[str, Any]] = [payload]
    for key in ("metadata", "resource", "view"):
        value = payload.get(key)
        if isinstance(value, Mapping):
            containers.append(value)
    for container in containers:
        for key, value in container.items():
            normalized = str(key).casefold().replace("_", "").replace("-", "")
            if not any(part in normalized for part in _REVISION_KEY_PARTS):
                continue
            if isinstance(value, (str, int, float, bool)) or value is None:
                candidates[str(key)] = value
    if not candidates:
        return [], None
    marker_keys = sorted(candidates)
    return marker_keys, canonical_json_hash(candidates)


def _metadata_fields(payload: Mapping[str, Any]) -> list[dict[str, Any]]:
    raw_columns = payload.get("columns")
    if not isinstance(raw_columns, list):
        return []
    fields: list[dict[str, Any]] = []
    seen_keys: set[str] = set()
    for raw_column in raw_columns:
        if not isinstance(raw_column, Mapping):
            continue
        raw_name = raw_column.get("fieldName")
        if not isinstance(raw_name, str) or not raw_name:
            raise ValueError("METADATA_COLUMN_FIELD_KEY_MISSING")
        if raw_name in seen_keys:
            raise ValueError("METADATA_DUPLICATE_FIELD_KEY")
        seen_keys.add(raw_name)
        raw_type = raw_column.get("dataTypeName")
        if not isinstance(raw_type, str) or not raw_type:
            raw_type = raw_column.get("type")
        if not isinstance(raw_type, str) or not raw_type:
            raw_type = "unknown"
        position = _non_negative_int(raw_column.get("position"))
        raw_cache = raw_column.get("cachedContents")
        safe_cache: dict[str, int] = {}
        if isinstance(raw_cache, Mapping):
            for key in _SAFE_CACHED_CONTENTS:
                number = _non_negative_int(raw_cache.get(key))
                if number is not None:
                    safe_cache[key] = number
        fields.append(
            {
                "field_key_utf8sha256": _sha256_text(raw_name),
                "field_name": raw_name,
                "declared_type": raw_type,
                "position": position,
                "cached_contents": safe_cache,
            }
        )
    return sorted(
        fields,
        key=lambda item: (
            item["position"] is None,
            item["position"] or 0,
            item["field_name"],
        ),
    )


def _parse_metadata(dataset_id: str, payload: Any, response: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(payload, Mapping):
        raise ValueError("METADATA_RESPONSE_SHAPE_INVALID")
    if payload.get("id") != dataset_id:
        raise ValueError("METADATA_RESPONSE_DATASET_ID_MISMATCH")
    fields = _metadata_fields(payload)
    schema_basis = [
        {
            "field_key_utf8sha256": field["field_key_utf8sha256"],
            "declared_type": field["declared_type"],
            "position": field["position"],
        }
        for field in fields
    ]
    schema_hash = canonical_json_hash(schema_basis)
    marker_keys, marker_hash = _safe_revision_markers(payload)
    marker_available = marker_hash is not None
    revision_hash = canonical_json_hash(
        {
            "body_sha256": None if marker_available else response["body_sha256"],
            "marker_sha256": marker_hash,
            "schema_sha256": schema_hash,
        }
    )
    return {
        "dataset_id": dataset_id,
        "response_dataset_id": payload["id"],
        "response": response,
        "revision": {
            "marker_keys": marker_keys,
            "marker_sha256": marker_hash,
            "marker_available": marker_available,
            "schema_sha256": schema_hash,
            "revision_sha256": revision_hash,
        },
        "schema": {
            "field_count": len(fields),
            "fields": fields,
            "schema_sha256": schema_hash,
        },
    }


def _parse_count(payload: Any, response: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(payload, list) or len(payload) != 1 or not isinstance(payload[0], Mapping):
        raise ValueError("COUNT_RESPONSE_SHAPE_INVALID")
    count = _non_negative_int(payload[0].get("count"))
    if count is None:
        raise ValueError("COUNT_RESPONSE_VALUE_INVALID")
    return {"row_count": count, "response": response}


def _sample_profile(
    payload: Any, schema_fields: Sequence[Mapping[str, Any]], *, row_limit: int = WINDOW_LIMIT
) -> dict[str, Any]:
    if not isinstance(payload, list):
        raise ValueError("SAMPLE_RESPONSE_SHAPE_INVALID")
    if len(payload) > row_limit:
        raise ValueError("SAMPLE_RESPONSE_ROW_LIMIT_EXCEEDED")
    if any(not isinstance(row, Mapping) for row in payload):
        raise ValueError("SAMPLE_ROW_OBJECT_REQUIRED")
    field_names = {str(field["field_name"]) for field in schema_fields}
    rows = [row for row in payload if isinstance(row, Mapping)]
    for row in rows:
        field_names.update(str(key) for key in row)
    counts: dict[str, int] = Counter()
    null_counts: dict[str, int] = Counter()
    present_counts: dict[str, int] = Counter()
    explicit_null_counts: dict[str, int] = Counter()
    type_counts: dict[str, Counter[str]] = {}
    shape_counts: dict[str, Counter[str]] = {}
    distinct_values: dict[str, set[str]] = {}
    for field_name in sorted(field_names):
        type_counts[field_name] = Counter()
        shape_counts[field_name] = Counter()
        distinct_values[field_name] = set()
    for row in payload:
        if not isinstance(row, Mapping):
            field_name = "$row"
            field_names.add(field_name)
            counts[field_name] += 1
            type_counts.setdefault(field_name, Counter())["other"] += 1
            shape_counts.setdefault(field_name, Counter())["other"] += 1
            distinct_values.setdefault(field_name, set()).add(_distinct_key(row))
            continue
        for field_name in sorted(field_names):
            value = row.get(field_name)
            if field_name in row:
                present_counts[field_name] += 1
                if value is None:
                    explicit_null_counts[field_name] += 1
            counts[field_name] += 1
            kind = _value_kind(value)
            type_counts.setdefault(field_name, Counter())[kind] += 1
            shape_counts.setdefault(field_name, Counter())[_shape_bucket(value)] += 1
            if value is None:
                null_counts[field_name] += 1
            else:
                distinct_values.setdefault(field_name, set()).add(_distinct_key(value))
    field_profiles: list[dict[str, Any]] = []
    for field_name in sorted(field_names):
        field_profiles.append(
            {
                "field_name": field_name,
                "sample_count": counts.get(field_name, 0),
                "null_count": null_counts.get(field_name, 0),
                "present_count": present_counts.get(field_name, 0),
                "absent_count": len(rows) - present_counts.get(field_name, 0),
                "explicit_null_count": explicit_null_counts.get(field_name, 0),
                "non_null_count": counts.get(field_name, 0) - null_counts.get(field_name, 0),
                "typecounts": dict(sorted(type_counts.get(field_name, Counter()).items())),
                "shape_profile": dict(sorted(shape_counts.get(field_name, Counter()).items())),
                "distinct_count": len(distinct_values.get(field_name, set())),
            }
        )
    return {
        "sample_count": len(payload),
        "field_profiles": field_profiles,
        "row_shape": {
            "mapping_rows": len(rows),
            "non_mapping_rows": len(payload) - len(rows),
        },
    }


def _load_historical_counts(
    path: Path, dataset_ids: Sequence[str]
) -> tuple[dict[str, dict[str, Any]], str]:
    payload = _read_json(path)
    if not isinstance(payload, Mapping) or not isinstance(payload.get("records"), list):
        raise ValueError("HISTORICAL_RECEIPT_SHAPE_INVALID")
    records: dict[str, dict[str, Any]] = {}
    for raw_record in payload["records"]:
        if not isinstance(raw_record, Mapping):
            continue
        dataset_id = raw_record.get("dataset_id")
        total_rows = _non_negative_int(raw_record.get("total_rows"))
        if (
            not isinstance(dataset_id, str)
            or total_rows is None
            or raw_record.get("status") != "presence_profile_complete"
        ):
            continue
        body_sha256 = raw_record.get("body_sha256")
        if not isinstance(body_sha256, str) or not re.fullmatch(r"[0-9a-f]{64}", body_sha256):
            continue
        records[dataset_id] = {
            "row_count": total_rows,
            "body_sha256": body_sha256,
            "observed_at": raw_record.get("observed_at")
            if isinstance(raw_record.get("observed_at"), str)
            else None,
        }
    missing = [dataset_id for dataset_id in dataset_ids if dataset_id not in records]
    if missing:
        raise ValueError("HISTORICAL_RECEIPT_MISSING_DATASET")
    return records, _file_sha256(path)


def _config_payload() -> dict[str, Any]:
    return {
        "host": HOST,
        "host_policy_id": HOST_POLICY_ID,
        "max_attempts": MAX_ATTEMPTS,
        "max_response_bytes": MAX_RESPONSE_BYTES,
        "sample_order": SAMPLE_ORDER,
        "sample_select": SAMPLE_SELECT,
        "window_limit": WINDOW_LIMIT,
        "metadata_endpoint": "/api/views/{dataset_id}",
        "data_endpoint": "/resource/{dataset_id}.json",
        "transport": "P07 ManagedHttpClient",
    }


class SourceFoundationLiveRunner:
    """Run bounded profiles for explicit dataset IDs using P07 only."""

    def __init__(
        self,
        *,
        client: ManagedHttpClient,
        output_dir: Path,
        historical_receipt: Path | None,
        dataset_ids: Sequence[str],
        retry_failures: bool = False,
        retry_recorder: RetryWaitRecorder | None = None,
        now_utc: Callable[[], datetime] | None = None,
    ) -> None:
        normalized = tuple(dataset_ids)
        if not normalized or any(not _DATASET_ID_RE.fullmatch(value) for value in normalized):
            raise ValueError("EXPLICIT_DATASET_IDS_REQUIRED")
        if len(set(normalized)) != len(normalized):
            raise ValueError("DUPLICATE_DATASET_ID")
        self.client = client
        self.output_dir = Path(output_dir).resolve(strict=False)
        self.historical_receipt = (
            Path(historical_receipt).resolve(strict=False) if historical_receipt else None
        )
        self.dataset_ids = normalized
        self.retry_failures = retry_failures
        self.retry_recorder = retry_recorder
        self._now_utc = now_utc or utc_now
        self.scratch_dir = self.output_dir / ".scratch"
        self.checkpoint_path = self.output_dir / "checkpoint.json"
        self._checkpoint: dict[str, Any] | None = None
        self._historical: dict[str, dict[str, Any]] = {}
        self._source_receipt_sha256 = ""
        self._input_sha256 = ""
        config = _config_payload()
        if self.historical_receipt is None:
            config["count_strategy"] = "fresh_before_samples"
        self._configuration_sha256 = canonical_json_hash(config)
        self._retry_event_index = 0

    def _timestamp(self) -> str:
        return self._now_utc().isoformat()

    def _initialize_checkpoint(self) -> None:
        if self.historical_receipt is not None:
            self._historical, self._source_receipt_sha256 = _load_historical_counts(
                self.historical_receipt, self.dataset_ids
            )
        else:
            self._historical = {}
            self._source_receipt_sha256 = canonical_json_hash({"historical_receipt": None})
        input_payload = {
            "configuration_sha256": self._configuration_sha256,
            "dataset_ids": list(self.dataset_ids),
            "source_receipt_sha256": self._source_receipt_sha256,
        }
        self._input_sha256 = canonical_json_hash(input_payload)
        self.output_dir.mkdir(parents=True, exist_ok=True)
        self.scratch_dir.mkdir(parents=True, exist_ok=True)
        if self.checkpoint_path.exists():
            checkpoint = _read_json(self.checkpoint_path)
            if not isinstance(checkpoint, Mapping):
                raise ValueError("CHECKPOINT_SHAPE_INVALID")
            if (
                checkpoint.get("input_sha256") != self._input_sha256
                or checkpoint.get("configuration_sha256") != self._configuration_sha256
                or checkpoint.get("dataset_ids") != list(self.dataset_ids)
            ):
                raise ValueError("CHECKPOINT_INPUT_MISMATCH")
            raw_datasets = checkpoint.get("datasets")
            if not isinstance(raw_datasets, Mapping):
                raise ValueError("CHECKPOINT_DATASETS_INVALID")
            self._checkpoint = dict(checkpoint)
            self._checkpoint["datasets"] = dict(raw_datasets)
            self._checkpoint.setdefault("retry_receipts", [])
        else:
            self._checkpoint = {
                "schema_version": CHECKPOINT_SCHEMA,
                "input_sha256": self._input_sha256,
                "configuration_sha256": self._configuration_sha256,
                "source_receipt_sha256": self._source_receipt_sha256,
                "dataset_ids": list(self.dataset_ids),
                "datasets": {},
                "retry_receipts": [],
                "updated_at": self._timestamp(),
            }
        if self._checkpoint is None:
            raise RuntimeError("CHECKPOINT_NOT_INITIALIZED")
        datasets = self._checkpoint["datasets"]
        for dataset_id in self.dataset_ids:
            if dataset_id not in datasets or not isinstance(datasets[dataset_id], Mapping):
                datasets[dataset_id] = {
                    "status": "pending",
                    "attempts": [],
                    "sample_sets": {},
                }
            state = datasets[dataset_id]
            record = state.get("record") if isinstance(state, Mapping) else None
            if isinstance(record, dict):
                warnings = record.setdefault("warnings", [])
                if (
                    "HISTORICAL_COUNT_REUSED_FOR_OFFSETS" in warnings
                    and "HISTORICAL_OFFSETS_NOT_EXACT_CURRENT_TAIL" not in warnings
                ):
                    warnings.append("HISTORICAL_OFFSETS_NOT_EXACT_CURRENT_TAIL")
        self._persist_checkpoint()

    def _persist_checkpoint(self) -> None:
        if self._checkpoint is None:
            raise RuntimeError("CHECKPOINT_NOT_INITIALIZED")
        self._checkpoint["updated_at"] = self._timestamp()
        _atomic_write_json(self.checkpoint_path, self._checkpoint)

    def _state(self, dataset_id: str) -> dict[str, Any]:
        if self._checkpoint is None:
            raise RuntimeError("CHECKPOINT_NOT_INITIALIZED")
        value = self._checkpoint["datasets"][dataset_id]
        if not isinstance(value, dict):
            value = dict(value)
            self._checkpoint["datasets"][dataset_id] = value
        return value

    def _sync_retry_receipts(self) -> None:
        if self.retry_recorder is None or self._checkpoint is None:
            return
        events = self.retry_recorder.events
        if self._retry_event_index < len(events):
            self._checkpoint["retry_receipts"].extend(
                copy.deepcopy(events[self._retry_event_index :])
            )
            self._retry_event_index = len(events)

    def _checkpoint_retry_receipt(self) -> None:
        self._sync_retry_receipts()
        self._persist_checkpoint()

    def _request(
        self,
        *,
        dataset_id: str,
        stage: str,
        path: str,
        query: Sequence[tuple[str, str]],
        request_part: str,
    ) -> FetchRequest:
        return FetchRequest(
            source_system_id=SOURCE_SYSTEM_ID,
            asset_id=f"source-foundation-{dataset_id}",
            url=f"https://{HOST}{path}",
            method="GET",
            query=list(query),
            headers={"Accept": "application/json"},
            host_policy_id=HOST_POLICY_ID,
            expected_content_types=["application/json"],
            max_response_bytes=MAX_RESPONSE_BYTES,
            idempotency_key=f"source-foundation-{dataset_id}-{stage}-{request_part}",
        )

    def _context(self, request: FetchRequest) -> RunContext:
        token = self._input_sha256[:24]
        return RunContext(
            trace_id=f"source-foundation-{token}",
            pipeline_run_id=f"source-foundation-{token}",
            package_id="P25",
            idempotency_key=request.idempotency_key,
            requested_by="source-foundation-live",
            dry_run=False,
        )

    def _attempt_started(self, dataset_id: str, stage: str, request_sha256: str) -> dict[str, Any]:
        state = self._state(dataset_id)
        attempts = state.setdefault("attempts", [])
        attempt_number = (
            sum(1 for attempt in attempts if attempt.get("request_sha256") == request_sha256) + 1
        )
        entry: dict[str, Any] = {
            "dataset_id": dataset_id,
            "stage": stage,
            "request_sha256": request_sha256,
            "attempt": attempt_number,
            "status": "started",
            "started_at": self._timestamp(),
        }
        attempts.append(entry)
        self._persist_checkpoint()
        return entry

    def _attempt_finished(
        self,
        entry: dict[str, Any],
        *,
        status: str,
        response: dict[str, Any] | None = None,
        safe_code: str | None = None,
        failure: _SafeFetchFailure | None = None,
        scratch_removed: bool,
    ) -> None:
        entry["status"] = status
        entry["finished_at"] = self._timestamp()
        entry["scratch_removed"] = scratch_removed
        if response is not None:
            entry.update(
                {
                    "body_sha256": response["body_sha256"],
                    "size_bytes": response["size_bytes"],
                    "status_code": response["status_code"],
                }
            )
        if failure is not None:
            entry["safe_code"] = failure.safe_code
            if failure.safe_details:
                entry["details"] = dict(failure.safe_details)
            if failure.deferred_until is not None:
                entry["deferred_until"] = failure.deferred_until
            if failure.retry_after is not None:
                entry["retry_after"] = failure.retry_after
        elif safe_code is not None:
            entry["safe_code"] = safe_code
        self._sync_retry_receipts()
        self._persist_checkpoint()

    async def _fetch_json(
        self,
        *,
        dataset_id: str,
        stage: str,
        request: FetchRequest,
        parser: Any,
    ) -> _JsonResult:
        request_sha256 = fetch_request_fingerprint(request).hex_digest
        attempt = self._attempt_started(dataset_id, stage, request_sha256)
        if self.retry_recorder is not None:
            self.retry_recorder.bind(
                dataset_id=dataset_id,
                stage=stage,
                request_sha256=request_sha256,
                checkpoint_callback=self._checkpoint_retry_receipt,
            )
        fetched: FetchedResponse | None = None
        try:
            async with asyncio.timeout(120):
                fetched = await self.client.fetch(request, self._context(request))
            response = _response_summary(fetched)
            if fetched.classification == "empty":
                raise _SafeFetchFailure(
                    "EMPTY_RESPONSE",
                    request_sha256,
                    response["status_code"],
                    response["body_sha256"],
                    response["size_bytes"],
                )
            if fetched.classification == "error_body" or response["status_code"] >= 400:
                raise _SafeFetchFailure(
                    "HTTP_ERROR_BODY",
                    request_sha256,
                    response["status_code"],
                    response["body_sha256"],
                    response["size_bytes"],
                )
            if fetched.classification != "expected_data":
                raise _SafeFetchFailure(
                    "UNSUPPORTED_RESPONSE",
                    request_sha256,
                    response["status_code"],
                    response["body_sha256"],
                    response["size_bytes"],
                )
            try:
                payload = json.loads(fetched.local_spool_path.read_text(encoding="utf-8"))
            except (OSError, UnicodeError, json.JSONDecodeError) as error:
                raise _SafeFetchFailure(
                    "JSON_RESPONSE_INVALID",
                    request_sha256,
                    response["status_code"],
                    response["body_sha256"],
                    response["size_bytes"],
                ) from error
            try:
                parsed = parser(payload, response)
            except _SafeFetchFailure:
                raise
            except Exception as error:
                safe_parse_code = (
                    str(error.args[0])
                    if error.args and isinstance(error.args[0], str)
                    else "RESPONSE_SHAPE_INVALID"
                )
                safe_parse_code = _safe_code(
                    type("SafeParseError", (), {"code": safe_parse_code})()
                )
                raise _SafeFetchFailure(
                    safe_parse_code,
                    request_sha256,
                    response["status_code"],
                    response["body_sha256"],
                    response["size_bytes"],
                ) from error
            self._attempt_finished(
                attempt,
                status="succeeded",
                response=response,
                scratch_removed=False,
                safe_code=None,
            )
            return _JsonResult(parsed, response)
        except _SafeFetchFailure as failure:
            self._sync_retry_receipts()
            self._attempt_finished(
                attempt,
                status="failed",
                response=(
                    {
                        "body_sha256": failure.body_sha256,
                        "size_bytes": failure.size_bytes,
                        "status_code": failure.status_code,
                    }
                    if failure.body_sha256 is not None
                    else None
                ),
                failure=failure,
                scratch_removed=False,
            )
            raise
        except Exception as error:
            self._sync_retry_receipts()
            failure = _failure_from_exception(error, request_sha256, self._now_utc)
            self._attempt_finished(
                attempt,
                status="failed",
                failure=failure,
                scratch_removed=False,
            )
            raise failure from error
        finally:
            if self.retry_recorder is not None:
                self.retry_recorder.unbind()
            if fetched is not None:
                fetched.local_spool_path.unlink(missing_ok=True)
            self._remove_scratch_parts()
            # The final attempt receipt is updated after the spool is removed.
            if attempt.get("status") in {"succeeded", "failed"}:
                attempt["scratch_removed"] = True
                self._sync_retry_receipts()
                self._persist_checkpoint()

    def _remove_scratch_parts(self) -> None:
        if not self.scratch_dir.exists():
            return
        for path in self.scratch_dir.glob("*.part"):
            if path.is_file() or path.is_symlink():
                path.unlink(missing_ok=True)

    async def _ensure_metadata(
        self, dataset_id: str, stage: str, state: dict[str, Any]
    ) -> dict[str, Any]:
        cached_key = "metadata_before" if stage == "metadata_before" else "metadata_after"
        cached = state.get(cached_key)
        if isinstance(cached, Mapping):
            return dict(cached)
        request = self._request(
            dataset_id=dataset_id,
            stage=stage,
            path=_metadata_path(dataset_id),
            query=[],
            request_part="revision",
        )
        result = await self._fetch_json(
            dataset_id=dataset_id,
            stage=stage,
            request=request,
            parser=lambda payload, response: _parse_metadata(dataset_id, payload, response),
        )
        state[cached_key] = result.payload
        self._persist_checkpoint()
        return result.payload

    async def _ensure_count(
        self, dataset_id: str, state: dict[str, Any], *, before_samples: bool = False
    ) -> dict[str, Any]:
        cache_key = "initial_fresh_count" if before_samples else "fresh_count"
        stage = "count_before_samples" if before_samples else "count_after_revision"
        cached = state.get(cache_key)
        if isinstance(cached, Mapping):
            return dict(cached)
        request = self._request(
            dataset_id=dataset_id,
            stage=stage,
            path=_data_path(dataset_id),
            query=[("$select", "count(*) AS count"), ("$limit", "1")],
            request_part="initial" if before_samples else "revision-change",
        )
        result = await self._fetch_json(
            dataset_id=dataset_id,
            stage=stage,
            request=request,
            parser=_parse_count,
        )
        state[cache_key] = result.payload
        self._persist_checkpoint()
        return result.payload

    @staticmethod
    def _window_offsets(row_count: int | None, window_limit: int = WINDOW_LIMIT) -> dict[str, int]:
        if row_count is None:
            return {"start": 0, "middle": 0, "tail": 0}
        return {
            "start": 0,
            "middle": max(0, row_count // 2 - window_limit // 2),
            "tail": max(0, row_count - window_limit),
        }

    def _sample_options(
        self, dataset_id: str, metadata: Mapping[str, Any]
    ) -> tuple[list[str] | None, int, str]:
        return None, WINDOW_LIMIT, SAMPLE_SELECT

    async def _ensure_samples(
        self,
        dataset_id: str,
        state: dict[str, Any],
        *,
        set_key: str,
        row_count: int | None,
        metadata: Mapping[str, Any],
    ) -> dict[str, Any]:
        sample_sets = state.setdefault("sample_sets", {})
        sample_set = sample_sets.setdefault(set_key, {"windows": {}, "physical": {}})
        windows = sample_set.setdefault("windows", {})
        physical = sample_set.setdefault("physical", {})
        selected_fields, window_limit, select = self._sample_options(dataset_id, metadata)
        offsets = self._window_offsets(row_count, window_limit)
        schema_fields = metadata.get("schema", {}).get("fields", [])
        if selected_fields is not None:
            schema_fields = [
                field for field in schema_fields if field["field_name"] in selected_fields
            ]
        for label in ("start", "middle", "tail"):
            offset = offsets[label]
            query = [
                ("$select", select),
                ("$order", SAMPLE_ORDER),
                ("$limit", str(window_limit)),
                ("$offset", str(offset)),
            ]
            request = self._request(
                dataset_id=dataset_id,
                stage=f"sample_{set_key}",
                path=_data_path(dataset_id),
                query=query,
                request_part=f"{set_key}-{offset}",
            )
            request_sha256 = fetch_request_fingerprint(request).hex_digest
            existing = windows.get(label)
            if (
                isinstance(existing, Mapping)
                and existing.get("request_sha256") == request_sha256
                and existing.get("status") in {"complete", "reused"}
            ):
                continue
            reused = physical.get(request_sha256)
            if isinstance(reused, Mapping) and reused.get("status") == "complete":
                windows[label] = {
                    "status": "reused",
                    "name": label,
                    "offset": offset,
                    "limit": window_limit,
                    "request_sha256": request_sha256,
                    "body_sha256": reused["body_sha256"],
                    "sample_count": reused["profile"]["sample_count"],
                    "field_profiles": copy.deepcopy(reused["profile"]["field_profiles"]),
                    "row_shape": copy.deepcopy(reused["profile"]["row_shape"]),
                }
                self._persist_checkpoint()
                continue
            result = await self._fetch_json(
                dataset_id=dataset_id,
                stage=f"sample_{set_key}",
                request=request,
                parser=lambda payload, response, fields=schema_fields: _sample_profile(
                    payload, fields, row_limit=window_limit
                ),
            )
            physical[request_sha256] = {
                "status": "complete",
                "body_sha256": result.response["body_sha256"],
                "profile": result.payload,
            }
            windows[label] = {
                "status": "complete",
                "name": label,
                "offset": offset,
                "limit": window_limit,
                "request_sha256": request_sha256,
                "body_sha256": result.response["body_sha256"],
                "sample_count": result.payload["sample_count"],
                "field_profiles": result.payload["field_profiles"],
                "row_shape": result.payload["row_shape"],
            }
            self._persist_checkpoint()
        return {
            "row_count": row_count,
            "window_limit": window_limit,
            "selected_fields": selected_fields,
            "windows": [copy.deepcopy(windows[label]) for label in ("start", "middle", "tail")],
        }

    @staticmethod
    def _build_record(
        *,
        dataset_id: str,
        historical: Mapping[str, Any],
        count_observation: Mapping[str, Any],
        count_source: str,
        metadata_before: Mapping[str, Any],
        metadata_after: Mapping[str, Any],
        samples: Mapping[str, Any],
        revision_stable: bool,
        warnings: Sequence[str],
    ) -> dict[str, Any]:
        after_fields = metadata_after.get("schema", {}).get("fields", [])
        bindings = [
            {
                "field_name": field["field_name"],
                "field_key_utf8sha256": field["field_key_utf8sha256"],
            }
            for field in after_fields
        ]
        return {
            "schema_version": VALUE_PROFILE_SCHEMA,
            "dataset_id": dataset_id,
            "source_system_id": SOURCE_SYSTEM_ID,
            "source_host": HOST,
            "source_identity": _source_identity(dataset_id),
            "status": "profile_complete",
            "historical_count_receipt": {
                "row_count": historical.get("row_count"),
                "body_sha256": historical.get("body_sha256"),
                "observed_at": historical.get("observed_at"),
            },
            "count_observation": {
                "row_count": count_observation["row_count"],
                "source": count_source,
                "body_sha256": count_observation.get("response", {}).get("body_sha256"),
            },
            "metadata_before": copy.deepcopy(metadata_before),
            "metadata_after": copy.deepcopy(metadata_after),
            "field_key_bindings": bindings,
            "sample_window_limit": samples.get("window_limit", WINDOW_LIMIT),
            "selected_sample_fields": samples.get("selected_fields"),
            "sample_windows": copy.deepcopy(samples["windows"]),
            "metadata_revision_stable": revision_stable,
            "snapshot_atomicity": (
                "metadata_revision_stable" if revision_stable else "not_atomic_revision_changed"
            ),
            "warnings": list(dict.fromkeys(warnings)),
            "semantics": {
                "meaning": "unknown",
                "unit": "unknown",
                "grain": "unknown",
                "identifier": "unknown",
            },
            "review_required": True,
            "semantic_status": "unknown_pending_semantic_review",
            "semantic_auto_promoted": False,
            "auto_usable": False,
            "raw_rows_retained": False,
            "raw_values_retained": False,
            "value_hashes_retained": False,
            "pii_retained": False,
        }

    def _record_failure(self, dataset_id: str, stage: str, failure: _SafeFetchFailure) -> None:
        state = self._state(dataset_id)
        state["status"] = "failed"
        state["error"] = failure.as_dict(dataset_id, stage)
        self._persist_checkpoint()

    def _retry_deadline_passed(self, state: Mapping[str, Any]) -> bool:
        error = state.get("error")
        if not isinstance(error, Mapping):
            return True
        deferred_until = error.get("deferred_until")
        if not isinstance(deferred_until, str):
            return error.get("safe_code") != "HTTP_RETRY_DEFERRED"
        try:
            deadline = datetime.fromisoformat(deferred_until)
        except ValueError:
            return False
        if deadline.tzinfo is None:
            return False
        return self._now_utc() >= deadline

    async def _run_dataset(self, dataset_id: str) -> None:
        state = self._state(dataset_id)
        if state.get("status") == "complete":
            return
        if state.get("status") == "failed":
            if not self.retry_failures or not self._retry_deadline_passed(state):
                return
        state["status"] = "running"
        state.pop("error", None)
        self._persist_checkpoint()
        stage = "metadata_before"
        try:
            metadata_before = await self._ensure_metadata(dataset_id, "metadata_before", state)
            historical = self._historical.get(dataset_id, {})
            if self.historical_receipt is None:
                stage = "count_before_samples"
                try:
                    historical_count = await self._ensure_count(
                        dataset_id, state, before_samples=True
                    )
                except _SafeFetchFailure as failure:
                    if failure.safe_code == "HTTP_RETRY_DEFERRED":
                        raise
                    state["count_error"] = failure.as_dict(dataset_id, stage)
                    historical_count = {"row_count": None, "response": {}}
                sample_set_key = "initial_fresh"
            else:
                historical_count = {"row_count": historical["row_count"], "response": {}}
                sample_set_key = "historical"
            stage = f"sample_{sample_set_key}"
            historical_samples = await self._ensure_samples(
                dataset_id,
                state,
                set_key=sample_set_key,
                row_count=historical_count["row_count"],
                metadata=metadata_before,
            )
            stage = "metadata_after"
            metadata_after = await self._ensure_metadata(dataset_id, "metadata_after", state)
            before_revision = metadata_before["revision"]["revision_sha256"]
            after_revision = metadata_after["revision"]["revision_sha256"]
            revision_stable = before_revision == after_revision
            warnings = [
                "HISTORICAL_COUNT_REUSED_FOR_OFFSETS",
                "HISTORICAL_OFFSETS_NOT_EXACT_CURRENT_TAIL",
            ]
            count_observation = historical_count
            count_source = "historical_presence_receipt"
            if self.historical_receipt is None:
                warnings = ["BOUNDED_SAMPLE_NOT_FULL_COLUMN_SCAN", "SNAPSHOT_NOT_ATOMIC"]
                count_source = "fresh_count_before_samples"
                if historical_count["row_count"] is None:
                    warnings.append("COUNT_UNAVAILABLE_START_WINDOW_ONLY")
                    count_source = "unavailable_start_window_only"
            samples = historical_samples
            if not revision_stable:
                warnings.extend(
                    [
                        "METADATA_REVISION_CHANGED",
                        "SNAPSHOT_NOT_ATOMIC",
                        "FRESH_COUNT_AFTER_REVISION_CHANGE",
                    ]
                )
                stage = "count_after_revision"
                fresh_count = await self._ensure_count(dataset_id, state)
                count_observation = fresh_count
                count_source = "fresh_count_after_revision_change"
                stage = "sample_fresh"
                samples = await self._ensure_samples(
                    dataset_id,
                    state,
                    set_key="fresh",
                    row_count=fresh_count["row_count"],
                    metadata=metadata_after,
                )
            record = self._build_record(
                dataset_id=dataset_id,
                historical=historical,
                count_observation=count_observation,
                count_source=count_source,
                metadata_before=metadata_before,
                metadata_after=metadata_after,
                samples=samples,
                revision_stable=revision_stable,
                warnings=warnings,
            )
            state["record"] = record
            if state.get("count_error"):
                record["count_error"] = state["count_error"]
            state["status"] = "complete"
            state.pop("error", None)
            self._persist_checkpoint()
        except _SafeFetchFailure as failure:
            self._record_failure(dataset_id, stage, failure)
        except Exception as error:
            failure = _failure_from_exception(error, "not_recorded", self._now_utc)
            self._record_failure(dataset_id, stage, failure)

    def _cleanup_scratch(self) -> None:
        self._remove_scratch_parts()

    def _resource_ledger_records(
        self, records: Sequence[Mapping[str, Any]]
    ) -> list[dict[str, Any]]:
        record_by_id = {str(record["dataset_id"]): record for record in records}
        ledger: list[dict[str, Any]] = []
        for dataset_id in self.dataset_ids:
            state = self._state(dataset_id)
            complete_record = record_by_id.get(dataset_id)
            if complete_record is not None:
                ledger.append(_resource_ledger_record(complete_record))
            else:
                ledger.append(
                    _partial_resource_ledger_record(
                        dataset_id,
                        state,
                        self._historical.get(dataset_id, {}),
                    )
                )
        return ledger

    def _complete_records(self) -> list[dict[str, Any]]:
        if self._checkpoint is None:
            raise RuntimeError("CHECKPOINT_NOT_INITIALIZED")
        result: list[dict[str, Any]] = []
        for dataset_id in self.dataset_ids:
            state = self._state(dataset_id)
            record = state.get("record")
            if state.get("status") == "complete" and isinstance(record, Mapping):
                result.append(dict(record))
        return result

    def _errors(self) -> list[dict[str, Any]]:
        if self._checkpoint is None:
            raise RuntimeError("CHECKPOINT_NOT_INITIALIZED")
        result: list[dict[str, Any]] = []
        for dataset_id in self.dataset_ids:
            state = self._state(dataset_id)
            error = state.get("error")
            if state.get("status") == "failed" and isinstance(error, Mapping):
                result.append(dict(error))
        return result

    def _report_text(self, errors: Sequence[Mapping[str, Any]]) -> str:
        if self._checkpoint is None:
            raise RuntimeError("CHECKPOINT_NOT_INITIALIZED")
        complete_ids = [
            dataset_id
            for dataset_id in self.dataset_ids
            if self._state(dataset_id).get("status") == "complete"
        ]
        terminal_ids = set(complete_ids) | {str(error["dataset_id"]) for error in errors}
        remaining = [
            dataset_id for dataset_id in self.dataset_ids if dataset_id not in terminal_ids
        ]
        lines = [
            "# Live Socrata source foundation report",
            "",
            (
                "This report contains bounded aggregate evidence only; no source rows or "
                "values are retained."
            ),
            "",
            f"- Host allowlist: `{HOST}`",
            f"- Transport: `{HOST_POLICY_ID}` through P07 `ManagedHttpClient`",
            f"- Explicit datasets: {len(self.dataset_ids)}",
            f"- Complete value profiles: {len(complete_ids)}",
            f"- Final failures: {len(errors)}",
            f"- Remaining non-terminal datasets: {len(remaining)}",
            f"- Sample window: `{WINDOW_LIMIT}` rows and `{MAX_RESPONSE_BYTES}` bytes per body",
            f"- Managed attempts: at most `{MAX_ATTEMPTS}` per request",
            "- Semantic review: required for all profiles",
            "",
            "## Exact coverage",
            "",
            "Complete dataset IDs:",
            *[f"- `{dataset_id}`" for dataset_id in complete_ids],
            "",
            "## Remaining errors",
            "",
        ]
        if errors:
            lines.extend(
                (
                    f"- `{error['dataset_id']}`: "
                    f"`{error.get('safe_code', 'UNKNOWN_ERROR')}` at "
                    f"`{error.get('stage', 'unknown')}`"
                )
                for error in errors
            )
        else:
            lines.append("- None")
        if remaining:
            lines.extend(
                [
                    "",
                    "Not yet terminal:",
                    *[f"- `{dataset_id}`" for dataset_id in remaining],
                ]
            )
        additional_errors = [
            error
            for record in self._complete_records()
            for error in [
                record.get("count_recovery_error"),
                record.get("identity_recheck_error"),
                record.get("count_error") if not _count_available(record) else None,
                *record.get("presence_errors", []),
                *record.get("targeted_sample_errors", {}).values(),
            ]
            if error
        ]
        if additional_errors:
            lines.extend(["", "## Incomplete stages on otherwise sampled datasets", ""])
            lines.extend(
                f"- `{error['dataset_id']}`: `{error.get('safe_code', 'UNKNOWN')}` "
                f"at `{error.get('stage', 'unknown')}`"
                for error in additional_errors
            )
        lines.extend(
            [
                "",
                "## Retention guarantees",
                "",
                "- Raw rows and raw values: not retained.",
                "- Individual value hashes, including row identifiers: not retained.",
                "- Scratch spool: removed after each attempt and at finalization.",
                "- Meaning, unit, grain, and identifier semantics: unknown pending explicit "
                "review.",
                "",
            ]
        )
        return "\n".join(lines)

    def _finalize(self) -> dict[str, Any]:
        if self._checkpoint is None:
            raise RuntimeError("CHECKPOINT_NOT_INITIALIZED")
        records = self._complete_records()
        errors = self._errors()
        presence_errors = [
            error for record in records for error in record.get("presence_errors", [])
        ]
        targeted_errors = [
            error
            for record in records
            for error in record.get("targeted_sample_errors", {}).values()
        ]
        records.sort(key=lambda record: record["dataset_id"])
        errors.sort(key=lambda error: (error.get("dataset_id", ""), error.get("stage", "")))
        historical_waits = list(self._checkpoint.get("retry_receipts", []))
        # Early multi-batch runs appended a cumulative sleep-hook stream. Keep
        # that history in the checkpoint; scope and deduplicate this projection.
        retry_receipts = list(
            {
                canonical_json_hash(receipt): receipt
                for receipt in historical_waits
                if receipt.get("dataset_id") in self.dataset_ids
            }.values()
        )
        resource_ledger = self._resource_ledger_records(records)
        _atomic_write_jsonl_gzip(self.output_dir / "value-profiles.jsonl.gz", records)
        _atomic_write_jsonl_gzip(self.output_dir / "retry-receipts.jsonl.gz", retry_receipts)
        _atomic_write_jsonl_gzip(self.output_dir / "resource-ledger.jsonl.gz", resource_ledger)
        _atomic_write_json(
            self.output_dir / "errors.json",
            {
                "schema_version": ERROR_SCHEMA,
                "final_failures": errors,
                "count_failures_with_sample_fallback": [
                    record["count_error"] for record in records if record.get("count_error")
                ],
                "presence_failures": presence_errors,
                "targeted_sample_failures": targeted_errors,
                "intermediate_retry_attempts": None,
                "managed_wait_receipts": len(retry_receipts),
                "historical_wait_records_preserved_in_checkpoint": len(historical_waits),
                "wait_count_is_retry_count": False,
                "count_recovery_failures": [
                    record["count_recovery_error"]
                    for record in records
                    if record.get("count_recovery_error")
                ],
                "identity_recheck_failures": [
                    record["identity_recheck_error"]
                    for record in records
                    if record.get("identity_recheck_error")
                ],
                "raw_values_retained": False,
            },
        )
        report_path = self.output_dir / "REPORT.md"
        _atomic_write_bytes(report_path, self._report_text(errors).encode("utf-8"))
        self._persist_checkpoint()
        artifact_paths = {
            name: self.output_dir / name
            for name in (
                "value-profiles.jsonl.gz",
                "retry-receipts.jsonl.gz",
                "resource-ledger.jsonl.gz",
                "checkpoint.json",
                "errors.json",
                "REPORT.md",
            )
        }
        artifact_record_counts: dict[str, int | None] = {
            "value-profiles.jsonl.gz": len(records),
            "retry-receipts.jsonl.gz": len(retry_receipts),
            "resource-ledger.jsonl.gz": len(self.dataset_ids),
            "checkpoint.json": None,
            "errors.json": 1,
            "REPORT.md": None,
        }
        artifact_hashes = {
            name: {
                "sha256": _file_sha256(path),
                "records": artifact_record_counts[name],
            }
            for name, path in artifact_paths.items()
        }
        complete_ids = [record["dataset_id"] for record in records]
        failed_ids = [str(error["dataset_id"]) for error in errors]
        pending_ids = [
            dataset_id
            for dataset_id in self.dataset_ids
            if dataset_id not in set(complete_ids) | set(failed_ids)
        ]
        manifest = {
            "schema_version": MANIFEST_SCHEMA,
            "version": MANIFEST_SCHEMA,
            "dataset_ids": list(self.dataset_ids),
            "host_retry_deferred": any(
                error.get("safe_code") == "HTTP_RETRY_DEFERRED"
                for dataset_id in self.dataset_ids
                for error in [
                    self._state(dataset_id).get("error", {}),
                    self._state(dataset_id).get("record", {}).get("count_recovery_error", {}),
                    self._state(dataset_id).get("record", {}).get("identity_recheck_error", {}),
                    *self._state(dataset_id).get("record", {}).get("presence_errors", []),
                    *self._state(dataset_id)
                    .get("record", {})
                    .get("targeted_sample_errors", {})
                    .values(),
                ]
            ),
            "source_identity_key": "source_identity",
            "coverage": {
                "expected": len(self.dataset_ids),
                "complete": len(complete_ids),
                "final_failures": len(failed_ids),
                "remaining": len(pending_ids),
                "complete_ids": complete_ids,
                "failed_ids": failed_ids,
                "remaining_ids": pending_ids,
            },
            "counts": {
                "expected": len(self.dataset_ids),
                "complete": len(complete_ids),
                "final_failures": len(failed_ids),
                "remaining": len(pending_ids),
                "observed": len(complete_ids),
                "presence_failures": len(presence_errors),
                "targeted_sample_failures": len(targeted_errors),
                "count_unavailable": sum(not _count_available(record) for record in records),
                "counts_recovered_after_original_samples": sum(
                    bool(record.get("recovered_count_observation")) for record in records
                ),
                "identity_recheck_failures": sum(
                    bool(record.get("identity_recheck_error")) for record in records
                ),
                "extension_pending": sum(
                    self._state(key).get("extended_profile_status") in {"running", "interrupted"}
                    for key in self.dataset_ids
                ),
            },
            "source_receipt_sha256": self._source_receipt_sha256,
            "resource_ledger_filename": "resource-ledger.jsonl.gz",
            "source_identity": {
                "format": "www.datos.gov.co:<dataset_id>",
                "host": HOST,
            },
            "input_sha256": self._input_sha256,
            "configuration_sha256": self._configuration_sha256,
            "bounds": {
                "host_allowlist": [HOST],
                "window_rows": WINDOW_LIMIT,
                "response_bytes": MAX_RESPONSE_BYTES,
                "max_attempts": MAX_ATTEMPTS,
                "workers": 1,
            },
            "artifacts": artifact_hashes,
            "validation": "PASS"
            if not (
                failed_ids
                or pending_ids
                or presence_errors
                or targeted_errors
                or any(not _count_available(record) for record in records)
                or any(record.get("identity_recheck_error") for record in records)
                or any(
                    self._state(key).get("extended_profile_status") in {"running", "interrupted"}
                    for key in self.dataset_ids
                )
            )
            else "PARTIAL",
            "semantic_review_complete": False,
            "semantic_auto_promoted": False,
            "review_required": True,
            "auto_usable": False,
            "raw_rows_retained": False,
            "raw_values_retained": False,
            "value_hashes_retained": False,
            "pii_retained": False,
            "scratch_remaining": any(self.scratch_dir.glob("*.part")),
            "generated_at": self._timestamp(),
        }
        _atomic_write_json(self.output_dir / "manifest.json", manifest)
        return manifest

    async def run_async(self) -> dict[str, Any]:
        self._initialize_checkpoint()
        try:
            for dataset_id in self.dataset_ids:
                await self._run_dataset(dataset_id)
                state = self._state(dataset_id)
                errors = [
                    state.get("error", {}),
                    state.get("record", {}).get("count_recovery_error", {}),
                    state.get("record", {}).get("identity_recheck_error", {}),
                    *state.get("record", {}).get("presence_errors", []),
                    *state.get("record", {}).get("targeted_sample_errors", {}).values(),
                ]
                if any(error.get("safe_code") == "HTTP_RETRY_DEFERRED" for error in errors):
                    break  # Retry-After applies to the host, not just this dataset.
        finally:
            self._cleanup_scratch()
            self._sync_retry_receipts()
            self._persist_checkpoint()
            self._finalize()
        return _read_json(self.output_dir / "manifest.json")

    def run(self) -> dict[str, Any]:
        return asyncio.run(self.run_async())


def _ledger_fields(metadata: Any) -> list[dict[str, Any]]:
    if not isinstance(metadata, Mapping):
        return []
    schema = metadata.get("schema")
    if not isinstance(schema, Mapping) or not isinstance(schema.get("fields"), list):
        return []
    result = []
    for field in schema["fields"]:
        if not isinstance(field, Mapping):
            continue
        field_name = field.get("field_name")
        field_hash = field.get("field_key_utf8sha256")
        if not isinstance(field_name, str) or not isinstance(field_hash, str):
            continue
        result.append(
            {
                "field_name": field_name,
                "source_field_key": field_name,
                "field_key_utf8sha256": field_hash,
                "source_field_key_sha256": field_hash,
            }
        )
    return result


def _ledger_evidence_hashes(
    record: Mapping[str, Any] | None,
    state: Mapping[str, Any],
    historical: Mapping[str, Any],
) -> list[str]:
    candidates: list[Any] = [historical.get("body_sha256")]
    if record is not None:
        candidates.extend(
            [
                record.get("metadata_before", {}).get("response", {}).get("body_sha256"),
                record.get("metadata_after", {}).get("response", {}).get("body_sha256"),
                record.get("recovered_count_observation", {}).get("body_sha256"),
                record.get("identity_recheck", {}).get("response", {}).get("body_sha256"),
            ]
        )
        candidates.extend(
            window.get("body_sha256")
            for window in record.get("sample_windows", [])
            if isinstance(window, Mapping)
        )
    for metadata_key in ("metadata_before", "metadata_after"):
        metadata = state.get(metadata_key)
        if isinstance(metadata, Mapping):
            candidates.append(metadata.get("response", {}).get("body_sha256"))
    for sample_set in state.get("sample_sets", {}).values():
        if not isinstance(sample_set, Mapping):
            continue
        for physical in sample_set.get("physical", {}).values():
            if isinstance(physical, Mapping):
                candidates.append(physical.get("body_sha256"))
    return list(
        dict.fromkeys(
            value
            for value in candidates
            if isinstance(value, str) and re.fullmatch(r"[0-9a-f]{64}", value)
        )
    )


def _count_available(record: Mapping[str, Any]) -> bool:
    return any(
        type(record.get(key, {}).get("row_count")) is int
        for key in ("count_observation", "recovered_count_observation")
    )


def _resource_ledger_record(record: Mapping[str, Any]) -> dict[str, Any]:
    metadata_after = record.get("metadata_after", {})
    fields = _ledger_fields(metadata_after)
    sample_windows = record.get("sample_windows", [])
    has_metadata = isinstance(record.get("metadata_before"), Mapping) and isinstance(
        metadata_after, Mapping
    )
    has_count = _count_available(record)
    has_samples = (
        isinstance(sample_windows, list)
        and len(sample_windows) == 3
        and all(
            isinstance(window, Mapping)
            and isinstance(window.get("body_sha256"), str)
            and window.get("status") in {"complete", "reused"}
            for window in sample_windows
        )
    )
    verified_data = record.get("status") == "profile_complete" and has_metadata and has_samples
    fully_bound = verified_data and len(fields) == len(record.get("field_key_bindings", []))
    evidence_hashes = _ledger_evidence_hashes(
        record, {}, record.get("historical_count_receipt", {})
    )
    return {
        "schema_version": "source-foundation-resource-ledger/1",
        "source_identity": record["source_identity"],
        "dataset_id": record["dataset_id"],
        "status": "resource_complete" if verified_data else "resource_partial",
        "catalog_record_sha256": metadata_after.get("response", {}).get("body_sha256"),
        "verified_evidence_sha256": evidence_hashes,
        "access_status": "verified_data" if verified_data else "partial_data",
        "count_available": has_count,
        "response_identity_verified": any(
            record.get(key, {}).get("response_dataset_id") == record["dataset_id"]
            for key in ("metadata_after", "identity_recheck")
        ),
        "revision_verification_scope": "at_recorded_observation_time_only",
        "structure_status": "fully_bound" if fully_bound else "partial",
        "current_revision_verified": bool(
            verified_data and has_metadata and record.get("metadata_revision_stable") is True
        ),
        "field_keys": [field["field_name"] for field in fields],
        "fields": fields,
        "semantic_status": record["semantic_status"],
        "semantic_auto_promoted": False,
        "review_required": True,
        "auto_usable": False,
        "raw_rows_retained": False,
        "raw_values_retained": False,
        "value_hashes_retained": False,
        "pii_retained": False,
    }


def _partial_resource_ledger_record(
    dataset_id: str,
    state: Mapping[str, Any],
    historical: Mapping[str, Any],
) -> dict[str, Any]:
    metadata_after = state.get("metadata_after")
    metadata_before = state.get("metadata_before")
    metadata = metadata_after if isinstance(metadata_after, Mapping) else metadata_before
    fields = _ledger_fields(metadata)
    metadata_body_hash = (
        metadata.get("response", {}).get("body_sha256") if isinstance(metadata, Mapping) else None
    )
    evidence_hashes = _ledger_evidence_hashes(None, state, historical)
    error = state.get("error")
    return {
        "schema_version": "source-foundation-resource-ledger/1",
        "source_identity": _source_identity(dataset_id),
        "dataset_id": dataset_id,
        "status": "resource_partial",
        "catalog_record_sha256": metadata_body_hash,
        "verified_evidence_sha256": evidence_hashes,
        "access_status": "partial_data" if evidence_hashes else "not_verified",
        "structure_status": "partial" if fields else "not_bound",
        "current_revision_verified": False,
        "field_keys": [field["field_name"] for field in fields],
        "fields": fields,
        "semantic_status": "unknown_pending_semantic_review",
        "semantic_auto_promoted": False,
        "review_required": True,
        "auto_usable": False,
        "raw_rows_retained": False,
        "raw_values_retained": False,
        "value_hashes_retained": False,
        "pii_retained": False,
        "error": copy.deepcopy(error) if isinstance(error, Mapping) else None,
    }


def _default_output_dir() -> Path:
    return Path(__file__).resolve().parent / "data" / "source-foundation" / "live-socrata"


def _default_historical_receipt() -> Path:
    return (
        Path(__file__).resolve().parent
        / "data"
        / "supplemental-presence-20260905"
        / "source-receipt.json"
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--dataset-id",
        action="append",
        dest="dataset_ids",
        required=True,
        help="Explicit Socrata four-by-four dataset ID; repeat once per dataset.",
    )
    parser.add_argument("--historical-receipt", type=Path, default=_default_historical_receipt())
    parser.add_argument("--output-dir", type=Path, default=_default_output_dir())
    parser.add_argument("--live", action="store_true", help="Opt in to P07-managed network calls.")
    parser.add_argument(
        "--retry-failures",
        action="store_true",
        help="Explicitly retry terminal dataset failures while preserving successes.",
    )
    return parser


def _plan_summary(args: argparse.Namespace) -> dict[str, Any]:
    historical, receipt_sha256 = _load_historical_counts(args.historical_receipt, args.dataset_ids)
    return {
        "network_executed": False,
        "dataset_ids": list(args.dataset_ids),
        "historical_receipt_sha256": receipt_sha256,
        "historical_counts_available": len(historical),
        "live_opt_in_required": True,
        "output_dir": str(args.output_dir),
    }


async def _run_live_cli(args: argparse.Namespace) -> dict[str, Any]:
    recorder = RetryWaitRecorder()
    registry = HostPolicyRegistry([socrata_host_policy()])
    args.output_dir.mkdir(parents=True, exist_ok=True)
    client = ManagedHttpClient(
        registry,
        args.output_dir / ".scratch",
        clock=_WallClock(),
        sleep=recorder,
    )
    try:
        runner = SourceFoundationLiveRunner(
            client=client,
            output_dir=args.output_dir,
            historical_receipt=args.historical_receipt,
            dataset_ids=args.dataset_ids,
            retry_failures=args.retry_failures,
            retry_recorder=recorder,
        )
        return await runner.run_async()
    finally:
        await client.close()


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if not args.live:
        print(canonical_json_dumps(_plan_summary(args)))
        return 0
    manifest = asyncio.run(_run_live_cli(args))
    print(
        canonical_json_dumps(
            {
                "manifest": str(args.output_dir / "manifest.json"),
                "coverage": manifest["coverage"],
                "validation": manifest["validation"],
            }
        )
    )
    return 0 if manifest["validation"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
