#!/usr/bin/env python3
"""Build a current Socrata metadata-and-exact-count inventory.

The command reuses an exact count only when its successful response receipt was
observed at or after the live catalog's data revision.  It recovers those
receipts from the 16 bounded semantic-audit batches and the later live refresh,
then queries only missing or stale counts.  A three-row sample is never accepted
as a row count.

For metadata, the frozen source payload is reused only while the live metadata
revision is unchanged.  New or changed source payloads are fetched from
``/api/views/{dataset_id}``.  The final gzip JSONL contains source metadata and
an exact row count for every current dataset; it deliberately omits sampled data
rows.
"""

from __future__ import annotations

import argparse
import gzip
import io
import json
import re
import sqlite3
import time
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import UTC, datetime, timedelta
from itertools import pairwise
from pathlib import Path
from typing import Any

from registry_resolution import (
    SOCRATA_DOMAIN,
    SocrataHttpClient,
    _json_response,
    _metadata_profile,
    _resource_id,
    _version_token,
    canonical_hash,
    canonical_json_bytes,
    read_jsonl_gz,
    sha256_file,
    utc_now,
)

CONTRACT_VERSION = "socrata-registry-snapshot/1.0.0"
COUNT_CONTRACT_VERSION = "socrata-exact-count/1.0.0"
ASSET_INVENTORY_ID = "uzcf-b9dh"
HASH64 = re.compile(r"^[0-9a-f]{64}$")
DATASET_ID = re.compile(r"^[a-z0-9]{4}-[a-z0-9]{4}$")

# These two very large SECOP tables do not finish a whole-table count within
# the bounded request window.  Their chosen fields are observed timestamp
# columns that support disjoint range counts.  The fallback verifies that the
# source row revision is stable before and after summing every range.
PARTITION_COUNT_FIELDS: dict[str, tuple[str, str]] = {
    "u8cx-r425": (":created_at", "fixed_timestamp"),
    "wi7w-2nvm": ("fecha_de_registro", "floating_timestamp"),
}
MAX_PARTITION_PROBES = 2_000
MAX_PARTITION_DEPTH = 40

# Each worker used a slightly different review schema.  The paths below point
# only to the exact count scalar and its successful HTTP response receipt.
_BATCH_COUNT_PATHS: dict[int, tuple[tuple[str, ...], tuple[str, ...]]] = {
    1: (("row_count",), ("request_receipts", "count")),
    2: (("live_evidence", "live_row_count"), ("live_evidence", "count_request")),
    3: (("live_evidence", "row_count"), ("request_receipts", "count")),
    4: (("live_evidence", "row_count"), ("live_evidence", "count_request")),
    5: (
        ("row_count_from_live_count",),
        ("evidence", "live_value_evidence", "count_request"),
    ),
    6: (("row_count_observed_live",), ("request_receipts", "count")),
    7: (("row_count",), ("request_receipts", "count")),
    8: (("live_evidence", "row_count"), ("live_evidence", "count_request")),
    9: (("live_access", "count", "row_count"), ("live_access", "count")),
    10: (("live_evidence", "row_count"), ("live_evidence", "count_request")),
    11: (("row_count",), ("request_receipts", "count_request")),
    12: (("evidence", "row_count"), ("count_request",)),
    13: (("row_count",), ("request_receipts", "count_request")),
    14: (("live_access", "row_count"), ("live_access", "count_request")),
    15: (("row_count",), ("count_request",)),
}


def _nested(value: object, path: Sequence[str]) -> object:
    for key in path:
        if not isinstance(value, Mapping):
            return None
        value = value.get(key)
    return value


def _parse_utc(value: object) -> datetime | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)


def _write_jsonl_gz(path: Path, rows: Iterable[Mapping[str, Any]]) -> tuple[int, str]:
    path.parent.mkdir(parents=True, exist_ok=True)
    count = 0
    with path.open("wb") as raw:
        with gzip.GzipFile(filename="", mode="wb", fileobj=raw, mtime=0) as compressed:
            with io.TextIOWrapper(compressed, encoding="utf-8", newline="\n") as text:
                for row in rows:
                    text.write(canonical_json_bytes(dict(row)).decode())
                    text.write("\n")
                    count += 1
    return count, sha256_file(path)


def _successful_count(value: object, receipt: object) -> bool:
    return bool(
        isinstance(value, int)
        and not isinstance(value, bool)
        and value >= 0
        and isinstance(receipt, Mapping)
        and receipt.get("ok") is True
        and isinstance(receipt.get("response_sha256"), str)
        and HASH64.fullmatch(str(receipt["response_sha256"]))
    )


def _batch_records(batch_dir: Path) -> Iterable[dict[str, Any]]:
    review_paths = list(batch_dir.glob("semantic-audit.jsonl.gz"))
    if not review_paths:
        review_paths = list(batch_dir.glob("dataset_semantic_reviews.jsonl.gz"))
    if review_paths:
        yield from read_jsonl_gz(review_paths[0])
        return
    databases = list(batch_dir.glob("*.sqlite"))
    if len(databases) != 1:
        raise ValueError(f"COUNT_BATCH_SOURCE_MISSING:{batch_dir.name}")
    database = databases[0]
    connection = sqlite3.connect(f"file:{database}?mode=ro", uri=True)
    try:
        columns = {str(row[1]) for row in connection.execute("PRAGMA table_info(results)")}
        payload_column = "payload_json" if "payload_json" in columns else "payload"
        if payload_column not in columns:
            raise ValueError(f"COUNT_BATCH_PAYLOAD_MISSING:{batch_dir.name}")
        query = (
            "SELECT payload_json FROM results"
            if payload_column == "payload_json"
            else "SELECT payload FROM results"
        )
        for (payload,) in connection.execute(query):
            record = json.loads(payload)
            if not isinstance(record, dict):
                raise ValueError(f"COUNT_BATCH_RECORD_INVALID:{batch_dir.name}")
            yield record
    finally:
        connection.close()


