"""Offline recovery validation shared with the builder; no release-code imports.

The terminal assignment pins the independently verified historical dispositions.
Hashes establish retained identity; query and aggregate checks establish what a
receipt supports. Neither establishes current upstream state or semantic approval.
"""

import gzip
import hashlib
import json
import re
from collections import Counter
from datetime import datetime

from cpdi_contracts import FetchRequest, canonical_json_hash, fetch_request_fingerprint

DISPOSITIONS = "gap-verification/target-field-dispositions.jsonl.gz"
DISPOSITIONS_SOURCE = "releases/native_stack_r1/data/source-foundation/" + DISPOSITIONS
PROFILED = "non_null_values_profiled"
SHA256 = re.compile(r"[a-f0-9]{64}\Z")


def _check_hash(path, expected, code):
    if not isinstance(expected, str) or not SHA256.fullmatch(expected):
        raise ValueError(code)
    with path.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != expected:
            raise ValueError(code)


def _rows(path):
    with gzip.open(path, "rt") as stream:
        for line in stream:
            if not line.endswith("\n") or not line.strip():
                raise ValueError("CURRENT_RECOVERY_ROW_INVALID")
            row = json.loads(line)
            if not isinstance(row, dict):
                raise ValueError("CURRENT_RECOVERY_ROW_INVALID")
            yield row


def _observed_at(receipt):
    timestamp = datetime.fromisoformat(receipt["observed_at"])
    if timestamp.utcoffset() is None:
        raise ValueError("CURRENT_RECOVERY_TIMESTAMP_INVALID")
    return timestamp


def validate_terminal_field_receipt(owner, receipt):
    """Reconstruct the documented terminal row query; validate aggregate-only data."""
    identity, key = owner
    dataset = identity.removeprefix("www.datos.gov.co:")
    if (
        identity != "www.datos.gov.co:" + dataset
        or not re.fullmatch(r"[a-z0-9]{4}-[a-z0-9]{4}", dataset)
        or not isinstance(key, str)
        or not key
        or "`" in key
        or any(ord(c) < 32 or 127 <= ord(c) <= 159 for c in key)
    ):
        raise ValueError("CURRENT_RECOVERY_RECEIPT_OWNER_INVALID")
    quoted = f"`{key}`"
    alternatives = {
        "select_non_null_rows": [
            ("$select", f":id, {quoted}"),
            ("$where", f"{quoted} IS NOT NULL"),
            ("$order", ":id ASC"),
            ("$limit", "3"),
        ],
        "query_non_null_rows": [
            ("$query", f"SELECT :id, {quoted} WHERE {quoted} IS NOT NULL ORDER BY :id ASC LIMIT 3")
        ],
    }
    alternative = receipt.get("alternative_id")
    query = alternatives.get(alternative)
    url = f"https://www.datos.gov.co/resource/{dataset}.json"
    target = f"socrata-field:{dataset}:{key}"
    if (
        query is None
        or receipt.get("query") != [list(pair) for pair in query]
        or receipt.get("request_url") != url
        or receipt.get("final_url") != url
        or receipt.get("method") != "GET"
        or receipt.get("target_key") != target
        or receipt.get("parser_status") != "success"
        or type(receipt.get("status_code")) is not int
        or receipt["status_code"] != 200
    ):
        raise ValueError("CURRENT_RECOVERY_PROFILE_QUERY_INVALID")
    request = FetchRequest(
        source_system_id="socrata-www-datos-gov-co",
        asset_id=f"terminal-recovery:{target}:{alternative}",
        url=url,
        method="GET",
        query=query,
        headers={"Accept": "application/json"},
        host_policy_id="socrata-www-datos-gov-co-terminal-recovery-v1",
        expected_content_types=["application/json"],
        max_response_bytes=2097152,
        idempotency_key=canonical_json_hash(
            {
                "source_system_id": "socrata-www-datos-gov-co",
                "asset_id": f"terminal-recovery:{target}:{alternative}",
                "url": url,
                "query": query,
                "alternative_id": alternative,
            }
        ),
    )
    body_hash = receipt.get("response_body_sha256")
    if (
        receipt.get("request_sha256") != fetch_request_fingerprint(request).hex_digest
        or not isinstance(body_hash, str)
        or not SHA256.fullmatch(body_hash)
        or receipt.get("response_hashes", {}).get("body_sha256") != body_hash
        or type(receipt.get("response_bytes")) is not int
        or not 0 < receipt["response_bytes"] <= 2097152
    ):
        raise ValueError("CURRENT_RECOVERY_PROFILE_HASH_INVALID")
    _observed_at(receipt)
    parsed = receipt["parsed"]
    names = (
        "response_row_count",
        "field_present_count",
        "field_non_null_count",
        "field_explicit_null_count",
        "field_absent_count",
    )
    if any(type(parsed.get(name)) is not int or not 0 <= parsed[name] <= 3 for name in names):
        raise ValueError("CURRENT_RECOVERY_PROFILE_COUNTS_INVALID")
    types = parsed.get("observed_type_counts")
    if (
        parsed.get("parser") != "socrata_field_aggregate_only"
        or parsed.get("evidence_kind") is not None
        or parsed["field_non_null_count"] <= 0
        or parsed["field_present_count"] + parsed["field_absent_count"]
        != parsed["response_row_count"]
        or parsed["field_non_null_count"] + parsed["field_explicit_null_count"]
        != parsed["field_present_count"]
        or not isinstance(types, dict)
        or not set(types) <= {"string", "integer", "number", "boolean", "array", "object"}
        or any(type(n) is not int or n < 0 for n in types.values())
        or sum(types.values()) != parsed["field_non_null_count"]
        or any(
            parsed.get(name) is not False
            for name in ("raw_rows_retained", "raw_values_retained", "value_hashes_retained")
        )
    ):
        raise ValueError("CURRENT_RECOVERY_PROFILE_COUNTS_INVALID")


