"""Bounded agent runner with deterministic evidence and audit enforcement."""

from __future__ import annotations

import time
from collections.abc import Callable
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from cpdi_agent.guardrails import DeterministicAgentGuardrails
from cpdi_agent.models import (
    AgentAuditRecorder,
    AgentModelRuntime,
    AgentRuntimeLimits,
    AgentToolRegistryProtocol,
    TokenCostPolicy,
)
from cpdi_contracts import (
    AgentContext,
    AgentRunRequest,
    AgentRunResult,
    ContractViolation,
    HashRef,
    JsonObject,
    PolicyRejected,
    RecordedToolCall,
    ResourceLimitExceeded,
    ToolEnvelope,
    ToolEvidenceLedger,
    ToolEvidenceLedgerEntry,
    canonical_json_hash,
)


def _now(clock: Any) -> datetime:
    value = clock.now_utc() if hasattr(clock, "now_utc") else clock()
    if value.tzinfo is None:
        raise ValueError("AGENT_CLOCK_MUST_BE_TIMEZONE_AWARE")
    return value.astimezone(UTC)


class AgentRunner:
    def __init__(
        self,
        *,
        limits: AgentRuntimeLimits,
        model_runtime: AgentModelRuntime,
        tools: AgentToolRegistryProtocol,
        guardrail_factory: Callable[[], DeterministicAgentGuardrails],
        audit_factory: Callable[[AgentContext], AgentAuditRecorder],
        cost_policy: TokenCostPolicy,
        clock: Any,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        self._limits = limits
        self._model = model_runtime
        self._tools = tools
        self._guardrail_factory = guardrail_factory
        self._audit_factory = audit_factory
        self._costs = cost_policy
        self._clock = clock
        self._monotonic = monotonic
        if tools.names() != (
            "catalog_search",
            "catalog_get_asset",
            "document_search",
            "metric_run",
            "analytics_query",
            "report_prepare_draft",
        ):
            raise ValueError("AGENT_TOOL_SET_INVALID")

    async def run(self, request: AgentRunRequest, context: AgentContext) -> AgentRunResult:
        started = self._monotonic()
        if context.max_tool_calls > self._limits.max_tool_calls or (
            context.max_query_rows > self._limits.max_query_rows
        ):
            raise PolicyRejected(
                "Agent context exceeds configured limits.", code="AGENT_CONTEXT_LIMIT_INVALID"
            )
        guardrails = self._guardrail_factory()
        audit = self._audit_factory(context)
        audit.start(
            request,
            context,
            self._limits.model,
            self._limits.prompt_version,
        )
        ledger_entries: list[ToolEvidenceLedgerEntry] = []
        tool_count = 0

        async def invoke_tool(name: str, payload: JsonObject) -> ToolEnvelope:
            nonlocal tool_count
            if tool_count >= context.max_tool_calls:
                raise ResourceLimitExceeded(
                    "Agent tool-call limit reached.", code="AGENT_TOOL_LIMIT_REACHED"
                )
            decision = guardrails.before_tool(name, payload, context)
            if not decision.allowed:
                raise PolicyRejected(decision.safe_message, code=decision.code)
            tool_count += 1
            ordinal = tool_count
            started_at = _now(self._clock)
            input_hash = HashRef(hex_digest=canonical_json_hash(payload))
            envelope = await self._tools.invoke(name, payload, context)
            completed_at = _now(self._clock)
            output_hash = HashRef(hex_digest=canonical_json_hash(envelope))
            evidence = list(envelope.evidence) if envelope.ok else []
            record = RecordedToolCall(
                tool_call_id=f"tool-{context.agent_run_id}-{ordinal:04d}",
                agent_run_id=context.agent_run_id,
                ordinal=ordinal,
                tool_name=name,
                input_hash=input_hash,
                output_hash=output_hash,
                ok=envelope.ok,
                evidence=evidence,
                safe_error_code=None if envelope.error is None else envelope.error.code,
                started_at=started_at,
                completed_at=completed_at,
            )
            entry = ToolEvidenceLedgerEntry(
                tool_call_id=record.tool_call_id,
                tool_name=name,
                ok=envelope.ok,
                evidence=evidence,
                input_hash=input_hash,
                output_hash=output_hash,
            )
            audit.record_tool(record)
            ledger_entries.append(entry)
            guardrails.support.record(envelope, evidence)
            return envelope

        preflight = guardrails.preflight(request, context)
        if not preflight.allowed:
            result = self._result(
                context=context,
                status="blocked",
                duration_ms=self._duration(started),
                tool_count=0,
                cost=Decimal("0"),
                caveats=[preflight.code],
            )
            audit.finish(result)
            return result
        try:
            receipt = await self._model.run(
                request,
                context,
                invoke_tool,
                self._tools.json_schemas(),
            )
            cost = self._costs.estimate(receipt)
            if cost > self._limits.max_run_cost_usd:
                result = self._result(
                    context=context,
                    status="blocked",
                    duration_ms=self._duration(started),
                    tool_count=tool_count,
                    cost=cost,
                    caveats=["AGENT_COST_LIMIT_EXCEEDED"],
                )
            else:
                ledger = ToolEvidenceLedger(
                    agent_run_id=context.agent_run_id,
                    entries=ledger_entries,
                )
                validated = guardrails.validate_output(receipt.draft, ledger, context)
                result = AgentRunResult(
                    agent_run_id=context.agent_run_id,
                    status=validated.status,
                    answer_markdown=validated.answer_markdown,
                    claims=validated.claims,
                    evidence=validated.evidence,
                    caveats=validated.caveats,
                    unresolved_questions=validated.unresolved_questions,
                    model=self._limits.model,
                    prompt_version=self._limits.prompt_version,
                    tool_call_count=tool_count,
                    duration_ms=self._duration(started),
                    estimated_cost_usd=cost,
                )
            audit.finish(result)
            return result
        except TimeoutError:
            return self._fail(audit, context, started, tool_count, "AGENT_TIMEOUT")
        except ResourceLimitExceeded as error:
            return self._fail(
                audit,
                context,
                started,
                tool_count,
                error.to_error_detail().code,
            )
        except ContractViolation as error:
            return self._fail(
                audit,
                context,
                started,
                tool_count,
                error.to_error_detail().code,
            )
        except Exception:
            return self._fail(
                audit,
                context,
                started,
                tool_count,
                "AGENT_MODEL_RUNTIME_FAILED",
            )

    def _duration(self, started: float) -> int:
        return max(0, int((self._monotonic() - started) * 1000))

    def _result(
        self,
        *,
        context: AgentContext,
        status: str,
        duration_ms: int,
        tool_count: int,
        cost: Decimal,
        caveats: list[str],
    ) -> AgentRunResult:
        return AgentRunResult(
            agent_run_id=context.agent_run_id,
            status=status,
            answer_markdown=None,
            claims=[],
            evidence=[],
            caveats=caveats,
            unresolved_questions=[],
            model=self._limits.model,
            prompt_version=self._limits.prompt_version,
            tool_call_count=tool_count,
            duration_ms=duration_ms,
            estimated_cost_usd=cost,
        )

    def _fail(
        self,
        audit: AgentAuditRecorder,
        context: AgentContext,
        started: float,
        tool_count: int,
        code: str,
    ) -> AgentRunResult:
        audit.fail(code)
        return self._result(
            context=context,
            status="failed",
            duration_ms=self._duration(started),
            tool_count=tool_count,
            cost=Decimal("0"),
            caveats=[code],
        )


__all__ = ["AgentRunner"]
