"""API envelope, cursor-pagination, and error models.

All models use Pydantic v2 with ``extra="forbid"`` and ``frozen=True``.
"""

from __future__ import annotations

from typing import Any, Generic, TypeVar

from pydantic import BaseModel, ConfigDict, Field, model_validator

from cpdi_contracts.errors import ErrorDetail
from cpdi_contracts.ids import TraceId

T = TypeVar("T")

# ---------------------------------------------------------------------------
# Cursor pagination
# ---------------------------------------------------------------------------


class CursorPageRequest(BaseModel):
    """A cursor-based pagination request."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    limit: int = Field(default=50, ge=1, le=100)
    cursor: str | None = None


class CursorPage(BaseModel, Generic[T]):  # noqa: UP046
    """A cursor-paginated response page.

    The cursor is opaque, signed or integrity-protected, and never exposes
    raw SQL offsets.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    items: list[T]
    next_cursor: str | None = None


# ---------------------------------------------------------------------------
# API error
# ---------------------------------------------------------------------------


class APIError(BaseModel):
    """An API-level error envelope wrapping an ``ErrorDetail`` with status."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    status_code: int = Field(ge=100, le=599)
    error: ErrorDetail
    trace_id: TraceId | None = None


# ---------------------------------------------------------------------------
# Request and response envelopes
# ---------------------------------------------------------------------------


class APIRequestEnvelope(BaseModel):
    """A generic API request envelope carrying a typed body and trace."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    trace_id: TraceId
    body: Any
    idempotency_key: str | None = None


class APIResponseEnvelope(BaseModel, Generic[T]):  # noqa: UP046
    """A generic API response envelope carrying a typed result or error."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    trace_id: TraceId
    ok: bool
    data: T | None = None
    error: ErrorDetail | None = None

    @model_validator(mode="after")
    def _check_envelope_consistency(self) -> APIResponseEnvelope[T]:
        """Enforce ok/data/error invariants."""
        if self.ok and self.error is not None:
            raise ValueError("ok=True must not carry an error")
        if not self.ok and self.error is None:
            raise ValueError("ok=False must carry an error")
        return self
