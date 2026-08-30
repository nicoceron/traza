from __future__ import annotations

import argparse
import csv
import gzip
import json
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Iterable


USE_CASE_RULES = {
    "regional_investment_demand": {
        "topics": {"agriculture_food", "commerce_industry", "labor_income", "transport_mobility", "land_housing"},
        "capabilities": {"territorial_metric_analysis", "time_series_analysis"},
    },
    "regional_gdp_and_public_finance": {
        "topics": {"macroeconomy_public_finance"},
        "capabilities": {"territorial_metric_analysis", "time_series_analysis"},
    },
    "procurement_and_company_compliance": {
        "topics": {"procurement_public_entities", "commerce_industry"},
        "capabilities": {"entity_linkage_candidate", "transaction_or_registry_analysis"},
    },
    "territorial_service_gap_analysis": {
        "topics": {"health", "education", "social_programs"},
        "capabilities": {"territorial_analysis", "territorial_metric_analysis"},
    },
    "environmental_and_infrastructure_risk": {
        "topics": {"environment", "transport_mobility"},
        "capabilities": {"territorial_analysis", "time_series_analysis"},
    },
}


def iter_jsonl(path: Path) -> Iterable[dict[str, Any]]:
    opener = gzip.open if path.suffix == ".gz" else open
    with opener(path, "rt", encoding="utf-8") as handle:
        for line in handle:
            if line.strip():
                yield json.loads(line)


def catalog_claims(path: Path) -> dict[str, dict[str, str]]:
    claims = {}
    for record in iter_jsonl(path):
        resource = ((record.get("catalog") or {}).get("resource") or {})
        claims[record["dataset_id"]] = {
            "source_claimed_title": str(resource.get("name") or ""),
            "source_claimed_publisher": str(resource.get("attribution") or ""),
            "source_claimed_updated_at": str(resource.get("data_updated_at") or resource.get("updatedAt") or ""),
            "source_claimed_download_count": str(resource.get("download_count") or ""),
        }
    return claims


def suggested_use_cases(topics: set[str], capabilities: set[str]) -> list[str]:
    matches = []
    for use_case, rule in USE_CASE_RULES.items():
        if topics & rule["topics"] and capabilities & rule["capabilities"]:
            matches.append(use_case)
    return matches


def clean_markdown(value: str, limit: int = 100) -> str:
    return " ".join(value.replace("|", "/").replace("\n", " ").split())[:limit]


