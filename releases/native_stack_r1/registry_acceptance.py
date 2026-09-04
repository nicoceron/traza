#!/usr/bin/env python3
"""Fail-closed acceptance check for the dated registry-resolution receipts.

The checker reads the resolution outputs without materialising source rows.  It
recomputes counts, hashes, canonical references, and review-only policy flags;
the receipt is an acceptance of machine-readable coverage only.  It is not a
human semantic approval.
"""

from __future__ import annotations

import argparse
import collections
import gzip
import hashlib
import json
import re
from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

CONTRACT_VERSION = "registry-acceptance/1.1.0"
RESOLUTION_CONTRACT = "registry-resolution/1.1.0"
LIVE_RESOLUTION_CONTRACTS = frozenset({"registry-resolution/1.0.0", "registry-resolution/1.1.0"})
SOURCE_CONTRACT = "source-portfolio-resolution/1.0.0"
ARTIFACT_SET = "20260830"

HASH64 = re.compile(r"^[0-9a-f]{64}$")
SOURCE_DATASET_ID = re.compile(r"^[a-z0-9]{4}-[a-z0-9]{4}$")
CANONICAL_DATASET_ID = re.compile(r"^datos_gov_co:[a-z0-9]{4}-[a-z0-9]{4}$")
CANONICAL_FIELD_ID = re.compile(r"^field:datos_gov_co:[a-z0-9]{4}-[a-z0-9]{4}:[0-9a-f]{64}$")
CANONICAL_CANDIDATE_ID = re.compile(r"^candidate:[0-9a-f]{64}$")
CANONICAL_JOIN_ID = re.compile(r"^join:[0-9a-f]{64}$")

METADATA_CLAIMS = frozenset(
    {"description", "columns", "category", "license", "attribution", "attribution_link", "owner"}
)
METADATA_CLAIM_DISPOSITIONS = frozenset(
    {"source_claim_present", "source_claim_absent", "unavailable"}
)
METADATA_KEY_COVERAGES = frozenset(
    {"full_observed_paths", "observed_keyset_hash_only", "unavailable"}
)
METADATA_KEY_DISPOSITIONS = frozenset({"observed_path", "observed_keyset_hash"})
FIELD_DISPOSITIONS = frozenset(
    {"catalog_only", "insufficient_evidence", "privacy_review", "quality_review", "semantic_review"}
)
CANDIDATE_DISPOSITIONS = FIELD_DISPOSITIONS
JOIN_DISPOSITIONS = frozenset({"insufficient_evidence", "review_required"})
DATASET_SEMANTIC_DISPOSITIONS = frozenset(
    {
        "blocked_access",
        "catalog_only",
        "historical_catalog_only",
        "insufficient_evidence",
        "privacy_review",
        "quality_review",
        "semantic_review_required",
        "use_case_candidate",
    }
)
DATASET_ONTOLOGY_DISPOSITIONS = DATASET_SEMANTIC_DISPOSITIONS | {
    "review_required",
    "semantic_review",
}
CANDIDATE_TYPES = frozenset(
    {
        "decision_use",
        "domain",
        "entity_type",
        "field_role",
        "geographic_grain",
        "measure_type",
        "observed_type",
        "privacy_signal",
        "reference_type",
        "temporal_grain",
    }
)
CANDIDATE_TRUST_CLASSES = frozenset(
    {"machine_candidate", "observed_structure", "observed_value", "source_claim_untrusted"}
)
JOIN_KINDS = frozenset({"identifier_candidate", "reference_match"})
CANONICAL_RIGHT_REFERENCES = {
    "divipola_department_code": {
        "reference_id": "ref:divipola:department:code",
        "reference_kind": "divipola_department_code",
    },
    "divipola_department_name": {
        "reference_id": "ref:divipola:department:name",
        "reference_kind": "divipola_department_name",
    },
    "divipola_municipality_code": {
        "reference_id": "ref:divipola:municipality:code",
        "reference_kind": "divipola_municipality_code",
    },
    "divipola_municipality_name": {
        "reference_id": "ref:divipola:municipality:name",
        "reference_kind": "divipola_municipality_name",
    },
    "divipola_population_center_code": {
        "reference_id": "ref:divipola:population_center:code",
        "reference_kind": "divipola_population_center_code",
    },
    "divipola_population_center_name": {
        "reference_id": "ref:divipola:population_center:name",
        "reference_kind": "divipola_population_center_name",
    },
    "generic_identifier": {
        "reference_id": "ref:generic:identifier",
        "reference_kind": "generic_identifier",
    },
}
ASSET_FAMILY_DISPOSITION = "observed_in_evidence_catalog"
ENDPOINT_GROUPS = frozenset(
    {
        ("dane_cenu", "api_inventory", "endpoint"),
        ("dane_sipsa", "api_inventory", "endpoint"),
        ("registry_direct_endpoints", "registry_evidence", "endpoint"),
        ("terridata_alternate", "authoritative_alternate", "endpoint"),
    }
)
EXPECTED_ENDPOINT_COUNTS = {
    ("dane_cenu", "api_inventory", "endpoint"): 92,
    ("dane_sipsa", "api_inventory", "endpoint"): 4,
    ("registry_direct_endpoints", "registry_evidence", "endpoint"): 42,
    ("terridata_alternate", "authoritative_alternate", "endpoint"): 4,
}

REGISTRY_OUTPUTS = (
    "canonical-normalization-issues.jsonl.gz",
    "canonical-normalized-datasets.jsonl.gz",
    "canonical-normalized-fields.jsonl.gz",
    "canonical-normalized-joins.jsonl.gz",
    "canonical-normalized-semantic-candidates.jsonl.gz",
    "cross-source-asset-resolution.jsonl.gz",
    "cross-source-family-coverage.jsonl.gz",
    "cross-source-field-ontology.parquet",
    "field-ontology-dispositions.jsonl.gz",
    "ontology-policy-corrections.jsonl.gz",
    "socrata-dataset-resolution.jsonl.gz",
)
LIVE_OUTPUTS = (
    "live-socrata-catalog.jsonl.gz",
    "live-socrata-errors.jsonl.gz",
    "live-socrata-refresh.jsonl.gz",
)


class AcceptanceInputError(ValueError):
    """Raised for malformed or incomplete evidence."""


@dataclass
class CheckState:
    """Accumulates only safe check names and aggregate counters."""

    checks: dict[str, str] = field(default_factory=dict)
    failures: list[str] = field(default_factory=list)

    def pass_check(self, name: str) -> None:
        self.checks[name] = "pass"

    def fail_check(self, name: str) -> None:
        self.checks[name] = "fail"
        if name not in self.failures:
            self.failures.append(name)


@dataclass
class DatasetSummary:
    records: int = 0
    ids: set[str] = field(default_factory=set)
    current_ids: set[str] = field(default_factory=set)
    withdrawn_ids: set[str] = field(default_factory=set)
    normalized_snapshot_ids: set[str] = field(default_factory=set)
    source_ids: set[str] = field(default_factory=set)
    current_absence_counts: collections.Counter[str] = field(default_factory=collections.Counter)
    resolution_gaps: int = 0
    current_resolution_gaps: int = 0
    exact_count_records: int = 0
    exact_count_gaps: int = 0
    current_metadata_records: int = 0
    current_metadata_gaps: int = 0
    current_metadata_absence_rows: int = 0
    metadata_claim_disposition_gaps: int = 0
    metadata_key_disposition_gaps: int = 0
    metadata_keyset_hash_only_rows: int = 0
    metadata_full_path_rows: int = 0
    counts: dict[str, collections.Counter[str]] = field(default_factory=dict)


@dataclass
class CanonicalSummary:
    dataset_records: int = 0
    field_records: int = 0
    candidate_records: int = 0
    join_records: int = 0
    issue_records: int = 0
    correction_records: int = 0
    canonical_dataset_ids: set[str] = field(default_factory=set)
    canonical_field_ids: set[str] = field(default_factory=set)
    reference_gaps: int = 0
    legacy_dataset_mismatches: int = 0
    duplicate_issue_records: int = 0
    field_dispositions: collections.Counter[str] = field(default_factory=collections.Counter)
    candidate_types: collections.Counter[str] = field(default_factory=collections.Counter)
    candidate_trust_classes: collections.Counter[str] = field(default_factory=collections.Counter)
    candidate_dispositions: collections.Counter[str] = field(default_factory=collections.Counter)
    canonical_candidate_ids: set[str] = field(default_factory=set)
    join_kinds: collections.Counter[str] = field(default_factory=collections.Counter)
    join_dispositions: collections.Counter[str] = field(default_factory=collections.Counter)
    canonical_join_ids: set[str] = field(default_factory=set)
    join_reviewed_false: int = 0
    join_reviewed_missing: int = 0
    join_reviewed_true: int = 0
    review_flags: dict[str, collections.Counter[str]] = field(default_factory=dict)


