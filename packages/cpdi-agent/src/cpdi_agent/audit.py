"""Redacted agent audit recorders, including the P05-only persistence adapter."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from cpdi_contracts import (
    AgentContext,
    AgentRunRequest,
    AgentRunResult,
    AuditEventInput,
    MutationContext,
    RecordedToolCall,
    ResourceRef,
    canonical_json_hash,
)


class RecordingAgentAuditRecorder:
    def __init__(self) -> None:
        self.started: list[dict[str, Any]] = []
        self.tools: list[RecordedToolCall] = []
        self.results: list[AgentRunResult] = []
        self.failures: list[str] = []

    def start(self, request, context, model, prompt_version) -> None:
        self.started.append(
            {
                "request_hash": canonical_json_hash(request),
                "agent_run_id": str(context.agent_run_id),
                "model": model,
                "prompt_version": prompt_version,
            }
        )

    def record_tool(self, record: RecordedToolCall) -> None:
        self.tools.append(record)

    def finish(self, result: AgentRunResult) -> None:
        self.results.append(result)

    def fail(self, safe_code: str) -> None:
        self.failures.append(safe_code)


class P05AgentAuditRecorder:
    """Writes agent state and redacted audit events only through P05 sessions."""

    def __init__(
        self,
        state: Any,
        *,
        internal_principal: str = "agent-callback",
    ) -> None:
        self._state = state
        self._internal_principal = internal_principal
        self._context: AgentContext | None = None
        self._model: str | None = None
        self._prompt_version: str | None = None

    def _require_context(self) -> AgentContext:
        if self._context is None:
            raise RuntimeError("AGENT_AUDIT_NOT_STARTED")
        return self._context

    def _mutation(self, action: str) -> MutationContext:
        context = self._require_context()
        return MutationContext(
            trace_id=f"agent-{context.agent_run_id}",
            principal_id=context.principal_id,
            tenant_id=context.tenant_id,
            purpose_code=context.purpose_code,
            idempotency_key=(
                f"agent-{action}-{canonical_json_hash([context.agent_run_id, action])[:32]}"
            ),
        )

    def _audit_mutation(self, action: str) -> MutationContext:
        context = self._require_context()
        return MutationContext(
            trace_id=f"agent-{context.agent_run_id}",
            principal_id=self._internal_principal,
            tenant_id=context.tenant_id,
            purpose_code=context.purpose_code,
            idempotency_key=(
                f"agent-audit-{action}-{canonical_json_hash([context.agent_run_id, action])[:28]}"
            ),
        )

    def _audit(self, action: str, decision: str, metadata: dict[str, Any]) -> None:
        context = self._require_context()
        mutation = self._audit_mutation(action)
        event = AuditEventInput(
            event_type="agent_run",
            action=action,
            resource=ResourceRef(
                resource_type="agent_run",
                resource_id=str(context.agent_run_id),
                tenant_id=context.tenant_id,
            ),
            decision=decision,
            metadata=metadata,
        )
        with self._state.write(mutation) as session:
            session.audit.append(event, mutation)

    def start(
        self,
        request: AgentRunRequest,
        context: AgentContext,
        model: str,
        prompt_version: str,
    ) -> None:
        self._context = context
        self._model = model
        self._prompt_version = prompt_version
        mutation = self._mutation("start")
        with self._state.write(mutation) as session:
            session.agent_runs.mark_running(context.agent_run_id, model, prompt_version)
        self._audit(
            "start",
            "allowed",
            {
                "request_hash": canonical_json_hash(request),
                "model": model,
                "prompt_version": prompt_version,
            },
        )

    def record_tool(self, record: RecordedToolCall) -> None:
        context = self._require_context()
        mutation = self._mutation(f"tool-{record.ordinal}")
        with self._state.write(mutation) as session:
            session.agent_runs.append_tool_call(context.agent_run_id, record)
        self._audit(
            f"tool-{record.ordinal}",
            "allowed" if record.ok else "failed",
            {
                "tool_call_id": record.tool_call_id,
                "ordinal": record.ordinal,
                "tool_name": record.tool_name,
                "input_hash": record.input_hash.hex_digest,
                "output_hash": (
                    None if record.output_hash is None else record.output_hash.hex_digest
                ),
                "safe_error_code": record.safe_error_code,
                "evidence_count": len(record.evidence),
            },
        )

    def finish(self, result: AgentRunResult) -> None:
        context = self._require_context()
        mutation = self._mutation("finish")
        with self._state.write(mutation) as session:
            session.agent_runs.complete(context.agent_run_id, result)
        self._audit(
            "finish",
            result.status,
            {
                "result_hash": canonical_json_hash(result),
                "status": result.status,
                "tool_call_count": result.tool_call_count,
                "evidence_count": len(result.evidence),
                "estimated_cost_usd": str(result.estimated_cost_usd),
            },
        )

    def fail(self, safe_code: str) -> None:
        context = self._require_context()
        mutation = self._mutation("fail")
        with self._state.write(mutation) as session:
            session.agent_runs.fail(context.agent_run_id, safe_code)
        self._audit("fail", "failed", {"safe_error_code": safe_code})


AgentAuditFactory = Callable[[AgentContext], Any]


__all__ = [
    "AgentAuditFactory",
    "P05AgentAuditRecorder",
    "RecordingAgentAuditRecorder",
]
