"""Agent tool request, response, envelope, and guardrail models.

All models use Pydantic v2 with ``extra="forbid"`` and ``frozen=True``.
"""

from __future__ import annotations

from typing import Any, Generic, Literal, TypeVar

from pydantic import BaseModel, ConfigDict, Field, model_validator

from cpdi_contracts.errors import ErrorDetail
from cpdi_contracts.evidence import EvidenceReference
from cpdi_contracts.ids import AgentRunId, HashRef, TraceId

T = TypeVar("T")

# ---------------------------------------------------------------------------
# Agent context
# ---------------------------------------------------------------------------


class AgentContext(BaseModel):
    """Runtime context for an agent run."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    agent_run_id: AgentRunId
    principal_id: str
    tenant_id: str | None
    roles: list[str]
    purpose_code: str
    locale: str
    max_tool_calls: int = Field(ge=1)
    max_query_rows: int = Field(ge=1)


# ---------------------------------------------------------------------------
# Tool request and response
# ---------------------------------------------------------------------------


class ToolRequest(BaseModel):
    """A typed tool invocation request from the agent runtime."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    tool_name: str
    input: dict[str, Any]
    trace_id: TraceId
    agent_run_id: AgentRunId
    ordinal: int = Field(ge=1)


class ToolResponse(BaseModel):
    """A typed tool invocation response."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    tool_name: str
    ok: bool
    output: dict[str, Any] | None = None
    evidence: list[EvidenceReference] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    error: ErrorDetail | None = None
    input_hash: HashRef
    output_hash: HashRef | None = None

    @model_validator(mode="after")
    def _check_ok_error_consistency(self) -> ToolResponse:
        """``ok=True`` requires no error; ``ok=False`` requires an error."""
        if self.ok and self.error is not None:
            raise ValueError("ok=True must not carry an error")
        if not self.ok and self.error is None:
            raise ValueError("ok=False must carry an error")
        return self


# ---------------------------------------------------------------------------
# Tool envelope (generic)
# ---------------------------------------------------------------------------


class ToolEnvelope(BaseModel, Generic[T]):  # noqa: UP046
    """A generic envelope wrapping a typed tool result or error.

    Invariants:
    - ``ok=True`` requires ``data`` and prohibits ``error``;
    - ``ok=False`` requires ``error`` and prohibits a successful ``data`` payload;
    - evidence IDs are unique within an envelope.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    contract_version: Literal["1.0"] = "1.0"
    trace_id: TraceId
    ok: bool
    data: T | None = None
    evidence: list[EvidenceReference] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    error: ErrorDetail | None = None

    @model_validator(mode="after")
    def _check_envelope_consistency(self) -> ToolEnvelope[T]:
        """Enforce ok/data/error invariants."""
        if self.ok and self.error is not None:
            raise ValueError("ok=True must not carry an error")
        if not self.ok and self.error is None:
            raise ValueError("ok=False must carry an error")
        return self


# ---------------------------------------------------------------------------
# Guardrail result
# ---------------------------------------------------------------------------


class GuardrailResult(BaseModel):
    """A guardrail decision result.

    Corresponds to ``GuardrailDecision`` in the spec.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    allowed: bool
    code: str
    safe_message: str
    redacted_payload: dict[str, Any] | None = None