@dataclass
class AssetSummary:
    records: int = 0
    current_records: int = 0
    live_delta_records: int = 0
    metadata_gaps: int = 0
    ontology_gaps: int = 0
    ids: set[str] = field(default_factory=set)
    family_role_kind: collections.Counter[tuple[str, str, str]] = field(
        default_factory=collections.Counter
    )
    record_kinds: collections.Counter[str] = field(default_factory=collections.Counter)
    family_labels: set[str] = field(default_factory=set)
    family_counts: collections.Counter[str] = field(default_factory=collections.Counter)
    family_record_kind_counts: dict[str, collections.Counter[str]] = field(default_factory=dict)


@dataclass
class FamilySummary:
    records: int = 0
    labels: set[str] = field(default_factory=set)
    dispositions: collections.Counter[str] = field(default_factory=collections.Counter)
    coverage_gaps: int = 0


def _canonical_json(value: Any) -> bytes:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _load_object(path: Path) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as error:
        raise AcceptanceInputError("JSON_OBJECT_UNREADABLE") from error
    if not isinstance(value, dict):
        raise AcceptanceInputError("JSON_OBJECT_REQUIRED")
    return value


def _iter_jsonl_gz(path: Path) -> Iterator[dict[str, Any]]:
    try:
        stream = gzip.open(path, "rt", encoding="utf-8")
    except (OSError, gzip.BadGzipFile) as error:
        raise AcceptanceInputError("JSONL_GZIP_UNREADABLE") from error
    try:
        with stream:
            for line in stream:
                if not line.strip():
                    raise AcceptanceInputError("JSONL_BLANK_RECORD")
                try:
                    value = json.loads(line)
                except json.JSONDecodeError as error:
                    raise AcceptanceInputError("JSONL_RECORD_INVALID") from error
                if not isinstance(value, dict):
                    raise AcceptanceInputError("JSONL_RECORD_OBJECT_REQUIRED")
                yield value
    except (OSError, EOFError, UnicodeError, gzip.BadGzipFile) as error:
        raise AcceptanceInputError("JSONL_STREAM_FAILED") from error


def _safe_child(root: Path, filename: str) -> Path:
    candidate = root / filename
    if candidate.is_symlink():
        raise AcceptanceInputError("EVIDENCE_FILE_SYMLINK")
    try:
        resolved = candidate.resolve(strict=True)
        resolved.relative_to(root.resolve(strict=True))
    except (OSError, ValueError) as error:
        raise AcceptanceInputError("EVIDENCE_FILE_MISSING_OR_OUTSIDE_ROOT") from error
    if not resolved.is_file():
        raise AcceptanceInputError("EVIDENCE_FILE_NOT_REGULAR")
    return resolved


def _counter(values: Iterable[str]) -> dict[str, int]:
    return dict(sorted(collections.Counter(values).items()))


def _counter_pairs(values: collections.Counter[tuple[str, str, str]]) -> dict[str, int]:
    return {"|".join(key): count for key, count in sorted(values.items())}


def _hash_claims(
    root: Path,
    manifest: Mapping[str, Any],
    expected_names: Sequence[str],
) -> dict[str, int]:
    outputs = manifest.get("outputs")
    if not isinstance(outputs, Mapping) or set(outputs) != set(expected_names):
        raise AcceptanceInputError("OUTPUT_SET_MISMATCH")
    claimed_counts: dict[str, int] = {}
    for filename in expected_names:
        claim = outputs.get(filename)
        if not isinstance(claim, Mapping):
            raise AcceptanceInputError("OUTPUT_CLAIM_INVALID")
        records = claim.get("records")
        digest = claim.get("sha256")
        if (
            not isinstance(records, int)
            or records < 0
            or not isinstance(digest, str)
            or not HASH64.fullmatch(digest)
        ):
            raise AcceptanceInputError("OUTPUT_CLAIM_INVALID")
        path = _safe_child(root, filename)
        if _sha256(path) != digest:
            raise AcceptanceInputError("OUTPUT_HASH_MISMATCH")
        if records != _record_count(path, filename):
            raise AcceptanceInputError("OUTPUT_RECORD_COUNT_MISMATCH")
        claimed_counts[filename] = records
    return claimed_counts


def _record_count(path: Path, filename: str) -> int:
    if filename.endswith(".parquet"):
        import pyarrow.parquet as pq

        return int(pq.ParquetFile(path).metadata.num_rows)
    with gzip.open(path, "rt", encoding="utf-8") as stream:
        return sum(1 for _ in stream)


def _require_hash(value: Any) -> bool:
    return isinstance(value, str) and bool(HASH64.fullmatch(value))


def _valid_right_reference(value: Any) -> bool:
    if not isinstance(value, Mapping) or set(value) != {"reference_id", "reference_kind"}:
        return False
    kind = value.get("reference_kind")
    expected = CANONICAL_RIGHT_REFERENCES.get(kind)
    return isinstance(kind, str) and expected is not None and dict(value) == expected


def _canonical_dataset(source_id: Any) -> str | None:
    if not isinstance(source_id, str):
        return None
    value = source_id.casefold().strip()
    return f"datos_gov_co:{value}" if SOURCE_DATASET_ID.fullmatch(value) else None


def _record_flag(
    record: Mapping[str, Any],
    counters: dict[str, collections.Counter[str]],
    category: str,
) -> None:
    for field_name in ("review_required", "auto_usable"):
        if field_name in record:
            counters.setdefault(category, collections.Counter())[
                f"{field_name}={record[field_name]}"
            ] += 1
        else:
            counters.setdefault(category, collections.Counter())[f"{field_name}=<missing>"] += 1


def _check_bundle_manifests(
    state: CheckState,
    registry_root: Path,
    source_root: Path,
    portfolio_path: Path,
    prior_receipt_path: Path,
) -> tuple[dict[str, Any] | None, dict[str, Any] | None, dict[str, Any] | None, dict[str, str]]:
    hashes: dict[str, str] = {}
    try:
        bundle_manifest_path = _safe_child(registry_root / "bundle", "manifest.json")
        source_manifest_path = _safe_child(source_root, "manifest.json")
        live_manifest_path = _safe_child(registry_root, "live-socrata-manifest.json")
        bundle = _load_object(bundle_manifest_path)
        source = _load_object(source_manifest_path)
        live = _load_object(live_manifest_path)
        if (
            bundle.get("contract_version") != RESOLUTION_CONTRACT
            or bundle.get("status") != "pass"
            or not isinstance(bundle.get("counts"), Mapping)
            or not isinstance(bundle.get("policies"), Mapping)
            or bundle["policies"].get("metadata_names_trusted") is not False
            or bundle["policies"].get("semantic_candidates_auto_promoted") is not False
            or bundle["policies"].get("joins_auto_promoted") is not False
            or bundle["policies"].get("fields_auto_usable") is not False
            or bundle["policies"].get("assets_auto_usable") is not False
            or bundle["policies"].get("withdrawn_is_explicit_resolution") is not True
            or bundle["policies"].get("metadata_only_is_not_row_queryable") is not True
            or bundle["policies"].get("exact_count_required_for_every_current_dataset") is not True
            or bundle["policies"].get("sample_is_never_count_evidence") is not True
            or bundle["policies"].get("current_full_source_metadata_required") is not True
            or bundle["policies"].get("family_live_reachability_asserted") is not False
            or bundle["policies"].get("family_coverage_separate_from_priority_portfolio")
            is not True
        ):
            raise AcceptanceInputError("REGISTRY_MANIFEST_POLICY_INVALID")
        if (
            source.get("contract_version") != SOURCE_CONTRACT
            or source.get("status") != "pass"
            or source.get("counts")
            != {
                "extra_prior_receipts": 0,
                "missing_prior_receipts": 0,
                "portfolio_records": source.get("counts", {}).get("portfolio_records"),
                "resolution_gaps": 0,
                "resolution_records": source.get("counts", {}).get("resolution_records"),
            }
            or not isinstance(source.get("policies"), Mapping)
            or source["policies"].get("metadata_names_trusted") is not False
            or source["policies"].get("raw_response_retained") is not False
            or source["policies"].get("resolved_does_not_mean_row_queryable") is not True
        ):
            raise AcceptanceInputError("SOURCE_MANIFEST_POLICY_INVALID")
        if (
            live.get("contract_version") not in LIVE_RESOLUTION_CONTRACTS
            or live.get("status") != "pass"
            or live.get("source_domain") != "www.datos.gov.co"
            or live.get("pagination") != "resource_id_deep_scroll"
            or live.get("raw_sample_values_retained") is not False
        ):
            raise AcceptanceInputError("LIVE_MANIFEST_POLICY_INVALID")
        for name in ("added_ids", "withdrawn_ids"):
            values = live.get(name)
            normalized_values = (
                [value.casefold() for value in values] if isinstance(values, list) else []
            )
            if (
                not isinstance(values, list)
                or len(normalized_values) != len(set(normalized_values))
                or any(
                    not isinstance(value, str)
                    or SOURCE_DATASET_ID.fullmatch(value.casefold()) is None
                    for value in values
                )
            ):
                raise AcceptanceInputError("LIVE_MANIFEST_DELTA_IDS_INVALID")
        _hash_claims(registry_root / "bundle", bundle, REGISTRY_OUTPUTS)
        _hash_claims(source_root, source, ("source-family-resolution.jsonl.gz",))
        _hash_claims(registry_root, live, LIVE_OUTPUTS)
        prior = _load_object(prior_receipt_path)
        portfolio = _load_object(portfolio_path)
        if not isinstance(prior.get("results"), list) or not isinstance(
            portfolio.get("source_portfolio"), list
        ):
            raise AcceptanceInputError("SOURCE_INPUT_SHAPE_INVALID")
        declared_ids = {
            str(row.get("portfolio_id"))
            for row in portfolio["source_portfolio"]
            if isinstance(row, Mapping) and row.get("portfolio_id")
        }
        prior_ids = {
            str(row.get("portfolio_id"))
            for row in prior["results"]
            if isinstance(row, Mapping) and row.get("portfolio_id")
        }
        if len(declared_ids) != len(portfolio["source_portfolio"]) or prior_ids != declared_ids:
            raise AcceptanceInputError("SOURCE_INPUT_IDS_INVALID")
        source_inputs = source.get("inputs")
        if not isinstance(source_inputs, Mapping) or set(source_inputs) != {
            portfolio_path.name,
            prior_receipt_path.name,
        }:
            raise AcceptanceInputError("SOURCE_INPUT_HASH_SET_INVALID")
        if source_inputs.get(portfolio_path.name) != _sha256(portfolio_path) or source_inputs.get(
            prior_receipt_path.name
        ) != _sha256(prior_receipt_path):
            raise AcceptanceInputError("SOURCE_INPUT_HASH_MISMATCH")
        hashes = {
            "registry_manifest": _sha256(bundle_manifest_path),
            "source_manifest": _sha256(source_manifest_path),
            "live_manifest": _sha256(live_manifest_path),
            "portfolio": _sha256(portfolio_path),
            "prior_source_receipt": _sha256(prior_receipt_path),
        }
        state.pass_check("manifests_and_output_hashes")
        return bundle, source, live, hashes
    except (AcceptanceInputError, OSError, TypeError, ValueError):
        state.fail_check("manifests_and_output_hashes")
        return None, None, None, hashes


