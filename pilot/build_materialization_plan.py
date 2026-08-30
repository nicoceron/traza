#!/usr/bin/env python3
"""Build an evidence-backed, disk-budgeted Socrata materialization plan."""

from __future__ import annotations

import argparse
import csv
import gzip
import hashlib
import json
import math
import shutil
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable


def canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def iter_jsonl_gz(path: Path) -> Iterable[dict[str, Any]]:
    with gzip.open(path, "rt", encoding="utf-8") as handle:
        for line in handle:
            if line.strip():
                yield json.loads(line)


def parse_json(value: Any, fallback: Any) -> Any:
    if value in (None, ""):
        return fallback
    if isinstance(value, (dict, list)):
        return value
    try:
        return json.loads(value)
    except (TypeError, ValueError):
        return fallback


def catalog_records(path: Path) -> dict[str, dict[str, Any]]:
    records: dict[str, dict[str, Any]] = {}
    for ordinal, source in enumerate(iter_jsonl_gz(path), 1):
        catalog = source.get("catalog") or {}
        resource = catalog.get("resource") or {}
        classification = catalog.get("classification") or {}
        owner = catalog.get("owner") or {}
        metadata = source.get("metadata") or {}
        dataset_id = str(source.get("dataset_id") or "")
        rows = source.get("rows") if isinstance(source.get("rows"), list) else []
        sample_bytes = sum(len(canonical_json(row).encode("utf-8")) for row in rows if isinstance(row, dict))
        sample_objects = sum(isinstance(row, dict) for row in rows)
        declared_fields = resource.get("columns_field_name") or [
            column.get("fieldName") for column in metadata.get("columns") or [] if isinstance(column, dict)
        ]
        records[dataset_id] = {
            "catalog_ordinal": ordinal,
            "dataset_id": dataset_id,
            "title_untrusted": str(resource.get("name") or metadata.get("name") or ""),
            "publisher_untrusted": str(resource.get("attribution") or owner.get("display_name") or ""),
            "category_untrusted": str(classification.get("domain_category") or metadata.get("category") or ""),
            "license_untrusted": str((catalog.get("metadata") or {}).get("license") or metadata.get("licenseId") or ""),
            "data_updated_at_untrusted": str(resource.get("data_updated_at") or resource.get("updatedAt") or ""),
            "declared_field_count": len([field for field in declared_fields if field]),
            "sample_json_bytes": sample_bytes,
            "sample_object_rows": sample_objects,
        }
    return records


def normalized_records(path: Path) -> tuple[dict[str, dict[str, Any]], dict[str, dict[str, Any]]]:
    import duckdb

    connection = duckdb.connect(str(path), read_only=True)
    dataset_columns = [row[0] for row in connection.execute("DESCRIBE datasets").fetchall()]
    datasets = {
        row[dataset_columns.index("dataset_id")]: dict(zip(dataset_columns, row, strict=True))
        for row in connection.execute("SELECT * FROM datasets").fetchall()
    }
    join_rows = connection.execute(
        """
        SELECT left_dataset_id,
               count(*) AS join_count,
               max(observed_match_ratio) AS max_ratio,
               sum(CASE WHEN observed_match_ratio >= 0.9 THEN 1 ELSE 0 END) AS strong_joins
        FROM joins
        GROUP BY left_dataset_id
        """
    ).fetchall()
    connection.close()
    joins = {
        row[0]: {"join_count": row[1], "max_join_ratio": row[2], "strong_join_count": row[3]}
        for row in join_rows
    }
    return datasets, joins


def duplicate_representatives(path: Path) -> tuple[set[str], dict[str, str]]:
    import duckdb

    connection = duckdb.connect(str(path), read_only=True)
    rows = connection.execute(
        "SELECT consolidation_candidate_clusters_json FROM manual_consolidation_candidates"
    ).fetchall()
    connection.close()
    excluded: set[str] = set()
    representative_for: dict[str, str] = {}
    for (payload,) in rows:
        for cluster in parse_json(payload, []):
            dataset_ids = sorted(str(item) for item in cluster.get("dataset_ids") or [])
            if len(dataset_ids) < 2:
                continue
            representative = dataset_ids[0]
            for dataset_id in dataset_ids[1:]:
                excluded.add(dataset_id)
                representative_for[dataset_id] = representative
    return excluded, representative_for


def parse_datetime(value: str) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


