"""Combine validated source-layer evidence; no network or automatic semantic promotion."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import tempfile
from collections import Counter
from pathlib import Path

from cpdi_contracts import canonical_json_hash
from releases.native_stack_r1.source_foundation_acceptance import (
    acceptance_summary,
    artifact_record,
    digest,
    exact_coverage,
    mapping_projection_index,
    readiness,
    rows,
    write_rows,
)
from releases.native_stack_r1.source_foundation_graph import build_graph
from releases.native_stack_r1.source_foundation_plan import assignments
from releases.native_stack_r1.source_foundation_review_registry import ReviewRegistry, load_reviews
from releases.native_stack_r1.source_foundation_schemas import build_schemas
from releases.native_stack_r1.source_foundation_supplemental import _safe_text
from releases.native_stack_r1.source_foundation_verify import verify_component
from releases.native_stack_r1.verify_source_graph import verify as verify_source_graph

COMPONENTS = ("socrata", "supplemental", "geospatial", "live-socrata")
LIVE_ASSIGNMENT_IDS = (
    "3mr9-57sy",
    "5gmy-ge7j",
    "64r8-vxxz",
    "7ukm-gc2c",
    "qyik-pnfk",
    "r2ve-zvce",
    "tq63-itzr",
)


def current_resources(data: Path):
    seen = set()
    projections = mapping_projection_index(data / "ontology-mappings.json")
    for filename in (
        "socrata-public-metadata-registry.jsonl.gz",
        "external-metadata-registry.jsonl.gz",
    ):
        for record in rows(data / filename):
            socrata = filename.startswith("socrata-")
            identity = (
                f"www.datos.gov.co:{record['external_id']}"
                if socrata
                else f"{record['source_system_id']}:{record['external_id']}"
            )
            if identity in seen:
                raise ValueError("FOUNDATION_DUPLICATE_CURRENT_RESOURCE")
            seen.add(identity)
            source = record.get("source_metadata", {})
            columns = source.get("literal", {}).get("socrata_view", {}).get("columns", [])
            keys = [
                column["fieldName"]
                for column in columns
                if isinstance(column.get("fieldName"), str) and column["fieldName"]
            ]
            if len(set(keys)) != len(keys):
                raise ValueError("FOUNDATION_DUPLICATE_DECLARED_FIELD")
            yield {
                "source_identity": identity,
                "source_system_id": record["source_system_id"],
                "catalog_record_sha256": canonical_json_hash(record),
                "resource_kind": record.get("resource_kind", "unknown"),
                "title_untrusted": record.get("title_untrusted", ""),
                "current_inventory_present": True,
                "locator_sha256": [hashlib.sha256(record["canonical_url"].encode()).hexdigest()]
                if record.get("canonical_url")
                else [],
                "field_keys": sorted(keys),
                "access_status": "not_verified_in_this_batch",
                "structure_status": "not_bound",
                "current_revision_verified": False,
                "source_revision_sha256": None,
                "verified_evidence_sha256": [canonical_json_hash(record)],
                "evidence_refs": [],
                "existing_projection_ids": projections.get(identity, []),
            }


def _component_rows(root: Path, manifest: dict):
    filename = manifest["resource_ledger_filename"]
    if filename not in manifest["artifacts"]:
        raise ValueError("FOUNDATION_RESOURCE_LEDGER_NOT_VERIFIED")
    for record in rows(root / filename):
        yield filename, record
    orphan_name = manifest.get("historical_orphan_resource_ledger_filename")
    if orphan_name:
        if orphan_name not in manifest["artifacts"]:
            raise ValueError("FOUNDATION_ORPHAN_LEDGER_NOT_VERIFIED")
        for record in rows(root / orphan_name):
            yield orphan_name, record


def _attach(resource: dict, row: dict, component: str, filename: str):
    resource["evidence_refs"].append(
        {
            "component": component,
            "artifact": f"{component}/{filename}",
            "source_identity": row["source_identity"],
            "record_sha256": canonical_json_hash(row),
        }
    )
    resource["verified_evidence_sha256"].append(canonical_json_hash(row))


def _attach_title_claims(resource: dict, record: dict, component: str, filename: str):
    """Propagate exact safe title claims, never choose among conflicting literals.

    An existing current-catalog title keeps its explicit revision authority.
    Alternate/translated titles and IDNos are not title fallbacks. Provenance
    points into the already hashed component record, without copying raw metadata.
    """
    candidates = [("title_untrusted", record.get("title_untrusted"))]
    claims = record.get("source_claims")
    if isinstance(claims, list):
        for index, claim in enumerate(claims):
            if not isinstance(claim, dict):
                continue
            candidates.append(
                (f"source_claims/{index}/title_untrusted", claim.get("title_untrusted"))
            )
            statements = claim.get("study_title_claims")
            if isinstance(statements, list):
                for position, statement in enumerate(statements):
                    if isinstance(statement, dict) and statement.get("path") == (
                        "metadata.study_desc.title_statement.title"
                    ):
                        candidates.append(
                            (
                                f"source_claims/{index}/study_title_claims/{position}/value_untrusted",
                                statement.get("value_untrusted"),
                            )
                        )
    safe = [
        (pointer, value)
        for pointer, value in candidates
        if _safe_text(value, limit=4096) is not None and len(value) <= 4096
    ]
    if not safe:
        return
    retained = resource.setdefault("title_source_claims", [])
    record_hash = canonical_json_hash(record)
    for pointer, value in safe:
        claim = {
            "value_untrusted": value,
            "component": component,
            "artifact": f"{component}/{filename}",
            "record_sha256": record_hash,
            "pointer": pointer,
        }
        if claim not in retained:
            retained.append(claim)
    titles = {claim["value_untrusted"] for claim in retained}
    if resource["current_inventory_present"] and resource.get("title_untrusted"):
        resource["title_resolution"] = "current_catalog_title_preserved"
        resource["title_claims_ambiguous"] = len(titles | {resource["title_untrusted"]}) > 1
        return
    resource["title_claims_ambiguous"] = len(titles) > 1
    resource["title_untrusted"] = next(iter(titles)) if len(titles) == 1 else ""
    resource["title_resolution"] = (
        "unambiguous_source_claim" if len(titles) == 1 else "ambiguous_source_claims"
    )


def _is_live_component(name: str) -> bool:
    return name == "live-socrata" or re.fullmatch(r"gap-profiles/batch-\d{4}", name) is not None


def gap_components(output: Path) -> tuple[list[str], dict]:
    """Only consume finished, exact-assignment batches; pending work stays visible."""
    path = output / "gap-profiles" / "assignment.json"
    if not path.exists():
        return [], {}
    assignment = json.loads(path.read_text())
    assignment_hash = assignment.pop("assignment_sha256")
    if canonical_json_hash(assignment) != assignment_hash:
        raise ValueError("FOUNDATION_GAP_ASSIGNMENT_HASH_MISMATCH")
    progress_path = output / "gap-profiles" / "progress.json"
    committed = None
    if progress_path.exists():
        progress = json.loads(progress_path.read_text())
        if progress["assignment_sha256"] != assignment_hash:
            raise ValueError("FOUNDATION_GAP_PROGRESS_ASSIGNMENT_MISMATCH")
        committed = {
            item["component"]: item["manifest_sha256"] for item in progress["completed_batches"]
        }
        if len(committed) != len(progress["completed_batches"]):
            raise ValueError("FOUNDATION_GAP_DUPLICATE_COMMITTED_BATCH")
    components, pending, assigned = [], [], []
    for batch in assignment["batches"]:
        name = "gap-profiles/" + batch["component"]
        if not _is_live_component(name):
            raise ValueError("FOUNDATION_GAP_COMPONENT_PATH_INVALID")
        expected = ["www.datos.gov.co:" + key for key in batch["dataset_ids"]]
        assigned.extend(expected)
        if committed is not None and batch["component"] not in committed:
            pending.extend(expected)
            continue
        manifest_path = output / name / "manifest.json"
        if not manifest_path.exists():
            pending.extend(expected)
            continue
        manifest = json.loads(manifest_path.read_text())
        if committed is not None and digest(manifest_path) != committed[batch["component"]]:
            raise ValueError("FOUNDATION_GAP_COMMITTED_BATCH_HASH_MISMATCH")
        verify_component(output / name)
        observed = [row["source_identity"] for _, row in _component_rows(output / name, manifest)]
        if exact_coverage(expected, observed)["status"] != "pass":
            raise ValueError("FOUNDATION_GAP_BATCH_COVERAGE_FAILED")
        if manifest.get("coverage", {}).get("remaining", 0) or manifest.get("counts", {}).get(
            "extension_pending", 0
        ):
            pending.extend(expected)
            continue
        components.append(name)
    if exact_coverage(assignment["parents"].keys(), assigned)["status"] != "pass":
        raise ValueError("FOUNDATION_GAP_ASSIGNMENT_COVERAGE_FAILED")
    return components, {
        "assignment_sha256": assignment_hash,
        "assignment_file_sha256": digest(path),
        "target_field_count": assignment["target_field_count"],
        "target_resource_count": assignment["target_resource_count"],
        "completed_batches": len(components),
        "pending_resource_count": len(pending),
    }


def field_evidence(output: Path, resources: dict, manifests: dict) -> dict:
    """Bind exact API keys to evidence, accepting both witnessed legacy encodings.

    No case folding, labels, edit distance or semantic inference is permitted.
    Old candidate IDs/hashes remain untouched in the worker's provenance ledger.
    """
    bindings = {}
    filename = "source-field-ledger.jsonl.gz"
    if filename not in manifests["socrata"]["artifacts"]:
        raise ValueError("FOUNDATION_SOURCE_FIELD_LEDGER_MISSING")
    if filename in manifests["socrata"]["artifacts"]:
        for field in rows(output / "socrata" / filename):
            if field.get("current_field_present") is not True:
                continue
            identity = field["source_identity"]
            key = field["api_field_name"]
            if identity not in resources or key not in resources[identity]["field_keys"]:
                raise ValueError("FOUNDATION_FIELD_OUTSIDE_CURRENT_SCHEMA")
            canonical = hashlib.sha256(key.encode()).hexdigest()
            if field["source_field_key_sha256"] != canonical:
                raise ValueError("FOUNDATION_CURRENT_FIELD_HASH_INVALID")
            if field["catalog_record_sha256"] != resources[identity]["catalog_record_sha256"]:
                raise ValueError("FOUNDATION_FIELD_CATALOG_HASH_MISMATCH")
            historical = field.get("historical_evidence_available") is True
            if historical:
                legacy = field.get("historical_source_field_key_sha256") or canonical
                quoted = hashlib.sha256(json.dumps(key, ensure_ascii=False).encode()).hexdigest()
                if legacy not in {canonical, quoted}:
                    raise ValueError("FOUNDATION_LEGACY_KEY_PREIMAGE_INVALID")
            field_identity = (identity, key)
            if field_identity in bindings:
                raise ValueError("FOUNDATION_DUPLICATE_CURRENT_FIELD_BINDING")
            bindings[field_identity] = {
                "binding_evidence_sha256": canonical_json_hash(field),
                "evidence_kind": "exact_legacy_field_profile" if historical else "declaration_only",
                "historical_evidence_available": historical,
                "historical_source_field_key_sha256": field.get(
                    "historical_source_field_key_sha256"
                ),
                "observed_type": field.get("observed_type"),
                "observed_type_counts": field.get("observed_type_counts", {}),
                "sample_rows_observed": field.get("row_sample_count"),
                "declared_type": field.get("declared_type"),
                "evidence_refs": [
                    {
                        "artifact": f"socrata/{filename}",
                        "field_id": field["field_id"],
                        "record_sha256": canonical_json_hash(field),
                    }
                ],
            }
    expected_keys = {
        (identity, key)
        for identity, resource in resources.items()
        if identity.startswith("www.datos.gov.co:") and resource["current_inventory_present"]
        for key in resource["field_keys"]
    }
    if set(bindings) != expected_keys:
        raise ValueError("FOUNDATION_DECLARED_FIELD_COVERAGE_INCOMPLETE")
    live_name = "value-profiles.jsonl.gz"
    for component, manifest in manifests.items():
        if not _is_live_component(component) or live_name not in manifest["artifacts"]:
            continue
        checkpoint_path = output / component / "checkpoint.json"
        checkpoint = json.loads(checkpoint_path.read_text()) if checkpoint_path.exists() else {}
        for profile in rows(output / component / live_name):
            identity = profile["source_identity"]
            metadata = profile.get("identity_recheck", profile.get("metadata_after", {}))
            metadata_hash = metadata.get("response", {}).get("body_sha256")
            observed_at = next(
                (
                    attempt["finished_at"]
                    for attempt in reversed(
                        checkpoint.get("datasets", {})
                        .get(profile["dataset_id"], {})
                        .get("attempts", [])
                    )
                    if attempt.get("status") == "succeeded"
                    and attempt.get("stage") in {"metadata_after", "metadata_identity_recheck"}
                    and attempt.get("body_sha256") == metadata_hash
                ),
                None,
            )
            if identity in resources:
                resources[identity]["source_revision_observed_at"] = observed_at
                resources[identity]["source_revision_observation_body_sha256"] = metadata_hash
                resources[identity]["source_revision_marker_sha256"] = metadata.get(
                    "revision", {}
                ).get("revision_sha256")
                resources[identity]["source_revision_recheck_basis"] = (
                    "recorded_source_revision_markers_and_schema"
                )
                count = profile.get(
                    "recovered_count_observation", profile.get("count_observation", {})
                )
                count_at = next(
                    (
                        attempt["finished_at"]
                        for attempt in reversed(
                            checkpoint.get("datasets", {})
                            .get(profile["dataset_id"], {})
                            .get("attempts", [])
                        )
                        if attempt.get("status") == "succeeded"
                        and attempt.get("stage", "").startswith("count")
                        and attempt.get("body_sha256") == count.get("body_sha256")
                    ),
                    None,
                )
                resources[identity]["row_count_observation"] = {
                    "row_count": count.get("row_count"),
                    "source": count.get("source"),
                    "body_sha256": count.get("body_sha256"),
                    "observed_at": count_at,
                    "source_native_receipt_verified": count_at is not None,
                    "scope": "at_source_query_time_only",
                }
                resources[identity]["bounded_sample_coverage"] = {
                    "physical_windows": len(
                        {window["request_sha256"] for window in profile["sample_windows"]}
                    ),
                    "rows_per_window_limit": profile.get("sample_window_limit"),
                    "targeted_non_null_windows": len(profile.get("targeted_sample_windows", [])),
                    "full_scan": False,
                    "warnings": profile.get("warnings", []),
                }
            if profile.get("sparse_recovery_contract_sha256") and profile[
                "sparse_recovery_contract_sha256"
            ] != digest(output / "gap-profiles/sparse-recovery-contract.json"):
                raise ValueError("FOUNDATION_SPARSE_RECOVERY_CONTRACT_MISMATCH")
            identity = profile["source_identity"]
            if identity not in resources:
                raise ValueError("FOUNDATION_LIVE_FIELD_OWNER_MISSING")
            aggregates, counts, seen, presence = {}, Counter(), set(), {}
            for window in [*profile["sample_windows"], *profile.get("targeted_sample_windows", [])]:
                if window["request_sha256"] in seen:
                    continue
                seen.add(window["request_sha256"])
                for field in window["field_profiles"]:
                    key = field["field_name"]
                    if key not in resources[identity]["field_keys"]:
                        continue  # system fields are not user dataset columns
                    aggregates.setdefault(key, Counter()).update(field["typecounts"])
                    counts[key] += field["sample_count"]
                    if "present_count" in field:
                        presence.setdefault(key, Counter()).update(
                            {
                                label: field[label]
                                for label in (
                                    "present_count",
                                    "absent_count",
                                    "explicit_null_count",
                                    "non_null_count",
                                )
                            }
                        )
            for key, types in aggregates.items():
                entry = bindings.setdefault((identity, key), {"evidence_refs": []})
                if counts[key] == 0:
                    entry["live_empty_sample_confirmed"] = True
                    entry["evidence_refs"].append(
                        {
                            "artifact": f"{component}/{live_name}",
                            "source_identity": identity,
                            "record_sha256": canonical_json_hash(profile),
                        }
                    )
                    continue
                non_null = sum(count for kind, count in types.items() if kind != "null")
                kind = "live_bounded_field_profile" if non_null else "live_bounded_presence_only"
                # A currently absent value does not erase usable historical evidence.
                if non_null == 0 and entry.get("historical_evidence_available"):
                    kind = entry["evidence_kind"]
                entry.update(
                    {
                        "binding_evidence_sha256": canonical_json_hash(profile),
                        "evidence_kind": kind,
                        "live_observed_type_counts": dict(types),
                        "live_sample_occurrences": counts[key],
                        "live_metadata_revision_stable": profile["metadata_revision_stable"],
                        "live_presence_counts": dict(presence.get(key, {})),
                        "live_non_null_values_observed": non_null,
                        "live_sampling_strategy": (
                            "bounded_plus_targeted_non_null_not_representative"
                            if any(
                                w["source_field_key"] == key
                                for w in profile.get("targeted_sample_windows", [])
                            )
                            else "bounded_start_middle_tail"
                        ),
                    }
                )
                entry["evidence_refs"].append(
                    {
                        "artifact": f"{component}/{live_name}",
                        "source_identity": identity,
                        "record_sha256": canonical_json_hash(profile),
                    }
                )
            for window in profile.get("targeted_sample_windows", []):
                key = window["source_field_key"]
                entry = bindings.get((identity, key))
                if entry is None or window["sample_count"] != 0:
                    continue
                entry["empty_non_null_query"] = {
                    "request_sha256": window["request_sha256"],
                    "body_sha256": window["body_sha256"],
                    "observed_at": window["observed_at"],
                    "scope": "filtered_endpoint_query_at_recorded_time_only",
                    "total_rows": None,
                    "null_count": None,
                }
                if not entry.get("historical_evidence_available") and not entry.get(
                    "live_non_null_values_observed"
                ):
                    entry["evidence_kind"] = "source_native_empty_non_null_query"
                    entry["binding_evidence_sha256"] = canonical_json_hash(profile)
            for part in profile.get("global_presence", []):
                stage_prefix = (
                    "count"
                    if part["method"] == "entailed_by_fresh_zero_row_count"
                    else "missing_field_presence"
                )
                observed_at = next(
                    (
                        attempt["finished_at"]
                        for attempt in reversed(
                            checkpoint.get("datasets", {})
                            .get(profile["dataset_id"], {})
                            .get("attempts", [])
                        )
                        if attempt.get("status") == "succeeded"
                        and attempt.get("stage", "").startswith(stage_prefix)
                        and attempt.get("body_sha256") == part["body_sha256"]
                    ),
                    None,
                )
                if observed_at is None:
                    raise ValueError("FOUNDATION_NATIVE_PRESENCE_TIMESTAMP_MISSING")
                for field in part["fields"]:
                    entry = bindings.get((identity, field["name"]))
                    if entry is None:
                        continue
                    entry["source_native_presence"] = {
                        "total_rows": part["total_rows"],
                        "non_null_count": field["non_null_count"],
                        "null_count": field["null_count"],
                        "observed_at": observed_at,
                        "receipt_derived_at": part.get("derived_at", part["observed_at"]),
                        "body_sha256": part["body_sha256"],
                        "method": part["method"],
                        "scope": "source_query_time_not_all_revisions",
                    }
                    if field["non_null_count"] == 0 and not entry.get(
                        "historical_evidence_available"
                    ):
                        entry["evidence_kind"] = "source_native_zero_non_null_count"
                        entry["binding_evidence_sha256"] = canonical_json_hash(profile)
    return bindings


def build(data: Path, output: Path, *, live_assignment_ids=LIVE_ASSIGNMENT_IDS) -> dict:
    """Require all four completed worker bundles, even when their results are partial."""
    manifests, validation = {}, {}
    enrichments = {}
    for name in (
        "siep-mapping",
        "join-validation",
        "geospatial-values",
        "siep-values",
        "terminal-recovery",
        "semantic-contracts",
        "coverage-matrix",
    ):
        directory = output / name
        if not (directory / "manifest.json").exists():
            continue
        receipt = verify_component(directory)
        enrichment = json.loads((directory / "manifest.json").read_text())
        enrichments[name] = {
            "manifest_sha256": receipt["manifest_sha256"],
            "manifest_path": f"{name}/manifest.json",
            "counts": enrichment.get("counts", enrichment.get("coverage", {})),
            "reported_status": enrichment.get(
                "status", enrichment.get("readiness", {}).get("status")
            ),
            "validation_scope": receipt["validation_scope"],
            "basis": "pinned_component_evidence_not_whole_source_semantic_approval",
            "semantic_auto_promoted": False,
        }
    extra_components, gap_summary = gap_components(output)
    gap_receipt = None
    historical_gap_rows = []
    if extra_components:
        # Freeze the exact prefix admitted by the specialized evidence checks.
        from releases.native_stack_r1.verify_source_gap_profiles import verify

        with tempfile.TemporaryDirectory(prefix="cpdi-gap-summary-") as temporary:
            gap_receipt = verify(output, Path(temporary))
            historical_gap_rows = list(rows(Path(temporary) / "target-field-dispositions.jsonl.gz"))
        extra_components = list(gap_receipt["component_manifest_sha256"])
        gap_summary = gap_receipt["counts"]
    recovery_inputs = {
        name: digest(output / name)
        for name in ("gap-profiles/assignment.json", "gap-profiles/sparse-recovery-contract.json")
        if (output / name).exists()
    }
    components = (*COMPONENTS, *extra_components)
    for component in components:
        root = output / component
        validation[component] = verify_component(root)
        manifests[component] = json.loads((root / "manifest.json").read_text())
    if gap_receipt is not None:
        # Generic hashes prove integrity, not that counts and samples bind to
        # the requested fields. Enforce the independent receipt checks here.
        for component in extra_components:
            if (
                gap_receipt["component_manifest_sha256"].get(component)
                != validation[component]["manifest_sha256"]
            ):
                raise ValueError("FOUNDATION_GAP_VALIDATION_REVISION_MISMATCH")
    resources = {row["source_identity"]: row for row in current_resources(data)}
    expected_current = set(resources)
    current_by_system = Counter(r["source_system_id"] for r in resources.values())
    component_identities = {}
    schema_changes = []
    for component in components:
        manifest = manifests[component]
        filename = manifest["resource_ledger_filename"]
        ids = []

        for filename, record in _component_rows(output / component, manifest):
            identity = record["source_identity"]
            ids.append(identity)
            if identity not in resources:
                resources[identity] = {
                    "source_identity": identity,
                    "source_system_id": record.get("source_system_id")
                    or record.get("source_family")
                    or identity.split(":", 1)[0],
                    "catalog_record_sha256": record.get("catalog_record_sha256")
                    or canonical_json_hash(record),
                    "resource_kind": record.get("resource_kind")
                    or next(iter(record.get("normalized_resource_kinds", [])), "unknown"),
                    "title_untrusted": "",
                    "current_inventory_present": False,
                    "field_keys": [],
                    "access_status": "not_verified_in_this_batch",
                    "structure_status": "not_bound",
                    "current_revision_verified": False,
                    "source_revision_sha256": None,
                    "verified_evidence_sha256": [],
                    "evidence_refs": [],
                    "existing_projection_ids": [],
                }
            resource = resources[identity]
            if (
                component in {"socrata", "geospatial"}
                and identity in expected_current
                and record.get("catalog_record_sha256") != resource["catalog_record_sha256"]
            ):
                raise ValueError(f"FOUNDATION_COMPONENT_CATALOG_HASH_MISMATCH:{component}")
            _attach(resource, record, component, filename)
            _attach_title_claims(resource, record, component, filename)
            if component == "supplemental":
                resource["source_families"] = record.get("source_families", [])
                resource["source_claimed_kinds"] = record.get("normalized_resource_kinds", [])
                resource["supplemental_schema_summary"] = record.get("field_schema_summary", {})
                resource["historical_blocker_codes"] = record.get("blocker_codes", [])
                resource["locator_sha256"] = sorted(
                    set(resource.get("locator_sha256", []))
                    | {
                        hashlib.sha256(url.encode()).hexdigest()
                        for url in record.get("canonical_urls", [])
                    }
                )
                if not resource["current_inventory_present"] and record.get("blocker_codes"):
                    resource["access_status"] = "historical_blocker_not_rechecked"
            if component == "socrata":
                resource["structure_status"] = (
                    "historical_bound"
                    if record.get("structural_evidence_complete") is True
                    else "partial_or_missing_historical_binding"
                )
            if _is_live_component(component):
                resource["access_status"] = record.get("access_status", "not_verified")
                live_keys = record.get("field_keys", [])
                schema_matches = set(live_keys) == set(resource["field_keys"])
                resource["live_schema_matches_catalog"] = schema_matches
                resource["live_field_keys"] = sorted(live_keys)
                if not schema_matches and record.get("structure_status") == "fully_bound":
                    schema_changes.append(
                        {
                            "source_identity": identity,
                            "catalog_record_sha256": resource["catalog_record_sha256"],
                            "live_record_sha256": canonical_json_hash(record),
                            "live_metadata_body_sha256": record.get("catalog_record_sha256"),
                            "component": component,
                            "new_live_field_keys": sorted(
                                set(live_keys) - set(resource["field_keys"])
                            ),
                            "catalog_fields_not_in_live_schema": sorted(
                                set(resource["field_keys"]) - set(live_keys)
                            ),
                            "revision_stable": record.get("current_revision_verified") is True,
                            "review_required": True,
                            "auto_usable": False,
                            "disposition": (
                                "exact_schema_change_requires_catalog_and_mapping_reconciliation"
                            ),
                        }
                    )
                if record.get("structure_status") == "fully_bound" and schema_matches:
                    resource["structure_status"] = "fully_bound"
                resource["current_revision_verified"] = (
                    record.get("current_revision_verified") is True
                    and schema_matches
                    and record.get("response_identity_verified") is True
                )
                resource["source_revision_sha256"] = record.get("catalog_record_sha256")
                resource["response_identity_verified"] = record.get(
                    "response_identity_verified", False
                )
                resource["revision_verification_scope"] = "at_recorded_observation_time_only"
                resource["verified_evidence_sha256"].extend(
                    record.get("verified_evidence_sha256", [])
                )
        if len(ids) != len(set(ids)):
            raise ValueError(f"FOUNDATION_DUPLICATE_COMPONENT_IDENTITY:{component}")
        component_identities[component] = set(ids)

    socrata_expected = {
        identity for identity in expected_current if identity.startswith("www.datos.gov.co:")
    }
    external_expected = expected_current - socrata_expected
    coverage = {
        "assigned_live_socrata": exact_coverage(
            [f"www.datos.gov.co:{value}" for value in live_assignment_ids],
            sorted(component_identities["live-socrata"]),
        ),
        "current_socrata": exact_coverage(
            sorted(socrata_expected),
            sorted(component_identities["socrata"] & expected_current),
        ),
        "current_external": exact_coverage(
            sorted(external_expected),
            sorted(component_identities["geospatial"] & expected_current),
        ),
        "current_union": exact_coverage(
            sorted(expected_current),
            sorted(
                (component_identities["socrata"] | component_identities["geospatial"])
                & expected_current
            ),
        ),
    }
    if any(result["status"] != "pass" for result in coverage.values()):
        raise ValueError("FOUNDATION_CURRENT_RESOURCE_COVERAGE_FAILED")

    # Exact current API key ownership is independently re-derived from the input
    # inventory. Historical profiles bind separately; missing profiles do not
    # erase a declared field or turn it into an observed one.
    bindings = field_evidence(output, resources, manifests)
    # The verified map is keyed by exact inventory owner; carry that identity
    # into each value before terminal binding and current-counter validation.
    # Preserve any explicit identity so a contradictory payload is rejected.
    bindings = {
        (identity, key): {"source_identity": identity, "source_field_key": key, **binding}
        for (identity, key), binding in bindings.items()
    }
    from releases.native_stack_r1.source_foundation_terminal_bindings import bind_terminal_recovery

    bind_terminal_recovery(output, resources, bindings)
    current_gap_summary = None
    if gap_receipt is not None:
        from releases.native_stack_r1.source_foundation_recovery_current import (
            current_recovery_summary,
        )

        current_gap_summary = current_recovery_summary(historical_gap_rows, bindings, gap_summary)
    review_root = output / "semantic-reviews"
    if not review_root.resolve().is_relative_to(output.resolve()):
        raise ValueError("FOUNDATION_REVIEW_DIRECTORY_ESCAPE")
    review_registry = (
        load_reviews(review_root, resources) if review_root.exists() else ReviewRegistry({})
    )
    reviews, review_inputs = [], {}
    for entry in review_registry.reviews.values():
        resources[entry.source_identity] = entry.resource_for_readiness(
            resources[entry.source_identity]
        )
        reviews.append(entry.review)
        review_inputs[f"semantic-reviews/{entry.artifact_path}"] = entry.artifact_sha256
        review_inputs[f"semantic-reviews/{entry.evidence_file_path}"] = entry.evidence_file_sha256
        for receipt in entry.receipts:
            review_inputs[f"semantic-reviews/{receipt.path}"] = receipt.sha256
    reviews_by_id = {review["source_identity"]: review for review in reviews}
    fields = []
    for identity, resource in sorted(resources.items()):
        for key in resource["field_keys"]:
            fields.append(
                {
                    "source_identity": identity,
                    "source_field_key": key,
                    "source_field_key_sha256": hashlib.sha256(key.encode()).hexdigest(),
                    "binding_evidence_sha256": resource["catalog_record_sha256"],
                    "evidence_kind": "exact_api_declaration_not_semantic_approval",
                    "auto_usable": False,
                    **bindings.get((identity, key), {}),
                }
            )
        resource["verified_evidence_sha256"] = sorted(set(resource["verified_evidence_sha256"]))
        resource.update(readiness(resource, reviews_by_id.get(identity)))
    ordered = [resources[key] for key in sorted(resources)]
    summary = acceptance_summary(ordered, reviews)
    batch_plan = assignments(ordered)
    output.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="foundation-build-", dir=output) as temporary:
        stage = Path(temporary)
        schemas = build_schemas(
            stage, output / "supplemental", manifests["supplemental"], set(resources)
        )
        write_rows(stage / "resources.jsonl.gz", ordered)
        write_rows(stage / "field-ownership.jsonl.gz", fields)
        write_rows(stage / "live-schema-drift.jsonl.gz", schema_changes)
        write_rows(stage / "next-batches.jsonl.gz", batch_plan)
        (stage / "validation.json").write_text(
            json.dumps({"components": validation, "exact_coverage": coverage}, indent=2) + "\n"
        )
        relations_name = "relation-ledger.jsonl.gz"
        relation_rows = (
            rows(output / "supplemental" / relations_name)
            if relations_name in manifests["supplemental"]["artifacts"]
            else ()
        )
        artifacts = build_graph(
            stage,
            ordered,
            fields,
            schema_bindings=rows(stage / "resource-schema-bindings.jsonl.gz"),
            relations=relation_rows,
        )
        artifacts.update(schemas["artifacts"])
        graph_check = verify_source_graph(stage)
        graph_receipt = stage / "independent-graph-check.json"
        graph_receipt.write_text(json.dumps(graph_check, indent=2) + "\n")
        artifacts[graph_receipt.name] = artifact_record(graph_receipt)
        field_receipt = output / "independent-field-links.json"
        if field_receipt.exists():
            receipt = json.loads(field_receipt.read_text())
            if receipt.get("status") != "pass" or receipt["input_sha256"][
                "reconciled_fields"
            ] != digest(output / "socrata" / "source-field-ledger.jsonl.gz"):
                raise ValueError("FOUNDATION_INDEPENDENT_FIELD_RECEIPT_STALE")
            (stage / field_receipt.name).write_text(json.dumps(receipt, indent=2) + "\n")
            artifacts[field_receipt.name] = artifact_record(stage / field_receipt.name)
        artifacts.update(
            {
                name: artifact_record(stage / name)
                for name in (
                    "resources.jsonl.gz",
                    "field-ownership.jsonl.gz",
                    "live-schema-drift.jsonl.gz",
                    "next-batches.jsonl.gz",
                    "validation.json",
                )
            }
        )
        manifest = {
            "version": "source-foundation/1",
            "resource_ledger_filename": "resources.jsonl.gz",
            "source_identity_key": "source_identity",
            "input_sha256": {
                name: digest(data / name)
                for name in (
                    "socrata-public-metadata-registry.jsonl.gz",
                    "external-metadata-registry.jsonl.gz",
                    "ontology-mappings.json",
                )
            },
            "component_manifest_sha256": {
                component: value["manifest_sha256"] for component, value in validation.items()
            },
            "review_input_sha256": review_inputs,
            "recovery_input_sha256": recovery_inputs,
            "enrichment_manifest_sha256": {
                name: item["manifest_sha256"] for name, item in enrichments.items()
            },
            "artifacts": artifacts,
            "counts": {
                **summary,
                "current_inventory_records": len(expected_current),
                "additional_evidence_resource_records": len(resources) - len(expected_current),
                "current_inventory_source_systems": dict(current_by_system),
                "exact_api_field_ownerships": len(fields),
                "field_evidence_kinds": dict(Counter(r["evidence_kind"] for r in fields)),
                "missing_field_recovery": gap_summary,
                "current_field_recovery": current_gap_summary,
                "source_evidence_enrichments": enrichments,
                "validated_whole_resource_reviews": len(reviews),
                "live_schema_changed_resources": len(schema_changes),
                "new_live_field_declarations": sum(
                    len(row["new_live_field_keys"]) for row in schema_changes
                ),
                "catalog_fields_missing_from_live_schemas": sum(
                    len(row["catalog_fields_not_in_live_schema"]) for row in schema_changes
                ),
                "supplemental_schemas": schemas["counts"],
                "source_claimed_resource_kinds": dict(Counter(r["resource_kind"] for r in ordered)),
                "planned_batches_not_executed": len(batch_plan),
                "next_actions": dict(Counter(batch["phase"] for batch in batch_plan)),
                "existing_scoped_dataset_projections": sum(
                    bool(row["existing_projection_ids"]) for row in ordered
                ),
            },
            "component_counts": {
                component: value.get("counts", {}) for component, value in manifests.items()
            },
            "accounting_validation": "pass",
            "raw_rows_retained": False,
            "semantic_auto_promoted": False,
            "whole_inventory_freshly_sampled": False,
        }
        (stage / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
        verify_component(stage)
        for component, verified in validation.items():
            if digest(output / component / "manifest.json") != verified["manifest_sha256"]:
                raise ValueError("FOUNDATION_COMPONENT_CHANGED_DURING_BUILD")
        for name, expected in {**review_inputs, **recovery_inputs}.items():
            if digest(output / name) != expected:
                raise ValueError("FOUNDATION_REVIEW_CHANGED_DURING_BUILD")
        for name, item in enrichments.items():
            if digest(output / name / "manifest.json") != item["manifest_sha256"]:
                raise ValueError("FOUNDATION_ENRICHMENT_CHANGED_DURING_BUILD")
        # Publish the manifest last: readers reject any interrupted revision.
        for path in sorted(stage.iterdir(), key=lambda path: path.name == "manifest.json"):
            path.replace(output / path.name)
    return manifest


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(build(args.data, args.output), indent=2))
