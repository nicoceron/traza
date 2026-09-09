#!/usr/bin/env python3
"""Freeze the existing Docker inputs; never identify dirty source as a Git commit.

Docker accepts this archive as a documented stdin build context:
https://docs.docker.com/build/concepts/context/#local-tarballs
No credentials, raw lakes, dependencies or local build output are included.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import tarfile
from pathlib import Path

INPUTS = (
    ".dockerignore",
    "Dockerfile.api",
    "Dockerfile.dagster",
    "Dockerfile.web",
    "pyproject.toml",
    "uv.lock",
    "packages",
    "apps",
    "api",
    "ops",
    "migrations",
    "templates/reports",
    "releases/native_stack_r1/data",
)
EXCLUDED_PARTS = {"node_modules", "dist", "__pycache__", ".pytest_cache", ".ruff_cache", ".scratch"}
EXCLUDED_SUFFIXES = {".pyc", ".pyo", ".parquet", ".xls", ".xlsx", ".zip", ".pem", ".key", ".env"}


def digest(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def selected(path: Path) -> bool:
    return not (
        EXCLUDED_PARTS.intersection(path.parts)
        or path.suffix in EXCLUDED_SUFFIXES
        or path.name.startswith(".env")
        or path.name.endswith(("-wal", "-shm", "-journal"))
    )


def package(root: Path, output: Path) -> dict:
    archive = output / "context.tar.gz"
    if archive.exists():
        raise ValueError("SNAPSHOT_ALREADY_EXISTS")
    files: list[Path] = []
    for name in INPUTS:
        source = root / name
        if not source.exists():
            raise ValueError(f"MISSING_BUILD_INPUT:{name}")
        candidates = source.rglob("*") if source.is_dir() else [source]
        for path in candidates:
            relative = path.relative_to(root)
            if not selected(relative):
                continue
            if path.is_symlink():
                raise ValueError(f"SYMLINK_BUILD_INPUT:{relative}")
            if path.is_file():
                files.append(relative)
    output.mkdir(parents=True, exist_ok=True)
    fingerprints = {str(p): digest(root / p) for p in sorted(files)}
    with tarfile.open(archive, "w:gz") as tar:
        for path in sorted(files):
            tar.add(root / path, arcname=str(path), recursive=False)
    if any(digest(root / p) != fingerprints[str(p)] for p in files):
        raise ValueError("BUILD_INPUT_CHANGED_DURING_FREEZE")
    context_hash = digest(archive)
    receipt = {
        "kind": "content_snapshot",
        "release_id": "sha-" + context_hash[:40],
        "context_tar_sha256": context_hash,
        "context_bytes": archive.stat().st_size,
        "base_git_commit": subprocess.check_output(
            ["git", "rev-parse", "HEAD"],  # noqa: S607 - fixed local read-only CLI
            cwd=root,
            text=True,
        ).strip(),
        "source_is_git_commit": False,
        "files": fingerprints,
    }
    (output / "source-snapshot.json").write_text(json.dumps(receipt, indent=2) + "\n")
    return {k: v for k, v in receipt.items() if k != "files"}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(package(args.root.resolve(), args.output.resolve())))
