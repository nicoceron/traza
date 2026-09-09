"""Bounded terminal recovery for the remaining source-foundation gaps.

This module is intentionally separate from the original profilers and their
checkpoints.  It derives the assigned targets from the final retained
artifacts, performs at most three documented query alternatives per target,
and writes aggregate-only receipts under ``terminal-recovery``.  It never
changes a source-foundation checkpoint, manifest, or historical receipt.

The live path uses the P07 managed HTTP client with one concurrent request and
one request per second for each approved host, two attempts, a two MiB body
cap, and a ninety-second per-alternative deadline.  A response is only
promoted to exact recovery after its source-native parser and identity checks
pass.  A successful SIEP flow that is not one of the assigned exact flows is
recorded as alternate evidence only.
"""

from __future__ import annotations

import argparse
import asyncio
import copy
import gzip
import hashlib
import json
import math
import re
from collections import Counter
from collections.abc import Callable, Iterable, Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from time import monotonic
from typing import Any

from ops.runtime.source_recovery_summary import terminal_field_profiles

from cpdi_contracts import (
    FetchRequest,
    HostPolicy,
    RunContext,
    canonical_json_hash,
    fetch_request_fingerprint,
)
from cpdi_ingest import (
    TRANSPORT_ERROR_CATEGORIES,
    FetchedResponse,
    HostPolicyRegistry,
    ManagedHttpClient,
)
from cpdi_parsers import SdmxStructureLimits, inspect_sdmx_structure
from releases.native_stack_r1.source_foundation_live import _atomic_write_json
from releases.native_stack_r1.source_foundation_presence import quote_soql_identifier
from releases.native_stack_r1.source_foundation_siep_values import (
    _generic_value_map,
    _validate_xml_envelope,
    load_official_codelist_cache,
    parse_observation_body,
)

VERSION = "1.0.0"
SCHEMA_VERSION = "source-foundation-terminal-recovery/1"
SOCRATA_SOURCE_SYSTEM_ID = "socrata-www-datos-gov-co"
SOCRATA_HOST = "www.datos.gov.co"
SOCRATA_POLICY_ID = "socrata-www-datos-gov-co-terminal-recovery-v1"
SIEP_SOURCE_SYSTEM_ID = "dane-siep-sdmx"
SIEP_HOST = "siep.dane.gov.co"
SIEP_POLICY_ID = "dane-siep-sdmx-terminal-recovery-v1"
SIEP_BASE_URL = f"https://{SIEP_HOST}/nsi-jax-ws"
MAX_RESPONSE_BYTES = 2 * 1024 * 1024
MAX_ATTEMPTS = 2
MAX_ALTERNATIVES = 3
STAGE_DEADLINE_SECONDS = 90
SOCRATA_TOTAL_TARGET_COUNT = 4
SOCRATA_FIELD_TARGET = "gw2d-7n7y:fch_publ_tarifa_apl"
SIEP_TARGET_DATASETS = frozenset(
    {
        "DANE:M_DEUE_EA_GEO:1.0",
        "DANE:M_DEUE_EA_TS_CIIU:1.0",
    }
)
RETRYABLE_STATUS_CODES = {408, 425, 429, 500, 502, 503, 504}
HASH_RE = re.compile(r"^[0-9a-f]{64}$")
SAFE_RUN_ID_RE = re.compile(r"^[A-Za-z0-9_.:-]{8,160}$")

OFFICIAL_DOCUMENTATION = {
    "socrata_count": "https://dev.socrata.com/docs/functions/count",
    "socrata_endpoints": "https://dev.socrata.com/docs/endpoints",
    "socrata_query": "https://dev.socrata.com/docs/queries/query.html",
    "sdmx_standards": "https://sdmx.org/standards-2/",
    "sdmx_rest_guidelines": (
        "https://sdmx.org/wp-content/uploads/SDMX_2-1-1-SECTION_07_WebServicesGuidelines_2013-04.pdf"
    ),
}

_FORBIDDEN_RAW_KEYS = frozenset(
    {
        "raw",
        "raw_body",
        "raw_rows",
        "raw_values",
        "sample_records",
        "sample_values",
        "observed_values",
        "row_values",
        "value_hashes",
    }
)


class TerminalRecoveryError(ValueError):
    """A fail-closed offline or assignment error."""


class _Clock:
    def now_utc(self) -> datetime:
        return datetime.now(UTC)


def _now() -> str:
    return datetime.now(UTC).isoformat()


def _file_sha256(path: Path) -> str:
    hasher = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            hasher.update(chunk)
    return hasher.hexdigest()


def _read_json(path: Path) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as error:
        raise TerminalRecoveryError(f"JSON_INPUT_INVALID:{path}") from error
    if not isinstance(value, dict):
        raise TerminalRecoveryError(f"JSON_OBJECT_REQUIRED:{path}")
    return value


def _relative(root: Path, path: Path) -> str:
    try:
        return path.resolve(strict=False).relative_to(root.resolve()).as_posix()
    except ValueError:
        return path.resolve(strict=False).as_posix()


def _artifact(root: Path, path: Path) -> dict[str, str]:
    if not path.is_file():
        raise TerminalRecoveryError(f"REQUIRED_ARTIFACT_MISSING:{path}")
    return {"path": _relative(root, path), "sha256": _file_sha256(path)}


def _jsonl_gzip(path: Path) -> Iterable[dict[str, Any]]:
    try:
        with gzip.open(path, "rt", encoding="utf-8") as stream:
            for ordinal, line in enumerate(stream, 1):
                if not line.endswith("\n") or not line.strip():
                    raise TerminalRecoveryError(f"JSONL_FRAMING:{path}:{ordinal}")
                value = json.loads(line)
                if not isinstance(value, dict):
                    raise TerminalRecoveryError(f"JSONL_OBJECT_REQUIRED:{path}:{ordinal}")
                yield value
    except (OSError, UnicodeError, json.JSONDecodeError) as error:
        raise TerminalRecoveryError(f"JSONL_INPUT_INVALID:{path}") from error


def _safe_hash(value: object) -> str | None:
    return value if isinstance(value, str) and HASH_RE.fullmatch(value) else None


def _safe_attempt(attempt: Mapping[str, Any]) -> dict[str, Any]:
    allowed = {
        "attempt",
        "stage",
        "status",
        "status_code",
        "safe_code",
        "request_sha256",
        "body_sha256",
        "size_bytes",
        "started_at",
        "finished_at",
        "retrieved_at",
        "scratch_removed",
    }
    result: dict[str, Any] = {}
    for key in sorted(allowed):
        value = attempt.get(key)
        if isinstance(value, (str, int, float, bool)) or value is None:
            result[key] = value
    return result


def _safe_error_receipt(value: Mapping[str, Any]) -> dict[str, Any]:
    """Keep only non-content fields from an existing error artifact."""

    result: dict[str, Any] = {}
    for key in (
        "request_sha256",
        "safe_code",
        "stage",
        "source_identity",
        "flow_id",
        "status_code",
        "request_url",
        "retrieved_at",
        "response_bytes",
        "classification",
        "detected_content_type",
        "body_sha256",
    ):
        item = value.get(key)
        if isinstance(item, Mapping) and key == "response":
            continue
        if isinstance(item, (str, int, float, bool)) or item is None:
            result[key] = item
    response = value.get("response")
    if isinstance(response, Mapping):
        for key in (
            "request_url",
            "final_url",
            "retrieved_at",
            "status_code",
            "response_bytes",
            "classification",
            "detected_content_type",
            "body_sha256",
        ):
            item = response.get(key)
            if isinstance(item, (str, int, float, bool)) or item is None:
                result[key] = item
        body_hash = response.get("body_sha256")
        if isinstance(body_hash, str) and HASH_RE.fullmatch(body_hash):
            result["response_hashes"] = {"body_sha256": body_hash}
    return result


def _historical_response_receipts(path: Path, source_identity: str) -> list[dict[str, Any]]:
    """Extract bounded response receipts without retaining an old body or row."""

    results: list[dict[str, Any]] = []
    seen: set[tuple[object, object, object]] = set()

    def visit(value: object) -> None:
        if len(results) >= 8:
            return
        if isinstance(value, Mapping):
            if value.get("source_identity") == source_identity and (
                "response" in value or "status_code" in value
            ):
                receipt = _safe_error_receipt(value)
                marker = (
                    receipt.get("request_sha256"),
                    receipt.get("status_code"),
                    receipt.get("body_sha256"),
                )
                if marker not in seen and (
                    receipt.get("body_sha256") or receipt.get("status_code")
                ):
                    seen.add(marker)
                    results.append(receipt)
            response = value.get("response")
            if isinstance(response, Mapping):
                receipt = _safe_error_receipt(value)
                marker = (
                    receipt.get("request_sha256"),
                    receipt.get("status_code"),
                    receipt.get("body_sha256"),
                )
                if marker not in seen and receipt.get("body_sha256"):
                    seen.add(marker)
                    results.append(receipt)
            for child in value.values():
                visit(child)
        elif isinstance(value, list):
            for child in value:
                visit(child)

    for row in _jsonl_gzip(path):
        if row.get("source_identity") == source_identity:
            visit(row)
        if len(results) >= 8:
            break
    return results