def _check_live_inputs(
    state: CheckState,
    registry_root: Path,
    live_manifest: Mapping[str, Any],
) -> tuple[set[str], set[str], set[str], dict[str, Any]]:
    catalog_ids: set[str] = set()
    refresh_ids: set[str] = set()
    error_ids: set[str] = set()
    data: dict[str, Any] = {
        "catalog_records": 0,
        "refresh_records": 0,
        "error_records": 0,
        "checkpoint_reused": 0,
        "refresh_raw_flags_bad": 0,
        "error_raw_flags_bad": 0,
        "count_error_records": 0,
    }
    try:
        for record in _iter_jsonl_gz(_safe_child(registry_root, "live-socrata-catalog.jsonl.gz")):
            data["catalog_records"] += 1
            resource = record.get("resource")
            resource = resource if isinstance(resource, Mapping) else {}
            dataset_id = resource.get("id")
            if not isinstance(dataset_id, str) or not SOURCE_DATASET_ID.fullmatch(
                dataset_id.casefold()
            ):
                raise AcceptanceInputError("LIVE_CATALOG_ID_INVALID")
            normalized_id = dataset_id.casefold()
            if normalized_id in catalog_ids:
                raise AcceptanceInputError("LIVE_CATALOG_ID_DUPLICATE")
            catalog_ids.add(normalized_id)
        for record in _iter_jsonl_gz(_safe_child(registry_root, "live-socrata-refresh.jsonl.gz")):
            data["refresh_records"] += 1
            dataset_id = record.get("dataset_id")
            if not isinstance(dataset_id, str) or not SOURCE_DATASET_ID.fullmatch(
                dataset_id.casefold()
            ):
                raise AcceptanceInputError("LIVE_REFRESH_ID_INVALID")
            normalized_id = dataset_id.casefold()
            if normalized_id in refresh_ids:
                raise AcceptanceInputError("LIVE_REFRESH_ID_DUPLICATE")
            refresh_ids.add(normalized_id)
            if record.get("checkpoint_reused") is True:
                data["checkpoint_reused"] += 1
            if record.get("raw_sample_values_retained") is not False:
                data["refresh_raw_flags_bad"] += 1
            for stage_name in ("metadata", "sample", "count"):
                stage = record.get(stage_name)
                if not isinstance(stage, Mapping):
                    raise AcceptanceInputError("LIVE_REFRESH_STAGE_INVALID")
                status = stage.get("status")
                if status not in {"ok", "error", "not_requested"}:
                    raise AcceptanceInputError("LIVE_REFRESH_STAGE_STATUS_INVALID")
                if status == "ok" and not _require_hash(stage.get("response_sha256")):
                    raise AcceptanceInputError("LIVE_REFRESH_RESPONSE_HASH_INVALID")
                if status == "error" and not isinstance(stage.get("error_type"), str):
                    raise AcceptanceInputError("LIVE_REFRESH_ERROR_TYPE_INVALID")
                if stage_name == "count" and status == "error":
                    data["count_error_records"] += 1
        for record in _iter_jsonl_gz(_safe_child(registry_root, "live-socrata-errors.jsonl.gz")):
            data["error_records"] += 1
            dataset_id = record.get("dataset_id")
            if not isinstance(dataset_id, str) or not SOURCE_DATASET_ID.fullmatch(
                dataset_id.casefold()
            ):
                raise AcceptanceInputError("LIVE_ERROR_ID_INVALID")
            normalized_id = dataset_id.casefold()
            if normalized_id in error_ids:
                raise AcceptanceInputError("LIVE_ERROR_ID_DUPLICATE")
            error_ids.add(normalized_id)
            if record.get("raw_response_retained") is not False or record.get("stage") not in {
                "metadata",
                "sample",
                "count",
            }:
                data["error_raw_flags_bad"] += 1
            if not isinstance(record.get("error_type"), str):
                raise AcceptanceInputError("LIVE_ERROR_TYPE_INVALID")
        if (
            live_manifest.get("live_count") != len(catalog_ids)
            or live_manifest.get("reported_total") != len(catalog_ids)
            or live_manifest.get("refresh_count") != len(refresh_ids)
            or live_manifest.get("error_count") != len(error_ids)
            or live_manifest.get("checkpoint_reused_count") != data["checkpoint_reused"]
            or data["refresh_raw_flags_bad"]
            or data["error_raw_flags_bad"]
            or not error_ids <= refresh_ids
            or not refresh_ids <= catalog_ids
        ):
            raise AcceptanceInputError("LIVE_ACCOUNTING_INVALID")
        state.pass_check("live_catalog_refresh_accounting")
    except (AcceptanceInputError, OSError, TypeError, ValueError):
        state.fail_check("live_catalog_refresh_accounting")
    return catalog_ids, refresh_ids, error_ids, data


