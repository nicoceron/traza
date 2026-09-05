"""Bounded live value-presence profiles for newly unmatched catalog IDs only.

Non-null counts do not certify semantic meaning. No raw values or personal data
are requested. The output remains review-required, with exact failure receipts.
"""

import argparse
import asyncio
import gzip
import hashlib
import json
import re
import tempfile
from datetime import UTC, datetime
from pathlib import Path

from cpdi_contracts import FetchRequest, HostPolicy, RunContext
from cpdi_ingest import HostPolicyRegistry, ManagedHttpClient


class Clock:
    def now_utc(self):
        return datetime.now(UTC)


async def run(alignment: Path, registry: Path, output: Path):
    requested = set(json.loads(alignment.read_text())["missing_prior_profiles"])
    if len(requested) > 20:
        raise ValueError("GAP_BATCH_BOUND_EXCEEDED")
    schemas = {}
    with gzip.open(registry, "rt") as stream:
        for line in stream:
            record = json.loads(line)
            if record["external_id"] in requested:
                schemas[record["external_id"]] = record["source_metadata"]["literal"][
                    "socrata_view"
                ]["columns"]
    if schemas.keys() != requested:
        raise ValueError("GAP_IDS_NOT_IN_CURRENT_CATALOG")
    results = []
    with tempfile.TemporaryDirectory(prefix="cpdi-semantic-gap-") as work:
        policy = HostPolicy(
            host_policy_id="semantic-gap",
            allowed_schemes={"https"},
            allowed_hosts={"www.datos.gov.co"},
            allowed_redirect_hosts=set(),
            max_concurrency=1,
            requests_per_second=0.5,
            burst=1,
            connect_timeout_seconds=5,
            read_timeout_seconds=12,
            max_response_bytes=256_000,
            retryable_status_codes={429, 500, 502, 503, 504},
            max_attempts=2,
            user_agent="CPDI-semantic-gap-presence-audit/1",
        )
        client = ManagedHttpClient(HostPolicyRegistry([policy]), Path(work), clock=Clock())
        try:
            for identifier in sorted(requested):
                fields = [
                    c["fieldName"]
                    for c in schemas[identifier]
                    if not c["fieldName"].startswith(":")
                ]
                if len(fields) > 60 or any(
                    not re.fullmatch(r"[a-zA-Z_][a-zA-Z0-9_]*", f) for f in fields
                ):
                    results.append(
                        {
                            "dataset_id": identifier,
                            "status": "blocked",
                            "code": "FIELD_BOUND_OR_SYNTAX",
                            "review_required": True,
                        }
                    )
                    continue
                select = "count(*) as total," + ",".join(
                    f"count({f}) as f{i}" for i, f in enumerate(fields)
                )
                run_id = f"semantic-gap-{identifier}"
                request = FetchRequest(
                    source_system_id="socrata-www-datos-gov-co",
                    asset_id=identifier,
                    url=f"https://www.datos.gov.co/resource/{identifier}.json",
                    query=[("$select", select), ("$limit", "1")],
                    host_policy_id=policy.host_policy_id,
                    expected_content_types=["application/json"],
                    idempotency_key=run_id,
                )
                context = RunContext(
                    trace_id=run_id,
                    pipeline_run_id=run_id,
                    package_id="P22",
                    idempotency_key=run_id,
                    requested_by="semantic-gap-audit",
                )
                try:
                    async with asyncio.timeout(30):
                        response = await client.fetch(request, context)
                    try:
                        if response.observation.status_code != 200:
                            raise ValueError(f"HTTP_{response.observation.status_code}")
                        payload = json.loads(response.local_spool_path.read_bytes())
                        if (
                            not isinstance(payload, list)
                            or len(payload) != 1
                            or set(payload[0]) != {"total", *(f"f{i}" for i in range(len(fields)))}
                        ):
                            raise ValueError("PROFILE_SCHEMA_MISMATCH")
                        counts = {k: int(v) for k, v in payload[0].items()}
                        if any(v < 0 or v > counts["total"] for v in counts.values()):
                            raise ValueError("PROFILE_COUNTS_INVALID")
                        results.append(
                            {
                                "dataset_id": identifier,
                                "status": "presence_profile_complete",
                                "total_rows": counts["total"],
                                "fields": [
                                    {
                                        "name": f,
                                        "non_null_count": counts[f"f{i}"],
                                        "null_count": counts["total"] - counts[f"f{i}"],
                                    }
                                    for i, f in enumerate(fields)
                                ],
                                "body_sha256": response.sha256.hex_digest,
                                "observed_at": response.observation.retrieved_at.isoformat(),
                                "request_url": str(response.observation.request_url),
                                "query": request.query,
                                "review_required": True,
                                "semantic_status": "unknown_pending_semantic_review",
                                "auto_usable": False,
                            }
                        )
                    finally:
                        response.local_spool_path.unlink(missing_ok=True)
                except Exception as error:
                    code = (
                        error.to_error_detail().code
                        if hasattr(error, "to_error_detail")
                        else str(error) or type(error).__name__
                    )
                    results.append(
                        {
                            "dataset_id": identifier,
                            "status": "blocked",
                            "code": code,
                            "review_required": True,
                            "auto_usable": False,
                        }
                    )
                print(identifier, results[-1]["status"], flush=True)
        finally:
            await client.close()
    result = {
        "schema_version": "value-presence-audit/1",
        "records": results,
        "raw_values_retained": False,
        "scratch_removed": True,
        "alignment_sha256": hashlib.sha256(alignment.read_bytes()).hexdigest(),
    }
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(result, indent=2) + "\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--alignment", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    asyncio.run(
        run(
            args.alignment,
            Path(__file__).parent / "data/socrata-public-metadata-registry.jsonl.gz",
            args.output,
        )
    )
