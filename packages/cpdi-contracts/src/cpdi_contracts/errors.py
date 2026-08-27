"""Stable domain exceptions and exact R1 public error envelopes."""

from __future__ import annotations

from cpdi_contracts.r1 import ErrorDetail, ErrorEnvelope, JsonValue


class ContractViolation(Exception):
    """Base class for failures allowed to cross a package boundary."""

    _code = "CONTRACT_VIOLATION"
    _retryable = False

    def __init__(
        self,
        safe_message: str,
        *,
        code: str | None = None,
        field: str | None = None,
        details: dict[str, JsonValue] | None = None,
    ) -> None:
        self._safe_message = safe_message
        self._instance_code = code or self._code
        self._field = field
        self._details = details or {}
        super().__init__(safe_message)

    def to_error_detail(self) -> ErrorDetail:
        return ErrorDetail(
            code=self._instance_code,
            safe_message=self._safe_message,
            retryable=self._retryable,
            field=self._field,
            details=self._details,
        )


class NotFound(ContractViolation):
    _code = "NOT_FOUND"


class Conflict(ContractViolation):
    _code = "CONFLICT"


class Unauthorized(ContractViolation):
    _code = "UNAUTHORIZED"


class Forbidden(ContractViolation):
    _code = "FORBIDDEN"


class PolicyRejected(ContractViolation):
    _code = "POLICY_REJECTED"


class DependencyUnavailable(ContractViolation):
    _code = "DEPENDENCY_UNAVAILABLE"
    _retryable = True


class RateLimited(ContractViolation):
    _code = "RATE_LIMITED"
    _retryable = True


class ResourceLimitExceeded(ContractViolation):
    _code = "RESOURCE_LIMIT_EXCEEDED"


class UnsupportedResource(ContractViolation):
    _code = "UNSUPPORTED_RESOURCE"


class IntegrityFailure(ContractViolation):
    _code = "INTEGRITY_FAILURE"


class RetryableOperationFailure(ContractViolation):
    _code = "RETRYABLE_OPERATION_FAILURE"
    _retryable = True


class PermanentOperationFailure(ContractViolation):
    _code = "PERMANENT_OPERATION_FAILURE"


__all__ = [
    "Conflict",
    "ContractViolation",
    "DependencyUnavailable",
    "ErrorDetail",
    "ErrorEnvelope",
    "Forbidden",
    "IntegrityFailure",
    "NotFound",
    "PermanentOperationFailure",
    "PolicyRejected",
    "RateLimited",
    "ResourceLimitExceeded",
    "RetryableOperationFailure",
    "Unauthorized",
    "UnsupportedResource",
]
