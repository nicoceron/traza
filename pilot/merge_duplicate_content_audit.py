#!/usr/bin/env python3
"""Merge and independently classify live duplicate-content audit workers."""

from __future__ import annotations

import argparse
import csv
import gzip
import hashlib
import io
import json
import re
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

DATASET_STATUSES = {"full_hashed", "sampled", "empty", "partial", "blocked"}
GROUP_VERDICTS = {
    "verified_full_content_duplicate", "mixed_full_duplicate_clusters",
    "strong_sample_duplicate_unverified_full", "same_schema_different_data",
    "common_template_distinct_publishers", "empty_equivalent", "mixed_or_inconclusive", "blocked",
}
DELETION_DISPOSITIONS = {"do_not_delete", "manual_consolidation_candidate", "inconclusive"}
BANNED_KEYS = {
    "raw_row", "raw_rows", "sample_row", "sample_rows", "raw_value", "raw_values",
    "sample_value", "sample_values", "example_values", "authorization", "x_app_token",
    "socrata_app_token", "api_key", "secret",
}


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


def stable_hash(*parts: Any) -> str:
    return hashlib.sha256(canonical_json(parts).encode("utf-8")).hexdigest()


def iter_jsonl(path: Path) -> Iterable[dict[str, Any]]:
    opener = gzip.open if path.suffix == ".gz" else open
    with opener(path, "rt", encoding="utf-8") as handle:
        for line_number, line in enumerate(handle, 1):
            if not line.strip():
                continue
            value = json.loads(line)
            if not isinstance(value, dict):
                raise ValueError(f"non-object JSONL at {path}:{line_number}")
            yield value


def read_error_rows(path: Path) -> list[dict[str, Any]]:
    if path.name == "errors.json":
        value = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(value, dict) and isinstance(value.get("errors"), list):
            rows = value["errors"]
        elif isinstance(value, list):
            rows = value
        else:
            raise ValueError(f"unsupported JSON error ledger at {path}")
        if not all(isinstance(row, dict) for row in rows):
            raise ValueError(f"non-object error event at {path}")
        return rows
    return list(iter_jsonl(path))


def write_jsonl_gz(path: Path, rows: Iterable[dict[str, Any]]) -> None:
    with path.open("wb") as raw:
        with gzip.GzipFile(fileobj=raw, mode="wb", mtime=0) as compressed:
            with io.TextIOWrapper(compressed, encoding="utf-8", newline="\n") as handle:
                for row in rows:
                    handle.write(canonical_json(row))
                    handle.write("\n")


def walk_banned(value: Any, path: str = "$") -> Iterable[str]:
    if isinstance(value, dict):
        for key, child in value.items():
            normalized = str(key).lower().replace("-", "_")
            child_path = f"{path}.{key}"
            if normalized in BANNED_KEYS:
                yield child_path
            yield from walk_banned(child, child_path)
    elif isinstance(value, list):
        for index, child in enumerate(value):
            yield from walk_banned(child, f"{path}[{index}]")


def summarize_request_receipts(fingerprints: list[dict[str, Any]]) -> dict[str, Any]:
    summary = Counter()
    http_statuses = Counter()

    def walk(value: Any) -> None:
        if isinstance(value, dict):
            attempts = value.get("attempts")
            if isinstance(attempts, list):
                summary["requests_with_attempt_ledgers"] += 1
                summary["retry_attempts"] += max(0, len(attempts) - 1)
                if value.get("ok") is False:
                    summary["failed_requests"] += 1
            for key in ("http_status", "status_code"):
                if value.get(key) is not None:
                    http_statuses[str(value[key])] += 1
                    break
            for child in value.values():
                walk(child)
        elif isinstance(value, list):
            for child in value:
                walk(child)

    for row in fingerprints:
        walk(row["request_receipts"])
    return {
        **dict(summary),
        "http_statuses": dict(http_statuses.most_common()),
    }


