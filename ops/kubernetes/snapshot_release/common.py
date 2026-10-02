"""Shared identities and fail-closed input checks for local release receipts."""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any

PREFIX = "ghcr.io/nicoceron/col-data-engine/"
SERVICES = ("api", "dagster", "web")


def snapshot_directory(value: str | Path) -> Path:
    """Require an explicit, existing absolute directory without symlink aliases."""
    path = Path(value)
    if not path.is_absolute() or not path.is_dir() or path.resolve() != path:
        raise ValueError("SNAPSHOT_DIRECTORY_MUST_BE_ABSOLUTE_AND_CANONICAL")
    return path


def file_identity(path: Path) -> list[int]:
    if not path.is_file() or path.is_symlink():
        raise ValueError("INPUT_FILE_UNSAFE:" + path.name)
    stat = path.stat()
    return [stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns]


def file_hash(path: Path) -> str:
    file_identity(path)
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def read_json(path: Path) -> Any:
    file_identity(path)
    return json.loads(path.read_text())


def source_metadata(snapshot: Path) -> dict:
    source = read_json(snapshot / "source-snapshot.json")
    context = source.get("context_tar_sha256", "")
    if (
        not re.fullmatch(r"[a-f0-9]{64}", context)
        or source.get("release_id") != "sha-" + context[:40]
        or not re.fullmatch(r"[a-f0-9]{40}", source.get("base_git_commit", ""))
        or source.get("kind") != "content_snapshot"
        or source.get("source_is_git_commit") is not False
    ):
        raise ValueError("FROZEN_SOURCE_BINDING")
    return source


def write_exclusive(path: Path, value: object) -> None:
    with path.open("x") as stream:
        if isinstance(value, str):
            stream.write(value)
        else:
            json.dump(value, stream, indent=2, sort_keys=True)
            stream.write("\n")


def app_migrations(source: dict) -> list[str]:
    """Derive expected migration ids from the frozen file inventory, never today's checkout."""
    ids = sorted(
        path.rsplit("/", 1)[1].split("__", 1)[0]
        for path in source["files"]
        if re.fullmatch(r"migrations/app/p05_[0-9]{4}__[^/]+\.sql", path)
    )
    if not ids or len(set(ids)) != len(ids):
        raise ValueError("FROZEN_MIGRATIONS_INVALID")
    return ids


def validate_scan(report: dict, *, reference: str, image_id: str) -> list[dict]:
    """Preserve the bounded LAN pilot gate and return visible unfixed OS findings."""
    if report.get("ArtifactType") != "container_image" or not report.get("Results"):
        raise ValueError("SCAN_SHAPE")
    metadata = report.get("Metadata", {})
    if metadata.get("ImageID") != image_id or metadata.get("RepoTags") != [reference]:
        raise ValueError("SCAN_IDENTITY")
    accepted = []
    for result in report["Results"]:
        for finding in result.get("Vulnerabilities") or []:
            severity, identifier = finding["Severity"], finding["VulnerabilityID"]
            if severity == "CRITICAL":
                raise ValueError("CRITICAL_VULNERABILITY:" + identifier)
            if severity == "HIGH":
                if finding.get("FixedVersion"):
                    raise ValueError("FIXABLE_HIGH:" + identifier)
                if result.get("Class") != "os-pkgs":
                    raise ValueError("UNFIXED_APPLICATION_HIGH:" + identifier)
                accepted.append({"id": identifier, "package": finding["PkgName"]})
    return accepted
