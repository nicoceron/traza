#!/usr/bin/env python3
"""Independently validate a completed Socrata Parquet materialization."""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import shutil
import sqlite3
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pyarrow.parquet as pq


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def json_load(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def canonical_json_sha256(value: Any) -> str:
    payload = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, default=Path("outputs/materialized-socrata-20260827"))
    parser.add_argument("--plan", type=Path, default=Path("outputs/materialization-plan-20260827/selected-datasets.csv"))
    parser.add_argument("--contract", type=Path, default=Path("pilot/materialization_contract.json"))
    args = parser.parse_args()

    failures: list[str] = []
    warnings: list[str] = []
    checks: list[dict[str, Any]] = []

    def check(name: str, condition: bool, detail: str) -> None:
        checks.append({"name": name, "passed": bool(condition), "detail": detail})
        if not condition:
            failures.append(f"{name}: {detail}")

    with args.plan.open(newline="", encoding="utf-8") as handle:
        plan = list(csv.DictReader(handle))
    selected = {row["dataset_id"]: row for row in plan}

    connection = sqlite3.connect(args.output / "materialization-checkpoint.sqlite")
    connection.row_factory = sqlite3.Row
    datasets = {row["dataset_id"]: dict(row) for row in connection.execute("SELECT * FROM datasets")}
    pages = [dict(row) for row in connection.execute("SELECT * FROM pages ORDER BY dataset_id,page_index")]
    errors = [dict(row) for row in connection.execute("SELECT * FROM errors ORDER BY error_id")]

    check("selected_dataset_count", len(selected) == 213, f"selected={len(selected)} expected=213")
    check("checkpoint_dataset_count", len(datasets) == len(selected), f"checkpoint={len(datasets)} selected={len(selected)}")
    check("exact_dataset_membership", set(datasets) == set(selected), f"missing={sorted(set(selected)-set(datasets))[:10]} unexpected={sorted(set(datasets)-set(selected))[:10]}")
    check("all_complete", all(row["status"] == "complete" for row in datasets.values()), f"statuses={dict(Counter(row['status'] for row in datasets.values()))}")
    check("selection_ranks_match", all(int(datasets[k]["selection_rank"]) == int(selected[k]["selection_rank"]) for k in set(datasets) & set(selected)), "checkpoint ranks equal plan ranks")
    check("fresh_counts_reconciled", all(row["expected_rows"] == row["actual_rows"] for row in datasets.values()), "expected_rows equals actual_rows for every completed snapshot")
    check("source_versions_stable", all(row["source_rows_updated_at_before"] == row["source_rows_updated_at_after"] for row in datasets.values()), "rowsUpdatedAt before equals rowsUpdatedAt after for every dataset")

    page_groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for page in pages:
        page_groups[page["dataset_id"]].append(page)

    recorded_paths: set[Path] = set()
    verified_file_bytes = 0
    verified_file_rows = 0
    manifest_count = 0
    for dataset_id, dataset in sorted(datasets.items(), key=lambda item: int(item[1]["selection_rank"])):
        group = page_groups.get(dataset_id, [])
        check(f"pages_present:{dataset_id}", bool(group), f"pages={len(group)}")
        expected_offset = 0
        for expected_index, page in enumerate(group):
            if page["page_index"] != expected_index:
                failures.append(f"page_index_contiguous:{dataset_id}: expected={expected_index} actual={page['page_index']}")
            if page["offset_rows"] != expected_offset:
                failures.append(f"page_offset_contiguous:{dataset_id}: expected={expected_offset} actual={page['offset_rows']}")
            expected_offset += page["row_count"]

            path = Path(page["parquet_path"])
            recorded_paths.add(path.resolve())
            if not path.is_file():
                failures.append(f"missing_parquet:{path}")
                continue
            actual_bytes = path.stat().st_size
            if actual_bytes != page["parquet_bytes"]:
                failures.append(f"parquet_size:{path}: expected={page['parquet_bytes']} actual={actual_bytes}")
            actual_hash = sha256_file(path)
            if actual_hash != page["parquet_sha256"]:
                failures.append(f"parquet_sha256:{path}: expected={page['parquet_sha256']} actual={actual_hash}")
            parquet_file = pq.ParquetFile(path)
            metadata_rows = parquet_file.metadata.num_rows
            if metadata_rows != page["row_count"]:
                failures.append(f"parquet_rows:{path}: expected={page['row_count']} actual={metadata_rows}")
            names = set(parquet_file.schema_arrow.names)
            if not {"_source_row_sha256", "_extra_json"}.issubset(names):
                failures.append(f"required_provenance_columns:{path}: names={sorted(names)}")
            verified_file_bytes += actual_bytes
            verified_file_rows += metadata_rows

        page_rows = sum(page["row_count"] for page in group)
        page_bytes = sum(page["parquet_bytes"] for page in group)
        if page_rows != dataset["actual_rows"]:
            failures.append(f"dataset_page_rows:{dataset_id}: pages={page_rows} dataset={dataset['actual_rows']}")
        if page_bytes != dataset["parquet_bytes"]:
            failures.append(f"dataset_page_bytes:{dataset_id}: pages={page_bytes} dataset={dataset['parquet_bytes']}")
        if len(group) != dataset["completed_pages"]:
            failures.append(f"dataset_page_count:{dataset_id}: pages={len(group)} dataset={dataset['completed_pages']}")

        manifest_path = Path(dataset["snapshot_dir"]) / "snapshot-manifest.json"
        if not manifest_path.is_file():
            failures.append(f"missing_manifest:{manifest_path}")
        else:
            manifest_count += 1
            manifest = json_load(manifest_path)
            for key, value in {
                "dataset_id": dataset_id,
                "status": "complete",
                "expected_rows": dataset["expected_rows"],
                "actual_rows": dataset["actual_rows"],
                "parts": dataset["completed_pages"],
                "parquet_bytes": dataset["parquet_bytes"],
                "source_rows_updated_at_before": dataset["source_rows_updated_at_before"],
                "source_rows_updated_at_after": dataset["source_rows_updated_at_after"],
            }.items():
                if manifest.get(key) != value:
                    failures.append(f"manifest_value:{dataset_id}:{key}: expected={value!r} actual={manifest.get(key)!r}")
            if manifest.get("raw_api_pages_retained") is not False:
                failures.append(f"raw_api_retention_flag:{dataset_id}: {manifest.get('raw_api_pages_retained')!r}")
            if manifest.get("issues"):
                failures.append(f"manifest_issues:{dataset_id}: {manifest.get('issues')!r}")

    actual_paths = {path.resolve() for path in (args.output / "datasets").rglob("*.parquet")}
    check("exact_parquet_membership", actual_paths == recorded_paths, f"actual={len(actual_paths)} recorded={len(recorded_paths)} extras={len(actual_paths-recorded_paths)} missing={len(recorded_paths-actual_paths)}")
    check("manifest_count", manifest_count == len(datasets), f"manifests={manifest_count} datasets={len(datasets)}")
    check("checkpoint_page_count", len(pages) == len(recorded_paths), f"pages={len(pages)} unique_paths={len(recorded_paths)}")

    total_rows = sum(row["actual_rows"] for row in datasets.values())
    total_bytes = sum(row["parquet_bytes"] for row in datasets.values())
    check("verified_row_total", verified_file_rows == total_rows, f"files={verified_file_rows} checkpoint={total_rows}")
    check("verified_byte_total", verified_file_bytes == total_bytes, f"files={verified_file_bytes} checkpoint={total_bytes}")

    summary = json_load(args.output / "summary.json")
    check("summary_rows", summary.get("materialized_rows") == total_rows, f"summary={summary.get('materialized_rows')} checkpoint={total_rows}")
    check("summary_bytes", summary.get("parquet_bytes") == total_bytes, f"summary={summary.get('parquet_bytes')} checkpoint={total_bytes}")
    check("summary_complete", summary.get("complete") == len(datasets), f"summary={summary.get('complete')} checkpoint={len(datasets)}")
    check("plan_sha256", summary.get("plan_sha256") == sha256_file(args.plan), "summary plan hash equals current plan")
    check("contract_sha256", summary.get("contract_sha256") == canonical_json_sha256(json_load(args.contract)), "summary canonical contract hash equals current contract")

    materialized_csv = list(csv.DictReader((args.output / "materialized-datasets.csv").open(newline="", encoding="utf-8")))
    check("materialized_csv_count", len(materialized_csv) == len(datasets), f"csv={len(materialized_csv)} checkpoint={len(datasets)}")
    check("materialized_csv_membership", {row["dataset_id"] for row in materialized_csv} == set(datasets), "CSV IDs equal checkpoint IDs")

    unresolved_errors = [error for error in errors if error["error_kind"] != "DiskBudgetExceeded"]
    resolved_disk_guards = [error for error in errors if error["error_kind"] == "DiskBudgetExceeded"]
    check("no_unresolved_errors", not unresolved_errors, f"unresolved_errors={len(unresolved_errors)}")
    if resolved_disk_guards:
        warnings.append(f"{len(resolved_disk_guards)} resolved DiskBudgetExceeded event retained in the error ledger")

    plan_rows = sum(int(row["live_row_count"]) for row in plan)
    live_row_delta = total_rows - plan_rows
    if live_row_delta:
        changed = [
            {"dataset_id": dataset_id, "planned_rows": int(selected[dataset_id]["live_row_count"]), "materialized_rows": datasets[dataset_id]["actual_rows"], "delta": datasets[dataset_id]["actual_rows"] - int(selected[dataset_id]["live_row_count"])}
            for dataset_id in datasets
            if datasets[dataset_id]["actual_rows"] != int(selected[dataset_id]["live_row_count"])
        ]
        warnings.append(f"fresh live counts differ from the plan by {live_row_delta:+d} rows across {len(changed)} dataset(s)")
    else:
        changed = []

    disk = shutil.disk_usage(args.output)
    report = {
        "generated_at": utc_now(),
        "status": "pass" if not failures else "fail",
        "checks_passed": sum(1 for item in checks if item["passed"]),
        "checks_total": len(checks),
        "failures": failures,
        "warnings": warnings,
        "selected_datasets": len(selected),
        "complete_datasets": sum(1 for row in datasets.values() if row["status"] == "complete"),
        "materialized_rows": total_rows,
        "planned_rows": plan_rows,
        "live_row_delta": live_row_delta,
        "changed_live_counts": changed,
        "parquet_parts": len(pages),
        "parquet_bytes": total_bytes,
        "output_directory_bytes": sum(path.stat().st_size for path in args.output.rglob("*") if path.is_file()),
        "free_disk_bytes": disk.free,
        "historical_error_records": len(errors),
        "resolved_disk_guard_records": len(resolved_disk_guards),
        "checks": checks,
    }
    (args.output / "validation-report.json").write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    gib = 1024 ** 3
    lines = [
        "# Final Materialization Report",
        "",
        f"Validation: **{report['status'].upper()}** ({report['checks_passed']}/{report['checks_total']} aggregate checks; zero file-level failures required).",
        "",
        f"- Fully materialized datasets: **{report['complete_datasets']}/{report['selected_datasets']}**.",
        f"- Materialized rows: **{report['materialized_rows']:,}** ({report['live_row_delta']:+,} versus the audited plan).",
        f"- Parquet parts: **{report['parquet_parts']:,}**.",
        f"- Compressed Parquet bytes: **{report['parquet_bytes']:,}** ({report['parquet_bytes']/gib:.2f} GiB).",
        f"- Total output-directory bytes: **{report['output_directory_bytes']:,}** ({report['output_directory_bytes']/gib:.2f} GiB).",
        f"- Free disk after validation: **{report['free_disk_bytes']/gib:.2f} GiB**.",
        "- Every recorded Parquet part was independently checked for existence, byte size, SHA-256, metadata row count, and required provenance columns.",
        "- Every dataset reconciles its page row/byte sums, fresh live count, stable source version, checkpoint state, and snapshot manifest.",
        "- No raw API response pages were retained.",
        "",
        "## Warnings",
        "",
    ]
    lines.extend(f"- {warning}." for warning in warnings)
    if not warnings:
        lines.append("- None.")
    if failures:
        lines.extend(["", "## Failures", ""] + [f"- {failure}" for failure in failures])
    (args.output / "FINAL_REPORT.md").write_text("\n".join(lines) + "\n", encoding="utf-8")

    print(json.dumps({key: report[key] for key in ("status", "checks_passed", "checks_total", "complete_datasets", "materialized_rows", "parquet_parts", "parquet_bytes", "output_directory_bytes", "free_disk_bytes", "warnings")}, indent=2))
    return 0 if not failures else 1


if __name__ == "__main__":
    raise SystemExit(main())
