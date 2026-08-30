#!/usr/bin/env python3
"""Resumably materialize a reviewed Socrata plan into partitioned Parquet."""

from __future__ import annotations

import argparse
import csv
import gzip
import hashlib
import json
import os
import random
import shutil
import sqlite3
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


SYSTEM_FIELDS = [":id", ":version", ":created_at", ":updated_at"]


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def scalar_string(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, str):
        return value
    return canonical_json(value)


def load_catalog_schema(path: Path) -> dict[str, dict[str, Any]]:
    result: dict[str, dict[str, Any]] = {}
    with gzip.open(path, "rt", encoding="utf-8") as handle:
        for line in handle:
            source = json.loads(line)
            dataset_id = str(source.get("dataset_id") or "")
            catalog = source.get("catalog") or {}
            resource = catalog.get("resource") or {}
            metadata = source.get("metadata") or {}
            declared = [str(field) for field in resource.get("columns_field_name") or [] if field]
            if not declared:
                declared = [
                    str(column.get("fieldName"))
                    for column in metadata.get("columns") or []
                    if isinstance(column, dict) and column.get("fieldName")
                ]
            result[dataset_id] = {
                "declared_fields": list(dict.fromkeys(declared)),
                "metadata_endpoint": str(source.get("metadata_endpoint") or f"https://www.datos.gov.co/api/views/{dataset_id}"),
            }
    return result