def summarize(audit_path: Path, catalog_path: Path, output: Path) -> dict[str, Any]:
    output.mkdir(parents=True, exist_ok=True)
    claims = catalog_claims(catalog_path)
    rows = []
    status_counts: Counter[str] = Counter()
    tier_counts: Counter[str] = Counter()
    capability_counts: Counter[str] = Counter()
    topic_counts: Counter[str] = Counter()
    use_case_counts: Counter[str] = Counter()
    error_stage_counts: Counter[str] = Counter()
    score_buckets: Counter[str] = Counter()
    total_reported_rows = 0
    pii_candidates = 0
    errors = []
    for audit in iter_jsonl(audit_path):
        dataset_id = audit["dataset_id"]
        profile = audit.get("value_profile") or {}
        assessment = audit.get("utility_assessment") or {}
        topics = {item["topic"] for item in ((audit.get("source_claims") or {}).get("metadata_topics") or [])}
        capabilities = set(profile.get("capabilities") or [])
        use_cases = suggested_use_cases(topics, capabilities)
        row_count = audit.get("row_count")
        score = assessment.get("score")
        status = audit.get("status", "error")
        tier = assessment.get("tier") or "unscored"
        status_counts[status] += 1
        tier_counts[tier] += 1
        capability_counts.update(capabilities)
        topic_counts.update(topics)
        use_case_counts.update(use_cases)
        if isinstance(row_count, int):
            total_reported_rows += row_count
        if profile.get("pii_risk_counts"):
            pii_candidates += 1
        if isinstance(score, int):
            score_buckets[f"{(score // 10) * 10:02d}-{min(100, (score // 10) * 10 + 9):02d}"] += 1
        if status != "ok":
            for stage in ("count_request", "sample_request"):
                receipt = audit.get(stage) or {}
                if not receipt.get("ok"):
                    error_stage_counts[stage] += 1
                    errors.append(
                        {
                            "dataset_id": dataset_id,
                            "stage": stage,
                            "dataset_status": status,
                            "attempts": receipt.get("attempts") or [],
                        }
                    )
        claim = claims.get(dataset_id, {})
        rows.append(
            {
                "dataset_id": dataset_id,
                "source_claimed_title": claim.get("source_claimed_title", ""),
                "source_claimed_publisher": claim.get("source_claimed_publisher", ""),
                "source_claimed_updated_at": claim.get("source_claimed_updated_at", ""),
                "source_claimed_download_count": claim.get("source_claimed_download_count", ""),
                "status": status,
                "row_count": row_count if row_count is not None else "",
                "sample_row_count": profile.get("sample_row_count", ""),
                "observed_field_count": profile.get("observed_field_count", ""),
                "utility_score": score if score is not None else "",
                "utility_tier": tier,
                "value_evidenced_capabilities": ";".join(sorted(capabilities)),
                "untrusted_topic_claims": ";".join(sorted(topics)),
                "suggested_use_cases_review_only": ";".join(use_cases),
                "pii_risk_candidates": json.dumps(profile.get("pii_risk_counts") or {}, sort_keys=True),
                "source_url": f"https://www.datos.gov.co/d/{dataset_id}",
            }
        )

    rows.sort(key=lambda row: (-int(row["utility_score"] or -1), -int(row["row_count"] or -1), row["dataset_id"]))
    fieldnames = list(rows[0]) if rows else []
    with (output / "dataset-review-register.csv").open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)
    promoted = [row for row in rows if row["utility_tier"] == "promote_for_materialization_review"]
    with (output / "promotion-candidates.csv").open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(promoted)
    with (output / "errors.jsonl").open("w", encoding="utf-8") as handle:
        for error in errors:
            handle.write(json.dumps(error, ensure_ascii=False, sort_keys=True) + "\n")

    summary = {
        "datasets": len(rows),
        "status_counts": dict(sorted(status_counts.items())),
        "utility_tier_counts": dict(sorted(tier_counts.items())),
        "score_buckets": dict(sorted(score_buckets.items())),
        "value_evidenced_capability_counts": dict(capability_counts.most_common()),
        "untrusted_topic_claim_counts": dict(topic_counts.most_common()),
        "suggested_use_case_counts_review_only": dict(use_case_counts.most_common()),
        "reported_rows_across_successful_counts": total_reported_rows,
        "datasets_with_pii_risk_candidates": pii_candidates,
        "error_stage_counts": dict(sorted(error_stage_counts.items())),
        "promotion_candidates": len(promoted),
    }
    (output / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    lines = [
        "# Socrata dataset value-audit report",
        "",
        "## Verdict",
        "",
        f"Audited **{len(rows):,}** datasets. This report does not label the collection as good or bad. It ranks analytical evidence density from a live count and a deterministic 100-row value profile per dataset.",
        "",
        "Dataset titles, publishers, update dates, declared fields, and topic labels are source claims. They are included for human navigation but are not treated as verified semantics. Raw sampled values are not retained.",
        "",
        "## Coverage and errors",
        "",
        f"- Status: `{json.dumps(summary['status_counts'], sort_keys=True)}`",
        f"- Reported rows across successful live counts: **{total_reported_rows:,}**",
        f"- Promotion-review candidates: **{len(promoted):,}**",
        f"- Datasets with potential personal-data signals: **{pii_candidates:,}**",
        f"- Failed request stages retained: `{json.dumps(summary['error_stage_counts'], sort_keys=True)}`",
        "",
        "## Evidence-backed analytical shapes",
        "",
    ]
    for capability, count in capability_counts.most_common():
        lines.append(f"- `{capability}`: {count:,}")
    lines.extend(["", "## Suggested use-case review queues", ""])
    for use_case, count in use_case_counts.most_common():
        lines.append(f"- `{use_case}`: {count:,}")
    lines.extend(
        [
            "",
            "These use-case queues combine value-backed analytical shape with untrusted topic claims. They are discovery queues, not approved data products.",
            "",
            "## Highest evidence-density candidates",
            "",
            "| Rank | Dataset | Source-claimed title | Rows | Score | Value-backed capabilities | Untrusted topics |",
            "|---:|---|---|---:|---:|---|---|",
        ]
    )
    for index, row in enumerate(promoted[:50], 1):
        lines.append(
            f"| {index} | [{row['dataset_id']}]({row['source_url']}) | {clean_markdown(row['source_claimed_title'])} | {int(row['row_count'] or 0):,} | {row['utility_score']} | {clean_markdown(row['value_evidenced_capabilities'], 140)} | {clean_markdown(row['untrusted_topic_claims'], 140)} |"
        )
    lines.extend(
        [
            "",
            "## Files",
            "",
            "- `dataset-review-register.csv`: all datasets, one row each.",
            "- `promotion-candidates.csv`: high evidence-density materialization queue.",
            "- `errors.jsonl`: every failed stage and retry attempt.",
            "- `summary.json`: machine-readable aggregate receipt.",
            "",
            "## Boundary",
            "",
            "This audit went inside every dataset through a larger sample, but it did not download every row. A complete row-level copy is the next action only for reviewed promotion candidates; doing it indiscriminately would create unnecessary cost, licensing, retention, and personal-data risk.",
        ]
    )
    (output / "AUDIT_REPORT.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return summary


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--audit", type=Path, required=True)
    parser.add_argument("--catalog", type=Path, default=Path("datos-gov-co-datasets.jsonl.gz"))
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(summarize(args.audit, args.catalog, args.output), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
