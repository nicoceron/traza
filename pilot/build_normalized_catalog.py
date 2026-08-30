#!/usr/bin/env python3
"""Validate and materialize the batch-normalized Datos.gov.co catalog.

This stage does not infer new semantics. It validates the canonical contract,
merges batch outputs, creates graph-ready identities, and emits DuckDB/Parquet
tables while keeping every candidate review-gated.
"""

from __future__ import annotations

import argparse
import gzip
import hashlib
import io
import json
import re
import shutil
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

import duckdb


FILE_MAP = {
    "datasets": "normalized-datasets.jsonl.gz",
    "fields": "normalized-fields.jsonl.gz",
    "candidates": "normalized-semantic-candidates.jsonl.gz",
    "joins": "normalized-joins.jsonl.gz",
    "issues": "normalization-issues.jsonl.gz",
}

HEX_64 = re.compile(r"^[0-9a-f]{64}$")
EMAIL_VALUE = re.compile(r"(?i)\b[a-z0-9._%+-]+@[a-z0-9.-]+\.[a-z]{2,}\b")
BANNED_RETAINED_KEYS = {
    "raw_value", "raw_values", "sample_value", "sample_values", "raw_row", "raw_rows",
    "sample_row", "sample_rows", "value_examples", "example_values", "date_min", "date_max",
    "authorization", "x_app_token", "socrata_app_token", "api_key", "secret",
}
CONFIDENCE_SCALE = {"low": 0.25, "medium": 0.5, "high": 0.75}
REFERENCE_ALIASES = {
    "department_code": "divipola_department_code",
    "department_name": "divipola_department_name",
    "municipality_code": "divipola_municipality_code",
    "municipality_name": "divipola_municipality_name",
    "population_center_code": "divipola_population_center_code",
    "population_center_name": "divipola_population_center_name",
}
CANONICAL_CANDIDATE_TYPES = {
    "observed_type", "field_role", "domain", "entity_type", "geographic_grain", "temporal_grain",
    "measure_type", "decision_use", "reference_type", "privacy_signal", "quality_signal",
    "source_claim", "unknown",
}
CANONICAL_ISSUE_TYPES = {
    "join_evidence_below_threshold", "privacy_signal_observed", "measure_unit_unknown",
    "low_cardinality_evidence", "sample_duplicate_candidate", "field_evidence_incomplete",
    "type_quality_conflict", "high_missingness", "bounded_sample_only", "missing_status_inferred",
    "access_or_partial_evidence", "insufficient_or_empty_evidence", "unsupported_semantics_unknown",
    "field_quality_signal", "other_normalization_issue",
}


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)


def stable_hash(*parts: Any) -> str:
    return hashlib.sha256(canonical_json(parts).encode("utf-8")).hexdigest()


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def iter_jsonl(path: Path) -> Iterable[dict[str, Any]]:
    opener = gzip.open if path.suffix == ".gz" else open
    with opener(path, "rt", encoding="utf-8") as handle:
        for line_number, line in enumerate(handle, 1):
            if not line.strip():
                continue
            try:
                value = json.loads(line)
            except json.JSONDecodeError as exc:
                raise ValueError(f"invalid JSONL at {path}:{line_number}: {exc}") from exc
            if not isinstance(value, dict):
                raise ValueError(f"non-object JSONL at {path}:{line_number}")
            yield value


def write_jsonl_gz(path: Path, rows: Iterable[dict[str, Any]]) -> None:
    with path.open("wb") as raw:
        with gzip.GzipFile(fileobj=raw, mode="wb", mtime=0) as compressed:
            with io.TextIOWrapper(compressed, encoding="utf-8", newline="\n") as handle:
                for row in rows:
                    handle.write(canonical_json(row))
                    handle.write("\n")


def load_catalog(path: Path) -> list[str]:
    ids: list[str] = []
    for row in iter_jsonl(path):
        dataset_id = row.get("resource", {}).get("id") or row.get("id") or row.get("dataset_id")
        if not dataset_id:
            raise ValueError(f"catalog record has no dataset ID: {canonical_json(row)[:300]}")
        ids.append(str(dataset_id))
    if len(ids) != len(set(ids)):
        raise ValueError("canonical catalog contains duplicate dataset IDs")
    return ids


def required_keys(contract: dict[str, Any], kind: str) -> set[str]:
    return set(contract["files"][kind]["required"])


def require_keys(row: dict[str, Any], required: set[str], label: str) -> None:
    missing = sorted(required - row.keys())
    if missing:
        raise ValueError(f"{label}: missing required keys {missing}")


def require_enum(value: Any, allowed: set[str], label: str) -> None:
    if value not in allowed:
        raise ValueError(f"{label}: invalid enum {value!r}")


def require_enum_list(value: Any, allowed: set[str], label: str) -> None:
    if not isinstance(value, list):
        raise ValueError(f"{label}: expected list, got {type(value).__name__}")
    invalid = sorted({str(item) for item in value if item not in allowed})
    if invalid:
        raise ValueError(f"{label}: invalid enum values {invalid}")


def require_confidence(value: Any, label: str) -> None:
    if value is None:
        return
    if isinstance(value, str) and value.strip().lower() in {"none", "unknown", "null", ""}:
        return
    if isinstance(value, str) and value.strip().lower() in CONFIDENCE_SCALE:
        return
    if isinstance(value, dict):
        score = value.get("score")
        level = value.get("level")
        if isinstance(score, (int, float)) and not isinstance(score, bool) and 0 <= float(score) <= 1:
            return
        if isinstance(level, str) and level.strip().lower() in CONFIDENCE_SCALE:
            return
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not 0 <= float(value) <= 1:
        raise ValueError(f"{label}: confidence must be null, low/medium/high, or between 0 and 1")


def require_false(value: Any, label: str) -> None:
    if value is not False:
        raise ValueError(f"{label}: must be false")


def raw_dataset_id(value: Any) -> str:
    text = str(value or "")
    return text.removeprefix("datos_gov_co:")