def _derive_socrata_total_targets(root: Path) -> tuple[list[dict[str, Any]], list[Path]]:
    gap_root = root / "releases/native_stack_r1/data/source-foundation/gap-profiles"
    checkpoints = sorted(gap_root.glob("batch-*/checkpoint.json"))
    if not checkpoints:
        raise TerminalRecoveryError("SOCRATA_CHECKPOINTS_MISSING")
    ledgers: dict[str, tuple[dict[str, Any], Path]] = {}
    for path in sorted(gap_root.glob("batch-*/resource-ledger.jsonl.gz")):
        for row in _jsonl_gzip(path):
            dataset_id = row.get("dataset_id")
            if isinstance(dataset_id, str) and dataset_id not in ledgers:
                ledgers[dataset_id] = (row, path)

    targets: list[dict[str, Any]] = []
    input_paths: list[Path] = []
    seen: set[str] = set()
    for checkpoint_path in checkpoints:
        checkpoint = _read_json(checkpoint_path)
        datasets = checkpoint.get("datasets")
        if not isinstance(datasets, Mapping):
            raise TerminalRecoveryError(f"CHECKPOINT_DATASETS_INVALID:{checkpoint_path}")
        for dataset_id, state in datasets.items():
            if not isinstance(dataset_id, str) or not isinstance(state, Mapping):
                continue
            attempts = state.get("attempts", [])
            if not isinstance(attempts, list):
                continue
            count_attempts = [
                item
                for item in attempts
                if isinstance(item, Mapping)
                and item.get("stage") in {"count_before_samples", "count_recovery_after_samples"}
            ]
            if not count_attempts:
                continue
            if any(item.get("status") == "succeeded" for item in count_attempts):
                continue
            ledger, ledger_path = ledgers.get(dataset_id, ({}, Path()))
            if ledger.get("count_available") is not False:
                continue
            if dataset_id in seen:
                raise TerminalRecoveryError(f"SOCRATA_TARGET_DUPLICATE:{dataset_id}")
            seen.add(dataset_id)
            input_paths.extend([checkpoint_path, ledger_path])
            targets.append(
                {
                    "dataset_id": dataset_id,
                    "source_identity": f"{SOCRATA_HOST}:{dataset_id}",
                    "request_url": f"https://{SOCRATA_HOST}/resource/{dataset_id}.json",
                    "historical_batch": checkpoint_path.parent.name,
                    "historical_count_failures": [_safe_attempt(item) for item in count_attempts],
                    "historical_ledger": {
                        "count_available": ledger.get("count_available"),
                        "status": ledger.get("status"),
                        "source_identity": ledger.get("source_identity"),
                        "current_revision_verified": ledger.get("current_revision_verified"),
                    },
                }
            )

    targets.sort(key=lambda item: item["dataset_id"])
    if len(targets) != SOCRATA_TOTAL_TARGET_COUNT:
        raise TerminalRecoveryError(f"SOCRATA_REMAINING_TOTAL_TARGET_COUNT:{len(targets)}")
    return targets, input_paths


def _derive_socrata_field_target(root: Path) -> tuple[dict[str, Any], Path]:
    path = root / (
        "releases/native_stack_r1/data/source-foundation/gap-verification/"
        "target-field-dispositions.jsonl.gz"
    )
    matches: list[dict[str, Any]] = []
    for row in _jsonl_gzip(path):
        if (
            row.get("source_identity") == f"{SOCRATA_HOST}:gw2d-7n7y"
            and row.get("source_field_key") == "fch_publ_tarifa_apl"
        ):
            matches.append(row)
    if len(matches) != 1:
        raise TerminalRecoveryError(f"SOCRATA_FIELD_TARGET_MATCHES:{len(matches)}")
    row = matches[0]
    if row.get("status") != "absent_in_bounded_sample":
        raise TerminalRecoveryError("SOCRATA_FIELD_TARGET_STATUS_CHANGED")
    target = {
        "dataset_id": "gw2d-7n7y",
        "source_identity": row["source_identity"],
        "source_field_key": row["source_field_key"],
        "request_url": f"https://{SOCRATA_HOST}/resource/gw2d-7n7y.json",
        "historical_status": row.get("status"),
        "original_field_record_sha256": row.get("original_field_record_sha256"),
        "profile_record_sha256": row.get("profile_record_sha256"),
        "historical_observed_counts": row.get("observed_counts"),
        "historical_probe_failures": [
            _safe_error_receipt(item)
            for item in row.get("bounded_probe_errors", [])
            if isinstance(item, Mapping)
        ],
    }
    return target, path


def _siep_target_projection(
    flow: Mapping[str, Any], historical: list[dict[str, Any]]
) -> dict[str, Any]:
    reference = flow.get("dataflow_reference")
    if not isinstance(reference, Mapping):
        raise TerminalRecoveryError("SIEP_DATAFLOW_REFERENCE_INVALID")
    query = flow.get("query")
    if not isinstance(query, list):
        raise TerminalRecoveryError("SIEP_QUERY_INVALID")
    return {
        "source_dataset_id": flow.get("source_dataset_id"),
        "source_identity": flow.get("source_identity"),
        "flow_id": flow.get("flow_id"),
        "dataflow_reference": {
            "agency_id": reference.get("agency_id"),
            "id": reference.get("id"),
            "version": reference.get("version"),
        },
        "dsd_ref": flow.get("dsd_ref"),
        "dimension_field_keys": list(flow.get("dimension_field_keys", [])),
        "attribute_field_keys": list(flow.get("attribute_field_keys", [])),
        "field_candidates": [
            {
                key: item.get(key)
                for key in ("source_field_id", "source_role", "source_codelist_ref")
                if key in item
            }
            for item in flow.get("field_candidates", [])
            if isinstance(item, Mapping)
        ],
        "time_field_key": flow.get("time_field_key"),
        "primary_measure_field_key": flow.get("primary_measure_field_key"),
        "key_codes": [
            {key: item.get(key) for key in ("field_id", "code", "codelist_ref") if key in item}
            for item in flow.get("key_codes", [])
            if isinstance(item, Mapping)
        ],
        "structure_identity": flow.get("structure_identity"),
        "historical_source_resource_status": flow.get("historical_source_resource_status"),
        "sdmx_key": flow.get("sdmx_key"),
        "request_url": flow.get("request_url"),
        "query": [[str(pair[0]), str(pair[1])] for pair in query],
        "historical_receipts": historical,
    }


def _existing_alternate_working_flow(root: Path, target_ids: set[str]) -> dict[str, Any] | None:
    path = root / (
        "releases/native_stack_r1/data/source-foundation/siep-values/observation-profiles.jsonl.gz"
    )
    if not path.is_file():
        return None
    for profile in _jsonl_gzip(path):
        if (
            profile.get("access_success") is True
            and isinstance(profile.get("source_dataset_id"), str)
            and profile["source_dataset_id"] not in target_ids
        ):
            receipt = profile.get("current_receipt")
            return {
                "evidence_kind": "existing_successful_siep_flow_reference",
                "exact_flow_recovery": False,
                "source_dataset_id": profile.get("source_dataset_id"),
                "source_identity": profile.get("source_identity"),
                "flow_id": profile.get("flow_id"),
                "observation_presence": profile.get("observation_presence"),
                "rows_observed": profile.get("rows_observed"),
                "receipt": {
                    key: receipt.get(key)
                    for key in (
                        "request_url",
                        "status_code",
                        "retrieved_at",
                        "response_bytes",
                        "body_sha256",
                        "detected_content_type",
                    )
                    if isinstance(receipt, Mapping) and receipt.get(key) is not None
                },
                "artifact": _artifact(root, path),
            }
    return None


def build_assignment(root: Path) -> dict[str, Any]:
    """Derive the exact assigned targets from final retained artifacts."""

    root = root.resolve()
    socrata_targets, socrata_checkpoint_paths = _derive_socrata_total_targets(root)
    field_target, field_path = _derive_socrata_field_target(root)
    siep_dir = root / "releases/native_stack_r1/data/source-foundation/siep-values"
    assignment_path = siep_dir / "assignment.json"
    errors_path = siep_dir / "errors.jsonl.gz"
    profiles_path = siep_dir / "observation-profiles.jsonl.gz"
    assignment = _read_json(assignment_path)
    wanted = assignment.get("flows")
    if not isinstance(wanted, list):
        raise TerminalRecoveryError("SIEP_ASSIGNMENT_FLOWS_INVALID")
    siep_targets = []
    for flow in wanted:
        if not isinstance(flow, Mapping):
            continue
        if flow.get("source_dataset_id") in SIEP_TARGET_DATASETS:
            siep_targets.append(
                _siep_target_projection(
                    flow,
                    _historical_response_receipts(errors_path, str(flow.get("source_identity"))),
                )
            )
    siep_targets.sort(key=lambda item: str(item["source_dataset_id"]))
    if {item["source_dataset_id"] for item in siep_targets} != set(SIEP_TARGET_DATASETS):
        raise TerminalRecoveryError("SIEP_EXACT_TARGET_ASSIGNMENT_MISMATCH")

    cache_path = Path(str(assignment.get("codelist_cache_path", "")))
    if not cache_path.is_absolute():
        cache_path = root / cache_path
    cache = load_official_codelist_cache(cache_path)
    input_paths = [
        *socrata_checkpoint_paths,
        field_path,
        assignment_path,
        errors_path,
        cache_path,
    ]
    if profiles_path.is_file():
        input_paths.append(profiles_path)
    unique_paths: list[Path] = []
    seen_paths: set[Path] = set()
    for path in input_paths:
        if path and path not in seen_paths:
            seen_paths.add(path)
            unique_paths.append(path)

    identity_set = {
        "socrata_total": [item["dataset_id"] for item in socrata_targets],
        "socrata_field": {
            "dataset_id": field_target["dataset_id"],
            "source_field_key": field_target["source_field_key"],
        },
        "siep": [
            {
                "source_dataset_id": item["source_dataset_id"],
                "flow_id": item["flow_id"],
                "request_url": item["request_url"],
                "query": item["query"],
            }
            for item in siep_targets
        ],
    }
    historical_alternate = _existing_alternate_working_flow(root, set(SIEP_TARGET_DATASETS))
    return {
        "schema_version": SCHEMA_VERSION,
        "contract_version": f"source-foundation-terminal-recovery/{VERSION}",
        "derived_at": _now(),
        "target_set_sha256": canonical_json_hash(identity_set),
        "target_set": identity_set,
        "source_artifacts": [_artifact(root, path) for path in unique_paths],
        "bounds": {
            "workers": 1,
            "max_alternatives_per_target": MAX_ALTERNATIVES,
            "max_attempts": MAX_ATTEMPTS,
            "max_response_bytes": MAX_RESPONSE_BYTES,
            "requests_per_second_each_host": 1.0,
            "max_concurrency_each_host": 1,
            "deadline_scope": "per_alternative",
            "alternative_deadline_seconds": STAGE_DEADLINE_SECONDS,
            "stage_deadline_seconds": STAGE_DEADLINE_SECONDS,
            "good_datasets_redownloaded": False,
        },
        "official_documentation": OFFICIAL_DOCUMENTATION,
        "socrata_total_targets": socrata_targets,
        "socrata_field_target": field_target,
        "siep_targets": siep_targets,
        "siep_official_metadata": {
            "profile": assignment.get("official_profile"),
            "codelist_cache": {
                "path": _relative(root, cache_path),
                "sha256": assignment.get("codelist_cache_sha256"),
                "verified_codelist_count": cache.get("codelist_count"),
                "verified_code_count": cache.get("code_count"),
            },
            "semantic_approval_status": assignment.get("semantic_approval_status"),
        },
        "existing_alternate_working_flow": historical_alternate,
    }