def _check_dataset_resolution(
    state: CheckState,
    registry_root: Path,
    manifest: Mapping[str, Any],
    catalog_ids: set[str],
) -> DatasetSummary:
    summary = DatasetSummary()
    summary.counts = {
        name: collections.Counter()
        for name in (
            "inventory_state",
            "metadata_status",
            "sample_status",
            "access_state",
            "ontology_status",
            "ontology_disposition",
            "privacy_disposition",
            "evidence_status",
            "count_status",
            "count_resolution",
        )
    }
    invalid = 0
    try:
        path = _safe_child(registry_root / "bundle", "socrata-dataset-resolution.jsonl.gz")
        for record in _iter_jsonl_gz(path):
            summary.records += 1
            source_id = record.get("source_dataset_id")
            canonical = _canonical_dataset(source_id)
            dataset_id = record.get("dataset_id")
            current = record.get("current")
            if canonical is None or dataset_id != canonical or dataset_id in summary.ids:
                invalid += 1
            if canonical is not None:
                summary.ids.add(canonical)
                summary.source_ids.add(canonical.rsplit(":", 1)[-1])
            if current is True:
                summary.current_ids.add(str(dataset_id))
            elif current is False:
                summary.withdrawn_ids.add(str(dataset_id))
            else:
                invalid += 1
            expected_state = (
                "current" if current is True else "withdrawn" if current is False else None
            )
            if record.get("inventory_state") != expected_state:
                invalid += 1
            if record.get("contract_version") != RESOLUTION_CONTRACT:
                invalid += 1
            if record.get("review_required") is not True or record.get("auto_usable") is not False:
                invalid += 1
            row_gap = record.get("resolution_status") != "resolved"
            if record.get("ontology_status") == "normalized_snapshot" and canonical is not None:
                summary.normalized_snapshot_ids.add(canonical)
            claims = record.get("metadata_missing_claims")
            if not isinstance(claims, list) or any(not isinstance(value, str) for value in claims):
                invalid += 1
                claims = []
            if claims != sorted(set(claims)) or not set(claims) <= METADATA_CLAIMS:
                invalid += 1
            metadata_status = record.get("metadata_status")
            claim_dispositions = record.get("metadata_claim_dispositions")
            claim_map: dict[str, Any] = {}
            if not isinstance(claim_dispositions, list):
                summary.metadata_claim_disposition_gaps += 1
                invalid += 1
            else:
                for item in claim_dispositions:
                    if not isinstance(item, Mapping):
                        invalid += 1
                        continue
                    claim = item.get("claim")
                    disposition = item.get("disposition")
                    if claim in claim_map or claim not in METADATA_CLAIMS:
                        invalid += 1
                    if disposition not in METADATA_CLAIM_DISPOSITIONS:
                        invalid += 1
                    if isinstance(claim, str):
                        claim_map[claim] = disposition
                if set(claim_map) != METADATA_CLAIMS:
                    summary.metadata_claim_disposition_gaps += 1
                    invalid += 1
                for claim in METADATA_CLAIMS:
                    expected_disposition = (
                        "source_claim_absent"
                        if claim in claims
                        else "unavailable"
                        if metadata_status == "gap"
                        else "source_claim_present"
                    )
                    if claim_map.get(claim) != expected_disposition:
                        summary.metadata_claim_disposition_gaps += 1
                        invalid += 1
            key_dispositions = record.get("metadata_key_dispositions")
            key_coverage = record.get("metadata_key_disposition_coverage")
            keyset_hash = record.get("metadata_keyset_sha256")
            if not _require_hash(keyset_hash) and metadata_status != "gap":
                summary.metadata_key_disposition_gaps += 1
                invalid += 1
            if not isinstance(key_dispositions, list) or key_coverage not in METADATA_KEY_COVERAGES:
                summary.metadata_key_disposition_gaps += 1
                invalid += 1
            else:
                key_hashes: set[str] = set()
                for item in key_dispositions:
                    if not isinstance(item, Mapping):
                        invalid += 1
                        continue
                    key_hash = item.get("key_hash")
                    if not _require_hash(key_hash) or key_hash in key_hashes:
                        invalid += 1
                    if key_hash is not None:
                        key_hashes.add(str(key_hash))
                    if key_coverage == "full_observed_paths":
                        if (
                            item.get("hash_kind") != "key_path"
                            or item.get("disposition") != "observed_path"
                        ):
                            invalid += 1
                    elif key_coverage == "observed_keyset_hash_only":
                        if (
                            item.get("hash_kind") != "keyset"
                            or item.get("disposition") != "observed_keyset_hash"
                            or key_hash != keyset_hash
                        ):
                            invalid += 1
                if key_coverage == "full_observed_paths":
                    if record.get("metadata_key_path_count") != len(key_dispositions):
                        invalid += 1
                    if not key_dispositions:
                        summary.metadata_key_disposition_gaps += 1
                        invalid += 1
                    summary.metadata_full_path_rows += 1
                elif key_coverage == "observed_keyset_hash_only":
                    if len(key_dispositions) != 1:
                        invalid += 1
                    summary.metadata_keyset_hash_only_rows += 1
                elif key_dispositions or record.get("metadata_key_path_count") not in {None, 0}:
                    invalid += 1
            if current is True:
                current_metadata = bool(
                    metadata_status == "current_source_snapshot"
                    and _require_hash(record.get("metadata_evidence_sha256"))
                    and key_coverage == "full_observed_paths"
                    and isinstance(key_dispositions, list)
                    and bool(key_dispositions)
                )
                if current_metadata:
                    summary.current_metadata_records += 1
                else:
                    summary.current_metadata_gaps += 1
                    row_gap = True
                if (
                    record.get("countability") != "countable"
                    or record.get("countability_reason") != "current_socrata_dataset_resource"
                ):
                    invalid += 1
                if claims:
                    summary.current_metadata_absence_rows += 1
                    summary.current_absence_counts.update(claims)
                if record.get("metadata_completeness") != (
                    "source_payload_present_with_explicit_claim_absences"
                    if claims
                    else "source_payload_present"
                ):
                    invalid += 1
                if metadata_status == "gap" or record.get("sample_status") == "gap":
                    row_gap = True
                if (
                    record.get("access_state") in {None, "blocked"}
                    or record.get("ontology_status") == "gap"
                ):
                    row_gap = True
                exact_count = bool(
                    record.get("count_status") == "exact"
                    and record.get("count_resolution") == "exact_count_observed"
                    and isinstance(record.get("row_count"), int)
                    and not isinstance(record.get("row_count"), bool)
                    and int(record["row_count"]) >= 0
                    and isinstance(record.get("count_observed_at"), str)
                    and bool(record.get("count_observed_at"))
                    and _require_hash(record.get("count_evidence_sha256"))
                    and isinstance(record.get("count_evidence_source"), str)
                    and bool(record.get("count_evidence_source"))
                    and record.get("count_error_type") is None
                )
                if exact_count:
                    summary.exact_count_records += 1
                else:
                    summary.exact_count_gaps += 1
                    row_gap = True
            elif (
                record.get("countability") != "not_applicable_withdrawn"
                or record.get("countability_reason") != "withdrawn_from_current_catalog"
                or record.get("count_status") != "not_applicable"
                or record.get("count_resolution") != "not_applicable_withdrawn"
                or record.get("row_count") is not None
                or record.get("count_evidence_sha256") is not None
            ):
                invalid += 1
            for name, counter in summary.counts.items():
                value = record.get(name)
                if value is not None:
                    counter[str(value)] += 1
            for hash_name in (
                "metadata_evidence_sha256",
                "sample_evidence_sha256",
                "count_evidence_sha256",
            ):
                value = record.get(hash_name)
                if value is not None and not _require_hash(value):
                    invalid += 1
            if record.get("ontology_disposition") not in DATASET_ONTOLOGY_DISPOSITIONS:
                row_gap = True
            if record.get("privacy_disposition") in {None, ""}:
                invalid += 1
            if row_gap:
                summary.resolution_gaps += 1
                if current is True:
                    summary.current_resolution_gaps += 1
        expected_current_ids = {
            canonical_id
            for source_id in catalog_ids
            if (canonical_id := _canonical_dataset(source_id)) is not None
        }
        if (
            summary.current_ids != expected_current_ids
            or summary.records != len(summary.ids)
            or summary.current_resolution_gaps
            or summary.current_metadata_gaps
            or summary.exact_count_gaps
        ):
            invalid += 1
        if invalid:
            raise AcceptanceInputError("DATASET_RESOLUTION_INVALID")
        state.pass_check("dataset_resolution_and_metadata_accounting")
    except (AcceptanceInputError, OSError, TypeError, ValueError):
        state.fail_check("dataset_resolution_and_metadata_accounting")
    return summary