def canonical_reference(value: Any) -> str:
    text = str(value or "unknown").strip().lower().replace("-", "_").replace(" ", "_")
    if text.startswith("divipola:"):
        text = text.split(":", 1)[1]
    return REFERENCE_ALIASES.get(text, text)


def canonical_candidate(candidate_type: Any, canonical_value: Any) -> tuple[str, Any]:
    kind = str(candidate_type or "unknown").strip().lower().replace("-", "_").replace(" ", "_")
    value = canonical_value
    value_text = str(value or "unknown").strip().lower().replace("-", "_").replace(" ", "_")
    if kind in {"measure_candidate", "measure_shape"}:
        return "measure_type", "generic_numeric" if value_text in {"measure_candidate", "measure_shape", "unknown"} else value_text
    if kind == "identifier_candidate":
        return "reference_type", canonical_reference(value_text or "generic_identifier")
    if kind == "geographic_dimension_candidate":
        if value_text.startswith("divipola_") or value_text in REFERENCE_ALIASES:
            return "reference_type", canonical_reference(value_text)
        return "field_role", "geographic_dimension_candidate"
    if kind in {"time_dimension_candidate", "temporal_dimension"}:
        if value_text in {"date", "day", "week", "month", "quarter", "semester", "year", "period", "instant"}:
            return "temporal_grain", value_text
        return "field_role", "time_dimension_candidate"
    if kind == "personal_data_signal":
        return "privacy_signal", value_text
    if kind == "domain_claim":
        return "domain", value_text
    if kind == "reference_type":
        return "reference_type", canonical_reference(value_text)
    if kind == "field_role":
        role_aliases = {
            "geographic_dimension": "geographic_dimension_candidate",
            "temporal_dimension": "time_dimension_candidate",
            "temporal_dimension_candidate": "time_dimension_candidate",
            "generic_identifier": "identifier_candidate",
            "generic_numeric": "measure_candidate",
        }
        return kind, role_aliases.get(value_text, value_text)
    return (kind if kind in CANONICAL_CANDIDATE_TYPES else "unknown"), value


def canonical_issue_type(value: Any) -> str:
    text = str(value or "unknown").strip().lower().replace("-", "_").replace(" ", "_")
    if ("divipola" in text or "reference_match" in text) and any(term in text for term in ("below", "subthreshold")):
        return "join_evidence_below_threshold"
    if any(term in text for term in ("privacy", "personal_data", "contact_like", "contact_pattern", "phone", "email")):
        return "privacy_signal_observed"
    if "measure" in text and any(term in text for term in ("unit", "unsupported")):
        return "measure_unit_unknown"
    if any(term in text for term in ("constant", "low_cardinality", "single_observed_value")):
        return "low_cardinality_evidence"
    if "duplicate" in text:
        return "sample_duplicate_candidate"
    if any(term in text for term in ("field_absent", "field_count_mismatch", "missing_field_profile", "no_observed_field")):
        return "field_evidence_incomplete"
    if any(term in text for term in ("mixed_observed", "declared_type_mismatch", "metadata_type_conflict", "low_dominant_type", "nested_or_array")):
        return "type_quality_conflict"
    if any(term in text for term in ("high_missingness", "null_heavy", "null_fraction")):
        return "high_missingness"
    if "bounded_sample" in text or "bounded_sample_smaller" in text:
        return "bounded_sample_only"
    if "missing_top_level_status" in text:
        return "missing_status_inferred"
    if any(term in text for term in ("request_fail", "count_request_failed", "count_unavailable", "partial_live", "partial_evidence", "incomplete_live", "missing_live", "blocked_current_live", "absent_live_row_count", "missing_count", "missing_live_stage")):
        return "access_or_partial_evidence"
    if any(term in text for term in ("insufficient", "zero_rows", "empty_", "absent_value", "absent_live_value")):
        return "insufficient_or_empty_evidence"
    if any(term in text for term in ("unsupported_semantics", "unsupported_domain", "source_claim", "untrusted_metadata", "semantics_unresolved", "geography_unknown")):
        return "unsupported_semantics_unknown"
    if "quality" in text:
        return "field_quality_signal"
    return "other_normalization_issue"


def deduplicate_canonical_rows(rows: dict[str, list[dict[str, Any]]]) -> dict[str, int]:
    deduplicated: dict[str, int] = {}
    for kind, id_key in (("candidates", "candidate_id"), ("joins", "join_id"), ("issues", "issue_id")):
        grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for row in rows[kind]:
            grouped[str(row[id_key])].append(row)
        merged_rows: list[dict[str, Any]] = []
        removed = 0
        for object_id, items in grouped.items():
            items.sort(key=canonical_json)
            base = dict(items[0])
            if len(items) > 1:
                removed += len(items) - 1
                source_id_key = {
                    "candidates": "source_candidate_id_untrusted",
                    "joins": "source_join_id_untrusted",
                    "issues": "source_issue_id_untrusted",
                }[kind]
                source_ids = sorted({str(item.get(source_id_key) or item[id_key]) for item in items})
                base["canonical_source_record_count"] = len(items)
                base["source_object_ids_untrusted"] = source_ids
                confidence_values = [nullable_float(item.get("confidence")) for item in items]
                confidence_values = [value for value in confidence_values if value is not None]
                if confidence_values and "confidence" in base:
                    base["confidence"] = max(confidence_values)
                for numeric_key in ("evidence_count", "tested_count", "matched_count", "observed_match_ratio"):
                    values = [item.get(numeric_key) for item in items if isinstance(item.get(numeric_key), (int, float)) and not isinstance(item.get(numeric_key), bool)]
                    if values:
                        base[numeric_key] = max(values)
            merged_rows.append(base)
        rows[kind] = merged_rows
        deduplicated[kind] = removed
    return deduplicated


