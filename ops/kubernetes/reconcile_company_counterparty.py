#!/usr/bin/env python3
"""Reconcile one completed home-K3s Company 360 Job into secret-free evidence."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_NAMESPACE = "cpdi"
DEFAULT_JOB = "company-counterparty-run"
RELEASE_PATTERN = re.compile(r"^sha-[0-9a-f]{40}$")
SAFE_ID_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,199}$")
HASH_PATTERN = re.compile(r"^[0-9a-f]{64}$")
FORBIDDEN_KEYS = {
    "access_token",
    "address",
    "api_token",
    "authorization",
    "bridge_rows",
    "company_name",
    "company_nit",
    "counterparty_name",
    "counterparty_nit",
    "credential",
    "credentials",
    "email",
    "entity_name",
    "identifier",
    "identifier_value",
    "identifiers",
    "literal_identifier",
    "names",
    "nit",
    "password",
    "person_name",
    "phone",
    "preferred_name",
    "raw_data",
    "raw_rows",
    "raw_values",
    "secret",
    "secrets",
}
COMMIT_KEYS = {
    "entity_current": "entity_commit",
    "entity_relationship": "relationship_commit",
    "quality_profiles": "quality_profile_commit",
    "company_entity_profiles": "company_entity_profile_commit",
    "company_entity_relationships": "company_entity_relationship_commit",
    "company_match_candidates": "entity_match_candidate_commit",
    "company_financial_observations": "financial_observation_commit",
    "company_procurement_observations": "procurement_observation_commit",
    "company_review_signals": "review_signal_commit",
    "company_composite_lineage": "composite_lineage_commit",
}
QUERY_IDS = (
    "company-counterparty-financials-v1",
    "company-counterparty-procurement-v1",
    "company-counterparty-profile-v1",
    "company-counterparty-relationships-v1",
    "company-counterparty-review-signals-v1",
)


class ReconciliationError(RuntimeError):
    pass


def _require(condition: bool, code: str) -> None:
    if not condition:
        raise ReconciliationError(code)


def _kubectl(namespace: str, *arguments: str, input_text: str | None = None) -> str:
    command = ["kubectl", "-n", namespace, *arguments]
    result = subprocess.run(  # noqa: S603 - fixed executable and argv-only invocation
        command,
        input=input_text,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    if result.returncode != 0:
        raise ReconciliationError("KUBECTL_RECONCILIATION_FAILED")
    return result.stdout


def _sha256(path: Path) -> str:
    _require(path.is_absolute() and path.is_file() and not path.is_symlink(), "INPUT_INVALID")
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _walk_forbidden_keys(value: object) -> None:
    if isinstance(value, dict):
        for key, child in value.items():
            _require(isinstance(key, str), "NON_STRING_EVIDENCE_KEY")
            normalized = key.casefold().replace("-", "_")
            _require(normalized not in FORBIDDEN_KEYS, "EVIDENCE_CONTAINS_SENSITIVE_FIELD")
            _walk_forbidden_keys(child)
    elif isinstance(value, list):
        for child in value:
            _walk_forbidden_keys(child)


def _job_receipt(namespace: str, job_name: str, release_id: str) -> dict[str, Any]:
    job = json.loads(_kubectl(namespace, "get", f"job/{job_name}", "-o", "json"))
    _require(job.get("status", {}).get("succeeded") == 1, "JOB_NOT_COMPLETE")
    _require(not job.get("status", {}).get("failed"), "JOB_FAILED")
    image = job["spec"]["template"]["spec"]["containers"][0]["image"]
    expected_image = f"ghcr.io/nicoceron/col-data-engine/dagster:{release_id}"
    _require(image == expected_image, "JOB_RELEASE_MISMATCH")

    pods = json.loads(
        _kubectl(namespace, "get", "pods", "-l", f"job-name={job_name}", "-o", "json")
    )
    items = pods.get("items")
    _require(isinstance(items, list) and len(items) == 1, "JOB_POD_NOT_UNIQUE")
    _require(items[0].get("spec", {}).get("nodeName") == "pegasus", "JOB_NODE_INVALID")

    raw_log = _kubectl(namespace, "logs", f"job/{job_name}")
    payloads: list[dict[str, Any]] = []
    for line in raw_log.splitlines():
        try:
            candidate = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(candidate, dict) and isinstance(candidate.get("company_counterparty"), dict):
            payloads.append(candidate["company_counterparty"])
    _require(len(payloads) == 1, "SAFE_JOB_RECEIPT_NOT_UNIQUE")
    receipt = payloads[0]
    _require(receipt.get("status") == "complete", "LANE_NOT_COMPLETE")
    _require("bridge_rows" in receipt, "SAFE_JOB_RECEIPT_INVALID")
    return receipt


QUERY_PROBE = r"""
import json
import sys

