"""P19 runtime-only models and dependency protocols."""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from decimal import Decimal
from typing import Any, Protocol

from cpdi_contracts import (
    AgentContext,
    AgentDraft,
    AgentRunRequest,
    AgentRunResult,
    GuardrailDecision,
    JsonObject,
    JsonValue,
    RecordedToolCall,
    ToolEnvelope,
)


@dataclass(frozen=True, slots=True)
class AgentRuntimeLimits:
    model: str
    max_turns: int
    max_tool_calls: int
    max_query_rows: int
    request_timeout_seconds: int
    max_run_cost_usd: Decimal
    max_output_tokens: int = 2_000
    prompt_version: str = "cpdi-agent-r1-v1"

    @classmethod
    def from_settings(cls, settings: Any) -> AgentRuntimeLimits:
        if not settings.enabled or not settings.model:
            raise ValueError("AGENT_RUNTIME_DISABLED")
        if settings.trace_include_sensitive_data is not False:
            raise ValueError("AGENT_SENSITIVE_TRACING_FORBIDDEN")
        return cls(
            model=settings.model,
            max_turns=settings.max_turns,
            max_tool_calls=settings.max_tool_calls,
            max_query_rows=settings.max_query_rows,
            request_timeout_seconds=settings.request_timeout_seconds,
            max_run_cost_usd=settings.max_run_cost_usd,
        )


@dataclass(frozen=True, slots=True)
class ModelRunReceipt:
    draft: AgentDraft
    requests: int
    input_tokens: int
    output_tokens: int


@dataclass(frozen=True, slots=True)
class ValidatedDraft:
    status: str
    answer_markdown: str | None
    claims: list[Any]
    evidence: list[Any]
    caveats: list[str]
    unresolved_questions: list[str]


ToolInvoker = Callable[[str, JsonObject], Awaitable[ToolEnvelope[JsonValue]]]


class AgentModelRuntime(Protocol):
    async def run(
        self,
        request: AgentRunRequest,
        context: AgentContext,
        invoke_tool: ToolInvoker,
        schemas: Mapping[str, JsonObject],
    ) -> ModelRunReceipt: ...


class AgentAuditRecorder(Protocol):
    def start(
        self,
        request: AgentRunRequest,
        context: AgentContext,
        model: str,
        prompt_version: str,
    ) -> None: ...

    def record_tool(self, record: RecordedToolCall) -> None: ...

    def finish(self, result: AgentRunResult) -> None: ...

    def fail(self, safe_code: str) -> None: ...


class AgentToolRegistryProtocol(Protocol):
    def names(self) -> tuple[str, ...]: ...

    def json_schemas(self) -> Mapping[str, JsonObject]: ...

    async def invoke(
        self, name: str, payload: JsonObject, context: AgentContext
    ) -> ToolEnvelope[JsonValue]: ...


class AgentGuardrailsProtocol(Protocol):
    def preflight(self, request: AgentRunRequest, context: AgentContext) -> GuardrailDecision: ...

    def before_tool(
        self, tool_name: str, payload: JsonObject, context: AgentContext
    ) -> GuardrailDecision: ...


class TokenCostPolicy:
    def __init__(
        self,
        *,
        input_per_million_usd: Decimal,
        output_per_million_usd: Decimal,
    ) -> None:
        if input_per_million_usd < 0 or output_per_million_usd < 0:
            raise ValueError("AGENT_TOKEN_PRICE_INVALID")
        self._input = input_per_million_usd
        self._output = output_per_million_usd

    def estimate(self, receipt: ModelRunReceipt) -> Decimal:
        million = Decimal(1_000_000)
        cost = (
            Decimal(receipt.input_tokens) * self._input
            + Decimal(receipt.output_tokens) * self._output
        ) / million
        return cost.quantize(Decimal("0.000001"))


class ToolServices:
    def __init__(
        self,
        *,
        catalog: Any,
        documents: Any,
        metrics: Any,
        queries: Any,
        reports: Any,
    ) -> None:
        self.catalog = catalog
        self.documents = documents
        self.metrics = metrics
        self.queries = queries
        self.reports = reports


__all__ = [
    "AgentAuditRecorder",
    "AgentGuardrailsProtocol",
    "AgentModelRuntime",
    "AgentRuntimeLimits",
    "AgentToolRegistryProtocol",
    "ModelRunReceipt",
    "TokenCostPolicy",
    "ToolInvoker",
    "ToolServices",
    "ValidatedDraft",
]