def canonicalize_batch_rows(rows: dict[str, list[dict[str, Any]]]) -> None:
    """Collapse raw/canonical ID spelling variants into one contract identity."""
    for row in rows["datasets"]:
        raw_id = raw_dataset_id(row.get("dataset_id") or row.get("canonical_dataset_id"))
        row["dataset_id"] = raw_id
        row["canonical_dataset_id"] = f"datos_gov_co:{raw_id}"
        try:
            row["batch_number"] = int(row.get("batch_number"))
        except (TypeError, ValueError):
            pass

    field_id_map: dict[str, str] = {}
    for row in rows["fields"]:
        raw_id = raw_dataset_id(row.get("dataset_id"))
        source_id = str(row.get("field_id") or "")
        canonical_id = f"field:{raw_id}:{row.get('source_field_key_sha256')}"
        row["dataset_id"] = raw_id
        row["field_id"] = canonical_id
        if source_id and source_id != canonical_id:
            row["source_field_id_untrusted"] = source_id
        field_id_map[source_id] = canonical_id
        field_id_map[canonical_id] = canonical_id
        matches = row.get("reference_matches")
        if isinstance(matches, dict):
            normalized_matches = []
            for reference, evidence in sorted(matches.items()):
                evidence = evidence if isinstance(evidence, dict) else {}
                normalized_matches.append({
                    "reference_type": canonical_reference(reference),
                    "tested_count": evidence.get("tested_count", evidence.get("tested")),
                    "matched_count": evidence.get("matched_count", evidence.get("matched")),
                    "observed_match_ratio": evidence.get("observed_match_ratio", evidence.get("ratio")),
                })
            row["reference_matches"] = normalized_matches
        elif isinstance(matches, list):
            for match in matches:
                if not isinstance(match, dict):
                    continue
                reference = match.get("reference_type") or match.get("reference")
                match["reference_type"] = canonical_reference(reference)

    for row in rows["candidates"]:
        raw_id = raw_dataset_id(row.get("dataset_id"))
        source_id = str(row.get("candidate_id") or "")
        source_field_id = row.get("field_id") or ""
        field_id = field_id_map.get(str(source_field_id), str(source_field_id)) if source_field_id else ""
        row["dataset_id"] = raw_id
        row["field_id"] = field_id
        row["candidate_type"], row["canonical_value"] = canonical_candidate(
            row.get("candidate_type"), row.get("canonical_value")
        )
        row["candidate_id"] = f"candidate:{stable_hash(raw_id, field_id, row.get('candidate_type'), row.get('canonical_value'), row.get('evidence_hash'))}"
        if source_id and source_id != row["candidate_id"]:
            row["source_candidate_id_untrusted"] = source_id

    for row in rows["joins"]:
        raw_id = raw_dataset_id(row.get("left_dataset_id"))
        source_id = str(row.get("join_id") or "")
        source_field_id = str(row.get("left_field_id") or "")
        field_id = field_id_map.get(source_field_id, source_field_id)
        row["left_dataset_id"] = raw_id
        row["left_field_id"] = field_id
        row["right_reference"] = canonical_reference(row.get("right_reference"))
        row["join_id"] = f"join:{stable_hash(raw_id, field_id, row.get('right_reference'), row.get('join_kind'), row.get('evidence_hash'))}"
        if source_id and source_id != row["join_id"]:
            row["source_join_id_untrusted"] = source_id

    for row in rows["issues"]:
        raw_id = raw_dataset_id(row.get("dataset_id"))
        source_id = str(row.get("issue_id") or "")
        source_field_id = row.get("field_id") or ""
        field_id = field_id_map.get(str(source_field_id), str(source_field_id)) if source_field_id else ""
        row["dataset_id"] = raw_id
        row["field_id"] = field_id
        source_issue_type = row.get("issue_type")
        row["issue_type"] = canonical_issue_type(source_issue_type)
        if source_issue_type != row["issue_type"]:
            row["source_issue_type_untrusted"] = source_issue_type
        row["issue_id"] = f"issue:{stable_hash(raw_id, field_id, row.get('issue_type'), row.get('evidence_hash'))}"
        row["auto_usable"] = False
        if source_id and source_id != row["issue_id"]:
            row["source_issue_id_untrusted"] = source_id


def walk_policy_violations(value: Any, path: str = "$") -> Iterable[str]:
    if isinstance(value, dict):
        for key, child in value.items():
            normalized = str(key).lower().replace("-", "_")
            child_path = f"{path}.{key}"
            if normalized in BANNED_RETAINED_KEYS:
                yield f"banned retained key {child_path}"
            yield from walk_policy_violations(child, child_path)
    elif isinstance(value, list):
        for index, child in enumerate(value):
            yield from walk_policy_violations(child, f"{path}[{index}]")
    elif isinstance(value, str) and EMAIL_VALUE.search(value):
        yield f"email-like raw value at {path}"