from cpdi_contracts import ReadContext
from cpdi_orchestration.runtime import load_configured_resources
from cpdi_query import (
    ApprovedQueryService,
    LakeQueryExecutor,
    QueryService,
    RecordingQueryAuditSink,
    SqlPolicy,
    production_approved_query_registry,
    production_curated_views,
    production_report_views,
)

entity_id, materialization_id = sys.argv[1:]
registry = production_approved_query_registry()
resources = load_configured_resources()
query = QueryService(
    policy=SqlPolicy(),
    executor=LakeQueryExecutor(resources.lake_reader_factory),
    approved_views=(*production_curated_views(), *production_report_views()),
    audit_sink=RecordingQueryAuditSink(),
    role_resolver=lambda _context: ("analyst",),
)
approved = ApprovedQueryService(registry.query_registry, query)
context = ReadContext(
    trace_id="company-counterparty-reconciliation",
    purpose_code="release",
    principal_id="analyst",
)
query_ids = (
    "company-counterparty-financials-v1",
    "company-counterparty-procurement-v1",
    "company-counterparty-profile-v1",
    "company-counterparty-relationships-v1",
    "company-counterparty-review-signals-v1",
)
results = {}
for query_id in query_ids:
    response = approved.execute_by_id(
        query_id,
        {"entity_id": entity_id, "materialization_id": materialization_id},
        context,
    )
    results[query_id] = {
        "query_hash": response.query_hash.hex_digest,
        "row_count": response.row_count,
        "column_count": len(response.columns),
        "evidence_count": len(response.evidence),
        "truncated": response.truncated,
    }
