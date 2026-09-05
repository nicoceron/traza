"""Export validated cached public aggregates for isolated browser QA.

This refuses network access and expired cache entries. The exported wire data is
an ignored test input, never installed as production data or an offline fallback.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
from pathlib import Path

from ops.runtime.decision_reads import DecisionReads

from cpdi_api import DecisionCatalog, DecisionResult
from cpdi_metrics import align_decision_context

from .verify_decision_gap_reads import pinned_dane_profile


async def no_network(*args):
    raise RuntimeError("BROWSER_REPLAY_MUST_NOT_FETCH_NETWORK")


async def export(state: Path) -> dict:
    service = DecisionReads(state, fetcher=no_network)
    catalog = DecisionCatalog.model_validate(service.catalog()).model_dump(mode="json")
    results = []
    for code, recipes in (
        ("05", ["procurement-methods", "procurement-sectors", "crop-supply", "tourism-register"]),
        ("08", ["procurement-methods", "procurement-sectors"]),
    ):
        backbone = (
            Path(__file__).resolve().parent / "data/dane-decision-backbone-2026-09-04.json.gz"
        )
        profile = pinned_dane_profile(code, backbone)
        context = align_decision_context(profile.model_dump(mode="json"), code, 2024)
        for recipe in recipes:
            result = await service.read(recipe, code, 2024)
            if result["cache_status"] != "reused":
                raise RuntimeError("BROWSER_REPLAY_REQUIRES_VALID_CACHE")
            result = DecisionResult.model_validate({**result, "territory_context": context})
            results.append(result.model_dump(mode="json", exclude_unset=True))
    if list(service.scratch.iterdir()):
        raise RuntimeError("BROWSER_REPLAY_SCRATCH_NOT_EMPTY")
    return {
        "scope": "controlled_browser_replay_not_live_http",
        "catalog": catalog,
        "results": results,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--state-dir", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    result = asyncio.run(export(args.state_dir))
    body = json.dumps(result, sort_keys=True).encode()
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_bytes(body)
    print(
        json.dumps(
            {
                "scope": result["scope"],
                "results": len(result["results"]),
                "sha256": hashlib.sha256(body).hexdigest(),
            }
        )
    )


if __name__ == "__main__":
    main()
