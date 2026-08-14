"""Deterministic canonical JSON serialization.

Canonical JSON uses UTF-8, sorted object keys, compact separators, and no
NaN/Infinity values so that the same logical payload always produces the
same byte sequence (and therefore the same hash).
"""

from __future__ import annotations

import hashlib
import json
from typing import Any

from pydantic import BaseModel


def _to_serializable(obj: Any) -> Any:
    """Convert a Pydantic model to a plain dict, passing other values through."""
    if isinstance(obj, BaseModel):
        return obj.model_dump(mode="json")
    return obj


def canonical_json_dumps(obj: Any) -> str:
    """Serialize *obj* to canonical JSON.

    Keys are sorted recursively, separators are compact (no whitespace), and
    NaN/Infinity values are rejected.

    Args:
        obj: A dict, list, or Pydantic model to serialize.

    Returns:
        A canonical JSON string.
    """
    payload = _to_serializable(obj)
    return json.dumps(
        payload,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    )


def canonical_json_hash(obj: Any) -> str:
    """Return the SHA-256 hex digest of the canonical JSON serialization of *obj*.

    Args:
        obj: A dict, list, or Pydantic model to hash.

    Returns:
        A 64-character lowercase hex string.
    """
    return hashlib.sha256(canonical_json_dumps(obj).encode("utf-8")).hexdigest()
