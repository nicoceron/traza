"""Internal streaming, hashing, and path-safety helpers."""

from __future__ import annotations

import hashlib
import os
from collections.abc import Iterator
from pathlib import Path
from typing import BinaryIO

from cpdi_contracts import HashRef, ObjectKey

CHUNK_BYTES = 1024 * 1024


def iter_chunks(reader: BinaryIO) -> Iterator[bytes]:
    while chunk := reader.read(CHUNK_BYTES):
        yield chunk


def hash_reader(reader: BinaryIO) -> tuple[HashRef, int]:
    digest = hashlib.sha256()
    size = 0
    for chunk in iter_chunks(reader):
        digest.update(chunk)
        size += len(chunk)
    return HashRef(hex_digest=digest.hexdigest()), size


def hash_file(path: Path) -> tuple[HashRef, int]:
    with path.open("rb") as reader:
        return hash_reader(reader)


def validate_prefix(prefix: str) -> str:
    if not prefix or prefix.startswith("/") or "\\" in prefix:
        raise ValueError("OBJECT_PREFIX_INVALID")
    if ".." in prefix.split("/"):
        raise ValueError("OBJECT_PREFIX_INVALID")
    return prefix


def safe_local_path(bucket_root: Path, key: ObjectKey) -> Path:
    root = bucket_root.resolve(strict=True)
    candidate = root.joinpath(*key.root.split("/"))
    resolved_parent = candidate.parent.resolve(strict=False)
    if not resolved_parent.is_relative_to(root):
        raise ValueError("OBJECT_KEY_ESCAPES_BUCKET")
    return candidate


def fsync_directory(directory: Path) -> None:
    try:
        descriptor = os.open(directory, os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def require_purgeable(key: ObjectKey, prefixes: tuple[str, ...]) -> None:
    """Only explicitly configured purge prefixes may lose final immutable objects."""
    text = key.root
    if not prefixes or not any(text.startswith(prefix) for prefix in prefixes):
        raise ValueError("OBJECT_PURGE_FORBIDDEN")
    if ".." in text.split("/") or text.endswith("/"):
        raise ValueError("OBJECT_PURGE_FORBIDDEN")
