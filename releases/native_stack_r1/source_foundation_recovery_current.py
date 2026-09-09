"""Reconcile exact recovery targets with later value evidence; preserve old outcomes.

Call only after the specialized gap and terminal receipt verifiers. This is a
projection of bounded observations, never whole-field or semantic approval.
"""

from collections import Counter


def current_recovery_summary(historical_rows, bindings, historical_counts):
    statuses, old_statuses, seen, corrections = Counter(), Counter(), set(), []
    for row in historical_rows:
        owner = (row["source_identity"], row["source_field_key"])
        if owner in seen or owner not in bindings:
            raise ValueError("CURRENT_RECOVERY_EXACT_OWNER_INVALID")
        seen.add(owner)
        old = row["status"]
        old_statuses[old] += 1
        current = old
        field = bindings[owner]
        if (field.get("source_identity"), field.get("source_field_key")) != owner:
            raise ValueError("CURRENT_RECOVERY_EXACT_OWNER_INVALID")
        count = field.get("live_non_null_values_observed", 0)
        if type(count) is not int or count < 0:
            raise ValueError("CURRENT_RECOVERY_VALUE_COUNT_INVALID")
        if field.get("terminal_profile_observed_at"):
            types = field.get("live_observed_type_counts", {})
            if (
                field.get("evidence_kind") != "live_bounded_field_profile"
                or count <= 0
                or any(type(n) is not int or n < 0 for n in types.values())
                or sum(n for key, n in types.items() if key != "null") != count
                or not any(
                    ref.get("artifact") == "terminal-recovery/recovery-evidence.json"
                    and ref.get("source_identity") == owner[0]
                    and ref.get("record_sha256") == field.get("binding_evidence_sha256")
                    for ref in field.get("evidence_refs", [])
                )
            ):
                raise ValueError("CURRENT_RECOVERY_VALUE_RECEIPT_INVALID")
            current = "non_null_values_profiled"
            if current != old:
                corrections.append(
                    {
                        "source_identity": owner[0],
                        "source_field_key": owner[1],
                        "prior_status": old,
                        "status": current,
                        "observed_at": field["terminal_profile_observed_at"],
                        "record_sha256": field["binding_evidence_sha256"],
                    }
                )
        statuses[current] += 1
    if (
        len(seen) != historical_counts["target_fields"]
        or dict(old_statuses) != historical_counts["field_statuses"]
    ):
        raise ValueError("CURRENT_RECOVERY_HISTORICAL_COVERAGE_INVALID")
    return {
        "version": "source-foundation-current-recovery/1",
        "target_fields": len(seen),
        "field_statuses": dict(statuses),
        "historical_field_statuses": dict(old_statuses),
        "corrections": corrections,
        "corrected_fields": len(corrections),
        "scope": "latest_retained_target_evidence_not_current_source_or_semantic_approval",
        "semantic_auto_promoted": False,
    }