def socrata_terminal_policy() -> HostPolicy:
    return HostPolicy(
        host_policy_id=SOCRATA_POLICY_ID,
        allowed_schemes={"https"},
        allowed_hosts={SOCRATA_HOST},
        allowed_redirect_hosts=set(),
        allowed_methods={"GET"},
        retryable_methods={"GET"},
        max_concurrency=1,
        requests_per_second=1.0,
        burst=1,
        connect_timeout_seconds=15.0,
        read_timeout_seconds=30.0,
        max_response_bytes=MAX_RESPONSE_BYTES,
        retryable_status_codes=RETRYABLE_STATUS_CODES,
        max_attempts=MAX_ATTEMPTS,
        user_agent=f"cpdi-native-stack/source-foundation-terminal-recovery/{VERSION}",
    )


def siep_terminal_policy() -> HostPolicy:
    return HostPolicy(
        host_policy_id=SIEP_POLICY_ID,
        allowed_schemes={"https"},
        allowed_hosts={SIEP_HOST},
        allowed_redirect_hosts=set(),
        allowed_methods={"GET"},
        retryable_methods={"GET"},
        max_concurrency=1,
        requests_per_second=1.0,
        burst=1,
        connect_timeout_seconds=15.0,
        read_timeout_seconds=30.0,
        max_response_bytes=MAX_RESPONSE_BYTES,
        retryable_status_codes=RETRYABLE_STATUS_CODES,
        max_attempts=MAX_ATTEMPTS,
        user_agent=f"cpdi-native-stack/source-foundation-terminal-recovery/{VERSION}",
    )


def _request(
    *,
    source_system_id: str,
    asset_id: str,
    url: str,
    query: Sequence[tuple[str, str]],
    headers: Mapping[str, str],
    host_policy_id: str,
    expected_content_types: Sequence[str],
    alternative_id: str,
) -> FetchRequest:
    request_query = [(str(key), str(value)) for key, value in query]
    return FetchRequest(
        source_system_id=source_system_id,
        asset_id=asset_id,
        url=url,
        method="GET",
        query=request_query,
        headers=dict(headers),
        host_policy_id=host_policy_id,
        expected_content_types=list(expected_content_types),
        max_response_bytes=MAX_RESPONSE_BYTES,
        idempotency_key=canonical_json_hash(
            {
                "source_system_id": source_system_id,
                "asset_id": asset_id,
                "url": url,
                "query": request_query,
                "alternative_id": alternative_id,
            }
        ),
    )


def _safe_error(error: BaseException) -> tuple[str, dict[str, Any]]:
    code = getattr(error, "code", None)
    details: Mapping[str, Any] = {}
    to_detail = getattr(error, "to_error_detail", None)
    if callable(to_detail):
        try:
            envelope = to_detail()
            code = getattr(envelope, "code", code)
            candidate = getattr(envelope, "details", {})
            if isinstance(candidate, Mapping):
                details = candidate
        except Exception:
            details = {}
    safe_details: dict[str, Any] = {}
    for key in ("status_code", "attempt", "retry_after_seconds", "limit", "duration_ms"):
        value = details.get(key)
        if (
            isinstance(value, (int, float))
            and not isinstance(value, bool)
            and 0 <= value <= 2_147_483_647
            and math.isfinite(value)
        ):
            safe_details[key] = value
    category = details.get("transport_category")
    if isinstance(category, str) and category in TRANSPORT_ERROR_CATEGORIES:
        safe_details["transport_category"] = category
    return (str(code) if isinstance(code, str) and code else type(error).__name__), safe_details


def _response_receipt(response: FetchedResponse) -> dict[str, Any]:
    observation = response.observation
    body_hash = response.sha256.hex_digest
    return {
        "status": "response",
        "status_code": observation.status_code,
        "request_url": str(observation.request_url),
        "final_url": str(observation.final_url),
        "observed_at": observation.retrieved_at.isoformat(),
        "duration_ms": observation.duration_ms,
        "response_bytes": response.size_bytes,
        "detected_content_type": response.detected_content_type,
        "classification": response.classification,
        "warning_codes": list(response.warning_codes),
        "response_hashes": {"body_sha256": body_hash},
        "response_body_sha256": body_hash,
        "selected_headers": dict(observation.selected_headers),
    }


async def _fetch_one(
    client: Any,
    request: FetchRequest,
    context: RunContext,
    *,
    alternative_id: str,
    target_key: str,
    deadline: float | None = None,
) -> tuple[dict[str, Any], bytes | None]:
    request_sha256 = fetch_request_fingerprint(request).hex_digest
    started = monotonic()
    base = {
        "alternative_id": alternative_id,
        "target_key": target_key,
        "request_sha256": request_sha256,
        "request_url": str(request.url),
        "query": [[key, value] for key, value in request.query],
        "method": request.method,
        "observed_at": _now(),
        "stage_deadline_seconds": STAGE_DEADLINE_SECONDS,
        "response_hashes": {},
    }
    if deadline is not None and deadline <= asyncio.get_running_loop().time():
        return (
            {
                **base,
                "status": "error",
                "safe_code": "STAGE_DEADLINE_EXCEEDED",
                "stage_elapsed_ms": 0,
            },
            None,
        )
    timeout_seconds = (
        STAGE_DEADLINE_SECONDS
        if deadline is None
        else max(0.001, deadline - asyncio.get_running_loop().time())
    )
    try:
        async with asyncio.timeout(timeout_seconds):
            response = await client.fetch(request, context)
    except TimeoutError:
        return (
            {
                **base,
                "status": "error",
                "safe_code": "STAGE_DEADLINE_EXCEEDED",
                "stage_elapsed_ms": round((monotonic() - started) * 1000),
            },
            None,
        )
    except Exception as error:
        code, details = _safe_error(error)
        return (
            {
                **base,
                "status": "error",
                "safe_code": code,
                "error_details": details,
                "stage_elapsed_ms": round((monotonic() - started) * 1000),
                "access_denied": details.get("status_code") in {401, 403},
            },
            None,
        )

    try:
        spool_path = response.local_spool_path
        body = spool_path.read_bytes()
        if len(body) > MAX_RESPONSE_BYTES:
            raise TerminalRecoveryError("RESPONSE_TOO_LARGE_AFTER_FETCH")
    except Exception:
        body = None
    finally:
        try:
            response.local_spool_path.unlink(missing_ok=True)
        except OSError:
            pass

    receipt = {
        **base,
        **_response_receipt(response),
        "stage_elapsed_ms": round((monotonic() - started) * 1000),
        "access_denied": response.observation.status_code in {401, 403},
    }
    if body is None:
        receipt["safe_code"] = "RESPONSE_BODY_UNREADABLE"
        return receipt, None
    return receipt, body


def _socrata_count_value(payload: bytes, *, alias: str) -> int:
    try:
        value = json.loads(payload.decode("utf-8"))
    except (UnicodeError, json.JSONDecodeError) as error:
        raise TerminalRecoveryError("SOCRATA_COUNT_JSON_INVALID") from error
    if not isinstance(value, list) or len(value) != 1 or not isinstance(value[0], Mapping):
        raise TerminalRecoveryError("SOCRATA_COUNT_RESPONSE_SHAPE_INVALID")
    candidate = value[0].get(alias)
    if candidate is None:
        for fallback in ("count", "total", "row_count", "non_null_count"):
            if fallback in value[0]:
                candidate = value[0][fallback]
                break
    if isinstance(candidate, bool):
        candidate = None
    if isinstance(candidate, int) and candidate >= 0:
        return candidate
    if isinstance(candidate, str) and re.fullmatch(r"[0-9]+", candidate):
        return int(candidate)
    raise TerminalRecoveryError("SOCRATA_COUNT_RESPONSE_VALUE_INVALID")


def _json_type(value: object) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, int):
        return "integer"
    if isinstance(value, float):
        return "number"
    if isinstance(value, str):
        return "string"
    if isinstance(value, list):
        return "array"
    if isinstance(value, Mapping):
        return "object"
    return "other"