def _check_canonical_ledgers(
    state: CheckState,
    registry_root: Path,
    historical_ids: set[str],
    frozen_ids: set[str],
) -> CanonicalSummary:
    summary = CanonicalSummary()
    summary.review_flags = {}
    invalid = 0

    def flag(category: str, record: Mapping[str, Any]) -> None:
        _record_flag(record, summary.review_flags, category)

    try:
        root = registry_root / "bundle"
        for record in _iter_jsonl_gz(_safe_child(root, "canonical-normalized-datasets.jsonl.gz")):
            summary.dataset_records += 1
            source_id = record.get("source_dataset_id")
            canonical = _canonical_dataset(source_id)
            if (
                canonical is None
                or record.get("dataset_id") != canonical
                or record.get("canonical_dataset_id") != canonical
            ):
                invalid += 1
            if record.get("dataset_id") in summary.canonical_dataset_ids:
                invalid += 1
            if canonical:
                summary.canonical_dataset_ids.add(canonical)
            if record.get("legacy_dataset_id") == record.get("dataset_id"):
                invalid += 1
            else:
                summary.legacy_dataset_mismatches += 1
            if (
                record.get("contract_version") != RESOLUTION_CONTRACT
                or record.get("review_required") is not True
                or record.get("auto_usable") is not False
            ):
                invalid += 1
            if record.get("raw_values_retained") is True:
                invalid += 1
            if record.get("semantic_disposition") not in DATASET_SEMANTIC_DISPOSITIONS:
                invalid += 1
            flag("datasets", record)
        # The normalized snapshot is the frozen dataset set, not the live delta.
        if (
            summary.canonical_dataset_ids != frozen_ids
            or not summary.canonical_dataset_ids <= historical_ids
        ):
            invalid += 1
        for record in _iter_jsonl_gz(_safe_child(root, "canonical-normalized-fields.jsonl.gz")):
            summary.field_records += 1
            dataset_id = record.get("dataset_id")
            field_id = record.get("field_id")
            key_hash = record.get("source_field_key_sha256")
            if not isinstance(dataset_id, str) or dataset_id not in summary.canonical_dataset_ids:
                invalid += 1
            if (
                not isinstance(field_id, str)
                or not CANONICAL_FIELD_ID.fullmatch(field_id)
                or not field_id.startswith(f"field:{dataset_id}:")
            ):
                invalid += 1
            if (
                not _require_hash(key_hash)
                or not isinstance(field_id, str)
                or not field_id.endswith(f":{key_hash}")
            ):
                invalid += 1
            if field_id in summary.canonical_field_ids:
                invalid += 1
            if isinstance(field_id, str):
                summary.canonical_field_ids.add(field_id)
            if (
                record.get("contract_version") != RESOLUTION_CONTRACT
                or record.get("review_required") is not True
                or record.get("auto_usable") is not False
            ):
                invalid += 1
            if record.get("semantic_disposition") not in FIELD_DISPOSITIONS:
                invalid += 1
            flag("fields", record)
        for record in _iter_jsonl_gz(
            _safe_child(root, "canonical-normalized-semantic-candidates.jsonl.gz")
        ):
            summary.candidate_records += 1
            candidate_id = record.get("candidate_id")
            if (
                not isinstance(candidate_id, str)
                or not CANONICAL_CANDIDATE_ID.fullmatch(candidate_id)
                or record.get("canonical_candidate_id") != candidate_id
                or candidate_id in summary.canonical_candidate_ids
            ):
                invalid += 1
            if isinstance(candidate_id, str):
                summary.canonical_candidate_ids.add(candidate_id)
            if record.get("dataset_id") not in summary.canonical_dataset_ids:
                invalid += 1
            field_id = record.get("field_id")
            if field_id not in ("",) and field_id not in summary.canonical_field_ids:
                summary.reference_gaps += 1
            if (
                field_id not in ("",)
                and isinstance(field_id, str)
                and not field_id.startswith(f"field:{record.get('dataset_id')}:")
            ):
                summary.reference_gaps += 1
            candidate_type = record.get("candidate_type")
            trust_class = record.get("trust_class")
            if candidate_type not in CANDIDATE_TYPES or trust_class not in CANDIDATE_TRUST_CLASSES:
                invalid += 1
            else:
                summary.candidate_types[str(candidate_type)] += 1
                summary.candidate_trust_classes[str(trust_class)] += 1
            disposition = record.get("semantic_disposition")
            if disposition not in CANDIDATE_DISPOSITIONS:
                invalid += 1
            else:
                summary.candidate_dispositions[str(disposition)] += 1
            if (
                record.get("contract_version") != RESOLUTION_CONTRACT
                or record.get("review_required") is not True
                or record.get("auto_usable") is not False
            ):
                invalid += 1
            flag("candidates", record)
        for record in _iter_jsonl_gz(_safe_child(root, "canonical-normalized-joins.jsonl.gz")):
            summary.join_records += 1
            join_id = record.get("join_id")
            if (
                not isinstance(join_id, str)
                or not CANONICAL_JOIN_ID.fullmatch(join_id)
                or record.get("canonical_join_id") != join_id
                or join_id in summary.canonical_join_ids
            ):
                invalid += 1
            if isinstance(join_id, str):
                summary.canonical_join_ids.add(join_id)
            if (
                record.get("left_dataset_id") not in summary.canonical_dataset_ids
                or record.get("left_field_id") not in summary.canonical_field_ids
                or not isinstance(record.get("left_field_id"), str)
                or not record["left_field_id"].startswith(f"field:{record.get('left_dataset_id')}:")
            ):
                summary.reference_gaps += 1
            join_kind = record.get("join_kind")
            if join_kind not in JOIN_KINDS:
                invalid += 1
            else:
                summary.join_kinds[str(join_kind)] += 1
            if record.get("reviewed") is True:
                summary.join_reviewed_true += 1
            elif record.get("reviewed") is False:
                summary.join_reviewed_false += 1
            else:
                summary.join_reviewed_missing += 1
            if record.get("reviewed") is not False:
                invalid += 1
            if not _valid_right_reference(record.get("right_reference")):
                summary.reference_gaps += 1
            disposition = record.get("join_disposition")
            if disposition not in JOIN_DISPOSITIONS:
                invalid += 1
            else:
                summary.join_dispositions[str(disposition)] += 1
            if not _require_hash(record.get("evidence_hash")):
                invalid += 1
            if (
                record.get("contract_version") != RESOLUTION_CONTRACT
                or record.get("review_required") is not True
                or record.get("auto_usable") is not False
            ):
                invalid += 1
            flag("joins", record)
        for record in _iter_jsonl_gz(_safe_child(root, "canonical-normalization-issues.jsonl.gz")):
            summary.issue_records += 1
            if record.get("dataset_id") not in summary.canonical_dataset_ids:
                summary.reference_gaps += 1
            field_id = record.get("field_id")
            if field_id not in (None, "") and field_id not in summary.canonical_field_ids:
                summary.reference_gaps += 1
            if record.get("issue_type") == "sample_duplicate_candidate":
                summary.duplicate_issue_records += 1
            if (
                record.get("contract_version") != RESOLUTION_CONTRACT
                or record.get("review_required") is not True
                or record.get("auto_usable") is not False
            ):
                invalid += 1
            flag("issues", record)
        for record in _iter_jsonl_gz(_safe_child(root, "ontology-policy-corrections.jsonl.gz")):
            summary.correction_records += 1
            if (
                record.get("dataset_id") not in summary.canonical_dataset_ids
                or record.get("legacy_auto_usable") is not True
                or record.get("authoritative_auto_usable") is not False
                or record.get("authoritative_review_required") is not True
                or record.get("resolution_ledger_covered") is not True
                or record.get("correction_code") != "SOURCE_OBSERVATION_REQUIRES_REVIEW"
            ):
                invalid += 1
            if record.get("contract_version") != RESOLUTION_CONTRACT:
                invalid += 1
        if summary.reference_gaps or invalid:
            raise AcceptanceInputError("CANONICAL_LEDGER_POLICY_OR_REFERENCE_INVALID")
        state.pass_check("canonical_ids_references_and_review_flags")
    except (AcceptanceInputError, OSError, TypeError, ValueError):
        state.fail_check("canonical_ids_references_and_review_flags")
    return summary


def _check_field_dispositions(
    state: CheckState,
    registry_root: Path,
    dataset_ids: set[str],
) -> tuple[int, int, collections.Counter[str], int]:
    records = 0
    current = 0
    dispositions: collections.Counter[str] = collections.Counter()
    ids: set[str] = set()
    current_gaps = 0
    invalid = 0
    try:
        for record in _iter_jsonl_gz(
            _safe_child(registry_root / "bundle", "field-ontology-dispositions.jsonl.gz")
        ):
            records += 1
            field_id = record.get("field_id")
            if (
                not isinstance(field_id, str)
                or not CANONICAL_FIELD_ID.fullmatch(field_id)
                or not field_id.startswith(f"field:{record.get('dataset_id')}:")
                or field_id in ids
            ):
                invalid += 1
            ids.add(str(field_id))
            if record.get("dataset_id") not in dataset_ids:
                invalid += 1
            if (
                not _require_hash(record.get("field_key_sha256"))
                or not isinstance(field_id, str)
                or not field_id.endswith(f":{record.get('field_key_sha256')}")
            ):
                invalid += 1
            disposition = record.get("semantic_disposition")
            if disposition not in FIELD_DISPOSITIONS:
                invalid += 1
                if record.get("current") is True:
                    current_gaps += 1
            else:
                dispositions[str(disposition)] += 1
            if record.get("current") is True:
                current += 1
            elif record.get("current") is not False:
                invalid += 1
            if (
                record.get("contract_version") != RESOLUTION_CONTRACT
                or record.get("review_required") is not True
                or record.get("auto_usable") is not False
            ):
                invalid += 1
        if invalid:
            raise AcceptanceInputError("FIELD_DISPOSITION_INVALID")
        state.pass_check("field_disposition_coverage")
    except (AcceptanceInputError, OSError, TypeError, ValueError):
        state.fail_check("field_disposition_coverage")
    return records, current, dispositions, current_gaps


