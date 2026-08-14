"""Golden serialization fixtures for cpdi-contracts.

Generates and loads valid and invalid JSON fixtures under
``fixtures/contracts/valid`` and ``fixtures/contracts/invalid``. Valid fixtures
deserialize into their target model without error; invalid fixtures exercise
one specific violation (extra field, wrong type, or missing required field)
and must raise :class:`pydantic.ValidationError`.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from pydantic import BaseModel

import cpdi_contracts

SHA256_EMPTY = "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"
GLOBAL_IP = "8.8.8.8"
GLOBAL_IP_2 = "1.1.1.1"


def _hash() -> dict[str, str]:
    return {"algorithm": "sha256", "hex_digest": SHA256_EMPTY}


def _object_ref() -> dict[str, Any]:
    return {
        "bucket": "raw",
        "key": "socrata/abc/body.bin",
        "sha256": _hash(),
        "size_bytes": 12,
    }


def _evidence_ref() -> dict[str, Any]:
    return {
        "evidence_id": "ev-1",
        "evidence_type": "source_revision",
        "object_id": "obj-1",
        "label": "primary",
        "access_class": "PUBLIC",
    }


# ---------------------------------------------------------------------------
# Shared sub-payloads reused across fixtures (defined before the fixture map)
# ---------------------------------------------------------------------------

_COLUMN_PAYLOAD: dict[str, Any] = {
    "name": "id",
    "logical_type": "string",
    "nullable": False,
    "description": "Identifier column",
}

_HTTP_OBSERVATION_PAYLOAD: dict[str, Any] = {
    "request_url": "https://www.datos.gov.co/resource/abc.csv",
    "final_url": "https://www.datos.gov.co/resource/abc.csv",
    "status_code": 200,
    "retrieved_at": "2024-06-01T12:00:00Z",
    "duration_ms": 120,
    "selected_headers": {"content-type": "text/csv"},
    "redirect_chain": [],
    "connection_targets": [
        {
            "original_url": "https://www.datos.gov.co/resource/abc.csv",
            "request_url": "https://www.datos.gov.co/resource/abc.csv",
            "original_host": "www.datos.gov.co",
            "port": 443,
            "resolved_addresses": [GLOBAL_IP],
            "selected_address": GLOBAL_IP,
            "resolved_at": "2024-06-01T12:00:00Z",
        }
    ],
    "content_encoding": None,
    "raw_sha256": _hash(),
    "raw_size_bytes": 12,
    "parse_input": "raw",
    "content_signature": None,
}

# ---------------------------------------------------------------------------
# Valid fixture payloads keyed by model name
# ---------------------------------------------------------------------------

VALID_FIXTURES: dict[str, tuple[type[BaseModel], dict[str, Any]]] = {
    "ErrorDetail": (
        cpdi_contracts.ErrorDetail,
        {"code": "NOT_FOUND", "safe_message": "asset not found", "retryable": False},
    ),
    "HashRef": (cpdi_contracts.HashRef, _hash()),
    "ObjectRef": (cpdi_contracts.ObjectRef, _object_ref()),
    "EvidenceReference": (cpdi_contracts.EvidenceReference, _evidence_ref()),
    "AssetId": (cpdi_contracts.AssetId, "asset-1"),
    "SourceSystem": (
        cpdi_contracts.SourceSystem,
        {
            "source_system_id": "src-socrata",
            "code": "socrata",
            "display_name": "Socrata",
            "source_kind": "socrata",
            "base_urls": ["https://www.datos.gov.co"],
            "authoritative_scope": "national",
            "default_access_class": "PUBLIC",
            "connector_version": "1.0.0",
            "supported_resource_kinds": ["dataset"],
        },
    ),
    "HostPolicy": (
        cpdi_contracts.HostPolicy,
        {
            "host_policy_id": "hp-1",
            "allowed_schemes": ["https"],
            "allowed_hosts": ["datos.gov.co"],
            "allowed_redirect_hosts": [],
            "allowed_ports": [443],
            "max_concurrency": 4,
            "requests_per_second": 1.0,
            "burst": 2,
            "connect_timeout_seconds": 10.0,
            "read_timeout_seconds": 30.0,
            "write_timeout_seconds": 10.0,
            "pool_timeout_seconds": 5.0,
            "max_raw_bytes": 104857600,
            "max_decoded_bytes": 104857600,
            "max_decompression_ratio": 10.0,
            "retryable_status_codes": [502, 503, 504],
            "max_attempts": 3,
            "max_redirects": 0,
            "user_agent": "cpdi/1.0",
        },
    ),
    "FetchRequest": (
        cpdi_contracts.FetchRequest,
        {
            "source_system_id": "src-socrata",
            "asset_id": "asset-1",
            "url": "https://www.datos.gov.co/resource/abc.csv",
            "method": "GET",
            "host_policy_id": "hp-1",
            "idempotency_key": "idem-1",
        },
    ),
    "ResolvedHttpTarget": (
        cpdi_contracts.ResolvedHttpTarget,
        {
            "original_url": "https://www.datos.gov.co/resource/abc.csv",
            "request_url": "https://www.datos.gov.co/resource/abc.csv",
            "original_host": "www.datos.gov.co",
            "port": 443,
            "resolved_addresses": [GLOBAL_IP],
            "selected_address": GLOBAL_IP,
            "resolved_at": "2024-06-01T12:00:00Z",
        },
    ),
    "HTTPObservation": (cpdi_contracts.HTTPObservation, _HTTP_OBSERVATION_PAYLOAD),
    "RawArtifactManifest": (
        cpdi_contracts.RawArtifactManifest,
        {
            "source_system_id": "src-socrata",
            "asset_id": "asset-1",
            "revision_id": "rev-1",
            "canonical_url": "https://www.datos.gov.co/resource/abc.csv",
            "access_class": "PUBLIC",
            "retrieved_at": "2024-06-01T12:00:00Z",
            "http": _HTTP_OBSERVATION_PAYLOAD,
            "body": _object_ref(),
            "parse_body": "body",
            "software": {"connector": "1.0.0"},
            "pipeline_run_id": "pipe-1",
        },
    ),
    "SourceRevision": (
        cpdi_contracts.SourceRevision,
        {
            "revision_id": "rev-1",
            "asset_id": "asset-1",
            "body_hash": _hash(),
            "retrieved_at": "2024-06-01T12:00:00Z",
            "status": "ok",
        },
    ),
    "ColumnContract": (cpdi_contracts.ColumnContract, _COLUMN_PAYLOAD),
    "TableContract": (
        cpdi_contracts.TableContract,
        {
            "contract_id": "tc-1",
            "contract_version": "1.0",
            "zone": "bronze",
            "table_name": "bronze.socrata_assets",
            "owner_package_id": "P09",
            "columns": [_COLUMN_PAYLOAD],
            "key_columns": ["id"],
            "partition_columns": [],
            "write_mode": "append",
            "source_dependencies": ["socrata-datos-gov-co"],
            "quality_rule_ids": [],
        },
    ),
    "ParseSummary": (
        cpdi_contracts.ParseSummary,
        {
            "parser_id": "csv-parser",
            "parser_version": "1.0.0",
            "source_revision_id": "rev-1",
            "input_hash": _hash(),
            "table_contract_id": "tc-1",
            "table_contract_version": "1.0",
            "rows_seen": 100,
            "rows_emitted": 95,
            "rows_quarantined": 5,
            "schema_hash": _hash(),
            "warning_codes": ["trailing_whitespace"],
            "quarantine_objects": [_object_ref()],
        },
    ),
    "LakeCommitResult": (
        cpdi_contracts.LakeCommitResult,
        {
            "commit_id": "commit-1",
            "target_table": "bronze.socrata_assets",
            "snapshot_id": "snap-1",
            "rows_written": 95,
            "files_written": 1,
            "schema_hash": _hash(),
            "source_revision_ids": ["rev-1"],
            "committed_at": "2024-06-01T12:00:00Z",
        },
    ),
    "QualityRule": (
        cpdi_contracts.QualityRule,
        {
            "rule_id": "qr-1",
            "version": 1,
            "owner_package_id": "P11",
            "target_contract_id": "tc-1",
            "mode": "observe",
            "severity": "medium",
            "description": "row count non-negative",
            "parameters": {"min": 0},
        },
    ),
    "Anomaly": (
        cpdi_contracts.Anomaly,
        {
            "anomaly_id": "an-1",
            "target_type": "table",
            "target_id": "tc-1",
            "anomaly_type": "row_count_drop",
            "severity": "high",
            "status": "open",
            "summary": "row count dropped",
            "rule_id": "qr-1",
            "rule_version": 1,
            "evidence": [_evidence_ref()],
            "first_seen_at": "2024-06-01T12:00:00Z",
            "last_seen_at": "2024-06-01T12:00:00Z",
        },
    ),
    "ReviewDecision": (
        cpdi_contracts.ReviewDecision,
        {
            "review_decision_id": "rd-1",
            "target_type": "anomaly",
            "target_id": "an-1",
            "decision": "approve",
            "reason": "acceptable",
            "reviewer_id": "rev-1",
            "evidence": [_evidence_ref()],
            "created_at": "2024-06-01T12:00:00Z",
        },
    ),
    "GeographyUnit": (
        cpdi_contracts.GeographyUnit,
        {
            "geography_id": "geo-1",
            "scheme": "divipola",
            "code": "05",
            "name": "Antioquia",
            "level": "departamento",
            "parent_geography_id": None,
            "valid_from": "2024-01-01",
            "valid_to": None,
            "geography_version_id": "gv-1",
        },
    ),
    "GeographyVersion": (
        cpdi_contracts.GeographyVersion,
        {
            "geography_version_id": "gv-1",
            "scheme": "divipola",
            "label": "2024",
            "valid_from": "2024-01-01",
            "valid_to": None,
            "source_revision_id": "rev-1",
            "boundary_object": None,
            "status": "current",
        },
    ),
    "MetricDefinition": (
        cpdi_contracts.MetricDefinition,
        {
            "metric_code": "pop_total",
            "display_name": "Total population",
            "description": "Total population",
            "unit": "people",
            "dimensions": ["geography_id"],
            "current_version_id": "mv-1",
            "methodology_document_ids": ["doc-1"],
        },
    ),
    "MetricObservation": (
        cpdi_contracts.MetricObservation,
        {
            "metric_version_id": "mv-1",
            "query_execution_id": "qe-1",
            "columns": [_COLUMN_PAYLOAD],
            "rows": [{"geography_id": "geo-1", "value": 100}],
            "result_hash": _hash(),
            "evidence": [_evidence_ref()],
            "warnings": [],
        },
    ),
    "SearchQuery": (
        cpdi_contracts.SearchQuery,
        {
            "query": "population",
            "mode": "hybrid",
            "filters": {
                "object_types": [],
                "source_system_ids": [],
                "access_classes": [],
                "date_from": None,
                "date_to": None,
            },
            "top_k": 20,
        },
    ),
    "SearchDocumentChunk": (
        cpdi_contracts.SearchDocumentChunk,
        {
            "document_id": "doc-1",
            "chunk_id": "chk-1",
            "object_type": "dataset",
            "object_id": "obj-1",
            "tenant_id": None,
            "title": "Population",
            "text": "Total population",
            "language": "es",
            "ordinal": 0,
            "source_revision_id": "rev-1",
            "access_class": "PUBLIC",
            "content_hash": _hash(),
            "metadata": {},
        },
    ),
    "ApprovedAnalyticalQueryRequest": (
        cpdi_contracts.ApprovedAnalyticalQueryRequest,
        {
            "approved_query_id": "aq-1",
            "parameters": {"geography_id": "geo-1"},
            "limits": {
                "max_rows": 1000,
                "max_result_bytes": 5000000,
                "timeout_seconds": 15,
                "max_threads": 2,
                "memory_limit_mb": 1024,
            },
        },
    ),
    "QueryColumn": (cpdi_contracts.QueryColumn, {"name": "value", "logical_type": "double"}),
    "AuthorizationDecision": (
        cpdi_contracts.AuthorizationDecision,
        {
            "allowed": True,
            "action": "query:execute",
            "resource": {"resource_type": "metric", "resource_id": "m-1"},
            "reason_code": "ALLOWED",
            "policy_version": "1.0",
        },
    ),
    "BrowserAuthSettings": (cpdi_contracts.BrowserAuthSettings, {}),
    "CSRFToken": (
        cpdi_contracts.CSRFToken,
        {"csrf_token": "x" * 32, "expires_at": "2024-06-01T12:30:00Z"},
    ),
    "ReportInput": (
        cpdi_contracts.ReportInput,
        {
            "report_id": "rep-1",
            "template_code": "pop_report",
            "template_version": 1,
            "template_hash": _hash(),
            "generated_for": {"geography_id": "geo-1"},
            "claims": [],
            "sections": [],
            "caveats": [],
            "source_revision_ids": ["rev-1"],
            "author": "author-1",
            "reviewer": None,
            "generated_at": "2024-06-01T12:00:00Z",
        },
    ),
    "ToolRequest": (
        cpdi_contracts.ToolRequest,
        {
            "tool_name": "search",
            "input": {"query": "population"},
            "trace_id": "trace-1",
            "agent_run_id": "ar-1",
            "ordinal": 1,
        },
    ),
    "GuardrailResult": (
        cpdi_contracts.GuardrailResult,
        {"allowed": True, "code": "OK", "safe_message": "allowed"},
    ),
    "APIError": (
        cpdi_contracts.APIError,
        {
            "status_code": 404,
            "error": {"code": "NOT_FOUND", "safe_message": "not found", "retryable": False},
            "trace_id": "trace-1",
        },
    ),
    "CursorPageRequest": (cpdi_contracts.CursorPageRequest, {"limit": 50, "cursor": None}),
}


# ---------------------------------------------------------------------------
# Invalid fixture payloads: (model, payload, violation_kind)
# ---------------------------------------------------------------------------

INVALID_FIXTURES: dict[str, tuple[type[BaseModel], dict[str, Any], str]] = {
    "ErrorDetail_extra_field": (
        cpdi_contracts.ErrorDetail,
        {
            "code": "NOT_FOUND",
            "safe_message": "not found",
            "retryable": False,
            "unknown_field": "nope",
        },
        "extra_field",
    ),
    "ErrorDetail_wrong_type": (
        cpdi_contracts.ErrorDetail,
        {"code": 12345, "safe_message": "not found", "retryable": False},
        "wrong_type",
    ),
    "ErrorDetail_missing_required": (
        cpdi_contracts.ErrorDetail,
        {"safe_message": "not found", "retryable": False},
        "missing_required",
    ),
    "HashRef_wrong_type": (
        cpdi_contracts.HashRef,
        {"algorithm": "sha256", "hex_digest": 12345},
        "wrong_type",
    ),
    "HashRef_missing_required": (
        cpdi_contracts.HashRef,
        {"algorithm": "sha256"},
        "missing_required",
    ),
    "AssetId_empty": (cpdi_contracts.AssetId, {"root": "  "}, "wrong_type"),
    "TableContract_extra_field": (
        cpdi_contracts.TableContract,
        {
            **VALID_FIXTURES["TableContract"][1],
            "unexpected": True,
        },
        "extra_field",
    ),
    "TableContract_wrong_type": (
        cpdi_contracts.TableContract,
        {**VALID_FIXTURES["TableContract"][1], "zone": "purple"},
        "wrong_type",
    ),
    "TableContract_missing_required": (
        cpdi_contracts.TableContract,
        {k: v for k, v in VALID_FIXTURES["TableContract"][1].items() if k != "zone"},
        "missing_required",
    ),
    "QualityRule_wrong_type": (
        cpdi_contracts.QualityRule,
        {**VALID_FIXTURES["QualityRule"][1], "version": "two"},
        "wrong_type",
    ),
    "GeographyUnit_missing_required": (
        cpdi_contracts.GeographyUnit,
        {k: v for k, v in VALID_FIXTURES["GeographyUnit"][1].items() if k != "code"},
        "missing_required",
    ),
    "MetricObservation_extra_field": (
        cpdi_contracts.MetricObservation,
        {**VALID_FIXTURES["MetricObservation"][1], "extra": 1},
        "extra_field",
    ),
    "SearchQuery_wrong_type": (
        cpdi_contracts.SearchQuery,
        {**VALID_FIXTURES["SearchQuery"][1], "top_k": "many"},
        "wrong_type",
    ),
    "AuthorizationDecision_missing_required": (
        cpdi_contracts.AuthorizationDecision,
        {
            "allowed": True,
            "action": "query:execute",
            "reason_code": "ALLOWED",
            "policy_version": "1.0",
        },
        "missing_required",
    ),
    "APIError_extra_field": (
        cpdi_contracts.APIError,
        {**VALID_FIXTURES["APIError"][1], "bogus": True},
        "extra_field",
    ),
}


# ---------------------------------------------------------------------------
# Generation and loading
# ---------------------------------------------------------------------------


def _canonical_dump(payload: dict[str, Any]) -> bytes:
    return (json.dumps(payload, indent=2, sort_keys=True, ensure_ascii=False) + "\n").encode(
        "utf-8"
    )


def generate_fixtures(valid_dir: Path, invalid_dir: Path) -> tuple[list[Path], list[Path]]:
    """Write valid and invalid golden fixtures to disk.

    Args:
        valid_dir: Directory for ``fixtures/contracts/valid``.
        invalid_dir: Directory for ``fixtures/contracts/invalid``.

    Returns:
        A tuple of (valid_paths, invalid_paths) written.
    """
    valid_dir = Path(valid_dir)
    invalid_dir = Path(invalid_dir)
    valid_dir.mkdir(parents=True, exist_ok=True)
    invalid_dir.mkdir(parents=True, exist_ok=True)

    valid_paths: list[Path] = []
    for name, (_model, payload) in VALID_FIXTURES.items():
        path = valid_dir / f"{name}.json"
        path.write_bytes(_canonical_dump(payload))
        valid_paths.append(path)

    invalid_paths: list[Path] = []
    for name, (_model, payload, _kind) in INVALID_FIXTURES.items():
        path = invalid_dir / f"{name}.json"
        path.write_bytes(_canonical_dump(payload))
        invalid_paths.append(path)

    return valid_paths, invalid_paths


def iter_valid_fixtures(valid_dir: Path) -> list[tuple[str, type[BaseModel], dict[str, Any]]]:
    """Load every valid fixture, returning (name, model, payload) triples."""
    valid_dir = Path(valid_dir)
    out: list[tuple[str, type[BaseModel], dict[str, Any]]] = []
    for path in sorted(valid_dir.glob("*.json")):
        name = path.stem
        if name not in VALID_FIXTURES:
            continue
        model, _payload = VALID_FIXTURES[name]
        payload = json.loads(path.read_text(encoding="utf-8"))
        out.append((name, model, payload))
    return out


def iter_invalid_fixtures(
    invalid_dir: Path,
) -> list[tuple[str, type[BaseModel], dict[str, Any], str]]:
    """Load every invalid fixture, returning (name, model, payload, kind)."""
    invalid_dir = Path(invalid_dir)
    out: list[tuple[str, type[BaseModel], dict[str, Any], str]] = []
    for path in sorted(invalid_dir.glob("*.json")):
        name = path.stem
        if name not in INVALID_FIXTURES:
            continue
        model, _payload, kind = INVALID_FIXTURES[name]
        payload = json.loads(path.read_text(encoding="utf-8"))
        out.append((name, model, payload, kind))
    return out
