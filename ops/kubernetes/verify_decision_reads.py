#!/usr/bin/env python3
"""Verify the live pilot's bounded aggregate reads without exporting raw values."""

from __future__ import annotations

import argparse
import json
import subprocess
import urllib.parse
import urllib.request
from datetime import UTC, datetime
from pathlib import Path

from cpdi_api import DecisionCatalog, DecisionResult
from cpdi_source_socrata import DECISION_RECIPES


def require(condition: bool, code: str) -> None:
    if not condition:
        raise RuntimeError(code)


def get(path: str, **query: str) -> dict:
    url = "http://127.0.0.1:8080/api/cpdi-public?" + urllib.parse.urlencode({"path": path, **query})
    with urllib.request.urlopen(url, timeout=55) as response:
        return json.load(response)


def verify(release_id: str) -> dict:
    health = get("/health/ready")
    require(health["release_id"] == release_id, "RELEASE_MISMATCH")
    catalog = get("/v1/decisions")
    DecisionCatalog.model_validate(catalog)
    expected = set(DECISION_RECIPES)
    require({r["recipe_id"] for r in catalog["recipes"]} == expected, "RECIPES_MISMATCH")
    require(len(catalog["departments"]) == 33, "DEPARTMENTS_MISMATCH")
    recipes = {}
    for recipe_id in sorted(expected):
        first = get(f"/v1/decisions/{recipe_id}", department="05", year="2024")
        second = get(f"/v1/decisions/{recipe_id}", department="05", year="2024")
        DecisionResult.model_validate(first)
        DecisionResult.model_validate(second)
        require(second["cache_status"] == "reused", "REUSE_FAILED")
        require(first["run_id"] == second["run_id"], "RUN_MISMATCH")
        require(first["evidence"] == second["evidence"], "EVIDENCE_CHANGED")
        require(len(first["evidence"]) == 2, "EVIDENCE_COUNT_MISMATCH")
        require({e["year"] for e in first["evidence"]} == {2023, 2024}, "PERIODS_MISMATCH")
        require(all(e["group_count"] <= 1000 for e in first["evidence"]), "GROUP_CAP_EXCEEDED")
        require(all(e["dataset_id"] for e in first["evidence"]), "SOURCE_ID_MISSING")
        context = first["territory_context"]
        require(context["status"] == "aligned_context", "CONTEXT_COVERAGE_MISMATCH")
        require(context["geography"]["code"] == "05", "GEOGRAPHY_MISMATCH")
        require(not context["missing_metrics"], "CONTEXT_METRICS_MISSING")
        require(len(context["metrics"]) == 3, "CONTEXT_METRIC_COUNT_MISMATCH")
        require(
            context["missing_periods"]
            == {
                "profile-dane-department-gdp-v2": [],
                "profile-dane-department-population-v2": [],
                "profile-dane-department-poverty-v1": [],
            },
            "CONTEXT_COVERAGE_MISMATCH",
        )
        require(
            all(m["result_hash"] != m["source_result_hash"] for m in context["metrics"]),
            "CONTEXT_PROJECTION_HASH_MISMATCH",
        )
        require(
            all(
                str(row["period"]) in {"2023", "2024"}
                for metric in context["metrics"]
                for row in metric["rows"]
            ),
            "CONTEXT_PERIODS_MISMATCH",
        )
        recipes[recipe_id] = {
            "status": "pass",
            "run_id": first["run_id"],
            "initial_cache_status": first["cache_status"],
            "repeat_cache_status": second["cache_status"],
            "source_groups": sum(e["group_count"] for e in first["evidence"]),
            "source_receipts": len(first["evidence"]),
            "same_evidence_on_reuse": True,
            "aligned_dane_metric_groups": len(context["metrics"]),
            "dane_context_status": context["status"],
            "dane_missing_periods": context["missing_periods"],
        }
    # Inspect only this service's directories and public aggregate attempt ledger.
    program = """
import json, sqlite3
from pathlib import Path
r = Path('/srv/cpdi/state/decisions')
scratch = list((r/'scratch').iterdir())
if scratch: raise RuntimeError('SCRATCH_NOT_EMPTY')
with sqlite3.connect(f'file:{r}/cache.sqlite?mode=ro', uri=True) as db:
    attempts = dict(db.execute('SELECT status,count(*) FROM attempts GROUP BY status'))
    cache_keys = db.execute('SELECT count(*) FROM cache').fetchone()[0]
print(json.dumps({'scratch_entries': len(scratch), 'attempt_statuses': attempts,
 'cache_keys': cache_keys,
 'retained_bytes': sum(p.stat().st_size for p in r.rglob('*') if p.is_file())}))
"""
    result = subprocess.run(
        [  # noqa: S607 - fixed operator CLI resolved from PATH, no shell
            "kubectl",
            "exec",
            "-i",
            "-n",
            "cpdi",
            "deployment/cpdi-api",
            "-c",
            "api",
            "--",
            "python",
            "-",
        ],
        input=program,
        text=True,
        capture_output=True,
        check=True,
        timeout=30,
    )
    storage = json.loads(result.stdout)
    require(storage["retained_bytes"] < 512 * 1024 * 1024, "STORAGE_BUDGET_EXCEEDED")
    return {
        "checked_at": datetime.now(UTC).isoformat(),
        "release_id": release_id,
        "status": "pass",
        "health": health,
        "department": "05",
        "periods": [2023, 2024],
        "recipes": recipes,
        "storage": storage,
        "raw_personal_or_company_values_exported": False,
        "all_catalog_datasets_activated": False,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--release-id", required=True)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    result = verify(args.release_id)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n")
    print(
        json.dumps(
            {"status": "pass", "output": str(args.output), "recipes": len(result["recipes"])}
        )
    )


if __name__ == "__main__":
    main()