def validate_batch(
    batch_number: int,
    batch_dir: Path,
    contract: dict[str, Any],
    expected_by_ordinal: dict[int, str],
) -> tuple[dict[str, list[dict[str, Any]]], dict[str, Any]]:
    normalized_dir = batch_dir / "normalized"
    rows: dict[str, list[dict[str, Any]]] = {}
    source_files: dict[str, dict[str, Any]] = {}
    for kind, filename in FILE_MAP.items():
        path = normalized_dir / filename
        if not path.exists():
            raise ValueError(f"batch {batch_number:02d}: missing {path}")
        current = list(iter_jsonl(path))
        rows[kind] = current
        source_files[kind] = {"path": str(path), "count": len(current), "sha256": sha256_file(path)}

    canonicalize_batch_rows(rows)
    canonical_deduplications = deduplicate_canonical_rows(rows)

    enums = {key: set(values) for key, values in contract["enums"].items()}
    version = contract["contract_version"]
    for kind, current in rows.items():
        required = required_keys(contract, kind)
        for index, row in enumerate(current, 1):
            label = f"batch {batch_number:02d} {kind} row {index}"
            require_keys(row, required, label)
            if row.get("contract_version") != version:
                raise ValueError(f"{label}: contract version mismatch")
            violations = list(walk_policy_violations(row))
            if violations:
                raise ValueError(f"{label}: retention-policy violation: {violations[0]}")

    dataset_ids: set[str] = set()
    ordinals: set[int] = set()
    for row in rows["datasets"]:
        label = f"dataset {row.get('dataset_id')}"
        ordinal = row.get("catalog_ordinal")
        dataset_id = row.get("dataset_id")
        if not isinstance(ordinal, int) or expected_by_ordinal.get(ordinal) != dataset_id:
            raise ValueError(f"{label}: canonical ordinal/ID mismatch at {ordinal}")
        if row.get("canonical_dataset_id") != f"datos_gov_co:{dataset_id}":
            raise ValueError(f"{label}: invalid canonical_dataset_id")
        if row.get("batch_number") != batch_number:
            raise ValueError(f"{label}: incorrect batch number")
        if dataset_id in dataset_ids or ordinal in ordinals:
            raise ValueError(f"{label}: duplicate dataset ID or ordinal")
        dataset_ids.add(dataset_id)
        ordinals.add(ordinal)
        require_enum(row.get("evidence_status"), enums["evidence_status"], f"{label}.evidence_status")
        require_enum(row.get("semantic_disposition"), enums["semantic_disposition"], f"{label}.semantic_disposition")
        require_enum_list(row.get("domains"), enums["domain"], f"{label}.domains")
        require_enum_list(row.get("entity_types"), enums["entity_type"], f"{label}.entity_types")
        require_enum_list(row.get("geographic_grains"), enums["geographic_grain"], f"{label}.geographic_grains")
        require_enum_list(row.get("temporal_grains"), enums["temporal_grain"], f"{label}.temporal_grains")
        require_enum_list(row.get("decision_uses"), enums["decision_use"], f"{label}.decision_uses")
        require_enum(row.get("privacy_level"), enums["privacy_level"], f"{label}.privacy_level")
        require_confidence(row.get("confidence"), f"{label}.confidence")
        require_false(row.get("auto_usable"), f"{label}.auto_usable")
        source_hash = row.get("source_record_sha256")
        if not isinstance(source_hash, str) or not HEX_64.fullmatch(source_hash):
            raise ValueError(f"{label}: invalid source_record_sha256")

    field_ids: set[str] = set()
    for row in rows["fields"]:
        label = f"field {row.get('field_id')}"
        dataset_id = row.get("dataset_id")
        key_hash = row.get("source_field_key_sha256")
        if dataset_id not in dataset_ids:
            raise ValueError(f"{label}: dataset not in batch")
        if not isinstance(key_hash, str) or not HEX_64.fullmatch(key_hash):
            raise ValueError(f"{label}: invalid source field hash")
        if row.get("field_id") != f"field:{dataset_id}:{key_hash}":
            raise ValueError(f"{label}: field identity does not follow contract")
        if row["field_id"] in field_ids:
            raise ValueError(f"{label}: duplicate field ID")
        field_ids.add(row["field_id"])
        require_enum(row.get("observed_type"), enums["observed_type"], f"{label}.observed_type")
        require_enum_list(row.get("roles"), enums["field_role"], f"{label}.roles")
        require_confidence(row.get("confidence"), f"{label}.confidence")
        require_false(row.get("auto_usable"), f"{label}.auto_usable")
        for match in row.get("reference_matches") or []:
            if not isinstance(match, dict):
                raise ValueError(f"{label}: reference match is not an object")
            reference = match.get("reference_type") or match.get("reference")
            require_enum(reference, enums["reference_type"], f"{label}.reference_match")

    candidate_ids: set[str] = set()
    for row in rows["candidates"]:
        label = f"candidate {row.get('candidate_id')}"
        if row.get("dataset_id") not in dataset_ids:
            raise ValueError(f"{label}: dataset not in batch")
        if row.get("field_id") not in (None, "") and row.get("field_id") not in field_ids:
            raise ValueError(f"{label}: unknown field ID")
        if not str(row.get("candidate_id", "")).startswith("candidate:"):
            raise ValueError(f"{label}: invalid candidate ID")
        if row["candidate_id"] in candidate_ids:
            raise ValueError(f"{label}: duplicate candidate ID")
        candidate_ids.add(row["candidate_id"])
        require_enum(row.get("trust_class"), enums["trust_class"], f"{label}.trust_class")
        require_enum(row.get("candidate_type"), CANONICAL_CANDIDATE_TYPES, f"{label}.candidate_type")
        candidate_enum = {
            "observed_type": "observed_type",
            "field_role": "field_role",
            "domain": "domain",
            "entity_type": "entity_type",
            "geographic_grain": "geographic_grain",
            "temporal_grain": "temporal_grain",
            "measure_type": "measure_type",
            "decision_use": "decision_use",
            "reference_type": "reference_type",
        }.get(row.get("candidate_type"))
        if candidate_enum:
            require_enum(row.get("canonical_value"), enums[candidate_enum], f"{label}.canonical_value")
        require_confidence(row.get("confidence"), f"{label}.confidence")
        if row.get("review_required") is not True:
            raise ValueError(f"{label}: review_required must be true")
        require_false(row.get("auto_usable"), f"{label}.auto_usable")

    join_ids: set[str] = set()
    for row in rows["joins"]:
        label = f"join {row.get('join_id')}"
        if raw_dataset_id(row.get("left_dataset_id")) not in dataset_ids or row.get("left_field_id") not in field_ids:
            raise ValueError(f"{label}: invalid left endpoint")
        require_enum(row.get("join_kind"), enums["join_kind"], f"{label}.join_kind")
        require_enum(row.get("right_reference"), enums["reference_type"], f"{label}.right_reference")
        if not str(row.get("join_id", "")).startswith("join:") or row["join_id"] in join_ids:
            raise ValueError(f"{label}: invalid or duplicate join ID")
        join_ids.add(row["join_id"])
        ratio = row.get("observed_match_ratio")
        if ratio is not None and (not isinstance(ratio, (int, float)) or not 0 <= float(ratio) <= 1):
            raise ValueError(f"{label}: invalid match ratio")
        if str(row.get("right_reference", "")).startswith("divipola_") and (ratio is None or ratio < 0.5):
            raise ValueError(f"{label}: prohibited low-evidence DIVIPOLA join")
        require_confidence(row.get("confidence"), f"{label}.confidence")
        if row.get("review_required") is not True:
            raise ValueError(f"{label}: review_required must be true")
        require_false(row.get("auto_usable"), f"{label}.auto_usable")

    issue_ids: set[str] = set()
    for row in rows["issues"]:
        label = f"issue {row.get('issue_id')}"
        if row.get("dataset_id") not in dataset_ids:
            raise ValueError(f"{label}: dataset not in batch")
        if row.get("field_id") not in (None, "") and row.get("field_id") not in field_ids:
            raise ValueError(f"{label}: unknown field ID")
        require_enum(row.get("severity"), enums["severity"], f"{label}.severity")
        require_enum(row.get("issue_type"), CANONICAL_ISSUE_TYPES, f"{label}.issue_type")
        if not str(row.get("issue_id", "")).startswith("issue:") or row["issue_id"] in issue_ids:
            raise ValueError(f"{label}: invalid or duplicate issue ID")
        issue_ids.add(row["issue_id"])
        if row.get("review_required") is not True:
            raise ValueError(f"{label}: review_required must be true")
        require_false(row.get("auto_usable"), f"{label}.auto_usable")

    return rows, {
        "batch_number": batch_number,
        "files": source_files,
        "counts": {key: len(value) for key, value in rows.items()},
        "canonical_deduplications": canonical_deduplications,
    }


