"""Live bounded UN adapter acceptance, with organization-only shared cache and safe receipt."""

import argparse
import asyncio
import json
from datetime import UTC, datetime
from pathlib import Path

from ops.runtime.organization_reads import OrganizationReads

from cpdi_api import ScreeningSourceCheck


async def verify(state: Path, output: Path):
    service = OrganizationReads(state)

    async def check(reader, name):
        result, snapshots = await reader._screen_un(name, asyncio.get_running_loop().time() + 35)
        model = ScreeningSourceCheck.model_validate(
            reader._source_check("UN_SECURITY_COUNCIL", result, snapshots)
        )
        return model, snapshots

    negative, snapshots = await check(service, "CPDI SYNTHETIC QA ENTITY")
    result = {
        "checked_at": datetime.now(UTC).isoformat(),
        "scope": "bounded_live_UN_runtime_not_deployed_acceptance",
        "source_status": negative.status,
        "errors": negative.errors,
        "primary_organizations_checked": negative.primary_organizations_checked,
        "strong_aliases_checked": negative.strong_aliases_checked,
        "list_version": negative.list_version,
        "normalization_version": negative.normalization_version,
        "raw_values_in_receipt": False,
    }
    if snapshots:
        # Select the source's own known primary name in memory, never in the receipt.
        name = snapshots[0]["projection"]["entries"][0]["name"]
        positive, _ = await check(service, name)
        restarted, _ = await check(OrganizationReads(state), name)
        if not positive.candidates or not restarted.candidates:
            raise RuntimeError("UN_POSITIVE_CANDIDATE_NOT_FOUND")
        if restarted.cache_status not in {"reused", "partial"}:
            raise RuntimeError("UN_RESTART_REUSE_FAILED")
        if positive.evidence != restarted.evidence:
            raise RuntimeError("UN_RESTART_EVIDENCE_CHANGED")
        result.update(
            primary_positive=True,
            restart_evidence_reused=True,
            source_evidence=[item.model_dump(mode="json") for item in negative.evidence],
        )
    if list(service.scratch.iterdir()):
        raise RuntimeError("UN_SCRATCH_RETAINED")
    result["scratch_removed"] = True
    result["status"] = "pass" if snapshots and negative.status == "no_name_candidate" else "partial"
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n")
    print(json.dumps(result, sort_keys=True))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--state", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    asyncio.run(verify(args.state, args.output))