def _audit_count_evidence(audit_root: Path) -> dict[str, dict[str, Any]]:
    evidence: dict[str, dict[str, Any]] = {}
    for batch_number, (count_path, receipt_path) in _BATCH_COUNT_PATHS.items():
        batch_dir = audit_root / f"batch_{batch_number:02d}"
        sources = list(batch_dir.glob("semantic-audit.jsonl.gz")) or list(
            batch_dir.glob("dataset_semantic_reviews.jsonl.gz")
        )
        if not sources:
            sources = list(batch_dir.glob("*.sqlite"))
        if len(sources) != 1:
            raise ValueError(f"COUNT_BATCH_SOURCE_AMBIGUOUS:{batch_dir.name}")
        source_hash = sha256_file(sources[0])
        for record in _batch_records(batch_dir):
            dataset_id = str(record.get("dataset_id") or "").casefold()
            row_count = _nested(record, count_path)
            receipt = _nested(record, receipt_path)
            if batch_number == 4 and not _successful_count(row_count, receipt):
                recovery_receipts = _nested(record, ("live_evidence", "recovery_receipts"))
                if isinstance(recovery_receipts, list):
                    for candidate in recovery_receipts:
                        if not isinstance(candidate, Mapping) or candidate.get("stage") != "count":
                            continue
                        recovered = candidate.get("request")
                        if _successful_count(row_count, recovered):
                            receipt = recovered
                            break
            if not _successful_count(row_count, receipt):
                continue
            if DATASET_ID.fullmatch(dataset_id) is None or dataset_id in evidence:
                raise ValueError(f"COUNT_BATCH_DATASET_INVALID:{dataset_id}")
            if not isinstance(receipt, Mapping):
                raise ValueError(f"COUNT_BATCH_RECEIPT_INVALID:{dataset_id}")
            evidence[dataset_id] = {
                "row_count": row_count,
                "count_observed_at": record.get("retrieved_at"),
                "count_response_sha256": receipt["response_sha256"],
                "count_evidence_source": f"semantic_audit_batch_{batch_number:02d}",
                "count_source_artifact_sha256": source_hash,
            }

    batch_dir = audit_root / "batch_16"
    databases = list(batch_dir.glob("*.sqlite"))
    if len(databases) != 1:
        raise ValueError("COUNT_BATCH_SOURCE_AMBIGUOUS:batch_16")
    database = databases[0]
    source_hash = sha256_file(database)
    connection = sqlite3.connect(f"file:{database}?mode=ro", uri=True)
    connection.row_factory = sqlite3.Row
    try:
        rows = connection.execute(
            "SELECT dataset_id, row_count, receipt_json, updated_at "
            "FROM request_results WHERE stage = 'count'"
        )
        for row in rows:
            dataset_id = str(row["dataset_id"] or "").casefold()
            receipt = json.loads(row["receipt_json"])
            if not _successful_count(row["row_count"], receipt):
                continue
            if DATASET_ID.fullmatch(dataset_id) is None or dataset_id in evidence:
                raise ValueError(f"COUNT_BATCH_DATASET_INVALID:{dataset_id}")
            evidence[dataset_id] = {
                "row_count": row["row_count"],
                "count_observed_at": row["updated_at"],
                "count_response_sha256": receipt["response_sha256"],
                "count_evidence_source": "semantic_audit_batch_16",
                "count_source_artifact_sha256": source_hash,
            }
    finally:
        connection.close()
    return evidence


def _merge_live_refresh_counts(
    evidence: dict[str, dict[str, Any]], live_refresh_path: Path
) -> None:
    source_hash = sha256_file(live_refresh_path)
    for record in read_jsonl_gz(live_refresh_path):
        dataset_id = str(record.get("dataset_id") or "").casefold()
        count = record.get("count")
        count = count if isinstance(count, Mapping) else {}
        row_count = count.get("row_count")
        if not (
            count.get("status") == "ok"
            and isinstance(row_count, int)
            and not isinstance(row_count, bool)
            and row_count >= 0
            and isinstance(count.get("response_sha256"), str)
            and HASH64.fullmatch(str(count["response_sha256"]))
        ):
            continue
        evidence[dataset_id] = {
            "row_count": row_count,
            "count_observed_at": record.get("retrieved_at"),
            "count_response_sha256": count["response_sha256"],
            "count_evidence_source": "live_registry_refresh",
            "count_source_artifact_sha256": source_hash,
        }


def _merge_previous_snapshot_counts(
    evidence: dict[str, dict[str, Any]], previous_count_path: Path
) -> None:
    """Reuse a prior exact ledger; catalog-revision checks still run later."""

    if not previous_count_path.is_file():
        return
    for record in read_jsonl_gz(previous_count_path):
        dataset_id = str(record.get("dataset_id") or "").casefold()
        row_count = record.get("row_count")
        response_hash = record.get("count_response_sha256")
        if not (
            record.get("contract_version") == COUNT_CONTRACT_VERSION
            and record.get("status") == "exact"
            and DATASET_ID.fullmatch(dataset_id)
            and isinstance(row_count, int)
            and not isinstance(row_count, bool)
            and row_count >= 0
            and isinstance(response_hash, str)
            and HASH64.fullmatch(response_hash)
        ):
            continue
        evidence[dataset_id] = {
            "row_count": row_count,
            "count_observed_at": record.get("count_observed_at"),
            "count_response_sha256": response_hash,
            "count_evidence_hash_kind": record.get("count_evidence_hash_kind"),
            "count_evidence_source": record.get("count_evidence_source"),
            "count_source_artifact_sha256": record.get("count_source_artifact_sha256"),
            "count_source_dataset_id": record.get("count_source_dataset_id"),
            "partition_field": record.get("partition_field"),
            "partition_field_type": record.get("partition_field_type"),
            "partition_receipt_count": record.get("partition_receipt_count"),
        }


def _count_matches_catalog(evidence: Mapping[str, Any], catalog_record: Mapping[str, Any]) -> bool:
    observed_at = _parse_utc(evidence.get("count_observed_at"))
    data_updated_at = _parse_utc(_version_token(catalog_record, "data"))
    return bool(observed_at and data_updated_at and observed_at >= data_updated_at)


def _read_checkpoint(path: Path) -> dict[str, Any] | None:
    if not path.is_file():
        return None
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    return value if isinstance(value, dict) else None


