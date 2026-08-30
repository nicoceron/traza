#!/usr/bin/env python3
"""Export ranked duplicate-review groups from the normalized DuckDB catalog."""

from __future__ import annotations

import argparse
import gzip
import io
import json
import hashlib
from pathlib import Path

import duckdb


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--database", type=Path, default=Path("outputs/normalized-intelligence-20260826/normalized-catalog.duckdb"))
    parser.add_argument("--output", type=Path, default=Path("outputs/duplicate-content-audit-20260826/duplicate-groups.jsonl.gz"))
    parser.add_argument("--assignments", type=Path, default=Path("outputs/duplicate-content-audit-20260826/assignments.json"))
    parser.add_argument("--workers", type=int, default=16)
    args = parser.parse_args()
    connection = duckdb.connect(str(args.database), read_only=True)
    source_rows = connection.execute(
        "SELECT duplicate_group_id, structural_fingerprint, member_count, dataset_ids_json, basis "
        "FROM duplicate_groups ORDER BY member_count DESC, duplicate_group_id"
    ).fetchall()
    connection.close()
    rows = []
    for rank, (group_id, fingerprint, member_count, ids_json, basis) in enumerate(source_rows, 1):
        rows.append({
            "group_rank": rank,
            "duplicate_group_id": group_id,
            "structural_fingerprint": fingerprint,
            "member_count": member_count,
            "dataset_ids": json.loads(ids_json),
            "basis": basis,
            "auto_merge": False,
            "auto_delete": False,
        })
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("wb") as raw:
        with gzip.GzipFile(fileobj=raw, mode="wb", mtime=0) as compressed:
            with io.TextIOWrapper(compressed, encoding="utf-8", newline="\n") as handle:
                for row in rows:
                    handle.write(json.dumps(row, ensure_ascii=False, sort_keys=True, separators=(",", ":")))
                    handle.write("\n")
    bins = [{"worker": index + 1, "group_ranks": [], "group_count": 0, "membership_count": 0} for index in range(args.workers)]
    for row in sorted(rows, key=lambda item: (-item["member_count"], item["group_rank"])):
        target = min(bins, key=lambda item: (item["membership_count"], item["group_count"], item["worker"]))
        target["group_ranks"].append(row["group_rank"])
        target["group_count"] += 1
        target["membership_count"] += row["member_count"]
    for target in bins:
        target["group_ranks"].sort()
    assignment_payload = {
        "source": str(args.output),
        "source_sha256": hashlib.sha256(args.output.read_bytes()).hexdigest(),
        "worker_count": args.workers,
        "assignments": bins,
    }
    args.assignments.write_text(json.dumps(assignment_payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"groups": len(rows), "memberships": sum(row["member_count"] for row in rows), "output": str(args.output), "assignments": bins}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
