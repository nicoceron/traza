"""Period-aligned public context, without geography or universe inference."""

from __future__ import annotations

from typing import Any

from cpdi_contracts import ContractViolation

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
            metrics.append({**metric, "rows": rows})
    return {
        "status": "aligned_context" if metrics else "no_matching_periods",
        "join_basis": "explicit_department_code_and_reference_year",
        "geography": geo,
        "metrics": metrics,
        "missing_metrics": sorted(CONTEXT_METRICS - {m["metric_version_id"] for m in metrics}),
        "caveats": [
            *profile.get("caveats", []),
            "Context, not a causal join or a demand score. Source universes remain separate.",
            "Procurement refers to buyer location; RNT years are registration cohorts.",
        ],
    }
