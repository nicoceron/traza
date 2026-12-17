"""Immutable private objects shared by a checkpoint and its daily recovery copies."""

from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
from pathlib import Path

MANIFEST = "state/files-v3.json"
PREFIXES = (
    "object-store/traza-reports/reports/",
    "tenant-documents/traza-private/tenant-documents/",
)
KEY = re.compile(r"private/v3/[0-9a-f]{32}-[0-9a-f]{64}")


def parse_manifest(payload: bytes) -> dict[str, str]:
    entries = json.loads(payload)
    if not isinstance(entries, dict):
        raise ValueError("Invalid file manifest")
    for name, key in entries.items():
        if (
            not name.startswith(PREFIXES)
            or any(part in ("", "..", ".") for part in name.split("/"))
            or not isinstance(key, str)
            or not KEY.fullmatch(key)
        ):
            raise ValueError("Invalid private file reference")
    return entries


def matches(path: Path, key: str) -> bool:
    if path.is_symlink() or not path.is_file():
        return False
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest() == key[-64:]


def files(work: Path):
    for directory in ("object-store", "tenant-documents"):
        root = work / directory
        if root.is_symlink() or not root.is_dir():
            raise ValueError("Invalid private storage root")
        for parent, dirs, names in os.walk(root, onerror=_fail):
            folder = Path(parent)
            if any((folder / name).is_symlink() for name in dirs + names):
                raise ValueError("Invalid private storage entry")
            for name in names:
                if not name.startswith(".cpdi-staging-"):
                    yield (folder / name).relative_to(work).as_posix()


def _fail(error):
    raise error


def version(path: Path):
    info = path.stat()
    return (info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)


class PrivateFiles:
    """Publish only changed bytes. A restored cache must match its committed manifest."""

    def __init__(self):
        self.known = {}

    def restore(self, work: Path, payload: bytes, get, write):
        entries = parse_manifest(payload)
        existing = set(files(work))
        for name, key in entries.items():
            path = work / name
            if not matches(path, key):
                data = get(key)
                if data is None or hashlib.sha256(data).hexdigest() != key[-64:]:
                    raise ValueError("Private object missing or damaged")
                path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
                write(path, data, overwrite=True)
            self.known[name] = (version(path), key)
        # A cached copy must never resurrect a purged file after a restart.
        for name in existing - entries.keys():
            (work / name).unlink()

    def snapshot(self, work: Path, put) -> bytes:
        selected = {}
        for name in files(work):
            if not name.startswith(PREFIXES):
                raise ValueError("Unexpected private file")
            path = work / name
            current = version(path)
            cached = self.known.get(name)
            if not cached or cached[0] != current:
                data = path.read_bytes()
                if current != version(path):
                    raise ValueError("File changed during publication")
                # Fresh identity for each publication, even for identical bytes. This
                # prevents a concurrent sweep of a previous, retired incarnation.
                key = f"private/v3/{secrets.token_hex(16)}-{hashlib.sha256(data).hexdigest()}"
                if not put(key, data):
                    raise OSError("Private object publication failed")
                self.known[name] = (current, key)
            selected[name] = self.known[name]
        self.known = selected
        return json.dumps({k: v[1] for k, v in selected.items()}, sort_keys=True).encode()
