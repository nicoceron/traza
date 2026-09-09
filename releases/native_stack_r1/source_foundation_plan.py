"""Deterministic bounded follow-up assignments, without starting a daemon."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Mapping

from cpdi_contracts import canonical_json_hash


def next_action(resource: Mapping) -> str:
    if resource.get("whole_resource_usable") is True:
        return "revision_monitor_on_next_use"
    if resource.get("resource_kind") in {
        "geonetwork_dataset",
        "geonetwork_service",
        "arcgis_service",
        "geoservice",
        "metadata_record",
        "locator",
        "documentation_locator",
        "sdmx_catalog",
        "population_certificate_catalog",
        "technical_library_catalog",
        "statistical_operation_metadata",
        "nada_study",
        "geoservice_wms",
        "geoservice_wmts",
        "seed",
        "unknown",
    }:
        return "resolve_distributions_and_scope"
    if resource.get("access_status") in {"blocked", "historical_blocker_not_rechecked"}:
        return "resolve_access_blocker"
    schema = resource.get("supplemental_schema_summary", {})
    if schema.get("metadata_declared_observations", 0) or schema.get(
        "observed_sample_profile_observations", 0
    ):
        return "inspect_retained_structure_then_validate_revision"
    if resource.get("structure_status") not in {"fully_bound", "historical_bound"}:
        return "bounded_field_profile"
    if resource.get("current_revision_verified") is not True:
        return "check_revision_then_reuse_or_refresh_profile"
    return "review_semantics_and_test_mapping"


def assignments(resources: Iterable[Mapping], *, batch_size: int = 64) -> list[dict]:
    if type(batch_size) is not int or not 1 <= batch_size <= 128:
        raise ValueError("FOUNDATION_BATCH_SIZE_INVALID")
    groups, seen = defaultdict(list), set()
    for resource in resources:
        identity = resource["source_identity"]
        if identity in seen:
            raise ValueError("FOUNDATION_PLAN_DUPLICATE_RESOURCE")
        seen.add(identity)
        phase = next_action(resource)
        # Grouping is operational/source-family grouping, not a semantic assertion.
        family = resource["source_system_id"]
        groups[(phase, family)].append(
            {
                "source_identity": identity,
                "catalog_record_sha256": resource["catalog_record_sha256"],
                "prior_evidence_refs": resource.get("evidence_refs", []),
            }
        )
    result = []
    for (phase, family), members in sorted(groups.items()):
        members.sort(key=lambda row: row["source_identity"])
        for offset in range(0, len(members), batch_size):
            batch = members[offset : offset + batch_size]
            scope = {"phase": phase, "source_system_id": family, "members": batch}
            result.append(
                {
                    "assignment_id": f"foundation-batch:{canonical_json_hash(scope)}",
                    **scope,
                    "resource_count": len(batch),
                    "execution_status": "not_started",
                    "executor": "bounded_task_worker_not_background_service",
                    "limits": {
                        "concurrent_requests_per_host": 1,
                        "max_attempts_per_request": 2,
                        "max_sample_rows_per_window": 20,
                        "max_sample_windows": 3,
                        "max_response_bytes": 2_097_152,
                        "honor_retry_after": True,
                    },
                    "constraints": [
                        "verify assignment and prior receipts before requesting",
                        "no unreviewed host or credential-bearing URL requests",
                        "reuse successful evidence when revision is unchanged",
                        "metadata labels are not approved business semantics",
                        "cap event or source error is not a negative finding",
                        "checkpoint each request and remove raw scratch",
                        "no automatic source or entity merges",
                    ],
                }
            )
    return result
