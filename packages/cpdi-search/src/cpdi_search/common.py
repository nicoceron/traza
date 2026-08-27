"""Deterministic, path-safe helpers for immutable search snapshots."""

from __future__ import annotations

import hashlib
import json
import math
import re
from collections.abc import Iterable, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from cpdi_contracts import ContractViolation, HashRef, IntegrityFailure, canonical_json_dumps

IDENTIFIER_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")


def validate_identifier(value: str, *, field: str) -> str:
    if not IDENTIFIER_RE.fullmatch(value):
        raise ContractViolation(
            f"{field} is invalid.", code="SEARCH_IDENTIFIER_INVALID", field=field
        )
    return value


def hash_bytes(value: bytes) -> HashRef:
    return HashRef(hex_digest=hashlib.sha256(value).hexdigest())


def hash_text(value: str) -> HashRef:
    return hash_bytes(value.encode("utf-8"))


def hash_json(value: Any) -> HashRef:
    return hash_text(canonical_json_dumps(value))


def hash_file(path: Path) -> tuple[HashRef, int]:
    digest = hashlib.sha256()
    size = 0
    with Path(path).open("rb") as reader:
        while block := reader.read(1024 * 1024):
            digest.update(block)
            size += len(block)
    return HashRef(hex_digest=digest.hexdigest()), size


def file_inventory(root: Path) -> list[dict[str, Any]]:
    root = Path(root).resolve(strict=True)
    entries: list[dict[str, Any]] = []
    for path in sorted(root.rglob("*"), key=lambda item: item.relative_to(root).as_posix()):
        if path.is_symlink():
            raise IntegrityFailure(
                "Search snapshot contains a symbolic link.", code="SEARCH_SNAPSHOT_UNSAFE"
            )
        if path.is_file():
            digest, size = hash_file(path)
            entries.append(
                {
                    "path": path.relative_to(root).as_posix(),
                    "sha256": digest.hex_digest,
                    "size_bytes": size,
                }
            )
        elif not path.is_dir():
            raise IntegrityFailure(
                "Search snapshot contains an unsupported member.",
                code="SEARCH_SNAPSHOT_UNSAFE",
            )
    return entries


def tree_hash(root: Path) -> HashRef:
    return hash_json(file_inventory(root))


def write_canonical_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(canonical_json_dumps(value) + "\n", encoding="utf-8")


def read_json(path: Path) -> dict[str, Any]:
    try:
        value = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        raise IntegrityFailure(
            "Search snapshot metadata is unreadable.", code="SEARCH_METADATA_INVALID"
        ) from None
    if not isinstance(value, dict):
        raise IntegrityFailure(
            "Search snapshot metadata is invalid.", code="SEARCH_METADATA_INVALID"
        )
    return value


def now_utc(clock: Any | None) -> datetime:
    if clock is None:
        return datetime.now(UTC)
    if callable(clock):
        value = clock()
    elif hasattr(clock, "now_utc"):
        value = clock.now_utc()
    elif hasattr(clock, "now"):
        value = clock.now()
    else:
        raise TypeError("clock must be callable or expose now_utc()/now()")
    if value.tzinfo is None:
        raise ContractViolation("Search clock returned a naive timestamp.", code="CLOCK_INVALID")
    return value.astimezone(UTC)


def validate_vector(vector: Sequence[float], dimensions: int) -> list[float]:
    if len(vector) != dimensions:
        raise ContractViolation(
            "Embedding dimensions do not match the index contract.",
            code="EMBEDDING_DIMENSION_MISMATCH",
        )
    result = [float(value) for value in vector]
    if not all(math.isfinite(value) for value in result):
        raise ContractViolation(
            "Embedding contains a non-finite value.", code="EMBEDDING_VALUE_INVALID"
        )
    return result


def validate_embeddings(
    vectors: Sequence[Sequence[float]], expected_count: int, dimensions: int
) -> list[list[float]]:
    if len(vectors) != expected_count:
        raise ContractViolation(
            "Embedding provider returned the wrong number of vectors.",
            code="EMBEDDING_COUNT_MISMATCH",
        )
    return [validate_vector(vector, dimensions) for vector in vectors]


def digest_stream(items: Iterable[str]) -> HashRef:
    digest = hashlib.sha256()
    for item in items:
        encoded = item.encode("utf-8")
        digest.update(len(encoded).to_bytes(8, "big"))
        digest.update(encoded)
    return HashRef(hex_digest=digest.hexdigest())


__all__ = [
    "SHA256_RE",
    "digest_stream",
    "file_inventory",
    "hash_bytes",
    "hash_file",
    "hash_json",
    "hash_text",
    "now_utc",
    "read_json",
    "tree_hash",
    "validate_embeddings",
    "validate_identifier",
    "validate_vector",
    "write_canonical_json",
]
