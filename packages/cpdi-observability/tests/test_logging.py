"""Canonical structured logging and redaction tests."""

from __future__ import annotations

import json
from io import StringIO
from typing import Any

import pytest

from cpdi_observability import CanonicalStructuredLogger, redact_observability_value


def test_structured_record_has_required_fields(clock: Any) -> None:
    sink = StringIO()
    logger = CanonicalStructuredLogger(
        service="api", component="http", package_id="P23", sink=sink, clock=clock
    ).bind(trace_id="trace-1", request_id="request-1")
    logger.info("catalog_search", status="completed", duration_ms=12)
    record = json.loads(sink.getvalue())
    assert record == {
        "component": "http",
        "duration_ms": 12,
        "level": "INFO",
        "operation": "catalog_search",
        "package_id": "P23",
        "request_id": "request-1",
        "safe_error_code": None,
        "service": "api",
        "status": "completed",
        "timestamp": "2026-08-27T15:00:00Z",
        "trace_id": "trace-1",
    }


def test_bind_returns_independent_context(clock: Any) -> None:
    sink = StringIO()
    root = CanonicalStructuredLogger(
        service="dagster", component="asset", package_id="P23", sink=sink, clock=clock
    )
    root.bind(run_id="run-1", trace_id="trace-1").warning("retry", safe_error_code="HTTP_429")
    root.info("idle")
    first, second = (json.loads(line) for line in sink.getvalue().splitlines())
    assert first["run_id"] == "run-1"
    assert second["request_id"] == "unset"
    assert "run_id" not in second


@pytest.mark.parametrize(
    "key,value",
    [
        ("password", "p@ssword"),
        ("authorization", "Bearer abcdefghijk"),
        ("api_key", "sk-live-123456789012345"),
        ("email", "person@example.com"),
        ("document_number", "123456789"),
        ("app_token_pepper", "pepper-value"),
    ],
)
def test_sensitive_keys_are_redacted(key: str, value: str) -> None:
    assert redact_observability_value({key: value}) == {key: "[REDACTED]"}


@pytest.mark.parametrize(
    "value",
    [
        "Authorization: Bearer abcdefghijklmno",
        "contact person@example.com please",
        "call +573001234567",
        "token sk-live-123456789012345",
        "jwt eyJhbGciOiJIUzI1NiJ9.payload.signature",
    ],
)
def test_sensitive_value_patterns_are_redacted(value: str) -> None:
    result = redact_observability_value(value)
    assert "[REDACTED]" in result
    assert value not in result


def test_nested_input_is_redacted_without_mutation() -> None:
    original = {"payload": [{"cookie": "session-value", "safe": "retained"}]}
    result = redact_observability_value(original)
    assert result == {"payload": [{"cookie": "[REDACTED]", "safe": "retained"}]}
    assert original["payload"][0]["cookie"] == "session-value"


def test_logger_rejects_incomplete_static_context() -> None:
    with pytest.raises(ValueError, match="LOG_CONTEXT_REQUIRED"):
        CanonicalStructuredLogger(service="", component="http", package_id="P23")
