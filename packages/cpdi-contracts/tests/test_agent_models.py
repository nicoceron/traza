"""Tests for agent tool request, response, envelope, and guardrail models."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from cpdi_contracts import (
    AgentContext,
    ErrorDetail,
    EvidenceReference,
    GuardrailResult,
    ToolEnvelope,
    ToolRequest,
    ToolResponse,
)
from cpdi_contracts.ids import AgentRunId, HashRef, TraceId

SHA256_EMPTY = "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"


def _hash() -> HashRef:
    return HashRef(hex_digest=SHA256_EMPTY)


def _evidence_ref() -> EvidenceReference:
    return EvidenceReference(
        evidence_id="ev-1",
        evidence_type="review_decision",
        object_id="obj-1",
        label="primary",
        access_class="public",
    )


def _agent_context(**overrides: object) -> AgentContext:
    payload: dict[str, object] = {
        "agent_run_id": "run-1",
        "principal_id": "user-1",
        "tenant_id": "tenant-1",
        "roles": ["analyst"],
        "purpose_code": "analysis",
        "locale": "es-CO",
        "max_tool_calls": 10,
        "max_query_rows": 1000,
    }
    payload.update(overrides)
    return AgentContext.model_validate(payload)


def _tool_request(**overrides: object) -> ToolRequest:
    payload: dict[str, object] = {
        "tool_name": "catalog_search",
        "input": {"query": "population"},
        "trace_id": "trace-1",
        "agent_run_id": "run-1",
        "ordinal": 1,
    }
    payload.update(overrides)
    return ToolRequest.model_validate(payload)


def _tool_response_ok(**overrides: object) -> ToolResponse:
    payload: dict[str, object] = {
        "tool_name": "catalog_search",
        "ok": True,
        "output": {"items": []},
        "evidence": [],
        "warnings": [],
        "error": None,
        "input_hash": _hash(),
        "output_hash": _hash(),
    }
    payload.update(overrides)
    return ToolResponse.model_validate(payload)


def _tool_response_fail(**overrides: object) -> ToolResponse:
    payload: dict[str, object] = {
        "tool_name": "catalog_search",
        "ok": False,
        "output": None,
        "evidence": [],
        "warnings": [],
        "error": ErrorDetail(code="TOOL_FAILED", safe_message="timeout"),
        "input_hash": _hash(),
        "output_hash": None,
    }
    payload.update(overrides)
    return ToolResponse.model_validate(payload)


def _tool_envelope_ok(**overrides: object) -> ToolEnvelope[dict]:
    payload: dict[str, object] = {
        "contract_version": "1.0",
        "trace_id": "trace-1",
        "ok": True,
        "data": {"result": "ok"},
        "evidence": [],
        "warnings": [],
        "error": None,
    }
    payload.update(overrides)
    return ToolEnvelope[dict].model_validate(payload)


def _tool_envelope_fail(**overrides: object) -> ToolEnvelope[dict]:
    payload: dict[str, object] = {
        "contract_version": "1.0",
        "trace_id": "trace-1",
        "ok": False,
        "data": None,
        "evidence": [],
        "warnings": [],
        "error": ErrorDetail(code="ERR", safe_message="failed"),
    }
    payload.update(overrides)
    return ToolEnvelope[dict].model_validate(payload)


def _guardrail_result(**overrides: object) -> GuardrailResult:
    payload: dict[str, object] = {
        "allowed": True,
        "code": "ALLOWED",
        "safe_message": "Tool call permitted",
        "redacted_payload": None,
    }
    payload.update(overrides)
    return GuardrailResult.model_validate(payload)


FACTORIES = [
    _agent_context,
    _tool_request,
    _tool_response_ok,
    _tool_response_fail,
    _tool_envelope_ok,
    _tool_envelope_fail,
    _guardrail_result,
]


@pytest.mark.parametrize("factory", FACTORIES)
def test_agent_models_instantiate(factory: object) -> None:
    """Each agent-domain model accepts valid data."""
    assert factory() is not None  # type: ignore[operator]


@pytest.mark.parametrize("factory", FACTORIES)
def test_agent_models_reject_unknown_fields(factory: object) -> None:
    """Every agent model forbids unknown fields."""
    with pytest.raises(ValidationError):
        factory(unknown_field="nope")  # type: ignore[operator]


@pytest.mark.parametrize("factory", FACTORIES)
def test_agent_models_are_frozen(factory: object) -> None:
    """Every agent model is immutable."""
    model = factory()  # type: ignore[operator]
    field_name = next(iter(model.model_fields))
    with pytest.raises((ValidationError, TypeError)):
        setattr(model, field_name, getattr(model, field_name))


@pytest.mark.parametrize("factory", FACTORIES)
def test_agent_models_json_round_trip(factory: object) -> None:
    """Agent models serialize and deserialize without loss."""
    model = factory()  # type: ignore[operator]
    restored = type(model).model_validate_json(model.model_dump_json())
    assert restored == model


def test_agent_context_typed_id() -> None:
    """AgentContext wraps a typed agent run ID."""
    ctx = _agent_context()
    assert ctx.agent_run_id == AgentRunId("run-1")
    assert ctx.max_tool_calls == 10


def test_tool_request_typed_ids() -> None:
    """ToolRequest wraps typed trace and agent run IDs."""
    request = _tool_request()
    assert request.trace_id == TraceId("trace-1")
    assert request.agent_run_id == AgentRunId("run-1")
    assert request.ordinal == 1


def test_tool_response_ok_invariant() -> None:
    """ToolResponse ok=True must not carry an error."""
    response = _tool_response_ok()
    assert response.ok is True
    assert response.error is None
    with pytest.raises(ValidationError):
        _tool_response_ok(error=ErrorDetail(code="X", safe_message="bad"))


def test_tool_response_fail_invariant() -> None:
    """ToolResponse ok=False must carry an error."""
    response = _tool_response_fail()
    assert response.ok is False
    assert response.error is not None
    with pytest.raises(ValidationError):
        _tool_response_fail(error=None)


def test_tool_envelope_ok_invariant() -> None:
    """ToolEnvelope ok=True must not carry an error."""
    env = _tool_envelope_ok()
    assert env.ok is True
    assert env.data == {"result": "ok"}
    assert env.contract_version == "1.0"


def test_tool_envelope_fail_invariant() -> None:
    """ToolEnvelope ok=False must carry an error."""
    env = _tool_envelope_fail()
    assert env.ok is False
    assert env.error is not None
    with pytest.raises(ValidationError):
        _tool_envelope_fail(error=None)


def test_guardrail_result_fields() -> None:
    """GuardrailResult stores allowed, code, and safe_message."""
    result = _guardrail_result()
    assert result.allowed is True
    assert result.code == "ALLOWED"
    assert result.safe_message == "Tool call permitted"