def initialize_checkpoint(path: Path) -> sqlite3.Connection:
    connection = sqlite3.connect(path)
    connection.execute("PRAGMA journal_mode=WAL")
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS datasets(
            dataset_id TEXT PRIMARY KEY,
            selection_rank INTEGER,
            status TEXT NOT NULL,
            expected_rows INTEGER,
            actual_rows INTEGER NOT NULL DEFAULT 0,
            page_rows INTEGER,
            completed_pages INTEGER NOT NULL DEFAULT 0,
            parquet_bytes INTEGER NOT NULL DEFAULT 0,
            source_rows_updated_at_before TEXT,
            source_rows_updated_at_after TEXT,
            snapshot_dir TEXT,
            started_at TEXT,
            finished_at TEXT,
            error TEXT
        )
        """
    )
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS pages(
            dataset_id TEXT NOT NULL,
            page_index INTEGER NOT NULL,
            offset_rows INTEGER NOT NULL,
            row_count INTEGER NOT NULL,
            response_bytes INTEGER NOT NULL,
            response_sha256 TEXT NOT NULL,
            parquet_path TEXT NOT NULL,
            parquet_bytes INTEGER NOT NULL,
            parquet_sha256 TEXT NOT NULL,
            retrieved_at TEXT NOT NULL,
            receipt_json TEXT NOT NULL,
            PRIMARY KEY(dataset_id, page_index)
        )
        """
    )
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS errors(
            error_id INTEGER PRIMARY KEY AUTOINCREMENT,
            dataset_id TEXT,
            page_index INTEGER,
            stage TEXT,
            error_kind TEXT,
            detail TEXT,
            recorded_at TEXT,
            attempts_json TEXT
        )
        """
    )
    connection.commit()
    return connection


def request_bytes(url: str, attempts: int, timeout: int) -> tuple[bytes, list[dict[str, Any]]]:
    ledger: list[dict[str, Any]] = []
    token = os.environ.get("SOCRATA_APP_TOKEN")
    for attempt in range(1, attempts + 1):
        started = time.monotonic()
        receipt: dict[str, Any] = {"attempt": attempt, "started_at": utc_now()}
        try:
            headers = {"User-Agent": "col-data-engine/1.0", "Accept-Encoding": "gzip"}
            if token:
                headers["X-App-Token"] = token
            request = urllib.request.Request(url, headers=headers)
            with urllib.request.urlopen(request, timeout=timeout) as response:
                body = response.read()
                if response.headers.get("Content-Encoding", "").lower() == "gzip":
                    body = gzip.decompress(body)
                receipt.update({
                    "ok": True,
                    "http_status": response.status,
                    "elapsed_seconds": round(time.monotonic() - started, 3),
                    "response_bytes": len(body),
                    "response_sha256": hashlib.sha256(body).hexdigest(),
                })
                ledger.append(receipt)
                return body, ledger
        except urllib.error.HTTPError as exc:
            retry_after = exc.headers.get("Retry-After") if exc.headers else None
            receipt.update({
                "ok": False,
                "http_status": exc.code,
                "error_kind": "HTTPError",
                "detail": str(exc),
                "retry_after": retry_after,
                "elapsed_seconds": round(time.monotonic() - started, 3),
            })
            ledger.append(receipt)
            if exc.code not in {429, 500, 502, 503, 504}:
                break
            delay = float(retry_after) if retry_after and retry_after.isdigit() else min(60, 2 ** attempt + random.random())
            time.sleep(delay)
        except Exception as exc:  # network failures are retained in the ledger
            receipt.update({
                "ok": False,
                "error_kind": type(exc).__name__,
                "detail": str(exc),
                "elapsed_seconds": round(time.monotonic() - started, 3),
            })
            ledger.append(receipt)
            time.sleep(min(60, 2 ** attempt + random.random()))
    raise RuntimeError(canonical_json(ledger))


def fetch_json(url: str, attempts: int, timeout: int) -> tuple[Any, list[dict[str, Any]], bytes]:
    body, ledger = request_bytes(url, attempts, timeout)
    return json.loads(body), ledger, body


def metadata_version(url: str, attempts: int, timeout: int) -> tuple[str, list[dict[str, Any]]]:
    payload, ledger, _ = fetch_json(url, attempts, timeout)
    return str(payload.get("rowsUpdatedAt") or payload.get("viewLastModified") or ""), ledger


def live_count(dataset_id: str, attempts: int, timeout: int) -> tuple[int, list[dict[str, Any]]]:
    query = urllib.parse.urlencode({"$select": "count(*)"})
    url = f"https://www.datos.gov.co/resource/{dataset_id}.json?{query}"
    payload, ledger, _ = fetch_json(url, attempts, timeout)
    return int(payload[0]["count"]), ledger


def page_url(dataset_id: str, limit: int, offset: int) -> str:
    query = urllib.parse.urlencode({
        "$select": ":*,*",
        "$limit": limit,
        "$offset": offset,
        "$order": ":id",
    })
    return f"https://www.datos.gov.co/resource/{dataset_id}.json?{query}"


def write_page(path: Path, rows: list[dict[str, Any]], declared_fields: list[str]) -> tuple[int, str, list[str]]:
    import pyarrow as pa
    import pyarrow.parquet as pq

    expected_fields = list(dict.fromkeys(SYSTEM_FIELDS + declared_fields))
    expected_set = set(expected_fields)
    unexpected = sorted({key for row in rows for key in row if key not in expected_set})
    columns = expected_fields + ["_extra_json", "_source_row_sha256"]
    values: dict[str, list[str | None]] = {column: [] for column in columns}
    for row in rows:
        for column in expected_fields:
            values[column].append(scalar_string(row.get(column)))
        extra = {key: row[key] for key in row if key not in expected_set}
        values["_extra_json"].append(canonical_json(extra) if extra else None)
        values["_source_row_sha256"].append(hashlib.sha256(canonical_json(row).encode("utf-8")).hexdigest())
    table = pa.table({column: pa.array(values[column], type=pa.string()) for column in columns})
    temporary = path.with_suffix(".parquet.partial")
    pq.write_table(table, temporary, compression="zstd", use_dictionary=True, write_statistics=True)
    os.replace(temporary, path)
    return path.stat().st_size, sha256_file(path), unexpected


def materialize_dataset(
    plan_row: dict[str, str], schema: dict[str, Any], contract: dict[str, Any],
    output: Path, checkpoint: sqlite3.Connection,
) -> dict[str, Any]:
    dataset_id = plan_row["dataset_id"]
    rank = int(plan_row["selection_rank"])
    policy = contract["materialization"]
    attempts = int(policy["maximum_attempts"])
    timeout = int(policy["request_timeout_seconds"])
    existing = checkpoint.execute(
        "SELECT status, snapshot_dir FROM datasets WHERE dataset_id=?", [dataset_id]
    ).fetchone()
    if existing and existing[0] == "complete" and existing[1] and Path(existing[1]).exists():
        return {"dataset_id": dataset_id, "status": "skipped_complete"}

    before_version, metadata_ledger_before = metadata_version(schema["metadata_endpoint"], attempts, timeout)
    expected_rows, count_ledger = live_count(dataset_id, attempts, timeout)
    bytes_per_row = max(64.0, float(plan_row["estimated_json_bytes_per_row"]))
    page_rows = max(
        int(policy["minimum_page_rows"]),
        min(int(policy["maximum_page_rows"]), int(policy["page_target_bytes"] / bytes_per_row)),
    )
    version_token = before_version or "unknown"
    snapshot_dir = output / "datasets" / dataset_id / f"snapshot-{version_token}"
    snapshot_dir.mkdir(parents=True, exist_ok=True)
    if existing and existing[1] and existing[1] != str(snapshot_dir):
        checkpoint.execute("DELETE FROM pages WHERE dataset_id=?", [dataset_id])
        checkpoint.commit()
    checkpoint.execute(
        """
        INSERT INTO datasets(dataset_id,selection_rank,status,expected_rows,page_rows,source_rows_updated_at_before,snapshot_dir,started_at,error)
        VALUES(?,?,?,?,?,?,?,?,NULL)
        ON CONFLICT(dataset_id) DO UPDATE SET selection_rank=excluded.selection_rank,status='running',expected_rows=excluded.expected_rows,page_rows=excluded.page_rows,source_rows_updated_at_before=excluded.source_rows_updated_at_before,snapshot_dir=excluded.snapshot_dir,started_at=COALESCE(datasets.started_at,excluded.started_at),error=NULL
        """,
        [dataset_id, rank, "running", expected_rows, page_rows, before_version, str(snapshot_dir), utc_now()],
    )
    checkpoint.commit()

    offset = 0
    page_index = 0
    actual_rows = 0
    total_parquet_bytes = 0
    all_unexpected: set[str] = set()
    while True:
        existing_page = checkpoint.execute(
            "SELECT row_count,parquet_path,parquet_bytes FROM pages WHERE dataset_id=? AND page_index=?",
            [dataset_id, page_index],
        ).fetchone()
        if existing_page and Path(existing_page[1]).exists():
            row_count = int(existing_page[0])
            actual_rows += row_count
            total_parquet_bytes += int(existing_page[2])
            offset += row_count
            page_index += 1
            if row_count < page_rows:
                break
            continue

        url = page_url(dataset_id, page_rows, offset)
        try:
            payload, ledger, body = fetch_json(url, attempts, timeout)
        except Exception as exc:
            checkpoint.execute(
                "INSERT INTO errors(dataset_id,page_index,stage,error_kind,detail,recorded_at,attempts_json) VALUES(?,?,?,?,?,?,?)",
                [dataset_id, page_index, "page", type(exc).__name__, str(exc), utc_now(), str(exc)],
            )
            checkpoint.execute("UPDATE datasets SET status='partial',actual_rows=?,completed_pages=?,parquet_bytes=?,error=?,finished_at=? WHERE dataset_id=?", [actual_rows, page_index, total_parquet_bytes, str(exc), utc_now(), dataset_id])
            checkpoint.commit()
            return {"dataset_id": dataset_id, "status": "partial", "rows": actual_rows, "error": str(exc)}
        if not isinstance(payload, list):
            raise ValueError(f"non-list page response for {dataset_id} page {page_index}")
        rows = [row for row in payload if isinstance(row, dict)]
        if len(rows) != len(payload):
            raise ValueError(f"non-object row in {dataset_id} page {page_index}")
        part_path = snapshot_dir / f"part-{page_index:06d}.parquet"
        parquet_bytes, parquet_sha, unexpected = write_page(part_path, rows, schema["declared_fields"])
        all_unexpected.update(unexpected)
        response_sha = hashlib.sha256(body).hexdigest()
        receipt = {
            "dataset_id": dataset_id,
            "page_index": page_index,
            "offset": offset,
            "requested_limit": page_rows,
            "rows": len(rows),
            "response_bytes": len(body),
            "response_sha256": response_sha,
            "attempts": ledger,
            "unexpected_fields": unexpected,
            "retrieved_at": utc_now(),
        }
        checkpoint.execute(
            "INSERT OR REPLACE INTO pages VALUES(?,?,?,?,?,?,?,?,?,?,?)",
            [dataset_id, page_index, offset, len(rows), len(body), response_sha, str(part_path), parquet_bytes, parquet_sha, receipt["retrieved_at"], canonical_json(receipt)],
        )
        actual_rows += len(rows)
        total_parquet_bytes += parquet_bytes
        checkpoint.execute("UPDATE datasets SET actual_rows=?,completed_pages=?,parquet_bytes=? WHERE dataset_id=?", [actual_rows, page_index + 1, total_parquet_bytes, dataset_id])
        checkpoint.commit()
        print(canonical_json({"event": "page_complete", "rank": rank, "dataset_id": dataset_id, "page": page_index, "rows": len(rows), "total_rows": actual_rows, "parquet_bytes": total_parquet_bytes}), flush=True)
        offset += len(rows)
        page_index += 1
        if len(rows) < page_rows:
            break

    after_version, metadata_ledger_after = metadata_version(schema["metadata_endpoint"], attempts, timeout)
    status = "complete"
    issues: list[str] = []
    if actual_rows != expected_rows:
        status = "partial"
        issues.append(f"row_count_mismatch expected={expected_rows} actual={actual_rows}")
    if policy.get("detect_source_change") and before_version != after_version:
        status = "partial"
        issues.append(f"source_changed rowsUpdatedAt {before_version}->{after_version}")
    snapshot_manifest = {
        "dataset_id": dataset_id,
        "selection_rank": rank,
        "status": status,
        "expected_rows": expected_rows,
        "actual_rows": actual_rows,
        "page_rows": page_rows,
        "parts": page_index,
        "parquet_bytes": total_parquet_bytes,
        "source_rows_updated_at_before": before_version,
        "source_rows_updated_at_after": after_version,
        "metadata_receipts": {"before": metadata_ledger_before, "count": count_ledger, "after": metadata_ledger_after},
        "unexpected_fields": sorted(all_unexpected),
        "issues": issues,
        "raw_api_pages_retained": False,
        "completed_at": utc_now(),
    }
    (snapshot_dir / "snapshot-manifest.json").write_text(json.dumps(snapshot_manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    checkpoint.execute("UPDATE datasets SET status=?,actual_rows=?,completed_pages=?,parquet_bytes=?,source_rows_updated_at_after=?,finished_at=?,error=? WHERE dataset_id=?", [status, actual_rows, page_index, total_parquet_bytes, after_version, utc_now(), "; ".join(issues) or None, dataset_id])
    checkpoint.commit()
    return {"dataset_id": dataset_id, "status": status, "rows": actual_rows, "parquet_bytes": total_parquet_bytes, "issues": issues}


def export_registry(output: Path, checkpoint: sqlite3.Connection, contract: dict[str, Any], plan_path: Path) -> dict[str, Any]:
    columns = [row[1] for row in checkpoint.execute("PRAGMA table_info(datasets)").fetchall()]
    dataset_rows = [dict(zip(columns, row, strict=True)) for row in checkpoint.execute("SELECT * FROM datasets ORDER BY selection_rank").fetchall()]
    error_columns = [row[1] for row in checkpoint.execute("PRAGMA table_info(errors)").fetchall()]
    error_rows = [dict(zip(error_columns, row, strict=True)) for row in checkpoint.execute("SELECT * FROM errors ORDER BY error_id").fetchall()]
    with (output / "materialized-datasets.csv").open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=columns)
        writer.writeheader(); writer.writerows(dataset_rows)
    with (output / "errors.jsonl").open("w", encoding="utf-8") as handle:
        for row in error_rows:
            handle.write(canonical_json(row) + "\n")
    status_counts: dict[str, int] = {}
    for row in dataset_rows:
        status_counts[row["status"]] = status_counts.get(row["status"], 0) + 1
    summary = {
        "generated_at": utc_now(),
        "plan_sha256": sha256_file(plan_path),
        "contract_sha256": hashlib.sha256(canonical_json(contract).encode("utf-8")).hexdigest(),
        "status_counts": dict(sorted(status_counts.items())),
        "materialized_rows": sum(int(row["actual_rows"] or 0) for row in dataset_rows),
        "parquet_bytes": sum(int(row["parquet_bytes"] or 0) for row in dataset_rows),
        "errors": len(error_rows),
        "complete": status_counts.get("complete", 0),
        "selected": sum(1 for _ in csv.DictReader(plan_path.open(encoding="utf-8"))),
    }
    (output / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return summary


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--plan", type=Path, default=Path("outputs/materialization-plan-20260827/selected-datasets.csv"))
    parser.add_argument("--catalog", type=Path, default=Path("datos-gov-co-datasets.jsonl.gz"))
    parser.add_argument("--contract", type=Path, default=Path(__file__).with_name("materialization_contract.json"))
    parser.add_argument("--output", type=Path, default=Path("outputs/materialized-socrata-20260827"))
    parser.add_argument("--limit-datasets", type=int)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    contract = json.loads(args.contract.read_text(encoding="utf-8"))
    plan = list(csv.DictReader(args.plan.open(encoding="utf-8")))
    if args.limit_datasets is not None:
        plan = plan[: args.limit_datasets]
    schemas = load_catalog_schema(args.catalog)
    checkpoint = initialize_checkpoint(args.output / "materialization-checkpoint.sqlite")
    minimum_free = int(contract["selection"]["minimum_free_disk_after_bytes"])
    results: list[dict[str, Any]] = []
    for row in plan:
        dataset_id = row["dataset_id"]
        free = shutil.disk_usage(args.output).free
        if free < minimum_free:
            detail = f"free disk {free} below required floor {minimum_free}"
            checkpoint.execute("INSERT INTO errors(dataset_id,page_index,stage,error_kind,detail,recorded_at,attempts_json) VALUES(?,?,?,?,?,?,?)", [dataset_id, None, "disk_guard", "DiskBudgetExceeded", detail, utc_now(), "[]"])
            checkpoint.commit()
            print(canonical_json({"event": "disk_guard_stop", "detail": detail}), flush=True)
            break
        print(canonical_json({"event": "dataset_start", "rank": row["selection_rank"], "dataset_id": dataset_id, "expected_rows_from_plan": row["live_row_count"]}), flush=True)
        try:
            result = materialize_dataset(row, schemas[dataset_id], contract, args.output, checkpoint)
        except Exception as exc:
            checkpoint.execute("INSERT INTO errors(dataset_id,page_index,stage,error_kind,detail,recorded_at,attempts_json) VALUES(?,?,?,?,?,?,?)", [dataset_id, None, "dataset", type(exc).__name__, str(exc), utc_now(), "[]"])
            checkpoint.execute("INSERT INTO datasets(dataset_id,selection_rank,status,error,started_at,finished_at) VALUES(?,?,?,?,?,?) ON CONFLICT(dataset_id) DO UPDATE SET status='blocked',error=excluded.error,finished_at=excluded.finished_at", [dataset_id, int(row["selection_rank"]), "blocked", str(exc), utc_now(), utc_now()])
            checkpoint.commit()
            result = {"dataset_id": dataset_id, "status": "blocked", "error": str(exc)}
        results.append(result)
        print(canonical_json({"event": "dataset_finished", **result}), flush=True)
    summary = export_registry(args.output, checkpoint, contract, args.plan)
    checkpoint.close()
    print(canonical_json({"event": "run_summary", **summary}), flush=True)


if __name__ == "__main__":
    main()
