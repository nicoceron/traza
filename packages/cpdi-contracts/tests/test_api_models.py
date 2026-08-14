"""Tests for API envelope, cursor-pagination, and error models."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from cpdi_contracts import (
    APIError,
    APIRequestEnvelope,
    APIResponseEnvelope,
    CursorPage,
    CursorPageRequest,
    ErrorDetail,
    TraceId,
)


def _cursor_page_request(**overrides: object) -> CursorPageRequest:
    payload: dict[str, object] = {"limit": 50, "cursor": None}
    payload.update(overrides)
    return CursorPageRequest.model_validate(payload)


def _cursor_page(**overrides: object) -> CursorPage[str]:
    payload: dict[str, object] = {"items": ["a", "b", "c"], "next_cursor": "cur-1"}
    payload.update(overrides)
    return CursorPage[str].model_validate(payload)


def _api_error(**overrides: object) -> APIError:
    payload: dict[str, object] = {
        "status_code": 404,
        "error": ErrorDetail(code="NOT_FOUND", safe_message="Resource not found"),
        "trace_id": "trace-1",
    }
    payload.update(overrides)
    return APIError.model_validate(payload)


def _api_request_envelope(**overrides: object) -> APIRequestEnvelope:
    payload: dict[str, object] = {
        "trace_id": "trace-1",
        "body": {"query": "population"},
        "idempotency_key": "test-commit-1-v1",
    }
    payload.update(overrides)
    return APIRequestEnvelope.model_validate(payload)


def _api_response_envelope_ok(**overrides: object) -> APIResponseEnvelope[str]:
    payload: dict[str, object] = {
        "trace_id": "trace-1",
        "ok": True,
        "data": "result",
        "error": None,
    }
    payload.update(overrides)
    return APIResponseEnvelope[str].model_validate(payload)


def _api_response_envelope_fail(**overrides: object) -> APIResponseEnvelope[str]:
    payload: dict[str, object] = {
        "trace_id": "trace-1",
        "ok": False,
        "data": None,
        "error": ErrorDetail(code="ERR", safe_message="failed"),
    }
    payload.update(overrides)
    return APIResponseEnvelope[str].model_validate(payload)


FACTORIES = [
    _cursor_page_request,
    _cursor_page,
    _api_error,
    _api_request_envelope,
    _api_response_envelope_ok,
    _api_response_envelope_fail,
]


@pytest.mark.parametrize("factory", FACTORIES)
def test_api_models_instantiate(factory: object) -> None:
    """Each API-domain model accepts valid data."""
    assert factory() is not None  # type: ignore[operator]


@pytest.mark.parametrize("factory", FACTORIES)
def test_api_models_reject_unknown_fields(factory: object) -> None:
    """Every API model forbids unknown fields."""
    with pytest.raises(ValidationError):
        factory(unknown_field="nope")  # type: ignore[operator]


@pytest.mark.parametrize("factory", FACTORIES)
def test_api_models_are_frozen(factory: object) -> None:
    """Every API model is immutable."""
    model = factory()  # type: ignore[operator]
    field_name = next(iter(model.model_fields))
    with pytest.raises((ValidationError, TypeError)):
        setattr(model, field_name, getattr(model, field_name))


@pytest.mark.parametrize("factory", FACTORIES)
def test_api_models_json_round_trip(factory: object) -> None:
    """API models serialize and deserialize without loss."""
    model = factory()  # type: ignore[operator]
    restored = type(model).model_validate_json(model.model_dump_json())
    assert restored == model


def test_cursor_page_request_defaults() -> None:
    """CursorPageRequest defaults limit to 50 and cursor to None."""
    request = CursorPageRequest()
    assert request.limit == 50
    assert request.cursor is None


def test_cursor_page_request_limit_bounds() -> None:
    """CursorPageRequest enforces limit bounds."""
    with pytest.raises(ValidationError):
        CursorPageRequest(limit=0)
    with pytest.raises(ValidationError):
        CursorPageRequest(limit=101)


def test_cursor_page_generic() -> None:
    """CursorPage is generic over item type."""
    page = _cursor_page()
    assert page.items == ["a", "b", "c"]
    assert page.next_cursor == "cur-1"


def test_api_error_fields() -> None:
    """APIError wraps an ErrorDetail with status code and trace."""
    error = _api_error()
    assert error.status_code == 404
    assert error.error.code == "NOT_FOUND"
    assert error.trace_id == TraceId("trace-1")


def test_api_response_envelope_ok_invariant() -> None:
    """APIResponseEnvelope ok=True must not carry an error."""
    env = _api_response_envelope_ok()
    assert env.ok is True
    assert env.data == "result"
    with pytest.raises(ValidationError):
        _api_response_envelope_ok(
            error=ErrorDetail(code="X", safe_message="bad"),
        )


def test_api_response_envelope_fail_invariant() -> None:
    """APIResponseEnvelope ok=False must carry an error."""
    env = _api_response_envelope_fail()
    assert env.ok is False
    assert env.error is not None
    with pytest.raises(ValidationError):
        _api_response_envelope_fail(error=None)


def test_api_request_envelope_fields() -> None:
    """APIRequestEnvelope stores trace, body, and idempotency key."""
    env = _api_request_envelope()
    assert env.trace_id == TraceId("trace-1")
    assert env.body == {"query": "population"}
    assert env.idempotency_key == "test-commit-1-v1"
