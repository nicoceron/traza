"""Bounded live verification using the real P22/P07 service, never raw-row export.

State is local and explicitly selected. Retained aggregate evidence stays under
that directory; the output receipt contains only counts, hashes and safe errors.
This is source-service acceptance, not proof of a deployed API or browser.
"""

from __future__ import annotations

import argparse
import asyncio
import json
from datetime import UTC, datetime
from pathlib import Path

from ops.runtime.decision_reads import DecisionReads

from cpdi_api import DecisionResult
from cpdi_contracts import ContractViolation, GeographyProfile
from cpdi_geography import DaneMarketProfileProvider, DivipolaReferenceLoader
from cpdi_metrics import align_decision_context
from cpdi_source_socrata import DECISION_RECIPES


def pinned_dane_profile(department: str, backbone: Path) -> GeographyProfile:
    reference = DivipolaReferenceLoader().load_json(
        Path(__file__).resolve().parent / "data/geography/divipola-observed-2024-12-30.json"
    )
    geography = next(
        item for item in reference.units if item.level == "department" and item.code == department
    )
    provider = DaneMarketProfileProvider(backbone)
    return GeographyProfile(
        geography=geography,
        as_of=None,
        metrics=list(provider(geography, None)),
        source_revision_ids=list(provider.source_revision_ids),
        boundary_version=None,
        caveats=["Pinned release backbone; not a fresh download of every DANE source."],
    )


async def verify(
    root: Path, recipes: list[str], department: str, year: int, backbone: Path | None = None
) -> dict:
    service = DecisionReads(root)
    context = (
        align_decision_context(
            pinned_dane_profile(department, backbone).model_dump(mode="json"), department, year
        )
        if backbone
        else None
    )
    outcomes = []
    for recipe in recipes:
        try:
            first_data = await service.read(recipe, department, year)
            second_data = await service.read(recipe, department, year)
            if context is not None:
                first_data = {**first_data, "territory_context": context}
                second_data = {**second_data, "territory_context": context}
            first = DecisionResult.model_validate(first_data)
            second = DecisionResult.model_validate(second_data)
            if second.cache_status != "reused" or first.run_id != second.run_id:
                raise RuntimeError("DECISION_REUSE_NOT_PROVEN")
            if first.evidence != second.evidence or list(service.scratch.iterdir()):
                raise RuntimeError("DECISION_EVIDENCE_OR_CLEANUP_FAILED")
            result = {
                "recipe_id": recipe,
                "status": "pass",
                "run_id": first.run_id,
                "groups": len(first.rows),
                "source_bytes": sum(e.size_bytes for e in first.evidence),
                "body_hashes": [e.body_sha256 for e in first.evidence],
                "periods": [e.year for e in first.evidence],
                "initial_cache_status": first.cache_status,
                "repeat_cache_status": second.cache_status,
                "empty_periods": first.empty_periods,
                "scratch_entries": 0,
                "dane_context": {
                    "status": context["status"],
                    "missing_periods": context["missing_periods"],
                    "projection_hashes": [m["result_hash"] for m in context["metrics"]],
                    "source_result_hashes": [m["source_result_hash"] for m in context["metrics"]],
                }
                if context is not None
                else None,
            }
        except Exception as error:
            result = {
                "recipe_id": recipe,
                "status": "failed",
                "safe_code": error.to_error_detail().code
                if isinstance(error, ContractViolation)
                else type(error).__name__,
                "scratch_entries": len(list(service.scratch.iterdir())),
            }
        outcomes.append(result)
        print(json.dumps(result), flush=True)
    return {
        "checked_at": datetime.now(UTC).isoformat(),
        "scope": "live_source_service_not_deployment_acceptance",
        "department": department,
        "year": year,
        "outcomes": outcomes,
        "status": "pass" if all(r["status"] == "pass" for r in outcomes) else "partial",
        "retained_bytes": sum(p.stat().st_size for p in root.rglob("*") if p.is_file()),
        "raw_rows_exported": False,
        "all_catalog_sources_activated": False,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--state-dir", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--department", default="05")
    parser.add_argument("--year", type=int, default=2024)
    parser.add_argument("--recipe", action="append", choices=sorted(DECISION_RECIPES))
    parser.add_argument("--dane-backbone", type=Path, help="Optional existing pinned DANE profile")
    args = parser.parse_args()
    result = asyncio.run(
        verify(
            args.state_dir,
            args.recipe or sorted(DECISION_RECIPES),
            args.department,
            args.year,
            args.dane_backbone,
        )
    )
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n")
    return 0 if result["status"] == "pass" else 1


if __name__ == "__main__":
    raise SystemExit(main())
