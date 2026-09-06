"""Bounded live service acceptance; only counts, hashes and limits in receipt."""

import argparse
import asyncio
import json
from pathlib import Path

from ops.runtime.organization_reads import ALT_URL, OFAC_VERSION, SDN_URL, OrganizationReads

from cpdi_api import OrganizationLookup, OrganizationScreening
from cpdi_source_web import normalize_aliases, normalize_sdn


def require(condition):
    if not condition:
        raise ValueError("ORGANIZATION_LIVE_ACCEPTANCE_FAILED")


async def verify(state: Path, output: Path):
    service = OrganizationReads(state)
    lookup = OrganizationLookup.model_validate(await service.lookup("name", "DISTRACOM"))
    require(len(lookup.observations) > 0 and not lookup.truncated)
    exact = OrganizationLookup.model_validate(
        await service.lookup("nit", lookup.observations[0].nit)
    )
    require(all(r.nit == lookup.observations[0].nit for r in exact.observations))
    empty = OrganizationLookup.model_validate(await service.lookup("name", "BUK"))
    sdn = await service._snapshot(SDN_URL, [], normalize_sdn, version=OFAC_VERSION, ttl=3600)
    aliases = await service._snapshot(
        ALT_URL,
        [],
        lambda body: normalize_aliases(
            body, {r["listing_id"] for r in sdn["projection"]["entries"]}
        ),
        version=f"{OFAC_VERSION}:{sdn['evidence']['projection_sha256']}",
        ttl=3600,
    )
    positive = OrganizationScreening.model_validate(
        await service.screening(sdn["projection"]["entries"][0]["name"])
    )
    alias_positive = OrganizationScreening.model_validate(
        await service.screening(aliases["projection"]["aliases"][0]["name"])
    )
    scoped = OrganizationScreening.model_validate(await service.screening("DISTRACOM"))
    require(positive.status == alias_positive.status == "candidates_require_review")
    require(any(c.method == "normalized_strong_alias" for c in alias_positive.candidates))
    require(scoped.aliases_complete and not scoped.clearance and not scoped.auto_merge)
    restarted = OrganizationReads(state)
    reused = OrganizationLookup.model_validate(await restarted.lookup("name", "DISTRACOM"))
    require(reused.cache_status == "reused" and reused.evidence == lookup.evidence)
    require(not list(service.scratch.iterdir()))
    result = {
        "version": "organization-source-service-acceptance/1",
        "scope": "live_public_source_service_not_deployed_customer_acceptance",
        "company_name_observations": len(lookup.observations),
        "company_exact_nit_observations": len(exact.observations),
        "buk_source_rows": empty.source_rows,
        "empty_lookup_is_not_nonexistence": True,
        "primary_organizations_checked": scoped.primary_organizations_checked,
        "strong_aliases_checked": scoped.strong_aliases_checked,
        "positive_primary_candidate": True,
        "positive_strong_alias_candidate": True,
        "scoped_name_result": scoped.status,
        "clearance": False,
        "identity_confirmed": False,
        "restart_cache_reuse": True,
        "scratch_removed": True,
        "source_evidence": [
            lookup.evidence.model_dump(mode="json"),
            *[r.model_dump(mode="json") for r in scoped.evidence],
        ],
        "not_checked": scoped.not_checked,
        "raw_values_in_receipt": False,
    }
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(result, indent=2) + "\n")
    print(
        json.dumps({k: v for k, v in result.items() if k not in {"source_evidence", "not_checked"}})
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--state", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    asyncio.run(verify(args.state, args.output))
