"""Independently reconcile terminal request receipts for the serving index."""

import gzip
import json
from pathlib import Path

from cpdi_contracts import canonical_json_hash
from releases.native_stack_r1.source_foundation_terminal_recovery import verify_evidence
from releases.native_stack_r1.source_foundation_verify import verify_component


def terminal_index_views(root: Path) -> tuple[dict, dict]:
    directory = root / "terminal-recovery"
    if not directory.exists():
        return {}, {}
    verify_component(directory)
    evidence = json.loads((directory / "recovery-evidence.json").read_text())
    if not verify_evidence(evidence, require_runs=True)["valid"]:
        raise ValueError("TERMINAL_INDEX_EVIDENCE_INVALID")
    counts, series = {}, {}
    for run in evidence["runs"]:
        for result in run.get("socrata_total_counts", []):
            if result.get("exact_recovered") is not True:
                continue
            identity = "www.datos.gov.co:" + result["dataset_id"]
            if result["source_identity"] != identity:
                raise ValueError("TERMINAL_INDEX_COUNT_OWNER")
            receipt = next(
                r
                for r in result["observations"]
                if r.get("status_code") == 200
                and r.get("parser_status") == "success"
                and r.get("parsed", {}).get("row_count") == result["recovered_count"]
            )
            counts[identity] = {
                "row_count": result["recovered_count"],
                "source": "source_native_terminal_count",
                "body_sha256": receipt["response_body_sha256"],
                "request_sha256": receipt["request_sha256"],
                "observed_at": receipt["observed_at"],
                "source_native_receipt_verified": True,
                "scope": "at_source_query_time_only",
                "evidence_artifact": "terminal-recovery/recovery-evidence.json",
                "record_sha256": canonical_json_hash(receipt),
            }
        for result in run.get("siep", []):
            if result.get("exact_flow_recovered") is not True:
                continue
            identity = result["source_identity"]
            receipt = next(
                r
                for r in result["observations"]
                if r.get("requested_slice_verified") is True
                and r.get("exact_identity_verified") is True
                and r.get("parsed", {}).get("access_success") is True
            )
            series[identity] = {
                "request_url": receipt["request_url"],
                "query": receipt["query"],
                "request_sha256": receipt["request_sha256"],
                "body_sha256": receipt["response_body_sha256"],
                "observed_at": receipt["observed_at"],
                "rows_observed": receipt["parsed"]["rows_observed"],
                "original_requested_key_recovered": receipt["original_requested_key_recovered"],
                "scope": result["bounded_query_scope"],
                "whole_dataset_semantics_approved": False,
                "evidence_artifact": "terminal-recovery/recovery-evidence.json",
            }
    seen = set()
    with gzip.open(root / "resources.jsonl.gz", "rt") as stream:
        for line in stream:
            resource = json.loads(line)
            identity = resource["source_identity"]
            for expected, key in (
                (counts, "row_count_observation"),
                (series, "terminal_bounded_query"),
            ):
                if identity in expected:
                    if canonical_json_hash(resource.get(key)) != canonical_json_hash(
                        expected[identity]
                    ):
                        raise ValueError("TERMINAL_INDEX_ROOT_MISMATCH:" + identity)
                    seen.add(identity)
            if identity in series and (
                resource["access_status"] != "verified_data"
                or resource["whole_resource_usable"] is not False
            ):
                raise ValueError("TERMINAL_INDEX_SCOPE_MISMATCH:" + identity)
    if seen != counts.keys() | series.keys():
        raise ValueError("TERMINAL_INDEX_ROOT_OWNER_MISSING")
    tested = {}
    for identity, value in series.items():
        tested[identity] = {
            "outcome": "data_profile_success",
            "scope": "bounded_sdmx_single_series",
            "endpoint_count": 1,
            "success_count": 1,
            "error_count": 0,
            "response_identity_verified": True,
            "current_revision_verified": False,
            "original_requested_key_recovered": value["original_requested_key_recovered"],
            "rows_observed": value["rows_observed"],
            "whole_dataset_semantics_approved": False,
            "endpoints": [
                {
                    "url": value["request_url"],
                    "query": value["query"],
                    "endpoint_kind": "bounded_data_sample",
                    "outcome": "success",
                    "receipt_ref": value["evidence_artifact"] + "#" + value["request_sha256"],
                    "body_sha256": value["body_sha256"],
                    "observed_at": value["observed_at"],
                    "receipt_scope": "exact_requested_single_series_not_original_key",
                }
            ],
        }
    return tested, counts
