"""Independent source-layer accounting and fail-closed semantic acceptance.

This module performs no network requests and no source-name inference. A worker
PASS is not semantic approval. Current-source acceptance is the default and is
bounded by ``recheck_by`` (at most 24 hours after the recorded observation).
That expiry governs claims about the current upstream source or retrieval of
new rows; it does not make an immutable, already-retained pinned snapshot or
report semantically false. Callers may explicitly use ``pinned_revision`` for
historical reuse of an otherwise valid pinned revision. Both modes preserve
the observation-time checks, and current-source use must still perform the
runtime recheck because the source may change inside the bounded window. See
docs/SOURCE_FOUNDATION_CONTRACT.md.
"""

from __future__ import annotations

import gzip
import hashlib
import json
import re
from collections import Counter
from collections.abc import Iterable, Mapping
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from cpdi_contracts import canonical_json_hash

SHA256 = re.compile(r"^[a-f0-9]{64}$")
SOURCE_OBSERVATION_KEYS = frozenset(
    {
        "source_revision_observed_at",
        "revision_verified_as_of",
        "source_revision_sha256",
        "field_set_sha256",
        "recheck_by",
        "runtime_recheck_required",
    }
)
# A review is a bounded semantic decision about one observed revision.  It is
# not a perpetual assertion that the upstream source remains unchanged.
REVIEW_MAX_AGE_SECONDS = 24 * 60 * 60
FRESHNESS_CURRENT_SOURCE = "current_source"
FRESHNESS_PINNED_REVISION = "pinned_revision"
FRESHNESS_SCOPES = frozenset({FRESHNESS_CURRENT_SOURCE, FRESHNESS_PINNED_REVISION})
SEMANTIC_ASPECTS = frozenset(
    {
        "observation_grain",
        "statistical_universe",
        "units_and_scales",
        "time_semantics",
        "geography_and_version",
        "identifier_schemes",
        "null_semantics",
        "join_contracts",
        "source_terms_and_privacy",
        "bounded_retrieval",
    }
)