def summarize_error_events(errors: list[dict[str, Any]]) -> dict[str, int]:
    kinds = Counter()
    for wrapped in errors:
        event = wrapped["event"]
        if event.get("event") == "cap_decision":
            kind = "cap_decision"
        else:
            kind = first(
                event,
                "event_type",
                "error_kind",
                "error_type",
                "type",
                "kind",
                "request_stage",
                "stage",
                "record_type",
            ) or "unclassified"
        kinds[str(kind)] += 1
    return dict(kinds.most_common())


def first(row: dict[str, Any], *keys: str) -> Any:
    for key in keys:
        value = row.get(key)
        if value not in (None, "", [], {}):
            return value
    return None


def normalize_dataset_fingerprint(
    row: dict[str, Any],
    worker: int,
    full_hash_row_limit: int = 5000,
) -> dict[str, Any]:
    status = str(first(row, "dataset_status", "status") or "blocked").lower()
    status_aliases = {"ok": "sampled", "full": "full_hashed", "complete": "sampled", "error": "blocked"}
    status = status_aliases.get(status, status)
    row_count = first(row, "row_count", "live_row_count")
    if isinstance(row_count, dict):
        row_count = first(row_count, "value", "count")
    try:
        row_count = int(row_count) if row_count is not None else None
    except (TypeError, ValueError):
        row_count = None
    dataset_id = str(first(row, "dataset_id", "source_dataset_id") or "").removeprefix("datos_gov_co:")
    group_id = str(first(row, "duplicate_group_id", "group_id") or "")
    group_rank = int(first(row, "group_rank", "rank") or 0)
    observed_field_signature = first(row, "observed_field_signature", "field_signature", "schema_hash")
    if isinstance(observed_field_signature, (dict, list)):
        observed_field_signature = canonical_json(observed_field_signature)
    full_hash_rows = first(row, "full_hash_rows", "rows_fully_hashed")
    try:
        full_hash_rows = int(full_hash_rows) if full_hash_rows is not None else None
    except (TypeError, ValueError):
        full_hash_rows = None
    full_content_hash = first(row, "full_content_hash", "content_hash")
    combined_sample_hash = first(row, "combined_sample_hash", "sample_hash")
    if row_count is not None and row_count > full_hash_row_limit:
        full_content_hash = None
        full_hash_rows = 0
        if status == "partial" and combined_sample_hash:
            status = "sampled"
    normalized = {
        "contract_version": str(row.get("contract_version") or "1.0.0"),
        "dataset_fingerprint_id": str(first(row, "dataset_fingerprint_id", "fingerprint_id") or f"fingerprint:{dataset_id}:{stable_hash(group_id, row.get('retrieved_at'))}"),
        "duplicate_group_id": group_id,
        "group_rank": group_rank,
        "dataset_id": dataset_id,
        "dataset_status": status,
        "row_count": row_count,
        "observed_field_signature": observed_field_signature,
        "sample_offsets": first(row, "sample_offsets", "offsets") or [],
        "sample_window_hashes": first(row, "sample_window_hashes", "window_hashes") or {},
        "combined_sample_hash": combined_sample_hash,
        "full_content_hash": full_content_hash,
        "full_hash_rows": full_hash_rows,
        "metadata_lineage_claims_untrusted": first(row, "metadata_lineage_claims_untrusted", "lineage_claims_untrusted", "metadata_claims_untrusted") or {},
        "request_receipts": first(row, "request_receipts", "receipts") or [],
        "retrieved_at": row.get("retrieved_at"),
        "raw_rows_retained": bool(row.get("raw_rows_retained", False)),
        "auto_delete": bool(row.get("auto_delete", False)),
        "worker": worker,
        "source_record_sha256": hashlib.sha256(canonical_json(row).encode("utf-8")).hexdigest(),
    }
    return normalized


def lineage_values(value: Any) -> set[str]:
    result: set[str] = set()
    if isinstance(value, dict):
        for key, child in value.items():
            normalized_key = str(key).lower()
            if any(term in normalized_key for term in ("publisher", "attribution", "owner", "provenance", "agency")) and child not in (None, "", [], {}):
                result.add(canonical_json(child))
            elif isinstance(child, (dict, list)):
                result.update(lineage_values(child))
    elif isinstance(value, list):
        for child in value:
            result.update(lineage_values(child))
    return result