def nullable_int(value: Any) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def nullable_float(value: Any) -> float | None:
    if isinstance(value, dict):
        score = value.get("score")
        if isinstance(score, (int, float)) and not isinstance(score, bool):
            return float(score)
        return CONFIDENCE_SCALE.get(str(value.get("level") or "").strip().lower())
    if isinstance(value, str):
        return CONFIDENCE_SCALE.get(value.strip().lower())
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def build_database(output: Path, rows: dict[str, list[dict[str, Any]]]) -> tuple[dict[str, int], list[dict[str, Any]]]:
    database = output / "normalized-catalog.duckdb"
    if database.exists():
        database.unlink()
    connection = duckdb.connect(str(database))
    connection.execute("BEGIN TRANSACTION")
    connection.execute("CREATE TABLE datasets(contract_version VARCHAR, catalog_ordinal INTEGER PRIMARY KEY, dataset_id VARCHAR UNIQUE, canonical_dataset_id VARCHAR UNIQUE, batch_number INTEGER, evidence_status VARCHAR, semantic_disposition VARCHAR, confidence DOUBLE, semantic_summary VARCHAR, row_count_json JSON, sample_rows_observed BIGINT, observed_field_count BIGINT, domains_json JSON, entity_types_json JSON, geographic_grains_json JSON, temporal_grains_json JSON, decision_uses_json JSON, privacy_level VARCHAR, quality_flags_json JSON, source_record_sha256 VARCHAR, source_review_file VARCHAR, auto_usable BOOLEAN)")
    connection.execute("CREATE TABLE fields(contract_version VARCHAR, field_id VARCHAR PRIMARY KEY, dataset_id VARCHAR, source_field_key_sha256 VARCHAR, field_name_untrusted VARCHAR, field_ordinal BIGINT, observed_type VARCHAR, observed_type_counts_json JSON, non_null_values BIGINT, distinct_values BIGINT, null_fraction DOUBLE, roles_json JSON, reference_matches_json JSON, privacy_signals_json JSON, quality_flags_json JSON, evidence_hash VARCHAR, confidence DOUBLE, auto_usable BOOLEAN)")
    connection.execute("CREATE TABLE semantic_candidates(contract_version VARCHAR, candidate_id VARCHAR PRIMARY KEY, dataset_id VARCHAR, field_id VARCHAR, candidate_type VARCHAR, canonical_value_json JSON, trust_class VARCHAR, confidence DOUBLE, evidence_count BIGINT, evidence_hash VARCHAR, review_required BOOLEAN, auto_usable BOOLEAN)")
    connection.execute("CREATE TABLE joins(contract_version VARCHAR, join_id VARCHAR PRIMARY KEY, left_dataset_id VARCHAR, left_field_id VARCHAR, right_reference VARCHAR, join_kind VARCHAR, tested_count BIGINT, matched_count BIGINT, observed_match_ratio DOUBLE, confidence DOUBLE, evidence_hash VARCHAR, review_required BOOLEAN, auto_usable BOOLEAN)")
    connection.execute("CREATE TABLE issues(contract_version VARCHAR, issue_id VARCHAR PRIMARY KEY, dataset_id VARCHAR, field_id VARCHAR, issue_type VARCHAR, severity VARCHAR, detail VARCHAR, evidence_hash VARCHAR, review_required BOOLEAN, auto_usable BOOLEAN)")

    dataset_values = [(
        row["contract_version"], row["catalog_ordinal"], row["dataset_id"], row["canonical_dataset_id"], row["batch_number"],
        row["evidence_status"], row["semantic_disposition"], nullable_float(row["confidence"]), str(row["semantic_summary"]),
        canonical_json(row["row_count"]), nullable_int(row["sample_rows_observed"]), nullable_int(row["observed_field_count"]),
        canonical_json(row["domains"]), canonical_json(row["entity_types"]), canonical_json(row["geographic_grains"]),
        canonical_json(row["temporal_grains"]), canonical_json(row["decision_uses"]), row["privacy_level"],
        canonical_json(row["quality_flags"]), row["source_record_sha256"], row["source_review_file"], False,
    ) for row in rows["datasets"]]
    field_values = [(
        row["contract_version"], row["field_id"], row["dataset_id"], row["source_field_key_sha256"], row["field_name_untrusted"],
        nullable_int(row["field_ordinal"]), row["observed_type"], canonical_json(row["observed_type_counts"]),
        nullable_int(row["non_null_values"]), nullable_int(row["distinct_values"]), nullable_float(row["null_fraction"]),
        canonical_json(row["roles"]), canonical_json(row["reference_matches"]), canonical_json(row["privacy_signals"]),
        canonical_json(row["quality_flags"]), row["evidence_hash"], nullable_float(row["confidence"]), False,
    ) for row in rows["fields"]]
    candidate_values = [(
        row["contract_version"], row["candidate_id"], row["dataset_id"], row["field_id"] or None, row["candidate_type"],
        canonical_json(row["canonical_value"]), row["trust_class"], nullable_float(row["confidence"]),
        nullable_int(row["evidence_count"]), row["evidence_hash"], True, False,
    ) for row in rows["candidates"]]
    join_values = [(
        row["contract_version"], row["join_id"], raw_dataset_id(row["left_dataset_id"]), row["left_field_id"], row["right_reference"],
        row["join_kind"], nullable_int(row["tested_count"]), nullable_int(row["matched_count"]),
        nullable_float(row["observed_match_ratio"]), nullable_float(row["confidence"]), row["evidence_hash"], True, False,
    ) for row in rows["joins"]]
    issue_values = [(
        row["contract_version"], row["issue_id"], row["dataset_id"], row["field_id"] or None, row["issue_type"],
        row["severity"], str(row["detail"]), row["evidence_hash"], True, False,
    ) for row in rows["issues"]]

    inserts = {
        "datasets": dataset_values,
        "fields": field_values,
        "semantic_candidates": candidate_values,
        "joins": join_values,
        "issues": issue_values,
    }
    widths = {"datasets": 22, "fields": 18, "semantic_candidates": 12, "joins": 13, "issues": 10}
    for table, values in inserts.items():
        if values:
            connection.executemany(f"INSERT INTO {table} VALUES ({','.join('?' for _ in range(widths[table]))})", values)

    field_signatures: dict[str, list[str]] = defaultdict(list)
    by_dataset: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in rows["fields"]:
        by_dataset[row["dataset_id"]].append(row)
    for dataset_id, fields in by_dataset.items():
        signature = [
            [field["source_field_key_sha256"], field["observed_type"], sorted(field["roles"])]
            for field in sorted(fields, key=lambda item: item["field_id"])
        ]
        field_signatures[stable_hash(signature)].append(dataset_id)
    duplicate_groups = [
        {
            "duplicate_group_id": f"duplicate_group:{fingerprint}",
            "structural_fingerprint": fingerprint,
            "member_count": len(dataset_ids),
            "dataset_ids": sorted(dataset_ids),
            "basis": "exact_normalized_field_signature",
            "review_required": True,
            "auto_merge": False,
        }
        for fingerprint, dataset_ids in field_signatures.items()
        if len(dataset_ids) > 1
    ]
    duplicate_groups.sort(key=lambda row: (-row["member_count"], row["duplicate_group_id"]))
    connection.execute("CREATE TABLE duplicate_groups(duplicate_group_id VARCHAR PRIMARY KEY, structural_fingerprint VARCHAR, member_count BIGINT, dataset_ids_json JSON, basis VARCHAR, review_required BOOLEAN, auto_merge BOOLEAN)")
    if duplicate_groups:
        connection.executemany(
            "INSERT INTO duplicate_groups VALUES (?,?,?,?,?,?,?)",
            [(
                row["duplicate_group_id"], row["structural_fingerprint"], row["member_count"],
                canonical_json(row["dataset_ids"]), row["basis"], True, False,
            ) for row in duplicate_groups],
        )

    connection.execute("CREATE TABLE graph_nodes(node_id VARCHAR PRIMARY KEY, node_type VARCHAR, dataset_id VARCHAR, field_id VARCHAR, canonical_value_json JSON, trust_class VARCHAR, state VARCHAR, auto_usable BOOLEAN, properties_json JSON)")
    connection.execute("CREATE TABLE graph_edges(edge_id VARCHAR PRIMARY KEY, from_node_id VARCHAR, edge_type VARCHAR, to_node_id VARCHAR, trust_class VARCHAR, state VARCHAR, auto_usable BOOLEAN, evidence_hash VARCHAR)")
    nodes: dict[str, tuple[Any, ...]] = {}
    edges: dict[str, tuple[Any, ...]] = {}
    for row in rows["datasets"]:
        node_id = row["canonical_dataset_id"]
        nodes[node_id] = (node_id, "dataset", row["dataset_id"], None, None, "observed_structure", row["semantic_disposition"], False, canonical_json({"evidence_status": row["evidence_status"], "confidence": row["confidence"]}))
    for row in rows["fields"]:
        node_id = row["field_id"]
        nodes[node_id] = (node_id, "field", row["dataset_id"], row["field_id"], None, "observed_structure", "review_required", False, canonical_json({"observed_type": row["observed_type"], "roles": row["roles"]}))
        source = f"datos_gov_co:{row['dataset_id']}"
        edge_id = f"edge:{stable_hash(source, 'HAS_FIELD', node_id)}"
        edges[edge_id] = (edge_id, source, "HAS_FIELD", node_id, "observed_structure", "observed", False, row["evidence_hash"])
    for row in rows["candidates"]:
        node_id = row["candidate_id"]
        nodes[node_id] = (node_id, "semantic_candidate", row["dataset_id"], row["field_id"] or None, canonical_json(row["canonical_value"]), row["trust_class"], "review_required", False, canonical_json({"candidate_type": row["candidate_type"], "confidence": row["confidence"]}))
        source = row["field_id"] or f"datos_gov_co:{row['dataset_id']}"
        edge_id = f"edge:{stable_hash(source, 'SUPPORTS_CANDIDATE', node_id)}"
        edges[edge_id] = (edge_id, source, "SUPPORTS_CANDIDATE", node_id, row["trust_class"], "review_required", False, row["evidence_hash"])
    for row in rows["joins"]:
        reference_id = f"reference:{row['right_reference']}"
        nodes.setdefault(reference_id, (reference_id, "reference_type", None, None, canonical_json(row["right_reference"]), "reference_contract", "review_required", False, canonical_json({})))
        edge_id = f"edge:{stable_hash(row['left_field_id'], row['join_kind'], reference_id, row['evidence_hash'])}"
        edges[edge_id] = (edge_id, row["left_field_id"], "CANDIDATE_JOIN", reference_id, "machine_candidate", "review_required", False, row["evidence_hash"])
    for row in rows["issues"]:
        node_id = row["issue_id"]
        nodes[node_id] = (node_id, "normalization_issue", row["dataset_id"], row["field_id"] or None, canonical_json(row["issue_type"]), "observed_structure", "review_required", False, canonical_json({"severity": row["severity"], "detail": row["detail"]}))
        source = row["field_id"] or f"datos_gov_co:{row['dataset_id']}"
        edge_id = f"edge:{stable_hash(source, 'HAS_ISSUE', node_id)}"
        edges[edge_id] = (edge_id, source, "HAS_ISSUE", node_id, "observed_structure", "review_required", False, row["evidence_hash"])
    for row in duplicate_groups:
        group_id = row["duplicate_group_id"]
        nodes[group_id] = (group_id, "duplicate_group", None, None, canonical_json(row["structural_fingerprint"]), "machine_candidate", "review_required", False, canonical_json({"member_count": row["member_count"], "basis": row["basis"]}))
        for dataset_id in row["dataset_ids"]:
            source = f"datos_gov_co:{dataset_id}"
            edge_id = f"edge:{stable_hash(source, 'MEMBER_OF_DUPLICATE_GROUP', group_id)}"
            edges[edge_id] = (edge_id, source, "MEMBER_OF_DUPLICATE_GROUP", group_id, "machine_candidate", "review_required", False, row["structural_fingerprint"])
    if nodes:
        connection.executemany("INSERT INTO graph_nodes VALUES (?,?,?,?,?,?,?,?,?)", list(nodes.values()))
    if edges:
        connection.executemany("INSERT INTO graph_edges VALUES (?,?,?,?,?,?,?,?)", list(edges.values()))

    connection.execute("CREATE VIEW use_case_candidates AS SELECT * FROM datasets WHERE semantic_disposition='use_case_candidate'")
    connection.execute("CREATE VIEW privacy_review_queue AS SELECT * FROM datasets WHERE semantic_disposition='privacy_review' OR privacy_level IN ('high','restricted_review')")
    connection.execute("CREATE VIEW access_recovery_queue AS SELECT * FROM datasets WHERE evidence_status IN ('partial','blocked')")
    connection.execute("CREATE VIEW join_review_queue AS SELECT * FROM joins WHERE review_required=true")
    connection.execute("CREATE VIEW duplicate_review_queue AS SELECT * FROM duplicate_groups WHERE review_required=true")
    connection.execute("COMMIT")

    tables = ["datasets", "fields", "semantic_candidates", "joins", "issues", "duplicate_groups", "graph_nodes", "graph_edges"]
    counts = {table: connection.execute(f"SELECT count(*) FROM {table}").fetchone()[0] for table in tables}
    for table in tables:
        connection.execute(f"COPY {table} TO ? (FORMAT PARQUET, COMPRESSION ZSTD)", [str(output / f"{table}.parquet")])
    connection.close()
    return counts, duplicate_groups


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Build the canonical normalized Datos.gov.co intelligence catalog")
    parser.add_argument("--catalog", type=Path, default=Path("datos-gov-co-datasets.jsonl.gz"))
    parser.add_argument("--root", type=Path, default=Path("outputs/luna-semantic-audit-20260826"))
    parser.add_argument("--contract", type=Path, default=Path(__file__).with_name("normalization_contract.json"))
    parser.add_argument("--output", type=Path, default=Path("outputs/normalized-intelligence-20260826"))
    parser.add_argument("--batch-count", type=int, default=16)
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    contract = json.loads(args.contract.read_text(encoding="utf-8"))
    catalog_ids = load_catalog(args.catalog)
    expected_by_ordinal = {index: dataset_id for index, dataset_id in enumerate(catalog_ids, 1)}
    merged: dict[str, list[dict[str, Any]]] = {kind: [] for kind in FILE_MAP}
    batch_sources: list[dict[str, Any]] = []
    for batch_number in range(1, args.batch_count + 1):
        batch_rows, source = validate_batch(batch_number, args.root / f"batch_{batch_number:02d}", contract, expected_by_ordinal)
        batch_sources.append(source)
        for kind in merged:
            merged[kind].extend(batch_rows[kind])

    datasets = merged["datasets"]
    observed_ordinals = Counter(row["catalog_ordinal"] for row in datasets)
    observed_ids = Counter(row["dataset_id"] for row in datasets)
    missing_ordinals = sorted(set(expected_by_ordinal) - set(observed_ordinals))
    unexpected_ordinals = sorted(set(observed_ordinals) - set(expected_by_ordinal))
    duplicate_ordinals = sorted(key for key, count in observed_ordinals.items() if count != 1)
    duplicate_ids = sorted(key for key, count in observed_ids.items() if count != 1)
    mismatches = [
        {"catalog_ordinal": row["catalog_ordinal"], "expected": expected_by_ordinal.get(row["catalog_ordinal"]), "observed": row["dataset_id"]}
        for row in datasets if expected_by_ordinal.get(row["catalog_ordinal"]) != row["dataset_id"]
    ]
    if len(datasets) != len(catalog_ids) or missing_ordinals or unexpected_ordinals or duplicate_ordinals or duplicate_ids or mismatches:
        raise ValueError(
            f"global dataset coverage failed: rows={len(datasets)} expected={len(catalog_ids)} "
            f"missing={len(missing_ordinals)} unexpected={len(unexpected_ordinals)} "
            f"duplicate_ordinals={len(duplicate_ordinals)} duplicate_ids={len(duplicate_ids)} mismatches={len(mismatches)}"
        )

    global_field_ids = Counter(row["field_id"] for row in merged["fields"])
    global_candidate_ids = Counter(row["candidate_id"] for row in merged["candidates"])
    global_join_ids = Counter(row["join_id"] for row in merged["joins"])
    global_issue_ids = Counter(row["issue_id"] for row in merged["issues"])
    duplicate_object_ids = {
        "fields": sorted(key for key, count in global_field_ids.items() if count != 1),
        "candidates": sorted(key for key, count in global_candidate_ids.items() if count != 1),
        "joins": sorted(key for key, count in global_join_ids.items() if count != 1),
        "issues": sorted(key for key, count in global_issue_ids.items() if count != 1),
    }
    if any(duplicate_object_ids.values()):
        raise ValueError(f"global object identity duplicates: {canonical_json({key: len(value) for key, value in duplicate_object_ids.items()})}")

    args.output.mkdir(parents=True, exist_ok=True)
    sort_keys = {"datasets": "catalog_ordinal", "fields": "field_id", "candidates": "candidate_id", "joins": "join_id", "issues": "issue_id"}
    merged_outputs: dict[str, dict[str, Any]] = {}
    for kind, filename in FILE_MAP.items():
        merged[kind].sort(key=lambda row: row[sort_keys[kind]])
        path = args.output / filename
        write_jsonl_gz(path, merged[kind])
        merged_outputs[kind] = {"path": str(path), "count": len(merged[kind]), "sha256": sha256_file(path)}

    counts, duplicate_groups = build_database(args.output, merged)
    shutil.copy2(args.contract, args.output / args.contract.name)
    dispositions = Counter(row["semantic_disposition"] for row in datasets)
    evidence_statuses = Counter(row["evidence_status"] for row in datasets)
    privacy_levels = Counter(row["privacy_level"] for row in datasets)
    issue_types = Counter(row["issue_type"] for row in merged["issues"])
    canonical_deduplications = Counter()
    for source in batch_sources:
        canonical_deduplications.update(source["canonical_deduplications"])
    validation = {
        "valid": True,
        "catalog_count": len(catalog_ids),
        "dataset_count": len(datasets),
        "unique_dataset_ids": len(observed_ids),
        "unique_ordinals": len(observed_ordinals),
        "missing_ordinals": missing_ordinals,
        "unexpected_ordinals": unexpected_ordinals,
        "duplicate_ordinals": duplicate_ordinals,
        "duplicate_dataset_ids": duplicate_ids,
        "ordinal_id_mismatches": mismatches,
        "duplicate_object_ids": duplicate_object_ids,
        "raw_values_retained": False,
        "all_auto_usable_false": True,
        "automatic_dataset_deletion": False,
        "automatic_entity_merge": False,
        "low_ratio_divipola_joins": 0,
    }
    validation_path = args.output / "validation-report.json"
    validation_path.write_text(json.dumps(validation, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    artifacts = {}
    for path in sorted(args.output.iterdir()):
        if path.is_file() and path.name not in {"manifest.json", "NORMALIZATION_REPORT.md"}:
            artifacts[path.name] = {"sha256": sha256_file(path), "bytes": path.stat().st_size}
    manifest = {
        "build_version": 1,
        "built_at": utc_now(),
        "catalog": str(args.catalog.resolve()),
        "catalog_sha256": sha256_file(args.catalog),
        "contract": str(args.contract.resolve()),
        "contract_sha256": sha256_file(args.contract),
        "batch_sources": batch_sources,
        "merged_outputs": merged_outputs,
        "table_counts": counts,
        "evidence_statuses": dict(evidence_statuses.most_common()),
        "semantic_dispositions": dict(dispositions.most_common()),
        "privacy_levels": dict(privacy_levels.most_common()),
        "issue_types": dict(issue_types.most_common()),
        "canonical_candidate_types": sorted(CANONICAL_CANDIDATE_TYPES),
        "canonical_issue_types": sorted(CANONICAL_ISSUE_TYPES),
        "canonical_deduplications": dict(sorted(canonical_deduplications.items())),
        "duplicate_group_count": len(duplicate_groups),
        "policy": contract["trust_policy"],
        "confidence_normalization": {"low": 0.25, "medium": 0.5, "high": 0.75, "numeric": "preserved"},
        "artifacts": artifacts,
    }
    manifest_path = args.output / "manifest.json"
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    report = f"""# Canonical normalized Datos.gov.co intelligence catalog

Generated: {manifest['built_at']}

## Coverage

- Canonical datasets: **{len(datasets):,}/{len(catalog_ids):,}**
- Observed fields normalized: **{len(merged['fields']):,}**
- Semantic candidates: **{len(merged['candidates']):,}**
- Value-backed join candidates: **{len(merged['joins']):,}**
- Normalization issues retained: **{len(merged['issues']):,}**
- Exact structural duplicate groups: **{len(duplicate_groups):,}**
- Canonical duplicate objects coalesced: **{sum(canonical_deduplications.values()):,}** ({json.dumps(dict(sorted(canonical_deduplications.items())), ensure_ascii=False)})

Evidence status:

```json
{json.dumps(dict(evidence_statuses.most_common()), ensure_ascii=False, indent=2)}
```

Semantic disposition:

```json
{json.dumps(dict(dispositions.most_common()), ensure_ascii=False, indent=2)}
```

## Trust boundary

All semantic and join outputs remain review-gated. Source names and labels are preserved only as untrusted navigation claims. Unsupported meaning is `unknown`; raw sample values and raw PII are not retained. No dataset is deleted, no entity is merged, and no candidate is marked automatically usable.

## Query surface

Use `normalized-catalog.duckdb` for the `datasets`, `fields`, `semantic_candidates`, `joins`, `issues`, `duplicate_groups`, `graph_nodes`, and `graph_edges` tables. Review views include `use_case_candidates`, `privacy_review_queue`, `access_recovery_queue`, `join_review_queue`, and `duplicate_review_queue`.
"""
    (args.output / "NORMALIZATION_REPORT.md").write_text(report, encoding="utf-8")
    print(json.dumps({"valid": True, "counts": counts, "semantic_dispositions": dict(dispositions)}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
