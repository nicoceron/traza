"""Period-aligned public context, without geography or universe inference."""

from __future__ import annotations

from typing import Any

from cpdi_contracts import ContractViolation, HashRef, canonical_json_hash

CONTEXT_METRICS = {
    "profile-dane-department-gdp-v2",
    "profile-dane-department-population-v2",
    "profile-dane-department-poverty-v1",
}


def align_decision_context(profile: dict[str, Any], department: str, year: int):
    geo = profile.get("geography", {})
    if (
        geo.get("scheme") != "DIVIPOLA"
        or geo.get("level") != "department"
        or geo.get("code") != department
        or not geo.get("geography_version_id")
    ):
        raise ContractViolation(
            "Territory identity does not match.", code="DECISION_CONTEXT_MISMATCH"
        )
    metrics = []
    seen_metrics = set()
    for metric in profile.get("metrics", []):
        metric_id = metric["metric_version_id"]
        if metric_id not in CONTEXT_METRICS:
            continue
        if metric_id in seen_metrics:
            raise ContractViolation("Duplicate context metric.", code="DECISION_CONTEXT_DUPLICATE")
        seen_metrics.add(metric_id)
        rows = [r for r in metric["rows"] if str(r.get("period")) in {str(year - 1), str(year)}]
        if len({str(r["period"]) for r in rows}) != len(rows):
            raise ContractViolation("Duplicate context period.", code="DECISION_CONTEXT_DUPLICATE")
        if rows:
            if not metric.get("result_hash") or not metric.get("query_execution_id"):
                raise ContractViolation(
                    "Context evidence is missing.", code="DECISION_CONTEXT_EVIDENCE_MISSING"
                )
            # A filtered two-year projection must not retain the full-series
            # result hash as if it described these different rows.
            digest = canonical_json_hash(
                {
                    "projection_version": "decision-context/1",
                    "source_result_hash": metric["result_hash"],
                    "source_query_execution_id": metric["query_execution_id"],
                    "metric_version_id": metric_id,
                    "geography_version_id": geo["geography_version_id"],
                    "department": department,
                    "periods": [year - 1, year],
                    "rows": rows,
                }
            )
            metrics.append(
                {
                    **metric,
                    "rows": rows,
                    "source_result_hash": metric["result_hash"],
                    "source_query_execution_id": metric["query_execution_id"],
                    "result_hash": HashRef(hex_digest=digest).model_dump(mode="json"),
                    "query_execution_id": f"decision-context-{digest[:32]}",
                }
            )
    missing_metrics = sorted(CONTEXT_METRICS - {m["metric_version_id"] for m in metrics})
    missing_periods = {
        metric_id: [
            period
            for period in (year - 1, year)
            if not any(
                str(row["period"]) == str(period)
                for metric in metrics
                if metric["metric_version_id"] == metric_id
                for row in metric["rows"]
            )
        ]
        for metric_id in sorted(CONTEXT_METRICS)
    }
    return {
        "status": "no_matching_periods"
        if not metrics
        else "partial_context"
        if any(missing_periods.values())
        else "aligned_context",
        "join_basis": "explicit_department_code_and_reference_year",
        "geography": geo,
        "metrics": metrics,
        "missing_metrics": missing_metrics,
        "missing_periods": missing_periods,
        "source_revision_ids": profile.get("source_revision_ids", []),
        "caveats": [
            *profile.get("caveats", []),
            "Context, not a causal join or a demand score. Source universes remain separate.",
            "Procurement refers to buyer location; RNT years are registration cohorts.",
        ],
    }