def score_record(
    audit: dict[str, Any], normalized: dict[str, Any], joins: dict[str, Any], metadata: dict[str, Any]
) -> tuple[int, list[str], list[str], list[str]]:
    profile = audit.get("value_profile") or {}
    capabilities = set(profile.get("capabilities") or [])
    topics = {
        str(row.get("topic"))
        for row in ((audit.get("source_claims") or {}).get("metadata_topics") or [])
        if isinstance(row, dict) and row.get("topic")
    }
    score = 10
    reasons: list[str] = ["complete live count and deterministic sample"]
    use_cases: list[str] = []

    weights = {
        "time_series_analysis": 14,
        "territorial_metric_analysis": 14,
        "transaction_or_registry_analysis": 12,
        "entity_linkage_candidate": 8,
        "territorial_analysis": 4,
    }
    for capability, points in weights.items():
        if capability in capabilities:
            score += points
            reasons.append(f"observed {capability} (+{points})")

    topic_weights = {
        "macroeconomy_public_finance": 10,
        "procurement_public_entities": 9,
        "commerce_industry": 7,
        "justice_security": 7,
        "labor_income": 6,
        "agriculture_food": 5,
        "land_housing": 5,
        "territory_infrastructure": 5,
        "transport_mobility": 4,
        "demography": 4,
        "environment": 3,
    }
    topic_points = min(15, sum(topic_weights.get(topic, 0) for topic in topics))
    if topic_points:
        score += topic_points
        reasons.append(f"supporting untrusted topic evidence (+{topic_points}, capped)")

    regional_shape = {"time_series_analysis", "territorial_metric_analysis"}.issubset(capabilities)
    compliance_shape = {"entity_linkage_candidate", "transaction_or_registry_analysis"}.issubset(capabilities)
    if regional_shape and topics & {
        "commerce_industry", "labor_income", "agriculture_food", "land_housing",
        "transport_mobility", "territory_infrastructure", "demography", "environment",
    }:
        use_cases.append("regional_investment_demand")
    if regional_shape and "macroeconomy_public_finance" in topics:
        use_cases.append("regional_gdp_public_finance")
    if compliance_shape and topics & {"procurement_public_entities", "commerce_industry", "justice_security"}:
        use_cases.append("company_person_compliance")

    max_join = float(joins.get("max_join_ratio") or 0)
    if max_join >= 0.9:
        score += 10
        reasons.append("value-backed geographic/reference join >= 0.90 (+10)")
    elif max_join >= 0.75:
        score += 6
        reasons.append("value-backed geographic/reference join >= 0.75 (+6)")

    row_count = audit.get("row_count")
    if isinstance(row_count, int) and row_count >= 100:
        points = 6 if row_count <= 1_000_000 else 4
        score += points
        reasons.append(f"usable live row volume (+{points})")
    if int(profile.get("observed_field_count") or 0) >= 3:
        score += 4
        reasons.append("at least three observed fields (+4)")

    updated = parse_datetime(metadata["data_updated_at_untrusted"])
    if updated:
        age_days = (datetime.now(timezone.utc) - updated.astimezone(timezone.utc)).days
        if age_days <= 730:
            score += 5
            reasons.append("source claims data update within two years (+5, weak evidence)")
        elif age_days <= 1825:
            score += 2
            reasons.append("source claims data update within five years (+2, weak evidence)")

    if not use_cases:
        score -= 20
        reasons.append("no complete observed shape plus supporting topic for target products (-20)")
    privacy = str(normalized.get("privacy_level") or "unknown")
    gates: list[str] = []
    if audit.get("status") != "ok" or normalized.get("evidence_status") != "complete":
        gates.append("incomplete_live_evidence")
    if privacy != "none_observed":
        gates.append(f"privacy_{privacy}")
    if not isinstance(row_count, int) or row_count <= 0:
        gates.append("missing_or_zero_live_rows")
    return max(0, min(100, score)), reasons, sorted(use_cases), gates


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--catalog", type=Path, default=Path("datos-gov-co-datasets.jsonl.gz"))
    parser.add_argument("--audit", type=Path, default=Path("outputs/pilot-socrata-audit-20260826/socrata-value-audit.jsonl.gz"))
    parser.add_argument("--normalized-db", type=Path, default=Path("outputs/normalized-intelligence-20260826/normalized-catalog.duckdb"))
    parser.add_argument("--duplicate-db", type=Path, default=Path("outputs/duplicate-content-audit-20260826/merged/duplicate-content-audit.duckdb"))
    parser.add_argument("--contract", type=Path, default=Path(__file__).with_name("materialization_contract.json"))
    parser.add_argument("--output", type=Path, default=Path("outputs/materialization-plan-20260827"))
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)

    contract = json.loads(args.contract.read_text(encoding="utf-8"))
    selection = contract["selection"]
    estimation = contract["size_estimation"]
    catalog = catalog_records(args.catalog)
    normalized, joins = normalized_records(args.normalized_db)
    audits = {row["dataset_id"]: row for row in iter_jsonl_gz(args.audit)}
    excluded_duplicates, representative_for = duplicate_representatives(args.duplicate_db)
    if set(catalog) != set(audits) or set(catalog) != set(normalized):
        raise ValueError("catalog, live audit, and normalized dataset identities do not reconcile")

    rows: list[dict[str, Any]] = []
    for dataset_id, metadata in catalog.items():
        audit = audits[dataset_id]
        norm = normalized[dataset_id]
        join = joins.get(dataset_id, {})
        score, reasons, use_cases, gates = score_record(audit, norm, join, metadata)
        row_count = audit.get("row_count") if isinstance(audit.get("row_count"), int) else None
        sample_rows = metadata["sample_object_rows"]
        observed_bpr = (
            metadata["sample_json_bytes"] / sample_rows if sample_rows else 0
        )
        estimated_bpr = max(float(estimation["minimum_estimated_bytes_per_row"]), observed_bpr)
        raw_estimate = math.ceil(estimated_bpr * row_count) if row_count is not None else None
        lower = math.ceil(raw_estimate * estimation["parquet_lower_ratio"]) if raw_estimate is not None else None
        central = math.ceil(raw_estimate * estimation["parquet_central_ratio"]) if raw_estimate is not None else None
        upper = math.ceil(raw_estimate * estimation["parquet_upper_ratio"]) if raw_estimate is not None else None
        if dataset_id in excluded_duplicates:
            gates.append("verified_same_lineage_duplicate_nonrepresentative")
        if score < selection["minimum_value_score"]:
            gates.append("below_value_threshold")
        if upper is None or upper > selection["maximum_single_upper_estimate_bytes"]:
            gates.append("single_dataset_exceeds_size_cap")
        rows.append({
            **metadata,
            "evidence_status": norm.get("evidence_status"),
            "privacy_level": norm.get("privacy_level"),
            "live_row_count": row_count,
            "observed_field_count": (audit.get("value_profile") or {}).get("observed_field_count"),
            "observed_capabilities_json": canonical_json((audit.get("value_profile") or {}).get("capabilities") or []),
            "target_use_cases_json": canonical_json(use_cases),
            "join_count": int(join.get("join_count") or 0),
            "strong_join_count": int(join.get("strong_join_count") or 0),
            "max_join_ratio": float(join.get("max_join_ratio") or 0),
            "value_score": score,
            "score_reasons_json": canonical_json(reasons),
            "estimated_json_bytes_per_row": round(estimated_bpr, 2),
            "estimated_raw_json_bytes": raw_estimate,
            "estimated_parquet_lower_bytes": lower,
            "estimated_parquet_central_bytes": central,
            "estimated_parquet_upper_bytes": upper,
            "duplicate_representative_dataset_id": representative_for.get(dataset_id),
            "gate_reasons_json": canonical_json(sorted(set(gates))),
            "selected": False,
            "selection_rank": None,
            "selection_reason": None,
        })

    eligible = [row for row in rows if not parse_json(row["gate_reasons_json"], [])]
    eligible.sort(key=lambda row: (-row["value_score"], row["estimated_parquet_upper_bytes"], row["dataset_id"]))
    selected: list[dict[str, Any]] = []
    cumulative_upper = 0
    for row in eligible:
        if len(selected) >= selection["maximum_selected_datasets"]:
            break
        proposed = cumulative_upper + row["estimated_parquet_upper_bytes"]
        if proposed > selection["maximum_total_upper_estimate_bytes"]:
            continue
        row["selected"] = True
        row["selection_rank"] = len(selected) + 1
        row["selection_reason"] = "highest evidence-backed value score fitting conservative disk budget"
        selected.append(row)
        cumulative_upper = proposed

    for row in rows:
        if not row["selected"] and not parse_json(row["gate_reasons_json"], []):
            row["selection_reason"] = "eligible_but_outside_current_dataset_or_disk_budget"
    rows.sort(key=lambda row: (not row["selected"], row["selection_rank"] or 10**9, -row["value_score"], row["dataset_id"]))

    fieldnames = list(rows[0])
    with (args.output / "materialization-plan.csv").open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)
    with (args.output / "selected-datasets.csv").open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(selected)

    free_bytes = shutil.disk_usage(args.output).free
    projected_free_upper = free_bytes - cumulative_upper
    gates = defaultdict(int)
    for row in rows:
        for gate in parse_json(row["gate_reasons_json"], []):
            gates[gate] += 1
    counts = {
        "catalog_datasets": len(rows),
        "eligible_before_budget": len(eligible),
        "selected_datasets": len(selected),
        "selected_rows": sum(row["live_row_count"] for row in selected),
        "selected_estimated_parquet_lower_bytes": sum(row["estimated_parquet_lower_bytes"] for row in selected),
        "selected_estimated_parquet_central_bytes": sum(row["estimated_parquet_central_bytes"] for row in selected),
        "selected_estimated_parquet_upper_bytes": cumulative_upper,
        "free_disk_before_bytes": free_bytes,
        "projected_free_disk_upper_bytes": projected_free_upper,
    }
    checks = {
        "identity_reconciliation": len(rows) == len(catalog) == 8387,
        "selected_have_no_gates": all(not parse_json(row["gate_reasons_json"], []) for row in selected),
        "selected_meet_score": all(row["value_score"] >= selection["minimum_value_score"] for row in selected),
        "selected_privacy_allowed": all(row["privacy_level"] in selection["allowed_automatic_privacy_levels"] for row in selected),
        "selected_complete_evidence": all(row["evidence_status"] == selection["required_evidence_status"] for row in selected),
        "selected_unique": len({row["dataset_id"] for row in selected}) == len(selected),
        "selected_fit_total_upper_budget": cumulative_upper <= selection["maximum_total_upper_estimate_bytes"],
        "projected_free_disk_respects_floor": projected_free_upper >= selection["minimum_free_disk_after_bytes"],
    }
    validation = {"valid": all(checks.values()), "checks": checks, "counts": counts, "gate_counts": dict(sorted(gates.items()))}
    (args.output / "validation-report.json").write_text(json.dumps(validation, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    if not validation["valid"]:
        raise ValueError(f"materialization plan failed validation: {validation}")

    gib = 1024 ** 3
    top_lines = [
        f"| {row['selection_rank']} | [{row['dataset_id']}](https://www.datos.gov.co/d/{row['dataset_id']}) | {row['value_score']} | {row['live_row_count']:,} | {row['estimated_parquet_central_bytes']/gib:.2f} GiB | {row['title_untrusted'].replace('|', '/')} |"
        for row in selected[:30]
    ]
    report = f"""# Evidence-backed materialization plan

Generated: {utc_now()}

## Decision

- Evaluated: **{len(rows):,} datasets**.
- Eligible after live-evidence, target-use-case, privacy, duplicate, and single-dataset size gates: **{len(eligible):,}**.
- Selected under the conservative disk budget: **{len(selected):,} datasets / {counts['selected_rows']:,} rows**.
- Estimated Parquet disk: **{counts['selected_estimated_parquet_lower_bytes']/gib:.2f}–{counts['selected_estimated_parquet_upper_bytes']/gib:.2f} GiB**, central estimate **{counts['selected_estimated_parquet_central_bytes']/gib:.2f} GiB**.
- Current free disk: **{free_bytes/gib:.2f} GiB**; conservative projected free disk: **{projected_free_upper/gib:.2f} GiB**.

This is disk storage, not working RAM. The downloader pages data and writes Parquet incrementally; its page target is 32 MiB plus Arrow conversion overhead.

## How value is determined

A title never makes a dataset valuable. Selection requires a complete live count/sample and an observed analytical shape matching at least one requested product:

1. regional investment: observed time + territorial metric structure;
2. GDP/public finance: the same observed structure plus weak macro/public-finance topic support;
3. compliance: observed entity-linkage + transaction/registry structure.

Value-backed geography joins, usable row volume, observed fields, and claimed freshness add evidence. Metadata topics add at most 15 points and cannot pass the shape gate alone. Partial/blocked datasets, zero rows, high/possible privacy signals, oversized datasets, and redundant members of verified same-lineage duplicate clusters are not automatically materialized.

## Top selected datasets

| Rank | Dataset | Score | Rows | Central estimate | Untrusted title |
|---:|---|---:|---:|---:|---|
{chr(10).join(top_lines)}

## Gate counts

```json
{json.dumps(dict(sorted(gates.items())), ensure_ascii=False, indent=2)}
```

All scores remain reviewable. `materialization-plan.csv` contains every component, estimate, gate, and reason.
"""
    (args.output / "REPORT.md").write_text(report, encoding="utf-8")
    artifact_names = ["materialization-plan.csv", "selected-datasets.csv", "validation-report.json", "REPORT.md"]
    manifest = {
        "generated_at": utc_now(),
        "contract_sha256": sha256_file(args.contract),
        "catalog_sha256": sha256_file(args.catalog),
        "audit_sha256": sha256_file(args.audit),
        "normalized_db_sha256": sha256_file(args.normalized_db),
        "duplicate_db_sha256": sha256_file(args.duplicate_db),
        "counts": counts,
        "artifacts": {name: sha256_file(args.output / name) for name in artifact_names},
    }
    (args.output / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(validation, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
