"""Error envelope model and domain exception hierarchy.

Every domain exception converts to a frozen ``ErrorDetail`` with a stable
machine code.  Messages are safe for external consumers; stack traces, SQL,
local paths, and secrets never cross the error boundary.
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field, model_validator


class ErrorDetail(BaseModel):
    """A safe, serializable error envelope.

    The spec field name is ``safe_message``; ``message`` is accepted as an
    alias for ergonomic construction.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    code: str
    safe_message: str
    retryable: bool = False
    field: str | None = None
    details: dict[str, Any] = Field(default_factory=dict)

    @model_validator(mode="before")
    @classmethod
    def _accept_message_alias(cls, data: Any) -> Any:
        """Allow ``message=`` as an alias for ``safe_message=``."""
        if isinstance(data, dict) and "message" in data and "safe_message" not in data:
            data["safe_message"] = data.pop("message")
        return data

    @property
    def message(self) -> str:
        """Return the safe message (alias for ``safe_message``)."""
        return self.safe_message


class ContractViolation(Exception):
    """Base class for all domain exceptions.

    Attributes:
        _code: Stable machine-readable error code.
        _retryable: Whether the error is retryable by default.
    """

    _code: str = "CONTRACT_VIOLATION"
    _retryable: bool = False

    def __init__(
        self,
        safe_message: str,
        *,
        field: str | None = None,
        details: dict[str, Any] | None = None,
    ) -> None:
        self._safe_message = safe_message
        self._field = field
        self._details = details or {}
        super().__init__(safe_message)

    def to_error_detail(self) -> ErrorDetail:
        """Convert this exception to a frozen ``ErrorDetail``."""
        return ErrorDetail(
            code=self._code,
            safe_message=self._safe_message,
            retryable=self._retryable,
            field=self._field,
            details=self._details,
        )


class NotFound(ContractViolation):
    """A requested resource was not found."""

    _code = "NOT_FOUND"


class Conflict(ContractViolation):
    """A resource already exists or a mutation conflicts with current state."""

    _code = "CONFLICT"


class Unauthorized(ContractViolation):
    """Authentication is required or has failed."""

    _code = "UNAUTHORIZED"


class Forbidden(ContractViolation):
    """The authenticated principal lacks permission."""

    _code = "FORBIDDEN"


class PolicyRejected(ContractViolation):
    """A policy gate rejected the operation."""

    _code = "POLICY_REJECTED"


class DependencyUnavailable(ContractViolation):
    """A required dependency is unavailable."""

    _code = "DEPENDENCY_UNAVAILABLE"
    _retryable = True


class RateLimited(ContractViolation):
    """The operation was rate-limited and may be retried."""

    _code = "RATE_LIMITED"
    _retryable = True


class ResourceLimitExceeded(ContractViolation):
    """A resource limit was exceeded."""

    _code = "RESOURCE_LIMIT_EXCEEDED"


class UnsupportedResource(ContractViolation):
    """The resource type or format is unsupported."""

    _code = "UNSUPPORTED_RESOURCE"


class IntegrityFailure(ContractViolation):
    """A data integrity check failed."""

    _code = "INTEGRITY_FAILURE"


class RetryableOperationFailure(ContractViolation):
    """An operation failed but may be retried."""

    _code = "RETRYABLE_OPERATION_FAILURE"
    _retryable = True


class PermanentOperationFailure(ContractViolation):
    """An operation failed permanently and must not be retried."""

    _code = "PERMANENT_OPERATION_FAILURE"
