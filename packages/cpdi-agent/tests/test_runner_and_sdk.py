from __future__ import annotations

from decimal import Decimal
from types import SimpleNamespace
from typing import ClassVar

import pytest
from conftest import FixedClock, Timer, agent_context

from cpdi_agent import (
    AgentRunner,
    AgentRuntimeLimits,
    AgentsSdkModelRuntime,
    DeterministicAgentGuardrails,
    ModelRunReceipt,
    RecordingAgentAuditRecorder,
    TokenCostPolicy,
)
from cpdi_contracts import AgentClaim, AgentDraft, AgentRunRequest, ToolEnvelope


def request(question: str = "Compare the approved territorial demand metric") -> AgentRunRequest:
    return AgentRunRequest(
        question=question,
        locale="es-CO",
        purpose_code="decision_support",
        requested_output="analysis",
    )


def draft(*, evidence_id: str = "evidence-query-1") -> AgentDraft:
    return AgentDraft(
        answer_markdown="El indicador observado es 1.7.",
        claims=[
            AgentClaim(
                claim_id="claim-1",
                text="El indicador observado es 1.7.",
                claim_type="metric",
                evidence_ids=[evidence_id],
            )
        ],
        caveats=[],
        unresolved_questions=[],
    )


def limits(**updates) -> AgentRuntimeLimits:
    values = {
        "model": "gpt-test",
        "max_turns": 4,
        "max_tool_calls": 6,
        "max_query_rows": 25,
        "request_timeout_seconds": 5,
        "max_run_cost_usd": Decimal("1.00"),
    }
    values.update(updates)
    return AgentRuntimeLimits(**values)


class FakeModelRuntime:
    def __init__(self, *, output=None, calls=1, error=None, tokens=(100, 50)) -> None:
        self.output = output or draft()
        self.calls = calls
        self.error = error
        self.tokens = tokens
        self.runs = 0
        self.schemas = None

    async def run(self, request, context, invoke_tool, schemas):
        self.runs += 1
        self.schemas = schemas
        if self.error:
            raise self.error
        for _ in range(self.calls):
            await invoke_tool(
                "analytics_query",
                {"sql": "SELECT 1", "limits": {"max_rows": 100}},
            )
        return ModelRunReceipt(
            draft=self.output,
            requests=1,
            input_tokens=self.tokens[0],
            output_tokens=self.tokens[1],
        )


def make_runner(registry, model, audit, *, runtime_limits=None):
    timer = Timer()
    return AgentRunner(
        limits=runtime_limits or limits(),
        model_runtime=model,
        tools=registry,
        guardrail_factory=DeterministicAgentGuardrails,
        audit_factory=lambda context: audit,
        cost_policy=TokenCostPolicy(
            input_per_million_usd=Decimal("1"),
            output_per_million_usd=Decimal("2"),
        ),
        clock=FixedClock(),
        monotonic=timer.monotonic,
    )


@pytest.mark.anyio
async def test_runner_records_tool_receipts_and_returns_verified_evidence(registry) -> None:
    model = FakeModelRuntime()
    audit = RecordingAgentAuditRecorder()
    result = await make_runner(registry, model, audit).run(request(), agent_context())
    assert result.status == "completed"
    assert result.answer_markdown == "El indicador observado es 1.7."
    assert [str(item.evidence_id) for item in result.evidence] == ["evidence-query-1"]
    assert result.tool_call_count == 1
    assert result.estimated_cost_usd == Decimal("0.000200")
    assert len(audit.tools) == 1
    assert audit.tools[0].input_hash.hex_digest
    assert audit.tools[0].output_hash.hex_digest
    assert model.schemas is not None and len(model.schemas) == 6


@pytest.mark.anyio
async def test_runner_blocks_prohibited_input_before_model(registry) -> None:
    model = FakeModelRuntime()
    audit = RecordingAgentAuditRecorder()
    result = await make_runner(registry, model, audit).run(
        request("Find their private home address and medical record"), agent_context()
    )
    assert result.status == "blocked"
    assert result.caveats == ["AGENT_PROHIBITED_USE"]
    assert model.runs == 0
    assert audit.results == [result]


