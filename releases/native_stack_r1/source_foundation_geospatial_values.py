#!/usr/bin/env python3
"""Run one finite, metadata-plus-values ArcGIS source-foundation batch.

The assignment is intentionally an input artifact.  It is frozen before the
first network request and contains the parent inventory source ID and catalog
record hash for each exact layer URL.  This runner does not discover, rank, or
replace layers while it is running.

The normal path makes two bounded GETs per assigned layer: the ArcGIS layer
metadata document and a query limited to three features.  A documented
unsupported-pagination response may add one bounded object-ID request and one
bounded three-ID feature request when the retained metadata proves that this
fallback is safe.  P07 owns HTTP policy, redirects, retries, response bounds,
host concurrency, and Retry-After handling.  Response bodies are read from
P07's private spool, reduced to structural profiles, and removed before the
next layer is fetched.
"""

from __future__ import annotations

import argparse
import asyncio
import gzip
import hashlib
import io
import json
import re
import tempfile
from collections.abc import Iterable, Mapping, Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Protocol
from urllib.parse import urlsplit, urlunsplit

from cpdi_contracts import (
    ContractViolation,
    FetchRequest,
    HostPolicy,
    RateLimited,
    ResourceLimitExceeded,
    RetryableOperationFailure,
    RunContext,
    canonical_json_dumps,
    canonical_json_hash,
)
from cpdi_ingest import HostPolicyRegistry, ManagedHttpClient
from cpdi_source_arcgis import layer_profile

VERSION = "1.0.0"
CONTRACT_VERSION = f"source-foundation-geospatial-values/{VERSION}"

ASSIGNMENT_FILENAME = "assignment.json"
RECEIPTS_FILENAME = "receipts.jsonl.gz"
ERRORS_FILENAME = "errors.jsonl.gz"
FIELD_PROFILES_FILENAME = "field-profiles.jsonl.gz"
ERROR_HISTORY_FILENAME = "error-history.jsonl.gz"
CHECKPOINT_FILENAME = "checkpoint.json"
REPORT_FILENAME = "REPORT.md"
MANIFEST_FILENAME = "manifest.json"
METADATA_INSPECTION_FILENAME = "mgn-metadata-inspection.json"

EXPECTED_LAYER_COUNT = 16
MAX_RESPONSE_BYTES = 2 * 1024 * 1024
MAX_FEATURES_PER_LAYER = 3
MAX_ATTEMPTS = 2
TOTAL_FETCH_DEADLINE_SECONDS = 45
ALLOWED_HOST = "geoportal.dane.gov.co"
ALLOWED_SCHEME = "https"
MGN_SERVICE_SUFFIX = "/Divipola/Serv_DIVIPOLA_MGN_2024/MapServer"
MGN_LAYER_IDS = frozenset({305, 317, 319})

_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_EMAIL_RE = re.compile(r"(?i)\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b")
_FORBIDDEN_OUTPUT_KEYS = frozenset(
    {
        "attributes",
        "features",
        "geometry",
        "raw_feature",
        "raw_feature_json",
        "raw_row",
        "raw_rows",
        "sample_values",
        "values",
    }
)


class Clock(Protocol):
    def now_utc(self) -> datetime: ...


class _SystemClock:
    def now_utc(self) -> datetime:
        return datetime.now(UTC)


class _FetchResponseError(ValueError):
    def __init__(self, message: str, evidence: Mapping[str, Any]) -> None:
        super().__init__(message)
        self.evidence = dict(evidence)


class _ArcGisError(ValueError):
    def __init__(self, code: int | None, message: str) -> None:
        self.arcgis_error_code = code
        self.arcgis_error_message = message
        super().__init__("ARCGIS_QUERY_ERROR")


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _write_json(path: Path, value: Mapping[str, Any]) -> None:
    path.write_text(
        json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )


def _write_jsonl_gz(path: Path, rows: Iterable[Mapping[str, Any]]) -> dict[str, Any]:
    count = 0
    with path.open("wb") as raw:
        with gzip.GzipFile(filename="", mode="wb", fileobj=raw, mtime=0) as compressed:
            with io.TextIOWrapper(compressed, encoding="utf-8", newline="\n") as text:
                for row in rows:
                    text.write(canonical_json_dumps(dict(row)))
                    text.write("\n")
                    count += 1
    return {"records": count, "sha256": _sha256_file(path)}


def _read_jsonl_gz(path: Path) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    with gzip.open(path, "rt", encoding="utf-8") as stream:
        for ordinal, line in enumerate(stream, start=1):
            if not line.strip():
                continue
            value = json.loads(line)
            if not isinstance(value, dict):
                raise ValueError(f"JSONL_OBJECT_REQUIRED:{path.name}:{ordinal}")
            rows.append(value)
    return rows


def _clean_text(value: object, *, limit: int = 256) -> str | None:
    if value is None:
        return None
    text = " ".join(str(value).split()).strip()
    return text[:limit] or None


def _is_sha256(value: object) -> bool:
    return isinstance(value, str) and _SHA256_RE.fullmatch(value) is not None


def _safe_url(value: object, *, require_layer: bool = False) -> str:
    raw = str(value or "").strip()
    parsed = urlsplit(raw)
    path = parsed.path.rstrip("/")
    segments = [part for part in path.split("/") if part]
    if (
        parsed.scheme.casefold() != ALLOWED_SCHEME
        or parsed.hostname is None
        or parsed.hostname.casefold().rstrip(".") != ALLOWED_HOST
        or parsed.username is not None
        or parsed.password is not None
        or parsed.fragment
        or parsed.query
        or "/rest/services/" not in f"{path}/"
    ):
        raise ValueError("ASSIGNMENT_URL_NOT_ALLOWLISTED")
    if require_layer:
        server_index = next(
            (
                index
                for index, part in enumerate(segments)
                if part.casefold() in {"featureserver", "mapserver"}
            ),
            None,
        )
        if server_index is None or server_index + 1 >= len(segments):
            raise ValueError("ASSIGNMENT_LAYER_URL_REQUIRED")
        if not segments[server_index + 1].isdigit():
            raise ValueError("ASSIGNMENT_LAYER_ID_REQUIRED")
    return urlunsplit((ALLOWED_SCHEME, ALLOWED_HOST, path, "", ""))


def _layer_url(service_url: str, layer_id: int) -> str:
    service = _safe_url(service_url)
    if not isinstance(layer_id, int) or isinstance(layer_id, bool) or layer_id < 0:
        raise ValueError("ASSIGNMENT_LAYER_ID_INVALID")
    return f"{service}/{layer_id}"


def _assignment_rows(value: Mapping[str, Any]) -> list[dict[str, Any]]:
    rows = value.get("layers")
    if not isinstance(rows, list):
        raise ValueError("ASSIGNMENT_LAYERS_REQUIRED")
    normalized: list[dict[str, Any]] = []
    for ordinal, item in enumerate(rows, start=1):
        if not isinstance(item, Mapping):
            raise ValueError(f"ASSIGNMENT_LAYER_OBJECT_REQUIRED:{ordinal}")
        source_id = str(item.get("source_id") or "").strip()
        record_hash = str(item.get("inventory_record_sha256") or "").strip()
        service_url = _safe_url(item.get("service_url"))
        layer_id = item.get("layer_id")
        if not source_id:
            raise ValueError(f"ASSIGNMENT_SOURCE_ID_REQUIRED:{ordinal}")
        if not _is_sha256(record_hash):
            raise ValueError(f"ASSIGNMENT_RECORD_HASH_REQUIRED:{ordinal}")
        if not isinstance(layer_id, int) or isinstance(layer_id, bool) or layer_id < 0:
            raise ValueError(f"ASSIGNMENT_LAYER_ID_INVALID:{ordinal}")
        expected_url = _layer_url(service_url, layer_id)
        layer_url = _safe_url(item.get("layer_url") or expected_url, require_layer=True)
        if layer_url != expected_url:
            raise ValueError(f"ASSIGNMENT_LAYER_URL_MISMATCH:{ordinal}")
        server_type = str(item.get("server_type") or "").strip()
        if server_type.casefold() not in {"featureserver", "mapserver"}:
            raise ValueError(f"ASSIGNMENT_SERVER_TYPE_INVALID:{ordinal}")
        normalized.append(
            {
                "assignment_ordinal": ordinal,
                "source_id": source_id,
                "inventory_record_sha256": record_hash,
                "inventory_title": _clean_text(item.get("inventory_title"), limit=512),
                "service_url": service_url,
                "server_type": server_type,
                "layer_id": layer_id,
                "layer_name_untrusted": _clean_text(item.get("layer_name_untrusted"), limit=512),
                "layer_url": layer_url,
            }
        )
    if len(normalized) != EXPECTED_LAYER_COUNT:
        raise ValueError(f"ASSIGNMENT_LAYER_COUNT_REQUIRED:{EXPECTED_LAYER_COUNT}")
    identities = {(row["source_id"], row["layer_url"]) for row in normalized}
    if len(identities) != EXPECTED_LAYER_COUNT:
        raise ValueError("ASSIGNMENT_LAYER_DUPLICATE")
    source_ids = [row["source_id"] for row in normalized]
    if source_ids != sorted(source_ids):
        raise ValueError("ASSIGNMENT_ORDER_MUST_BE_SOURCE_ID_ASC")
    return normalized