def _write_checkpoint(path: Path, value: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    temporary.write_bytes(canonical_json_bytes(dict(value)) + b"\n")
    temporary.replace(path)


def _soda3_count_query(
    client: SocrataHttpClient,
    dataset_id: str,
    query: str,
) -> dict[str, Any]:
    """Run one SODA3 scalar count without retaining source rows."""

    observed_at = utc_now()
    try:
        response = client.get(
            f"https://{SOCRATA_DOMAIN}/api/v3/views/{dataset_id}/query.json",
            params={"query": query},
        )
        payload, response_hash = _json_response(response)
    except Exception as error:  # bounded client already applied retry policy
        return {
            "status": "error",
            "row_count": None,
            "observed_at": observed_at,
            "http_status": getattr(getattr(error, "response", None), "status_code", None),
            "error_type": type(error).__name__,
            "raw_response_retained": False,
        }
    raw_count = (
        payload[0].get("total")
        if response.status_code == 200
        and isinstance(payload, list)
        and len(payload) == 1
        and isinstance(payload[0], Mapping)
        else None
    )
    if str(raw_count).isdigit() and isinstance(response_hash, str):
        return {
            "status": "exact",
            "row_count": int(str(raw_count)),
            "observed_at": observed_at,
            "response_sha256": response_hash,
            "http_status": response.status_code,
            "raw_response_retained": False,
        }
    return {
        "status": "error",
        "row_count": None,
        "observed_at": observed_at,
        "response_sha256": response_hash,
        "http_status": response.status_code,
        "error_type": "SODA3_COUNT_RESPONSE_INVALID",
        "raw_response_retained": False,
    }


def _query_soda3_count(
    client: SocrataHttpClient, dataset_id: str, data_updated_at: str | None
) -> dict[str, Any]:
    result = _soda3_count_query(client, dataset_id, "select count(*) as total")
    if result["status"] != "exact":
        return {
            "status": "error",
            "row_count": None,
            "count_observed_at": result["observed_at"],
            "catalog_data_updated_at": data_updated_at,
            "http_status": result.get("http_status"),
            "error_type": f"SODA3_{result.get('error_type') or 'COUNT_FAILED'}",
            "raw_response_retained": False,
        }
    return {
        "status": "exact",
        "row_count": result["row_count"],
        "count_observed_at": result["observed_at"],
        "count_response_sha256": result["response_sha256"],
        "count_evidence_hash_kind": "raw_response_sha256",
        "count_evidence_source": "live_soda3_exact_count_recovery",
        "count_source_artifact_sha256": None,
        "catalog_data_updated_at": data_updated_at,
        "http_status": result["http_status"],
        "raw_response_retained": False,
    }


def _query_source_row_revision(client: SocrataHttpClient, dataset_id: str) -> dict[str, Any]:
    """Read the source row-revision token used to fence partitioned counts."""

    observed_at = utc_now()
    try:
        response = client.get(f"https://{SOCRATA_DOMAIN}/api/views/{dataset_id}")
        payload, response_hash = _json_response(response)
    except Exception as error:
        return {
            "status": "error",
            "observed_at": observed_at,
            "http_status": getattr(getattr(error, "response", None), "status_code", None),
            "error_type": type(error).__name__,
        }
    revision = payload.get("rowsUpdatedAt") if isinstance(payload, Mapping) else None
    if (
        response.status_code == 200
        and isinstance(revision, int)
        and not isinstance(revision, bool)
        and revision >= 0
        and isinstance(response_hash, str)
    ):
        return {
            "status": "ok",
            "observed_at": observed_at,
            "row_revision": revision,
            "response_sha256": response_hash,
            "http_status": response.status_code,
        }
    return {
        "status": "error",
        "observed_at": observed_at,
        "http_status": response.status_code,
        "error_type": "SOURCE_ROW_REVISION_INVALID",
    }


def _parse_partition_timestamp(value: object) -> datetime | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)


def _partition_literal(value: datetime, field_type: str) -> str:
    if field_type not in {"fixed_timestamp", "floating_timestamp"}:
        raise ValueError("PARTITION_FIELD_TYPE_INVALID")
    value = value.astimezone(UTC)
    return value.strftime("%Y-%m-%dT%H:%M:%S.") + f"{value.microsecond // 1000:03d}"


def _month_floor(value: datetime) -> datetime:
    return value.replace(day=1, hour=0, minute=0, second=0, microsecond=0)


def _next_month(value: datetime) -> datetime:
    return (
        value.replace(year=value.year + 1, month=1)
        if value.month == 12
        else value.replace(month=value.month + 1)
    )


def _query_partition_boundary(
    client: SocrataHttpClient,
    dataset_id: str,
    field_name: str,
    direction: str,
) -> dict[str, Any]:
    if direction not in {"asc", "desc"}:
        raise ValueError("PARTITION_DIRECTION_INVALID")
    observed_at = utc_now()
    query = (
        f"select {field_name} as boundary where {field_name} is not null "
        f"order by {field_name} {direction} limit 1"
    )
    try:
        response = client.get(
            f"https://{SOCRATA_DOMAIN}/api/v3/views/{dataset_id}/query.json",
            params={"query": query},
        )
        payload, response_hash = _json_response(response)
    except Exception as error:
        return {
            "status": "error",
            "observed_at": observed_at,
            "http_status": getattr(getattr(error, "response", None), "status_code", None),
            "error_type": type(error).__name__,
        }
    boundary = (
        payload[0].get("boundary")
        if response.status_code == 200
        and isinstance(payload, list)
        and len(payload) == 1
        and isinstance(payload[0], Mapping)
        else None
    )
    parsed = _parse_partition_timestamp(boundary)
    if parsed is not None and isinstance(response_hash, str):
        return {
            "status": "ok",
            "observed_at": observed_at,
            "boundary": parsed,
            "response_sha256": response_hash,
            "http_status": response.status_code,
        }
    return {
        "status": "error",
        "observed_at": observed_at,
        "http_status": response.status_code,
        "error_type": "PARTITION_BOUNDARY_INVALID",
    }


