#!/usr/bin/env python3
"""Build and validate deterministic registries for the CPDI R1 specification bundle."""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from collections import defaultdict, deque
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent
NORMATIVE_TYPE_FILES = ("PACKAGE_CONTRACTS.md", "INTERFACE_DTOS.md", "PUBLIC_INTERFACES.md")
PACKAGE_IDS = [f"P{i:02d}" for i in range(26)]
TOOLS = [
    "catalog_search",
    "catalog_get_asset",
    "document_search",
    "metric_run",
    "analytics_query",
    "report_prepare_draft",
]
DUCKLAKE_SCHEMAS = ["bronze", "silver", "quality", "gold", "report"]
COMPOSE_SERVICES = ["api", "dagster-web", "dagster-daemon", "dagster-code", "litestream"]
OBJECT_PREFIXES = [
    "raw/",
    "manifests/source/",
    "manifests/scans/",
    "lake/",
    "geoparquet/",
    "search/",
    "reports/",
    "release-evidence/",
    "fixtures/recorded/",
]
LEGACY_PATTERN = re.compile(
    r"GCP|Google Cloud|Cloud Run|Cloud Scheduler|\bGCS\b|BigQuery|PostgreSQL|Postgres|"
    r"Cloud SQL|Bruin|Terraform|Secret Manager|Pub/Sub|OpenSearch|Neo4j|Databricks|"
    r"Kubernetes|Airflow",
    re.I,
)
FORBIDDEN_FRAMING_PATTERN = re.compile(
    r"compatibility layer|compatibility wrapper|legacy platform|legacy stack",
    re.I,
)


def read_text(name: str) -> str:
    return (ROOT / name).read_text(encoding="utf-8")


def canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, indent=2, sort_keys=False) + "\n"


