from __future__ import annotations

from decimal import Decimal
from pathlib import Path

from conftest import FixedClock, agent_context

from cpdi_agent import P05AgentAuditRecorder
from cpdi_app_state import SQLiteApplicationState
from cpdi_contracts import (
    AgentRunRequest,
    AgentRunResult,
    CreateAgentRunRequest,
    CursorPageRequest,
    HashRef,
    MutationContext,
    ReadContext,
    RecordedToolCall,
    ResourceRef,
)


class SequentialIds:
    def __init__(self) -> None:
        self.value = 0

    def new_uuid(self) -> str:
        self.value += 1
        return f"{self.value:08d}"


def mutation(key: str) -> MutationContext:
    return MutationContext(
        trace_id="trace-agent",
        principal_id="analyst-a",
        tenant_id="tenant-a",
        purpose_code="decision_support",
        idempotency_key=key,
    )


def test_p05_adapter_persists_only_hashes_safe_codes_and_evidence_counts(tmp_path: Path) -> None:
    pepper = tmp_path / "pepper"
    pepper.write_bytes(b"p" * 32)
    pepper.chmod(0o600)
    state = SQLiteApplicationState(
        tmp_path / "app.sqlite",
        clock=FixedClock(),
        id_factory=SequentialIds(),
        pepper_file=pepper,
    )
    state.initialize()
    state.bootstrap_tenant("tenant-a", "analyst-a")
    state.register_internal_service("agent-callback")
    secret_question = "Should Acme invest? private marker should-not-persist"
    request = AgentRunRequest(
        question=secret_question,
        locale="es-CO",
        purpose_code="decision_support",
        requested_output="analysis",
    )
    create = mutation("agent-create-001")
    with state.write(create) as session:
        pending = session.agent_runs.create(
            CreateAgentRunRequest(request=request, idempotency_key="agent-run-key-001"),
            create,
        )
    context = agent_context().model_copy(update={"agent_run_id": pending.agent_run_id})
    recorder = P05AgentAuditRecorder(state)
    recorder.start(request, context, "gpt-test", "prompt-v1")
    recorder.record_tool(
        RecordedToolCall(
            tool_call_id="tool-1",
            agent_run_id=pending.agent_run_id,
            ordinal=1,
            tool_name="catalog_search",
            input_hash=HashRef(hex_digest="1" * 64),
            output_hash=HashRef(hex_digest="2" * 64),
            ok=True,
            evidence=[],
            safe_error_code=None,
            started_at=FixedClock().now_utc(),
            completed_at=FixedClock().now_utc(),
        )
    )
    result = AgentRunResult(
        agent_run_id=pending.agent_run_id,
        status="completed",
        answer_markdown="Evidence reviewed.",
        claims=[],
        evidence=[],
        caveats=[],
        unresolved_questions=[],
        model="gpt-test",
        prompt_version="prompt-v1",
        tool_call_count=1,
        duration_ms=10,
        estimated_cost_usd=Decimal("0.01"),
    )
    recorder.finish(result)

    read = ReadContext(
        trace_id="trace-read",
        principal_id="analyst-a",
        tenant_id="tenant-a",
        purpose_code="decision_support",
    )
    with state.read(read) as session:
        completed = session.agent_runs.get(pending.agent_run_id, read)
    assert completed.status == "completed"
    assert completed.result == result

    internal = ReadContext(
        trace_id="trace-audit",
        principal_id="analyst-a",
        tenant_id="tenant-a",
        purpose_code="decision_support",
    )
    with state.read(internal) as session:
        events = session.audit.list_for_object(
            ResourceRef(
                resource_type="agent_run",
                resource_id=str(pending.agent_run_id),
                tenant_id="tenant-a",
            ),
            CursorPageRequest(limit=20),
            internal,
        )
    assert [item.event.action for item in reversed(events.items)] == [
        "start",
        "tool-1",
        "finish",
    ]
    database_bytes = (tmp_path / "app.sqlite").read_bytes()
    assert secret_question.encode() not in database_bytes
    assert b"should-not-persist" not in database_bytes