def terminal_field_profiles(evidence):
    """Validate all claimed value receipts and select the newest per exact owner.

    Count-only runs can carry a legacy true values flag; their count-specific
    recovery status does not constitute a value-profile claim.
    """
    profiles = {}
    assigned = evidence["assignment"]["socrata_field_target"]
    for run in evidence["runs"]:
        result = run.get("socrata_field")
        if not isinstance(result, dict) or result.get("recovery_status") != "exact_field_observed":
            continue
        owner = (result.get("source_identity"), result.get("source_field_key"))
        if (
            result.get("exact_recovered") is not True
            or result.get("non_null_values_observed") is not True
            or owner != (assigned["source_identity"], assigned["source_field_key"])
            or result.get("dataset_id") != assigned["dataset_id"]
            or owner[0] != "www.datos.gov.co:" + result["dataset_id"]
        ):
            raise ValueError("CURRENT_RECOVERY_RECEIPT_OWNER_INVALID")
        successful = [r for r in result["observations"] if r.get("parser_status") == "success"]
        if not successful:
            raise ValueError("CURRENT_RECOVERY_PROFILE_RECEIPT_MISSING")
        for receipt in successful:
            validate_terminal_field_receipt(owner, receipt)
            prior = profiles.get(owner)
            if prior is not None and _observed_at(prior) == _observed_at(receipt):
                if canonical_json_hash(prior) != canonical_json_hash(receipt):
                    raise ValueError("CURRENT_RECOVERY_PROFILE_TIME_CONFLICT")
            if prior is None or _observed_at(receipt) > _observed_at(prior):
                profiles[owner] = receipt
    return profiles