print(json.dumps(
    {"status": "pass", "contains_rows": False, "queries": results},
    sort_keys=True,
    separators=(",", ":"),
))
"""


def _query_verification(
    namespace: str,
    *,
    entity_id: str,
    materialization_id: str,
) -> dict[str, Any]:
    output = _kubectl(
        namespace,
        "exec",
        "deployment/dagster-code",
        "-c",
        "dagster-code",
        "--",
        "python",
        "-c",
        QUERY_PROBE,
        entity_id,
        materialization_id,
    )
    candidates = []
    for line in output.splitlines():
        try:
            value = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(value, dict) and value.get("status") == "pass":
            candidates.append(value)
    _require(len(candidates) == 1, "APPROVED_QUERY_EVIDENCE_NOT_UNIQUE")
    result = candidates[0]
    _require(set(result.get("queries", {})) == set(QUERY_IDS), "APPROVED_QUERY_SET_INVALID")
    return result


def _safe_source(source: dict[str, Any]) -> dict[str, Any]:
    fields = (
        "source_system_id",
        "dataset_id",
        "asset_id",
        "revision_id",
        "url",
        "retrieved_at",
        "source_updated_at",
        "freshness",
        "body_sha256",
        "row_hash",
        "manifest_hash",
        "raw_commit_id",
        "row_count",
        "byte_count",
        "page_count",
        "coverage_state",
        "full_coverage_claimed",
        "evidence_id",
        "revision_evidence_id",
    )
    result = {field: source.get(field) for field in fields}
    for field in ("body_sha256", "row_hash", "manifest_hash"):
        _require(HASH_PATTERN.fullmatch(str(result[field])) is not None, "SOURCE_HASH_INVALID")
    _require(result["full_coverage_claimed"] is False, "SOURCE_COVERAGE_OVERCLAIMED")
    return result


def build_evidence(
    receipt: dict[str, Any],
    *,
    release_id: str,
    query_verification: dict[str, Any],
    checked_at: datetime,
) -> dict[str, Any]:
    materialization = receipt.get("materialization")
    graph_receipt = receipt.get("graph_receipt")
    sources = receipt.get("source_receipts")
    _require(isinstance(materialization, dict), "MATERIALIZATION_REQUIRED")
    _require(isinstance(graph_receipt, dict), "GRAPH_RECEIPT_REQUIRED")
    _require(isinstance(sources, list) and sources, "SOURCE_RECEIPTS_REQUIRED")
    _require(materialization.get("atomic_commit_count") == 10, "ATOMIC_COMMIT_COUNT_INVALID")

    entity_ids = materialization.get("entity_ids")
    _require(isinstance(entity_ids, list) and len(entity_ids) == 1, "SUBJECT_ENTITY_NOT_UNIQUE")
    entity_id = entity_ids[0]
    _require(isinstance(entity_id, str) and SAFE_ID_PATTERN.fullmatch(entity_id), "SUBJECT_INVALID")
    materialization_id = materialization.get("materialization_id")
    _require(
        isinstance(materialization_id, str) and SAFE_ID_PATTERN.fullmatch(materialization_id),
        "MATERIALIZATION_ID_INVALID",
    )

    commits: dict[str, Any] = {}
    for evidence_key, runtime_key in COMMIT_KEYS.items():
        commit = materialization.get(runtime_key)
        _require(isinstance(commit, dict), "MATERIALIZATION_COMMIT_MISSING")
        commits[evidence_key] = commit

    pattern_signals = receipt.get("pattern_signals")
    normalization_issues = receipt.get("normalization_issues")
    _require(isinstance(pattern_signals, list), "PATTERN_SIGNALS_INVALID")
    _require(isinstance(normalization_issues, list), "NORMALIZATION_ISSUES_INVALID")
    safe_signals = [
        {
            key: item.get(key)
            for key in (
                "signal_type",
                "reason_code",
                "review_status",
                "rule_id",
                "rule_version",
            )
        }
        for item in pattern_signals
        if isinstance(item, dict)
    ]
    reason_codes = {item.get("reason_code") for item in safe_signals}
    financial_rows = commits["company_financial_observations"].get("rows_written")
    procurement_rows = commits["company_procurement_observations"].get("rows_written")
    if financial_rows == 0:
        _require(
            "supersociedades_profile_not_observed" in reason_codes,
            "FINANCIAL_ABSENCE_NOT_EXPLAINED",
        )
    if procurement_rows == 0:
        _require(
            bool(
                {
                    "secop_provider_code_not_observed",
                    "bounded_contract_query_returned_no_rows",
                }
                & reason_codes
            ),
            "PROCUREMENT_ABSENCE_NOT_EXPLAINED",
        )

    queries = query_verification["queries"]
    _require(
        queries["company-counterparty-financials-v1"]["row_count"] == financial_rows,
        "FINANCIAL_QUERY_COUNT_MISMATCH",
    )
    _require(
        queries["company-counterparty-procurement-v1"]["row_count"] == procurement_rows,
        "PROCUREMENT_QUERY_COUNT_MISMATCH",
    )
    _require(queries["company-counterparty-profile-v1"]["row_count"] == 1, "PROFILE_MISSING")

    safe_sources = [_safe_source(item) for item in sources if isinstance(item, dict)]
    _require(len(safe_sources) == len(sources), "SOURCE_RECEIPT_INVALID")
    cleanup = receipt.get("cleanup")
    _require(isinstance(cleanup, dict) and cleanup.get("status") == "clean", "CLEANUP_INVALID")

    activation = ROOT / "releases/native_stack_r1/data/company-counterparty-activation.json"
    registry = ROOT / "releases/native_stack_r1/registry_acceptance_receipt.json"
    portfolio = ROOT / "releases/native_stack_r1/data/priority-source-portfolio.json"
    evidence: dict[str, Any] = {
        "schema_version": "2.0",
        "checked_at": checked_at.astimezone(UTC).isoformat(),
        "status": "pass",
        "scope": "bounded_live_source_to_atomic_gold_and_approved_queries",
        "execution_environment": "home_k3s_pegasus",
        "base_commit": release_id.removeprefix("sha-"),
        "worktree_under_test": False,
        "privacy": {
            "contains_company_nit": False,
            "contains_names": False,
            "contains_raw_rows": False,
            "contains_credentials": False,
            "raw_or_bronze_public_api": False,
        },
        "catalog_scan": {
            "performed": False,
            "reason_code": "reused_accepted_current_catalog",
        },
        "lane": {
            "status": receipt["status"],
            "receipt_status": receipt.get("receipt", {}).get("status"),
            "receipt_hash": receipt.get("receipt", {}).get("receipt_hash"),
            "source_receipt_count": len(safe_sources),
            "provider_reverse_verification_receipts": sum(
                item.get("dataset_id") == "qmzu-gj57" for item in safe_sources
            ),
            "per_request_page_bound": 1,
            "full_coverage_claimed": False,
        },
        "sources": safe_sources,
        "graph": {
            "company_row_count": graph_receipt.get("company_row_count"),
            "provider_registry_row_count": graph_receipt.get("provider_registry_row_count"),
            "procurement_row_count": graph_receipt.get("procurement_row_count"),
            "bridge_observation_count": graph_receipt.get("bridge_count"),
            "relationship_count": graph_receipt.get("relationship_count"),
            "candidate_count": graph_receipt.get("candidate_count"),
            "candidate_auto_usable": graph_receipt.get("candidate_auto_usable"),
            "name_only_auto_merge": graph_receipt.get("name_only_auto_merge"),
            "projection_hash": graph_receipt.get("projection_hash"),
            "candidate_result_hash": graph_receipt.get("candidate_result_hash"),
            "receipt_hash": graph_receipt.get("receipt_hash"),
            # Counts-only join receipt: matched, unmatched-by-reason and cardinality.
            "procurement_join": graph_receipt.get("procurement_join"),
        },
        "materialization": {
            "materialization_id": materialization_id,
            "atomic_commit_count": materialization["atomic_commit_count"],
            "raw_evidence_persisted": materialization.get("raw_evidence_persisted"),
            "transient_silver_persisted": materialization.get("transient_silver_persisted"),
            "financial_observation_count": materialization.get("financial_observation_count"),
            "procurement_observation_count": materialization.get("procurement_observation_count"),
            "review_signal_count": materialization.get("review_signal_count"),
            "entity_match_candidate_count": materialization.get("entity_match_candidate_count"),
            "composite_lineage_count": materialization.get("composite_lineage_count"),
            **commits,
        },
        "approved_query_verification": query_verification,
        "review_controls": {
            "normalization_issues": normalization_issues,
            "pattern_signals": safe_signals,
        },
        "cleanup": {
            "status": cleanup["status"],
            "tracked_paths": len(cleanup.get("tracked_paths", [])),
            "removed_paths": len(cleanup.get("removed_paths", [])),
            "remaining_paths": len(cleanup.get("remaining_paths", [])),
            "receipt_hash": cleanup.get("receipt_hash"),
        },
        "resolution_semantics": {
            "machine_disposition_coverage": "complete",
            "human_semantic_approval": "not_asserted",
            "full_historical_coverage": False,
            "candidates_and_signals_auto_usable": False,
        },
        "input_evidence": {
            "activation_sha256": _sha256(activation),
            "registry_acceptance_sha256": _sha256(registry),
            "source_portfolio_manifest_sha256": _sha256(portfolio),
            "reconciliation_tool_sha256": _sha256(Path(__file__).resolve()),
        },
    }
    _walk_forbidden_keys(evidence)
    encoded = json.dumps(evidence, sort_keys=True, separators=(",", ":"))
    _require("bridge_rows" not in encoded, "BRIDGE_ROWS_RETAINED")
    return evidence


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--namespace", default=DEFAULT_NAMESPACE)
    parser.add_argument("--job", default=DEFAULT_JOB)
    parser.add_argument("--release-id")
    return parser


def main() -> int:
    args = _parser().parse_args()
    output = args.output.resolve()
    _require(args.output.is_absolute(), "OUTPUT_PATH_NOT_ABSOLUTE")
    _require(not output.exists(), "OUTPUT_ALREADY_EXISTS")
    release_id = _kubectl(
        args.namespace,
        "get",
        "configmap/cpdi-runtime",
        "-o",
        "jsonpath={.data.CPDI_RELEASE_ID}",
    ).strip()
    _require(RELEASE_PATTERN.fullmatch(release_id) is not None, "RELEASE_ID_INVALID")
    if args.release_id is not None:
        _require(args.release_id == release_id, "RELEASE_ASSERTION_MISMATCH")

    receipt = _job_receipt(args.namespace, args.job, release_id)
    materialization = receipt["materialization"]
    entity_ids = materialization.get("entity_ids")
    _require(isinstance(entity_ids, list) and len(entity_ids) == 1, "SUBJECT_ENTITY_NOT_UNIQUE")
    query_verification = _query_verification(
        args.namespace,
        entity_id=str(entity_ids[0]),
        materialization_id=str(materialization.get("materialization_id")),
    )
    evidence = build_evidence(
        receipt,
        release_id=release_id,
        query_verification=query_verification,
        checked_at=datetime.now(UTC),
    )

    output.parent.mkdir(parents=True, exist_ok=True)
    temporary = output.with_name(f".{output.name}.{os.getpid()}.tmp")
    try:
        descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
            json.dump(evidence, stream, indent=2, sort_keys=True)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, output)
    finally:
        temporary.unlink(missing_ok=True)
    print(
        json.dumps(
            {
                "status": "pass",
                "output": str(output),
                "sha256": _sha256(output),
                "materialization_id": evidence["materialization"]["materialization_id"],
                "source_receipts": len(evidence["sources"]),
                "atomic_commits": evidence["materialization"]["atomic_commit_count"],
            },
            sort_keys=True,
        )
    )
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except ReconciliationError as error:
        raise SystemExit(f"CPDI_COMPANY_RECONCILIATION_FAILED:{error}") from None