def _partition_count_range(
    client: SocrataHttpClient,
    dataset_id: str,
    field_name: str,
    field_type: str,
    start: datetime,
    stop: datetime,
    *,
    depth: int,
    receipts: list[dict[str, Any]],
) -> tuple[int | None, str | None]:
    """Count one half-open interval, splitting only failed bounded queries."""

    if len(receipts) >= MAX_PARTITION_PROBES:
        return None, "PARTITION_PROBE_CAP_EXCEEDED"
    start_literal = _partition_literal(start, field_type)
    stop_literal = _partition_literal(stop, field_type)
    result = _soda3_count_query(
        client,
        dataset_id,
        (
            f"select count(*) as total where {field_name} >= '{start_literal}' "
            f"and {field_name} < '{stop_literal}'"
        ),
    )
    receipt = {
        "kind": "range_count",
        "start": start_literal,
        "stop": stop_literal,
        "status": result["status"],
        "row_count": result.get("row_count"),
        "response_sha256": result.get("response_sha256"),
        "http_status": result.get("http_status"),
        "error_type": result.get("error_type"),
    }
    receipts.append(receipt)
    if result["status"] == "exact":
        return int(result["row_count"]), None
    if depth >= MAX_PARTITION_DEPTH:
        return None, "PARTITION_DEPTH_CAP_EXCEEDED"
    width = stop - start
    if width <= timedelta(milliseconds=1):
        return None, f"PARTITION_UNSPLITTABLE:{result.get('error_type') or 'COUNT_FAILED'}"
    midpoint = start + width / 2
    midpoint = midpoint.replace(microsecond=(midpoint.microsecond // 1000) * 1000)
    if midpoint <= start:
        midpoint = start + timedelta(milliseconds=1)
    if midpoint >= stop:
        return None, "PARTITION_MIDPOINT_INVALID"
    left, error = _partition_count_range(
        client,
        dataset_id,
        field_name,
        field_type,
        start,
        midpoint,
        depth=depth + 1,
        receipts=receipts,
    )
    if error is not None or left is None:
        return None, error or "PARTITION_LEFT_FAILED"
    right, error = _partition_count_range(
        client,
        dataset_id,
        field_name,
        field_type,
        midpoint,
        stop,
        depth=depth + 1,
        receipts=receipts,
    )
    if error is not None or right is None:
        return None, error or "PARTITION_RIGHT_FAILED"
    return left + right, None


def _query_partitioned_count(
    client: SocrataHttpClient,
    dataset_id: str,
    data_updated_at: str | None,
    field_name: str,
    field_type: str,
) -> dict[str, Any]:
    """Compute an exact count from complete disjoint ranges under a revision fence."""

    before = _query_source_row_revision(client, dataset_id)
    if before["status"] != "ok":
        return {
            "status": "error",
            "row_count": None,
            "count_observed_at": before["observed_at"],
            "catalog_data_updated_at": data_updated_at,
            "http_status": before.get("http_status"),
            "error_type": f"PARTITION_REVISION_BEFORE_{before.get('error_type')}",
            "raw_response_retained": False,
        }
    lower = _query_partition_boundary(client, dataset_id, field_name, "asc")
    upper = _query_partition_boundary(client, dataset_id, field_name, "desc")
    if lower["status"] != "ok" or upper["status"] != "ok":
        failed = lower if lower["status"] != "ok" else upper
        return {
            "status": "error",
            "row_count": None,
            "count_observed_at": failed["observed_at"],
            "catalog_data_updated_at": data_updated_at,
            "http_status": failed.get("http_status"),
            "error_type": f"PARTITION_{failed.get('error_type')}",
            "raw_response_retained": False,
        }

    minimum = lower["boundary"]
    maximum = upper["boundary"]
    if not isinstance(minimum, datetime) or not isinstance(maximum, datetime) or minimum > maximum:
        return {
            "status": "error",
            "row_count": None,
            "count_observed_at": utc_now(),
            "catalog_data_updated_at": data_updated_at,
            "http_status": None,
            "error_type": "PARTITION_BOUNDARY_ORDER_INVALID",
            "raw_response_retained": False,
        }

    receipts: list[dict[str, Any]] = []
    null_result = _soda3_count_query(
        client,
        dataset_id,
        f"select count(*) as total where {field_name} is null",
    )
    receipts.append(
        {
            "kind": "null_count",
            "status": null_result["status"],
            "row_count": null_result.get("row_count"),
            "response_sha256": null_result.get("response_sha256"),
            "http_status": null_result.get("http_status"),
            "error_type": null_result.get("error_type"),
        }
    )
    if null_result["status"] != "exact":
        return {
            "status": "error",
            "row_count": None,
            "count_observed_at": null_result["observed_at"],
            "catalog_data_updated_at": data_updated_at,
            "http_status": null_result.get("http_status"),
            "error_type": f"PARTITION_NULL_{null_result.get('error_type')}",
            "raw_response_retained": False,
        }
    null_count = int(null_result["row_count"])

    cursor = _month_floor(minimum)
    final_stop = _next_month(_month_floor(maximum))
    ranges: list[tuple[str, str, int]] = []
    total = null_count
    while cursor < final_stop:
        stop = min(_next_month(cursor), final_stop)
        value, error_type = _partition_count_range(
            client,
            dataset_id,
            field_name,
            field_type,
            cursor,
            stop,
            depth=0,
            receipts=receipts,
        )
        if error_type is not None or value is None:
            return {
                "status": "error",
                "row_count": None,
                "count_observed_at": utc_now(),
                "catalog_data_updated_at": data_updated_at,
                "http_status": None,
                "error_type": error_type or "PARTITION_RANGE_FAILED",
                "partition_receipts": receipts,
                "raw_response_retained": False,
            }
        ranges.append(
            (
                _partition_literal(cursor, field_type),
                _partition_literal(stop, field_type),
                value,
            )
        )
        total += value
        cursor = stop

    if not ranges or ranges[0][0] != _partition_literal(_month_floor(minimum), field_type):
        raise RuntimeError("PARTITION_COVERAGE_START_INVALID")
    if ranges[-1][1] != _partition_literal(final_stop, field_type):
        raise RuntimeError("PARTITION_COVERAGE_STOP_INVALID")
    if any(previous[1] != current[0] for previous, current in pairwise(ranges)):
        raise RuntimeError("PARTITION_COVERAGE_NOT_CONTIGUOUS")

    after = _query_source_row_revision(client, dataset_id)
    if after["status"] != "ok" or after.get("row_revision") != before.get("row_revision"):
        return {
            "status": "error",
            "row_count": None,
            "count_observed_at": after["observed_at"],
            "catalog_data_updated_at": data_updated_at,
            "http_status": after.get("http_status"),
            "error_type": (
                f"PARTITION_REVISION_AFTER_{after.get('error_type')}"
                if after["status"] != "ok"
                else "PARTITION_SOURCE_CHANGED_DURING_COUNT"
            ),
            "partition_receipts": receipts,
            "raw_response_retained": False,
        }
    evidence = {
        "dataset_id": dataset_id,
        "partition_field": field_name,
        "partition_field_type": field_type,
        "source_row_revision": before["row_revision"],
        "revision_before_response_sha256": before["response_sha256"],
        "revision_after_response_sha256": after["response_sha256"],
        "minimum_response_sha256": lower["response_sha256"],
        "maximum_response_sha256": upper["response_sha256"],
        "null_count": null_count,
        "ranges": ranges,
        "request_receipts": receipts,
        "row_count": total,
    }
    return {
        "status": "exact",
        "row_count": total,
        "count_observed_at": after["observed_at"],
        "count_response_sha256": canonical_hash(evidence),
        "count_evidence_hash_kind": "canonical_partition_ledger_sha256",
        "count_evidence_source": "stable_revision_partitioned_soda3_count",
        "count_source_artifact_sha256": None,
        "catalog_data_updated_at": data_updated_at,
        "http_status": 200,
        "partition_field": field_name,
        "partition_field_type": field_type,
        "partition_receipt_count": len(receipts),
        "partition_evidence": evidence,
        "raw_response_retained": False,
    }


def _query_count(
    client: SocrataHttpClient, dataset_id: str, data_updated_at: str | None
) -> dict[str, Any]:
    observed_at = utc_now()
    try:
        response = client.get(
            f"https://{SOCRATA_DOMAIN}/api/odata/v4/{dataset_id}",
            params={"$count": "true", "$top": "1", "$select": "__id"},
        )
        payload, response_hash = _json_response(response)
        raw_count = payload.get("@odata.count") if isinstance(payload, Mapping) else None
        values = payload.get("value") if isinstance(payload, Mapping) else None
        if (
            response.status_code == 200
            and str(raw_count).isdigit()
            and isinstance(values, list)
            and len(values) <= 1
            and isinstance(response_hash, str)
        ):
            return {
                "status": "exact",
                "row_count": int(str(raw_count)),
                "count_observed_at": observed_at,
                "count_response_sha256": response_hash,
                "count_evidence_source": "live_odata_inline_count_recovery",
                "count_source_artifact_sha256": None,
                "catalog_data_updated_at": data_updated_at,
                "http_status": response.status_code,
                "raw_response_retained": False,
            }
    except Exception as error:  # bounded client already applied retry policy
        return {
            "status": "error",
            "row_count": None,
            "count_observed_at": observed_at,
            "catalog_data_updated_at": data_updated_at,
            "http_status": getattr(getattr(error, "response", None), "status_code", None),
            "error_type": f"ODATA_{type(error).__name__}",
            "raw_response_retained": False,
        }

    try:
        response = client.get(
            f"https://{SOCRATA_DOMAIN}/resource/{dataset_id}.json",
            params={"$select": "count(*) as total"},
        )
        payload, response_hash = _json_response(response)
        raw_count = (
            payload[0].get("total")
            if response.status_code == 200
            and isinstance(payload, list)
            and len(payload) == 1
            and isinstance(payload[0], Mapping)
            else None
        )
        if str(raw_count).isdigit() and isinstance(response_hash, str):
            return {
                "status": "exact",
                "row_count": int(str(raw_count)),
                "count_observed_at": observed_at,
                "count_response_sha256": response_hash,
                "count_evidence_source": "live_soda_count_recovery",
                "count_source_artifact_sha256": None,
                "catalog_data_updated_at": data_updated_at,
                "http_status": response.status_code,
                "raw_response_retained": False,
            }
        error_type = "COUNT_RESPONSE_INVALID"
        http_status = response.status_code
    except Exception as error:  # bounded client already applied retry policy
        error_type = type(error).__name__
        http_status = getattr(getattr(error, "response", None), "status_code", None)
        return {
            "status": "error",
            "row_count": None,
            "count_observed_at": observed_at,
            "catalog_data_updated_at": data_updated_at,
            "http_status": http_status,
            "error_type": error_type,
            "raw_response_retained": False,
        }
    return {
        "status": "error",
        "row_count": None,
        "count_observed_at": observed_at,
        "catalog_data_updated_at": data_updated_at,
        "http_status": http_status,
        "error_type": error_type,
        "raw_response_retained": False,
    }


def _query_asset_inventory_counts(
    client: SocrataHttpClient,
    dataset_ids: Sequence[str],
    live: Mapping[str, Mapping[str, Any]],
) -> dict[str, dict[str, Any]]:
    """Read platform-generated counts whose inventory revision matches catalog."""

    recovered: dict[str, dict[str, Any]] = {}
    for start in range(0, len(dataset_ids), 200):
        chunk = sorted(set(dataset_ids[start : start + 200]))
        if not chunk:
            continue
        if any(DATASET_ID.fullmatch(dataset_id) is None for dataset_id in chunk):
            raise ValueError("ASSET_INVENTORY_DATASET_ID_INVALID")
        where = "uid in(" + ",".join(f"'{dataset_id}'" for dataset_id in chunk) + ")"
        try:
            response = client.get(
                f"https://{SOCRATA_DOMAIN}/resource/{ASSET_INVENTORY_ID}.json",
                params={
                    "$select": "uid,row_count,last_data_updated_date,type,domain",
                    "$where": where,
                    "$limit": str(len(chunk)),
                },
            )
            payload, response_hash = _json_response(response)
        except Exception:  # the exact-query fallback retains the final failure
            return recovered
        if response.status_code != 200 or not isinstance(payload, list):
            continue
        observed_at = utc_now()
        seen: set[str] = set()
        for raw in payload:
            if not isinstance(raw, Mapping):
                continue
            dataset_id = str(raw.get("uid") or "").casefold()
            if dataset_id in seen or dataset_id not in live or dataset_id not in chunk:
                continue
            seen.add(dataset_id)
            row_count = raw.get("row_count")
            inventory_revision = _parse_utc(raw.get("last_data_updated_date"))
            catalog_revision = _parse_utc(_version_token(live[dataset_id], "data"))
            if not (
                str(row_count).isdigit()
                and raw.get("domain") == SOCRATA_DOMAIN
                and raw.get("type") in {"dataset", "filter"}
                and inventory_revision is not None
                and inventory_revision == catalog_revision
                and isinstance(response_hash, str)
                and HASH64.fullmatch(response_hash)
            ):
                continue
            recovered[dataset_id] = {
                "status": "exact",
                "row_count": int(str(row_count)),
                "count_observed_at": observed_at,
                "count_response_sha256": response_hash,
                "count_evidence_source": "public_asset_inventory_revision_match",
                "count_source_artifact_sha256": None,
                "count_source_dataset_id": ASSET_INVENTORY_ID,
                "catalog_data_updated_at": _version_token(live[dataset_id], "data"),
                "http_status": response.status_code,
                "raw_response_retained": False,
            }
    return recovered


def _query_metadata(
    client: SocrataHttpClient, dataset_id: str, metadata_updated_at: str | None
) -> dict[str, Any]:
    observed_at = utc_now()
    try:
        response = client.get(f"https://{SOCRATA_DOMAIN}/api/views/{dataset_id}")
        payload, response_hash = _json_response(response)
        if response.status_code == 200 and isinstance(payload, Mapping):
            return {
                "status": "current_revision_snapshot",
                "metadata": dict(payload),
                "metadata_observed_at": observed_at,
                "metadata_response_sha256": response_hash,
                "metadata_evidence_hash_kind": "raw_response_sha256",
                "metadata_evidence_source": "live_metadata_recovery",
                "catalog_metadata_updated_at": metadata_updated_at,
                "http_status": response.status_code,
            }
        return {
            "status": "error",
            "metadata_observed_at": observed_at,
            "catalog_metadata_updated_at": metadata_updated_at,
            "http_status": response.status_code,
            "error_type": "METADATA_RESPONSE_INVALID",
        }
    except Exception as error:  # bounded client already applied retry policy
        return {
            "status": "error",
            "metadata_observed_at": observed_at,
            "catalog_metadata_updated_at": metadata_updated_at,
            "http_status": getattr(getattr(error, "response", None), "status_code", None),
            "error_type": type(error).__name__,
        }


def _baseline_index(path: Path) -> dict[str, dict[str, Any]]:
    result: dict[str, dict[str, Any]] = {}
    for record in read_jsonl_gz(path):
        dataset_id = str(record.get("dataset_id") or "").casefold()
        if DATASET_ID.fullmatch(dataset_id) is None or dataset_id in result:
            raise ValueError("BASELINE_DATASET_ID_INVALID_OR_DUPLICATE")
        metadata = record.get("metadata")
        catalog = record.get("catalog")
        if not isinstance(metadata, Mapping) or not isinstance(catalog, Mapping):
            raise ValueError(f"BASELINE_METADATA_INVALID:{dataset_id}")
        result[dataset_id] = {
            "metadata": dict(metadata),
            "catalog": dict(catalog),
            "retrieved_at": record.get("retrieved_at"),
            "ok": record.get("ok") is True,
        }
    return result


def build_snapshot(
    *,
    baseline_path: Path,
    live_catalog_path: Path,
    live_refresh_path: Path,
    audit_root: Path,
    output_dir: Path,
    query_live: bool,
    workers: int,
    timeout_seconds: float,
    attempts: int,
    delay_seconds: float,
) -> dict[str, Any]:
    """Build one fail-closed current metadata and exact-count snapshot."""

    if not 5 <= timeout_seconds <= 180:
        raise ValueError("SNAPSHOT_TIMEOUT_BOUND_INVALID")
    if not 1 <= workers <= 4:
        raise ValueError("SNAPSHOT_WORKER_BOUND_INVALID")
    if not 1 <= attempts <= 5:
        raise ValueError("SNAPSHOT_ATTEMPT_BOUND_INVALID")
    if not 0 <= delay_seconds <= 10:
        raise ValueError("SNAPSHOT_DELAY_BOUND_INVALID")

    live_rows = list(read_jsonl_gz(live_catalog_path))
    live = {_resource_id(record): record for record in live_rows}
    if len(live) != len(live_rows):
        raise ValueError("LIVE_CATALOG_DUPLICATE_ID")
    live_manifest_path = live_catalog_path.parent / "live-socrata-manifest.json"
    live_manifest = _read_checkpoint(live_manifest_path)
    catalog_observed_at = (
        live_manifest.get("observed_at") if isinstance(live_manifest, Mapping) else None
    )
    catalog_claim = (
        live_manifest.get("outputs", {}).get(live_catalog_path.name, {})
        if isinstance(live_manifest, Mapping) and isinstance(live_manifest.get("outputs"), Mapping)
        else {}
    )
    if (
        not isinstance(catalog_observed_at, str)
        or not isinstance(catalog_claim, Mapping)
        or catalog_claim.get("sha256") != sha256_file(live_catalog_path)
        or catalog_claim.get("records") != len(live)
    ):
        raise ValueError("LIVE_CATALOG_MANIFEST_MISMATCH")
    baseline = _baseline_index(baseline_path)
    counts = _audit_count_evidence(audit_root)
    _merge_live_refresh_counts(counts, live_refresh_path)
    _merge_previous_snapshot_counts(counts, output_dir / "socrata-exact-counts.jsonl.gz")

    count_checkpoint_dir = output_dir / "count-checkpoint"
    metadata_checkpoint_dir = output_dir / "metadata-checkpoint"
    count_errors: dict[str, dict[str, Any]] = {}
    metadata_errors: dict[str, dict[str, Any]] = {}
    count_recovery_ids: list[str] = []
    metadata_recovery_ids: list[str] = []

    for dataset_id, catalog_record in live.items():
        current = counts.get(dataset_id)
        if current is None or not _count_matches_catalog(current, catalog_record):
            checkpoint = _read_checkpoint(count_checkpoint_dir / f"{dataset_id}.json")
            token = _version_token(catalog_record, "data")
            if (
                isinstance(checkpoint, Mapping)
                and checkpoint.get("status") == "exact"
                and checkpoint.get("catalog_data_updated_at") == token
                and isinstance(checkpoint.get("row_count"), int)
                and HASH64.fullmatch(str(checkpoint.get("count_response_sha256") or ""))
            ):
                counts[dataset_id] = dict(checkpoint)
            else:
                count_recovery_ids.append(dataset_id)

        previous = baseline.get(dataset_id)
        metadata_same = bool(
            previous
            and previous["ok"]
            and _version_token(previous["catalog"], "metadata")
            == _version_token(catalog_record, "metadata")
        )
        if not metadata_same:
            checkpoint = _read_checkpoint(metadata_checkpoint_dir / f"{dataset_id}.json")
            token = _version_token(catalog_record, "metadata")
            if not (
                isinstance(checkpoint, Mapping)
                and checkpoint.get("status") == "current_revision_snapshot"
                and checkpoint.get("catalog_metadata_updated_at") == token
                and isinstance(checkpoint.get("metadata"), Mapping)
                and HASH64.fullmatch(str(checkpoint.get("metadata_response_sha256") or ""))
            ):
                metadata_recovery_ids.append(dataset_id)

    client = SocrataHttpClient(timeout_seconds=timeout_seconds, attempts=attempts)
    try:
        if query_live:
            total = len(count_recovery_ids) + len(metadata_recovery_ids)
            completed = 0

            inventory_counts = _query_asset_inventory_counts(client, count_recovery_ids, live)
            for dataset_id, record in sorted(inventory_counts.items()):
                _write_checkpoint(count_checkpoint_dir / f"{dataset_id}.json", record)
                counts[dataset_id] = record
                completed += 1
                if completed == total or completed % 25 == 0:
                    print(f"SNAPSHOT_RECOVERY_PROGRESS {completed}/{total}", flush=True)
            count_recovery_ids = [
                dataset_id
                for dataset_id in count_recovery_ids
                if dataset_id not in inventory_counts
            ]

            def count_one(dataset_id: str) -> tuple[str, dict[str, Any]]:
                data_token = _version_token(live[dataset_id], "data")
                partition = PARTITION_COUNT_FIELDS.get(dataset_id)
                if partition is not None:
                    record = _query_partitioned_count(
                        client,
                        dataset_id,
                        data_token,
                        partition[0],
                        partition[1],
                    )
                else:
                    record = _query_soda3_count(client, dataset_id, data_token)
                    if record["status"] != "exact":
                        record = _query_count(client, dataset_id, data_token)
                if delay_seconds:
                    time.sleep(delay_seconds)
                return dataset_id, record

            def metadata_one(dataset_id: str) -> tuple[str, dict[str, Any]]:
                record = _query_metadata(
                    client, dataset_id, _version_token(live[dataset_id], "metadata")
                )
                if delay_seconds:
                    time.sleep(delay_seconds)
                return dataset_id, record

            with ThreadPoolExecutor(max_workers=workers) as pool:
                count_futures = [pool.submit(count_one, item) for item in count_recovery_ids]
                for future in as_completed(count_futures):
                    dataset_id, record = future.result()
                    _write_checkpoint(count_checkpoint_dir / f"{dataset_id}.json", record)
                    if record["status"] == "exact":
                        counts[dataset_id] = record
                    else:
                        count_errors[dataset_id] = record
                    completed += 1
                    if completed == total or completed % 25 == 0:
                        print(f"SNAPSHOT_RECOVERY_PROGRESS {completed}/{total}", flush=True)
                metadata_futures = [
                    pool.submit(metadata_one, item) for item in metadata_recovery_ids
                ]
                for future in as_completed(metadata_futures):
                    dataset_id, record = future.result()
                    _write_checkpoint(metadata_checkpoint_dir / f"{dataset_id}.json", record)
                    if record["status"] != "current_revision_snapshot":
                        metadata_errors[dataset_id] = record
                    completed += 1
                    if completed == total or completed % 25 == 0:
                        print(f"SNAPSHOT_RECOVERY_PROGRESS {completed}/{total}", flush=True)
    finally:
        client.close()

    count_rows: list[dict[str, Any]] = []
    snapshot_rows: list[dict[str, Any]] = []
    source_absences: Counter[str] = Counter()
    source_counts: Counter[str] = Counter()
    for dataset_id in sorted(live):
        catalog_record = live[dataset_id]
        data_token = _version_token(catalog_record, "data")
        count = counts.get(dataset_id)
        exact = bool(count and _count_matches_catalog(count, catalog_record))
        count_record = {
            "contract_version": COUNT_CONTRACT_VERSION,
            "dataset_id": dataset_id,
            "canonical_dataset_id": f"datos_gov_co:{dataset_id}",
            "countability": "countable",
            "countability_reason": "current_socrata_dataset_resource",
            "status": "exact" if exact else "unavailable",
            "row_count": count.get("row_count") if exact and count else None,
            "count_observed_at": count.get("count_observed_at") if exact and count else None,
            "count_response_sha256": (
                count.get("count_response_sha256") if exact and count else None
            ),
            "count_evidence_hash_kind": (
                count.get("count_evidence_hash_kind") if exact and count else None
            ),
            "count_evidence_source": (
                count.get("count_evidence_source") if exact and count else None
            ),
            "count_source_artifact_sha256": (
                count.get("count_source_artifact_sha256") if exact and count else None
            ),
            "count_source_dataset_id": (
                count.get("count_source_dataset_id") if exact and count else None
            ),
            "partition_field": count.get("partition_field") if exact and count else None,
            "partition_field_type": (
                count.get("partition_field_type") if exact and count else None
            ),
            "partition_receipt_count": (
                count.get("partition_receipt_count") if exact and count else None
            ),
            "catalog_data_updated_at": data_token,
            "revision_disposition": (
                "count_observed_at_or_after_catalog_data_revision"
                if exact
                else "exact_count_missing_or_stale"
            ),
            "raw_response_retained": False,
        }
        count_rows.append(count_record)
        if exact:
            source_counts[str(count_record["count_evidence_source"])] += 1

        previous = baseline.get(dataset_id)
        metadata_same = bool(
            previous
            and previous["ok"]
            and _version_token(previous["catalog"], "metadata")
            == _version_token(catalog_record, "metadata")
        )
        if metadata_same and previous:
            metadata = previous["metadata"]
            metadata_record = {
                "status": "current_revision_snapshot",
                "metadata": metadata,
                "metadata_observed_at": previous["retrieved_at"],
                "metadata_response_sha256": canonical_hash(metadata),
                "metadata_evidence_hash_kind": "canonical_payload_sha256",
                "metadata_evidence_source": "frozen_snapshot_version_unchanged",
                "catalog_metadata_updated_at": _version_token(catalog_record, "metadata"),
            }
        else:
            metadata_record = _read_checkpoint(metadata_checkpoint_dir / f"{dataset_id}.json")
            metadata_record = metadata_record if isinstance(metadata_record, Mapping) else {}
        metadata_ok = bool(
            metadata_record.get("status") == "current_revision_snapshot"
            and isinstance(metadata_record.get("metadata"), Mapping)
        )
        metadata = metadata_record.get("metadata") if metadata_ok else None
        missing_claims = (
            sorted(_metadata_profile(metadata).get("missing_claims") or [])
            if isinstance(metadata, Mapping)
            else []
        )
        source_absences.update(missing_claims)
        snapshot_rows.append(
            {
                "contract_version": CONTRACT_VERSION,
                "dataset_id": f"datos_gov_co:{dataset_id}",
                "source_dataset_id": dataset_id,
                "source_domain": SOCRATA_DOMAIN,
                "source_url": f"https://{SOCRATA_DOMAIN}/d/{dataset_id}",
                "current": True,
                "catalog": catalog_record,
                "catalog_observed_at": catalog_observed_at,
                "catalog_metadata_updated_at": _version_token(catalog_record, "metadata"),
                "catalog_data_updated_at": data_token,
                "metadata_status": ("current_revision_snapshot" if metadata_ok else "unavailable"),
                "metadata": metadata,
                "metadata_observed_at": metadata_record.get("metadata_observed_at"),
                "metadata_response_sha256": metadata_record.get("metadata_response_sha256"),
                "metadata_evidence_hash_kind": metadata_record.get("metadata_evidence_hash_kind"),
                "metadata_evidence_source": metadata_record.get("metadata_evidence_source"),
                "metadata_missing_source_claims": missing_claims,
                "metadata_completeness": (
                    "source_payload_present_with_explicit_absences"
                    if metadata_ok and missing_claims
                    else "source_payload_present"
                    if metadata_ok
                    else "unavailable"
                ),
                "row_count": count_record["row_count"],
                "count_status": count_record["status"],
                "count_observed_at": count_record["count_observed_at"],
                "count_response_sha256": count_record["count_response_sha256"],
                "count_evidence_hash_kind": count_record["count_evidence_hash_kind"],
                "count_evidence_source": count_record["count_evidence_source"],
                "count_revision_disposition": count_record["revision_disposition"],
                "sample_rows_included": False,
            }
        )
        if not exact and dataset_id not in count_errors:
            count_errors[dataset_id] = {
                "status": "error",
                "error_type": "EXACT_COUNT_MISSING_OR_STALE",
            }
        if not metadata_ok and dataset_id not in metadata_errors:
            metadata_errors[dataset_id] = {
                "status": "error",
                "error_type": "CURRENT_METADATA_MISSING",
            }

    output_dir.mkdir(parents=True, exist_ok=True)
    count_path = output_dir / "socrata-exact-counts.jsonl.gz"
    snapshot_path = output_dir / "socrata-metadata-and-counts.jsonl.gz"
    error_path = output_dir / "snapshot-errors.jsonl.gz"
    errors = [
        {
            "contract_version": CONTRACT_VERSION,
            "dataset_id": dataset_id,
            "stage": stage,
            "http_status": error.get("http_status"),
            "error_type": error.get("error_type") or "UNKNOWN_ERROR",
            "observed_at": error.get("count_observed_at") or error.get("metadata_observed_at"),
            "raw_response_retained": False,
        }
        for stage, values in (("count", count_errors), ("metadata", metadata_errors))
        for dataset_id, error in sorted(values.items())
    ]
    count_records, count_hash = _write_jsonl_gz(count_path, count_rows)
    snapshot_records, snapshot_hash = _write_jsonl_gz(snapshot_path, snapshot_rows)
    error_records, error_hash = _write_jsonl_gz(error_path, errors)
    exact_count_records = sum(row["status"] == "exact" for row in count_rows)
    metadata_records = sum(
        row["metadata_status"] == "current_revision_snapshot" for row in snapshot_rows
    )
    manifest = {
        "contract_version": CONTRACT_VERSION,
        "status": (
            "pass"
            if exact_count_records == len(live) and metadata_records == len(live) and not errors
            else "fail"
        ),
        "observed_at": utc_now(),
        "catalog_observed_at": catalog_observed_at,
        "counts": {
            "current_datasets": len(live),
            "exact_count_records": exact_count_records,
            "exact_count_gaps": len(live) - exact_count_records,
            "current_metadata_records": metadata_records,
            "current_metadata_gaps": len(live) - metadata_records,
            "source_metadata_absence_rows": sum(
                bool(row["metadata_missing_source_claims"]) for row in snapshot_rows
            ),
            "errors": len(errors),
        },
        "count_evidence_sources": dict(sorted(source_counts.items())),
        "source_metadata_absence_counts": dict(sorted(source_absences.items())),
        "policies": {
            "exact_count_required_for_every_current_dataset": True,
            "sample_is_never_count_evidence": True,
            "stale_counts_rejected": True,
            "source_metadata_absence_is_not_fabricated": True,
            "sample_rows_included": False,
        },
        "inputs": {
            baseline_path.name: sha256_file(baseline_path),
            live_catalog_path.name: sha256_file(live_catalog_path),
            live_refresh_path.name: sha256_file(live_refresh_path),
        },
        "request_policy": {
            "query_live": query_live,
            "workers": workers,
            "timeout_seconds": timeout_seconds,
            "attempts": attempts,
            "delay_seconds": delay_seconds,
        },
        "outputs": {
            count_path.name: {"records": count_records, "sha256": count_hash},
            snapshot_path.name: {"records": snapshot_records, "sha256": snapshot_hash},
            error_path.name: {"records": error_records, "sha256": error_hash},
        },
    }
    (output_dir / "manifest.json").write_bytes(canonical_json_bytes(manifest) + b"\n")
    (output_dir / "SNAPSHOT_REPORT.md").write_text(
        "# Socrata metadata and exact-count snapshot\n\n"
        f"Status: **{manifest['status'].upper()}**\n\n"
        f"- Current datasets: {len(live)}\n"
        f"- Current source-metadata snapshots: {metadata_records}\n"
        f"- Exact row counts: {exact_count_records}\n"
        f"- Exact-count gaps: {len(live) - exact_count_records}\n"
        f"- Metadata gaps: {len(live) - metadata_records}\n"
        f"- Datasets whose source omits at least one governed optional claim: "
        f"{manifest['counts']['source_metadata_absence_rows']}\n\n"
        "A missing optional source claim is preserved as an explicit absence; it is not "
        "described as a missing metadata record. A sample never substitutes for an exact count.\n",
        encoding="utf-8",
    )
    return manifest


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline", type=Path, required=True)
    parser.add_argument("--live-catalog", type=Path, required=True)
    parser.add_argument("--live-refresh", type=Path, required=True)
    parser.add_argument("--audit-root", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--query-live", action="store_true")
    parser.add_argument("--workers", type=int, default=1)
    parser.add_argument("--timeout-seconds", type=float, default=60)
    parser.add_argument("--attempts", type=int, default=3)
    parser.add_argument("--delay-seconds", type=float, default=0.25)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    result = build_snapshot(
        baseline_path=args.baseline,
        live_catalog_path=args.live_catalog,
        live_refresh_path=args.live_refresh,
        audit_root=args.audit_root,
        output_dir=args.output_dir,
        query_live=args.query_live,
        workers=args.workers,
        timeout_seconds=args.timeout_seconds,
        attempts=args.attempts,
        delay_seconds=args.delay_seconds,
    )
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0 if result["status"] == "pass" else 1


if __name__ == "__main__":
    raise SystemExit(main())