def fingerprint_lineage_token(value: Any) -> str | None:
    """Choose at most one hashed untrusted lineage claim from a fingerprint."""
    if not isinstance(value, dict):
        return None
    priorities = ("owner_id", "owner_claim", "publisher", "attribution", "agency")
    for term in priorities:
        for key, child in sorted(value.items()):
            if term in str(key).lower() and child not in (None, "", [], {}):
                return f"fingerprint_claim:{canonical_json(child)}"
    return None


def load_catalog_lineage_tokens(catalog_path: Path) -> dict[str, str]:
    """Load one untrusted publisher token per dataset for consolidation safety."""
    import duckdb

    if not catalog_path.exists():
        raise ValueError(f"untrusted lineage catalog missing: {catalog_path}")
    connection = duckdb.connect(str(catalog_path), read_only=True)
    rows = connection.execute(
        """
        SELECT subject_id, claim_kind, claim_value
        FROM untrusted_claims
        WHERE claim_kind IN (
            'catalog.owner.id',
            'catalog.owner.display_name',
            'metadata.owner'
        )
        """
    ).fetchall()
    connection.close()
    claims: dict[str, dict[str, str]] = defaultdict(dict)
    for subject_id, claim_kind, claim_value in rows:
        dataset_id = str(subject_id).rsplit(":", 1)[-1]
        text = str(claim_value or "").strip()
        if not text:
            continue
        if claim_kind == "metadata.owner":
            try:
                owner = json.loads(text)
            except (TypeError, ValueError, json.JSONDecodeError):
                owner = {}
            if isinstance(owner, dict):
                if owner.get("id"):
                    claims[dataset_id].setdefault("owner_id", str(owner["id"]))
                if owner.get("displayName"):
                    claims[dataset_id].setdefault("owner_name", str(owner["displayName"]))
        elif claim_kind == "catalog.owner.id":
            claims[dataset_id]["owner_id"] = text
        elif claim_kind == "catalog.owner.display_name":
            claims[dataset_id]["owner_name"] = text
    tokens: dict[str, str] = {}
    for dataset_id, values in claims.items():
        owner_id = re.sub(r"\s+", " ", values.get("owner_id", "").strip().casefold())
        owner_name = re.sub(r"\s+", " ", values.get("owner_name", "").strip().casefold())
        if owner_id:
            tokens[dataset_id] = f"owner_id:{owner_id}"
        elif owner_name:
            tokens[dataset_id] = f"owner_name:{owner_name}"
    return tokens


def cluster_records(group_id: str, records: list[dict[str, Any]], kind: str) -> list[dict[str, Any]]:
    grouped: dict[tuple[Any, ...], list[str]] = defaultdict(list)
    for row in records:
        digest = row["full_content_hash"] if kind == "full_content_hash" else row["combined_sample_hash"]
        if not digest:
            continue
        key = (row["row_count"], row["observed_field_signature"], digest)
        grouped[key].append(row["dataset_id"])
    clusters = []
    for (row_count, field_signature, digest), dataset_ids in sorted(grouped.items(), key=lambda item: (-len(item[1]), canonical_json(item[0]))):
        clusters.append({
            "content_cluster_id": f"content_cluster:{stable_hash(group_id, kind, row_count, field_signature, digest)}",
            "evidence_kind": kind,
            "row_count": row_count,
            "observed_field_signature": field_signature,
            "content_hash": digest,
            "dataset_ids": sorted(dataset_ids),
            "member_count": len(dataset_ids),
        })
    return clusters