def sha256_text(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def line_number(text: str, offset: int) -> int:
    return text.count("\n", 0, offset) + 1


def python_blocks(file_name: str) -> list[tuple[int, str]]:
    text = read_text(file_name)
    result: list[tuple[int, str]] = []
    for match in re.finditer(r"```python\n(.*?)\n```", text, re.S):
        result.append((line_number(text, match.start(1)), match.group(1)))
    return result


def public_owner(file_name: str, source_line: int, symbol: str) -> str:
    if file_name == "INTERFACE_DTOS.md":
        runtime = {
            "SpatialTransformResult": "P06",
            "GeoParquetArtifact": "P06",
            "FetchedResponse": "P07",
            "IngestionServices": "P07",
            "ParserSelection": "P08",
            "ParseExecutionState": "P08",
            "RenderedHtml": "P18",
            "RenderedPdf": "P18",
            "ApiServices": "P20",
            "OrchestrationResources": "P21",
        }
        return runtime.get(symbol, "P01")

    text = read_text(file_name)
    if file_name == "PUBLIC_INTERFACES.md":
        owner = "P01"
        for match in re.finditer(r"^## \d+\. P(\d{2})(?:–P\d{2})?\b", text, re.M):
            if line_number(text, match.start()) > source_line:
                break
            owner = f"P{match.group(1)}"
        return owner

    if file_name == "PACKAGE_CONTRACTS.md":
        first_card = text.find("## P00 —")
        if first_card < 0 or line_number(text, first_card) > source_line:
            return "P01"
        owner = "P01"
        for match in re.finditer(r"^## (P\d{2})\b", text, re.M):
            if line_number(text, match.start()) > source_line:
                break
            owner = match.group(1)
        return owner

    raise ValueError(file_name)


def build_type_registry() -> dict[str, Any]:
    definitions: dict[str, list[dict[str, Any]]] = defaultdict(list)
    blocks_by_file: dict[str, list[tuple[int, str]]] = {}

    for file_name in NORMATIVE_TYPE_FILES:
        blocks = python_blocks(file_name)
        blocks_by_file[file_name] = blocks
        for block_start, code in blocks:
            lines = code.splitlines()
            starts: list[tuple[int, str, str]] = []
            for index, raw in enumerate(lines):
                if raw.startswith("class "):
                    match = re.match(r"class\s+([A-Z][A-Za-z0-9_]*)", raw)
                    if match:
                        starts.append((index, match.group(1), "class"))
                elif raw.startswith("type "):
                    match = re.match(r"type\s+([A-Z][A-Za-z0-9_]*)", raw)
                    if match:
                        starts.append((index, match.group(1), "type_alias"))
                else:
                    match = re.match(r"^([A-Z][A-Za-z0-9_]*)\s*=", raw)
                    if match:
                        starts.append((index, match.group(1), "type_alias"))

            for position, (index, symbol, raw_kind) in enumerate(starts):
                stop = starts[position + 1][0] if position + 1 < len(starts) else len(lines)
                definition_text = "\n".join(lines[index:stop]).rstrip()
                header = lines[index].strip()
                method_names = re.findall(r"^\s+(?:async\s+)?def\s+([a-z_][A-Za-z0-9_]*)\s*\(", definition_text, re.M)
                field_names = re.findall(r"^\s{4}([a-z_][A-Za-z0-9_]*)\s*:", definition_text, re.M)
                if raw_kind == "class":
                    if "Protocol" in header:
                        kind = "protocol"
                    elif symbol in {
                        "SpatialTransformResult",
                        "GeoParquetArtifact",
                        "FetchedResponse",
                        "IngestionServices",
                        "ParserSelection",
                        "ParseExecutionState",
                        "RenderedHtml",
                        "RenderedPdf",
                        "ApiServices",
                        "OrchestrationResources",
                        "ServiceDependencies",
                    }:
                        kind = "runtime_dataclass"
                    else:
                        kind = "dto"
                else:
                    kind = "type_alias"
                source_line = block_start + index
                definitions[symbol].append(
                    {
                        "symbol": symbol,
                        "kind": kind,
                        "owner": public_owner(file_name, source_line, symbol),
                        "source": file_name,
                        "line": source_line,
                        "definition_sha256": sha256_text(definition_text),
                        "methods": method_names,
                        "fields": field_names,
                        "serialized": file_name != "PUBLIC_INTERFACES.md"
                        and symbol
                        not in {
                            "SpatialTransformResult",
                            "GeoParquetArtifact",
                            "FetchedResponse",
                            "IngestionServices",
                            "ParserSelection",
                            "ParseExecutionState",
                            "RenderedHtml",
                            "RenderedPdf",
                            "ApiServices",
                            "OrchestrationResources",
                        },
                    }
                )

    allowed_external = {
        "Annotated",
        "Any",
        "AnyHttpUrl",
        "AsyncIterator",
        "BaseModel",
        "BinaryIO",
        "Callable",
        "ClassVar",
        "ConfigDict",
        "ContextManager",
        "Decimal",
        "Definitions",
        "Dict",
        "Enum",
        "Exception",
        "FastAPI",
        "Field",
        "Generic",
        "Hashable",
        "HttpUrl",
        "Iterable",
        "Iterator",
        "List",
        "Literal",
        "Mapping",
        "NewType",
        "NotImplementedError",
        "Path",
        "Protocol",
        "RecordBatch",
        "RootModel",
        "RuntimeError",
        "SecretStr",
        "Self",
        "Sequence",
        "Set",
        "T",
        "Table",
        "TextIO",
        "Tuple",
        "Type",
        "TypeAlias",
        "TypeError",
        "TypeVar",
        "UUID",
        "Union",
        "ValueError",
    }
    uses: dict[str, list[dict[str, Any]]] = defaultdict(list)
    quoted = re.compile(r"(?:'''[\s\S]*?'''|\"\"\"[\s\S]*?\"\"\"|'(?:\\.|[^'\\])*'|\"(?:\\.|[^\"\\])*\")")
    for file_name, blocks in blocks_by_file.items():
        for block_start, code in blocks:
            for index, raw in enumerate(code.splitlines()):
                scrubbed = quoted.sub("", raw.split("#", 1)[0])
                for token in re.findall(r"\b[A-Z][A-Za-z0-9_]*\b", scrubbed):
                    if token.isupper() or token in {"True", "False", "None"}:
                        continue
                    uses[token].append({"source": file_name, "line": block_start + index})

    duplicates = [
        {"symbol": symbol, "definitions": locations}
        for symbol, locations in sorted(definitions.items())
        if len(locations) != 1
    ]
    unresolved = [
        {"symbol": symbol, "uses": locations[:20]}
        for symbol, locations in sorted(uses.items())
        if symbol not in definitions and symbol not in allowed_external
    ]
    symbols = [definitions[name][0] for name in sorted(definitions) if len(definitions[name]) == 1]
    return {
        "schema_version": "1.0",
        "python_version": "3.12",
        "normative_sources": list(NORMATIVE_TYPE_FILES),
        "resolution_rule": "Each public signature type resolves to exactly one declared symbol or one explicit external/runtime type.",
        "allowed_external_types": sorted(allowed_external),
        "counts": {
            "symbols": len(symbols),
            "duplicates": len(duplicates),
            "unresolved": len(unresolved),
        },
        "duplicates": duplicates,
        "unresolved": unresolved,
        "symbols": symbols,
    }


def route(
    route_id: str,
    method: str,
    path: str,
    exposure: str,
    auth: str,
    permission: str | None,
    request: dict[str, Any],
    response: dict[str, Any],
    service_owner: str,
    service: str,
    idempotency: str = "none",
    openapi: bool = True,
) -> dict[str, Any]:
    return {
        "id": route_id,
        "method": method,
        "path": path,
        "exposure": exposure,
        "auth": auth,
        "permission": permission,
        "request": request,
        "response": response,
        "service_owner": service_owner,
        "service": service,
        "idempotency": idempotency,
        "openapi": openapi,
    }


def build_api_route_registry() -> dict[str, Any]:
    no_request = {"path": [], "query": [], "body": None, "headers": []}
    routes = [
        route("health.live", "GET", "/health/live", "public", "none", None, no_request, {"status": [200], "model": "LivenessResponse"}, "P20", "HealthService.liveness"),
        route("health.startup", "GET", "/health/startup", "public", "edge-minimal", None, no_request, {"status": [200, 503], "model": "StartupResponse"}, "P20", "HealthService.startup"),
        route("health.ready", "GET", "/health/ready", "public", "edge-minimal", None, no_request, {"status": [200, 503], "model": "ReadinessResponse"}, "P20", "HealthService.readiness"),
        route("health.details", "GET", "/internal/health/details", "internal_tailnet", "internal", None, no_request, {"status": [200], "model": "DetailedHealthResponse"}, "P20", "HealthService.details", openapi=False),
        route("catalog.assets.search", "GET", "/v1/catalog/assets", "public", "bearer", "catalog:read", {"path": [], "query": ["CatalogSearchRequest"], "body": None, "headers": []}, {"status": [200], "model": "CatalogSearchResult"}, "P04", "CatalogQueryService.search_assets"),
        route("catalog.assets.get", "GET", "/v1/catalog/assets/{asset_id}", "public", "bearer", "catalog:read", {"path": ["asset_id:AssetId"], "query": ["CatalogAssetDetailOptions"], "body": None, "headers": []}, {"status": [200], "model": "AssetDetail"}, "P04", "CatalogQueryService.get_asset"),
        route("catalog.assets.revisions", "GET", "/v1/catalog/assets/{asset_id}/revisions", "public", "bearer", "catalog:read", {"path": ["asset_id:AssetId"], "query": ["CursorPageRequest"], "body": None, "headers": []}, {"status": [200], "model": "CursorPage[SourceRevisionSummary]"}, "P04", "CatalogQueryService.list_revisions"),
        route("catalog.coverage", "GET", "/v1/catalog/coverage", "public", "bearer", "catalog:read", {"path": [], "query": ["CoverageQuery"], "body": None, "headers": []}, {"status": [200], "model": "CoverageResult"}, "P04", "CatalogQueryService.coverage"),
        route("search.documents", "GET", "/v1/search/documents", "public", "bearer", "search:read", {"path": [], "query": ["SearchRequest"], "body": None, "headers": []}, {"status": [200], "model": "SearchResponse"}, "P16", "DocumentSearchService.search"),
        route("geographies.search", "GET", "/v1/geographies", "public", "bearer", "geography:read", {"path": [], "query": ["GeographySearchRequest", "CursorPageRequest"], "body": None, "headers": []}, {"status": [200], "model": "CursorPage[GeographyUnit]"}, "P14", "GeographyReferenceService.search"),
        route("geographies.profile", "GET", "/v1/geographies/{geography_id}/profile", "public", "bearer", "geography:read", {"path": ["geography_id:str"], "query": ["as_of:date|None"], "body": None, "headers": []}, {"status": [200], "model": "GeographyProfile"}, "P14", "GeometryService.build_profile"),
        route("entities.search", "GET", "/v1/entities", "public", "bearer", "entity:read", {"path": [], "query": ["EntitySearchRequest", "CursorPageRequest"], "body": None, "headers": []}, {"status": [200], "model": "CursorPage[EntitySummary]"}, "P15", "EntityReadService.search"),
        route("entities.get", "GET", "/v1/entities/{entity_id}", "public", "bearer", "entity:read", {"path": ["entity_id:str"], "query": [], "body": None, "headers": []}, {"status": [200], "model": "EntityDetail"}, "P15", "EntityReadService.get"),
        route("entities.relationships", "GET", "/v1/entities/{entity_id}/relationships", "public", "bearer", "entity:read", {"path": ["entity_id:str"], "query": ["EntityRelationshipQuery", "CursorPageRequest"], "body": None, "headers": []}, {"status": [200], "model": "CursorPage[EntityRelationship]"}, "P15", "EntityReadService.relationships"),
        route("metrics.list", "GET", "/v1/metrics", "public", "bearer", "metric:read", {"path": [], "query": ["MetricFilters", "CursorPageRequest"], "body": None, "headers": []}, {"status": [200], "model": "CursorPage[MetricDefinition]"}, "P15", "MetricRegistry.list"),
        route("metrics.run", "POST", "/v1/metrics/{metric_version_id}:run", "public", "bearer", "metric:execute", {"path": ["metric_version_id:MetricVersionId"], "query": [], "body": "MetricRunBody", "headers": ["Idempotency-Key"]}, {"status": [200], "model": "MetricResult"}, "P15", "MetricService.run", idempotency="required_header"),
        route("query.execute", "POST", "/v1/query", "public", "bearer", "query:execute", {"path": [], "query": [], "body": "AnalyticalQueryRequest", "headers": ["Idempotency-Key:optional"]}, {"status": [200], "model": "AnalyticalQueryResponse"}, "P17", "QueryService.execute", idempotency="optional_replay_header"),
        route("reports.create", "POST", "/v1/reports", "public", "bearer", "report:create", {"path": [], "query": [], "body": "CreateReportRequest", "headers": ["Idempotency-Key"]}, {"status": [202], "model": "ReportRequestState"}, "P05", "ReportRequestRepository.create", idempotency="required_header"),
        route("reports.get", "GET", "/v1/reports/{report_id}", "public", "bearer", "report:read", {"path": ["report_id:ReportId"], "query": [], "body": None, "headers": []}, {"status": [200], "model": "ReportRequestState"}, "P18", "ReportReadService.get"),
        route("reports.artifact", "GET", "/v1/reports/{report_id}/artifacts/{artifact_kind}", "public", "bearer", "report:read", {"path": ["report_id:ReportId", "artifact_kind:ReportArtifactKind"], "query": [], "body": None, "headers": ["If-None-Match:optional"]}, {"status": [200, 304], "content": "binary", "metadata_model": "ReportArtifact", "etag": "artifact sha256"}, "P18", "ReportReadService.open_artifact"),
        route("cases.list", "GET", "/v1/cases", "public", "bearer", "case:read", {"path": [], "query": ["CaseFilters", "CursorPageRequest"], "body": None, "headers": []}, {"status": [200], "model": "CursorPage[CaseSummary]"}, "P05", "CaseRepository.list"),
        route("cases.create", "POST", "/v1/cases", "public", "bearer", "case:create", {"path": [], "query": [], "body": "CreateCaseRequest", "headers": ["Idempotency-Key"]}, {"status": [201], "model": "CaseDetail"}, "P05", "CaseRepository.create", idempotency="required_header"),
        route("cases.get", "GET", "/v1/cases/{case_id}", "public", "bearer", "case:read", {"path": ["case_id:str"], "query": [], "body": None, "headers": []}, {"status": [200], "model": "CaseDetail"}, "P05", "CaseRepository.get"),
        route("cases.notes.create", "POST", "/v1/cases/{case_id}/notes", "public", "bearer", "case:write", {"path": ["case_id:str"], "query": [], "body": "AddCaseNoteRequest", "headers": ["Idempotency-Key"]}, {"status": [201], "model": "CaseNote"}, "P05", "CaseRepository.add_note", idempotency="required_header"),
        route("anomalies.list", "GET", "/v1/anomalies", "public", "bearer", "quality:review", {"path": [], "query": ["QualityAnomalyFilters", "CursorPageRequest"], "body": None, "headers": []}, {"status": [200], "model": "CursorPage[QualityAnomaly]"}, "P13", "QualityReviewService.list_anomalies"),
        route("anomalies.review", "POST", "/v1/anomalies/{anomaly_id}:review", "public", "bearer", "quality:review", {"path": ["anomaly_id:str"], "query": [], "body": "ReviewAnomalyRequest", "headers": ["Idempotency-Key"]}, {"status": [200], "model": "ReviewDecision"}, "P13", "QualityReviewService.review_anomaly", idempotency="required_header"),
        route("agent.runs.create", "POST", "/v1/agent/runs", "public", "bearer", "agent:run", {"path": [], "query": [], "body": "AgentRunRequest", "headers": ["Idempotency-Key"]}, {"status": [200, 202], "models_by_status": {"200": "AgentRunResult", "202": "AgentRunAccepted"}}, "P19", "AgentRunner.run", idempotency="required_header"),
        route("agent.runs.get", "GET", "/v1/agent/runs/{agent_run_id}", "public", "bearer", "agent:read", {"path": ["agent_run_id:AgentRunId"], "query": [], "body": None, "headers": []}, {"status": [200], "model": "AgentRunState"}, "P05", "AgentRunRepository.get"),
        route("callbacks.reports.running", "POST", "/internal/v1/reports/{report_id}:running", "internal", "signed_internal", None, {"path": ["report_id:ReportId"], "query": [], "body": "ReportRunningCallback", "headers": ["X-CPDI-Internal-Signature", "X-CPDI-Run-Id"]}, {"status": [200], "model": "ReportRequestState"}, "P05", "ReportRequestRepository.mark_running", idempotency="payload_and_signature", openapi=False),
        route("callbacks.reports.complete", "POST", "/internal/v1/reports/{report_id}:complete", "internal", "signed_internal", None, {"path": ["report_id:ReportId"], "query": [], "body": "ReportCompleteCallback", "headers": ["X-CPDI-Internal-Signature", "X-CPDI-Run-Id"]}, {"status": [200], "model": "ReportRequestState"}, "P05", "ReportRequestRepository.complete", idempotency="payload_and_signature", openapi=False),
        route("callbacks.reports.fail", "POST", "/internal/v1/reports/{report_id}:fail", "internal", "signed_internal", None, {"path": ["report_id:ReportId"], "query": [], "body": "ReportFailCallback", "headers": ["X-CPDI-Internal-Signature", "X-CPDI-Run-Id"]}, {"status": [200], "model": "ReportRequestState"}, "P05", "ReportRequestRepository.fail", idempotency="payload_and_signature", openapi=False),
        route("callbacks.agent.complete", "POST", "/internal/v1/agent-runs/{agent_run_id}:complete", "internal", "signed_internal", None, {"path": ["agent_run_id:AgentRunId"], "query": [], "body": "AgentCompleteCallback", "headers": ["X-CPDI-Internal-Signature", "X-CPDI-Run-Id"]}, {"status": [200], "model": "AgentRunState"}, "P05", "AgentRunRepository.complete", idempotency="payload_and_signature", openapi=False),
    ]
    return {
        "schema_version": "1.0",
        "source_of_truth": "PUBLIC_INTERFACES.md#19-p20-fastapi-http-interface",
        "owner": "P20",
        "public_openapi_path": "apps/web-contract/openapi-v1.json",
        "global_rules": {
            "error_model": "ErrorEnvelope",
            "pagination": "CursorPageRequest/CursorPage; no offset pagination",
            "server_owned_context": ["principal_id", "tenant_id", "trace_id", "request_id"],
            "mutation_header": "Idempotency-Key",
            "internal_routes_in_public_openapi": False,
            "route_modules_open_storage_or_engines": False,
        },
        "route_count": len(routes),
        "routes": routes,
    }


def build_orchestration_registry() -> dict[str, Any]:
    assets = [
        {"key": "catalog/source_scan", "domain_owners": ["P07", "P09", "P10", "P11", "P12"], "upstream": [], "partition_keys": ["source_system_id"], "pool": "http_host/<normalized-host>"},
        {"key": "catalog/source_assets", "domain_owners": ["P04", "P07"], "upstream": ["catalog/source_scan"], "partition_keys": ["source_system_id"], "pool": "catalog_writer"},
        {"key": "raw/source_revisions", "domain_owners": ["P03", "P04", "P07"], "upstream": ["catalog/source_assets"], "partition_keys": ["source_system_id", "asset_id"], "pool": "http_host/<normalized-host>"},
        {"key": "lake/bronze_tables", "domain_owners": ["P06", "P08"], "upstream": ["raw/source_revisions"], "partition_keys": ["asset_id", "revision_id"], "pool": "ducklake_writer"},
        {"key": "lake/silver_tables", "domain_owners": ["P06", "P08", "P13"], "upstream": ["lake/bronze_tables"], "partition_keys": ["asset_id", "revision_id"], "pool": "ducklake_writer"},
        {"key": "quality/results", "domain_owners": ["P04", "P06", "P13"], "upstream": ["lake/silver_tables"], "partition_keys": ["asset_id", "revision_id"], "pool": "catalog_writer"},
        {"key": "geography/resolutions", "domain_owners": ["P06", "P13", "P14"], "upstream": ["lake/silver_tables", "quality/results"], "partition_keys": ["geography_version_id", "reference_date"], "pool": "ducklake_writer"},
        {"key": "metrics/materializations", "domain_owners": ["P06", "P13", "P14", "P15"], "upstream": ["lake/silver_tables", "quality/results", "geography/resolutions"], "partition_keys": ["metric_version_id", "as_of"], "pool": "ducklake_writer"},
        {"key": "search/document_chunks", "domain_owners": ["P06", "P13", "P16"], "upstream": ["lake/silver_tables", "quality/results"], "partition_keys": ["source_revision_id"], "pool": "ducklake_writer"},
        {"key": "search/lance_index", "domain_owners": ["P03", "P04", "P16"], "upstream": ["search/document_chunks"], "partition_keys": ["index_name", "index_version"], "pool": "lance_writer"},
        {"key": "reports/artifacts", "domain_owners": ["P03", "P05", "P17", "P18"], "upstream": ["quality/results", "metrics/materializations", "search/lance_index"], "partition_keys": ["report_id"], "pool": "report_renderer"},
        {"key": "release/evidence", "domain_owners": ["P23", "P25"], "upstream": ["reports/artifacts"], "partition_keys": ["release_id"], "pool": None},
    ]
    jobs = [
        {"name": "scan_source_job", "assets": ["catalog/source_scan", "catalog/source_assets"]},
        {"name": "refresh_asset_job", "assets": ["raw/source_revisions", "lake/bronze_tables", "lake/silver_tables", "quality/results"]},
        {"name": "parse_revision_job", "assets": ["lake/bronze_tables", "lake/silver_tables", "quality/results"]},
        {"name": "quality_revision_job", "assets": ["quality/results"]},
        {"name": "materialize_metrics_job", "assets": ["geography/resolutions", "metrics/materializations"]},
        {"name": "rebuild_search_job", "assets": ["search/document_chunks", "search/lance_index"]},
        {"name": "render_report_job", "assets": ["reports/artifacts"]},
        {"name": "full_release_validation_job", "assets": ["release/evidence"]},
    ]
    schedules = [
        {"name": "daily_source_scan_schedule", "default_enabled": False},
        {"name": "priority_asset_refresh_schedule", "default_enabled": False},
        {"name": "nightly_quality_schedule", "default_enabled": False},
        {"name": "daily_search_refresh_schedule", "default_enabled": False},
        {"name": "weekly_maintenance_schedule", "default_enabled": False},
    ]
    sensors = [
        {"name": "report_request_sensor", "cursor_store": "Dagster state", "request_reader": "P05.PendingReportRequestService", "run_key": "sha256(report_id + request_hash)", "state_transitions": "signed P20 callbacks to P05"},
        {"name": "stale_asset_sensor", "cursor_store": "Dagster state", "idempotency_store": "P04"},
        {"name": "reconciliation_sensor", "cursor_store": "Dagster state", "idempotency_store": "P04"},
    ]
    pools = [
        {"name": "http_host/<normalized-host>", "limit": "HostPolicy"},
        {"name": "cpu_parser", "limit": "VPS profile"},
        {"name": "catalog_writer", "limit": 1},
        {"name": "ducklake_writer", "limit": 1},
        {"name": "lance_writer", "limit": 1},
        {"name": "report_renderer", "limit": 1},
        {"name": "openai_agent", "limit": 2},
    ]
    tags = [
        "cpdi/release_id",
        "cpdi/package_id",
        "cpdi/trace_id",
        "cpdi/request_id",
        "cpdi/source_system_id",
        "cpdi/asset_id",
        "cpdi/revision_id",
        "cpdi/report_id",
        "cpdi/idempotency_key_hash",
    ]
    return {
        "schema_version": "1.0",
        "source_of_truth": "PUBLIC_INTERFACES.md#20-p21-dagster-interface",
        "definition_owner": "P21",
        "public_factory": "build_definitions(resources: OrchestrationResources) -> dagster.Definitions",
        "source_descriptor": "SourceOrchestrationDescriptor",
        "source_descriptor_producers": ["P09", "P10", "P11", "P12"],
        "asset_count": len(assets),
        "assets": assets,
        "jobs": jobs,
        "schedules": schedules,
        "sensors": sensors,
        "concurrency_pools": pools,
        "required_run_tags": tags,
        "secrets_or_raw_idempotency_in_tags": False,
    }


def build_runtime_registry() -> dict[str, Any]:
    return {
        "schema_version": "1.0",
        "source_of_truth": "ARCHITECTURE.md and PUBLIC_INTERFACES.md#21-p22-runtime-operations-interface",
        "launch_profile": {
            "hosting": "one Hetzner VPS plus private Hetzner Object Storage",
            "frontend": "Vercel",
            "edge_mode": "direct",
            "cloudflare_configuration_retained": True,
            "litestream_enabled": True,
            "off_host_mutable_state_recovery_claim": False,
            "classification": "single-node production release candidate",
        },
        "component_roles": {
            "Cloudflare": "edge: DNS/CDN/WAF/TLS/origin shielding after activation",
            "Nginx": "public reverse proxy and direct-mode TLS termination",
            "FastAPI": "application and API boundary",
            "Dagster": "orchestration",
            "Polars": "ingestion and deterministic tabular transforms",
            "PyArrow": "Arrow/Parquet/GeoParquet/S3-compatible I/O",
            "DuckDB": "analytical compute",
            "DuckLake": "structured lake metadata/versioning",
            "Parquet/GeoParquet": "structured object-storage files",
            "Lance": "rebuildable document/FTS/vector search projection",
            "SQLite": "lightweight catalog/application/DuckLake/Dagster state",
            "Litestream": "continuous off-host replication and isolated restore for mutable SQLite state",
            "SQLGlot": "SQL AST validation and normalization",
            "OpenAI Agents SDK": "bounded reasoning over typed tools",
            "Jinja2": "deterministic HTML reporting",
            "WeasyPrint": "deterministic PDF rendering",
            "Hetzner": "compute and bulk object storage",
            "Tailscale": "private administration",
            "Docker Compose": "application process composition",
            "systemd": "boot ordering and lifecycle",
        },
        "native_host_services": ["nginx.service", "tailscaled.service", "cpdi-compose.service"],
        "compose_project": "cpdi",
        "compose_services": [
            {"name": "api", "role": "FastAPI/Uvicorn", "ports": ["8000/tcp internal or loopback only"], "public": False},
            {"name": "dagster-web", "role": "private Dagster UI", "ports": ["3000/tcp tailnet/private Nginx only"], "public": False},
            {"name": "dagster-daemon", "role": "schedules/sensors/queued-run coordination", "ports": [], "public": False},
            {"name": "dagster-code", "role": "single code location and run execution", "ports": ["gRPC compose-network only"], "public": False},
            {"name": "litestream", "role": "continuous off-host SQLite/Dagster-state replication", "ports": [], "public": False},
        ],
        "excluded_services": ["database server", "cache server", "message broker", "vector server", "analytical server"],
        "listeners": [
            {"listener": "Nginx 80", "exposure": "public direct mode only", "purpose": "redirect/ACME"},
            {"listener": "Nginx 443", "exposure": "public", "purpose": "API and approved downloads"},
            {"listener": "FastAPI 8000", "exposure": "loopback/compose only", "purpose": "Nginx upstream"},
            {"listener": "Dagster web 3000", "exposure": "Tailscale/private only", "purpose": "administration"},
            {"listener": "SSH", "exposure": "Tailscale only", "purpose": "host administration"},
        ],
        "edge_modes": {
            "direct": {
                "active_at_launch": True,
                "request_path": "user -> Nginx -> FastAPI",
                "tls": "publicly trusted certificate at Nginx",
            },
            "cloudflare": {
                "active_at_launch": False,
                "request_path": "user -> Cloudflare -> Nginx -> FastAPI",
                "activation_requires": ["DNS proxy", "WAF/rate rules", "origin certificate", "verified Cloudflare source ranges"],
                "application_contract_change": False,
            },
        },
        "frontend_path": "browser -> Vercel web application; browser -> api.<domain> -> edge -> Nginx -> FastAPI",
        "state": [
            {"path": "/srv/cpdi/state/catalog.sqlite", "writer": "P04 through Dagster", "readers": ["P20 through P04", "verification tools"]},
            {"path": "/srv/cpdi/state/app.sqlite", "writer": "P05 through FastAPI callbacks/routes only", "readers": ["P21 through P05 PendingReportRequestService"]},
            {"path": "/srv/cpdi/state/ducklake_catalog.sqlite", "writer": "P06 through Dagster, limit 1", "readers": ["P06 read services"]},
            {"path": "/srv/cpdi/state/dagster/", "writer": "Dagster services", "readers": ["Dagster services"]},
        ],
        "work_paths": [
            "/srv/cpdi/work/spool/",
            "/srv/cpdi/work/extracts/",
            "/srv/cpdi/work/parquet/",
            "/srv/cpdi/work/reports/",
        ],
        "cache_paths": ["/srv/cpdi/cache/duckdb/", "/srv/cpdi/cache/lance/"],
        "object_prefixes": OBJECT_PREFIXES,
        "ducklake_schemas": DUCKLAKE_SCHEMAS,
        "one_writer_rules": {
            "catalog.sqlite": {"owner": "P04", "limit": 1},
            "app.sqlite": {"owner": "P05", "limit": 1},
            "DuckLake": {"owner": "P06", "limit": 1},
            "Lance promotion": {"owner": "P16", "limit": 1},
            "Dagster state": {"owner": "P21", "limit": 1},
        },
        "dagster_concurrency": {
            "run_monitoring_enabled": True,
            "free_slots_after_run_end_seconds": 300,
            "cancelled_slot_reclamation_required": True,
        },
        "search_snapshot_storage": {
            "build_location": "run-scoped local directory",
            "remote_objects_per_version": ["manifest.json", "snapshot.tar.zst"],
            "public_request_path_reads_object_storage": False,
            "promotion_after_archive_readback": True,
        },
        "hetzner_capability_gate": {
            "required_before_production_writes": True,
            "operations": ["put", "stat", "range_read", "ordered_list", "multipart_upload", "idempotent_replay", "conflicting_overwrite_rejection", "staging_delete", "ducklake_fresh_process_round_trip"],
        },
        "backup": {
            "litestream_configuration_present": True,
            "litestream_enabled": True,
            "production_grade_recovery_status": "evidence-gated until off-host replication and isolated restore test pass",
        },
    }


def build_task_registry(package_registry: dict[str, Any]) -> dict[str, Any]:
    text = read_text("IMPLEMENTATION_PLAN.md")
    package_by_id = {item["id"]: item for item in package_registry["packages"]}
    tasks: list[dict[str, Any]] = []
    previous_by_package: dict[str, str] = {}
    pattern = re.compile(r"^\| (P\d{2}-T\d{2}) \| (.*?) \| `(.*?)` \|$", re.M)
    for match in pattern.finditer(text):
        task_id, objective, verify = match.groups()
        package_id = task_id[:3]
        package = package_by_id[package_id]
        dependencies = []
        if package_id in previous_by_package:
            dependencies.append(previous_by_package[package_id])
        tasks.append(
            {
                "task_id": task_id,
                "package_id": package_id,
                "sequence": int(task_id[-2:]),
                "objective": objective,
                "depends_on_tasks": dependencies,
                "depends_on_packages": package["depends_on"],
                "allowed_paths": package["owner_paths"],
                "required_contracts": [
                    "PACKAGE_CONTRACTS.md",
                    "PUBLIC_INTERFACES.md",
                    "INTERFACE_DTOS.md",
                    "TYPE_REGISTRY.json",
                    "INTERFACE_REGISTRY.json",
                ],
                "verify_command": verify,
                "verification_artifact": package["verification_artifact"],
                "handoff_path": f"agent_tasks/handoffs/{task_id}.md",
                "live_network_default": False,
            }
        )
        previous_by_package[package_id] = task_id
    return {
        "schema_version": "1.0",
        "source_of_truth": "IMPLEMENTATION_PLAN.md",
        "dispatch_policy": "At most one active task per package; packages run only after all direct dependencies pass. Different ready packages may run in parallel.",
        "task_count": len(tasks),
        "tasks": tasks,
    }


def build_package_surface_registry(
    package_registry: dict[str, Any],
    interface_registry: dict[str, Any],
    type_registry: dict[str, Any],
    task_registry: dict[str, Any],
) -> dict[str, Any]:
    package_by_id = {item["id"]: item for item in package_registry["packages"]}
    reverse_dependencies: dict[str, list[str]] = defaultdict(list)
    for package in package_registry["packages"]:
        for dependency in package["depends_on"]:
            reverse_dependencies[dependency].append(package["id"])

    def dependency_closure(package_id: str) -> list[str]:
        seen: set[str] = set()
        stack = list(package_by_id[package_id]["depends_on"])
        while stack:
            dependency = stack.pop()
            if dependency in seen:
                continue
            seen.add(dependency)
            stack.extend(package_by_id[dependency]["depends_on"])
        return sorted(seen)

    symbols_by_owner: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for symbol in type_registry["symbols"]:
        symbols_by_owner[symbol["owner"]].append(
            {
                "symbol": symbol["symbol"],
                "kind": symbol["kind"],
                "source": symbol["source"],
                "line": symbol["line"],
                "definition_sha256": symbol["definition_sha256"],
                "methods": symbol["methods"],
                "fields": symbol["fields"],
            }
        )

    produced: dict[str, list[str]] = defaultdict(list)
    consumed: dict[str, list[str]] = defaultdict(list)
    for interface in interface_registry["interfaces"]:
        for producer in interface["producers"]:
            if producer in package_by_id:
                produced[producer].append(interface["id"])
        for consumer in interface["consumers"]:
            if consumer in package_by_id:
                consumed[consumer].append(interface["id"])

    tasks_by_package: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for task in task_registry["tasks"]:
        tasks_by_package[task["package_id"]].append(
            {
                "task_id": task["task_id"],
                "sequence": task["sequence"],
                "objective": task["objective"],
                "depends_on_tasks": task["depends_on_tasks"],
                "verify_command": task["verify_command"],
                "handoff_path": task["handoff_path"],
            }
        )

    packages = []
    for package in package_registry["packages"]:
        package_id = package["id"]
        packages.append(
            {
                "package_id": package_id,
                "name": package["name"],
                "display_name": package["display_name"],
                "contract_version": package["contract_version"],
                "depends_on": package["depends_on"],
                "transitive_dependencies": dependency_closure(package_id),
                "direct_consumers": sorted(reverse_dependencies[package_id]),
                "owner_paths": package["owner_paths"],
                "allowed_network": package["allowed_network"],
                "default_live_network": package["default_live_network"],
                "declared_state_writes": package["declared_state_writes"],
                "interfaces_produced": sorted(produced[package_id]),
                "interfaces_consumed": sorted(consumed[package_id]),
                "public_symbols": sorted(symbols_by_owner[package_id], key=lambda item: item["symbol"]),
                "tasks": sorted(tasks_by_package[package_id], key=lambda item: item["sequence"]),
                "verify_command": package["verify_command"],
                "verification_artifact": package["verification_artifact"],
                "handoff_path": package["handoff_path"],
            }
        )

    return {
        "schema_version": "1.0",
        "source_of_truth": [
            "PACKAGE_REGISTRY.json",
            "INTERFACE_REGISTRY.json",
            "TYPE_REGISTRY.json",
            "TASK_REGISTRY.json",
        ],
        "dispatch_rule": "One active task per package; only the next sequential task is eligible after direct package dependencies pass.",
        "package_count": len(packages),
        "public_symbol_count": sum(len(item["public_symbols"]) for item in packages),
        "task_count": sum(len(item["tasks"]) for item in packages),
        "packages": packages,
    }


def extract_contract_type_tokens(value: Any) -> set[str]:
    tokens: set[str] = set()
    if value is None:
        return tokens
    if isinstance(value, dict):
        for item in value.values():
            tokens.update(extract_contract_type_tokens(item))
        return tokens
    if isinstance(value, list):
        for item in value:
            tokens.update(extract_contract_type_tokens(item))
        return tokens
    if not isinstance(value, str):
        return tokens
    for token in re.findall(r"\b[A-Z][A-Za-z0-9_]*\b", value):
        if token not in {"None", "CPDI", "ETag"}:
            tokens.add(token)
    return tokens


def package_dependency_closure(package_registry: dict[str, Any], package_id: str) -> set[str]:
    package_by_id = {item["id"]: item for item in package_registry["packages"]}
    seen: set[str] = set()
    stack = list(package_by_id[package_id]["depends_on"])
    while stack:
        dependency = stack.pop()
        if dependency in seen:
            continue
        seen.add(dependency)
        stack.extend(package_by_id[dependency]["depends_on"])
    return seen


def package_card_dependencies() -> dict[str, list[str]]:
    text = read_text("PACKAGE_CONTRACTS.md")
    result: dict[str, list[str]] = {}
    cards = list(re.finditer(r"^## (P\d{2})\b", text, re.M))
    for index, match in enumerate(cards):
        package_id = match.group(1)
        stop = cards[index + 1].start() if index + 1 < len(cards) else len(text)
        section = text[match.start():stop]
        dep_match = re.search(r"\*\*Dependencies:\*\* ([^.]+)\.", section)
        if not dep_match:
            continue
        raw = dep_match.group(1).strip()
        if raw == "none":
            deps: list[str] = []
        elif raw == "all packages":
            deps = [item for item in PACKAGE_IDS if item != package_id]
        else:
            deps = []
            for token in [piece.strip() for piece in raw.split(",")]:
                range_match = re.fullmatch(r"P(\d{2})[–-]P?(\d{2})", token)
                if range_match:
                    start, end = map(int, range_match.groups())
                    deps.extend(f"P{i:02d}" for i in range(start, end + 1))
                elif re.fullmatch(r"P\d{2}", token):
                    deps.append(token)
        result[package_id] = deps
    return result


def topological_order(package_registry: dict[str, Any]) -> tuple[list[str], list[str]]:
    deps = {item["id"]: set(item["depends_on"]) for item in package_registry["packages"]}
    reverse: dict[str, set[str]] = defaultdict(set)
    indegree = {key: len(value) for key, value in deps.items()}
    for node, node_deps in deps.items():
        for dep in node_deps:
            reverse[dep].add(node)
    queue = deque(sorted(node for node, degree in indegree.items() if degree == 0))
    order: list[str] = []
    while queue:
        node = queue.popleft()
        order.append(node)
        for child in sorted(reverse[node]):
            indegree[child] -= 1
            if indegree[child] == 0:
                queue.append(child)
    cycle_nodes = sorted(node for node, degree in indegree.items() if degree)
    return order, cycle_nodes


def normalized_owner_root(pattern: str) -> tuple[str, bool]:
    value = pattern.lstrip("/")
    if value.endswith("/**"):
        return value[:-3].rstrip("/"), True
    wildcard = min([pos for pos in (value.find("*"), value.find("?"), value.find("[")) if pos >= 0], default=-1)
    if wildcard >= 0:
        return value[:wildcard].rstrip("/"), False
    return value.rstrip("/"), False


def owner_overlaps(package_registry: dict[str, Any]) -> list[dict[str, str]]:
    entries: list[tuple[str, str, str, bool]] = []
    for package in package_registry["packages"]:
        for pattern in package["owner_paths"]:
            root, recursive = normalized_owner_root(pattern)
            entries.append((package["id"], pattern, root, recursive))
    overlaps: list[dict[str, str]] = []
    for i, (left_id, left_pattern, left_root, left_recursive) in enumerate(entries):
        for right_id, right_pattern, right_root, right_recursive in entries[i + 1 :]:
            if left_id == right_id:
                continue
            exact = left_pattern == right_pattern
            left_contains = left_recursive and (right_root == left_root or right_root.startswith(left_root + "/"))
            right_contains = right_recursive and (left_root == right_root or left_root.startswith(right_root + "/"))
            if exact or left_contains or right_contains:
                overlaps.append(
                    {
                        "left_package": left_id,
                        "left_path": left_pattern,
                        "right_package": right_id,
                        "right_path": right_pattern,
                    }
                )
    return overlaps


def extract_mermaid_edges() -> set[tuple[str, str]]:
    text = read_text("PACKAGE_CONTRACTS.md")
    match = re.search(r"```mermaid\ngraph TD\n(.*?)\n```", text, re.S)
    if not match:
        return set()
    return set(re.findall(r"^\s*(P\d{2}) --> (P\d{2})\s*$", match.group(1), re.M))


def markdown_fence_errors() -> list[dict[str, Any]]:
    errors = []
    for path in sorted(ROOT.glob("*.md")):
        count = sum(1 for line in path.read_text(encoding="utf-8").splitlines() if line.startswith("```"))
        if count % 2:
            errors.append({"file": path.name, "fence_count": count})
    return errors


def acceptance_id_duplicates() -> list[str]:
    text = read_text("ACCEPTANCE_TESTS.md")
    ids = re.findall(r"^\| ([A-Z]{2,8}-\d{3}) \|", text, re.M)
    ids.extend(re.findall(r"^## ([A-Z]{2,8}-\d{2,3})\b", text, re.M))
    counts: dict[str, int] = defaultdict(int)
    for item in ids:
        counts[item] += 1
    return sorted(item for item, count in counts.items() if count > 1)


def validate(
    package_registry: dict[str, Any],
    interface_registry: dict[str, Any],
    type_registry: dict[str, Any],
    api_registry: dict[str, Any],
    orchestration_registry: dict[str, Any],
    runtime_registry: dict[str, Any],
    task_registry: dict[str, Any],
    package_surface_registry: dict[str, Any],
) -> dict[str, Any]:
    checks: list[dict[str, Any]] = []

    def add(check_id: str, passed: bool, detail: Any) -> None:
        checks.append({"id": check_id, "status": "pass" if passed else "fail", "detail": detail})

    ids = [item["id"] for item in package_registry["packages"]]
    add("packages.exact_ids", ids == PACKAGE_IDS, {"actual": ids})
    order, cycles = topological_order(package_registry)
    add("packages.acyclic", not cycles and len(order) == 26, {"topological_order": order, "cycle_nodes": cycles})
    missing_dependencies = sorted(
        {dep for item in package_registry["packages"] for dep in item["depends_on"] if dep not in ids}
    )
    add("packages.dependencies_exist", not missing_dependencies, missing_dependencies)
    overlaps = owner_overlaps(package_registry)
    add("packages.owner_paths_exclusive", not overlaps, overlaps)

    p25 = next(item for item in package_registry["packages"] if item["id"] == "P25")
    producer_composition_paths = {
        "/apps/api/src/cpdi_api/app.py",
        "/apps/dagster/src/cpdi_orchestration/definitions.py",
        "/apps/api/**",
        "/apps/dagster/**",
    }
    add(
        "packages.p25_never_owns_producer_composition",
        not producer_composition_paths.intersection(p25["owner_paths"]),
        {"p25_owner_paths": p25["owner_paths"]},
    )

    cards = package_card_dependencies()
    dependency_mismatches = []
    for package in package_registry["packages"]:
        if package["id"] not in cards:
            dependency_mismatches.append({"package": package["id"], "reason": "missing package-card dependencies"})
            continue
        if cards[package["id"]] != package["depends_on"]:
            dependency_mismatches.append(
                {
                    "package": package["id"],
                    "card": cards[package["id"]],
                    "registry": package["depends_on"],
                }
            )
    add("packages.card_dependencies_match_registry", not dependency_mismatches, dependency_mismatches)

    expected_edges = {
        (dep, package["id"])
        for package in package_registry["packages"]
        for dep in package["depends_on"]
    }
    actual_edges = extract_mermaid_edges()
    add(
        "packages.mermaid_matches_registry",
        expected_edges == actual_edges,
        {
            "missing": sorted(expected_edges - actual_edges),
            "extra": sorted(actual_edges - expected_edges),
        },
    )

    add("types.resolve_once", type_registry["counts"]["duplicates"] == 0 and type_registry["counts"]["unresolved"] == 0, type_registry["counts"])
    symbol_by_name = {item["symbol"]: item for item in type_registry["symbols"]}
    shared_protocol_owners = {
        name: symbol_by_name.get(name, {}).get("owner")
        for name in ("StructuredLogger", "HealthContributor", "HealthService")
    }
    add(
        "types.shared_logging_health_owned_by_p01",
        all(owner == "P01" for owner in shared_protocol_owners.values()),
        shared_protocol_owners,
    )
    orchestration_resources = symbol_by_name.get("OrchestrationResources", {})
    orchestration_fields = set(orchestration_resources.get("fields", []))
    add(
        "types.p21_application_state_is_read_only_facade",
        {"pending_reports", "report_callbacks"}.issubset(orchestration_fields)
        and "application_state" not in orchestration_fields
        and "P05" in next(item for item in package_registry["packages"] if item["id"] == "P21")["depends_on"],
        {"fields": sorted(orchestration_fields)},
    )

    route_keys = [(item["method"], item["path"]) for item in api_registry["routes"]]
    add("api.routes_unique", len(route_keys) == len(set(route_keys)), {"route_count": len(route_keys)})
    add("api.internal_not_public_openapi", all(item["openapi"] is False for item in api_registry["routes"] if item["exposure"].startswith("internal")), None)

    route_type_errors = []
    service_method_errors = []
    p20_dependencies = package_dependency_closure(package_registry, "P20") | {"P20"}
    service_owner_errors = []
    body_identity_errors = []
    server_owned_fields = {"principal_id", "tenant_id", "trace_id", "request_id", "idempotency_key"}
    for route_item in api_registry["routes"]:
        request_contract_surface = {
            "path": route_item["request"].get("path", []),
            "query": route_item["request"].get("query", []),
            "body": route_item["request"].get("body"),
        }
        referenced_types = extract_contract_type_tokens(request_contract_surface) | extract_contract_type_tokens(route_item["response"])
        missing = sorted(name for name in referenced_types if name not in symbol_by_name)
        if missing:
            route_type_errors.append({"route": route_item["id"], "missing": missing})
        protocol_name, method_name = route_item["service"].split(".", 1)
        protocol = symbol_by_name.get(protocol_name)
        if not protocol or method_name not in protocol.get("methods", []):
            service_method_errors.append(
                {
                    "route": route_item["id"],
                    "service": route_item["service"],
                    "known_methods": [] if not protocol else protocol.get("methods", []),
                }
            )
        if route_item["service_owner"] not in p20_dependencies:
            service_owner_errors.append({"route": route_item["id"], "owner": route_item["service_owner"]})
        body = route_item["request"].get("body")
        if route_item["exposure"] == "public" and isinstance(body, str) and body in symbol_by_name:
            forbidden = sorted(server_owned_fields.intersection(symbol_by_name[body].get("fields", [])))
            if forbidden:
                body_identity_errors.append({"route": route_item["id"], "body": body, "fields": forbidden})
    add("api.referenced_types_resolve", not route_type_errors, route_type_errors)
    add("api.service_methods_resolve", not service_method_errors, service_method_errors)
    add("api.service_owners_are_p20_dependencies", not service_owner_errors, service_owner_errors)
    add("api.public_bodies_exclude_server_identity", not body_identity_errors, body_identity_errors)

    orchestration_names = {
        "assets": [item["key"] for item in orchestration_registry["assets"]],
        "jobs": [item["name"] for item in orchestration_registry["jobs"]],
        "schedules": [item["name"] for item in orchestration_registry["schedules"]],
        "sensors": [item["name"] for item in orchestration_registry["sensors"]],
    }
    add("orchestration.names_unique", all(len(values) == len(set(values)) for values in orchestration_names.values()), orchestration_names)
    asset_keys = set(orchestration_names["assets"])
    pool_names = {item["name"] for item in orchestration_registry["concurrency_pools"]}
    missing_upstreams = [
        {"asset": asset["key"], "upstream": upstream}
        for asset in orchestration_registry["assets"]
        for upstream in asset["upstream"]
        if upstream not in asset_keys
    ]
    missing_job_assets = [
        {"job": job["name"], "asset": asset}
        for job in orchestration_registry["jobs"]
        for asset in job["assets"]
        if asset not in asset_keys
    ]
    missing_pools = [
        {"asset": asset["key"], "pool": asset["pool"]}
        for asset in orchestration_registry["assets"]
        if asset["pool"] is not None and asset["pool"] not in pool_names
    ]
    bad_domain_owners = [
        {"asset": asset["key"], "owner": owner}
        for asset in orchestration_registry["assets"]
        for owner in asset["domain_owners"]
        if owner not in ids
    ]
    add("orchestration.upstreams_exist", not missing_upstreams, missing_upstreams)
    add("orchestration.jobs_reference_assets", not missing_job_assets, missing_job_assets)
    add("orchestration.asset_pools_exist", not missing_pools, missing_pools)
    add("orchestration.domain_owners_exist", not bad_domain_owners, bad_domain_owners)
    add("runtime.compose_services_exact", [item["name"] for item in runtime_registry["compose_services"]] == COMPOSE_SERVICES, [item["name"] for item in runtime_registry["compose_services"]])
    add("runtime.ducklake_schemas_exact", runtime_registry["ducklake_schemas"] == DUCKLAKE_SCHEMAS, runtime_registry["ducklake_schemas"])
    add("runtime.object_prefixes_exact", runtime_registry["object_prefixes"] == OBJECT_PREFIXES, runtime_registry["object_prefixes"])
    add(
        "runtime.recovery_claim_evidence_gated",
        runtime_registry["backup"]["litestream_enabled"] is True
        and runtime_registry["launch_profile"]["litestream_enabled"] is True
        and runtime_registry["launch_profile"]["off_host_mutable_state_recovery_claim"] is False,
        runtime_registry["backup"],
    )
    add(
        "runtime.dagster_cancelled_slots_released",
        runtime_registry["dagster_concurrency"] == {
            "run_monitoring_enabled": True,
            "free_slots_after_run_end_seconds": 300,
            "cancelled_slot_reclamation_required": True,
        },
        runtime_registry["dagster_concurrency"],
    )
    add(
        "runtime.lance_snapshot_archive",
        runtime_registry["search_snapshot_storage"]["remote_objects_per_version"] == ["manifest.json", "snapshot.tar.zst"]
        and runtime_registry["search_snapshot_storage"]["public_request_path_reads_object_storage"] is False
        and runtime_registry["search_snapshot_storage"]["promotion_after_archive_readback"] is True,
        runtime_registry["search_snapshot_storage"],
    )
    add(
        "runtime.hetzner_capability_gate",
        runtime_registry["hetzner_capability_gate"]["required_before_production_writes"] is True
        and "ducklake_fresh_process_round_trip" in runtime_registry["hetzner_capability_gate"]["operations"],
        runtime_registry["hetzner_capability_gate"],
    )

    task_ids = [item["task_id"] for item in task_registry["tasks"]]
    task_packages = sorted({item["package_id"] for item in task_registry["tasks"]})
    add("tasks.unique", len(task_ids) == len(set(task_ids)), {"task_count": len(task_ids)})
    add("tasks.cover_all_packages", task_packages == PACKAGE_IDS, task_packages)
    task_bad_paths = [item["task_id"] for item in task_registry["tasks"] if not item["allowed_paths"]]
    add("tasks.have_exclusive_paths", not task_bad_paths, task_bad_paths)
    task_id_set = set(task_ids)
    missing_task_dependencies = [
        {"task": item["task_id"], "dependency": dependency}
        for item in task_registry["tasks"]
        for dependency in item["depends_on_tasks"]
        if dependency not in task_id_set
    ]
    add("tasks.dependencies_exist", not missing_task_dependencies, missing_task_dependencies)
    tasks_by_package: dict[str, list[dict[str, Any]]] = defaultdict(list)
    package_by_id = {item["id"]: item for item in package_registry["packages"]}
    for item in task_registry["tasks"]:
        tasks_by_package[item["package_id"]].append(item)
    sequence_errors = []
    path_errors = []
    verify_errors = []
    for package_id, package_tasks in tasks_by_package.items():
        ordered = sorted(package_tasks, key=lambda item: item["sequence"])
        actual_sequence = [item["sequence"] for item in ordered]
        expected_sequence = list(range(1, len(ordered) + 1))
        if actual_sequence != expected_sequence:
            sequence_errors.append({"package": package_id, "actual": actual_sequence, "expected": expected_sequence})
        for index, item in enumerate(ordered):
            expected_predecessor = [] if index == 0 else [ordered[index - 1]["task_id"]]
            if item["depends_on_tasks"] != expected_predecessor:
                sequence_errors.append(
                    {"task": item["task_id"], "actual_predecessor": item["depends_on_tasks"], "expected": expected_predecessor}
                )
            if item["allowed_paths"] != package_by_id[package_id]["owner_paths"]:
                path_errors.append({"task": item["task_id"], "paths": item["allowed_paths"]})
            if item["verify_command"] != package_by_id[package_id]["verify_command"]:
                verify_errors.append({"task": item["task_id"], "verify": item["verify_command"]})
    add("tasks.sequential_within_package", not sequence_errors, sequence_errors)
    add("tasks.paths_match_package_owner", not path_errors, path_errors)
    add("tasks.verify_matches_package", not verify_errors, verify_errors)

    interface_package_errors = []
    for item in interface_registry["interfaces"]:
        for field in ("producers", "consumers"):
            for value in item[field]:
                if re.fullmatch(r"P\d{2}", value) and value not in PACKAGE_IDS:
                    interface_package_errors.append({"interface": item["id"], "field": field, "package": value})
    add("interfaces.package_references_exist", not interface_package_errors, interface_package_errors)
    interface_dependency_errors = []
    for interface in interface_registry["interfaces"]:
        producers = [value for value in interface["producers"] if value in ids]
        for consumer in [value for value in interface["consumers"] if value in ids]:
            reachable = package_dependency_closure(package_registry, consumer) | {consumer}
            if producers and not any(producer in reachable for producer in producers):
                interface_dependency_errors.append(
                    {"interface": interface["id"], "consumer": consumer, "producers": producers}
                )
    add("interfaces.consumers_reach_a_producer", not interface_dependency_errors, interface_dependency_errors)

    surface_packages = [item["package_id"] for item in package_surface_registry["packages"]]
    surface_task_count = sum(len(item["tasks"]) for item in package_surface_registry["packages"])
    surface_symbol_count = sum(len(item["public_symbols"]) for item in package_surface_registry["packages"])
    add(
        "surface.complete",
        surface_packages == PACKAGE_IDS
        and surface_task_count == task_registry["task_count"]
        and surface_symbol_count == type_registry["counts"]["symbols"],
        {
            "packages": len(surface_packages),
            "tasks": surface_task_count,
            "symbols": surface_symbol_count,
        },
    )

    all_markdown = "\n".join(path.read_text(encoding="utf-8") for path in ROOT.glob("*.md"))
    legacy = sorted(set(match.group(0) for match in LEGACY_PATTERN.finditer(all_markdown)))
    framing = sorted(set(match.group(0) for match in FORBIDDEN_FRAMING_PATTERN.finditer(all_markdown)))
    add("native_stack.no_legacy_platform_terms", not legacy, legacy)
    add("native_stack.single_native_architecture", not framing, framing)
    add("markdown.fences_balanced", not markdown_fence_errors(), markdown_fence_errors())
    duplicates = acceptance_id_duplicates()
    add("acceptance.ids_unique", not duplicates, duplicates)
    acceptance_text = read_text("ACCEPTANCE_TESTS.md")
    required_registry_tests = {f"ARC-{index:03d}" for index in range(21, 26)}
    present_registry_tests = set(re.findall(r"^\| (ARC-\d{3}) \|", acceptance_text, re.M))
    add(
        "acceptance.registry_gates_present",
        required_registry_tests.issubset(present_registry_tests),
        {"missing": sorted(required_registry_tests - present_registry_tests)},
    )

    public_text = read_text("PUBLIC_INTERFACES.md")
    add(
        "public.p25_verifies_without_editing_composition",
        "P25 never patches those producer-owned paths" in public_text,
        None,
    )
    found_tools = re.findall(r"^(catalog_search|catalog_get_asset|document_search|metric_run|analytics_query|report_prepare_draft)\(", public_text, re.M)
    first_registry = found_tools[:6]
    add("agent.tools_exact", first_registry == TOOLS, first_registry)
    agent_settings = symbol_by_name.get("AgentSettings", {})
    add(
        "agent.traces_exclude_sensitive_data",
        "trace_include_sensitive_data" in agent_settings.get("fields", [])
        and "trace_include_sensitive_data=False" in public_text,
        {"fields": agent_settings.get("fields", [])},
    )

    passed = all(item["status"] == "pass" for item in checks)
    return {
        "schema_version": "1.0",
        "status": "pass" if passed else "fail",
        "check_count": len(checks),
        "pass_count": sum(item["status"] == "pass" for item in checks),
        "fail_count": sum(item["status"] == "fail" for item in checks),
        "checks": checks,
    }


def build_all() -> dict[str, str]:
    package_registry = json.loads(read_text("PACKAGE_REGISTRY.json"))
    interface_registry = json.loads(read_text("INTERFACE_REGISTRY.json"))
    type_registry = build_type_registry()
    api_registry = build_api_route_registry()
    orchestration_registry = build_orchestration_registry()
    runtime_registry = build_runtime_registry()
    task_registry = build_task_registry(package_registry)
    package_surface_registry = build_package_surface_registry(
        package_registry,
        interface_registry,
        type_registry,
        task_registry,
    )
    validation = validate(
        package_registry,
        interface_registry,
        type_registry,
        api_registry,
        orchestration_registry,
        runtime_registry,
        task_registry,
        package_surface_registry,
    )
    return {
        "TYPE_REGISTRY.json": canonical_json(type_registry),
        "API_ROUTE_REGISTRY.json": canonical_json(api_registry),
        "ORCHESTRATION_REGISTRY.json": canonical_json(orchestration_registry),
        "RUNTIME_REGISTRY.json": canonical_json(runtime_registry),
        "TASK_REGISTRY.json": canonical_json(task_registry),
        "PACKAGE_SURFACE_REGISTRY.json": canonical_json(package_surface_registry),
        "SPEC_VALIDATION.json": canonical_json(validation),
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--write", action="store_true")
    mode.add_argument("--check", action="store_true")
    args = parser.parse_args()

    generated = build_all()
    mismatches: list[str] = []
    for name, content in generated.items():
        path = ROOT / name
        if args.write:
            path.write_text(content, encoding="utf-8")
        elif not path.exists() or path.read_text(encoding="utf-8") != content:
            mismatches.append(name)

    validation = json.loads(generated["SPEC_VALIDATION.json"])
    if validation["status"] != "pass":
        print(canonical_json(validation), file=sys.stderr)
        return 1
    if mismatches:
        print("Generated registry drift: " + ", ".join(mismatches), file=sys.stderr)
        return 1
    print(
        f"spec validation passed: {validation['pass_count']}/{validation['check_count']} checks; "
        f"{json.loads(generated['TYPE_REGISTRY.json'])['counts']['symbols']} types; "
        f"{json.loads(generated['API_ROUTE_REGISTRY.json'])['route_count']} routes; "
        f"{json.loads(generated['TASK_REGISTRY.json'])['task_count']} tasks"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
