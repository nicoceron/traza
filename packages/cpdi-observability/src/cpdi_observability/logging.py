"""Canonical JSON logging with recursive secret and personal-data redaction."""

from __future__ import annotations

import json
import re
import sys
from datetime import UTC, datetime
from io import TextIOBase
from typing import Any

from cpdi_contracts import JsonValue

REDACTED = "[REDACTED]"
_SENSITIVE_KEY = re.compile(
    r"(?:authorization|password|passwd|secret|token|cookie|session|api[_-]?key|"
    r"access[_-]?key|private[_-]?key|pepper|email|phone|mobile|document[_-]?(?:id|number)|"
    r"national[_-]?id|nit|cedula)",
    re.IGNORECASE,
)
_VALUE_PATTERNS = (
    re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._~+/=-]{8,}"),
    re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b"),
    re.compile(r"\b(?:\+?57)?3\d{9}\b"),
    re.compile(r"\b(?:sk|pk|rk|eyJ)[-_A-Za-z0-9.]{12,}\b"),
)


def _redact_text(value: str) -> str:
    redacted = value
    for pattern in _VALUE_PATTERNS:
        redacted = pattern.sub(REDACTED, redacted)
    return redacted


def redact_observability_value(value: Any, *, key: str | None = None) -> JsonValue:
    """Return a JSON-safe recursively redacted copy without mutating the input."""

    if key is not None and _SENSITIVE_KEY.search(key):
        return REDACTED
    if value is None or isinstance(value, bool | int | float):
        return value
    if isinstance(value, str):
        return _redact_text(value)
    if isinstance(value, dict):
        return {
            str(item_key): redact_observability_value(item_value, key=str(item_key))
            for item_key, item_value in value.items()
        }
    if isinstance(value, list | tuple | set):
        return [redact_observability_value(item) for item in value]
    return _redact_text(str(value))


class CanonicalStructuredLogger:
    """Small dependency-neutral StructuredLogger implementation."""

    def __init__(
        self,
        *,
        service: str,
        component: str,
        package_id: str,
        sink: TextIOBase | None = None,
        clock: Any | None = None,
        context: dict[str, JsonValue] | None = None,
    ) -> None:
        if not service or not component or not package_id:
            raise ValueError("LOG_CONTEXT_REQUIRED")
        self._sink = sink or sys.stdout
        self._clock = clock
        self._context: dict[str, JsonValue] = {
            "service": service,
            "component": component,
            "package_id": package_id,
            **(context or {}),
        }

    def bind(self, **context: JsonValue) -> CanonicalStructuredLogger:
        return CanonicalStructuredLogger(
            service=str(self._context["service"]),
            component=str(self._context["component"]),
            package_id=str(self._context["package_id"]),
            sink=self._sink,
            clock=self._clock,
            context={**self._context, **context},
        )

    def _now(self) -> datetime:
        if self._clock is None:
            return datetime.now(UTC)
        value = self._clock.now_utc() if hasattr(self._clock, "now_utc") else self._clock()
        return value.astimezone(UTC)

    def _emit(self, level: str, event: str, fields: dict[str, JsonValue]) -> None:
        record: dict[str, Any] = {
            "timestamp": self._now().isoformat().replace("+00:00", "Z"),
            "level": level,
            **self._context,
            "operation": event,
            "status": fields.pop("status", "observed"),
            "trace_id": fields.pop("trace_id", self._context.get("trace_id", "unset")),
            "safe_error_code": fields.pop("safe_error_code", None),
            **fields,
        }
        if "request_id" not in record and "run_id" not in record:
            record["request_id"] = "unset"
        safe_record = redact_observability_value(record)
        self._sink.write(
            json.dumps(safe_record, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
            + "\n"
        )
        self._sink.flush()

    def debug(self, event: str, **fields: JsonValue) -> None:
        self._emit("DEBUG", event, fields)

    def info(self, event: str, **fields: JsonValue) -> None:
        self._emit("INFO", event, fields)

    def warning(self, event: str, **fields: JsonValue) -> None:
        self._emit("WARNING", event, fields)

    def error(self, event: str, **fields: JsonValue) -> None:
        self._emit("ERROR", event, fields)
