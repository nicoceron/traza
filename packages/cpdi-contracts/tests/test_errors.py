"""Tests for ErrorDetail and the domain exception hierarchy."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from cpdi_contracts import (
    Conflict,
    ContractViolation,
    DependencyUnavailable,
    ErrorDetail,
    Forbidden,
    IntegrityFailure,
    NotFound,
    PermanentOperationFailure,
    PolicyRejected,
    RateLimited,
    ResourceLimitExceeded,
    RetryableOperationFailure,
    Unauthorized,
    UnsupportedResource,
)

EXCEPTION_TYPES = (
    ContractViolation,
    NotFound,
    Conflict,
    Unauthorized,
    Forbidden,
    PolicyRejected,
    DependencyUnavailable,
    RateLimited,
    ResourceLimitExceeded,
    UnsupportedResource,
    IntegrityFailure,
    RetryableOperationFailure,
    PermanentOperationFailure,
)


def test_error_detail_accepts_required_fields() -> None:
    """ErrorDetail accepts code, message, and optional details."""
    detail = ErrorDetail(code="NOT_FOUND", message="missing", details={"id": "a1"})
    assert detail.code == "NOT_FOUND"
    assert detail.message == "missing"
    assert detail.safe_message == "missing"
    assert detail.details == {"id": "a1"}
    assert detail.retryable is False


def test_error_detail_accepts_spec_field_names() -> None:
    """ErrorDetail also accepts the spec's safe_message field name."""
    detail = ErrorDetail(code="X", safe_message="safe")
    assert detail.message == "safe"
    assert detail.safe_message == "safe"


def test_error_detail_rejects_unknown_fields() -> None:
    """ErrorDetail uses extra='forbid'."""
    with pytest.raises(ValidationError):
        ErrorDetail(code="X", message="y", unexpected=True)  # type: ignore[call-arg]


def test_error_detail_is_frozen() -> None:
    """ErrorDetail is immutable."""
    detail = ErrorDetail(code="X", message="y")
    with pytest.raises((ValidationError, TypeError)):
        detail.code = "Y"  # type: ignore[misc]


def test_error_detail_json_round_trip() -> None:
    """ErrorDetail serializes and deserializes identically."""
    detail = ErrorDetail(
        code="CONFLICT",
        message="exists",
        retryable=False,
        field="asset_id",
        details={"existing": "r1"},
    )
    restored = ErrorDetail.model_validate_json(detail.model_dump_json())
    assert restored == detail


@pytest.mark.parametrize("exc_type", EXCEPTION_TYPES)
def test_domain_exception_converts_to_error_detail(exc_type: type) -> None:
    """Every public domain exception converts to a frozen ErrorDetail."""
    exc = exc_type("safe explanation", field="asset_id", details={"k": "v"})
    detail = exc.to_error_detail()
    assert isinstance(detail, ErrorDetail)
    assert detail.safe_message == "safe explanation"
    assert detail.field == "asset_id"
    assert detail.details == {"k": "v"}
    assert isinstance(detail.code, str)
    assert detail.code


def test_conflict_default_code() -> None:
    """Conflict uses a stable default machine code."""
    exc = Conflict("duplicate")
    assert exc.to_error_detail().code == "CONFLICT"