def classify_group(
    group: dict[str, Any],
    records: list[dict[str, Any]],
    worker_review: dict[str, Any] | None,
    catalog_lineage_tokens: dict[str, str] | None = None,
) -> dict[str, Any]:
    member_ids = sorted(group["dataset_ids"])
    statuses = Counter(row["dataset_status"] for row in records)
    row_counts = Counter(str(row["row_count"]) for row in records)
    full_clusters = cluster_records(group["duplicate_group_id"], records, "full_content_hash")
    sample_clusters = cluster_records(group["duplicate_group_id"], records, "three_window_sample_hash")
    full_duplicate_clusters = [cluster for cluster in full_clusters if cluster["member_count"] >= 2]
    catalog_lineage_tokens = catalog_lineage_tokens or {}
    dataset_lineage_tokens = {}
    for row in records:
        dataset_id = row["dataset_id"]
        token = catalog_lineage_tokens.get(dataset_id) or fingerprint_lineage_token(
            row["metadata_lineage_claims_untrusted"]
        )
        if token:
            dataset_lineage_tokens[dataset_id] = token
    lineage = set(dataset_lineage_tokens.values())
    all_empty = len(records) == len(member_ids) and records and all(row["row_count"] == 0 for row in records) and not statuses.get("blocked")
    all_full = len(records) == len(member_ids) and all(row["dataset_status"] == "full_hashed" and row["full_content_hash"] for row in records)
    all_sampled = len(records) == len(member_ids) and all(row["combined_sample_hash"] for row in records) and not statuses.get("blocked")
    comparable_full_clusters = [cluster for cluster in full_clusters if cluster["member_count"] > 0]
    comparable_sample_clusters = [cluster for cluster in sample_clusters if cluster["member_count"] > 0]
    worker_verdict = str((worker_review or {}).get("group_verdict") or "")

    if statuses.get("blocked") == len(member_ids):
        verdict = "blocked"
    elif all_empty:
        verdict = "empty_equivalent"
    elif all_full and len(comparable_full_clusters) == 1:
        verdict = "verified_full_content_duplicate"
    elif full_duplicate_clusters:
        verdict = "mixed_full_duplicate_clusters"
    elif len(comparable_full_clusters) > 1:
        verdict = "same_schema_different_data"
    elif len(set(row["row_count"] for row in records if row["row_count"] is not None)) > 1:
        verdict = "same_schema_different_data"
    elif all_sampled and len(comparable_sample_clusters) > 1:
        verdict = "same_schema_different_data"
    elif all_sampled and len(comparable_sample_clusters) == 1:
        verdict = "strong_sample_duplicate_unverified_full"
    elif worker_verdict == "common_template_distinct_publishers" and len(lineage) > 1:
        verdict = "common_template_distinct_publishers"
    else:
        verdict = "mixed_or_inconclusive"

    consolidation_candidate_clusters = []
    for cluster in full_duplicate_clusters:
        cluster_lineages = {
            dataset_lineage_tokens[dataset_id]
            for dataset_id in cluster["dataset_ids"]
            if dataset_id in dataset_lineage_tokens
        }
        if len(cluster_lineages) <= 1:
            consolidation_candidate_clusters.append({
                "content_cluster_id": cluster["content_cluster_id"],
                "dataset_ids": cluster["dataset_ids"],
                "member_count": cluster["member_count"],
                "distinct_lineage_claims_untrusted": len(cluster_lineages),
                "survivor_selection_review_required": True,
            })

    if consolidation_candidate_clusters:
        disposition = "manual_consolidation_candidate"
    elif verdict in {"mixed_or_inconclusive", "blocked"}:
        disposition = "inconclusive"
    else:
        disposition = "do_not_delete"
    reasoning = {
        "full_hashed_members": statuses.get("full_hashed", 0),
        "sampled_members": statuses.get("sampled", 0),
        "empty_members": statuses.get("empty", 0),
        "partial_members": statuses.get("partial", 0),
        "blocked_members": statuses.get("blocked", 0),
        "distinct_row_counts": len([key for key in row_counts if key != "None"]),
        "full_duplicate_cluster_count": len(full_duplicate_clusters),
        "sample_cluster_count": len(comparable_sample_clusters),
        "distinct_lineage_claims_untrusted": len(lineage),
        "worker_verdict_untrusted": worker_verdict or None,
    }
    fingerprint_ids = sorted(row["dataset_fingerprint_id"] for row in records)
    return {
        "contract_version": "1.0.0",
        "group_review_id": f"group_review:{stable_hash(group['duplicate_group_id'], fingerprint_ids)}",
        "duplicate_group_id": group["duplicate_group_id"],
        "group_rank": group["group_rank"],
        "member_count": group["member_count"],
        "dataset_ids": member_ids,
        "dataset_status_counts": dict(sorted(statuses.items())),
        "row_count_distribution": dict(sorted(row_counts.items())),
        "content_clusters": full_clusters if full_clusters else sample_clusters,
        "consolidation_candidate_clusters": consolidation_candidate_clusters,
        "group_verdict": verdict,
        "deletion_disposition": disposition,
        "reasoning": reasoning,
        "errors_count": statuses.get("partial", 0) + statuses.get("blocked", 0),
        "retrieved_at": max((str(row.get("retrieved_at") or "") for row in records), default=None) or None,
        "auto_delete": False,
    }


