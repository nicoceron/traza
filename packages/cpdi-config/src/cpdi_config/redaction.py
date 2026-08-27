"""Recursive secret-safe redaction for settings, logs, and exceptions."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path

from pydantic import BaseModel, SecretStr

REDACTED = "***REDACTED***"
SENSITIVE_KEY_PARTS = (
    "access_key",
    "api_key",
    "authorization",
    "cookie",
    "credential",
    "password",
    "pepper",
    "private_key",
    "secret",
    "token",
)
_SECRET_VALUES: set[str] = set()


def register_secret(value: str) -> None:
    """Register an in-memory secret so free-form messages can be scrubbed."""
    if value:
        _SECRET_VALUES.add(value)


def _redact_string(value: str) -> str:
    result = value
    for secret in sorted(_SECRET_VALUES, key=len, reverse=True):
        if secret in result:
            result = result.replace(secret, REDACTED)
    return result


def _sensitive_key(key: object) -> bool:
    normalized = str(key).casefold().replace("-", "_")
    return any(part in normalized for part in SENSITIVE_KEY_PARTS)


def redact(value: object) -> object:
    """Return a recursively redacted, JSON-friendly representation."""
    if isinstance(value, SecretStr):
        return REDACTED
    if isinstance(value, BaseException):
        return _redact_string(str(value))
    if isinstance(value, BaseModel):
        return redact(value.model_dump(mode="python"))
    if isinstance(value, Mapping):
        return {
            str(key): REDACTED if _sensitive_key(key) else redact(item)
            for key, item in value.items()
        }
    if isinstance(value, tuple):
        return tuple(redact(item) for item in value)
    if isinstance(value, list):
        return [redact(item) for item in value]
    if isinstance(value, set):
        return sorted((redact(item) for item in value), key=str)
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, str):
        return _redact_string(value)
    return value