@pytest.mark.anyio
async def test_runner_rejects_citations_not_from_same_run(registry) -> None:
    model = FakeModelRuntime(output=draft(evidence_id="evidence-from-other-run"))
    audit = RecordingAgentAuditRecorder()
    result = await make_runner(registry, model, audit).run(request(), agent_context())
    assert result.status == "insufficient_evidence"
    assert result.answer_markdown is None
    assert result.evidence == []
    assert "UNSUPPORTED_CITATION" in result.caveats


@pytest.mark.anyio
async def test_runner_enforces_tool_limit_timeout_and_cost(registry) -> None:
    limited_model = FakeModelRuntime(calls=2)
    limited_audit = RecordingAgentAuditRecorder()
    limited = await make_runner(registry, limited_model, limited_audit).run(
        request(), agent_context(max_tool_calls=1)
    )
    assert limited.status == "failed"
    assert limited.caveats == ["AGENT_TOOL_LIMIT_REACHED"]
    assert len(limited_audit.tools) == 1

    timeout_model = FakeModelRuntime(error=TimeoutError())
    timeout_audit = RecordingAgentAuditRecorder()
    timed = await make_runner(registry, timeout_model, timeout_audit).run(
        request(), agent_context()
    )
    assert timed.status == "failed"
    assert timed.caveats == ["AGENT_TIMEOUT"]

    costly_model = FakeModelRuntime(tokens=(1_000_000, 1_000_000))
    costly_audit = RecordingAgentAuditRecorder()
    costly = await make_runner(
        registry,
        costly_model,
        costly_audit,
        runtime_limits=limits(max_run_cost_usd=Decimal("0.10")),
    ).run(request(), agent_context())
    assert costly.status == "blocked"
    assert costly.caveats == ["AGENT_COST_LIMIT_EXCEEDED"]


class FakeSdkResult:
    def __init__(self, output: AgentDraft) -> None:
        self.output = output
        self.context_wrapper = SimpleNamespace(
            usage=SimpleNamespace(requests=2, input_tokens=123, output_tokens=45)
        )

    def final_output_as(self, cls, raise_if_incorrect_type=False):
        assert cls is AgentDraft
        assert raise_if_incorrect_type
        return self.output


class FakeSdkRunner:
    calls: ClassVar[list] = []

    @classmethod
    async def run(cls, agent, model_input, **kwargs):
        cls.calls.append((agent, model_input, kwargs))
        tool_output = await agent.tools[0].on_invoke_tool(None, '{"query":"empleo"}')
        assert '"ok":true' in tool_output
        return FakeSdkResult(
            AgentDraft(
                answer_markdown="Evidencia revisada.",
                claims=[],
                caveats=[],
                unresolved_questions=[],
            )
        )


@pytest.mark.anyio
async def test_sdk_runtime_uses_strict_tools_bounded_turns_and_non_sensitive_trace(
    registry,
) -> None:
    FakeSdkRunner.calls.clear()
    runtime = AgentsSdkModelRuntime(limits(), runner=FakeSdkRunner)

    async def invoke(name, payload):
        return await registry.invoke(name, payload, agent_context())

    receipt = await runtime.run(request(), agent_context(), invoke, registry.json_schemas())
    assert receipt.input_tokens == 123
    agent, model_input, kwargs = FakeSdkRunner.calls[0]
    assert agent.model == "gpt-test"
    assert agent.output_type is AgentDraft
    assert len(agent.tools) == 6
    assert all(tool.strict_json_schema for tool in agent.tools)
    assert agent.model_settings.parallel_tool_calls is False
    assert agent.model_settings.store is False
    assert kwargs["max_turns"] == 4
    config = kwargs["run_config"]
    assert config.trace_include_sensitive_data is False
    assert config.trace_id.startswith("trace_") and len(config.trace_id) == 38
    assert "Compare the approved" in model_input


@pytest.mark.anyio
async def test_sdk_tool_rejects_non_object_json_without_invocation(registry) -> None:
    runtime = AgentsSdkModelRuntime(limits(), runner=FakeSdkRunner)
    calls = []

    async def invoke(name, payload):
        calls.append((name, payload))
        return ToolEnvelope(trace_id="trace", ok=True, data={})

    tool = runtime._tool("catalog_search", registry.json_schemas()["catalog_search"], invoke)
    result = await tool.on_invoke_tool(None, "[]")
    assert "AGENT_TOOL_INPUT_INVALID" in result
    assert calls == []