def build_database(output: Path, fingerprints: list[dict[str, Any]], reviews: list[dict[str, Any]], errors: list[dict[str, Any]]) -> dict[str, int]:
    import duckdb

    database = output / "duplicate-content-audit.duckdb"
    if database.exists():
        database.unlink()
    connection = duckdb.connect(str(database))
    connection.execute("BEGIN TRANSACTION")
    connection.execute("CREATE TABLE dataset_fingerprints(dataset_fingerprint_id VARCHAR PRIMARY KEY, duplicate_group_id VARCHAR, group_rank INTEGER, dataset_id VARCHAR UNIQUE, dataset_status VARCHAR, row_count BIGINT, observed_field_signature VARCHAR, sample_offsets_json JSON, sample_window_hashes_json JSON, combined_sample_hash VARCHAR, full_content_hash VARCHAR, full_hash_rows BIGINT, metadata_lineage_claims_untrusted_json JSON, request_receipts_json JSON, retrieved_at VARCHAR, raw_rows_retained BOOLEAN, auto_delete BOOLEAN, worker INTEGER, source_record_sha256 VARCHAR)")
    connection.execute("CREATE TABLE group_reviews(group_review_id VARCHAR PRIMARY KEY, duplicate_group_id VARCHAR UNIQUE, group_rank INTEGER UNIQUE, member_count INTEGER, dataset_ids_json JSON, dataset_status_counts_json JSON, row_count_distribution_json JSON, content_clusters_json JSON, consolidation_candidate_clusters_json JSON, group_verdict VARCHAR, deletion_disposition VARCHAR, reasoning_json JSON, errors_count INTEGER, retrieved_at VARCHAR, auto_delete BOOLEAN)")
    connection.execute("CREATE TABLE errors(worker INTEGER, event_json JSON)")
    connection.executemany("INSERT INTO dataset_fingerprints VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", [(
        row["dataset_fingerprint_id"], row["duplicate_group_id"], row["group_rank"], row["dataset_id"], row["dataset_status"], row["row_count"], row["observed_field_signature"], canonical_json(row["sample_offsets"]), canonical_json(row["sample_window_hashes"]), row["combined_sample_hash"], row["full_content_hash"], row["full_hash_rows"], canonical_json(row["metadata_lineage_claims_untrusted"]), canonical_json(row["request_receipts"]), row["retrieved_at"], False, False, row["worker"], row["source_record_sha256"],
    ) for row in fingerprints])
    connection.executemany("INSERT INTO group_reviews VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", [(
        row["group_review_id"], row["duplicate_group_id"], row["group_rank"], row["member_count"], canonical_json(row["dataset_ids"]), canonical_json(row["dataset_status_counts"]), canonical_json(row["row_count_distribution"]), canonical_json(row["content_clusters"]), canonical_json(row["consolidation_candidate_clusters"]), row["group_verdict"], row["deletion_disposition"], canonical_json(row["reasoning"]), row["errors_count"], row["retrieved_at"], False,
    ) for row in reviews])
    if errors:
        connection.executemany("INSERT INTO errors VALUES (?,?)", [(row["worker"], canonical_json(row["event"])) for row in errors])
    connection.execute("CREATE VIEW manual_consolidation_candidates AS SELECT * FROM group_reviews WHERE deletion_disposition='manual_consolidation_candidate'")
    connection.execute("CREATE VIEW do_not_delete AS SELECT * FROM group_reviews WHERE deletion_disposition='do_not_delete'")
    connection.execute("CREATE VIEW inconclusive_review_queue AS SELECT * FROM group_reviews WHERE deletion_disposition='inconclusive'")
    connection.execute("COMMIT")
    tables = ["dataset_fingerprints", "group_reviews", "errors"]
    counts = {table: connection.execute(f"SELECT count(*) FROM {table}").fetchone()[0] for table in tables}
    for table in tables:
        connection.execute(f"COPY {table} TO ? (FORMAT PARQUET, COMPRESSION ZSTD)", [str(output / f"{table}.parquet")])
    connection.close()
    return counts


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", type=Path, default=Path("outputs/duplicate-content-audit-20260826"))
    parser.add_argument("--contract", type=Path, default=Path(__file__).with_name("duplicate_verification_contract.json"))
    parser.add_argument("--output", type=Path, default=Path("outputs/duplicate-content-audit-20260826/merged"))
    parser.add_argument("--catalog", type=Path, default=Path("outputs/evidence-catalog-20260826-v2/catalog.duckdb"))
    parser.add_argument("--workers", type=int, default=16)
    args = parser.parse_args()
    contract = json.loads(args.contract.read_text(encoding="utf-8"))
    assignments = json.loads((args.root / "assignments.json").read_text(encoding="utf-8"))
    groups = list(iter_jsonl(args.root / "duplicate-groups.jsonl.gz"))
    group_by_rank = {row["group_rank"]: row for row in groups}
    assignment_by_worker = {row["worker"]: row for row in assignments["assignments"]}
    expected_dataset_to_group = {
        dataset_id: (row["duplicate_group_id"], row["group_rank"])
        for row in groups for dataset_id in row["dataset_ids"]
    }
    catalog_lineage_tokens = load_catalog_lineage_tokens(args.catalog)
    fingerprints: list[dict[str, Any]] = []
    worker_reviews: dict[str, dict[str, Any]] = {}
    errors: list[dict[str, Any]] = []
    worker_sources = []

    def resolve_worker_file(worker_dir: Path, *names: str) -> Path:
        for name in names:
            candidate = worker_dir / name
            if candidate.exists():
                return candidate
        raise ValueError(f"{worker_dir.name}: required output missing ({', '.join(names)})")

    for worker in range(1, args.workers + 1):
        worker_dir = args.root / f"worker_{worker:02d}"
        fingerprint_path = resolve_worker_file(
            worker_dir,
            "dataset-fingerprints.jsonl.gz",
            "dataset_fingerprints.jsonl.gz",
            "fingerprints.jsonl.gz",
        )
        review_path = resolve_worker_file(
            worker_dir,
            "group-reviews.jsonl.gz",
            "group_reviews.jsonl.gz",
            "reviews.jsonl.gz",
        )
        error_path = resolve_worker_file(worker_dir, "errors.jsonl", "errors.jsonl.gz", "errors.json")
        worker_fingerprints = [
            normalize_dataset_fingerprint(
                row,
                worker,
                int(contract["request_policy"]["full_hash_row_limit"]),
            )
            for row in iter_jsonl(fingerprint_path)
        ]
        worker_group_reviews = list(iter_jsonl(review_path))
        worker_errors = [{"worker": worker, "event": row} for row in read_error_rows(error_path)]
        assigned_ranks = set(assignment_by_worker[worker]["group_ranks"])
        expected_ids = {dataset_id for rank in assigned_ranks for dataset_id in group_by_rank[rank]["dataset_ids"]}
        observed_ids = {row["dataset_id"] for row in worker_fingerprints}
        observed_ranks = {int(row.get("group_rank") or 0) for row in worker_group_reviews}
        if observed_ids != expected_ids or observed_ranks != assigned_ranks:
            raise ValueError(f"worker {worker:02d}: coverage mismatch ids={len(observed_ids)}/{len(expected_ids)} groups={len(observed_ranks)}/{len(assigned_ranks)}")
        for row in worker_fingerprints:
            expected_group, expected_rank = expected_dataset_to_group.get(row["dataset_id"], (None, None))
            if row["duplicate_group_id"] != expected_group or row["group_rank"] != expected_rank:
                raise ValueError(f"worker {worker:02d}: dataset/group mismatch {row['dataset_id']}")
            if row["dataset_status"] not in DATASET_STATUSES:
                raise ValueError(f"worker {worker:02d}: invalid dataset status {row['dataset_status']}")
            if row["raw_rows_retained"] or row["auto_delete"]:
                raise ValueError(f"worker {worker:02d}: trust policy violation {row['dataset_id']}")
            violations = list(walk_banned(row))
            if violations:
                raise ValueError(f"worker {worker:02d}: retained raw key {violations[0]}")
        for row in worker_group_reviews:
            if row.get("group_verdict") not in GROUP_VERDICTS or row.get("deletion_disposition") not in DELETION_DISPOSITIONS or row.get("auto_delete") is not False:
                raise ValueError(f"worker {worker:02d}: invalid group review for rank {row.get('group_rank')}")
            worker_reviews[str(row["duplicate_group_id"])] = row
        fingerprints.extend(worker_fingerprints)
        errors.extend(worker_errors)
        worker_sources.append({
            "worker": worker,
            "fingerprints": {"path": str(fingerprint_path), "count": len(worker_fingerprints), "sha256": sha256_file(fingerprint_path)},
            "reviews": {"path": str(review_path), "count": len(worker_group_reviews), "sha256": sha256_file(review_path)},
            "errors": {"path": str(error_path), "count": len(worker_errors), "sha256": sha256_file(error_path)},
        })
    if len(fingerprints) != len(expected_dataset_to_group) or len({row["dataset_id"] for row in fingerprints}) != len(fingerprints):
        raise ValueError("global dataset fingerprint coverage or uniqueness failed")
    records_by_group: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in fingerprints:
        records_by_group[row["duplicate_group_id"]].append(row)
    reviews = [
        classify_group(
            group,
            records_by_group[group["duplicate_group_id"]],
            worker_reviews.get(group["duplicate_group_id"]),
            catalog_lineage_tokens,
        )
        for group in groups
    ]
    if len(reviews) != len(groups) or len({row["duplicate_group_id"] for row in reviews}) != len(groups):
        raise ValueError("global group review coverage failed")
    fingerprints.sort(key=lambda row: (row["group_rank"], row["dataset_id"]))
    reviews.sort(key=lambda row: row["group_rank"])
    args.output.mkdir(parents=True, exist_ok=True)
    fingerprint_out = args.output / "dataset-fingerprints.jsonl.gz"
    review_out = args.output / "group-reviews.jsonl.gz"
    error_out = args.output / "errors.jsonl.gz"
    write_jsonl_gz(fingerprint_out, fingerprints)
    write_jsonl_gz(review_out, reviews)
    write_jsonl_gz(error_out, errors)
    counts = build_database(args.output, fingerprints, reviews, errors)
    verdicts = Counter(row["group_verdict"] for row in reviews)
    dispositions = Counter(row["deletion_disposition"] for row in reviews)
    statuses = Counter(row["dataset_status"] for row in fingerprints)
    request_summary = summarize_request_receipts(fingerprints)
    error_event_types = summarize_error_events(errors)
    consolidation_cluster_count = sum(len(row["consolidation_candidate_clusters"]) for row in reviews)
    consolidation_dataset_count = sum(
        cluster["member_count"]
        for row in reviews
        for cluster in row["consolidation_candidate_clusters"]
    )
    with (args.output / "manual-consolidation-candidates.csv").open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["group_rank", "duplicate_group_id", "content_cluster_id", "cluster_member_count", "dataset_ids", "distinct_lineage_claims_untrusted", "survivor_selection_review_required"])
        for row in reviews:
            for cluster in row["consolidation_candidate_clusters"]:
                writer.writerow([row["group_rank"], row["duplicate_group_id"], cluster["content_cluster_id"], cluster["member_count"], ";".join(cluster["dataset_ids"]), cluster["distinct_lineage_claims_untrusted"], True])
    validation = {
        "valid": True,
        "expected_groups": len(groups), "observed_groups": len(reviews),
        "expected_datasets": len(expected_dataset_to_group), "observed_datasets": len(fingerprints),
        "unique_groups": len({row["duplicate_group_id"] for row in reviews}),
        "unique_datasets": len({row["dataset_id"] for row in fingerprints}),
        "raw_rows_retained": False, "auto_delete_true": 0,
    }
    validation_path = args.output / "validation-report.json"
    validation_path.write_text(json.dumps(validation, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    artifacts = {}
    for path in sorted(args.output.iterdir()):
        if path.is_file() and path.name not in {"manifest.json", "FINAL_REPORT.md"}:
            artifacts[path.name] = {"sha256": sha256_file(path), "bytes": path.stat().st_size}
    manifest = {
        "built_at": utc_now(), "contract_sha256": sha256_file(args.contract),
        "assignment_sha256": sha256_file(args.root / "assignments.json"),
        "group_source_sha256": sha256_file(args.root / "duplicate-groups.jsonl.gz"),
        "untrusted_lineage_catalog_sha256": sha256_file(args.catalog),
        "worker_sources": worker_sources, "counts": counts,
        "dataset_statuses": dict(statuses.most_common()), "group_verdicts": dict(verdicts.most_common()),
        "deletion_dispositions": dict(dispositions.most_common()), "artifacts": artifacts,
        "request_summary": request_summary, "error_event_types": error_event_types,
        "manual_consolidation_cluster_count": consolidation_cluster_count,
        "manual_consolidation_dataset_memberships": consolidation_dataset_count,
        "policy": contract["trust_policy"],
    }
    (args.output / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    report = f"""# Live duplicate-content audit

Generated: {manifest['built_at']}

- Structural groups checked: **{len(reviews):,}/{len(groups):,}**
- Grouped datasets checked: **{len(fingerprints):,}/{len(expected_dataset_to_group):,}**
- Retained request/error events: **{len(errors):,}**
- Exact full-hash consolidation review clusters: **{consolidation_cluster_count:,}** ({consolidation_dataset_count:,} dataset memberships)

Dataset evidence status:

```json
{json.dumps(dict(statuses.most_common()), ensure_ascii=False, indent=2)}
```

Group verdicts:

```json
{json.dumps(dict(verdicts.most_common()), ensure_ascii=False, indent=2)}
```

Deletion disposition:

```json
{json.dumps(dict(dispositions.most_common()), ensure_ascii=False, indent=2)}
```

Request/retry summary:

```json
{json.dumps(request_summary, ensure_ascii=False, indent=2)}
```

Retained event types (including informational cap decisions):

```json
{json.dumps(error_event_types, ensure_ascii=False, indent=2)}
```

`manual-consolidation-candidates.csv` contains only exact full-content clusters with non-conflicting lineage context. It never expands a duplicate subcluster to the entire structural group. It is a review queue, not a deletion command. Common templates, different live data, and distinct publishers remain `do_not_delete`.
"""
    (args.output / "FINAL_REPORT.md").write_text(report, encoding="utf-8")
    print(json.dumps({"valid": True, "counts": counts, "verdicts": dict(verdicts), "dispositions": dict(dispositions)}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