def _historical_dispositions(root, manifest, evidence):
    pins = [
        r["sha256"]
        for r in evidence["assignment"]["source_artifacts"]
        if r.get("path") == DISPOSITIONS_SOURCE
    ]
    if len(pins) != 1:
        raise ValueError("CURRENT_RECOVERY_HISTORICAL_PIN_INVALID")
    _check_hash(root / DISPOSITIONS, pins[0], "CURRENT_RECOVERY_HISTORICAL_HASH_INVALID")
    verification = json.loads((root / "gap-verification/manifest.json").read_text())
    components = {
        k: v
        for k, v in manifest["component_manifest_sha256"].items()
        if k.startswith("gap-profiles/batch-")
    }
    assignment_hash = manifest["recovery_input_sha256"]["gap-profiles/assignment.json"]
    if (
        verification["version"] != "source-foundation-gap-verification/1"
        or verification["status"] != "pass"
        or verification["raw_rows_retained"] is not False
        or verification["semantic_auto_promoted"] is not False
        or verification["component_manifest_sha256"] != components
        or verification["assignment_file_sha256"] != assignment_hash
        or verification["artifacts"]["target-field-dispositions.jsonl.gz"]["sha256"] != pins[0]
    ):
        raise ValueError("CURRENT_RECOVERY_HISTORICAL_REVISION_INVALID")
    _check_hash(
        root / "gap-profiles/assignment.json",
        assignment_hash,
        "CURRENT_RECOVERY_HISTORICAL_ASSIGNMENT_INVALID",
    )
    for component, expected in components.items():
        if not re.fullmatch(r"gap-profiles/batch-[0-9]{4}", component):
            raise ValueError("CURRENT_RECOVERY_HISTORICAL_REVISION_INVALID")
        _check_hash(
            root / component / "manifest.json",
            expected,
            "CURRENT_RECOVERY_HISTORICAL_REVISION_INVALID",
        )
    assignment = json.loads((root / "gap-profiles/assignment.json").read_text())
    targets = {}
    for identity, fields in assignment["parents"].items():
        for field in fields:
            owner = (identity, field["source_field_key"])
            if owner in targets:
                raise ValueError("CURRENT_RECOVERY_HISTORICAL_OWNER_INVALID")
            targets[owner] = field["field_record_sha256"]
    historical = {}
    for row in _rows(root / DISPOSITIONS):
        owner = (row["source_identity"], row["source_field_key"])
        if (
            owner in historical
            or owner not in targets
            or targets[owner] != row["original_field_record_sha256"]
        ):
            raise ValueError("CURRENT_RECOVERY_HISTORICAL_OWNER_INVALID")
        historical[owner] = row["status"]
    if (
        historical.keys() != targets.keys()
        or len(historical) != assignment["target_field_count"]
        or len(historical)
        != verification["artifacts"]["target-field-dispositions.jsonl.gz"]["records"]
    ):
        raise ValueError("CURRENT_RECOVERY_HISTORICAL_COVERAGE_INVALID")
    return historical


def validate_current_recovery(root, manifest):
    current = manifest["counts"].get("current_field_recovery")
    terminal_path = root / "terminal-recovery/manifest.json"
    # Old snapshots without a current projection or terminal evidence stay readable.
    if (
        current is None
        and not terminal_path.exists()
        and "terminal-recovery" not in manifest.get("enrichment_manifest_sha256", {})
    ):
        return
    try:
        _validate_current_recovery(root, manifest, current, terminal_path)
    except (OSError, KeyError, TypeError, AttributeError) as error:
        raise ValueError("CURRENT_RECOVERY_EVIDENCE_INVALID") from error