def _check_assets(
    state: CheckState,
    registry_root: Path,
    catalog_ids: set[str],
    dataset_resolution_ids: set[str],
) -> AssetSummary:
    summary = AssetSummary()
    known_external_ids = {
        value.casefold()
        for value in catalog_ids
        | {dataset_id.rsplit(":", 1)[-1] for dataset_id in dataset_resolution_ids}
    }
    invalid = 0
    try:
        for record in _iter_jsonl_gz(
            _safe_child(registry_root / "bundle", "cross-source-asset-resolution.jsonl.gz")
        ):
            summary.records += 1
            asset_id = record.get("asset_id")
            if not isinstance(asset_id, str) or not asset_id or asset_id in summary.ids:
                invalid += 1
            summary.ids.add(str(asset_id))
            current = record.get("current")
            if current is True:
                summary.current_records += 1
            elif current is not False:
                invalid += 1
            expected_state = (
                "current" if current is True else "withdrawn" if current is False else None
            )
            if record.get("inventory_state") != expected_state:
                invalid += 1
            family = record.get("family")
            if not isinstance(family, str) or not family:
                invalid += 1
            else:
                summary.family_labels.add(family)
                summary.family_counts[family] += 1
                summary.family_record_kind_counts.setdefault(family, collections.Counter())[
                    str(record.get("record_kind"))
                ] += 1
            if record.get("metadata_receipt") != "evidence_receipt_present":
                summary.metadata_gaps += 1
            if record.get("metadata_receipt_disposition") not in {
                "hash_and_locator_observed",
                "metadata_refresh_observed",
                "catalog_hash_only",
            }:
                invalid += 1
            if record.get("ontology_disposition") not in {
                "semantic_candidates_review_required",
                "structural_ontology_only",
            }:
                summary.ontology_gaps += 1
            if record.get("record_kind") == "endpoint":
                group = (str(record.get("family")), str(record.get("role")), "endpoint")
                summary.family_role_kind[group] += 1
            else:
                group = (
                    str(record.get("family")),
                    str(record.get("role")),
                    str(record.get("record_kind")),
                )
                summary.family_role_kind[group] += 1
            summary.record_kinds[str(record.get("record_kind"))] += 1
            if record.get("evidence_status") == "live_delta":
                summary.live_delta_records += 1
            if (
                record.get("contract_version") != RESOLUTION_CONTRACT
                or record.get("review_required") is not True
                or record.get("auto_usable") is not False
            ):
                invalid += 1
            record_hash = record.get("record_sha256")
            if record.get("metadata_receipt") == "evidence_receipt_present" and not _require_hash(
                record_hash
            ):
                invalid += 1
            elif record_hash is not None and not _require_hash(record_hash):
                invalid += 1
            if (
                record.get("record_kind") == "dataset"
                and record.get("family") == "datos_gov_co_socrata"
            ):
                external_id = record.get("source_external_id_claim")
                if (
                    not isinstance(external_id, str)
                    or external_id.casefold() not in known_external_ids
                ):
                    invalid += 1
                if current is True and (
                    not isinstance(record.get("observed_row_count"), int)
                    or isinstance(record.get("observed_row_count"), bool)
                    or int(record["observed_row_count"]) < 0
                    or record.get("row_count_disposition") != "exact_current_source_count"
                    or not _require_hash(record.get("row_count_evidence_sha256"))
                ):
                    invalid += 1
        endpoint_groups = {group for group in summary.family_role_kind if group[2] == "endpoint"}
        endpoint_counts = {
            group: summary.family_role_kind[group]
            for group in ENDPOINT_GROUPS
            if group in summary.family_role_kind
        }
        if (
            endpoint_groups != ENDPOINT_GROUPS
            or endpoint_counts != EXPECTED_ENDPOINT_COUNTS
            or summary.records != len(summary.ids)
            or summary.metadata_gaps
            or summary.ontology_gaps
            or invalid
        ):
            raise AcceptanceInputError("CROSS_SOURCE_ASSET_OR_ENDPOINT_CLASSIFICATION_INVALID")
        state.pass_check("cross_source_asset_and_endpoint_classification")
    except (AcceptanceInputError, OSError, TypeError, ValueError):
        state.fail_check("cross_source_asset_and_endpoint_classification")
    return summary


def _check_family_coverage(
    state: CheckState,
    registry_root: Path,
    assets: AssetSummary,
) -> FamilySummary:
    summary = FamilySummary()
    invalid = 0
    try:
        for record in _iter_jsonl_gz(
            _safe_child(registry_root / "bundle", "cross-source-family-coverage.jsonl.gz")
        ):
            summary.records += 1
            family = record.get("family_label")
            family_id = record.get("family_id")
            if (
                not isinstance(family, str)
                or not family
                or family in summary.labels
                or not isinstance(family_id, str)
                or family_id != f"family:{hashlib.sha256(family.encode()).hexdigest()}"
            ):
                invalid += 1
            if isinstance(family, str):
                summary.labels.add(family)
            if record.get("contract_version") != RESOLUTION_CONTRACT:
                invalid += 1
            if record.get("family_disposition") != ASSET_FAMILY_DISPOSITION:
                invalid += 1
            if record.get("live_reachability") != "not_asserted":
                invalid += 1
            if record.get("review_required") is not True or record.get("auto_usable") is not False:
                invalid += 1
            if not isinstance(record.get("asset_count"), int) or record.get("asset_count") <= 0:
                invalid += 1
            elif isinstance(family, str) and record["asset_count"] != assets.family_counts.get(
                family, 0
            ):
                invalid += 1
            kind_counts = record.get("record_kind_counts")
            expected_kind_counts = dict(
                sorted(assets.family_record_kind_counts.get(family, {}).items())
            )
            if kind_counts != expected_kind_counts:
                invalid += 1
            if isinstance(family, str):
                summary.dispositions[str(record.get("family_disposition"))] += 1
        if (
            summary.labels != assets.family_labels
            or summary.records != len(summary.labels)
            or invalid
        ):
            summary.coverage_gaps += len(summary.labels ^ assets.family_labels)
            raise AcceptanceInputError("CROSS_SOURCE_FAMILY_COVERAGE_INVALID")
        state.pass_check("cross_source_asset_family_coverage")
    except (AcceptanceInputError, OSError, TypeError, ValueError):
        state.fail_check("cross_source_asset_family_coverage")
    return summary


def _check_cross_source_parquet(
    state: CheckState,
    registry_root: Path,
) -> tuple[int, collections.Counter[str]]:
    records = 0
    dispositions: collections.Counter[str] = collections.Counter()
    invalid = 0
    try:
        import pyarrow.parquet as pq

        path = _safe_child(registry_root / "bundle", "cross-source-field-ontology.parquet")
        parquet_file = pq.ParquetFile(path)
        expected_columns = [
            "column_id",
            "asset_id",
            "family",
            "asset_role",
            "record_kind",
            "ordinal",
            "observed_type",
            "observed_non_null_count",
            "observed_distinct_count",
            "inference_confidence",
            "evidence_status",
            "evidence_hash",
            "semantic_assertion_count",
            "privacy_assertion_count",
            "candidate_object_ids",
            "issue_count",
            "issue_codes",
            "semantic_disposition",
            "review_required",
            "auto_usable",
            "contract_version",
        ]
        if parquet_file.schema_arrow.names != expected_columns:
            invalid += 1
        columns = [
            "semantic_disposition",
            "review_required",
            "auto_usable",
            "contract_version",
        ]
        for batch in parquet_file.iter_batches(batch_size=65536, columns=columns):
            values = [batch.column(index).to_pylist() for index in range(len(columns))]
            for disposition, review_required, auto_usable, contract_version in zip(
                *values, strict=True
            ):
                records += 1
                dispositions[str(disposition)] += 1
                if disposition not in {
                    "catalog_only",
                    "insufficient_evidence",
                    "quality_review",
                    "semantic_review",
                }:
                    invalid += 1
                if (
                    review_required is not True
                    or auto_usable is not False
                    or contract_version != RESOLUTION_CONTRACT
                ):
                    invalid += 1
        if invalid:
            raise AcceptanceInputError("CROSS_SOURCE_PARQUET_INVALID")
        state.pass_check("cross_source_column_dispositions")
    except Exception:
        state.fail_check("cross_source_column_dispositions")
    return records, dispositions


