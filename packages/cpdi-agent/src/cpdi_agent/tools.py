"""Exactly six strict, typed service tools; no persistence or network access."""

from __future__ import annotations

import asyncio
import copy
from dataclasses import dataclass
from typing import Any

from agents.strict_schema import ensure_strict_json_schema
from pydantic import BaseModel, ValidationError

from cpdi_agent.models import ToolServices
from cpdi_contracts import (
    AgentContext,
    AnalyticalQueryRequest,
    AssetDetail,
    CatalogAssetDetailOptions,
    CatalogSearchRequest,
    CatalogSearchResult,
    ContractViolation,
    DependencyUnavailable,
    EvidenceRef,
    GetAssetRequest,
    JsonObject,
    JsonValue,
    MetricRequest,
    MetricResult,
    PolicyRejected,
    QueryLimits,
    ReadContext,
    ReportDraftRequest,
    ReportDraftResult,
    SearchRequest,
    SearchResponse,
    ToolEnvelope,
    canonical_json_dumps,
)

TOOL_NAMES = (
    "catalog_search",
    "catalog_get_asset",
    "document_search",
    "metric_run",
    "analytics_query",
    "report_prepare_draft",
)
MAX_TOOL_OUTPUT_BYTES = 5_500_000
DYNAMIC_PARAMETER_TOOLS = frozenset({"metric_run", "analytics_query", "report_prepare_draft"})

PARAMETER_VALUE_SCHEMA: JsonObject = {
    "anyOf": [
        {"type": "string"},
        {"type": "integer"},
        {"type": "number"},
        {"type": "boolean"},
        {"type": "null"},
        {
            "type": "array",
            "items": {
                "anyOf": [
                    {"type": "string"},
                    {"type": "integer"},
                    {"type": "number"},
                    {"type": "boolean"},
                ]
            },
        },
    ]
}


def _inline_refs(value: Any, definitions: dict[str, Any]) -> Any:
    if isinstance(value, dict):
        if set(value) == {"$ref"}:
            prefix = "#/$defs/"
            reference = str(value["$ref"])
            if not reference.startswith(prefix):
                raise ValueError("AGENT_TOOL_SCHEMA_REF_INVALID")
            return _inline_refs(
                copy.deepcopy(definitions[reference.removeprefix(prefix)]), definitions
            )
        return {
            key: _inline_refs(item, definitions) for key, item in value.items() if key != "$defs"
        }
    if isinstance(value, list):
        return [_inline_refs(item, definitions) for item in value]
    return value


def _sdk_schema(name: str, model: type[BaseModel]) -> JsonObject:
    schema = model.model_json_schema(mode="validation")
    if name in DYNAMIC_PARAMETER_TOOLS:
        schema["properties"]["parameters"] = {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "properties": {
                    "name": {"type": "string", "minLength": 1, "maxLength": 200},
                    "value": PARAMETER_VALUE_SCHEMA,
                },
                "required": ["name", "value"],
            },
        }
    definitions = schema.get("$defs", {})
    inlined = _inline_refs(schema, definitions)
    return ensure_strict_json_schema(inlined, _reject_open_objects=True)  # type: ignore[return-value]


def _normalize_parameters(name: str, payload: JsonObject) -> JsonObject:
    if name not in DYNAMIC_PARAMETER_TOOLS or not isinstance(payload.get("parameters"), list):
        return payload
    normalized = dict(payload)
    parameters: dict[str, JsonValue] = {}
    for item in payload["parameters"]:
        if not isinstance(item, dict) or set(item) != {"name", "value"}:
            raise PolicyRejected(
                "Agent tool parameters are invalid.", code="AGENT_TOOL_INPUT_INVALID"
            )
        key = item["name"]
        if not isinstance(key, str) or key in parameters:
            raise PolicyRejected(
                "Agent tool parameters are invalid.", code="AGENT_TOOL_INPUT_INVALID"
            )
        parameters[key] = item["value"]
    normalized["parameters"] = parameters
    return normalized


@dataclass(frozen=True, slots=True)
class ToolDefinition:
    name: str
    description: str
    request_model: type[BaseModel]


DEFINITIONS = (
    ToolDefinition(
        "catalog_search",
        "Search the approved public-data catalog. Returns typed assets and evidence.",
        CatalogSearchRequest,
    ),
    ToolDefinition(
        "catalog_get_asset",
        "Get one catalog asset with approved schema, quality, and evidence details.",
        GetAssetRequest,
    ),
    ToolDefinition(
        "document_search",
        "Search the promoted document index with access filters applied before ranking.",
        SearchRequest,
    ),
    ToolDefinition(
        "metric_run",
        "Run a registered, versioned metric and return its evidence-bound result.",
        MetricRequest,
    ),
    ToolDefinition(
        "analytics_query",
        "Run a bounded analytical query through the P17 SQL policy service.",
        AnalyticalQueryRequest,
    ),
    ToolDefinition(
        "report_prepare_draft",
        "Prepare an evidence-gated report draft; this never releases or publishes it.",
        ReportDraftRequest,
    ),
)