def _validate_current_recovery(root, manifest, current, terminal_path):
    _check_hash(
        terminal_path,
        manifest["enrichment_manifest_sha256"]["terminal-recovery"],
        "CURRENT_RECOVERY_TERMINAL_MANIFEST_INVALID",
    )
    terminal = json.loads(terminal_path.read_text())
    evidence_path = root / "terminal-recovery/recovery-evidence.json"
    _check_hash(
        evidence_path,
        terminal["artifacts"][evidence_path.name]["sha256"],
        "CURRENT_RECOVERY_TERMINAL_HASH_INVALID",
    )
    evidence = json.loads(evidence_path.read_text())
    historical = _historical_dispositions(root, manifest, evidence)
    old_statuses = Counter(historical.values())
    declared = manifest["counts"]["missing_field_recovery"]
    if (
        type(declared["target_fields"]) is not int
        or declared["target_fields"] != len(historical)
        or any(type(n) is not int or n < 0 for n in declared["field_statuses"].values())
        or Counter(declared["field_statuses"]) != old_statuses
    ):
        raise ValueError("CURRENT_RECOVERY_HISTORICAL_COUNTS_INVALID")
    profiles = terminal_field_profiles(evidence)
    fields_path = root / "field-ownership.jsonl.gz"
    _check_hash(
        fields_path,
        manifest["artifacts"][fields_path.name]["sha256"],
        "CURRENT_RECOVERY_FIELD_HASH_INVALID",
    )
    found = set()
    for field in _rows(fields_path):
        owner = (field["source_identity"], field["source_field_key"])
        if owner not in historical:
            continue
        if owner in found:
            raise ValueError("CURRENT_RECOVERY_FIELD_BINDING_INVALID")
        found.add(owner)
        receipt = profiles.get(owner)
        if receipt is None:
            if field.get("terminal_profile_observed_at"):
                raise ValueError("CURRENT_RECOVERY_PROFILE_RECEIPT_MISSING")
            continue
        parsed = receipt["parsed"]
        if (
            field.get("evidence_kind") != "live_bounded_field_profile"
            or field.get("terminal_profile_observed_at") != receipt["observed_at"]
            or field.get("binding_evidence_sha256") != canonical_json_hash(receipt)
            or type(field.get("live_non_null_values_observed")) is not int
            or field["live_non_null_values_observed"] != parsed["field_non_null_count"]
            or field.get("live_observed_type_counts") != parsed["observed_type_counts"]
            or any(type(n) is not int for n in field["live_observed_type_counts"].values())
            or type(field.get("live_sample_occurrences")) is not int
            or field["live_sample_occurrences"] != parsed["response_row_count"]
            or not any(
                r.get("artifact") == "terminal-recovery/recovery-evidence.json"
                and r.get("source_identity") == owner[0]
                and r.get("record_sha256") == canonical_json_hash(receipt)
                for r in field.get("evidence_refs", [])
            )
        ):
            raise ValueError("CURRENT_RECOVERY_FIELD_BINDING_INVALID")
    if found != historical.keys():
        raise ValueError("CURRENT_RECOVERY_OWNER_MISSING")
    statuses = old_statuses.copy()
    corrections = {}
    for owner, old in historical.items():
        if owner not in profiles or old == PROFILED:
            continue
        receipt = profiles[owner]
        statuses[old] -= 1
        statuses[PROFILED] += 1
        corrections[owner] = {
            "source_identity": owner[0],
            "source_field_key": owner[1],
            "prior_status": old,
            "status": PROFILED,
            "observed_at": receipt["observed_at"],
            "record_sha256": canonical_json_hash(receipt),
        }
    if current is None:
        if corrections:
            raise ValueError("CURRENT_RECOVERY_PROJECTION_MISSING")
        return
    if (
        current["version"] != "source-foundation-current-recovery/1"
        or current["scope"]
        != "latest_retained_target_evidence_not_current_source_or_semantic_approval"
        or current["semantic_auto_promoted"] is not False
        or type(current["target_fields"]) is not int
        or current["target_fields"] != len(historical)
        or type(current["corrected_fields"]) is not int
        or current["corrected_fields"] != len(corrections)
        or len(current["corrections"]) != len(corrections)
    ):
        raise ValueError("CURRENT_RECOVERY_SCOPE_INVALID")
    for key, expected in (
        ("historical_field_statuses", old_statuses),
        ("field_statuses", statuses),
    ):
        if (
            any(type(n) is not int or n < 0 for n in current[key].values())
            or Counter(current[key]) != expected
        ):
            raise ValueError("CURRENT_RECOVERY_COUNTER_MISMATCH")
    seen = set()
    for correction in current["corrections"]:
        owner = (correction["source_identity"], correction["source_field_key"])
        if owner in seen or correction != corrections.get(owner):
            raise ValueError("CURRENT_RECOVERY_CORRECTION_INVALID")
        seen.add(owner)
