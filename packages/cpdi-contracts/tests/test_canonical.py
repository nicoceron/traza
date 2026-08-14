"""Tests for deterministic canonical JSON serialization."""

from __future__ import annotations

from cpdi_contracts import ErrorDetail, canonical_json_dumps, canonical_json_hash


def test_canonical_json_sorts_keys_and_is_compact() -> None:
    """Canonical JSON uses sorted keys and compact separators."""
    payload = {"b": 1, "a": {"z": True, "m": None}}
    encoded = canonical_json_dumps(payload)
    assert encoded == '{"a":{"m":null,"z":true},"b":1}'


def test_canonical_json_is_deterministic() -> None:
    """Repeated serialization of the same payload is byte-identical."""
    payload = {"z": [3, 1, 2], "a": {"k": "v", "j": 1}}
    first = canonical_json_dumps(payload)
    second = canonical_json_dumps(payload)
    assert first == second
    assert canonical_json_hash(payload) == canonical_json_hash(payload)


def test_canonical_json_hash_stable_for_models() -> None:
    """The same model instance hashes identically across repeated calls."""
    detail = ErrorDetail(code="X", message="safe", details={"b": 2, "a": 1})
    first = canonical_json_hash(detail)
    second = canonical_json_hash(detail)
    assert first == second
    assert len(first) == 64