def digest(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def rows(path: Path):
    with gzip.open(path, "rt", encoding="utf-8") as stream:
        for ordinal, line in enumerate(stream, 1):
            if not line.endswith("\n") or not line.strip():
                raise ValueError(f"FOUNDATION_JSONL_FRAMING:{path.name}:{ordinal}")
            value = json.loads(line)
            if not isinstance(value, dict):
                raise ValueError(f"FOUNDATION_JSONL_OBJECT:{path.name}:{ordinal}")
            yield value


def write_rows(path: Path, records: Iterable[dict]) -> int:
    count = 0
    with (
        path.open("wb") as raw,
        gzip.GzipFile(filename="", mode="wb", fileobj=raw, mtime=0) as compressed,
    ):
        for record in records:
            compressed.write(
                (json.dumps(record, ensure_ascii=False, sort_keys=True) + "\n").encode()
            )
            count += 1
    return count


def verify_artifact(root: Path, name: str, expected_sha256: str, expected_rows: int | None):
    """Never follow worker manifest paths outside their assigned evidence directory."""
    root = root.resolve()
    path = (root / name).resolve()
    if not path.is_relative_to(root) or path == root or not SHA256.fullmatch(expected_sha256):
        raise ValueError("FOUNDATION_ARTIFACT_REFERENCE_INVALID")
    if digest(path) != expected_sha256:
        raise ValueError(f"FOUNDATION_ARTIFACT_HASH_MISMATCH:{name}")
    if expected_rows is not None:
        if type(expected_rows) is not int or expected_rows < 0:
            raise ValueError("FOUNDATION_ARTIFACT_COUNT_INVALID")
        if sum(1 for _ in rows(path)) != expected_rows:
            raise ValueError(f"FOUNDATION_ARTIFACT_COUNT_MISMATCH:{name}")
    return path


def exact_coverage(expected: Iterable[str], observed: Iterable[str]) -> dict:
    """Fail on omissions, extras and duplicate worker output; never set-coalesce."""
    expected_counts, observed_counts = Counter(expected), Counter(observed)
    if any(count != 1 for count in expected_counts.values()):
        raise ValueError("FOUNDATION_DUPLICATE_EXPECTED_IDENTITY")
    missing = sorted(expected_counts.keys() - observed_counts.keys())
    unexpected = sorted(observed_counts.keys() - expected_counts.keys())
    duplicates = sorted(key for key, count in observed_counts.items() if count != 1)
    return {
        "status": "pass" if not (missing or unexpected or duplicates) else "fail",
        "expected": len(expected_counts),
        "observed": sum(observed_counts.values()),
        "missing": missing,
        "unexpected": unexpected,
        "duplicates": duplicates,
    }


def _evidence_valid(value: Any) -> bool:
    return (
        isinstance(value, list)
        and bool(value)
        and all(isinstance(item, str) and SHA256.fullmatch(item) for item in value)
    )


def _parse_utc_timestamp(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value:
        return None
    normalized = value[:-1] + "+00:00" if value.endswith("Z") else value
    try:
        parsed = datetime.fromisoformat(normalized)
    except ValueError:
        return None
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        return None
    return parsed.astimezone(UTC)


def _acceptance_as_of(value: datetime | str | None) -> datetime | None:
    if value is None:
        return datetime.now(UTC)
    if isinstance(value, datetime):
        if value.tzinfo is None or value.utcoffset() is None:
            return None
        return value.astimezone(UTC)
    return _parse_utc_timestamp(value)


def review_observation_errors(
    resource: Mapping,
    review: Mapping | None,
    *,
    as_of: datetime | str | None = None,
    freshness_scope: str = FRESHNESS_CURRENT_SOURCE,
) -> list[str]:
    """Require a bounded, revision-pinned source observation for a review.

    ``source_revision_observed_at`` and ``revision_verified_as_of`` deliberately
    describe the same source observation.  ``recheck_by`` is mandatory and
    capped at 24 hours after that observation.  This is an offline freshness
    gate: it does not refetch a catalog or claim that a frozen checkpoint is
    current forever.  In ``current_source`` mode, expiry blocks a current
    source/new-row claim.  In explicit ``pinned_revision`` mode, expiry does
    not invalidate historical reuse of the retained immutable revision. The
    source may change inside the window, so callers must honor the explicit
    runtime recheck requirement before live use.
    """

    if freshness_scope not in FRESHNESS_SCOPES:
        return ["review_freshness_scope_invalid"]
    if review is None:
        return []
    observation = review.get("source_observation")
    if not isinstance(observation, Mapping) or set(observation) != SOURCE_OBSERVATION_KEYS:
        return ["review_source_observation_missing"]
    evaluation_time = _acceptance_as_of(as_of)
    if evaluation_time is None:
        return ["review_evaluation_time_invalid"]
    observed_at = _parse_utc_timestamp(observation.get("source_revision_observed_at"))
    verified_as_of = _parse_utc_timestamp(observation.get("revision_verified_as_of"))
    recheck_by = _parse_utc_timestamp(observation.get("recheck_by"))
    if observed_at is None or verified_as_of is None or recheck_by is None:
        return ["review_source_observation_timestamp_invalid"]
    errors: list[str] = []
    resource_observed_at = _parse_utc_timestamp(resource.get("source_revision_observed_at"))
    if resource_observed_at is None:
        errors.append("resource_source_revision_observation_missing")
    elif resource_observed_at != observed_at:
        errors.append("review_source_observation_timestamp_mismatch")
    if resource.get("revision_verification_scope") != "at_recorded_observation_time_only":
        errors.append("resource_revision_verification_scope_invalid")
    if resource.get("response_identity_verified") is not True:
        errors.append("resource_response_identity_unverified")
    if verified_as_of != observed_at:
        errors.append("review_source_revision_verification_as_of_mismatch")
    revision = resource.get("source_revision_sha256")
    if observation.get("source_revision_sha256") != revision or observation.get(
        "source_revision_sha256"
    ) != review.get("source_revision_sha256"):
        errors.append("review_source_observation_revision_mismatch")
    field_keys = resource.get("field_keys")
    expected_field_set = (
        canonical_json_hash(sorted(field_keys)) if isinstance(field_keys, list) else None
    )
    if expected_field_set is None or observation.get("field_set_sha256") != expected_field_set:
        errors.append("review_source_observation_field_set_mismatch")
    if observation.get("runtime_recheck_required") is not True:
        errors.append("review_runtime_recheck_required")
    if recheck_by <= observed_at:
        errors.append("review_source_observation_recheck_invalid")
    elif recheck_by > observed_at + timedelta(seconds=REVIEW_MAX_AGE_SECONDS):
        errors.append("review_source_observation_expiry_unbounded")
    if evaluation_time < observed_at:
        errors.append("review_source_observation_in_future")
    elif freshness_scope == FRESHNESS_CURRENT_SOURCE and evaluation_time >= recheck_by:
        errors.append("review_source_observation_expired")
    return sorted(set(errors))


def semantic_review_errors(
    resource: Mapping,
    review: Mapping | None,
    *,
    as_of: datetime | str | None = None,
    freshness_scope: str = FRESHNESS_CURRENT_SOURCE,
) -> list[str]:
    """Validate a whole-resource review, not a partial executable projection.

    Evidence hashes referenced here must also be present in the independent
    evidence index. A reviewed status string by itself never passes.
    """
    if review is None:
        return ["whole_resource_semantic_review_missing"]
    errors = review_observation_errors(
        resource,
        review,
        as_of=as_of,
        freshness_scope=freshness_scope,
    )
    if review.get("source_identity") != resource["source_identity"]:
        errors.append("review_identity_mismatch")
    if review.get("catalog_record_sha256") != resource["catalog_record_sha256"]:
        errors.append("review_catalog_revision_mismatch")
    revision = resource.get("source_revision_sha256")
    if (
        not isinstance(revision, str)
        or not SHA256.fullmatch(revision)
        or review.get("source_revision_sha256") != revision
    ):
        errors.append("review_source_revision_mismatch")
    if not review.get("reviewer") or review.get("scope") != "whole_resource":
        errors.append("whole_resource_review_required")
    if review.get("status") != "reviewed":
        errors.append("review_not_approved")
    if review.get("auto_create_canonical_entities") is not False:
        errors.append("canonical_entity_mutation_not_authorized")
    field_keys = resource.get("field_keys", [])
    dispositions = review.get("field_dispositions", [])
    if not isinstance(dispositions, list) or any(not isinstance(r, dict) for r in dispositions):
        errors.append("field_dispositions_invalid")
        dispositions = []
    coverage = exact_coverage(field_keys, (r.get("source_field_key", "") for r in dispositions))
    if coverage["status"] != "pass":
        errors.append("review_field_coverage_incomplete")
    for item in dispositions:
        if (
            item.get("disposition") not in {"mapped", "excluded_with_reason"}
            or not item.get("rule")
            or not _evidence_valid(item.get("evidence_sha256"))
            or (item.get("disposition") == "mapped" and not item.get("target_concept"))
        ):
            errors.append("field_meaning_or_evidence_missing")
    aspects = review.get("aspects", {})
    if not isinstance(aspects, dict) or set(aspects) != SEMANTIC_ASPECTS:
        errors.append("semantic_aspects_incomplete")
        aspects = aspects if isinstance(aspects, dict) else {}
    for aspect in aspects.values():
        if (
            not isinstance(aspect, dict)
            or aspect.get("status") not in {"resolved", "not_applicable"}
            or not aspect.get("rule")
            or not _evidence_valid(aspect.get("evidence_sha256"))
        ):
            errors.append("semantic_aspect_unresolved")
    if not _evidence_valid(review.get("test_receipt_sha256")):
        errors.append("mapping_test_receipt_missing")
    available = set(resource.get("verified_evidence_sha256", []))
    test_refs = review.get("test_receipt_sha256", [])
    references = list(test_refs) if isinstance(test_refs, list) else []
    for item in [*dispositions, *aspects.values()]:
        if isinstance(item, dict) and isinstance(item.get("evidence_sha256"), list):
            references.extend(item["evidence_sha256"])
    if any(not isinstance(ref, str) or ref not in available for ref in references):
        errors.append("review_evidence_not_in_verified_index")
    return sorted(set(errors))


def readiness(
    resource: Mapping,
    review: Mapping | None = None,
    *,
    as_of: datetime | str | None = None,
    freshness_scope: str = FRESHNESS_CURRENT_SOURCE,
) -> dict:
    """Run the whole-resource gate without exclusion/non-tabular shortcuts.

    ``whole_resource_usable`` means usable for the exact recorded revision.
    Under the default ``current_source`` scope, callers must still perform the
    indicated runtime recheck before claiming current source state or fetching
    new rows.  ``pinned_revision`` is an explicit historical-snapshot mode and
    never makes a currentness claim.
    """
    issues = semantic_review_errors(
        resource,
        review,
        as_of=as_of,
        freshness_scope=freshness_scope,
    )
    if resource.get("access_status") != "verified_data":
        issues.append("data_access_not_verified")
    if resource.get("structure_status") != "fully_bound":
        issues.append("structure_not_fully_bound")
    if resource.get("current_revision_verified") is not True:
        issues.append("current_revision_not_verified")
    observation = review.get("source_observation") if isinstance(review, Mapping) else None
    runtime_recheck_required = (
        freshness_scope == FRESHNESS_CURRENT_SOURCE
        and isinstance(observation, Mapping)
        and observation.get("runtime_recheck_required") is True
    )
    return {
        "source_identity": resource["source_identity"],
        "accounting_status": "accounted",
        "whole_resource_usable": not issues,
        "unresolved": sorted(set(issues)),
        "existing_projection_ids": resource.get("existing_projection_ids", []),
        "source_revision_observed_at": resource.get("source_revision_observed_at"),
        "source_revision_recheck_by": (
            observation.get("recheck_by") if isinstance(observation, Mapping) else None
        ),
        "freshness_scope": freshness_scope,
        "runtime_recheck_required": runtime_recheck_required,
        "automatic_entity_or_relationship_creation": False,
    }


def nondata_disposition_valid(resource: Mapping, disposition: Mapping | None) -> bool:
    """Reviewed metadata/docs stay known resources, never counted as usable data.

    The enumeration receipt must establish that dataset/distribution links have
    been considered. Inaccessibility is not a non-data classification.
    """
    if not disposition:
        return False
    if (
        disposition.get("source_identity") != resource["source_identity"]
        or disposition.get("catalog_record_sha256") != resource["catalog_record_sha256"]
        or disposition.get("status") != "reviewed_nondata"
        or disposition.get("kind")
        not in {"metadata_record", "document", "portrayal", "catalog", "service_directory"}
        or not disposition.get("reviewer")
        or not disposition.get("reason")
        or disposition.get("linked_data_accounted_for") is not True
        or not _evidence_valid(disposition.get("evidence_sha256"))
    ):
        return False
    available = set(resource.get("verified_evidence_sha256", []))
    return all(ref in available for ref in disposition["evidence_sha256"])


def acceptance_summary(
    resources: Iterable[Mapping],
    reviews: Iterable[Mapping] = (),
    nondata_dispositions: Iterable[Mapping] = (),
    *,
    as_of: datetime | str | None = None,
    freshness_scope: str = FRESHNESS_CURRENT_SOURCE,
) -> dict:
    """Summarize recorded-revision readiness without inventing coverage.

    Freshness scope applies only to source-currentness semantics.  An explicit
    ``pinned_revision`` summary may reuse valid retained evidence historically;
    it does not require a daily download and does not establish that the
    upstream source is unchanged now.
    """
    by_id = {}
    for review in reviews:
        identity = review["source_identity"]
        if identity in by_id:
            raise ValueError("FOUNDATION_DUPLICATE_REVIEW")
        by_id[identity] = review
    nondata = {}
    for disposition in nondata_dispositions:
        identity = disposition["source_identity"]
        if identity in nondata or identity in by_id:
            raise ValueError("FOUNDATION_DUPLICATE_DISPOSITION")
        nondata[identity] = disposition
    seen, counts, usable, accounted_nondata = set(), Counter(), 0, 0
    for resource in resources:
        identity = resource["source_identity"]
        if identity in seen:
            raise ValueError("FOUNDATION_DUPLICATE_RESOURCE")
        seen.add(identity)
        if nondata_disposition_valid(resource, nondata.get(identity)):
            accounted_nondata += 1
            continue
        result = readiness(
            resource,
            by_id.get(identity),
            as_of=as_of,
            freshness_scope=freshness_scope,
        )
        counts.update(result["unresolved"])
        usable += result["whole_resource_usable"]
    if (by_id.keys() | nondata.keys()) - seen:
        raise ValueError("FOUNDATION_REVIEW_FOR_ABSENT_RESOURCE")
    return {
        "known_resource_records": len(seen),
        "whole_resource_usable": usable,
        "reviewed_nondata_resources": accounted_nondata,
        "unresolved_resource_records": len(seen) - usable - accounted_nondata,
        "unresolved_reasons": dict(sorted(counts.items())),
        "first_layer_complete": bool(seen) and usable + accounted_nondata == len(seen),
        "scope": "known_resource_inventory_not_all_public_data_in_Colombia",
        "catalog_presence_is_semantic_approval": False,
    }


def artifact_record(path: Path) -> dict:
    return {
        "sha256": digest(path),
        "records": sum(1 for _ in rows(path)) if path.name.endswith(".jsonl.gz") else None,
    }


def mapping_projection_index(path: Path) -> dict[str, list[str]]:
    """Existing scoped implementations are retained without whole-resource promotion."""
    document = json.loads(path.read_text())
    mappings = document["mappings"] + document.get("source_extensions", [])
    index: dict[str, list[str]] = {}
    for mapping in mappings:
        identity = mapping["source_identity"]
        index.setdefault(identity, []).append(mapping["mapping_id"])
    return index


def evidence_row_hash(record: Mapping) -> str:
    return canonical_json_hash(dict(record))