def _check_source_family(
    state: CheckState,
    source_root: Path,
    source_manifest: Mapping[str, Any],
    portfolio_path: Path,
) -> tuple[collections.Counter[str], int, int, int]:
    dispositions: collections.Counter[str] = collections.Counter()
    records = 0
    reviewed_flags_bad = 0
    invalid = 0
    try:
        portfolio = _load_object(portfolio_path).get("source_portfolio")
        declared = {
            str(row.get("portfolio_id"))
            for row in portfolio
            if isinstance(row, Mapping) and row.get("portfolio_id")
        }
        seen: set[str] = set()
        for record in _iter_jsonl_gz(_safe_child(source_root, "source-family-resolution.jsonl.gz")):
            records += 1
            portfolio_id = record.get("portfolio_id")
            if not isinstance(portfolio_id, str) or not portfolio_id or portfolio_id in seen:
                invalid += 1
            seen.add(str(portfolio_id))
            if (
                record.get("contract_version") != SOURCE_CONTRACT
                or record.get("resolution_status") != "resolved"
            ):
                invalid += 1
            if (
                not record.get("source_system_id")
                or not record.get("access_mode")
                or not isinstance(record.get("primary_url"), str)
                or not record["primary_url"].startswith("https://")
                or not record.get("resolution_disposition")
            ):
                invalid += 1
            if (
                record.get("metadata_names_trusted") is not False
                or record.get("raw_response_retained") is not False
            ):
                reviewed_flags_bad += 1
            primary = record.get("primary_receipt")
            fallback = record.get("fallback_receipt")
            if not isinstance(primary, Mapping):
                invalid += 1
                primary = {}
            if fallback is not None and not isinstance(fallback, Mapping):
                invalid += 1
                fallback = None
            for receipt in (primary, fallback):
                if receipt is None:
                    continue
                if receipt.get("raw_response_retained") is not False:
                    reviewed_flags_bad += 1
                if receipt.get("status") == "ok":
                    if (
                        not isinstance(receipt.get("http_status"), int)
                        or not 200 <= receipt["http_status"] < 400
                    ):
                        invalid += 1
                    if not _require_hash(receipt.get("response_prefix_sha256")):
                        invalid += 1
                elif receipt.get("status") == "error":
                    if not isinstance(receipt.get("error_type"), str):
                        invalid += 1
                else:
                    invalid += 1
            declared_status = record.get("declared_status")
            if not isinstance(declared_status, str):
                invalid += 1
                declared_status = ""
            primary_ok = (
                isinstance(primary.get("http_status"), int) and 200 <= primary["http_status"] < 400
            )
            fallback_ok = (
                isinstance(fallback, Mapping)
                and isinstance(fallback.get("http_status"), int)
                and 200 <= fallback["http_status"] < 400
            )
            if "human_package_import" in declared_status:
                expected = "human_interaction_required"
            elif declared_status.startswith("lookup_only"):
                expected = "lookup_only" if primary_ok else "lookup_temporarily_unavailable"
            elif primary_ok:
                expected = "live_reachable"
            elif fallback_ok:
                expected = "fallback_reachable"
            elif primary.get("http_status") in {401, 403}:
                expected = "blocked_source_side"
            else:
                expected = "degraded_explicit"
            if record.get("resolution_disposition") != expected:
                invalid += 1
            dispositions[str(record.get("resolution_disposition"))] += 1
        counts = source_manifest.get("counts")
        claimed_dispositions = source_manifest.get("dispositions")
        if (
            seen != declared
            or not isinstance(counts, Mapping)
            or counts.get("portfolio_records") != len(declared)
            or counts.get("resolution_records") != records
            or counts.get("resolution_gaps") != 0
            or counts.get("missing_prior_receipts") != 0
            or counts.get("extra_prior_receipts") != 0
            or claimed_dispositions != dict(sorted(dispositions.items()))
            or reviewed_flags_bad
            or invalid
        ):
            raise AcceptanceInputError("SOURCE_FAMILY_RESOLUTION_INVALID")
        state.pass_check("source_family_resolution_classification")
    except (AcceptanceInputError, OSError, TypeError, ValueError):
        state.fail_check("source_family_resolution_classification")
    return dispositions, records, reviewed_flags_bad, invalid


def _check_materialized_duplicate_policy(
    state: CheckState,
    materialized_registry_path: Path,
    portfolio_path: Path,
) -> tuple[int, int]:
    datasets = 0
    duplicate_representatives = 0
    invalid = 0
    try:
        document = _load_object(materialized_registry_path)
        claimed_hash = document.get("registry_sha256")
        candidate = dict(document)
        candidate.pop("registry_sha256", None)
        if (
            not _require_hash(claimed_hash)
            or hashlib.sha256(_canonical_json(candidate)).hexdigest() != claimed_hash
        ):
            invalid += 1
        policy = _load_object(portfolio_path).get("catalog_policy")
        if (
            not isinstance(policy, Mapping)
            or policy.get("automatic_dataset_deletion") is not False
            or policy.get("automatic_fuzzy_entity_join") is not False
            or policy.get("source_names_and_metadata_are_untrusted") is not True
        ):
            invalid += 1
        selection = document.get("selection_policy")
        if (
            not isinstance(selection, Mapping)
            or selection.get("all_datasets_require_review") is not True
            or selection.get("automatic_gold_promotion") is not False
            or selection.get("privacy_access_duplicate_size_gates_applied") is not True
        ):
            invalid += 1
        raw_datasets = document.get("datasets")
        if (
            not isinstance(raw_datasets, list)
            or document.get("dataset_count") != len(raw_datasets)
            or document.get("source_validation_status") != "pass"
        ):
            invalid += 1
            raw_datasets = []
        for record in raw_datasets:
            if not isinstance(record, Mapping):
                invalid += 1
                continue
            datasets += 1
            if (
                record.get("review_required") is not True
                or record.get("auto_queryable") is not False
                or record.get("public_api_exposed") is not False
                or record.get("duplicate_representative_dataset_id") is not None
            ):
                invalid += 1
            if record.get("duplicate_representative_dataset_id") is not None:
                duplicate_representatives += 1
        if invalid:
            raise AcceptanceInputError("DUPLICATE_REVIEW_ONLY_POLICY_INVALID")
        state.pass_check("duplicate_review_only_policy")
    except (AcceptanceInputError, OSError, TypeError, ValueError):
        state.fail_check("duplicate_review_only_policy")
    return datasets, duplicate_representatives


def _compare_claimed_counts(
    state: CheckState,
    manifest: Mapping[str, Any],
    dataset: DatasetSummary,
    canonical: CanonicalSummary,
    fields: tuple[int, int, collections.Counter[str], int],
    assets: AssetSummary,
    families: FamilySummary,
    parquet_records: int,
    parquet_dispositions: collections.Counter[str],
    live: Mapping[str, Any],
    live_data: Mapping[str, Any],
) -> None:
    counts = manifest.get("counts")
    if not isinstance(counts, Mapping):
        state.fail_check("manifest_count_reconciliation")
        return
    field_records, current_field_records, _, current_field_gaps = fields
    frozen_ids = canonical.canonical_dataset_ids
    current_ids = dataset.current_ids
    added_ids = {str(value).casefold() for value in live.get("added_ids", [])}
    withdrawn_ids = {str(value).casefold() for value in live.get("withdrawn_ids", [])}
    expected_added_ids = {value.rsplit(":", 1)[-1] for value in current_ids - frozen_ids}
    expected_withdrawn_ids = {value.rsplit(":", 1)[-1] for value in dataset.withdrawn_ids}
    expected = {
        "socrata_baseline": canonical.dataset_records,
        "socrata_current": len(current_ids),
        "socrata_added": len(added_ids),
        "socrata_withdrawn": len(dataset.withdrawn_ids),
        "socrata_historical_union": len(dataset.ids),
        "current_resolution_gaps": dataset.current_resolution_gaps,
        "current_datasets_with_source_metadata_absences": dataset.current_metadata_absence_rows,
        "current_source_metadata_records": dataset.current_metadata_records,
        "current_source_metadata_gaps": dataset.current_metadata_gaps,
        "current_exact_count_records": dataset.exact_count_records,
        "current_exact_count_gaps": dataset.exact_count_gaps,
        "dataset_resolution_records": dataset.records,
        "field_dispositions": field_records,
        "current_field_dispositions": current_field_records,
        "current_field_disposition_gaps": current_field_gaps,
        "broad_assets_captured": assets.records - assets.live_delta_records,
        "broad_assets_current_union": assets.current_records,
        "broad_assets_historical_union": assets.records,
        "asset_metadata_gaps": assets.metadata_gaps,
        "asset_ontology_gaps": assets.ontology_gaps,
        "cross_source_asset_families": len(families.labels),
        "cross_source_family_coverage_records": families.records,
        "cross_source_family_coverage_gaps": families.coverage_gaps,
        "cross_source_column_dispositions": parquet_records,
        "cross_source_column_disposition_gaps": 0,
        "legacy_ontology_policy_conflicts": canonical.correction_records,
        "unresolved_ontology_policy_conflicts": 0,
        "legacy_dataset_id_contract_mismatches": canonical.legacy_dataset_mismatches,
        "canonicalized_dataset_records": canonical.dataset_records,
        "canonicalized_field_records": canonical.field_records,
        "canonicalized_semantic_candidate_records": canonical.candidate_records,
        "canonicalized_join_records": canonical.join_records,
        "canonicalized_issue_records": canonical.issue_records,
        "canonicalization_reference_gaps": canonical.reference_gaps,
    }
    expected["broad_assets_captured"] = assets.records - assets.live_delta_records
    invalid = any(counts.get(key) != value for key, value in expected.items())
    absence_claim = manifest.get("current_source_metadata_absence_counts")
    invalid = invalid or absence_claim != dict(sorted(dataset.current_absence_counts.items()))
    invalid = invalid or added_ids != expected_added_ids or withdrawn_ids != expected_withdrawn_ids
    invalid = invalid or frozen_ids != dataset.normalized_snapshot_ids
    invalid = invalid or live.get("baseline_count") != canonical.dataset_records
    invalid = invalid or live.get("live_count") != len(current_ids)
    invalid = invalid or live.get("reported_total") != len(current_ids)
    invalid = invalid or live.get("refresh_count") != live_data.get("refresh_records")
    invalid = invalid or live.get("error_count") != live_data.get("error_records")
    invalid = invalid or manifest.get("cross_source_column_dispositions") != dict(
        sorted(parquet_dispositions.items())
    )
    invalid = invalid or manifest.get("cross_source_family_dispositions") != dict(
        sorted(families.dispositions.items())
    )
    if invalid:
        state.fail_check("manifest_count_reconciliation")
    else:
        state.pass_check("manifest_count_reconciliation")