def _socrata_field_profile(payload: bytes, field_key: str) -> dict[str, Any]:
    try:
        value = json.loads(payload.decode("utf-8"))
    except (UnicodeError, json.JSONDecodeError) as error:
        raise TerminalRecoveryError("SOCRATA_FIELD_JSON_INVALID") from error
    if not isinstance(value, list) or len(value) > 3:
        raise TerminalRecoveryError("SOCRATA_FIELD_RESPONSE_SHAPE_INVALID")
    if any(not isinstance(row, Mapping) for row in value):
        raise TerminalRecoveryError("SOCRATA_FIELD_ROW_OBJECT_REQUIRED")
    counts: Counter[str] = Counter()
    present = non_null = explicit_null = absent = 0
    for row in value:
        if field_key not in row:
            absent += 1
            continue
        present += 1
        item = row[field_key]
        if item is None:
            explicit_null += 1
        else:
            non_null += 1
            counts[_json_type(item)] += 1
    return {
        "parser": "socrata_field_aggregate_only",
        "response_row_count": len(value),
        "field_present_count": present,
        "field_non_null_count": non_null,
        "field_explicit_null_count": explicit_null,
        "field_absent_count": absent,
        "observed_type_counts": dict(sorted(counts.items())),
        "raw_rows_retained": False,
        "raw_values_retained": False,
        "value_hashes_retained": False,
    }


def _socrata_count_alternatives(target: Mapping[str, Any]) -> list[dict[str, Any]]:
    url = str(target["request_url"])
    return [
        {
            "alternative_id": "select_count_star",
            "kind": "soql_select_aggregate",
            "query": [("$select", "count(*) AS total"), ("$limit", "1")],
            "alias": "total",
            "url": url,
        },
        {
            "alternative_id": "select_count_system_id",
            "kind": "soql_select_aggregate_system_id",
            "query": [("$select", "count(:id) AS total"), ("$limit", "1")],
            "alias": "total",
            "url": url,
        },
        {
            "alternative_id": "query_count_star",
            "kind": "soql_query_aggregate",
            "query": [("$query", "SELECT count(*) AS total LIMIT 1")],
            "alias": "total",
            "url": url,
        },
    ]


def _socrata_field_alternatives(target: Mapping[str, Any]) -> list[dict[str, Any]]:
    url = str(target["request_url"])
    field = quote_soql_identifier(str(target["source_field_key"]))
    return [
        {
            "alternative_id": "select_non_null_rows",
            "kind": "soql_select_non_null_rows",
            "query": [
                ("$select", f":id, {field}"),
                ("$where", f"{field} IS NOT NULL"),
                ("$order", ":id ASC"),
                ("$limit", "3"),
            ],
            "url": url,
            "parser": "rows",
        },
        {
            "alternative_id": "query_non_null_rows",
            "kind": "soql_query_non_null_rows",
            "query": [
                (
                    "$query",
                    f"SELECT :id, {field} WHERE {field} IS NOT NULL ORDER BY :id ASC LIMIT 3",
                )
            ],
            "url": url,
            "parser": "rows",
        },
        {
            "alternative_id": "select_non_null_count",
            "kind": "soql_select_field_aggregate",
            "query": [
                ("$select", f"count({field}) AS non_null_count"),
                ("$where", f"{field} IS NOT NULL"),
                ("$limit", "1"),
            ],
            "alias": "non_null_count",
            "url": url,
            "parser": "count",
        },
    ]


async def _run_socrata_count(
    client: Any,
    context: RunContext,
    target: Mapping[str, Any],
    *,
    deadline: float | None = None,
    on_receipt: Callable[[str, dict[str, Any]], None] | None = None,
) -> dict[str, Any]:
    observations: list[dict[str, Any]] = []
    deadline_count = 0
    target_key = f"socrata-total:{target['dataset_id']}"
    for spec in _socrata_count_alternatives(target):
        request = _request(
            source_system_id=SOCRATA_SOURCE_SYSTEM_ID,
            asset_id=f"terminal-recovery:{target_key}:{spec['alternative_id']}",
            url=str(spec["url"]),
            query=spec["query"],
            headers={"Accept": "application/json"},
            host_policy_id=SOCRATA_POLICY_ID,
            expected_content_types=("application/json",),
            alternative_id=str(spec["alternative_id"]),
        )
        receipt, body = await _fetch_one(
            client,
            request,
            context,
            alternative_id=str(spec["alternative_id"]),
            target_key=target_key,
            deadline=deadline,
        )
        observations.append(receipt)
        if on_receipt is not None:
            on_receipt(target_key, receipt)
        if receipt.get("safe_code") == "STAGE_DEADLINE_EXCEEDED":
            deadline_count += 1
            continue
        if receipt.get("access_denied"):
            break
        if body is None or receipt.get("status_code") != 200:
            continue
        try:
            count = _socrata_count_value(body, alias=str(spec["alias"]))
        except TerminalRecoveryError as error:
            receipt.update({"parser_status": "invalid", "safe_code": str(error)})
            continue
        receipt.update(
            {
                "parser_status": "success",
                "parsed": {"aggregate": "row_count", "row_count": count},
            }
        )
        return {
            "dataset_id": target["dataset_id"],
            "source_identity": target["source_identity"],
            "exact_recovered": True,
            "recovery_status": "exact_total_count_recovered",
            "recovered_count": count,
            "observations": observations,
        }
    status = (
        "access_denied"
        if any(item.get("access_denied") for item in observations)
        else "all_alternatives_deadline_exceeded"
        if deadline_count == len(observations)
        else "not_recovered"
    )
    return {
        "dataset_id": target["dataset_id"],
        "source_identity": target["source_identity"],
        "exact_recovered": False,
        "recovery_status": status,
        "observations": observations,
    }


async def _run_socrata_field(
    client: Any,
    context: RunContext,
    target: Mapping[str, Any],
    *,
    deadline: float | None = None,
    on_receipt: Callable[[str, dict[str, Any]], None] | None = None,
) -> dict[str, Any]:
    observations: list[dict[str, Any]] = []
    deadline_count = 0
    target_key = f"socrata-field:{target['dataset_id']}:{target['source_field_key']}"
    for spec in _socrata_field_alternatives(target):
        request = _request(
            source_system_id=SOCRATA_SOURCE_SYSTEM_ID,
            asset_id=f"terminal-recovery:{target_key}:{spec['alternative_id']}",
            url=str(spec["url"]),
            query=spec["query"],
            headers={"Accept": "application/json"},
            host_policy_id=SOCRATA_POLICY_ID,
            expected_content_types=("application/json",),
            alternative_id=str(spec["alternative_id"]),
        )
        receipt, body = await _fetch_one(
            client,
            request,
            context,
            alternative_id=str(spec["alternative_id"]),
            target_key=target_key,
            deadline=deadline,
        )
        observations.append(receipt)
        if on_receipt is not None:
            on_receipt(target_key, receipt)
        if receipt.get("safe_code") == "STAGE_DEADLINE_EXCEEDED":
            deadline_count += 1
            continue
        if receipt.get("access_denied"):
            break
        if body is None or receipt.get("status_code") != 200:
            continue
        if spec.get("parser") == "count":
            try:
                count = _socrata_count_value(body, alias="non_null_count")
            except TerminalRecoveryError as error:
                receipt.update({"parser_status": "invalid", "safe_code": str(error)})
                continue
            receipt.update(
                {
                    "parser_status": "success",
                    "parsed": {
                        "evidence_kind": "exact_field_non_null_count",
                        "field_key": target["source_field_key"],
                        "non_null_count": count,
                        "raw_values_retained": False,
                    },
                }
            )
            return {
                "dataset_id": target["dataset_id"],
                "source_field_key": target["source_field_key"],
                "source_identity": target["source_identity"],
                "exact_recovered": True,
                "recovery_status": "exact_field_count_recovered",
                "non_null_count": count,
                "non_null_values_observed": False,
                "non_null_presence_proven": count > 0,
                "observations": observations,
            }
        try:
            profile = _socrata_field_profile(body, str(target["source_field_key"]))
        except TerminalRecoveryError as error:
            receipt.update({"parser_status": "invalid", "safe_code": str(error)})
            continue
        receipt.update({"parser_status": "success", "parsed": profile})
        if profile["field_present_count"] > 0:
            return {
                "dataset_id": target["dataset_id"],
                "source_field_key": target["source_field_key"],
                "source_identity": target["source_identity"],
                "exact_recovered": True,
                "recovery_status": "exact_field_observed",
                "non_null_values_observed": profile["field_non_null_count"] > 0,
                "observations": observations,
            }
    status = (
        "access_denied"
        if any(item.get("access_denied") for item in observations)
        else "all_alternatives_deadline_exceeded"
        if deadline_count == len(observations)
        else "not_recovered"
    )
    return {
        "dataset_id": target["dataset_id"],
        "source_field_key": target["source_field_key"],
        "source_identity": target["source_identity"],
        "exact_recovered": False,
        "recovery_status": status,
        "observations": observations,
    }


def _siep_headers(*, structure: bool = False) -> dict[str, str]:
    if structure:
        return {"Accept": "application/vnd.sdmx.structure+xml;version=2.1, application/xml"}
    return {
        "Accept": (
            "application/vnd.sdmx.genericdata+xml;version=2.1, "
            "application/vnd.sdmx.data+csv;version=2.0.0, application/xml, text/csv"
        )
    }


def _siep_alternatives(flow: Mapping[str, Any]) -> list[dict[str, Any]]:
    reference = flow["dataflow_reference"]
    agency = reference["agency_id"]
    flow_id = reference["id"]
    version = reference["version"]
    key = flow["sdmx_key"]
    query = [tuple(pair) for pair in flow["query"]]
    return [
        {
            "alternative_id": "data_comma_exact_period_window",
            "kind": "sdmx_data_exact_selected_key",
            "url": f"{SIEP_BASE_URL}/rest/data/{agency},{flow_id},{version}/{key}",
            "query": query,
            "headers": _siep_headers(),
            "parser": "observations",
            "expected_key": key,
        },
        {
            "alternative_id": "data_comma_all_exact_period_window",
            "kind": "sdmx_data_all_key_period_window",
            "url": f"{SIEP_BASE_URL}/rest/data/{agency},{flow_id},{version}/all",
            "query": query,
            "headers": _siep_headers(),
            "parser": "observations",
        },
        {
            "alternative_id": "dataflow_metadata_references_all",
            "kind": "sdmx_dataflow_metadata",
            "url": f"{SIEP_BASE_URL}/rest/dataflow/{agency}/{flow_id}/{version}",
            "query": [("references", "all")],
            "headers": _siep_headers(structure=True),
            "parser": "structure",
        },
    ]