def freeze_assignment(
    rows: Sequence[Mapping[str, Any]],
    destination: Path,
    *,
    inventory_path: str | None = None,
    inventory_sha256: str | None = None,
) -> dict[str, Any]:
    """Write the exact 16-row assignment without performing network I/O."""

    candidate = {"layers": [dict(row) for row in rows]}
    normalized = _assignment_rows(candidate)
    if inventory_sha256 is not None and not _is_sha256(inventory_sha256):
        raise ValueError("INVENTORY_HASH_REQUIRED")
    assignment = {
        "contract_version": CONTRACT_VERSION,
        "assignment_status": "frozen_before_fetch",
        "assignment_sha256": canonical_json_hash({"layers": normalized}),
        "inventory_path": inventory_path,
        "inventory_sha256": inventory_sha256,
        "layer_count": EXPECTED_LAYER_COUNT,
        "layers": normalized,
        "raw_rows_retained": False,
        "raw_pii_retained": False,
    }
    destination.parent.mkdir(parents=True, exist_ok=True)
    _write_json(destination, assignment)
    return assignment


def load_assignment(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError("ASSIGNMENT_OBJECT_REQUIRED")
    if value.get("contract_version") != CONTRACT_VERSION:
        raise ValueError("ASSIGNMENT_CONTRACT_VERSION_MISMATCH")
    if value.get("assignment_status") != "frozen_before_fetch":
        raise ValueError("ASSIGNMENT_NOT_FROZEN")
    rows = _assignment_rows(value)
    expected_hash = canonical_json_hash({"layers": rows})
    if value.get("assignment_sha256") != expected_hash:
        raise ValueError("ASSIGNMENT_HASH_MISMATCH")
    if value.get("layer_count") != EXPECTED_LAYER_COUNT:
        raise ValueError("ASSIGNMENT_COUNT_MISMATCH")
    return {**value, "layers": rows}


def _host_policy() -> HostPolicy:
    return HostPolicy(
        host_policy_id="source-foundation-geospatial-values-v1",
        allowed_schemes={ALLOWED_SCHEME},
        allowed_hosts={ALLOWED_HOST},
        allowed_redirect_hosts={ALLOWED_HOST},
        allowed_methods={"GET"},
        retryable_methods={"GET"},
        max_concurrency=1,
        requests_per_second=1,
        burst=1,
        connect_timeout_seconds=8,
        read_timeout_seconds=30,
        max_response_bytes=MAX_RESPONSE_BYTES,
        retryable_status_codes={408, 425, 429, 500, 502, 503, 504},
        max_attempts=MAX_ATTEMPTS,
        user_agent="cpdi-source-foundation-geospatial-values/1.0",
    )


def _request(
    row: Mapping[str, Any],
    *,
    role: str,
    url: str,
    query: Sequence[tuple[str, str]],
) -> FetchRequest:
    request_hash = canonical_json_hash(
        {
            "source_id": row["source_id"],
            "layer_url": row["layer_url"],
            "role": role,
            "url": url,
            "query": list(query),
        }
    )
    return FetchRequest(
        source_system_id="dane-geoportal-arcgis-values",
        asset_id=f"geospatial-values:{canonical_json_hash({'layer_url': row['layer_url']})[:32]}",
        url=url,
        method="GET",
        query=list(query),
        headers={"Accept": "application/json"},
        host_policy_id="source-foundation-geospatial-values-v1",
        max_response_bytes=MAX_RESPONSE_BYTES,
        idempotency_key=f"geospatial-values-{role}-{request_hash}",
    )


def _request_hash(request: FetchRequest) -> str:
    return canonical_json_hash(
        {
            "source_system_id": request.source_system_id,
            "asset_id": request.asset_id,
            "url": str(request.url),
            "method": request.method,
            "query": list(request.query),
            "headers": dict(sorted(request.headers.items())),
            "max_response_bytes": request.max_response_bytes,
        }
    )


def _safe_headers(headers: Mapping[str, str]) -> dict[str, str]:
    allowed = {"content-type", "content-length", "etag", "last-modified", "retry-after"}
    return {
        str(key).casefold(): _clean_text(value, limit=256) or ""
        for key, value in headers.items()
        if str(key).casefold() in allowed
    }


def _safe_error(error: Exception) -> tuple[str, str, bool, dict[str, Any]]:
    if isinstance(error, _ArcGisError):
        return (
            "ARCGIS_QUERY_ERROR",
            error.arcgis_error_message,
            False,
            {
                "arcgis_error_code": error.arcgis_error_code,
                "arcgis_error_message": error.arcgis_error_message,
            },
        )
    if isinstance(error, ContractViolation):
        detail = error.to_error_detail()
        return detail.code, detail.safe_message, detail.retryable, dict(detail.details)
    if isinstance(error, ResourceLimitExceeded):
        return "RESPONSE_TOO_LARGE", "Response exceeded the two MiB batch cap.", False, {}
    if isinstance(error, RateLimited):
        return "RATE_LIMITED", "Source rate limit persisted after bounded retries.", True, {}
    if isinstance(error, RetryableOperationFailure):
        return (
            "FETCH_RETRIES_EXHAUSTED",
            "Managed source fetch failed after bounded retries.",
            True,
            {},
        )
    if isinstance(error, (ValueError, json.JSONDecodeError)):
        return (
            str(error) or "INVALID_RESPONSE",
            "Source response was not the expected ArcGIS JSON object.",
            False,
            {},
        )
    return type(error).__name__.upper(), "Managed source validation failed.", False, {}


def _request_failure_evidence(request: FetchRequest, error: Exception) -> dict[str, Any]:
    code, _message, _retryable, details = _safe_error(error)
    return {
        "request_identity_sha256": _request_hash(request),
        "request_url": str(request.url),
        "query_keys": sorted({key for key, _value in request.query}),
        "failure_code": code,
        "failure_details": details,
        "raw_spool_removed": True,
    }


def _bounded_id_fallback_allowed(metadata: Mapping[str, Any], error: Exception) -> bool:
    if metadata.get("supports_pagination") is not False:
        return False
    if not metadata.get("object_id_field") or not isinstance(error, _ArcGisError):
        return False
    if error.arcgis_error_code in {401, 403}:
        return False
    message = error.arcgis_error_message.casefold()
    return error.arcgis_error_code in {400, 499} or any(
        token in message
        for token in ("pagination", "resultrecordcount", "objectids", "unsupported")
    )


def _bounded_object_ids(payload: Mapping[str, Any]) -> list[int]:
    values = payload.get("objectIds")
    if not isinstance(values, list):
        raise ValueError("ARCGIS_OBJECT_IDS_MISSING")
    identifiers: list[int] = []
    for value in values:
        if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
            identifiers.append(value)
        elif isinstance(value, str) and value.isdigit():
            identifiers.append(int(value))
        if len(identifiers) == MAX_FEATURES_PER_LAYER:
            break
    if not identifiers:
        raise ValueError("ARCGIS_OBJECT_IDS_EMPTY")
    return identifiers


async def _read_fetch(
    client: ManagedHttpClient,
    request: FetchRequest,
    context: RunContext,
) -> tuple[bytes, dict[str, Any]]:
    try:
        async with asyncio.timeout(TOTAL_FETCH_DEADLINE_SECONDS):
            fetched = await client.fetch(request, context)
    except TimeoutError as error:
        raise RetryableOperationFailure(
            "Managed source fetch exceeded the total bounded deadline.",
            code="FETCH_TOTAL_DEADLINE",
        ) from error
    path = Path(fetched.local_spool_path)
    try:
        body = path.read_bytes()
    finally:
        path.unlink(missing_ok=True)
    evidence = {
        "request_identity_sha256": _request_hash(request),
        "request_url": str(request.url),
        "query_keys": sorted({key for key, _value in request.query}),
        "http_status": fetched.observation.status_code,
        "retrieved_at": fetched.observation.retrieved_at.isoformat(),
        "final_url": str(fetched.observation.final_url),
        "response_sha256": fetched.sha256.hex_digest,
        "response_size_bytes": fetched.size_bytes,
        "content_type": _clean_text(fetched.detected_content_type, limit=128),
        "classification": fetched.classification,
        "warning_codes": list(fetched.warning_codes),
        "selected_headers": _safe_headers(fetched.observation.selected_headers),
        "raw_spool_removed": not path.exists(),
    }
    if fetched.observation.status_code != 200:
        raise _FetchResponseError("HTTP_STATUS_NOT_SUCCESS", evidence)
    return body, evidence


def _json_object(body: bytes) -> dict[str, Any]:
    value = json.loads(body.decode("utf-8"))
    if not isinstance(value, dict):
        raise ValueError("ARCGIS_JSON_OBJECT_REQUIRED")
    error = value.get("error")
    if isinstance(error, Mapping):
        raw_code = error.get("code")
        if isinstance(raw_code, int) and not isinstance(raw_code, bool):
            code = raw_code
        elif isinstance(raw_code, str) and raw_code.strip().isdigit():
            code = int(raw_code.strip())
        else:
            code = None
        message = _clean_text(error.get("message"), limit=512)
        raise _ArcGisError(code, message or "ArcGIS returned a structured error.")
    return value


def _canonical_crs(value: object) -> str | None:
    if not isinstance(value, Mapping):
        return None
    candidates: list[int] = []
    for key in ("latestWkid", "wkid"):
        raw = value.get(key)
        if isinstance(raw, int) and not isinstance(raw, bool) and raw > 0:
            candidates.append(3857 if raw in {102100, 102113, 900913} else raw)
        elif isinstance(raw, str) and raw.isdigit() and int(raw) > 0:
            parsed = int(raw)
            candidates.append(3857 if parsed in {102100, 102113, 900913} else parsed)
    unique = sorted(set(candidates))
    return f"EPSG:{unique[0]}" if len(unique) == 1 else None


def _json_type(value: object) -> str:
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
    if isinstance(value, Mapping):
        return "object"
    if isinstance(value, Sequence) and not isinstance(value, (str, bytes, bytearray)):
        return "array"
    return type(value).__name__


def _expected_json_types(field_type: object) -> frozenset[str]:
    normalized = str(field_type or "").casefold()
    if normalized in {
        "esrifieldtypeoid",
        "esrifieldtypeinteger",
        "esrifieldtypesmallinteger",
    }:
        return frozenset({"integer", "number"})
    if normalized in {"esrifieldtypedouble", "esrifieldtypesingle"}:
        return frozenset({"integer", "number"})
    if normalized in {
        "esrifieldtypestring",
        "esrifieldtypeguid",
        "esrifieldtypeglobalid",
        "esrifieldtypedate",
        "esrifieldtypexml",
        "esrifieldtypeblob",
    }:
        return frozenset({"string"})
    return frozenset()


def _geometry_type(geometry: object) -> str | None:
    if not isinstance(geometry, Mapping):
        return None
    if "x" in geometry and "y" in geometry:
        return "esriGeometryPoint"
    if "points" in geometry:
        return "esriGeometryMultipoint"
    if "paths" in geometry:
        return "esriGeometryPolyline"
    if "rings" in geometry:
        return "esriGeometryPolygon"
    if "xmin" in geometry and "ymin" in geometry:
        return "esriGeometryEnvelope"
    return None


def _url_layer_id(layer_url: str) -> int | None:
    segment = urlsplit(layer_url).path.rstrip("/").rsplit("/", 1)[-1]
    return int(segment) if segment.isdigit() else None


def _child_locators(payload: Mapping[str, Any], layer_url: str) -> list[str]:
    raw_layers = payload.get("layers")
    if not isinstance(raw_layers, list):
        return []
    parent_url = layer_url.rstrip("/").rsplit("/", 1)[0]
    locators: list[str] = []
    for child in raw_layers:
        if not isinstance(child, Mapping):
            continue
        child_id = child.get("id")
        if not isinstance(child_id, int) or isinstance(child_id, bool) or child_id < 0:
            continue
        locators.append(f"{parent_url}/{child_id}")
    return locators


def _query_profile(
    payload: Mapping[str, Any],
    *,
    declared_fields: Sequence[Mapping[str, Any]],
    declared_geometry_type: str | None,
    declared_crs: str | None,
    geometry_requested: bool = True,
    geometry_omitted_reason: str | None = None,
) -> dict[str, Any]:
    features = payload.get("features")
    if not isinstance(features, list):
        raise ValueError("ARCGIS_QUERY_FEATURES_REQUIRED")
    if len(features) > MAX_FEATURES_PER_LAYER:
        raise ValueError("ARCGIS_QUERY_FEATURE_LIMIT_EXCEEDED")
    feature_rows = [item for item in features if isinstance(item, Mapping)]
    if len(feature_rows) != len(features):
        raise ValueError("ARCGIS_QUERY_FEATURE_OBJECT_REQUIRED")
    field_profiles: list[dict[str, Any]] = []
    declared_names: set[str] = set()
    for field in declared_fields:
        name = str(field.get("name") or "")
        if not name:
            continue
        declared_names.add(name)
        present = 0
        nulls = 0
        types: set[str] = set()
        for feature in feature_rows:
            attributes = feature.get("attributes")
            if not isinstance(attributes, Mapping):
                continue
            if name not in attributes:
                continue
            present += 1
            value = attributes[name]
            value_type = _json_type(value)
            types.add(value_type)
            if value is None:
                nulls += 1
        observed_non_null_types = sorted(types - {"null"})
        expected_types = _expected_json_types(field.get("field_type"))
        type_consistent = (
            None
            if not observed_non_null_types or not expected_types
            else set(observed_non_null_types).issubset(expected_types)
        )
        if not feature_rows:
            presence_status = "no_features"
        elif present == len(feature_rows):
            presence_status = "present_in_all_sampled_features"
        elif present:
            presence_status = "present_in_some_sampled_features"
        else:
            presence_status = "absent_in_sample"
        field_profiles.append(
            {
                "field_name": name,
                "declared_type": _clean_text(field.get("field_type"), limit=128),
                "declared_nullable": field.get("nullable"),
                "sampled_feature_count": len(feature_rows),
                "present_feature_count": present,
                "null_value_count": nulls,
                "presence_status": presence_status,
                "observed_json_types": observed_non_null_types,
                "declared_type_consistent": type_consistent,
            }
        )
    unexpected_names: set[str] = set()
    for feature in feature_rows:
        attributes = feature.get("attributes")
        if isinstance(attributes, Mapping):
            unexpected_names.update(
                str(key) for key in attributes if str(key) not in declared_names
            )
    observed_geometry_types = sorted(
        {
            geometry_type
            for geometry_type in (_geometry_type(item.get("geometry")) for item in feature_rows)
            if geometry_type
        }
    )
    null_geometry_count = sum(
        1 for item in feature_rows if not isinstance(item.get("geometry"), Mapping)
    )
    query_crs = _canonical_crs(payload.get("spatialReference"))
    geometry_crs: set[str] = set()
    for feature in feature_rows:
        geometry = feature.get("geometry")
        if isinstance(geometry, Mapping):
            crs = _canonical_crs(geometry.get("spatialReference"))
            if crs:
                geometry_crs.add(crs)
    observed_crs = sorted({value for value in ({query_crs} | geometry_crs) if value})
    if (
        not geometry_requested
        or not feature_rows
        or not observed_geometry_types
        or not observed_crs
        or declared_crs is None
    ):
        geometry_consistency: bool | None = None
    else:
        geometry_consistency = set(observed_geometry_types) == {declared_geometry_type}
    if not geometry_requested or not observed_crs or declared_crs is None:
        crs_consistency: bool | None = None
    else:
        crs_consistency = set(observed_crs) == {declared_crs}
    return {
        "query_capability_observed": True,
        "feature_count": len(feature_rows),
        "feature_limit": MAX_FEATURES_PER_LAYER,
        "exceeded_transfer_limit": payload.get("exceededTransferLimit") is True,
        "field_profiles": field_profiles,
        "unexpected_field_names": sorted(unexpected_names),
        "observed_geometry_types": observed_geometry_types,
        "declared_geometry_type": declared_geometry_type,
        "geometry_requested": geometry_requested,
        "geometry_observation_status": (
            "observed_or_missing_in_response"
            if geometry_requested
            else (geometry_omitted_reason or "not_requested")
        ),
        "geometry_validation_status": (
            "validated"
            if geometry_consistency is not None
            else "unvalidated_missing_geometry_or_crs"
        ),
        "geometry_consistent_with_metadata": geometry_consistency,
        "null_geometry_count": null_geometry_count,
        "observed_crs": observed_crs,
        "declared_crs": declared_crs,
        "crs_observation_status": (
            "observed"
            if observed_crs
            else (
                "not_observed_geometry_not_requested"
                if not geometry_requested
                else "missing_or_contradictory"
            )
        ),
        "crs_consistent_with_metadata": crs_consistency,
        "raw_rows_retained": False,
        "raw_pii_retained": False,
    }


def _metadata_profile(payload: Mapping[str, Any], layer_url: str) -> dict[str, Any]:
    profile = layer_profile(payload, service_url=layer_url)
    capabilities = sorted({str(value) for value in profile.capabilities})
    queryable = "query" in {value.casefold() for value in capabilities}
    expected_layer_id = _url_layer_id(layer_url)
    raw_layer_id = payload.get("id")
    observed_layer_id = (
        raw_layer_id
        if isinstance(raw_layer_id, int) and not isinstance(raw_layer_id, bool)
        else None
    )
    metadata_id_matches = (
        expected_layer_id is not None
        and observed_layer_id is not None
        and observed_layer_id == expected_layer_id
    )
    metadata_type = _clean_text(payload.get("type"), limit=128)
    raw_layers = payload.get("layers")
    layers_metadata_present = isinstance(raw_layers, list)
    child_locators = _child_locators(payload, layer_url)
    type_token = metadata_type.casefold() if metadata_type else ""
    explicit_container_type = bool(
        metadata_type and "service" in type_token and "layer" not in type_token
    )
    if explicit_container_type and layers_metadata_present:
        container_status = "container"
    elif explicit_container_type:
        container_status = "container_without_layers_evidence"
    elif metadata_type:
        container_status = "layer"
    else:
        container_status = "unclassified"
    fields = [
        {
            "name": _clean_text(field.name, limit=256),
            "field_type": _clean_text(field.field_type, limit=128),
            "nullable": field.nullable,
        }
        for field in profile.fields
    ]
    return {
        "metadata_observed": True,
        "layer_id": observed_layer_id,
        "metadata_id": observed_layer_id,
        "metadata_id_expected": expected_layer_id,
        "metadata_id_matches_layer_url": metadata_id_matches,
        "layer_name": _clean_text(profile.name, limit=512),
        "metadata_type": metadata_type,
        "container_status": container_status,
        "container_type_explicit": explicit_container_type,
        "layers_metadata_status": "present" if layers_metadata_present else "missing",
        "layers_metadata_count": len(raw_layers) if layers_metadata_present else None,
        "child_locators": child_locators,
        "resource_kind": profile.resource_kind,
        "capabilities": capabilities,
        "queryable": queryable,
        "query_capability_status": "queryable" if queryable else "not_queryable",
        "query_formats": list(profile.query_formats),
        "supports_pagination": profile.supports_pagination,
        "supports_order_by": profile.supports_order_by,
        "object_id_field": _clean_text(profile.object_id_field, limit=256),
        "geometry_type": _clean_text(profile.geometry_type, limit=128),
        "geometry_declaration_status": (
            "declared" if profile.geometry_type is not None else "missing"
        ),
        "source_crs": _clean_text(profile.source_crs, limit=64),
        "crs_declaration_status": (
            "declared" if profile.source_crs is not None else "missing_or_contradictory"
        ),
        "crs_warning_codes": list(profile.crs_warning_codes),
        "field_count": len(fields),
        "fields": fields,
        "raw_rows_retained": False,
        "raw_pii_retained": False,
    }


def _metadata_cache_usable(value: object) -> bool:
    if not isinstance(value, Mapping):
        return False
    required = {
        "metadata_observed",
        "metadata_id_expected",
        "metadata_id_matches_layer_url",
        "metadata_type",
        "container_status",
        "layers_metadata_status",
        "queryable",
    }
    return required <= set(value)


def _metadata_gate_error(metadata: Mapping[str, Any]) -> ContractViolation | None:
    if metadata.get("metadata_id_matches_layer_url") is not True:
        return ContractViolation(
            "ArcGIS metadata layer ID did not match the assigned layer URL.",
            code="ARCGIS_LAYER_ID_MISMATCH",
            details={
                "expected_layer_id": metadata.get("metadata_id_expected"),
                "observed_layer_id": metadata.get("metadata_id"),
                "metadata_type": metadata.get("metadata_type"),
                "container_status": metadata.get("container_status"),
                "child_locators": metadata.get("child_locators", []),
            },
        )
    if metadata.get("queryable") is not True:
        return ContractViolation(
            "Assigned ArcGIS resource did not advertise the Query capability.",
            code="ARCGIS_QUERY_CAPABILITY_MISSING",
            details={
                "metadata_type": metadata.get("metadata_type"),
                "container_status": metadata.get("container_status"),
                "query_capability_status": metadata.get("query_capability_status"),
                "child_locators": metadata.get("child_locators", []),
            },
        )
    if not metadata.get("fields"):
        return ContractViolation(
            "Assigned ArcGIS layer did not expose field metadata.",
            code="ARCGIS_FIELD_METADATA_MISSING",
            details={"metadata_type": metadata.get("metadata_type")},
        )
    return None


def _error_row(
    row: Mapping[str, Any],
    *,
    started_at: str,
    ended_at: str,
    stage: str,
    error: Exception,
    metadata_evidence: Mapping[str, Any] | None,
    query_evidence: Mapping[str, Any] | None,
) -> dict[str, Any]:
    code, message, retryable, details = _safe_error(error)
    return {
        "assignment_ordinal": row["assignment_ordinal"],
        "source_id": row["source_id"],
        "inventory_record_sha256": row["inventory_record_sha256"],
        "layer_url": row["layer_url"],
        "status": "error",
        "stage": stage,
        "started_at": started_at,
        "ended_at": ended_at,
        "error_code": code,
        "safe_message": message,
        "error_details": details,
        "retryable": retryable,
        "attempts_allowed": MAX_ATTEMPTS,
        "metadata_evidence": dict(metadata_evidence) if metadata_evidence else None,
        "query_evidence": dict(query_evidence) if query_evidence else None,
        "raw_rows_retained": False,
        "raw_pii_retained": False,
        "semantic_auto_promoted": False,
    }


def _read_optional_jsonl(path: Path) -> list[dict[str, Any]]:
    return _read_jsonl_gz(path) if path.is_file() else []


def _dedupe_history(rows: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    history: list[dict[str, Any]] = []
    seen: set[str] = set()
    for row in rows:
        candidate = dict(row)
        key = canonical_json_hash(candidate)
        if key in seen:
            continue
        seen.add(key)
        history.append(candidate)
    return history


def _latest_by_layer(rows: Sequence[Mapping[str, Any]]) -> dict[str, dict[str, Any]]:
    latest: dict[str, dict[str, Any]] = {}
    for row in rows:
        layer_url = row.get("layer_url")
        if isinstance(layer_url, str) and layer_url:
            latest[layer_url] = dict(row)
    return latest


def _attempted_receipt(row: Mapping[str, Any]) -> bool:
    if isinstance(row.get("attempted"), bool):
        return row["attempted"] is True
    return row.get("status") in {"complete", "error"}


def _retry_after_deadline(error: Exception, ended_at: str) -> str | None:
    code, _message, _retryable, details = _safe_error(error)
    seconds = details.get("retry_after_seconds")
    if (
        code not in {"HTTP_RETRY_DEFERRED", "RATE_LIMITED"}
        or not isinstance(seconds, (int, float))
        or isinstance(seconds, bool)
        or seconds <= 0
    ):
        return None
    try:
        ended = datetime.fromisoformat(ended_at)
        if ended.tzinfo is None:
            ended = ended.replace(tzinfo=UTC)
        return (ended + timedelta(seconds=float(seconds))).isoformat()
    except (TypeError, ValueError):
        return None


def _ordered_rows(
    assignments: Sequence[Mapping[str, Any]], rows_by_url: Mapping[str, Mapping[str, Any]]
) -> list[dict[str, Any]]:
    return [
        dict(rows_by_url[str(row["layer_url"])])
        for row in assignments
        if str(row["layer_url"]) in rows_by_url
    ]


def _write_progress(
    output: Path,
    *,
    assignment: Mapping[str, Any],
    receipts_by_url: Mapping[str, Mapping[str, Any]],
    errors_by_url: Mapping[str, Mapping[str, Any]],
    profiles_by_url: Mapping[str, Mapping[str, Any]],
    metadata_cache: Mapping[str, Mapping[str, Any]],
    stage: str,
    current_layer_url: str | None,
    host_deferred_until: str | None,
    error_history: Sequence[Mapping[str, Any]] = (),
) -> None:
    receipts = list(receipts_by_url.values())
    actual_attempted = sorted(
        url for url, receipt in receipts_by_url.items() if _attempted_receipt(receipt)
    )
    completed = sorted(
        url
        for url, receipt in receipts_by_url.items()
        if receipt.get("status") == "complete" and url in profiles_by_url
    )
    failed = sorted(errors_by_url)
    deferred = sorted(
        url
        for url, receipt in receipts_by_url.items()
        if receipt.get("status") == "unattempted_deferred"
    )
    _write_jsonl_gz(output / RECEIPTS_FILENAME, receipts)
    _write_jsonl_gz(output / ERRORS_FILENAME, list(errors_by_url.values()))
    _write_jsonl_gz(output / FIELD_PROFILES_FILENAME, list(profiles_by_url.values()))
    if error_history:
        _write_jsonl_gz(output / ERROR_HISTORY_FILENAME, error_history)
    _write_json(
        output / CHECKPOINT_FILENAME,
        {
            "contract_version": CONTRACT_VERSION,
            "assignment_sha256": assignment["assignment_sha256"],
            "status": "running",
            "stage": stage,
            "current_layer_url": current_layer_url,
            "host_deferred_until": host_deferred_until,
            "assigned_layer_count": EXPECTED_LAYER_COUNT,
            "attempted_layer_urls": actual_attempted,
            "completed_layer_urls": completed,
            "failed_layer_urls": failed,
            "deferred_unattempted_layer_urls": deferred,
            "metadata_completed_layer_urls": sorted(metadata_cache),
            "metadata_profile_layer_urls": sorted(metadata_cache),
            "query_completed_layer_urls": sorted(profiles_by_url),
            "metadata_cache": {key: dict(value) for key, value in metadata_cache.items()},
            "error_history_records": len(error_history),
            "raw_rows_retained": False,
            "raw_pii_retained": False,
        },
    )


async def _run(
    assignment: Mapping[str, Any],
    *,
    output: Path,
    clock: Clock,
) -> dict[str, Any]:
    rows = _assignment_rows(assignment)
    output.mkdir(parents=True, exist_ok=True)
    # This write is deliberately before client construction and before the
    # first fetch: source IDs and parent record hashes cannot drift mid-batch.
    _write_json(output / ASSIGNMENT_FILENAME, dict(assignment))
    checkpoint_path = output / CHECKPOINT_FILENAME
    prior_checkpoint: dict[str, Any] = {}
    if checkpoint_path.is_file():
        value = json.loads(checkpoint_path.read_text(encoding="utf-8"))
        if not isinstance(value, dict):
            raise ValueError("CHECKPOINT_OBJECT_REQUIRED")
        prior_checkpoint = value
        if value.get("assignment_sha256") not in {None, assignment["assignment_sha256"]}:
            raise ValueError("CHECKPOINT_ASSIGNMENT_HASH_MISMATCH")
    receipts_by_url = _latest_by_layer(_read_optional_jsonl(output / RECEIPTS_FILENAME))
    prior_errors = _read_optional_jsonl(output / ERRORS_FILENAME)
    errors_by_url = _latest_by_layer(prior_errors)
    error_history = _dedupe_history(
        [*_read_optional_jsonl(output / ERROR_HISTORY_FILENAME), *prior_errors]
    )
    profiles_by_url = _latest_by_layer(_read_optional_jsonl(output / FIELD_PROFILES_FILENAME))
    metadata_cache = {
        str(key): dict(value)
        for key, value in (prior_checkpoint.get("metadata_cache") or {}).items()
        if isinstance(key, str) and isinstance(value, Mapping)
    }
    for url in list(errors_by_url):
        if receipts_by_url.get(url, {}).get("status") == "complete":
            errors_by_url.pop(url, None)
    for url in list(profiles_by_url):
        if receipts_by_url.get(url, {}).get("status") != "complete":
            profiles_by_url.pop(url, None)
    for url, profile in profiles_by_url.items():
        metadata = profile.get("metadata")
        if isinstance(metadata, Mapping):
            metadata_cache.setdefault(url, dict(metadata))

    host_deferred_until = prior_checkpoint.get("host_deferred_until")
    if not isinstance(host_deferred_until, str) or not host_deferred_until:
        host_deferred_until = None
    _write_progress(
        output,
        assignment=assignment,
        receipts_by_url=receipts_by_url,
        errors_by_url=errors_by_url,
        profiles_by_url=profiles_by_url,
        metadata_cache=metadata_cache,
        stage="starting",
        current_layer_url=None,
        host_deferred_until=host_deferred_until,
        error_history=error_history,
    )

    def deadline_is_active(value: str | None) -> bool:
        if value is None:
            return False
        try:
            deadline = datetime.fromisoformat(value)
            if deadline.tzinfo is None:
                deadline = deadline.replace(tzinfo=UTC)
            return deadline > clock.now_utc()
        except (TypeError, ValueError):
            return False

    def mark_deferred(rows_to_mark: Sequence[Mapping[str, Any]], deadline: str) -> None:
        for pending in rows_to_mark:
            pending_url = str(pending["layer_url"])
            if _attempted_receipt(receipts_by_url.get(pending_url, {})):
                continue
            receipts_by_url[pending_url] = {
                "assignment_ordinal": pending["assignment_ordinal"],
                "source_id": pending["source_id"],
                "inventory_record_sha256": pending["inventory_record_sha256"],
                "layer_url": pending_url,
                "status": "unattempted_deferred",
                "attempted": False,
                "deferred_until": deadline,
                "defer_reason": "HOST_RETRY_AFTER",
                "attempts_allowed": MAX_ATTEMPTS,
                "raw_rows_retained": False,
                "raw_pii_retained": False,
                "semantic_auto_promoted": False,
            }
            errors_by_url.pop(pending_url, None)

    if deadline_is_active(host_deferred_until):
        mark_deferred(rows, host_deferred_until)  # type: ignore[arg-type]

    policy = _host_policy()
    if not deadline_is_active(host_deferred_until):
        host_deferred_until = None
    if host_deferred_until is None:
        with tempfile.TemporaryDirectory(
            prefix="geospatial-values-spool-", dir=output
        ) as spool_dir:
            client = ManagedHttpClient(HostPolicyRegistry([policy]), Path(spool_dir), clock=clock)
            context = RunContext(
                trace_id="source-foundation-geospatial-values",
                pipeline_run_id=f"source-foundation-geospatial-values-{assignment['assignment_sha256'][:16]}",
                package_id="P25",
                idempotency_key=f"source-foundation-geospatial-values-{assignment['assignment_sha256'][:16]}",
                requested_by="release-runner",
            )
            try:
                for row_index, row in enumerate(rows):
                    layer_url = str(row["layer_url"])
                    if (
                        receipts_by_url.get(layer_url, {}).get("status") == "complete"
                        and layer_url in profiles_by_url
                    ):
                        continue
                    if deadline_is_active(host_deferred_until):
                        mark_deferred(rows[row_index:], host_deferred_until)  # type: ignore[arg-type]
                        _write_progress(
                            output,
                            assignment=assignment,
                            receipts_by_url=receipts_by_url,
                            errors_by_url=errors_by_url,
                            profiles_by_url=profiles_by_url,
                            metadata_cache=metadata_cache,
                            stage="host_deferred",
                            current_layer_url=layer_url,
                            host_deferred_until=host_deferred_until,
                            error_history=error_history,
                        )
                        break
                    started_at = clock.now_utc().isoformat()
                    metadata_evidence: dict[str, Any] | None = None
                    query_evidence: dict[str, Any] | None = None
                    current_stage = "metadata_fetch"
                    try:
                        metadata = metadata_cache.get(layer_url)
                        if not _metadata_cache_usable(metadata):
                            metadata = None
                        if metadata is None:
                            metadata_request = _request(
                                row,
                                role="metadata",
                                url=layer_url,
                                query=[("f", "pjson")],
                            )
                            metadata_body, metadata_evidence = await _read_fetch(
                                client, metadata_request, context
                            )
                            current_stage = "metadata_profile"
                            metadata_payload = _json_object(metadata_body)
                            metadata = _metadata_profile(metadata_payload, layer_url)
                            metadata_cache[layer_url] = metadata
                        current_stage = "metadata_profile"
                        _write_progress(
                            output,
                            assignment=assignment,
                            receipts_by_url=receipts_by_url,
                            errors_by_url=errors_by_url,
                            profiles_by_url=profiles_by_url,
                            metadata_cache=metadata_cache,
                            stage="metadata_complete",
                            current_layer_url=layer_url,
                            host_deferred_until=host_deferred_until,
                            error_history=error_history,
                        )
                        metadata_error = _metadata_gate_error(metadata)
                        if metadata_error is not None:
                            raise metadata_error

                        current_stage = "query_fetch"
                        query_request = _request(
                            row,
                            role="query",
                            url=f"{layer_url}/query",
                            query=[
                                ("where", "1=1"),
                                ("outFields", "*"),
                                ("returnGeometry", "true"),
                                ("resultRecordCount", str(MAX_FEATURES_PER_LAYER)),
                                ("f", "pjson"),
                            ],
                        )
                        geometry_requested = True
                        geometry_omitted_reason: str | None = None
                        query_payload: dict[str, Any]
                        try:
                            query_body, query_evidence = await _read_fetch(
                                client, query_request, context
                            )
                            current_stage = "query_profile"
                            query_payload = _json_object(query_body)
                        except ResourceLimitExceeded as query_error:
                            error_code, _message, _retryable, _details = _safe_error(query_error)
                            if error_code != "RESPONSE_TOO_LARGE":
                                raise
                            fallback_request = _request(
                                row,
                                role="query_no_geometry",
                                url=f"{layer_url}/query",
                                query=[
                                    ("where", "1=1"),
                                    ("outFields", "*"),
                                    ("returnGeometry", "false"),
                                    ("resultRecordCount", str(MAX_FEATURES_PER_LAYER)),
                                    ("f", "pjson"),
                                ],
                            )
                            query_evidence = {
                                "primary_failure": _request_failure_evidence(
                                    query_request, query_error
                                ),
                                "fallback_reason": "RESPONSE_TOO_LARGE",
                            }
                            query_body, fallback_evidence = await _read_fetch(
                                client, fallback_request, context
                            )
                            query_evidence["fallback"] = fallback_evidence
                            geometry_requested = False
                            geometry_omitted_reason = "not_requested_due_to_response_bound"
                            current_stage = "query_profile"
                            query_payload = _json_object(query_body)
                        except _ArcGisError as query_error:
                            if not _bounded_id_fallback_allowed(metadata, query_error):
                                raise
                            query_evidence = {
                                "primary_failure": _request_failure_evidence(
                                    query_request, query_error
                                ),
                                "fallback_reason": "UNSUPPORTED_PAGINATION_OR_QUERY",
                            }
                            ids_request = _request(
                                row,
                                role="query_object_ids",
                                url=f"{layer_url}/query",
                                query=[
                                    ("where", "1=1"),
                                    ("returnIdsOnly", "true"),
                                    ("returnGeometry", "false"),
                                    ("f", "pjson"),
                                ],
                            )
                            current_stage = "query_fetch"
                            ids_body, ids_evidence = await _read_fetch(client, ids_request, context)
                            current_stage = "query_profile"
                            ids_payload = _json_object(ids_body)
                            object_ids = _bounded_object_ids(ids_payload)
                            feature_request = _request(
                                row,
                                role="query_object_ids_features",
                                url=f"{layer_url}/query",
                                query=[
                                    ("objectIds", ",".join(str(value) for value in object_ids)),
                                    ("outFields", "*"),
                                    ("returnGeometry", "false"),
                                    ("f", "pjson"),
                                ],
                            )
                            current_stage = "query_fetch"
                            feature_body, feature_evidence = await _read_fetch(
                                client, feature_request, context
                            )
                            query_evidence["ids_request"] = ids_evidence
                            query_evidence["feature_request"] = feature_evidence
                            query_body = feature_body
                            geometry_requested = False
                            geometry_omitted_reason = "not_requested_due_to_unsupported_query"
                            current_stage = "query_profile"
                            query_payload = _json_object(query_body)
                        query_profile = _query_profile(
                            query_payload,
                            declared_fields=metadata["fields"],
                            declared_geometry_type=metadata["geometry_type"],
                            declared_crs=metadata["source_crs"],
                            geometry_requested=geometry_requested,
                            geometry_omitted_reason=geometry_omitted_reason
                            if not geometry_requested
                            else None,
                        )
                        profile = {
                            "assignment_ordinal": row["assignment_ordinal"],
                            "source_id": row["source_id"],
                            "inventory_record_sha256": row["inventory_record_sha256"],
                            "layer_url": layer_url,
                            "layer_name_untrusted": row["layer_name_untrusted"],
                            "metadata": metadata,
                            "query": query_profile,
                            "semantic_status": "unknown",
                            "semantic_auto_promoted": False,
                            "raw_rows_retained": False,
                            "raw_pii_retained": False,
                        }
                        profiles_by_url[layer_url] = profile
                        ended_at = clock.now_utc().isoformat()
                        receipts_by_url[layer_url] = {
                            "assignment_ordinal": row["assignment_ordinal"],
                            "source_id": row["source_id"],
                            "inventory_record_sha256": row["inventory_record_sha256"],
                            "layer_url": layer_url,
                            "status": "complete",
                            "attempted": True,
                            "started_at": started_at,
                            "ended_at": ended_at,
                            "metadata_evidence": metadata_evidence,
                            "query_evidence": query_evidence,
                            "attempts_allowed": MAX_ATTEMPTS,
                            "http_attempt_count": "unknown",
                            "retry_after_honored_by_p07": True,
                            "raw_rows_retained": False,
                            "raw_pii_retained": False,
                            "semantic_auto_promoted": False,
                        }
                        errors_by_url.pop(layer_url, None)
                        _write_progress(
                            output,
                            assignment=assignment,
                            receipts_by_url=receipts_by_url,
                            errors_by_url=errors_by_url,
                            profiles_by_url=profiles_by_url,
                            metadata_cache=metadata_cache,
                            stage="layer_complete",
                            current_layer_url=layer_url,
                            host_deferred_until=host_deferred_until,
                            error_history=error_history,
                        )
                    except Exception as error:
                        evidence = getattr(error, "evidence", None)
                        if isinstance(evidence, Mapping):
                            if current_stage.startswith("metadata_"):
                                metadata_evidence = dict(evidence)
                            else:
                                query_evidence = dict(evidence)
                        ended_at = clock.now_utc().isoformat()
                        failed = _error_row(
                            row,
                            started_at=started_at,
                            ended_at=ended_at,
                            stage=current_stage,
                            error=error,
                            metadata_evidence=metadata_evidence,
                            query_evidence=query_evidence,
                        )
                        failed["attempted"] = True
                        receipts_by_url[layer_url] = failed
                        errors_by_url[layer_url] = failed
                        profiles_by_url.pop(layer_url, None)
                        deadline = _retry_after_deadline(error, ended_at)
                        if deadline is not None:
                            host_deferred_until = deadline
                            failed["deferred_until"] = deadline
                            mark_deferred(rows[row_index + 1 :], deadline)
                        error_history = _dedupe_history([*error_history, failed])
                        _write_progress(
                            output,
                            assignment=assignment,
                            receipts_by_url=receipts_by_url,
                            errors_by_url=errors_by_url,
                            profiles_by_url=profiles_by_url,
                            metadata_cache=metadata_cache,
                            stage=("host_deferred" if deadline else f"{current_stage}_error"),
                            current_layer_url=layer_url,
                            host_deferred_until=host_deferred_until,
                            error_history=error_history,
                        )
                        if deadline is not None:
                            break
            finally:
                await client.close()

    receipts = _ordered_rows(rows, receipts_by_url)
    errors = _ordered_rows(rows, errors_by_url)
    profiles = _ordered_rows(rows, profiles_by_url)
    completed = [
        str(row["layer_url"])
        for row in receipts
        if row.get("status") == "complete" and str(row["layer_url"]) in profiles_by_url
    ]
    actual_attempted = [url for url, row in receipts_by_url.items() if _attempted_receipt(row)]
    deferred = [
        str(row["layer_url"]) for row in receipts if row.get("status") == "unattempted_deferred"
    ]
    status = "complete" if len(completed) == EXPECTED_LAYER_COUNT else "partial"
    _write_jsonl_gz(output / RECEIPTS_FILENAME, receipts)
    _write_jsonl_gz(output / ERRORS_FILENAME, errors)
    _write_jsonl_gz(output / FIELD_PROFILES_FILENAME, profiles)
    if error_history:
        _write_jsonl_gz(output / ERROR_HISTORY_FILENAME, error_history)
    _write_json(
        output / CHECKPOINT_FILENAME,
        {
            "contract_version": CONTRACT_VERSION,
            "assignment_sha256": assignment["assignment_sha256"],
            "status": status,
            "stage": "complete" if status == "complete" else "partial",
            "current_layer_url": None,
            "host_deferred_until": host_deferred_until,
            "assigned_layer_count": EXPECTED_LAYER_COUNT,
            "attempted_layer_urls": sorted(actual_attempted),
            "completed_layer_urls": sorted(completed),
            "failed_layer_urls": sorted(errors_by_url),
            "deferred_unattempted_layer_urls": sorted(deferred),
            "metadata_completed_layer_urls": sorted(metadata_cache),
            "metadata_profile_layer_urls": sorted(metadata_cache),
            "query_completed_layer_urls": sorted(profiles_by_url),
            "metadata_cache": metadata_cache,
            "error_history_records": len(error_history),
            "raw_rows_retained": False,
            "raw_pii_retained": False,
        },
    )
    report = _report(
        status,
        assignment,
        receipts,
        profiles,
        errors,
        error_history=error_history,
    )
    (output / REPORT_FILENAME).write_text(report, encoding="utf-8")
    artifact_paths = [
        output / ASSIGNMENT_FILENAME,
        output / RECEIPTS_FILENAME,
        output / ERRORS_FILENAME,
        output / FIELD_PROFILES_FILENAME,
        output / CHECKPOINT_FILENAME,
        output / REPORT_FILENAME,
    ]
    if error_history:
        artifact_paths.append(output / ERROR_HISTORY_FILENAME)
    metadata_inspection_path = output / METADATA_INSPECTION_FILENAME
    if metadata_inspection_path.is_file():
        artifact_paths.append(metadata_inspection_path)
    artifacts = {path.name: _artifact_declaration(path) for path in artifact_paths}
    manifest = {
        "version": VERSION,
        "contract_version": CONTRACT_VERSION,
        "status": status,
        "assignment_sha256": assignment["assignment_sha256"],
        "host_deferred_until": host_deferred_until,
        "raw_rows_retained": False,
        "raw_pii_retained": False,
        "semantic_auto_promoted": False,
        "resource_ledger_required": False,
        "counts": {
            "assigned_layers": EXPECTED_LAYER_COUNT,
            "attempted_layers": len(actual_attempted),
            "completed_layers": len(completed),
            "error_layers": len(errors),
            "deferred_unattempted_layers": len(deferred),
            "metadata_completed_layers": len(metadata_cache),
            "metadata_profile_layers": len(metadata_cache),
            "query_completed_layers": len(profiles),
            "field_profile_layers": len(profiles),
            "error_history_records": len(error_history),
        },
        "count_definitions": _count_definitions(),
        "artifacts": artifacts,
        "hosts": [ALLOWED_HOST],
        "invariants": {
            "assignment_frozen_before_fetch": True,
            "source_ids_and_record_hashes_frozen": True,
            "max_response_bytes": MAX_RESPONSE_BYTES,
            "max_features_per_layer": MAX_FEATURES_PER_LAYER,
            "max_attempts": MAX_ATTEMPTS,
            "total_fetch_deadline_seconds": TOTAL_FETCH_DEADLINE_SECONDS,
            "max_concurrency_per_host": 1,
            "retry_after_honored_by_p07": True,
            "raw_spool_retained": False,
            "raw_rows_retained": False,
            "raw_pii_retained": False,
            "semantic_auto_promoted": False,
            "socrata_calls": 0,
            "error_history_retained": bool(error_history),
        },
    }
    if metadata_inspection_path.is_file():
        inspection = json.loads(metadata_inspection_path.read_text(encoding="utf-8"))
        if isinstance(inspection, Mapping):
            inspection_layers = inspection.get("layers")
            manifest["metadata_inspection"] = {
                "artifact": METADATA_INSPECTION_FILENAME,
                "target_layer_count": len(inspection_layers)
                if isinstance(inspection_layers, list)
                else None,
                "status": inspection.get("status"),
            }
    _write_json(output / MANIFEST_FILENAME, manifest)
    return manifest


def _mgn_assignment_rows(assignment: Mapping[str, Any]) -> list[dict[str, Any]]:
    rows = [
        row
        for row in _assignment_rows(assignment)
        if row["service_url"].endswith(MGN_SERVICE_SUFFIX) and row["layer_id"] in MGN_LAYER_IDS
    ]
    if {row["layer_id"] for row in rows} != MGN_LAYER_IDS:
        raise ValueError("MGN_METADATA_ASSIGNMENT_NOT_EXACTLY_THREE_LAYERS")
    return sorted(rows, key=lambda row: row["layer_id"])


def _count_definitions() -> dict[str, str]:
    return {
        "assigned_layers": "Frozen exact layer assignments before any fetch.",
        "metadata_completed_layers": (
            "Layers with a retained structural metadata profile in the checkpoint; "
            "this includes layers whose bounded query later failed."
        ),
        "metadata_profile_layers": (
            "Alias for metadata_completed_layers, retained for generic component consumers."
        ),
        "query_completed_layers": "Layers with a retained bounded query field/geometry profile.",
        "completed_layers": "Layers with both retained metadata and bounded query profiles.",
    }


async def _refresh_mgn_metadata(
    assignment: Mapping[str, Any],
    *,
    output: Path,
    clock: Clock,
) -> dict[str, Any]:
    rows = _mgn_assignment_rows(assignment)
    checkpoint_path = output / CHECKPOINT_FILENAME
    checkpoint = json.loads(checkpoint_path.read_text(encoding="utf-8"))
    if checkpoint.get("assignment_sha256") != assignment["assignment_sha256"]:
        raise ValueError("CHECKPOINT_ASSIGNMENT_HASH_MISMATCH")
    profiles_by_url = _latest_by_layer(_read_optional_jsonl(output / FIELD_PROFILES_FILENAME))
    metadata_cache = {
        str(key): dict(value)
        for key, value in (checkpoint.get("metadata_cache") or {}).items()
        if isinstance(key, str) and isinstance(value, Mapping)
    }
    for url, profile in profiles_by_url.items():
        metadata = profile.get("metadata")
        if isinstance(metadata, Mapping):
            metadata_cache.setdefault(url, dict(metadata))

    refresh_rows: list[dict[str, Any]] = []
    refreshed_urls: list[str] = []
    errors: list[dict[str, Any]] = []
    policy = _host_policy()
    with tempfile.TemporaryDirectory(
        prefix="geospatial-values-metadata-spool-", dir=output
    ) as spool_dir:
        client = ManagedHttpClient(HostPolicyRegistry([policy]), Path(spool_dir), clock=clock)
        context = RunContext(
            trace_id="source-foundation-geospatial-values-metadata-refresh",
            pipeline_run_id=(
                f"source-foundation-geospatial-values-metadata-refresh-"
                f"{assignment['assignment_sha256'][:16]}"
            ),
            package_id="P25",
            idempotency_key=(
                f"source-foundation-geospatial-values-metadata-refresh-"
                f"{assignment['assignment_sha256'][:16]}"
            ),
            requested_by="release-runner",
        )
        try:
            for row in rows:
                layer_url = str(row["layer_url"])
                cached = metadata_cache.get(layer_url)
                if _metadata_cache_usable(cached):
                    refresh_rows.append(
                        {
                            "assignment_ordinal": row["assignment_ordinal"],
                            "source_id": row["source_id"],
                            "layer_url": layer_url,
                            "status": "reused",
                            "metadata": cached,
                            "raw_rows_retained": False,
                            "raw_pii_retained": False,
                        }
                    )
                    continue
                started_at = clock.now_utc().isoformat()
                evidence: dict[str, Any] | None = None
                try:
                    request = _request(
                        row,
                        role="metadata_refresh",
                        url=layer_url,
                        query=[("f", "pjson")],
                    )
                    body, evidence = await _read_fetch(client, request, context)
                    metadata = _metadata_profile(_json_object(body), layer_url)
                    metadata_cache[layer_url] = metadata
                    refreshed_urls.append(layer_url)
                    refresh_rows.append(
                        {
                            "assignment_ordinal": row["assignment_ordinal"],
                            "source_id": row["source_id"],
                            "layer_url": layer_url,
                            "status": "refreshed",
                            "metadata": metadata,
                            "evidence": evidence,
                            "retrieved_at": started_at,
                            "raw_rows_retained": False,
                            "raw_pii_retained": False,
                        }
                    )
                except Exception as error:
                    code, message, retryable, details = _safe_error(error)
                    failure = {
                        "assignment_ordinal": row["assignment_ordinal"],
                        "source_id": row["source_id"],
                        "layer_url": layer_url,
                        "status": "error",
                        "error_code": code,
                        "safe_message": message,
                        "error_details": details,
                        "retryable": retryable,
                        "started_at": started_at,
                        "ended_at": clock.now_utc().isoformat(),
                        "evidence": evidence,
                        "raw_rows_retained": False,
                        "raw_pii_retained": False,
                        "semantic_auto_promoted": False,
                    }
                    errors.append(failure)
                    refresh_rows.append(failure)
        finally:
            await client.close()

    metadata_urls = sorted(metadata_cache)
    checkpoint["metadata_cache"] = metadata_cache
    checkpoint["metadata_completed_layer_urls"] = metadata_urls
    checkpoint["metadata_profile_layer_urls"] = metadata_urls
    checkpoint["metadata_cache_source_counts"] = {
        "profile_backfill_or_prior_cache": len(metadata_cache) - len(refreshed_urls),
        "refreshed": len(refreshed_urls),
    }
    checkpoint["metadata_refresh"] = {
        "target_layer_count": len(rows),
        "refreshed_layer_count": len(refreshed_urls),
        "error_layer_count": len(errors),
        "status": "complete" if not errors else "partial",
    }
    checkpoint["stage"] = "metadata_refresh_complete"
    _write_json(checkpoint_path, checkpoint)

    inspection = {
        "version": VERSION,
        "contract_version": CONTRACT_VERSION,
        "assignment_sha256": assignment["assignment_sha256"],
        "status": "complete" if not errors else "partial",
        "target": "Divipola/Serv_DIVIPOLA_MGN_2024/MapServer/{305,317,319}",
        "layers": refresh_rows,
        "raw_rows_retained": False,
        "raw_pii_retained": False,
        "semantic_auto_promoted": False,
    }
    inspection_path = output / METADATA_INSPECTION_FILENAME
    _write_json(inspection_path, inspection)

    manifest_path = output / MANIFEST_FILENAME
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["version"] = VERSION
    manifest["raw_rows_retained"] = False
    manifest["raw_pii_retained"] = False
    manifest["semantic_auto_promoted"] = False
    manifest["resource_ledger_required"] = False
    manifest["counts"]["metadata_completed_layers"] = len(metadata_cache)
    manifest["counts"]["metadata_profile_layers"] = len(metadata_cache)
    manifest["count_definitions"] = _count_definitions()
    manifest["metadata_inspection"] = {
        "artifact": METADATA_INSPECTION_FILENAME,
        "target_layer_count": len(rows),
        "refreshed_layer_count": len(refreshed_urls),
        "error_layer_count": len(errors),
    }
    artifact_names = list(manifest.get("artifacts", {}))
    if METADATA_INSPECTION_FILENAME not in artifact_names:
        artifact_names.append(METADATA_INSPECTION_FILENAME)
    manifest["artifacts"] = {
        name: _artifact_declaration(output / name)
        for name in artifact_names
        if (output / name).is_file()
    }
    _write_json(manifest_path, manifest)
    return inspection


def refresh_mgn_metadata(
    assignment_path: Path, output: Path, *, clock: Clock | None = None
) -> dict[str, Any]:
    """Refresh only the three assigned MGN metadata documents when not retained."""

    assignment = load_assignment(assignment_path)
    return asyncio.run(
        _refresh_mgn_metadata(assignment, output=output, clock=clock or _SystemClock())
    )


def _artifact_declaration(path: Path) -> dict[str, Any]:
    return {
        "records": _record_count(path) if path.name.endswith(".jsonl.gz") else None,
        "sha256": _sha256_file(path),
    }


def _record_count(path: Path) -> int:
    return len(_read_jsonl_gz(path)) if path.name.endswith(".jsonl.gz") else 1


def _report(
    status: str,
    assignment: Mapping[str, Any],
    receipts: Sequence[Mapping[str, Any]],
    profiles: Sequence[Mapping[str, Any]],
    errors: Sequence[Mapping[str, Any]],
    error_history: Sequence[Mapping[str, Any]] = (),
) -> str:
    lines = [
        "# Geospatial values source-foundation batch",
        "",
        f"Contract version: `{CONTRACT_VERSION}`",
        f"Status: `{status}`",
        "",
        f"- Frozen assignments: {len(assignment['layers'])}",
        f"- Complete metadata-plus-query layers: "
        f"{sum(row.get('status') == 'complete' for row in receipts)}",
        f"- Error receipts: {len(errors)}",
        f"- Preserved historical error receipts: {len(error_history)}",
        f"- Structural field profiles: {len(profiles)}",
        f"- Query feature bound: {MAX_FEATURES_PER_LAYER} per layer",
        f"- Response bound: {MAX_RESPONSE_BYTES} bytes per request",
        "- HTTP: P07 managed GET, one request at a time for the allowlisted host, "
        "two attempts maximum",
        "- Retention: raw response spools, feature rows, attribute values, and "
        "coordinates removed/not retained",
        "- Semantics: unknown; no automatic promotion",
        "",
        "## Layer receipts",
        "",
        "| ordinal | source ID | layer | status | fields | sampled features | "
        "geometry/CRS consistent |",
        "| ---: | --- | --- | --- | ---: | ---: | --- |",
    ]
    profiles_by_url = {str(row.get("layer_url")): row for row in profiles}
    for receipt in receipts:
        url = str(receipt.get("layer_url"))
        profile = profiles_by_url.get(url)
        if profile:
            metadata = profile["metadata"]
            query = profile["query"]
            consistency = (
                f"{query.get('geometry_consistent_with_metadata')}"
                f"/{query.get('crs_consistent_with_metadata')}"
            )
            fields = metadata.get("field_count", 0)
            sampled = query.get("feature_count", 0)
        else:
            consistency = "n/a"
            fields = "n/a"
            sampled = "n/a"
        lines.append(
            f"| {receipt.get('assignment_ordinal')} | `{receipt.get('source_id')}` | "
            f"`{url.rsplit('/', 1)[-1]}` | `{receipt.get('status')}` | {fields} | "
            f"{sampled} | {consistency} |"
        )
    if errors:
        lines.extend(["", "## Errors", ""])
        for error in errors:
            lines.append(
                f"- ordinal {error.get('assignment_ordinal')}: `{error.get('stage')}` "
                f"`{error.get('error_code')}` — {error.get('safe_message')}"
            )
    lines.append("")
    return "\n".join(lines)


def validate_artifacts(output: Path, manifest: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """Validate counts, hashes, privacy flags, and truthful completion status."""

    manifest_value = dict(manifest or json.loads((output / MANIFEST_FILENAME).read_text()))
    assignment = load_assignment(output / ASSIGNMENT_FILENAME)
    receipts = _read_jsonl_gz(output / RECEIPTS_FILENAME)
    errors = _read_jsonl_gz(output / ERRORS_FILENAME)
    profiles = _read_jsonl_gz(output / FIELD_PROFILES_FILENAME)
    error_history = _read_optional_jsonl(output / ERROR_HISTORY_FILENAME)
    checkpoint = json.loads((output / CHECKPOINT_FILENAME).read_text(encoding="utf-8"))
    forbidden_keys: set[str] = set()
    has_email = False

    def scan(value: object) -> None:
        nonlocal has_email
        if isinstance(value, Mapping):
            for key, child in value.items():
                key_text = str(key)
                if key_text.casefold() in _FORBIDDEN_OUTPUT_KEYS:
                    forbidden_keys.add(key_text)
                scan(child)
        elif isinstance(value, Sequence) and not isinstance(value, (str, bytes, bytearray)):
            for child in value:
                scan(child)
        elif isinstance(value, str) and _EMAIL_RE.search(value):
            has_email = True

    scan(receipts)
    scan(errors)
    scan(profiles)
    scan(error_history)
    assignment_urls = {str(row["layer_url"]) for row in assignment["layers"]}
    receipt_urls = [str(row.get("layer_url")) for row in receipts]
    error_urls = [str(row.get("layer_url")) for row in errors]
    profile_urls = [str(row.get("layer_url")) for row in profiles]
    complete_urls = {
        str(row.get("layer_url")) for row in receipts if row.get("status") == "complete"
    }
    attempted_urls = {str(row.get("layer_url")) for row in receipts if _attempted_receipt(row)}
    deferred_urls = {
        str(row.get("layer_url")) for row in receipts if row.get("status") == "unattempted_deferred"
    }
    metadata_checkpoint_urls = checkpoint.get("metadata_completed_layer_urls")
    metadata_completed_urls = (
        {str(value) for value in metadata_checkpoint_urls}
        if isinstance(metadata_checkpoint_urls, list)
        else set()
    )
    expected_status = (
        "complete"
        if (
            len(receipts) == EXPECTED_LAYER_COUNT
            and not errors
            and len(profiles) == EXPECTED_LAYER_COUNT
            and set(receipt_urls) == assignment_urls
            and set(profile_urls) == assignment_urls
            and complete_urls == assignment_urls
        )
        else "partial"
    )
    failures: list[str] = []
    if manifest_value.get("version") != VERSION:
        failures.append("manifest_version")
    if manifest_value.get("raw_rows_retained") is not False:
        failures.append("manifest_raw_rows_flag")
    if manifest_value.get("raw_pii_retained") is not False:
        failures.append("manifest_raw_pii_flag")
    if manifest_value.get("semantic_auto_promoted") is not False:
        failures.append("manifest_semantic_flag")
    if manifest_value.get("resource_ledger_required") is not False:
        failures.append("manifest_resource_ledger_required")
    if len(assignment["layers"]) != EXPECTED_LAYER_COUNT:
        failures.append("assignment_count")
    if len(receipts) != EXPECTED_LAYER_COUNT:
        failures.append("receipt_count")
    if len(set(receipt_urls)) != len(receipt_urls) or set(receipt_urls) != assignment_urls:
        failures.append("receipt_layer_set")
    if len(set(error_urls)) != len(error_urls) or not set(error_urls) <= assignment_urls:
        failures.append("error_layer_set")
    if len(set(profile_urls)) != len(profile_urls) or not set(profile_urls) <= assignment_urls:
        failures.append("profile_layer_set")
    if not set(profile_urls) <= complete_urls:
        failures.append("profile_without_complete_receipt")
    if complete_urls - set(profile_urls):
        failures.append("complete_receipt_without_profile")
    if deferred_urls & attempted_urls:
        failures.append("deferred_attempted")
    for row in (*receipts, *errors, *profiles):
        if row.get("status") in {"complete", "error"} and row.get("attempted") is False:
            failures.append("attempted_flag_false")
            break
        if row.get("status") == "unattempted_deferred" and row.get("attempted") is not False:
            failures.append("deferred_attempted_flag")
            break
    if manifest_value.get("status") != expected_status:
        failures.append("manifest_status")
    if checkpoint.get("status") != expected_status:
        failures.append("checkpoint_status")
    if checkpoint.get("assignment_sha256") != assignment["assignment_sha256"]:
        failures.append("checkpoint_assignment_hash")
    checkpoint_sets = {
        "attempted_layer_urls": attempted_urls,
        "completed_layer_urls": set(profile_urls),
        "failed_layer_urls": set(error_urls),
        "deferred_unattempted_layer_urls": deferred_urls,
        "query_completed_layer_urls": set(profile_urls),
    }
    for key, expected in checkpoint_sets.items():
        value = checkpoint.get(key)
        if value is not None and {str(item) for item in value} != expected:
            failures.append(f"checkpoint_{key}")
    if not metadata_completed_urls <= assignment_urls:
        failures.append("checkpoint_metadata_layer_set")
    metadata_profile_checkpoint_urls = checkpoint.get("metadata_profile_layer_urls")
    if (
        metadata_profile_checkpoint_urls is not None
        and {str(value) for value in metadata_profile_checkpoint_urls} != metadata_completed_urls
    ):
        failures.append("checkpoint_metadata_profile_layer_set")
    for profile in profiles:
        metadata = profile.get("metadata")
        if isinstance(metadata, Mapping):
            if metadata.get("metadata_id_matches_layer_url") is False:
                failures.append("metadata_layer_id_mismatch")
            if metadata.get("queryable") is False:
                failures.append("profile_nonqueryable")
    if error_history:
        history_keys = {canonical_json_hash(row) for row in error_history}
        if any(canonical_json_hash(row) not in history_keys for row in errors):
            failures.append("error_history_missing_active_error")
    if checkpoint.get("error_history_records") is not None and checkpoint.get(
        "error_history_records"
    ) != len(error_history):
        failures.append("checkpoint_error_history_count")
    deferred_deadlines = {
        str(row.get("deferred_until"))
        for row in receipts
        if row.get("status") == "unattempted_deferred"
    }
    host_deferred_until = checkpoint.get("host_deferred_until")
    if len(deferred_deadlines) > 1:
        failures.append("deferred_deadline_inconsistent")
    if deferred_deadlines and host_deferred_until not in deferred_deadlines:
        failures.append("checkpoint_deferred_deadline")
    counts = manifest_value.get("counts")
    if isinstance(counts, Mapping):
        count_values = {
            "assigned_layers": EXPECTED_LAYER_COUNT,
            "attempted_layers": len(attempted_urls),
            "completed_layers": len(set(profile_urls)),
            "error_layers": len(errors),
            "deferred_unattempted_layers": len(deferred_urls),
            "metadata_completed_layers": len(metadata_completed_urls),
            "metadata_profile_layers": len(metadata_completed_urls),
            "query_completed_layers": len(profiles),
            "field_profile_layers": len(profiles),
            "error_history_records": len(error_history),
        }
        for key, actual in count_values.items():
            if key in counts and counts[key] != actual:
                failures.append(f"manifest_{key}")
    artifacts = manifest_value.get("artifacts")
    if isinstance(artifacts, Mapping):
        for name, artifact in artifacts.items():
            path = output / str(name)
            if not path.is_file() or not isinstance(artifact, Mapping):
                failures.append(f"artifact_missing:{name}")
                continue
            if artifact.get("sha256") != _sha256_file(path):
                failures.append(f"artifact_hash:{name}")
            if path.name.endswith(".jsonl.gz"):
                if artifact.get("records") != _record_count(path):
                    failures.append(f"artifact_records:{name}")
            elif artifact.get("records") is not None:
                failures.append(f"artifact_records_non_jsonl:{name}")
    if forbidden_keys:
        failures.append("raw_value_key")
    if has_email:
        failures.append("email_detected")
    if any(
        row.get("raw_rows_retained") is not False
        for row in (*receipts, *errors, *profiles, *error_history)
    ):
        failures.append("raw_rows_flag")
    if any(
        row.get("raw_pii_retained") is not False
        for row in (*receipts, *errors, *profiles, *error_history)
    ):
        failures.append("raw_pii_flag")
    return {
        "status": "pass" if not failures else "fail",
        "failures": failures,
        "assignment_layers": len(assignment["layers"]),
        "receipts": len(receipts),
        "errors": len(errors),
        "profiles": len(profiles),
        "error_history": len(error_history),
        "attempted_layers": len(attempted_urls),
        "deferred_unattempted_layers": len(deferred_urls),
        "forbidden_keys": sorted(forbidden_keys),
        "email_detected": has_email,
    }


def run_live(assignment_path: Path, output: Path, *, clock: Clock | None = None) -> dict[str, Any]:
    """Run the exact frozen batch; no discovery or implicit layer substitution occurs."""

    assignment = load_assignment(assignment_path)
    return asyncio.run(_run(assignment, output=output, clock=clock or _SystemClock()))


def independent_validate(output: Path) -> dict[str, Any]:
    """Re-read only persisted artifacts and independently recompute acceptance."""

    return validate_artifacts(output)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--assignment", type=Path)
    modes = parser.add_mutually_exclusive_group(required=True)
    modes.add_argument("--live", action="store_true", help="execute the bounded P07 batch")
    modes.add_argument(
        "--validate-only",
        action="store_true",
        help="re-read persisted artifacts without network access",
    )
    modes.add_argument(
        "--refresh-mgn-metadata",
        action="store_true",
        help="refresh only the three assigned MGN metadata documents",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    if args.validate_only:
        validation = independent_validate(args.output)
        print(json.dumps({"validation": validation}, sort_keys=True))
        return 0 if validation["status"] == "pass" else 1
    if args.assignment is None:
        raise SystemExit("--assignment is required with the selected network mode.")
    if args.refresh_mgn_metadata:
        inspection = refresh_mgn_metadata(args.assignment, args.output)
        validation = independent_validate(args.output)
        print(json.dumps({"inspection": inspection, "validation": validation}, sort_keys=True))
        return 0 if validation["status"] == "pass" else 1
    manifest = run_live(args.assignment, args.output)
    validation = independent_validate(args.output)
    print(json.dumps({"manifest": manifest, "validation": validation}, sort_keys=True))
    return 0 if validation["status"] == "pass" else 1


if __name__ == "__main__":
    raise SystemExit(main())
