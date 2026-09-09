"""Offline, review-only validation of historical source join candidates.

The source-foundation join ledger contains observations made by the historical
audit.  This module keeps those observations separate from what can be proved
from the retained aggregate profiles and the pinned DIVIPOLA reference.  It
does not fetch source rows, infer field meaning, approve a join, or create an
entity/relationship edge.

The important distinction in this module is scope:

* ``sampled_lexical_format`` and ``sampled_membership`` describe bounded
  evidence already present in the historical/profile artifacts;
* ``sampled_cardinality`` reports collisions or uniqueness only within that
  bounded evidence;
* repeated left keys are valid for a declared many-to-one fact-to-reference
  join; left-key uniqueness is required only for an explicitly one-to-one
  contract;
* ``global_key_uniqueness`` and ``temporal_compatibility`` remain explicitly
  unproven unless a future, separately reviewed contract supplies that
  evidence.

The release command writes only aggregate facts, hashes, identifiers, and
provenance.  It never copies source field names, values, rows, or PII into its
output.
"""

from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import math
import os
import re
import tempfile
import unicodedata
from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping, Sequence
from pathlib import Path
from typing import Any

SCHEMA_VERSION = "source-foundation-join-validation/1"
MANIFEST_SCHEMA = "source-foundation-join-validation-manifest/1"
VALIDATOR_VERSION = "source-foundation-join-validation/1"
RATIO_TOLERANCE = 0.0001
SHA256 = re.compile(r"^[0-9a-f]{64}$")

# These are source-reference categories already emitted by the historical
# ledger.  The validator does not turn the category into a semantic approval.
REFERENCE_SPECS: dict[str, dict[str, Any]] = {
    "divipola_department_code": {
        "level": "department",
        "key": "code",
        "expected_width": 2,
    },
    "divipola_department_name": {
        "level": "department",
        "key": "name",
    },
    "divipola_municipality_code": {
        "level": "municipality",
        "key": "code",
        "expected_width": 5,
    },
    "divipola_municipality_name": {
        "level": "municipality",
        "key": "name",
    },
    "divipola_population_center_code": {
        "level": "populated_center",
        "key": "code",
        "expected_width": 8,
    },
    "divipola_population_center_name": {
        "level": "populated_center",
        "key": "name",
    },
    "generic_identifier": None,
}

_FORBIDDEN_OUTPUT_KEYS = frozenset(
    {
        "api_field_name",
        "source_field_key",
        "raw_rows",
        "raw_values",
        "sample_values",
        "sample_records",
        "first_rows",
        "example_values",
    }
)


FieldRef = tuple[str, str]


def canonical_json_bytes(value: object) -> bytes:
    """Return the canonical JSON representation used for stable evidence hashes."""

    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")


def canonical_json_hash(value: object) -> str:
    return hashlib.sha256(canonical_json_bytes(value)).hexdigest()


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def read_jsonl_gz(path: Path) -> Iterable[dict[str, Any]]:
    """Stream framed JSON objects and reject partial/non-object records."""

    with gzip.open(path, "rt", encoding="utf-8") as stream:
        for ordinal, line in enumerate(stream, 1):
            if not line.endswith("\n") or not line.strip():
                raise ValueError(f"JOIN_VALIDATION_JSONL_FRAMING:{path.name}:{ordinal}")
            value = json.loads(line)
            if not isinstance(value, dict):
                raise ValueError(f"JOIN_VALIDATION_JSONL_OBJECT:{path.name}:{ordinal}")
            yield value


def _write_json(path: Path, value: object) -> None:
    path.write_bytes(canonical_json_bytes(value) + b"\n")


def _write_jsonl_gz(path: Path, records: Iterable[Mapping[str, Any]]) -> int:
    count = 0
    with (
        path.open("wb") as raw,
        gzip.GzipFile(fileobj=raw, mode="wb", filename="", mtime=0) as compressed,
    ):
        for record in records:
            compressed.write(canonical_json_bytes(dict(record)) + b"\n")
            count += 1
    return count


def _json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as error:
        raise ValueError(f"JOIN_VALIDATION_JSON_INVALID:{path.name}") from error


def _sha(value: object) -> str | None:
    return value if isinstance(value, str) and SHA256.fullmatch(value) else None


def _safe_int(value: object) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        return None
    return value


