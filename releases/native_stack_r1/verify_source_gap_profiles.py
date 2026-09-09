"""Independent exact target-field accounting for the resumable live recovery queue."""

from __future__ import annotations

import argparse
import hashlib
import json
from collections import Counter
from pathlib import Path

from cpdi_contracts import FetchRequest, canonical_json_hash, fetch_request_fingerprint
from releases.native_stack_r1.build_source_foundation import gap_components
from releases.native_stack_r1.source_foundation_acceptance import (
    artifact_record,
    digest,
    rows,
    write_rows,
)
from releases.native_stack_r1.source_foundation_live import HOST_POLICY_ID, SOURCE_SYSTEM_ID
from releases.native_stack_r1.source_foundation_presence import (
    build_presence_queries,
    quote_soql_identifier,
)
from releases.native_stack_r1.source_foundation_verify import verify_component


def verify(root: Path, output: Path | None = None) -> dict:
    components, summary = gap_components(root)
    assignment_file = root / "gap-profiles" / "assignment.json"
    assignment = json.loads(assignment_file.read_text())
    profiles, failures, receipt_hashes = {}, {}, {}
    for component in components:
        directory = root / component
        receipt = verify_component(directory)
        receipt_hashes[component] = receipt["manifest_sha256"]
        checkpoint = json.loads((directory / "checkpoint.json").read_text())
        manifest = json.loads((directory / "manifest.json").read_text())
        component_profiles = list(rows(directory / "value-profiles.jsonl.gz"))
        expected = {
            key for key, state in checkpoint["datasets"].items() if state["status"] == "complete"
        }
        actual = [row["dataset_id"] for row in component_profiles]
        if set(actual) != expected or len(actual) != len(expected):
            raise ValueError("GAP_PROFILE_CHECKPOINT_COVERAGE_MISMATCH")
        errors = json.loads((directory / "errors.json").read_text())["final_failures"]
        if len(errors) != manifest["coverage"]["final_failures"]:
            raise ValueError("GAP_FAILURE_COUNTER_MISMATCH")
        for error in errors:
            failures["www.datos.gov.co:" + error["dataset_id"]] = error["safe_code"]
        for profile in component_profiles:
            identity = profile["source_identity"]
            if identity != "www.datos.gov.co:" + profile["dataset_id"]:
                raise ValueError("GAP_PROFILE_IDENTITY_MISMATCH")
            if identity in profiles:
                raise ValueError("GAP_DUPLICATE_PROFILE")
            state = checkpoint["datasets"][profile["dataset_id"]]
            if canonical_json_hash(state["record"]) != canonical_json_hash(profile):
                raise ValueError("GAP_PROFILE_CHECKPOINT_HASH_MISMATCH")
            successful = {
                attempt["request_sha256"]: attempt
                for attempt in state["attempts"]
                if attempt["status"] == "succeeded"
            }
            if any(
                type(attempt.get("size_bytes")) is not int
                or not 0 <= attempt["size_bytes"] <= 2097152
                for attempt in successful.values()
            ):
                raise ValueError("GAP_RESPONSE_BYTE_CAP_INVALID")
            for window in [*profile["sample_windows"], *profile.get("targeted_sample_windows", [])]:
                attempt = successful.get(window["request_sha256"], {})
                if (
                    attempt.get("body_sha256") != window["body_sha256"]
                    or attempt.get("scratch_removed") is not True
                    or not attempt.get("started_at")
                    or not attempt.get("finished_at")
                    or not 0 <= window["sample_count"] <= 20
                    or window["sample_count"] > window.get("limit", 20)
                ):
                    raise ValueError("GAP_SAMPLE_RECEIPT_INVALID")
                if "source_field_key" in window and window["sample_count"] > 3:
                    raise ValueError("GAP_TARGETED_SAMPLE_CAP_INVALID")
                if "source_field_key" in window:
                    key = window["source_field_key"]
                    if (
                        window.get("limit") != 3
                        or not window.get("observed_at")
                        or [field["field_name"] for field in window["field_profiles"]] != [key]
                        or key
                        not in {
                            field["source_field_key"] for field in assignment["parents"][identity]
                        }
                    ):
                        raise ValueError("GAP_TARGETED_FIELD_BINDING_INVALID")
                    quoted = quote_soql_identifier(key)
                    dataset_id = profile["dataset_id"]
                    request = FetchRequest(
                        source_system_id=SOURCE_SYSTEM_ID,
                        asset_id=f"source-foundation-{dataset_id}",
                        url=f"https://www.datos.gov.co/resource/{dataset_id}.json",
                        method="GET",
                        query=[
                            ("$select", quoted),
                            ("$where", f"{quoted} IS NOT NULL"),
                            ("$order", ":id ASC"),
                            ("$limit", "3"),
                        ],
                        headers={"Accept": "application/json"},
                        host_policy_id=HOST_POLICY_ID,
                        expected_content_types=["application/json"],
                        max_response_bytes=2097152,
                        idempotency_key=f"source-foundation-{dataset_id}-targeted_non_null_sample-{canonical_json_hash(key)}",
                    )
                    if window["request_sha256"] != fetch_request_fingerprint(request).hex_digest:
                        raise ValueError("GAP_TARGETED_QUERY_BINDING_INVALID")
            successful_bodies = {
                attempt["body_sha256"]
                for attempt in successful.values()
                if attempt.get("scratch_removed") is True
            }
            for role in ("metadata_before", "metadata_after", "identity_recheck"):
                metadata = profile.get(role, {})
                response_id = metadata.get("response_dataset_id")
                if response_id is not None and response_id != profile["dataset_id"]:
                    raise ValueError("GAP_METADATA_RESPONSE_IDENTITY_MISMATCH")
                if role == "identity_recheck" and metadata:
                    if (
                        response_id != profile["dataset_id"]
                        or metadata["response"]["body_sha256"] not in successful_bodies
                    ):
                        raise ValueError("GAP_IDENTITY_RECHECK_RECEIPT_INVALID")
            recovered_count = profile.get("recovered_count_observation")
            if recovered_count:
                attempt = successful.get(recovered_count.get("request_sha256"), {})
                if (
                    attempt.get("stage") != "count_recovery_after_samples"
                    or attempt.get("body_sha256") != recovered_count.get("body_sha256")
                    or attempt.get("scratch_removed") is not True
                    or type(recovered_count.get("row_count")) is not int
                    or recovered_count["row_count"] < 0
                    or recovered_count.get("used_for_original_sample_offsets") is not False
                    or recovered_count.get("source") != "fresh_count_after_original_samples"
                    or not recovered_count.get("observed_at")
                ):
                    raise ValueError("GAP_RECOVERED_COUNT_RECEIPT_INVALID")
            declared_fields = {field["field_name"] for field in profile["field_key_bindings"]}
            if (
                len(declared_fields) != len(profile["field_key_bindings"])
                or declared_fields
                != {field["field_name"] for field in profile["metadata_after"]["schema"]["fields"]}
                or any(
                    field["field_key_utf8sha256"]
                    != hashlib.sha256(field["field_name"].encode()).hexdigest()
                    for field in profile["field_key_bindings"]
                )
            ):
                raise ValueError("GAP_FIELD_BINDINGS_INVALID")
            normal_non_null = {
                field["field_name"]
                for window in profile["sample_windows"]
                for field in window["field_profiles"]
                if field.get("non_null_count", 0) > 0
            }
            assigned_keys = {field["source_field_key"] for field in assignment["parents"][identity]}
            selected = profile.get("selected_sample_fields")
            if selected is not None:
                if (
                    len(selected) != len(set(selected))
                    or set(selected) != assigned_keys & declared_fields
                    or profile.get("sample_window_limit") != 1
                    or profile.get("sample_projection_scope")
                    != "assigned_fields_only_one_row_per_window"
                    or any(
                        field["field_name"] not in set(selected) | {":id"}
                        for window in profile["sample_windows"]
                        for field in window["field_profiles"]
                    )
                ):
                    raise ValueError("GAP_TARGET_FIELD_PROJECTION_INVALID")
            native_targets = sorted(assigned_keys & declared_fields - normal_non_null)
            plans = (
                {
                    canonical_json_hash(plan.as_dict()): plan
                    for plan in build_presence_queries(profile["dataset_id"], native_targets)
                }
                if native_targets
                and any(
                    part.get("method") == "source_native_non_null_count"
                    for part in profile.get("global_presence", [])
                )
                else {}
            )
            for part in profile.get("global_presence", []):
                if part["body_sha256"] not in successful_bodies or not part.get("observed_at"):
                    raise ValueError("GAP_NATIVE_COUNT_RECEIPT_INVALID")
                if part["method"] == "entailed_by_fresh_zero_row_count":
                    count = profile["count_observation"]
                    if (
                        count["row_count"] != 0
                        or part["total_rows"] != 0
                        or count["source"] != "fresh_count_before_samples"
                        or count["body_sha256"] != part["body_sha256"]
                    ):
                        raise ValueError("GAP_ZERO_COUNT_ENTAILMENT_INVALID")
                elif part["method"] == "source_native_non_null_count":
                    plan = plans.get(canonical_json_hash(part.get("query_plan")))
                    if plan is None or [field["name"] for field in part["fields"]] != list(
                        plan.field_keys
                    ):
                        raise ValueError("GAP_NATIVE_QUERY_FIELDS_INVALID")
                    request_hash = fetch_request_fingerprint(plan.fetch_request()).hex_digest
                    if successful.get(request_hash, {}).get("body_sha256") != part["body_sha256"]:
                        raise ValueError("GAP_NATIVE_QUERY_RECEIPT_MISMATCH")
                else:
                    raise ValueError("GAP_NATIVE_COUNT_METHOD_INVALID")
                if type(part["total_rows"]) is not int or part["total_rows"] < 0:
                    raise ValueError("GAP_NATIVE_COUNT_TOTAL_INVALID")
                for field in part["fields"]:
                    if (
                        type(field["non_null_count"]) is not int
                        or type(field["null_count"]) is not int
                        or min(field["non_null_count"], field["null_count"]) < 0
                        or field["non_null_count"] + field["null_count"] != part["total_rows"]
                    ):
                        raise ValueError("GAP_NATIVE_COUNT_CONTRADICTION")
            profiles[identity] = profile
    ledger = []
    for identity, targets in assignment["parents"].items():
        profile = profiles.get(identity)
        field_stats = {}
        if profile:
            seen = set()
            for window in [*profile["sample_windows"], *profile.get("targeted_sample_windows", [])]:
                if window["request_sha256"] in seen:
                    continue
                seen.add(window["request_sha256"])
                for field in window["field_profiles"]:
                    sample = field["sample_count"]
                    if (
                        field["present_count"] + field["absent_count"] != sample
                        or field["explicit_null_count"] + field["non_null_count"]
                        != field["present_count"]
                        or sum(field["typecounts"].values()) != sample
                    ):
                        raise ValueError("GAP_FIELD_PRESENCE_COUNTER_INVALID")
                    field_stats.setdefault(field["field_name"], Counter()).update(
                        {
                            name: field[name]
                            for name in (
                                "sample_count",
                                "present_count",
                                "absent_count",
                                "non_null_count",
                                "explicit_null_count",
                            )
                        }
                    )
        for target in targets:
            key = target["source_field_key"]
            stats = dict(field_stats.get(key, {}))
            native = next(
                (
                    field
                    for part in (profile or {}).get("global_presence", [])
                    for field in part["fields"]
                    if field["name"] == key
                ),
                None,
            )
            empty_query = next(
                (
                    window
                    for window in (profile or {}).get("targeted_sample_windows", [])
                    if window["source_field_key"] == key and window["sample_count"] == 0
                ),
                None,
            )
            if not profile:
                status = "access_failed" if identity in failures else "not_yet_profiled"
            elif key not in {f["field_name"] for f in profile["field_key_bindings"]}:
                status = "field_not_in_live_schema"
            elif native and native["non_null_count"] == 0:
                status = "source_native_zero_non_null_count"
            elif empty_query and not stats.get("non_null_count"):
                status = "source_native_empty_non_null_query"
            elif not stats.get("sample_count"):
                status = "empty_sample_no_value_evidence"
            elif stats["non_null_count"]:
                status = "non_null_values_profiled"
            elif stats["present_count"]:
                status = "explicit_null_only_in_sample"
            else:
                status = "absent_in_bounded_sample"
            ledger.append(
                {
                    "source_identity": identity,
                    "source_field_key": key,
                    "original_field_record_sha256": target["field_record_sha256"],
                    "profile_record_sha256": canonical_json_hash(profile) if profile else None,
                    "status": status,
                    "observed_counts": stats,
                    "error_code": failures.get(identity),
                    "bounded_probe_errors": [
                        {
                            "stage": error.get("stage"),
                            "safe_code": error.get("safe_code"),
                            "request_sha256": error.get("request_sha256"),
                        }
                        for error in [
                            *(
                                (profile or {}).get("presence_errors", [])
                                if not native and not stats.get("non_null_count")
                                else []
                            ),
                            *(
                                error
                                for error in (profile or {})
                                .get("targeted_sample_errors", {})
                                .values()
                                if error.get("source_field_key") == key
                            ),
                        ]
                    ],
                    "review_required": True,
                    "auto_usable": False,
                    "source_native_counts": native,
                    "empty_non_null_query": {
                        k: empty_query[k] for k in ("request_sha256", "body_sha256", "observed_at")
                    }
                    if empty_query
                    else None,
                    "global_nullness_proven": bool(native and native["non_null_count"] == 0),
                    "global_nullness_scope": "at_recorded_source_query_time_only"
                    if native
                    else None,
                }
            )
    if len(ledger) != assignment["target_field_count"] or len(
        {(r["source_identity"], r["source_field_key"]) for r in ledger}
    ) != len(ledger):
        raise ValueError("GAP_EXACT_TARGET_FIELD_COVERAGE_FAILED")
    filename = "target-field-dispositions.jsonl.gz"
    artifacts = {}
    if output is not None:
        output.mkdir(parents=True, exist_ok=True)
        write_rows(output / filename, ledger)
        artifacts[filename] = artifact_record(output / filename)
    result = {
        "version": "source-foundation-gap-verification/1",
        "status": "pass",
        "assignment_file_sha256": digest(assignment_file),
        "component_manifest_sha256": receipt_hashes,
        "counts": {
            **summary,
            "target_fields": len(ledger),
            "field_statuses": dict(Counter(r["status"] for r in ledger)),
            "resources_profiled": len(profiles),
            "resources_failed": len(failures),
            "resources_with_response_identity_verified": sum(
                any(
                    profile.get(role, {}).get("response_dataset_id") == profile["dataset_id"]
                    for role in ("metadata_after", "identity_recheck")
                )
                for profile in profiles.values()
            ),
            "resources_with_changed_metadata_revision": sum(
                profile.get("metadata_revision_stable") is not True for profile in profiles.values()
            ),
        },
        "artifacts": artifacts,
        "raw_rows_retained": False,
        "semantic_auto_promoted": False,
    }
    for component, expected_hash in receipt_hashes.items():
        if digest(root / component / "manifest.json") != expected_hash:
            raise ValueError("GAP_COMPONENT_CHANGED_DURING_VERIFICATION")
    if output is not None:
        (output / "manifest.json").write_text(json.dumps(result, indent=2) + "\n")
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(verify(args.root, args.output)["counts"]))
