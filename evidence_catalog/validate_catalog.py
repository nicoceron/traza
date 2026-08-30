#!/usr/bin/env python3
"""Independently validate a generated evidence catalog and write a receipt."""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
from pathlib import Path
from typing import Any

import duckdb


TABLES = (
    "artifacts",
    "assets",
    "tables",
    "columns",
    "untrusted_claims",
    "semantic_assertions",
    "duplicate_candidates",
    "issues",
    "graph_nodes",
    "graph_edges",
)


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def rows_as_dicts(cursor: duckdb.DuckDBPyConnection) -> list[dict[str, Any]]:
    names = [item[0] for item in cursor.description]
    return [dict(zip(names, row, strict=True)) for row in cursor.fetchall()]


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    output = args.output.resolve()
    manifest = json.loads((output / "manifest.json").read_text(encoding="utf-8"))
    connection = duckdb.connect(str(output / "catalog.duckdb"), read_only=True)

    database_counts = {
        name: connection.execute(f"SELECT count(*) FROM {name}").fetchone()[0]
        for name in TABLES
    }
    parquet_counts = {
        name: connection.execute(
            "SELECT count(*) FROM read_parquet(?)", [str(output / f"{name}.parquet")]
        ).fetchone()[0]
        for name in TABLES
    }
    output_hashes = {
        f"{name}.parquet": sha256_file(output / f"{name}.parquet") for name in TABLES
    }
    checks = {
        "manifest_counts_match_database": database_counts == manifest["counts"],
        "parquet_counts_match_database": parquet_counts == database_counts,
        "parquet_hashes_match_manifest": output_hashes == manifest["outputs"],
        "orphan_tables": connection.execute(
            "SELECT count(*) FROM tables t LEFT JOIN assets a USING(asset_id) WHERE a.asset_id IS NULL"
        ).fetchone()[0],
        "orphan_columns": connection.execute(
            "SELECT count(*) FROM columns c LEFT JOIN tables t USING(table_id) WHERE t.table_id IS NULL"
        ).fetchone()[0],
        "orphan_edges": connection.execute(
            """
            SELECT count(*) FROM graph_edges e
            LEFT JOIN graph_nodes f ON e.from_node=f.node_id
            LEFT JOIN graph_nodes t ON e.to_node=t.node_id
            WHERE f.node_id IS NULL OR t.node_id IS NULL
            """
        ).fetchone()[0],
        "trusted_source_claims": connection.execute(
            "SELECT count(*) FROM untrusted_claims WHERE trusted=TRUE"
        ).fetchone()[0],
        "trusted_semantic_candidates": connection.execute(
            "SELECT count(*) FROM graph_edges WHERE edge_type='CANDIDATE_MATCHES' AND auto_usable=TRUE"
        ).fetchone()[0],
        "auto_merged_duplicates": connection.execute(
            "SELECT count(*) FROM duplicate_candidates WHERE auto_merge=TRUE"
        ).fetchone()[0],
        "artifact_parse_errors": connection.execute(
            "SELECT coalesce(sum(parse_errors),0) FROM artifacts"
        ).fetchone()[0],
    }
    reference_manifest = json.loads(
        (output / "reference_manifest.json").read_text(encoding="utf-8")
    )
    checks["reference_failures"] = sum(
        item.get("status") not in {"fetched", "cached"} or bool(item.get("error"))
        for item in reference_manifest
    )

    issue_summary = rows_as_dicts(
        connection.execute(
            """
            SELECT code, severity, count(*) AS count
            FROM issues GROUP BY code, severity ORDER BY count DESC, code
            """
        )
    )
    family_summary = rows_as_dicts(
        connection.execute(
            """
            SELECT family, role, count(*) AS records,
                   sum(observed_row_count) AS observed_rows,
                   sum(observed_non_null_cells) AS observed_non_null_cells
            FROM assets GROUP BY family, role ORDER BY records DESC, family
            """
        )
    )
    semantic_summary = rows_as_dicts(
        connection.execute(
            """
            SELECT predicate, object_id, count(*) AS candidates,
                   round(avg(confidence), 3) AS average_confidence
            FROM semantic_assertions
            GROUP BY predicate, object_id
            ORDER BY candidates DESC, object_id
            """
        )
    )
    duplicate_summary = rows_as_dicts(
        connection.execute(
            """
            SELECT match_kind, status, auto_merge, count(*) AS candidates,
                   round(avg(confidence), 3) AS average_confidence
            FROM duplicate_candidates
            GROUP BY match_kind, status, auto_merge
            """
        )
    )
    connection.close()

    boolean_checks_pass = all(
        checks[key]
        for key in (
            "manifest_counts_match_database",
            "parquet_counts_match_database",
            "parquet_hashes_match_manifest",
        )
    )
    zero_checks_pass = all(
        checks[key] == 0
        for key in (
            "orphan_tables",
            "orphan_columns",
            "orphan_edges",
            "trusted_source_claims",
            "trusted_semantic_candidates",
            "auto_merged_duplicates",
            "artifact_parse_errors",
            "reference_failures",
        )
    )
    report = {
        "status": "pass" if boolean_checks_pass and zero_checks_pass else "fail",
        "validated_at": dt.datetime.now(dt.timezone.utc).isoformat(),
        "output": str(output),
        "checks": checks,
        "database_counts": database_counts,
        "issue_summary": issue_summary,
        "family_summary": family_summary,
        "semantic_summary": semantic_summary,
        "duplicate_summary": duplicate_summary,
        "reference_manifest": reference_manifest,
    }
    report_path = output / "validation-report.json"
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"status": report["status"], "checks": checks, "counts": database_counts}, indent=2))
    return 0 if report["status"] == "pass" else 1


if __name__ == "__main__":
    raise SystemExit(main())