def _safe_float(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    result = float(value)
    return result if math.isfinite(result) else None


def _reference_name_key(value: object) -> str:
    """Use the same accent-insensitive key shape as the DIVIPOLA builder."""

    decomposed = unicodedata.normalize("NFKD", str(value).casefold())
    return " ".join(
        "".join(
            character if character.isalnum() and not unicodedata.combining(character) else " "
            for character in decomposed
        ).split()
    )


def _field_ref(record: Mapping[str, Any], key_name: str) -> FieldRef | None:
    identity = record.get("source_identity")
    key = record.get(key_name)
    if (
        not isinstance(identity, str)
        or not identity
        or not isinstance(key, str)
        or not SHA256.fullmatch(key)
    ):
        return None
    return identity, key


def _unique_index(
    records: Iterable[Mapping[str, Any]], *, key_name: str, label: str
) -> dict[FieldRef, Mapping[str, Any]]:
    result: dict[FieldRef, Mapping[str, Any]] = {}
    for record in records:
        reference = _field_ref(record, key_name)
        if reference is None:
            raise ValueError(f"JOIN_VALIDATION_FIELD_REFERENCE_INVALID:{label}")
        if reference in result:
            raise ValueError(f"JOIN_VALIDATION_DUPLICATE_FIELD_REFERENCE:{label}")
        result[reference] = record
    return result


def _reference_kind(value: object) -> str | None:
    if not isinstance(value, str) or not value:
        return None
    if value.startswith("ref:"):
        parts = value.split(":")
        value = parts[-1] if parts else value
    return value if value in REFERENCE_SPECS else None


def _reference_profile(
    reference: Mapping[str, Any],
    manifest: Mapping[str, Any] | None = None,
    *,
    path: Path | None = None,
) -> dict[str, Any]:
    """Summarize a reference dictionary without retaining any dictionary values."""

    units = reference.get("units")
    version = reference.get("version")
    if not isinstance(units, list) or not isinstance(version, Mapping):
        raise ValueError("JOIN_VALIDATION_REFERENCE_SHAPE_INVALID")

    levels: dict[str, dict[str, Any]] = {}
    structural_issues: list[str] = []
    seen_ids: set[str] = set()
    global_codes: Counter[str] = Counter()
    name_parent_ids: dict[str, dict[str, set[str]]] = defaultdict(lambda: defaultdict(set))
    composite_name_counts: dict[str, Counter[tuple[str, str]]] = defaultdict(Counter)
    for unit in units:
        if not isinstance(unit, Mapping):
            structural_issues.append("unit_not_object")
            continue
        level = unit.get("level")
        code = unit.get("code")
        name = unit.get("name")
        geography_id = unit.get("geography_id")
        if not all(isinstance(value, str) and value for value in (level, code, name)):
            structural_issues.append("unit_required_value_missing")
            continue
        if not isinstance(geography_id, str) or not geography_id:
            structural_issues.append("unit_id_missing")
        if geography_id in seen_ids:
            structural_issues.append("duplicate_geography_id")
        seen_ids.add(geography_id)
        parent_geography_id = unit.get("parent_geography_id")
        normalized_name = _reference_name_key(name)
        if level in {"municipality", "populated_center"}:
            if not isinstance(parent_geography_id, str) or not parent_geography_id:
                structural_issues.append("required_parent_geography_id_missing")
            else:
                name_parent_ids[level][normalized_name].add(parent_geography_id)
                composite_name_counts[level][(parent_geography_id, normalized_name)] += 1
        bucket = levels.setdefault(
            level,
            {
                "entry_count": 0,
                "codes": Counter(),
                "names": Counter(),
                "normalized_names": Counter(),
                "code_lengths": Counter(),
                "non_digit_codes": 0,
            },
        )
        bucket["entry_count"] += 1
        bucket["codes"][code] += 1
        bucket["names"][name] += 1
        bucket["normalized_names"][normalized_name] += 1
        bucket["code_lengths"][len(code)] += 1
        bucket["non_digit_codes"] += not code.isdigit()
        global_codes[code] += 1

    level_summary: dict[str, dict[str, Any]] = {}
    for level in sorted(levels):
        bucket = levels[level]
        normalized_duplicates = sum(count > 1 for count in bucket["normalized_names"].values())
        duplicate_names_with_multiple_parents = sum(
            len(parents) > 1 for parents in name_parent_ids[level].values()
        )
        composite_duplicate_buckets = sum(
            count > 1 for count in composite_name_counts[level].values()
        )
        level_summary[level] = {
            "entry_count": bucket["entry_count"],
            "unique_code_count": len(bucket["codes"]),
            "duplicate_code_buckets": sum(count > 1 for count in bucket["codes"].values()),
            "unique_name_count": len(bucket["names"]),
            "duplicate_name_buckets": sum(count > 1 for count in bucket["names"].values()),
            "normalized_name_duplicate_buckets": normalized_duplicates,
            "name_duplicate_buckets_with_multiple_parents": duplicate_names_with_multiple_parents,
            "composite_parent_name_duplicate_buckets": composite_duplicate_buckets,
            "composite_parent_name_unique": composite_duplicate_buckets == 0,
            "parent_geography_required": level in {"municipality", "populated_center"},
            "code_lengths": dict(sorted(bucket["code_lengths"].items())),
            "non_digit_code_count": bucket["non_digit_codes"],
        }
        if composite_duplicate_buckets:
            structural_issues.append("duplicate_parent_name_key")

    known_ids = set(seen_ids)
    for level, names in name_parent_ids.items():
        if any(parent not in known_ids for parents in names.values() for parent in parents):
            structural_issues.append(f"unknown_{level}_parent_geography_id")

    if len(global_codes) != len(units):
        structural_issues.append("duplicate_code_across_levels")
    if len(seen_ids) != len(units):
        structural_issues.append("duplicate_geography_id")

    payload_hash = canonical_json_hash(reference)
    if manifest is not None:
        expected_payload = manifest.get("reference_sha256")
        if expected_payload != payload_hash:
            structural_issues.append("manifest_reference_hash_mismatch")
        if manifest.get("unit_count") != len(units):
            structural_issues.append("manifest_unit_count_mismatch")
        expected_levels = manifest.get("level_counts")
        actual_levels = {key: value["entry_count"] for key, value in level_summary.items()}
        if expected_levels != actual_levels:
            structural_issues.append("manifest_level_counts_mismatch")

    manifest_hash = sha256_file(path) if path is not None and path.is_file() else None
    return {
        "reference_id": version.get("geography_version_id"),
        "scheme": version.get("scheme"),
        "source_revision_id": version.get("source_revision_id"),
        "payload_sha256": payload_hash,
        "manifest_sha256": manifest_hash,
        "unit_count": len(units),
        "levels": level_summary,
        "global_unique_code_count": len(global_codes),
        "metadata_trusted": manifest.get("metadata_trusted") if manifest else None,
        "observed_values_validated": manifest.get("observed_values_validated")
        if manifest
        else None,
        "valid": not structural_issues,
        "issues": sorted(set(structural_issues)),
        "automatic_entity_or_relationship_creation": False,
    }


def reference_dictionary_profile(
    reference: Mapping[str, Any], manifest: Mapping[str, Any] | None = None
) -> dict[str, Any]:
    """Public, aggregate-only reference validation helper."""

    return _reference_profile(reference, manifest)


def _reference_kind_summary(profile: Mapping[str, Any], kind: str | None) -> dict[str, Any]:
    if kind is None:
        return {
            "status": "missing_or_unknown_reference",
            "key_membership_testable": False,
        }
    spec = REFERENCE_SPECS[kind]
    if spec is None:
        return {
            "status": "source_specific_dictionary_unavailable",
            "key_membership_testable": False,
            "global_key_uniqueness": "not_available",
        }
    if not profile.get("valid"):
        return {
            "status": "reference_dictionary_invalid",
            "key_membership_testable": False,
            "issues": list(profile.get("issues", [])),
        }
    level = str(spec["level"])
    level_data = profile.get("levels", {}).get(level, {})
    key = str(spec["key"])
    if key == "code":
        unique = level_data.get("entry_count") == level_data.get(
            "unique_code_count"
        ) and profile.get("global_unique_code_count") == profile.get("unit_count")
        return {
            "status": "verified_reference_code_dictionary",
            "level": level,
            "key": key,
            "entry_count": level_data.get("entry_count", 0),
            "unique_key_count": level_data.get("unique_code_count", 0),
            "global_key_unique": unique,
            "expected_width": spec.get("expected_width"),
            "key_membership_testable": False,
            "membership_limitation": "left_values_not_retained",
        }
    duplicate_buckets = level_data.get("normalized_name_duplicate_buckets", 0)
    composite_unique = level_data.get("composite_parent_name_unique")
    name_status = (
        "verified_reference_name_dictionary_ambiguous"
        if duplicate_buckets
        else "verified_reference_name_dictionary"
    )
    return {
        "status": name_status,
        "level": level,
        "key": key,
        "entry_count": level_data.get("entry_count", 0),
        "unique_key_count": level_data.get("unique_name_count", 0),
        "normalized_name_duplicate_buckets": duplicate_buckets,
        "global_key_unique": duplicate_buckets == 0,
        "name_only_identity": "ambiguous" if duplicate_buckets else "bounded_unique",
        "composite_parent_key": {
            "required": level_data.get("parent_geography_required", False),
            "status": (
                "unique_in_reference"
                if composite_unique is True
                else "not_proven_or_not_applicable"
            ),
            "duplicate_buckets": level_data.get("composite_parent_name_duplicate_buckets", 0),
        },
        "key_membership_testable": False,
        "membership_limitation": "left_values_not_retained",
    }


def _live_profile_index(records: Iterable[Mapping[str, Any]]) -> dict[FieldRef, dict[str, Any]]:
    """Index bounded live profiles by exact field-key hash, retaining only aggregates."""

    result: dict[FieldRef, dict[str, Any]] = {}
    for profile in records:
        identity = profile.get("source_identity")
        if not isinstance(identity, str) or not identity:
            raise ValueError("JOIN_VALIDATION_LIVE_PROFILE_IDENTITY_INVALID")
        record_hash = canonical_json_hash(profile)
        bindings = {
            item.get("field_name"): item.get("field_key_utf8sha256")
            for item in profile.get("field_key_bindings", [])
            if isinstance(item, Mapping)
            and isinstance(item.get("field_name"), str)
            and isinstance(item.get("field_key_utf8sha256"), str)
        }
        aggregate: dict[str, dict[str, Any]] = {}
        seen_windows: set[str] = set()
        for window in profile.get("sample_windows", []):
            if not isinstance(window, Mapping):
                continue
            request_hash = window.get("request_sha256")
            if isinstance(request_hash, str) and request_hash in seen_windows:
                continue
            if isinstance(request_hash, str):
                seen_windows.add(request_hash)
            for field in window.get("field_profiles", []):
                if not isinstance(field, Mapping):
                    continue
                name = field.get("field_name")
                key_hash = bindings.get(name)
                if not isinstance(key_hash, str) or not SHA256.fullmatch(key_hash):
                    continue
                item = aggregate.setdefault(
                    key_hash,
                    {
                        "sample_occurrences": 0,
                        "distinct_count_max": 0,
                        "null_count": 0,
                        "type_counts": Counter(),
                        "shape_counts": Counter(),
                        "targeted_sample_occurrences": 0,
                        "targeted_distinct_count_max": 0,
                        "targeted_type_counts": Counter(),
                        "targeted_shape_counts": Counter(),
                    },
                )
                item["sample_occurrences"] += _safe_int(field.get("sample_count")) or 0
                item["distinct_count_max"] = max(
                    item["distinct_count_max"],
                    _safe_int(field.get("distinct_count")) or 0,
                )
                item["null_count"] += _safe_int(field.get("null_count")) or 0
                if isinstance(field.get("typecounts"), Mapping):
                    item["type_counts"].update(
                        {
                            str(k): v
                            for k, v in field["typecounts"].items()
                            if _safe_int(v) is not None
                        }
                    )
                if isinstance(field.get("shape_profile"), Mapping):
                    item["shape_counts"].update(
                        {
                            str(k): v
                            for k, v in field["shape_profile"].items()
                            if _safe_int(v) is not None
                        }
                    )
        targeted_aggregate: dict[str, dict[str, Any]] = {}
        targeted_windows = profile.get("targeted_sample_windows", [])
        for window in targeted_windows if isinstance(targeted_windows, list) else []:
            if not isinstance(window, Mapping):
                continue
            request_hash = window.get("request_sha256")
            if isinstance(request_hash, str) and request_hash in seen_windows:
                continue
            if isinstance(request_hash, str):
                seen_windows.add(request_hash)
            for field in window.get("field_profiles", []):
                if not isinstance(field, Mapping):
                    continue
                name = field.get("field_name")
                key_hash = bindings.get(name)
                if not isinstance(key_hash, str) or not SHA256.fullmatch(key_hash):
                    continue
                item = targeted_aggregate.setdefault(
                    key_hash,
                    {
                        "sample_occurrences": 0,
                        "distinct_count_max": 0,
                        "type_counts": Counter(),
                        "shape_counts": Counter(),
                    },
                )
                item["sample_occurrences"] += _safe_int(field.get("sample_count")) or 0
                item["distinct_count_max"] = max(
                    item["distinct_count_max"],
                    _safe_int(field.get("distinct_count")) or 0,
                )
                if isinstance(field.get("typecounts"), Mapping):
                    item["type_counts"].update(
                        {
                            str(k): v
                            for k, v in field["typecounts"].items()
                            if _safe_int(v) is not None
                        }
                    )
                if isinstance(field.get("shape_profile"), Mapping):
                    item["shape_counts"].update(
                        {
                            str(k): v
                            for k, v in field["shape_profile"].items()
                            if _safe_int(v) is not None
                        }
                    )
        for key_hash, targeted in targeted_aggregate.items():
            item = aggregate.setdefault(
                key_hash,
                {
                    "sample_occurrences": 0,
                    "distinct_count_max": 0,
                    "null_count": 0,
                    "type_counts": Counter(),
                    "shape_counts": Counter(),
                    "targeted_sample_occurrences": 0,
                    "targeted_distinct_count_max": 0,
                    "targeted_type_counts": Counter(),
                    "targeted_shape_counts": Counter(),
                },
            )
            item["targeted_sample_occurrences"] = targeted["sample_occurrences"]
            item["targeted_distinct_count_max"] = targeted["distinct_count_max"]
            item["targeted_type_counts"] = targeted["type_counts"]
            item["targeted_shape_counts"] = targeted["shape_counts"]
        native_presence: dict[str, dict[str, Any]] = {}
        global_presence = profile.get("global_presence", [])
        for part in global_presence if isinstance(global_presence, list) else []:
            if not isinstance(part, Mapping):
                continue
            for field in part.get("fields", []):
                if not isinstance(field, Mapping):
                    continue
                key_hash = bindings.get(field.get("name"))
                if not isinstance(key_hash, str) or not SHA256.fullmatch(key_hash):
                    continue
                native_presence[key_hash] = _native_presence_view(
                    {
                        "total_rows": part.get("total_rows"),
                        "non_null_count": field.get("non_null_count"),
                        "null_count": field.get("null_count"),
                        "method": part.get("method"),
                        "body_sha256": part.get("body_sha256"),
                    }
                )
        for key_hash, item in aggregate.items():
            field_reference = (identity, key_hash)
            if field_reference in result:
                raise ValueError("JOIN_VALIDATION_DUPLICATE_LIVE_PROFILE_FIELD")
            lexical_type_counts = Counter(item["type_counts"])
            lexical_type_counts.update(item["targeted_type_counts"])
            lexical_shape_counts = Counter(item["shape_counts"])
            lexical_shape_counts.update(item["targeted_shape_counts"])
            result[field_reference] = {
                "profile_source": "live_bounded_profile",
                "profile_evidence_sha256": record_hash,
                "sample_occurrences": item["sample_occurrences"],
                "distinct_count_max": item["distinct_count_max"],
                "null_count": item["null_count"],
                "type_counts": dict(sorted(item["type_counts"].items())),
                "shape_counts": dict(sorted(item["shape_counts"].items())),
                "targeted_sample_occurrences": item["targeted_sample_occurrences"],
                "targeted_distinct_count_max": item["targeted_distinct_count_max"],
                "targeted_type_counts": dict(sorted(item["targeted_type_counts"].items())),
                "targeted_shape_counts": dict(sorted(item["targeted_shape_counts"].items())),
                "lexical_type_counts": dict(sorted(lexical_type_counts.items())),
                "lexical_shape_counts": dict(sorted(lexical_shape_counts.items())),
                "lexical_non_null_values_observed": sum(
                    count for key, count in lexical_type_counts.items() if key != "null"
                ),
                "sampling_strategy": (
                    "bounded_plus_targeted_non_null_not_representative"
                    if item["targeted_sample_occurrences"]
                    else "bounded_start_middle_tail"
                ),
                "representative_sample_occurrences": item["sample_occurrences"],
                "representative_distinct_count_max": item["distinct_count_max"],
                "representative_null_count": item["null_count"],
                "representative_null_fraction": (
                    item["null_count"] / item["sample_occurrences"]
                    if item["sample_occurrences"]
                    else None
                ),
                "source_native_presence": native_presence.get(key_hash),
                "metadata_revision_stable": profile.get("metadata_revision_stable") is True,
                "raw_values_retained": False,
            }
    return result


def _inferred_observed_type(type_counts: Mapping[str, Any]) -> str | None:
    counts = _type_counts(type_counts)
    non_null_types = {key for key, count in counts.items() if key != "null" and count > 0}
    if not non_null_types:
        return "null" if counts.get("null", 0) > 0 else None
    if len(non_null_types) > 1:
        return "mixed"
    return {
        "string": "text",
        "integer": "integer",
        "number": "decimal",
        "decimal": "decimal",
        "boolean": "boolean",
        "date": "date",
        "timestamp": "timestamp",
        "object": "json",
    }.get(next(iter(non_null_types)), "unknown")


def _native_presence_view(value: Mapping[str, Any]) -> dict[str, Any]:
    total_rows = _safe_int(value.get("total_rows"))
    non_null_count = _safe_int(value.get("non_null_count"))
    null_count = _safe_int(value.get("null_count"))
    valid = (
        total_rows is not None
        and non_null_count is not None
        and null_count is not None
        and non_null_count <= total_rows
        and null_count <= total_rows
    )
    return {
        "status": "source_native_presence_only" if valid else "invalid_source_native_presence",
        "scope": "source_query_time_not_all_revisions",
        "total_rows": total_rows,
        "non_null_count": non_null_count,
        "null_count": null_count,
        "method": value.get("method") if isinstance(value.get("method"), str) else None,
        "evidence_sha256": _sha(value.get("body_sha256")),
        "representative_null_rate": "not_estimated",
        "global_key_uniqueness": "not_proven",
    }


def _ownership_live_aggregate(
    ownership: Mapping[str, Any] | None,
) -> dict[str, Any] | None:
    if ownership is None or not any(key.startswith("live_") for key in ownership):
        return None
    type_counts = _type_counts(ownership.get("live_observed_type_counts"))
    sample_occurrences = _safe_int(ownership.get("live_sample_occurrences"))
    non_null = _safe_int(ownership.get("live_non_null_values_observed"))
    if non_null is None:
        non_null = sum(count for key, count in type_counts.items() if key != "null")
    null_count = type_counts.get("null", 0)
    presence_counts = ownership.get("live_presence_counts")
    if isinstance(presence_counts, Mapping):
        null_count = max(
            null_count,
            _safe_int(presence_counts.get("explicit_null_count")) or 0,
        )
    return {
        "profile_source": "field_ownership_live_aggregate",
        "profile_evidence_sha256": _sha(ownership.get("binding_evidence_sha256")),
        "sample_occurrences": sample_occurrences,
        "distinct_count_max": None,
        "null_count": null_count,
        "non_null_values_observed": non_null,
        "type_counts": type_counts,
        "shape_counts": {},
        "targeted_sample": (
            "targeted" in str(ownership.get("live_sampling_strategy", ""))
            or "not_representative" in str(ownership.get("live_sampling_strategy", ""))
        ),
        "sampling_strategy": ownership.get("live_sampling_strategy")
        if isinstance(ownership.get("live_sampling_strategy"), str)
        else "bounded_start_middle_tail",
        "source_native_presence": _native_presence_view(ownership["source_native_presence"])
        if isinstance(ownership.get("source_native_presence"), Mapping)
        else None,
        "metadata_revision_stable": ownership.get("live_metadata_revision_stable") is True,
        "empty_sample_confirmed": ownership.get("live_empty_sample_confirmed") is True,
        "raw_values_retained": False,
    }


def _profile_view(
    ownership: Mapping[str, Any] | None,
    historical: Mapping[str, Any] | None,
    live: Mapping[str, Any] | None,
) -> dict[str, Any]:
    profile = dict(historical or {})
    source = "historical_field_profile" if historical else None
    if not profile and ownership:
        profile = {
            "observed_type": ownership.get("observed_type"),
            "observed_type_counts": ownership.get("observed_type_counts", {}),
            "row_sample_count": ownership.get("sample_rows_observed"),
            "historical_evidence_available": ownership.get("historical_evidence_available"),
        }
        source = "field_ownership_aggregate"
    historical_evidence = profile.get("historical_field_evidence_sha256") or profile.get(
        "binding_evidence_sha256"
    )
    view: dict[str, Any] = {
        "available": bool(profile),
        "profile_source": source,
        "observed_type": profile.get("observed_type"),
        "declared_type": profile.get("declared_type") or (ownership or {}).get("declared_type"),
        "sample_rows": profile.get("row_sample_count")
        if profile.get("row_sample_count") is not None
        else (ownership or {}).get("sample_rows_observed"),
        "non_null_count": profile.get("field_non_null_value_count"),
        "distinct_count": profile.get("field_distinct_value_count"),
        "null_fraction": profile.get("field_null_fraction"),
        "representative_non_null_count": profile.get("field_non_null_value_count"),
        "representative_distinct_count": profile.get("field_distinct_value_count"),
        "representative_null_fraction": profile.get("field_null_fraction"),
        "type_counts": profile.get("observed_type_counts")
        or (ownership or {}).get("observed_type_counts", {}),
        "schema_revision_status": profile.get("schema_revision_status"),
        "schema_revision_uncertain": profile.get("schema_revision_uncertain") is True,
        "evidence_sha256": historical_evidence or (ownership or {}).get("binding_evidence_sha256"),
        "historical_evidence_sha256": _sha(historical_evidence),
        "cardinality_source": "historical_field_profile"
        if historical
        else "field_ownership_aggregate",
    }
    ownership_live = _ownership_live_aggregate(ownership)
    live_evidence = dict(live or ownership_live or {})
    if live_evidence:
        live_type_counts = _type_counts(
            live_evidence.get("lexical_type_counts") or live_evidence.get("type_counts")
        )
        live_non_null = _safe_int(live_evidence.get("lexical_non_null_values_observed"))
        if live_non_null is None:
            live_non_null = _safe_int(live_evidence.get("non_null_values_observed"))
        if live_non_null is None:
            live_non_null = sum(count for key, count in live_type_counts.items() if key != "null")
        live_evidence["type_counts"] = live_type_counts
        live_evidence["non_null_values_observed"] = live_non_null
        targeted_sample = bool(live_evidence.get("targeted_sample")) or (
            "targeted" in str(live_evidence.get("sampling_strategy", ""))
            or "not_representative" in str(live_evidence.get("sampling_strategy", ""))
        )
        live_evidence["targeted_sample"] = targeted_sample
        view["targeted_sample_non_representative"] = targeted_sample
        view["source_native_presence"] = live_evidence.get("source_native_presence")
        view["live"] = live_evidence
        view["live_evidence_sha256"] = _sha(live_evidence.get("profile_evidence_sha256"))
        if view["live_evidence_sha256"]:
            view["evidence_sha256"] = view["live_evidence_sha256"]
        view["evidence_sources"] = [
            source_name
            for source_name in (source, live_evidence.get("profile_source"))
            if source_name
        ]
        if live_non_null > 0:
            view["available"] = True
            view["profile_source"] = live_evidence.get("profile_source", "live_bounded_profile")
            view["observed_type"] = _inferred_observed_type(live_type_counts)
            view["type_counts"] = live_type_counts
            view["sample_rows"] = live_evidence.get("representative_sample_occurrences")
            if not targeted_sample:
                view["representative_non_null_count"] = live_non_null
                view["representative_distinct_count"] = _safe_int(
                    live_evidence.get("representative_distinct_count_max")
                )
                view["representative_null_fraction"] = _safe_float(
                    live_evidence.get("representative_null_fraction")
                )
            live_distinct = _safe_int(live_evidence.get("distinct_count_max"))
            if live_distinct is not None and not targeted_sample:
                view["distinct_count"] = live_distinct
                view["cardinality_source"] = live_evidence.get(
                    "profile_source", "live_bounded_profile"
                )
            else:
                view["cardinality_source"] = (
                    "historical_field_profile_fallback_targeted_excluded"
                    if targeted_sample
                    else "historical_field_profile_fallback"
                )
        if not view["available"]:
            view["available"] = True
            view["profile_source"] = live_evidence.get("profile_source", "live_bounded_profile")
    return view


def _type_counts(value: object) -> dict[str, int]:
    if not isinstance(value, Mapping):
        return {}
    return {str(key): count for key, raw in value.items() if (count := _safe_int(raw)) is not None}


def _format_check(reference_kind: str | None, profile: Mapping[str, Any]) -> dict[str, Any]:
    observed_type = profile.get("observed_type")
    type_counts = _type_counts(profile.get("type_counts"))
    live = profile.get("live") if isinstance(profile.get("live"), Mapping) else None
    shape_counts = (
        dict(live.get("lexical_shape_counts") or live.get("shape_counts", {}))
        if live
        and isinstance(live.get("lexical_shape_counts") or live.get("shape_counts", {}), Mapping)
        else {}
    )
    result: dict[str, Any] = {
        "status": "not_observed",
        "observed_type": observed_type,
        "type_counts": type_counts,
        "shape_counts": shape_counts,
        "profile_source": profile.get("profile_source"),
        "profile_evidence_sha256": _sha(profile.get("evidence_sha256")),
        "sampling_strategy": live.get("sampling_strategy") if live else None,
        "targeted_sample_excluded_from_representative_estimates": profile.get(
            "targeted_sample_non_representative", False
        ),
        "values_retained": False,
    }
    if not profile.get("available"):
        return result
    if reference_kind is None:
        result["status"] = "unknown_reference_format"
        return result
    spec = REFERENCE_SPECS[reference_kind]
    if spec is None:
        if observed_type in {"text", "integer", "decimal", "number"}:
            result["status"] = "type_compatible_shape_unproven"
        elif observed_type in {"mixed", "unknown", None}:
            result["status"] = "mixed_or_unknown_type"
        else:
            result["status"] = "incompatible_observed_type"
        return result
    key = spec["key"]
    if key == "name":
        if observed_type == "text":
            result["status"] = "text_type_compatible_shape_unproven"
        elif observed_type in {"mixed", "unknown", None}:
            result["status"] = "mixed_or_unknown_type"
        else:
            result["status"] = "incompatible_observed_type"
        return result
    if observed_type == "text":
        expected_width = int(spec["expected_width"])
        incompatible_buckets = {
            bucket
            for bucket in shape_counts
            if bucket in {"string:empty", "string:33-128", "string:129+"}
            or (expected_width <= 8 and bucket == "string:9-32")
        }
        if incompatible_buckets:
            result["status"] = "sampled_shape_incompatible"
            result["incompatible_shape_buckets"] = sorted(incompatible_buckets)
        elif shape_counts:
            result["status"] = "sampled_length_bucket_compatible_width_unproven"
        else:
            result["status"] = "text_type_compatible_width_unproven"
    elif observed_type in {"integer", "decimal", "number", "mixed", "unknown", None}:
        result["status"] = "numeric_or_mixed_cast_unproven"
    else:
        result["status"] = "incompatible_observed_type"
    return result


def _membership_check(candidate: Mapping[str, Any]) -> dict[str, Any]:
    tested = _safe_int(candidate.get("tested_count"))
    matched = _safe_int(candidate.get("matched_count"))
    ratio = _safe_float(candidate.get("observed_match_ratio"))
    result: dict[str, Any] = {
        "status": "not_available",
        "scope": "historical_bounded_sample",
        "global_membership_proven": False,
    }
    if tested is None or matched is None or ratio is None or tested == 0:
        result["status"] = "invalid_or_missing_sample_metrics"
        return result
    result.update({"tested_count": tested, "matched_count": matched, "observed_match_ratio": ratio})
    if matched > tested or ratio < 0 or ratio > 1:
        result["status"] = "invalid_sample_metrics"
        return result
    if abs(ratio - matched / tested) > RATIO_TOLERANCE:
        result["status"] = "ratio_count_mismatch"
        return result
    if ratio == 1:
        result["status"] = "sampled_full_membership"
    elif ratio > 0:
        result["status"] = "sampled_partial_membership"
    else:
        result["status"] = "sampled_no_membership"
    return result


def _cardinality_check(profile: Mapping[str, Any]) -> dict[str, Any]:
    non_null = _safe_int(profile.get("representative_non_null_count"))
    distinct = _safe_int(profile.get("representative_distinct_count"))
    result: dict[str, Any] = {
        "scope": "bounded_profile_sample",
        "profile_source": profile.get("cardinality_source") or profile.get("profile_source"),
        "profile_evidence_sha256": _sha(profile.get("evidence_sha256")),
        "targeted_sample_excluded": profile.get("targeted_sample_non_representative", False),
        "source_native_presence_used_for_cardinality": False,
        "global_key_uniqueness": "not_proven",
        "global_cardinality": "not_proven",
    }
    if non_null is None or distinct is None:
        result["status"] = "not_available"
    elif distinct > non_null:
        result["status"] = "invalid_distinct_count"
    elif distinct < non_null:
        result["status"] = "sample_duplicates_observed"
    else:
        result["status"] = "sample_unique_observed_not_global_proof"
    if non_null is not None:
        result["sample_non_null_count"] = non_null
    if distinct is not None:
        result["sample_distinct_count"] = distinct
    return result


_CARDINALITY_ALIASES = {
    "one_to_one": "one_to_one",
    "one-to-one": "one_to_one",
    "many_to_one": "many_to_one",
    "many-to-one": "many_to_one",
    "many_to_many": "many_to_many",
    "many-to-many": "many_to_many",
}


def _expected_cardinality_check(
    candidate: Mapping[str, Any], reference_check: Mapping[str, Any]
) -> dict[str, Any]:
    """Describe cardinality obligations without treating left repetition as failure."""

    raw_expected = candidate.get("expected_cardinality")
    expected = None
    if isinstance(raw_expected, str):
        expected = _CARDINALITY_ALIASES.get(raw_expected.strip().lower())

    if expected is None:
        status = "invalid" if raw_expected is not None else "not_declared"
        left_key_uniqueness = {
            "required": None,
            "status": "not_determined_without_expected_cardinality",
        }
    elif expected == "one_to_one":
        status = "declared"
        left_key_uniqueness = {
            "required": True,
            "status": "required_for_declared_one_to_one",
        }
    else:
        status = "declared"
        left_key_uniqueness = {
            "required": False,
            "status": f"not_required_for_declared_{expected}",
        }

    right_key_unique = reference_check.get("global_key_unique")
    if right_key_unique is True:
        right_key_status = "verified_reference_key_unique"
    elif right_key_unique is False:
        right_key_status = "reference_key_not_unique"
    else:
        right_key_status = "not_available"

    return {
        "status": status,
        "expected_cardinality": expected,
        "left_key_uniqueness": left_key_uniqueness,
        "right_dictionary_key_uniqueness": {
            "required": True,
            "status": right_key_status,
            "reference_status": reference_check.get("status"),
        },
        "per_row_runtime_validation": {
            "required": True,
            "status": "required_before_execution",
        },
    }


def _null_rate_check(profile: Mapping[str, Any]) -> dict[str, Any]:
    value = _safe_float(profile.get("representative_null_fraction"))
    targeted_excluded = profile.get("targeted_sample_non_representative", False)
    result: dict[str, Any] = {
        "scope": "bounded_profile_sample",
        "global_null_rate_proven": False,
        "targeted_sample_excluded": targeted_excluded,
        "source_native_presence_used_for_null_rate": False,
    }
    if value is None or not 0 <= value <= 1:
        result["status"] = "not_available"
        return result
    result["status"] = (
        "sampled_null_rate_targeted_excluded"
        if targeted_excluded
        else "sampled_null_rate_not_global_proof"
    )
    result["null_fraction"] = value
    return result


def _native_presence_check(profile: Mapping[str, Any]) -> dict[str, Any]:
    presence = profile.get("source_native_presence")
    if not isinstance(presence, Mapping):
        return {
            "status": "not_available",
            "scope": "source_query_time_not_all_revisions",
            "used_for": "presence_only",
            "global_key_uniqueness": "not_proven",
        }
    return {
        **dict(presence),
        "used_for": "presence_only",
        "global_key_uniqueness": "not_proven",
    }


def _requirement(code: str, action: str) -> dict[str, str]:
    return {"code": code, "action": action}


def _requirements(
    *,
    reference_kind: str | None,
    format_check: Mapping[str, Any],
    membership: Mapping[str, Any],
    cardinality: Mapping[str, Any],
    cardinality_contract: Mapping[str, Any],
    profile: Mapping[str, Any],
    ownership: Mapping[str, Any] | None,
    reference_check: Mapping[str, Any],
) -> list[dict[str, str]]:
    values: dict[str, str] = {
        "FIELD_MEANING_AND_IDENTIFIER_SCHEME": (
            "Review the source field meaning, identifier scheme, and observation grain "
            "against source documentation."
        ),
        "EXPECTED_CARDINALITY_CONTRACT": (
            "Declare and review the intended one-to-one, many-to-one, or many-to-many "
            "cardinality; require the pinned right dictionary key to be unique and "
            "validate every row at execution. Repeated left observations are valid "
            "for many-to-one joins."
        ),
        "TEMPORAL_COMPATIBILITY": (
            "Bind the source observation period and revision to the reference "
            "effective date/version; no temporal evidence is retained here."
        ),
        "PIN_SOURCE_REVISION": (
            "Pin the exact source revision and field-key set for the proposed join "
            "before execution."
        ),
    }
    if ownership is None:
        values["CURRENT_FIELD_OWNERSHIP"] = (
            "Resolve the historical field to one exact current field-key ownership record."
        )
    if not profile.get("available"):
        values["BOUNDED_AGGREGATE_PROFILE"] = (
            "Obtain a bounded, value-redacted aggregate profile for type, null, and "
            "cardinality signals."
        )
    if format_check.get("status") in {
        "text_type_compatible_width_unproven",
        "sampled_length_bucket_compatible_width_unproven",
        "numeric_or_mixed_cast_unproven",
        "mixed_or_unknown_type",
        "type_compatible_shape_unproven",
    }:
        values["LEXICAL_FORMAT_PROFILE"] = (
            "Validate exact key shape/width using a bounded aggregate profile; broad "
            "type counts do not prove lexical format."
        )
    if format_check.get("status") in {
        "numeric_or_mixed_cast_unproven",
        "incompatible_observed_type",
    }:
        values["REVIEW_SOURCE_CAST_AND_LEADING_ZERO_POLICY"] = (
            "Review a source-preserving cast/leading-zero rule or reject the candidate; "
            "the validator applies no transformation."
        )
    if membership.get("status") in {
        "sampled_partial_membership",
        "sampled_no_membership",
        "not_available",
        "invalid_or_missing_sample_metrics",
        "invalid_sample_metrics",
        "ratio_count_mismatch",
    }:
        values["RECONCILE_SAMPLE_MEMBERSHIP"] = (
            "Reconcile partial, missing, or inconsistent sample membership against an "
            "approved source/reference scope."
        )
    if (
        cardinality.get("status") == "sample_duplicates_observed"
        and cardinality_contract.get("expected_cardinality") != "many_to_one"
    ):
        values["REVIEW_OBSERVED_DUPLICATES"] = (
            "Review duplicate sampled keys and confirm the expected cardinality; left "
            "duplicates are only disqualifying when the declared contract requires "
            "one-to-one keys."
        )
    if cardinality_contract.get("expected_cardinality") == "one_to_one":
        values["LEFT_KEY_UNIQUENESS_FOR_ONE_TO_ONE"] = (
            "For the declared one-to-one contract, prove complete left-key uniqueness "
            "before approval."
        )
    if profile.get("targeted_sample_non_representative"):
        values["TARGETED_SAMPLE_SCOPE"] = (
            "Use targeted non-null rows for lexical format evidence only; exclude them "
            "from representative null-rate and cardinality estimates."
        )
    if reference_kind is None or reference_check.get("status") in {
        "missing_or_unknown_reference",
        "source_specific_dictionary_unavailable",
    }:
        values["REFERENCE_DICTIONARY"] = (
            "Supply a pinned, reviewed reference dictionary or crosswalk for the right-hand key."
        )
    if reference_kind and reference_kind.endswith("_name"):
        values["NO_NAME_ONLY_GEOGRAPHY_JOIN"] = (
            "Add a reviewed code/parent crosswalk; geography names are candidate aids "
            "and cannot be the sole approved key."
        )
        if reference_check.get("composite_parent_key", {}).get("required"):
            values["COMPOSITE_PARENT_DISAMBIGUATION"] = (
                "For repeated municipality or populated-center names, require the "
                "versioned parent geography key and validate the parent-plus-name "
                "composite before any join approval."
            )
    if profile.get("schema_revision_uncertain"):
        values["SCHEMA_REVISION_REVIEW"] = (
            "Reconcile the field profile with the pinned source revision; matching "
            "field keys do not prove unchanged semantics."
        )
    return [_requirement(code, values[code]) for code in sorted(values)]


def _validate_candidate(
    candidate: Mapping[str, Any],
    *,
    ownership: Mapping[str, Any] | None,
    historical_profile: Mapping[str, Any] | None,
    live_profile: Mapping[str, Any] | None,
    reference_profile: Mapping[str, Any],
    input_provenance: Mapping[str, Any],
) -> dict[str, Any]:
    join_id = candidate.get("join_id") or candidate.get("source_join_id_untrusted")
    if not isinstance(join_id, str) or not join_id:
        raise ValueError("JOIN_VALIDATION_JOIN_ID_MISSING")
    source_identity = candidate.get("source_identity")
    dataset_id = candidate.get("dataset_id")
    if not isinstance(source_identity, str) or not source_identity:
        if isinstance(dataset_id, str) and dataset_id:
            source_identity = f"www.datos.gov.co:{dataset_id}"
        else:
            raise ValueError("JOIN_VALIDATION_SOURCE_IDENTITY_MISSING")
    if not isinstance(dataset_id, str) or not dataset_id:
        dataset_id = source_identity.rsplit(":", 1)[-1]
    field_key = candidate.get("left_field_key_sha256")
    if not isinstance(field_key, str) or not SHA256.fullmatch(field_key):
        raise ValueError("JOIN_VALIDATION_LEFT_FIELD_KEY_INVALID")
    reference_kind = _reference_kind(candidate.get("right_reference"))
    profile = _profile_view(ownership, historical_profile, live_profile)
    format_check = _format_check(reference_kind, profile)
    membership = _membership_check(candidate)
    cardinality = _cardinality_check(profile)
    null_rate = _null_rate_check(profile)
    native_presence = _native_presence_check(profile)
    reference_check = _reference_kind_summary(reference_profile, reference_kind)
    cardinality_contract = _expected_cardinality_check(candidate, reference_check)
    invalid_sample = membership["status"] in {
        "invalid_or_missing_sample_metrics",
        "invalid_sample_metrics",
        "ratio_count_mismatch",
    }
    blocked_format = format_check["status"] in {
        "sampled_shape_incompatible",
        "incompatible_observed_type",
    }
    if ownership is None:
        validation_state = "blocked_unbound_field"
    elif invalid_sample:
        validation_state = "blocked_invalid_sample_evidence"
    elif reference_check.get("status") == "reference_dictionary_invalid":
        validation_state = "blocked_reference_dictionary"
    elif blocked_format:
        validation_state = "blocked_sample_format"
    else:
        validation_state = "scoped_review_required"
    disposition = (
        "insufficient_evidence" if validation_state.startswith("blocked_") else "review_required"
    )

    ownership_hash = ownership.get("binding_evidence_sha256") if ownership else None
    field_profile_hash = profile.get("evidence_sha256")
    provenance = {
        "join_id": join_id,
        "input_join_record_sha256": canonical_json_hash(dict(candidate)),
        "join_evidence_sha256": _sha(candidate.get("evidence_sha256")),
        "source_identity": source_identity,
        "left_field_key_sha256": field_key,
        "field_ownership_evidence_sha256": _sha(ownership_hash),
        "field_profile_evidence_sha256": _sha(field_profile_hash),
        "reference_payload_sha256": reference_profile.get("payload_sha256"),
        "reference_manifest_sha256": reference_profile.get("manifest_sha256"),
        "input_artifacts": dict(input_provenance),
        "validator_version": VALIDATOR_VERSION,
    }
    provenance["provenance_sha256"] = canonical_json_hash(provenance)
    validation_id = f"join-validation:{canonical_json_hash(provenance)}"
    requirements = _requirements(
        reference_kind=reference_kind,
        format_check=format_check,
        membership=membership,
        cardinality=cardinality,
        cardinality_contract=cardinality_contract,
        profile=profile,
        ownership=ownership,
        reference_check=reference_check,
    )
    return {
        "record_type": "join_validation_disposition",
        "schema_version": SCHEMA_VERSION,
        "validation_id": validation_id,
        "join_id": join_id,
        "source_identity": source_identity,
        "dataset_id": dataset_id,
        "left_field_key_sha256": field_key,
        "historical_left_field_key_sha256": candidate.get("historical_source_field_key_sha256"),
        "right_reference": reference_kind or candidate.get("right_reference"),
        "join_kind": candidate.get("join_kind"),
        "join_disposition": disposition,
        "validation_state": validation_state,
        "review_required": True,
        "auto_usable": False,
        "semantic_auto_promoted": False,
        "automatic_entity_or_relationship_creation": False,
        "checks": {
            "field_ownership": {
                "status": "exact_current_field_owner"
                if ownership
                else "missing_current_field_owner",
                "evidence_sha256": _sha(ownership_hash),
            },
            "field_profile": {
                "source": profile.get("profile_source"),
                "evidence_sources": list(profile.get("evidence_sources", [])),
                "evidence_sha256": _sha(profile.get("evidence_sha256")),
                "historical_evidence_sha256": _sha(profile.get("historical_evidence_sha256")),
                "live_evidence_sha256": _sha(profile.get("live_evidence_sha256")),
            },
            "sampled_lexical_format": format_check,
            "sampled_membership": membership,
            "sampled_cardinality": cardinality,
            "cardinality_contract": cardinality_contract,
            "sampled_null_rate": null_rate,
            "source_native_presence": native_presence,
            "reference_dictionary": reference_check,
            "global_key_uniqueness": {
                "status": (
                    cardinality_contract["left_key_uniqueness"]["status"]
                    if cardinality_contract["expected_cardinality"]
                    in {"many_to_one", "many_to_many"}
                    else "not_proven"
                ),
                "scope": "complete_left_source_scope",
                "requirement_scope": "expected_cardinality_contract",
                "reason": (
                    "left repetition is valid for declared many-to-one or many-to-many "
                    "joins; aggregate profiles and sampled matches do not prove global "
                    "uniqueness"
                    if cardinality_contract["expected_cardinality"]
                    in {"many_to_one", "many_to_many"}
                    else "aggregate_profiles_and_sampled_matches_do_not prove global uniqueness"
                ),
            },
            "temporal_compatibility": {
                "status": "not_validated",
                "reason": "candidate has no reviewed observation-period/effective-date contract",
            },
            "schema_revision": {
                "status": "uncertain"
                if profile.get("schema_revision_uncertain")
                else "not_observed",
                "source_status": profile.get("schema_revision_status"),
            },
        },
        "remaining_requirements": requirements,
        "provenance": provenance,
        "retention": {
            "raw_rows_retained": False,
            "raw_values_retained": False,
            "value_hashes_retained": False,
            "pii_retained": False,
        },
    }


def _assert_no_forbidden_output(value: object) -> None:
    if isinstance(value, Mapping):
        for key, child in value.items():
            if key in _FORBIDDEN_OUTPUT_KEYS and child not in (None, [], {}):
                raise ValueError(f"JOIN_VALIDATION_RAW_CONTENT:{key}")
            _assert_no_forbidden_output(child)
    elif isinstance(value, list):
        for child in value:
            _assert_no_forbidden_output(child)


def validate_join_candidates(
    candidates: Iterable[Mapping[str, Any]],
    *,
    field_ownership: Mapping[FieldRef, Mapping[str, Any]],
    field_profiles: Mapping[FieldRef, Mapping[str, Any]],
    reference_profile: Mapping[str, Any],
    input_provenance: Mapping[str, Any] | None = None,
    live_profiles: Mapping[FieldRef, Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    """Produce one deterministic, review-only disposition for every candidate."""

    live_profiles = live_profiles or {}
    input_provenance = input_provenance or {}
    records: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    for candidate in candidates:
        join_id = candidate.get("join_id") or candidate.get("source_join_id_untrusted")
        if not isinstance(join_id, str) or not join_id:
            raise ValueError("JOIN_VALIDATION_JOIN_ID_MISSING")
        if join_id in seen_ids:
            raise ValueError("JOIN_VALIDATION_DUPLICATE_JOIN_ID")
        seen_ids.add(join_id)
        source_identity = candidate.get("source_identity")
        if not isinstance(source_identity, str) or not source_identity:
            dataset_id = candidate.get("dataset_id")
            if not isinstance(dataset_id, str) or not dataset_id:
                raise ValueError("JOIN_VALIDATION_SOURCE_IDENTITY_MISSING")
            source_identity = f"www.datos.gov.co:{dataset_id}"
        field_key = candidate.get("left_field_key_sha256")
        if not isinstance(field_key, str) or not SHA256.fullmatch(field_key):
            raise ValueError("JOIN_VALIDATION_LEFT_FIELD_KEY_INVALID")
        owner = field_ownership.get((source_identity, field_key))
        historical = field_profiles.get((source_identity, field_key))
        live = live_profiles.get((source_identity, field_key))
        record = _validate_candidate(
            candidate,
            ownership=owner,
            historical_profile=historical,
            live_profile=live,
            reference_profile=reference_profile,
            input_provenance=input_provenance,
        )
        _assert_no_forbidden_output(record)
        records.append(record)
    records.sort(key=lambda record: (record["join_id"], record["validation_id"]))
    disposition_counts = Counter(record["join_disposition"] for record in records)
    state_counts = Counter(record["validation_state"] for record in records)
    profile_source_counts = Counter(
        record["checks"]["field_profile"]["source"] or "unavailable" for record in records
    )
    summary = {
        "candidate_count": len(records),
        "unique_join_id_count": len(seen_ids),
        "join_disposition_counts": dict(sorted(disposition_counts.items())),
        "validation_state_counts": dict(sorted(state_counts.items())),
        "field_profile_source_counts": dict(sorted(profile_source_counts.items())),
        "all_candidates_emitted": len(records) == len(seen_ids),
        "approved_join_count": 0,
        "auto_usable_count": 0,
        "automatic_entity_or_relationship_creation": False,
        "global_key_uniqueness_proven": False,
        "global_left_key_uniqueness_required_for_all": False,
        "left_key_uniqueness_contract": "required_only_for_explicit_one_to_one",
        "temporal_compatibility_proven": False,
    }
    return {"records": records, "summary": summary}


def _manifest_artifact(root: Path, manifest: Mapping[str, Any], name: str) -> dict[str, Any]:
    artifacts = manifest.get("artifacts")
    declaration = artifacts.get(name) if isinstance(artifacts, Mapping) else None
    if not isinstance(declaration, Mapping):
        raise ValueError(f"JOIN_VALIDATION_ARTIFACT_NOT_DECLARED:{name}")
    expected_hash = declaration.get("sha256")
    if not isinstance(expected_hash, str) or not SHA256.fullmatch(expected_hash):
        raise ValueError(f"JOIN_VALIDATION_ARTIFACT_DECLARATION_INVALID:{name}")
    path = (root / name).resolve()
    if not path.is_file() or not path.is_relative_to(root.resolve()):
        raise ValueError(f"JOIN_VALIDATION_ARTIFACT_MISSING:{name}")
    actual_hash = sha256_file(path)
    if actual_hash != expected_hash:
        raise ValueError(f"JOIN_VALIDATION_ARTIFACT_HASH_MISMATCH:{name}")
    expected_count = declaration.get("records")
    observed_count = sum(1 for _ in read_jsonl_gz(path)) if name.endswith(".jsonl.gz") else None
    if expected_count is not None and observed_count != expected_count:
        raise ValueError(f"JOIN_VALIDATION_ARTIFACT_COUNT_MISMATCH:{name}")
    return {
        "path": name,
        "sha256": actual_hash,
        "records": observed_count,
    }


def _load_release_inputs(
    data_root: Path,
) -> tuple[list[dict[str, Any]], dict[str, Any], dict[str, Any], dict[str, Any], dict[str, Any]]:
    source_root = (data_root / "source-foundation").resolve()
    root_manifest = _json(source_root / "manifest.json")
    socrata_manifest = _json(source_root / "socrata" / "manifest.json")
    live_manifest = _json(source_root / "live-socrata" / "manifest.json")
    geography_root = (data_root / "geography").resolve()
    geography_manifest = _json(geography_root / "manifest.json")

    join_artifact = _manifest_artifact(
        source_root / "socrata", socrata_manifest, "source-observed-join-refs.jsonl.gz"
    )
    ledger_artifact = _manifest_artifact(
        source_root / "socrata", socrata_manifest, "source-field-ledger.jsonl.gz"
    )
    ownership_artifact = _manifest_artifact(source_root, root_manifest, "field-ownership.jsonl.gz")
    live_artifact = _manifest_artifact(
        source_root / "live-socrata", live_manifest, "value-profiles.jsonl.gz"
    )
    candidates = list(read_jsonl_gz(source_root / "socrata" / join_artifact["path"]))
    field_ledger = list(read_jsonl_gz(source_root / "socrata" / ledger_artifact["path"]))
    ownership_rows = list(read_jsonl_gz(source_root / ownership_artifact["path"]))
    live_rows = list(read_jsonl_gz(source_root / "live-socrata" / live_artifact["path"]))
    field_ownership = _unique_index(
        ownership_rows, key_name="source_field_key_sha256", label="ownership"
    )
    field_profiles = _unique_index(
        field_ledger, key_name="source_field_key_sha256", label="profile"
    )
    live_profiles = _live_profile_index(live_rows)
    live_ownership_rows = sum(
        1
        for row in ownership_rows
        if row.get("evidence_kind", "").startswith("live_")
        or any(key.startswith("live_") for key in row)
    )
    reference = _json(geography_root / "divipola-observed-2024-12-30.json")
    reference_profile = _reference_profile(
        reference, geography_manifest, path=geography_root / "manifest.json"
    )
    provenance = {
        "join_candidates": join_artifact,
        "field_profiles": ledger_artifact,
        "field_ownership": ownership_artifact,
        "live_profiles": {
            "component": "live-socrata",
            "artifact": live_artifact,
        },
        "field_ownership_live_aggregate_rows": live_ownership_rows,
        "source_foundation_manifest_sha256": sha256_file(source_root / "manifest.json"),
        "reference_payload_sha256": reference_profile["payload_sha256"],
        "reference_manifest_sha256": reference_profile["manifest_sha256"],
    }
    return (
        candidates,
        field_ownership,
        field_profiles,
        live_profiles,
        {"profile": reference_profile, "provenance": provenance},
    )


def _report(summary: Mapping[str, Any], reference_profile: Mapping[str, Any]) -> str:
    dispositions = summary.get("join_disposition_counts", {})
    states = summary.get("validation_state_counts", {})
    profile_sources = json.dumps(
        dict(summary.get("field_profile_source_counts", {})), sort_keys=True
    )
    municipality = reference_profile.get("levels", {}).get("municipality", {})
    municipality_name_duplicates = municipality.get("normalized_name_duplicate_buckets", 0)
    municipality_composite_duplicates = municipality.get(
        "composite_parent_name_duplicate_buckets", 0
    )
    lines = [
        "# Scoped source join validation",
        "",
        "Status: **PASS for candidate coverage and retention invariants**",
        "",
        "This is an offline, review-only validation of historical join candidates.",
        "It is not semantic approval, a global key proof, or an entity/relationship merge.",
        "",
        f"- Candidates emitted exactly: `{summary.get('candidate_count', 0)}`",
        f"- Join dispositions: `{json.dumps(dict(dispositions), sort_keys=True)}`",
        f"- Validation states: `{json.dumps(dict(states), sort_keys=True)}`",
        f"- Field-profile evidence sources: `{profile_sources}`",
        "- Approved joins: `0`",
        "- Automatic entity/relationship creation: `false`",
        "- Network requests: `0`",
        "- Raw rows/values/PII retained by this validator: `false`",
        "",
        "## Evidence boundary",
        "",
        "Historical match ratios are reported only as bounded sample membership evidence.",
        "Aggregate distinct/non-null counts are reported only as bounded sample cardinality",
        "signals. The reference dictionary is checked for its own shape and key counts, but",
        "left-side values are not retained, so membership cannot be recomputed here.",
        "",
        f"- Reference dictionary valid: `{bool(reference_profile.get('valid'))}`",
        f"- Reference units summarized: `{reference_profile.get('unit_count', 0)}`",
        f"- Municipality normalized-name duplicate buckets: `{municipality_name_duplicates}`",
        f"- Municipality parent-plus-name duplicate buckets: `{municipality_composite_duplicates}`",
        "- Global left-key uniqueness: **not a blanket requirement**; it is required only "
        "for an explicitly one-to-one contract",
        "- Expected cardinality contract: **required per candidate**; repeated left keys "
        "are valid for many-to-one fact-to-DIVIPOLA joins",
        "- Right dictionary key uniqueness and per-row runtime validation: **required "
        "before execution**",
        "- Temporal compatibility/effective-date alignment: **not validated**",
        "- Semantic field meaning and identifier scheme: **review required**",
        "- Municipality name-only identity: **ambiguous; versioned parent key required**",
        "",
        "## Remaining work",
        "",
        "Each candidate disposition contains stable evidence hashes and actionable requirements.",
        "A future approval must separately pin the source revision, review field meaning/grain",
        "and identifier scheme, declare the expected cardinality, enforce right-key uniqueness",
        "and per-row runtime validation, and bind observation periods to the reference effective",
        "date/version. Left-key uniqueness is required only for an explicit one-to-one contract;",
        "geography names remain candidate aids only.",
        "",
    ]
    return "\n".join(lines)


def build_validation(data_root: Path, output_dir: Path) -> dict[str, Any]:
    """Build the deterministic release artifact from checked-in offline evidence."""

    candidates, ownership, profiles, live_profiles, reference_inputs = _load_release_inputs(
        Path(data_root)
    )
    validation = validate_join_candidates(
        candidates,
        field_ownership=ownership,
        field_profiles=profiles,
        live_profiles=live_profiles,
        reference_profile=reference_inputs["profile"],
        input_provenance=reference_inputs["provenance"],
    )
    summary = validation["summary"]
    reference_profile = reference_inputs["profile"]
    output_dir = Path(output_dir).resolve()
    output_dir.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(
        prefix=".join-validation-", dir=output_dir.parent
    ) as temp_name:
        stage = Path(temp_name)
        candidate_path = stage / "candidate-dispositions.jsonl.gz"
        reference_path = stage / "reference-summary.json"
        report_path = stage / "REPORT.md"
        _write_jsonl_gz(candidate_path, validation["records"])
        _write_json(reference_path, reference_profile)
        report_path.write_text(_report(summary, reference_profile), encoding="utf-8")
        artifacts = {
            candidate_path.name: {
                "sha256": sha256_file(candidate_path),
                "records": len(validation["records"]),
            },
            reference_path.name: {"sha256": sha256_file(reference_path), "records": None},
            report_path.name: {"sha256": sha256_file(report_path), "records": None},
        }
        manifest = {
            "version": MANIFEST_SCHEMA,
            "schema_version": MANIFEST_SCHEMA,
            "validator_version": VALIDATOR_VERSION,
            "status": "PASS",
            "raw_rows_retained": False,
            "raw_values_retained": False,
            "value_hashes_retained": False,
            "pii_retained": False,
            "semantic_auto_promoted": False,
            "coverage": summary,
            "inputs": reference_inputs["provenance"],
            "artifacts": artifacts,
            "reference": {
                "payload_sha256": reference_profile["payload_sha256"],
                "manifest_sha256": reference_profile["manifest_sha256"],
                "valid": reference_profile["valid"],
            },
            "policies": {
                "no_network": True,
                "raw_rows_retained": False,
                "raw_values_retained": False,
                "value_hashes_retained": False,
                "pii_retained": False,
                "semantic_auto_promoted": False,
                "auto_usable": False,
                "automatic_entity_or_relationship_creation": False,
                "global_key_uniqueness_proven": False,
                "temporal_compatibility_proven": False,
            },
        }
        _write_json(stage / "manifest.json", manifest)
        output_dir.mkdir(parents=True, exist_ok=True)
        for path in sorted(stage.iterdir(), key=lambda item: item.name):
            os.replace(path, output_dir / path.name)
    return manifest


def _parser() -> argparse.ArgumentParser:
    default_data = Path(__file__).resolve().parent / "data"
    parser = argparse.ArgumentParser(
        description="Validate source-foundation join candidates from offline aggregate evidence."
    )
    parser.add_argument("--data", type=Path, default=default_data)
    parser.add_argument(
        "--output",
        type=Path,
        default=default_data / "source-foundation" / "join-validation",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    manifest = build_validation(args.data, args.output)
    print(json.dumps(manifest["coverage"], sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
