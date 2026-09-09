"""Bind verified terminal receipts into the source ledger, without semantic approval."""

from __future__ import annotations

import json
from pathlib import Path

from ops.runtime.source_recovery_summary import terminal_field_profiles

from cpdi_contracts import canonical_json_hash
from releases.native_stack_r1.source_foundation_terminal_recovery import verify_evidence
from releases.native_stack_r1.source_foundation_verify import verify_component


def bind_terminal_recovery(output: Path, resources: dict, fields: dict) -> None:
    directory = output / "terminal-recovery"
    if not (directory / "manifest.json").exists():
        return
    verify_component(directory)
    evidence = json.loads((directory / "recovery-evidence.json").read_text())
    if not verify_evidence(evidence, require_runs=True)["valid"]:
        raise ValueError("FOUNDATION_TERMINAL_EVIDENCE_INVALID")
    bind_verified_terminal_records(evidence, resources, fields)


def bind_verified_terminal_records(evidence: dict, resources: dict, fields: dict) -> None:
    """Keep old failure/profile receipts; add exact observations only to their owner."""
    profiles = terminal_field_profiles(evidence)
    for run in evidence["runs"]:
        for result in run.get("socrata_total_counts", []):
            if result.get("exact_recovered") is not True:
                continue
            identity = "www.datos.gov.co:" + result["dataset_id"]
            if identity not in resources or result.get("source_identity") != identity:
                raise ValueError("FOUNDATION_TERMINAL_COUNT_OWNER_MISMATCH")
            count = result["recovered_count"]
            receipt = next(
                (
                    r
                    for r in result["observations"]
                    if r.get("parser_status") == "success"
                    and r.get("status_code") == 200
                    and r.get("parsed", {}).get("row_count") == count
                ),
                None,
            )
            if receipt is None or type(count) is not int or count < 0:
                raise ValueError("FOUNDATION_TERMINAL_COUNT_RECEIPT_MISSING")
            resource = resources[identity]
            if "prior_row_count_observation" not in resource:
                resource["prior_row_count_observation"] = resource.get("row_count_observation")
            resource["row_count_observation"] = {
                "row_count": count,
                "source": "source_native_terminal_count",
                "body_sha256": receipt["response_body_sha256"],
                "request_sha256": receipt["request_sha256"],
                "observed_at": receipt["observed_at"],
                "source_native_receipt_verified": True,
                "scope": "at_source_query_time_only",
                "evidence_artifact": "terminal-recovery/recovery-evidence.json",
                "record_sha256": canonical_json_hash(receipt),
            }

        result = run.get("socrata_field")
        if (
            isinstance(result, dict)
            and result.get("exact_recovered") is True
            and result.get("non_null_values_observed") is True
            and result.get("recovery_status") == "exact_field_observed"
        ):
            identity = "www.datos.gov.co:" + result["dataset_id"]
            key = result["source_field_key"]
            if result.get("source_identity") != identity or (identity, key) not in fields:
                raise ValueError("FOUNDATION_TERMINAL_FIELD_OWNER_MISMATCH")
            receipt = profiles[identity, key]
            parsed = receipt["parsed"]
            ref = {
                "artifact": "terminal-recovery/recovery-evidence.json",
                "source_identity": identity,
                "record_sha256": canonical_json_hash(receipt),
            }
            entry = fields[identity, key]
            if ref not in entry.setdefault("evidence_refs", []):
                entry["evidence_refs"].append(ref)
            entry.update(
                {
                    "binding_evidence_sha256": ref["record_sha256"],
                    "evidence_kind": "live_bounded_field_profile",
                    "live_observed_type_counts": parsed["observed_type_counts"],
                    "live_non_null_values_observed": parsed["field_non_null_count"],
                    "live_sample_occurrences": parsed["response_row_count"],
                    "live_sampling_strategy": "targeted_non_null_query_not_representative",
                    "live_metadata_revision_stable": False,
                    "terminal_profile_observed_at": receipt["observed_at"],
                    "terminal_profile_scope": (
                        "exact_source_field_at_request_time_not_whole_revision"
                    ),
                }
            )

        for result in run.get("siep", []):
            if result.get("exact_flow_recovered") is not True:
                continue
            identity = result["source_identity"]
            if identity not in resources:
                raise ValueError("FOUNDATION_TERMINAL_SIEP_OWNER_MISMATCH")
            receipt = next(
                (
                    r
                    for r in result["observations"]
                    if r.get("requested_slice_verified") is True
                    and r.get("exact_identity_verified") is True
                    and r.get("parsed", {}).get("access_success") is True
                ),
                None,
            )
            if receipt is None:
                raise ValueError("FOUNDATION_TERMINAL_SIEP_SLICE_RECEIPT_MISSING")
            resources[identity]["access_status"] = "verified_data"
            resources[identity]["terminal_bounded_query"] = {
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