def _siep_series_keys(payload: bytes, flow: Mapping[str, Any]) -> list[dict[str, str]]:
    """Inspect public SDMX dimension codes, never persist observation values."""
    if len(payload) > MAX_RESPONSE_BYTES:
        raise TerminalRecoveryError("RESPONSE_TOO_LARGE")
    root = _validate_xml_envelope(payload, flow)
    keys = []
    for element in root.iter():
        if str(element.tag).rsplit("}", 1)[-1] == "SeriesKey":
            key = _generic_value_map(element)
            if set(key) != set(flow["dimension_field_keys"]):
                raise TerminalRecoveryError("SIEP_SERIES_DIMENSION_SET_MISMATCH")
            if any(
                not isinstance(v, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", v)
                for v in key.values()
            ):
                raise TerminalRecoveryError("SIEP_SERIES_CODE_INVALID")
            keys.append(key)
    return keys


def _siep_refined_spec(
    payload: bytes, flow: Mapping[str, Any], dictionaries: Mapping
) -> dict | None:
    """Choose an observed series in the SAME flow, frequency and measure.

    SDMX lastNObservations limits each series, not the entire response. The
    initial dictionary-selected geography/strata can have no observations.
    Refine the bounded discovery response to one actual dictionary-valid key.
    This is a different slice, explicitly receipted, not the original key recovered.
    """
    original = dict(zip(flow["dimension_field_keys"], flow["sdmx_key"].split("."), strict=True))
    refs = {f["source_field_id"]: f.get("source_codelist_ref") for f in flow["field_candidates"]}
    for values in _siep_series_keys(payload, flow):
        if any(values.get(k) != original.get(k) for k in ("FREQ", "MEASURE")):
            continue
        if not all(
            values[k] in dictionaries.get(refs.get(k), {}).get("code_ids", ()) for k in values
        ):
            continue
        key = ".".join(values[k] for k in flow["dimension_field_keys"])
        spec = _siep_alternatives(flow)[0]
        spec.update(
            alternative_id="data_observed_series_exact_period_window",
            kind="sdmx_observed_dictionary_key_same_flow_not_original_slice",
            url=spec["url"].rsplit("/", 1)[0] + "/" + key,
            expected_key=key,
        )
        return spec
    return None


def _siep_verify_requested_slice(payload: bytes, flow: Mapping[str, Any], key: str) -> bool:
    keys = _siep_series_keys(payload, flow)
    if not keys or any(
        ".".join(values[k] for k in flow["dimension_field_keys"]) != key for values in keys
    ):
        return False
    root = _validate_xml_envelope(payload, flow)
    query = dict(flow["query"])
    periods = [
        element.attrib.get("value", "")
        for element in root.iter()
        if str(element.tag).rsplit("}", 1)[-1] == "ObsDimension"
    ]
    return bool(periods) and all(
        re.fullmatch(r"[0-9]{4}", value) and query["startPeriod"] <= value <= query["endPeriod"]
        for value in periods
    )


def _reference_identity(reference: Any) -> tuple[object, object, object]:
    return (
        getattr(reference, "agency_id", None),
        getattr(reference, "id", None),
        getattr(reference, "version", None),
    )


def _structure_summary(payload: bytes, flow: Mapping[str, Any]) -> dict[str, Any]:
    inspection = inspect_sdmx_structure(
        payload,
        limits=SdmxStructureLimits(max_bytes=MAX_RESPONSE_BYTES),
    )
    target_reference = flow["dataflow_reference"]
    expected_dataflow = (
        target_reference["agency_id"],
        target_reference["id"],
        target_reference["version"],
    )
    expected_dsd = tuple(str(flow["dsd_ref"]).split(":", 2))
    matching_dataflows = [
        _reference_identity(item.reference)
        for item in inspection.dataflows
        if _reference_identity(item.reference) == expected_dataflow
    ]
    matching_mappings = []
    for item in inspection.mappings:
        if _reference_identity(item.dataflow.reference) == expected_dataflow:
            matching_mappings.append(
                {
                    "dataflow_reference": _reference_identity(item.dataflow.reference),
                    "dsd_reference": _reference_identity(item.data_structure.reference),
                    "field_count": len(item.fields),
                }
            )
    return {
        "version": inspection.version,
        "dataflow_count": len(inspection.dataflows),
        "data_structure_count": len(inspection.data_structures),
        "codelist_count": len(inspection.codelists),
        "mapping_count": len(inspection.mappings),
        "node_count": inspection.node_count,
        "max_depth_observed": inspection.max_depth_observed,
        "code_count": inspection.code_count,
        "expected_dataflow": expected_dataflow,
        "expected_dsd": expected_dsd,
        "matching_dataflows": matching_dataflows,
        "matching_mappings": matching_mappings,
        "metadata_identity_verified": bool(matching_dataflows and matching_mappings),
    }


def _siep_profile_summary(profile: Mapping[str, Any]) -> dict[str, Any]:
    fields = []
    for field in profile.get("field_profiles", []):
        if not isinstance(field, Mapping):
            continue
        fields.append(
            {
                key: field.get(key)
                for key in (
                    "source_field_key",
                    "observed_count",
                    "non_null_count",
                    "null_count",
                    "observed_type_counts",
                    "dictionary_code_observed_count",
                    "dictionary_code_match_count",
                    "dictionary_code_unmatched_count",
                    "unresolved",
                    "codelist_ref",
                )
                if key in field
            }
        )
    return {
        "access_success": profile.get("access_success"),
        "bounded_access_status": profile.get("bounded_access_status"),
        "observation_presence": profile.get("observation_presence"),
        "rows_observed": profile.get("rows_observed"),
        "flow_id": profile.get("flow_id"),
        "source_dataset_id": profile.get("source_dataset_id"),
        "source_identity": profile.get("source_identity"),
        "dsd_ref": profile.get("dsd_ref"),
        "grain_observation": profile.get("grain_observation"),
        "field_profiles": fields,
        "raw_rows_retained": False,
        "raw_values_retained": False,
        "value_hashes_retained": False,
    }


async def _run_siep_target(
    client: Any,
    context: RunContext,
    target: Mapping[str, Any],
    dictionaries: Mapping[str, Mapping[str, Any]],
    *,
    deadline: float | None = None,
    on_receipt: Callable[[str, dict[str, Any]], None] | None = None,
) -> dict[str, Any]:
    observations: list[dict[str, Any]] = []
    deadline_count = 0
    target_key = f"siep:{target['source_dataset_id']}"
    alternatives = _siep_alternatives(target)
    for spec in alternatives:
        alternative_id = str(spec["alternative_id"])
        request = _request(
            source_system_id=SIEP_SOURCE_SYSTEM_ID,
            asset_id=f"terminal-recovery:{target_key}:{alternative_id}",
            url=str(spec["url"]),
            query=spec["query"],
            headers=spec["headers"],
            host_policy_id=SIEP_POLICY_ID,
            expected_content_types=(
                "application/vnd.sdmx.structure+xml",
                "application/vnd.sdmx.genericdata+xml",
                "application/vnd.sdmx.data+csv",
                "application/xml",
                "text/csv",
            ),
            alternative_id=alternative_id,
        )
        receipt, body = await _fetch_one(
            client,
            request,
            context,
            alternative_id=alternative_id,
            target_key=target_key,
            deadline=deadline,
        )
        observations.append(receipt)
        if on_receipt is not None:
            on_receipt(target_key, receipt)
        if receipt.get("safe_code") == "STAGE_DEADLINE_EXCEEDED":
            deadline_count += 1
            continue
        if receipt.get("access_denied"):
            break
        if body is None or receipt.get("status_code") != 200:
            continue
        if spec["parser"] == "structure":
            try:
                summary = _structure_summary(body, target)
            except Exception as error:
                code, _details = _safe_error(error)
                receipt.update({"parser_status": "invalid", "safe_code": code})
                continue
            receipt.update({"parser_status": "success", "parsed": summary})
            continue
        try:
            profile = parse_observation_body(
                body,
                target,
                dictionaries,
                content_type=receipt.get("detected_content_type"),
            )
        except Exception as error:
            code, _details = _safe_error(error)
            receipt.update({"parser_status": "invalid", "safe_code": code})
            continue
        profile_summary = _siep_profile_summary(profile)
        if alternative_id == "data_comma_all_exact_period_window":
            try:
                refined = _siep_refined_spec(body, target, dictionaries)
                if refined is not None:
                    alternatives[2] = refined
                    receipt["refined_request_derived_from_body_sha256"] = receipt[
                        "response_body_sha256"
                    ]
            except (ValueError, KeyError):
                receipt["refinement_status"] = "no_verified_dictionary_key"
        expected_key = spec.get("expected_key")
        requested_slice = False
        if expected_key:
            try:
                requested_slice = _siep_verify_requested_slice(body, target, expected_key)
            except ValueError:
                requested_slice = False
        exact_identity = (
            profile_summary.get("source_dataset_id") == target["source_dataset_id"]
            and profile_summary.get("source_identity") == target["source_identity"]
            and profile_summary.get("flow_id") == target["flow_id"]
            and profile_summary.get("dsd_ref") == target["dsd_ref"]
        )
        receipt.update(
            {
                "parser_status": "success",
                "parsed": profile_summary,
                "exact_identity_verified": exact_identity,
                "requested_slice_verified": requested_slice,
                "original_requested_key_recovered": requested_slice
                and expected_key == target["sdmx_key"],
            }
        )
        if exact_identity and requested_slice and profile_summary.get("access_success") is True:
            return {
                "source_dataset_id": target["source_dataset_id"],
                "source_identity": target["source_identity"],
                "exact_flow_recovered": True,
                "recovery_status": "exact_siep_flow_recovered",
                "alternate_workflow_observed": False,
                "original_requested_key_recovered": expected_key == target["sdmx_key"],
                "bounded_query_scope": spec["kind"],
                "observations": observations,
            }
        if profile_summary.get("access_success") is True and not exact_identity:
            return {
                "source_dataset_id": target["source_dataset_id"],
                "source_identity": target["source_identity"],
                "exact_flow_recovered": False,
                "recovery_status": "alternate_flow_only",
                "alternate_workflow_observed": True,
                "observations": observations,
            }

    access_denied = any(item.get("access_denied") for item in observations)
    return {
        "source_dataset_id": target["source_dataset_id"],
        "source_identity": target["source_identity"],
        "exact_flow_recovered": False,
        "recovery_status": (
            "access_denied"
            if access_denied
            else "all_alternatives_deadline_exceeded"
            if deadline_count == len(observations)
            else "not_recovered"
        ),
        "alternate_workflow_observed": False,
        "observations": observations,
    }


def _proposed_recovery(run: Mapping[str, Any]) -> dict[str, Any]:
    total = run.get("socrata_total_counts", [])
    field = run.get("socrata_field")
    siep = run.get("siep", [])
    field_proposal = (
        {
            "dataset_id": field["dataset_id"],
            "source_field_key": field["source_field_key"],
            "exact_recovered": field["exact_recovered"],
            "next_action": (
                "bind_aggregate_field_evidence_without_values"
                if field["exact_recovered"]
                else "retain_absent_in_bounded_sample_without_global_empty_claim"
            ),
        }
        if isinstance(field, Mapping)
        else {
            "status": "not_attempted",
            "exact_recovered": None,
            "next_action": "await_assigned_field_stage",
        }
    )
    return {
        "socrata_total_counts": [
            {
                "dataset_id": item["dataset_id"],
                "exact_recovered": item["exact_recovered"],
                "recovered_count": item.get("recovered_count"),
                "next_action": (
                    "bind_fresh_source_native_count"
                    if item["exact_recovered"]
                    else "retain_original_count_failure_and_review_endpoint"
                ),
            }
            for item in total
        ],
        "socrata_field": field_proposal,
        "siep": [
            {
                "source_dataset_id": item["source_dataset_id"],
                "exact_flow_recovered": item["exact_flow_recovered"],
                "alternate_workflow_observed": item["alternate_workflow_observed"],
                "next_action": (
                    "bind_exact_aggregate_profile"
                    if item["exact_flow_recovered"]
                    else "retain_404_or_access_failure_and_review_current_siep_flow"
                ),
            }
            for item in siep
        ],
        "false_counts_or_empty_claims": False,
        "alternate_siep_workflow_is_exact_recovery": False,
        "unattempted_target_keys": list(run.get("unattempted_target_keys", [])),
    }


def _component_counts(evidence: Mapping[str, Any]) -> dict[str, int]:
    assignment = evidence.get("assignment")
    runs = evidence.get("runs")
    latest = runs[-1] if isinstance(runs, list) and runs else {}
    if not isinstance(assignment, Mapping):
        assignment = {}
    if not isinstance(latest, Mapping):
        latest = {}
    total_results = latest.get("socrata_total_counts", [])
    siep_results = latest.get("siep", [])
    in_progress = latest.get("in_progress_receipts", {})
    receipt_count = 0
    if isinstance(total_results, list):
        receipt_count += sum(
            len(item.get("observations", []))
            for item in total_results
            if isinstance(item, Mapping) and isinstance(item.get("observations"), list)
        )
    field = latest.get("socrata_field")
    if isinstance(field, Mapping) and isinstance(field.get("observations"), list):
        receipt_count += len(field["observations"])
    if isinstance(siep_results, list):
        receipt_count += sum(
            len(item.get("observations", []))
            for item in siep_results
            if isinstance(item, Mapping) and isinstance(item.get("observations"), list)
        )
    if isinstance(in_progress, Mapping):
        receipt_count += sum(
            len(value) for value in in_progress.values() if isinstance(value, list)
        )
    target_set = assignment.get("target_set", {})
    return {
        "runs": len(runs) if isinstance(runs, list) else 0,
        "assigned_socrata_total_targets": len(
            target_set.get("socrata_total", []) if isinstance(target_set, Mapping) else []
        ),
        "assigned_socrata_field_targets": 1,
        "assigned_siep_targets": len(
            target_set.get("siep", []) if isinstance(target_set, Mapping) else []
        ),
        "completed_target_count": len(latest.get("completed_target_keys", [])),
        "receipt_count_latest_run": receipt_count,
        "exact_total_counts_recovered": sum(
            item.get("exact_recovered") is True for item in total_results
        ),
        "field_non_null_counts_recovered": int(
            isinstance(field, Mapping) and type(field.get("non_null_count")) is int
        ),
        "siep_identity_verified_data_observed": sum(
            any(
                observation.get("parser_status") == "success"
                and observation.get("exact_identity_verified") is True
                and observation.get("parsed", {}).get("rows_observed", 0) > 0
                for observation in item.get("observations", [])
            )
            for item in siep_results
        ),
        "siep_exact_bounded_queries_recovered": sum(
            item.get("exact_flow_recovered") is True for item in siep_results
        ),
    }


def _write_component_manifest(
    *,
    root: Path,
    output_dir: Path,
    assignment_path: Path,
    evidence_path: Path,
    evidence: Mapping[str, Any],
    latest_run_id: str,
    verification_root: Path | None = None,
) -> dict[str, Any]:
    """Write the generic component manifest consumed by the root verifier."""

    verification = verify_evidence(evidence, root=verification_root, require_runs=True)
    latest = evidence.get("runs", [])[-1] if evidence.get("runs") else {}
    stage_status = latest.get("stage_status") if isinstance(latest, Mapping) else "unknown"
    manifest = {
        "version": f"source-foundation-terminal-recovery/{VERSION}",
        "schema_version": SCHEMA_VERSION,
        "component": "source-foundation-terminal-recovery",
        "status": stage_status,
        "latest_run_id": latest_run_id,
        "artifacts": {
            "assignment.json": {
                "sha256": _file_sha256(assignment_path),
                "kind": "derived_assignment",
            },
            "recovery-evidence.json": {
                "sha256": _file_sha256(evidence_path),
                "kind": "bounded_live_evidence",
            },
        },
        "counts": _component_counts(evidence),
        "raw_rows_retained": False,
        "raw_values_retained": False,
        "raw_pii_retained": False,
        "value_hashes_retained": False,
        "semantic_auto_promoted": False,
        "semantic_approval_status": "not_approved",
        "evidence_verification": verification,
        "root_relative_output": _relative(root, output_dir),
    }
    _atomic_write_json(output_dir / "manifest.json", manifest)
    return verification


async def run_live(
    root: Path,
    output_dir: Path,
    *,
    run_id: str | None = None,
    client: Any | None = None,
) -> dict[str, Any]:
    """Run only the assigned terminal targets and append a new evidence run."""

    root = root.resolve()
    output_dir = output_dir.resolve()
    output_dir.mkdir(parents=True, exist_ok=True)
    assignment = build_assignment(root)
    assignment_path = output_dir / "assignment.json"
    if assignment_path.exists():
        prior_assignment = _read_json(assignment_path)
        if prior_assignment.get("target_set_sha256") != assignment["target_set_sha256"]:
            raise TerminalRecoveryError("TERMINAL_ASSIGNMENT_TARGET_SET_CHANGED")
    else:
        _atomic_write_json(assignment_path, assignment)

    active_run_id = run_id or f"terminal-recovery-{datetime.now(UTC).strftime('%Y%m%dT%H%M%SZ')}"
    if not SAFE_RUN_ID_RE.fullmatch(active_run_id):
        raise TerminalRecoveryError("RUN_ID_INVALID")
    evidence_path = output_dir / "recovery-evidence.json"
    if evidence_path.exists():
        evidence = _read_json(evidence_path)
        if (
            evidence.get("assignment", {}).get("target_set_sha256")
            != assignment["target_set_sha256"]
        ):
            raise TerminalRecoveryError("TERMINAL_EVIDENCE_TARGET_SET_CHANGED")
        old_runs = evidence.get("runs")
        if not isinstance(old_runs, list):
            raise TerminalRecoveryError("TERMINAL_EVIDENCE_RUNS_INVALID")
        if any(
            isinstance(item, Mapping) and item.get("run_id") == active_run_id for item in old_runs
        ):
            raise TerminalRecoveryError("TERMINAL_RUN_ID_ALREADY_PRESENT")
        if not verify_evidence(evidence, root=root, require_runs=True)["valid"]:
            raise TerminalRecoveryError("TERMINAL_PRIOR_EVIDENCE_INVALID")
    else:
        evidence = {
            "schema_version": SCHEMA_VERSION,
            "contract_version": f"source-foundation-terminal-recovery/{VERSION}",
            "assignment": assignment,
            "runs": [],
        }
        old_runs = evidence["runs"]

    assigned_target_keys = [
        *(f"socrata-total:{item['dataset_id']}" for item in assignment["socrata_total_targets"]),
        (
            "socrata-field:"
            f"{assignment['socrata_field_target']['dataset_id']}"
            f":{assignment['socrata_field_target']['source_field_key']}"
        ),
        *(f"siep:{item['source_dataset_id']}" for item in assignment["siep_targets"]),
    ]
    started_at = _now()
    run: dict[str, Any] = {
        "run_id": active_run_id,
        "started_at": started_at,
        "deadline_scope": "per_alternative",
        "alternative_deadline_seconds": STAGE_DEADLINE_SECONDS,
        "stage_deadline_seconds": STAGE_DEADLINE_SECONDS,
        "stage_status": "running",
        "assigned_target_keys": assigned_target_keys,
        "completed_target_keys": [],
        "unattempted_target_keys": list(assigned_target_keys),
        "in_progress_receipts": {},
        "socrata_total_counts": [],
        "socrata_field": None,
        "siep": [],
    }
    run["proposed_recovery"] = _proposed_recovery(run)
    old_runs.append(run)
    evidence["updated_at"] = _now()
    _atomic_write_json(evidence_path, evidence)

    def flush(*, verification_root: Path | None = None) -> dict[str, Any]:
        run["proposed_recovery"] = _proposed_recovery(run)
        evidence["updated_at"] = _now()
        _atomic_write_json(evidence_path, evidence)
        return _write_component_manifest(
            root=root,
            output_dir=output_dir,
            assignment_path=assignment_path,
            evidence_path=evidence_path,
            evidence=evidence,
            latest_run_id=active_run_id,
            verification_root=verification_root,
        )

    flush()

    def retain_receipt(target_key: str, receipt: dict[str, Any]) -> None:
        in_progress = run["in_progress_receipts"]
        in_progress.setdefault(target_key, []).append(dict(receipt))
        flush()

    def complete_target(target_key: str, result: dict[str, Any], field: bool = False) -> None:
        if field:
            run["socrata_field"] = result
        elif target_key.startswith("socrata-total:"):
            run["socrata_total_counts"].append(result)
        else:
            run["siep"].append(result)
        run["completed_target_keys"].append(target_key)
        run["unattempted_target_keys"] = [
            item for item in assigned_target_keys if item not in run["completed_target_keys"]
        ]
        run["in_progress_receipts"].pop(target_key, None)
        flush()

    context = RunContext(
        trace_id=f"source-foundation-terminal-recovery:{active_run_id}",
        pipeline_run_id=active_run_id,
        package_id=f"source-foundation-terminal-recovery/{VERSION}",
        idempotency_key=active_run_id,
        requested_by="source_foundation_terminal_recovery",
    )
    scratch = output_dir / f".scratch-{active_run_id}"
    owns_client = client is None
    if client is None:
        registry = HostPolicyRegistry([socrata_terminal_policy(), siep_terminal_policy()])
        client = ManagedHttpClient(registry, scratch, clock=_Clock())
    try:
        dictionaries = load_official_codelist_cache(
            root / "releases/native_stack_r1/data/source-foundation/siep-mapping/"
            "official-codelist-metadata-cache.json"
        )["codelists"]
        for target in assignment["socrata_total_targets"]:
            target_key = f"socrata-total:{target['dataset_id']}"
            retained = next(
                (
                    (prior["run_id"], item)
                    for prior in reversed(old_runs[:-1])
                    for item in prior.get("socrata_total_counts", [])
                    if item.get("dataset_id") == target["dataset_id"]
                    and item.get("exact_recovered") is True
                ),
                None,
            )
            if retained:
                result = copy.deepcopy(retained[1])
                result["reused_from_run_id"] = retained[0]
                result["fresh_request_this_run"] = False
            else:
                result = await _run_socrata_count(
                    client,
                    context,
                    target,
                    on_receipt=retain_receipt,
                )
            complete_target(target_key, result)
        field_target = assignment["socrata_field_target"]
        field_key = f"socrata-field:{field_target['dataset_id']}:{field_target['source_field_key']}"
        prior_field = next(
            (
                (prior["run_id"], prior["socrata_field"])
                for prior in reversed(old_runs[:-1])
                if isinstance(prior.get("socrata_field"), Mapping)
                and prior["socrata_field"].get("exact_recovered") is True
                and prior["socrata_field"].get("recovery_status") == "exact_field_observed"
            ),
            None,
        )
        if prior_field:
            field_result = copy.deepcopy(prior_field[1])
            field_result["reused_from_run_id"] = prior_field[0]
            field_result["fresh_request_this_run"] = False
        else:
            field_result = await _run_socrata_field(
                client,
                context,
                field_target,
                on_receipt=retain_receipt,
            )
        if "non_null_count" not in field_result:
            previous_count = next(
                (
                    (prior["run_id"], prior["socrata_field"]["non_null_count"])
                    for prior in reversed(old_runs[:-1])
                    if isinstance(prior.get("socrata_field"), Mapping)
                    and type(prior["socrata_field"].get("non_null_count")) is int
                ),
                None,
            )
            if previous_count:
                field_result["non_null_count"] = previous_count[1]
                field_result["non_null_count_evidence_from_run_id"] = previous_count[0]
        complete_target(field_key, field_result, field=True)
        for target in assignment["siep_targets"]:
            target_key = f"siep:{target['source_dataset_id']}"
            result = await _run_siep_target(
                client,
                context,
                target,
                dictionaries,
                on_receipt=retain_receipt,
            )
            complete_target(target_key, result)
        run["stage_status"] = "complete"
        run["finished_at"] = _now()
        verification = flush(verification_root=root)
    except asyncio.CancelledError:
        run["stage_status"] = "cancelled"
        run["finished_at"] = _now()
        flush()
        raise
    except Exception as error:
        run["stage_status"] = "error"
        run["finished_at"] = _now()
        run["error_code"] = type(error).__name__
        flush()
        raise
    finally:
        if owns_client:
            await client.close()
        try:
            if scratch.is_dir() and not any(scratch.iterdir()):
                scratch.rmdir()
        except OSError:
            pass
    return {
        "evidence_path": str(evidence_path),
        "manifest_path": str(output_dir / "manifest.json"),
        "latest_run_id": active_run_id,
        "verification": verification,
        "run": run,
    }


def _walk_forbidden(value: object, path: str = "$", errors: list[str] | None = None) -> list[str]:
    found = errors if errors is not None else []
    if isinstance(value, Mapping):
        for key, child in value.items():
            key_text = str(key)
            if key_text in _FORBIDDEN_RAW_KEYS and child not in (None, [], {}, False):
                found.append(f"{path}.{key_text}")
            if key_text.endswith("_retained") and child is True:
                found.append(f"{path}.{key_text}")
            _walk_forbidden(child, f"{path}.{key_text}", found)
    elif isinstance(value, list):
        for index, child in enumerate(value):
            _walk_forbidden(child, f"{path}[{index}]", found)
    return found


def _verify_observations(observations: object, target_key: str) -> list[str]:
    errors: list[str] = []
    if not isinstance(observations, list):
        return [f"{target_key}:observations_not_list"]
    if len(observations) > MAX_ALTERNATIVES:
        errors.append(f"{target_key}:too_many_alternatives")
    ids: set[str] = set()
    for item in observations:
        if not isinstance(item, Mapping):
            errors.append(f"{target_key}:observation_not_object")
            continue
        alternative_id = item.get("alternative_id")
        if not isinstance(alternative_id, str) or alternative_id in ids:
            errors.append(f"{target_key}:alternative_id_duplicate_or_missing")
        elif alternative_id:
            ids.add(alternative_id)
        if not isinstance(item.get("observed_at"), str):
            errors.append(f"{target_key}:observed_at_missing")
        if not isinstance(item.get("request_sha256"), str) or not HASH_RE.fullmatch(
            str(item.get("request_sha256"))
        ):
            errors.append(f"{target_key}:request_hash_invalid")
        if not isinstance(item.get("query"), list):
            errors.append(f"{target_key}:query_missing")
        response_hashes = item.get("response_hashes")
        if not isinstance(response_hashes, Mapping):
            errors.append(f"{target_key}:response_hashes_missing")
        else:
            body_hash = response_hashes.get("body_sha256")
            if body_hash is not None and (
                not isinstance(body_hash, str) or not HASH_RE.fullmatch(body_hash)
            ):
                errors.append(f"{target_key}:response_hash_invalid")
        if item.get("parser_status") == "success" and item.get("status_code") != 200:
            errors.append(f"{target_key}:parser_success_without_200")
    return errors


def verify_evidence(
    evidence: Mapping[str, Any],
    *,
    root: Path | None = None,
    require_runs: bool = True,
) -> dict[str, Any]:
    """Offline, fail-closed verifier for assignment and live receipts."""

    errors = _walk_forbidden(evidence)
    if evidence.get("schema_version") != SCHEMA_VERSION:
        errors.append("schema_version_invalid")
    assignment = evidence.get("assignment")
    if not isinstance(assignment, Mapping):
        errors.append("assignment_missing")
        assignment = {}
    if root is not None and assignment:
        try:
            current = build_assignment(root)
            if current.get("target_set_sha256") != assignment.get("target_set_sha256"):
                errors.append("target_set_does_not_match_current_final_artifacts")
        except Exception as error:
            errors.append(f"current_assignment_invalid:{type(error).__name__}")
    total_targets = assignment.get("socrata_total_targets", [])
    if not isinstance(total_targets, list) or len(total_targets) != SOCRATA_TOTAL_TARGET_COUNT:
        errors.append("socrata_total_target_count_invalid")
        total_targets = []
    if not isinstance(assignment.get("socrata_field_target"), Mapping):
        errors.append("socrata_field_target_missing")
    siep_targets = assignment.get("siep_targets", [])
    if not isinstance(siep_targets, list) or {
        item.get("source_dataset_id") for item in siep_targets if isinstance(item, Mapping)
    } != set(SIEP_TARGET_DATASETS):
        errors.append("siep_target_set_invalid")
        siep_targets = []
    runs = evidence.get("runs")
    if not isinstance(runs, list) or (require_runs and not runs):
        errors.append("runs_missing")
        runs = []

    latest_summary: dict[str, Any] = {
        "socrata_total_exact_recovered": 0,
        "socrata_field_exact_recovered": False,
        "siep_exact_flows_recovered": 0,
        "siep_alternate_workflows_observed": 0,
        "remaining_failures": [],
        "stage_status": None,
    }
    for run_index, run in enumerate(runs):
        if not isinstance(run, Mapping):
            errors.append("run_not_object")
            continue
        is_latest = run_index == len(runs) - 1
        assigned_keys = run.get("assigned_target_keys")
        assigned_set: set[str] | None = None
        completed_set: set[str] = set()
        unattempted_set: set[str] = set()
        if assigned_keys is not None:
            if not isinstance(assigned_keys, list) or any(
                not isinstance(item, str) or not item for item in assigned_keys
            ):
                errors.append("run_assigned_target_keys_invalid")
            else:
                assigned_set = set(assigned_keys)
                if len(assigned_set) != len(assigned_keys):
                    errors.append("run_assigned_target_keys_duplicate")
            completed_keys = run.get("completed_target_keys")
            unattempted_keys = run.get("unattempted_target_keys")
            if not isinstance(completed_keys, list) or any(
                not isinstance(item, str) for item in completed_keys
            ):
                errors.append("run_completed_target_keys_invalid")
            else:
                completed_set = set(completed_keys)
            if not isinstance(unattempted_keys, list) or any(
                not isinstance(item, str) for item in unattempted_keys
            ):
                errors.append("run_unattempted_target_keys_invalid")
            else:
                unattempted_set = set(unattempted_keys)
            if assigned_set is not None:
                if completed_set & unattempted_set:
                    errors.append("run_completed_and_unattempted_overlap")
                if completed_set | unattempted_set != assigned_set:
                    errors.append("run_target_partition_invalid")
                if len(completed_set) != len(completed_keys or []):
                    errors.append("run_completed_target_keys_duplicate")
                if len(unattempted_set) != len(unattempted_keys or []):
                    errors.append("run_unattempted_target_keys_duplicate")
        if is_latest:
            latest_summary["stage_status"] = run.get("stage_status")
        total_results = run.get("socrata_total_counts")
        if not isinstance(total_results, list):
            errors.append("run_socrata_total_results_invalid")
            total_results = []
        for item in total_results:
            if not isinstance(item, Mapping):
                errors.append("socrata_total_result_not_object")
                continue
            key = f"socrata-total:{item.get('dataset_id')}"
            if assigned_set is not None and key not in completed_set:
                errors.append(f"{key}:result_not_marked_completed")
            errors.extend(_verify_observations(item.get("observations"), key))
            recovered = item.get("exact_recovered") is True
            count = item.get("recovered_count")
            if recovered and (not isinstance(count, int) or isinstance(count, bool) or count < 0):
                errors.append(f"{key}:recovered_count_invalid")
            if (
                not recovered
                and "recovered_count" in item
                and item.get("recovered_count") is not None
            ):
                errors.append(f"{key}:false_count_present")
            if is_latest:
                if recovered:
                    latest_summary["socrata_total_exact_recovered"] += 1
                else:
                    latest_summary["remaining_failures"].append(key)
        field = run.get("socrata_field")
        if field is None and assigned_set is not None:
            assignment_field = assignment.get("socrata_field_target")
            if not isinstance(assignment_field, Mapping):
                assignment_field = {}
            field_key = (
                f"socrata-field:{assignment_field.get('dataset_id')}"
                f":{assignment_field.get('source_field_key')}"
            )
            if field_key in completed_set:
                errors.append("run_socrata_field_missing_for_completed_target")
        elif not isinstance(field, Mapping):
            errors.append("run_socrata_field_invalid")
        else:
            key = f"socrata-field:{field.get('dataset_id')}:{field.get('source_field_key')}"
            if assigned_set is not None and key not in completed_set:
                errors.append(f"{key}:result_not_marked_completed")
            errors.extend(_verify_observations(field.get("observations"), key))
            if is_latest:
                if field.get("exact_recovered") is True:
                    latest_summary["socrata_field_exact_recovered"] = True
                else:
                    latest_summary["remaining_failures"].append(key)
            if "non_null_count" in field and (
                not isinstance(field["non_null_count"], int)
                or isinstance(field["non_null_count"], bool)
                or field["non_null_count"] < 0
            ):
                errors.append(f"{key}:non_null_count_invalid")
        siep_results = run.get("siep")
        if not isinstance(siep_results, list):
            errors.append("run_siep_results_invalid")
            siep_results = []
        for item in siep_results:
            if not isinstance(item, Mapping):
                errors.append("siep_result_not_object")
                continue
            key = f"siep:{item.get('source_dataset_id')}"
            if assigned_set is not None and key not in completed_set:
                errors.append(f"{key}:result_not_marked_completed")
            errors.extend(_verify_observations(item.get("observations"), key))
            if item.get("exact_flow_recovered") is True:
                exact_observation = any(
                    isinstance(observation, Mapping)
                    and observation.get("parser_status") == "success"
                    and observation.get("exact_identity_verified") is True
                    for observation in item.get("observations", [])
                )
                if not exact_observation:
                    errors.append(f"{key}:exact_result_without_identity_receipt")
                if is_latest:
                    latest_summary["siep_exact_flows_recovered"] += 1
            elif is_latest:
                latest_summary["remaining_failures"].append(key)
            if item.get("alternate_workflow_observed") is True:
                if is_latest:
                    latest_summary["siep_alternate_workflows_observed"] += 1
                if item.get("exact_flow_recovered") is True:
                    errors.append(f"{key}:alternate_marked_exact")
        in_progress = run.get("in_progress_receipts")
        if in_progress is not None:
            if not isinstance(in_progress, Mapping):
                errors.append("run_in_progress_receipts_invalid")
            else:
                for target_key, observations in in_progress.items():
                    if not isinstance(target_key, str) or not target_key:
                        errors.append("run_in_progress_target_key_invalid")
                        continue
                    if assigned_set is not None and target_key not in assigned_set:
                        errors.append(f"{target_key}:in_progress_target_unassigned")
                    if target_key in completed_set:
                        errors.append(f"{target_key}:in_progress_target_completed")
                    errors.extend(_verify_observations(observations, target_key))

    try:
        terminal_field_profiles(evidence)
    except (ValueError, KeyError, TypeError, AttributeError):
        errors.append("socrata_field_profile_receipt_invalid")
    latest_summary["run_count"] = len(runs)
    latest_summary["exact_recovery_complete"] = (
        latest_summary["stage_status"] == "complete"
        and latest_summary["socrata_total_exact_recovered"] == SOCRATA_TOTAL_TARGET_COUNT
        and latest_summary["socrata_field_exact_recovered"] is True
        and latest_summary["siep_exact_flows_recovered"] == len(SIEP_TARGET_DATASETS)
    )
    latest_summary["valid"] = not errors
    if errors:
        latest_summary["errors"] = sorted(set(errors))
    return latest_summary


def _load_evidence(path: Path) -> dict[str, Any]:
    return _read_json(path)


def _print_json(value: Mapping[str, Any]) -> None:
    print(json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2))


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path.cwd())
    parser.add_argument(
        "--output-dir",
        "--output",
        dest="output_dir",
        type=Path,
        default=None,
        help="Owned terminal-recovery output directory.",
    )
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--prepare", action="store_true", help="Derive and write assignment.json.")
    mode.add_argument("--live", action="store_true", help="Run only assigned live targets.")
    mode.add_argument("--offline", action="store_true", help="Verify retained evidence only.")
    mode.add_argument(
        "--finalize-only",
        action="store_true",
        help="Verify retained receipts and rebuild their derived manifest without network.",
    )
    parser.add_argument("--run-id", default=None)
    args = parser.parse_args(argv)
    root = args.root.resolve()
    output_dir = (
        args.output_dir
        or root / "releases/native_stack_r1/data/source-foundation/terminal-recovery"
    ).resolve()
    try:
        if args.prepare:
            assignment = build_assignment(root)
            output_dir.mkdir(parents=True, exist_ok=True)
            path = output_dir / "assignment.json"
            _atomic_write_json(path, assignment)
            _print_json(
                {
                    "valid": True,
                    "mode": "prepare",
                    "assignment_path": str(path),
                    "target_set_sha256": assignment["target_set_sha256"],
                    "socrata_total_targets": assignment["target_set"]["socrata_total"],
                    "socrata_field_target": assignment["target_set"]["socrata_field"],
                    "siep_targets": [
                        item["source_dataset_id"] for item in assignment["siep_targets"]
                    ],
                }
            )
            return 0
        if args.live:
            result = asyncio.run(run_live(root, output_dir, run_id=args.run_id))
            _print_json(
                {
                    "valid": result["verification"]["valid"],
                    "mode": "live",
                    "evidence_path": result["evidence_path"],
                    "manifest_path": result["manifest_path"],
                    "latest_run_id": result["latest_run_id"],
                    "verification": result["verification"],
                }
            )
            return 0 if result["verification"]["valid"] else 2
        evidence_path = output_dir / "recovery-evidence.json"
        evidence = _load_evidence(evidence_path)
        verification = verify_evidence(evidence, root=root, require_runs=True)
        if args.finalize_only and verification["valid"]:
            _write_component_manifest(
                root=root,
                output_dir=output_dir,
                assignment_path=output_dir / "assignment.json",
                evidence_path=evidence_path,
                evidence=evidence,
                latest_run_id=evidence["runs"][-1]["run_id"],
                verification_root=root,
            )
        _print_json(
            {
                "valid": verification["valid"],
                "mode": "offline",
                "evidence_path": str(evidence_path),
                "verification": verification,
            }
        )
        return 0 if verification["valid"] else 2
    except (TerminalRecoveryError, OSError, ValueError) as error:
        _print_json(
            {
                "valid": False,
                "mode": "error",
                "error": type(error).__name__,
                "message": str(error),
            }
        )
        return 2


__all__ = [
    "MAX_ALTERNATIVES",
    "MAX_ATTEMPTS",
    "MAX_RESPONSE_BYTES",
    "SCHEMA_VERSION",
    "STAGE_DEADLINE_SECONDS",
    "build_assignment",
    "main",
    "run_live",
    "siep_terminal_policy",
    "socrata_terminal_policy",
    "verify_evidence",
]


if __name__ == "__main__":
    raise SystemExit(main())