def _read_context(context: AgentContext) -> ReadContext:
    return ReadContext(
        trace_id=f"agent-{context.agent_run_id}",
        principal_id=context.principal_id,
        tenant_id=context.tenant_id,
        purpose_code=context.purpose_code,
    )


def _evidence(name: str, result: BaseModel) -> list[EvidenceRef]:
    if name == "catalog_search":
        typed = CatalogSearchResult.model_validate(result)
        return [item for asset in typed.items for item in asset.evidence]
    if name == "catalog_get_asset":
        typed = AssetDetail.model_validate(result)
        return [
            *typed.evidence,
            *(item for assertion in typed.assertions for item in assertion.evidence),
        ]
    if name == "document_search":
        return [item.evidence for item in SearchResponse.model_validate(result).hits]
    if name == "metric_run":
        return MetricResult.model_validate(result).evidence
    if name == "analytics_query":
        return list(result.evidence)  # type: ignore[attr-defined]
    if name == "report_prepare_draft":
        return ReportDraftResult.model_validate(result).evidence
    raise AssertionError(name)


class AgentToolRegistry:
    def __init__(self, services: ToolServices) -> None:
        self._services = services
        self._definitions = {item.name: item for item in DEFINITIONS}
        if tuple(self._definitions) != TOOL_NAMES:
            raise ValueError("AGENT_TOOL_REGISTRY_INVALID")
        self._schemas: dict[str, JsonObject] = {}
        for name, definition in self._definitions.items():
            self._schemas[name] = _sdk_schema(name, definition.request_model)

    def names(self) -> tuple[str, ...]:
        return TOOL_NAMES

    def descriptions(self) -> dict[str, str]:
        return {item.name: item.description for item in DEFINITIONS}

    def json_schemas(self) -> dict[str, JsonObject]:
        return {name: dict(schema) for name, schema in self._schemas.items()}

    async def invoke(
        self, name: str, payload: JsonObject, context: AgentContext
    ) -> ToolEnvelope[JsonValue]:
        if name not in self._definitions:
            raise PolicyRejected("Agent tool is not registered.", code="AGENT_TOOL_NOT_FOUND")
        definition = self._definitions[name]
        payload = _normalize_parameters(name, payload)
        try:
            request = definition.request_model.model_validate(
                payload,
                strict=True,
                extra="forbid",
            )
        except ValidationError:
            raise PolicyRejected(
                "Agent tool input does not match its strict schema.",
                code="AGENT_TOOL_INPUT_INVALID",
            ) from None
        if name == "analytics_query":
            typed_query = AnalyticalQueryRequest.model_validate(request)
            max_rows = min(typed_query.limits.max_rows, context.max_query_rows)
            request = typed_query.model_copy(
                update={
                    "limits": QueryLimits(
                        max_rows=max_rows,
                        max_result_bytes=typed_query.limits.max_result_bytes,
                        timeout_seconds=typed_query.limits.timeout_seconds,
                        max_threads=typed_query.limits.max_threads,
                        memory_limit_mb=typed_query.limits.memory_limit_mb,
                    )
                }
            )
        read_context = _read_context(context)
        try:
            result = await asyncio.to_thread(self._call, name, request, read_context)
            data = result.model_dump(mode="json")
            if len(canonical_json_dumps(data).encode("utf-8")) > MAX_TOOL_OUTPUT_BYTES:
                raise PolicyRejected(
                    "Agent tool output exceeds the safe limit.",
                    code="AGENT_TOOL_OUTPUT_TOO_LARGE",
                )
            return ToolEnvelope[JsonValue](
                trace_id=read_context.trace_id,
                ok=True,
                data=data,
                evidence=_evidence(name, result),
                warnings=list(getattr(result, "warnings", [])),
            )
        except ContractViolation as error:
            return ToolEnvelope[JsonValue](
                trace_id=read_context.trace_id,
                ok=False,
                error=error.to_error_detail(),
            )
        except Exception:
            error = DependencyUnavailable(
                "Agent tool dependency failed.", code="AGENT_TOOL_DEPENDENCY_FAILED"
            )
            return ToolEnvelope[JsonValue](
                trace_id=read_context.trace_id,
                ok=False,
                error=error.to_error_detail(),
            )

    def _call(self, name: str, request: BaseModel, context: ReadContext) -> BaseModel:
        if name == "catalog_search":
            return self._services.catalog.search_assets(request, context)
        if name == "catalog_get_asset":
            typed = GetAssetRequest.model_validate(request)
            options = CatalogAssetDetailOptions(
                as_of=typed.as_of,
                include_schema=typed.include_schema,
                include_quality=typed.include_quality,
                include_distributions=typed.include_distributions,
            )
            return self._services.catalog.get_asset(typed.asset_id, options, context)
        if name == "document_search":
            return self._services.documents.search(request, context)
        if name == "metric_run":
            return self._services.metrics.run(request, context)
        if name == "analytics_query":
            return self._services.queries.execute(request, context)
        if name == "report_prepare_draft":
            return self._services.reports.prepare(request, context)
        raise AssertionError(name)


__all__ = ["DEFINITIONS", "TOOL_NAMES", "AgentToolRegistry", "ToolDefinition"]