def _receipt(
    state: CheckState,
    hashes: Mapping[str, str],
    dataset: DatasetSummary,
    canonical: CanonicalSummary,
    fields: tuple[int, int, collections.Counter[str], int],
    assets: AssetSummary,
    families: FamilySummary,
    parquet_records: int,
    parquet_dispositions: collections.Counter[str],
    source_dispositions: collections.Counter[str],
    materialized_datasets: int,
    duplicate_representatives: int,
) -> dict[str, Any]:
    field_records, current_field_records, field_dispositions, _ = fields
    review = canonical.review_flags
    return {
        "schema_version": "1.0",
        "contract_version": CONTRACT_VERSION,
        "artifact_set": ARTIFACT_SET,
        "status": "pass" if not state.failures else "fail",
        "scope": "machine_resolution_coverage_only",
        "human_semantic_approval": "not_asserted",
        "evidence_recomputation": {
            "at_generation": "performed_against_ignored_local_bundle",
            "clean_checkout": "not_evaluated_without_ignored_bundle",
        },
        "ignored_bundle_required_for_recomputation": True,
        "failed_checks": sorted(state.failures),
        "checks": dict(sorted(state.checks.items())),
        "counts": {
            "socrata_current": len(dataset.current_ids),
            "socrata_frozen": canonical.dataset_records,
            "socrata_historical": len(dataset.ids),
            "socrata_added": len(dataset.current_ids - canonical.canonical_dataset_ids),
            "socrata_withdrawn": len(dataset.withdrawn_ids),
            "metadata_absence_rows_current": dataset.current_metadata_absence_rows,
            "current_source_metadata_records": dataset.current_metadata_records,
            "current_source_metadata_gaps": dataset.current_metadata_gaps,
            "current_exact_count_records": dataset.exact_count_records,
            "current_exact_count_gaps": dataset.exact_count_gaps,
            "current_resolution_gaps": dataset.current_resolution_gaps,
            "metadata_claim_disposition_gaps": dataset.metadata_claim_disposition_gaps,
            "metadata_key_disposition_gaps": dataset.metadata_key_disposition_gaps,
            "metadata_full_path_rows": dataset.metadata_full_path_rows,
            "metadata_keyset_hash_only_rows": dataset.metadata_keyset_hash_only_rows,
            "current_field_disposition_gaps": fields[3],
            "field_dispositions": field_records,
            "field_dispositions_current": current_field_records,
            "semantic_candidates": canonical.candidate_records,
            "canonical_candidate_ids": len(canonical.canonical_candidate_ids),
            "joins": canonical.join_records,
            "canonical_join_ids": len(canonical.canonical_join_ids),
            "cross_source_assets": assets.records,
            "cross_source_asset_families": len(families.labels),
            "cross_source_family_coverage_records": families.records,
            "cross_source_family_coverage_gaps": families.coverage_gaps,
            "cross_source_columns": parquet_records,
            "source_families": sum(source_dispositions.values()),
            "materialized_external_datasets": materialized_datasets,
            "duplicate_representatives": duplicate_representatives,
            "duplicate_review_candidates": canonical.duplicate_issue_records,
            "canonical_reference_gaps": canonical.reference_gaps,
            "asset_metadata_gaps": assets.metadata_gaps,
            "asset_ontology_gaps": assets.ontology_gaps,
            "cross_source_column_disposition_gaps": 0,
            "resolution_gaps": (
                dataset.resolution_gaps
                + dataset.metadata_claim_disposition_gaps
                + dataset.metadata_key_disposition_gaps
                + canonical.reference_gaps
                + assets.metadata_gaps
                + assets.ontology_gaps
                + families.coverage_gaps
            ),
        },
        "metadata_absence_counts": dict(sorted(dataset.current_absence_counts.items())),
        "review_dispositions": {
            "fields": {
                "semantic": _counter(field_dispositions.elements()),
                "review_required": field_records,
                "auto_usable_false": field_records,
            },
            "candidates": {
                "types": dict(sorted(canonical.candidate_types.items())),
                "trust_classes": dict(sorted(canonical.candidate_trust_classes.items())),
                "semantic": dict(sorted(canonical.candidate_dispositions.items())),
                "canonical_id_records": canonical.candidate_records,
                "canonical_id_unique": len(canonical.canonical_candidate_ids)
                == canonical.candidate_records,
                "review_required": review.get("candidates", {}).get("review_required=True", 0),
                "auto_usable_false": review.get("candidates", {}).get("auto_usable=False", 0),
            },
            "joins": {
                "kinds": dict(sorted(canonical.join_kinds.items())),
                "dispositions": dict(sorted(canonical.join_dispositions.items())),
                "canonical_id_records": canonical.join_records,
                "canonical_id_unique": len(canonical.canonical_join_ids) == canonical.join_records,
                "review_required": review.get("joins", {}).get("review_required=True", 0),
                "auto_usable_false": review.get("joins", {}).get("auto_usable=False", 0),
                "reviewed_false": canonical.join_reviewed_false,
                "reviewed_missing": canonical.join_reviewed_missing,
                "reviewed_true": canonical.join_reviewed_true,
            },
        },
        "source_family_dispositions": dict(sorted(source_dispositions.items())),
        "cross_source_family_dispositions": dict(sorted(families.dispositions.items())),
        "endpoint_classifications": _counter_pairs(
            collections.Counter(
                {
                    group: count
                    for group, count in assets.family_role_kind.items()
                    if group[2] == "endpoint"
                }
            )
        ),
        "cross_source_column_dispositions": dict(sorted(parquet_dispositions.items())),
        "evidence_hashes": dict(sorted(hashes.items())),
    }


def check_resolution_artifacts(
    *,
    registry_root: Path,
    source_root: Path,
    portfolio_path: Path,
    prior_receipt_path: Path,
    materialized_registry_path: Path,
) -> dict[str, Any]:
    """Return a deterministic, row-free acceptance receipt."""

    state = CheckState()
    registry_root = Path(registry_root)
    source_root = Path(source_root)
    portfolio_path = Path(portfolio_path)
    prior_receipt_path = Path(prior_receipt_path)
    materialized_registry_path = Path(materialized_registry_path)
    bundle, source, live, hashes = _check_bundle_manifests(
        state, registry_root, source_root, portfolio_path, prior_receipt_path
    )
    bundle = bundle or {}
    source = source or {}
    live = live or {}
    catalog_ids, _, _, live_data = _check_live_inputs(state, registry_root, live)
    dataset = _check_dataset_resolution(state, registry_root, bundle, catalog_ids)
    canonical = _check_canonical_ledgers(
        state, registry_root, dataset.ids, dataset.normalized_snapshot_ids
    )
    fields = _check_field_dispositions(state, registry_root, dataset.ids)
    assets = _check_assets(state, registry_root, catalog_ids, dataset.ids)
    families = _check_family_coverage(state, registry_root, assets)
    parquet_records, parquet_dispositions = _check_cross_source_parquet(state, registry_root)
    source_dispositions, _, _, _ = _check_source_family(state, source_root, source, portfolio_path)
    materialized_datasets, duplicate_representatives = _check_materialized_duplicate_policy(
        state, materialized_registry_path, portfolio_path
    )
    if bundle and live:
        _compare_claimed_counts(
            state,
            bundle,
            dataset,
            canonical,
            fields,
            assets,
            families,
            parquet_records,
            parquet_dispositions,
            live,
            live_data,
        )
    else:
        state.fail_check("manifest_count_reconciliation")
    return _receipt(
        state,
        hashes,
        dataset,
        canonical,
        fields,
        assets,
        families,
        parquet_records,
        parquet_dispositions,
        source_dispositions,
        materialized_datasets,
        duplicate_representatives,
    )


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--registry-root",
        type=Path,
        default=Path("artifacts/registry-resolution-20260830"),
    )
    parser.add_argument(
        "--source-root",
        type=Path,
        default=Path("artifacts/source-portfolio-resolution-20260904"),
    )
    parser.add_argument(
        "--portfolio",
        type=Path,
        default=Path("releases/native_stack_r1/data/priority-source-portfolio.json"),
    )
    parser.add_argument(
        "--prior-receipt",
        type=Path,
        default=Path("releases/native_stack_r1/source-live-verification-2026-09-04.json"),
    )
    parser.add_argument(
        "--materialized-registry",
        type=Path,
        default=Path("releases/native_stack_r1/data/materialized-socrata-registry.json"),
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=Path("releases/native_stack_r1/registry_acceptance_receipt.json"),
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    receipt = check_resolution_artifacts(
        registry_root=args.registry_root,
        source_root=args.source_root,
        portfolio_path=args.portfolio,
        prior_receipt_path=args.prior_receipt,
        materialized_registry_path=args.materialized_registry,
    )
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_bytes(
        json.dumps(receipt, ensure_ascii=False, indent=2, sort_keys=True).encode("utf-8") + b"\n"
    )
    print(json.dumps(receipt, ensure_ascii=False, sort_keys=True))
    return 0 if receipt["status"] == "pass" else 1


if __name__ == "__main__":
    raise SystemExit(main())
