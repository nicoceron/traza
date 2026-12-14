"""Immutable versioned R2 release publisher & hydrator for the Supersociedades 6cat directory.

Publishes verified, gzip-compressed standalone SQLite snapshots under:
  release/v1/6cat/{compressed_sha256}/directory.sqlite.gz
  release/v1/6cat/{compressed_sha256}/manifest.json
  release/v1/6cat/current.json

Respects operator catalog adoption (`source_generations.py`): hydrating updates
only `directory.sqlite` (the candidate baseline), never bypassing or overwriting
an operator-promoted catalog generation head under `generations/`.
"""

from __future__ import annotations

import asyncio
import gzip
import hashlib
import io
import json
import os
import re
import secrets
import sqlite3
import sys
import tempfile
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from cpdi_contracts import canonical_json_dumps
from ops.runtime.r2_evidence_store import (
    MAX_MANIFEST_BYTES,
    MAX_RELEASE_OBJECT_BYTES,
    R2HttpTransport,
    R2Transport,
)

RELEASE_PREFIX = "release/v1/6cat"
CURRENT_KEY = f"{RELEASE_PREFIX}/current.json"
MAX_UNCOMPRESSED_BYTES = 128 * 1024 * 1024
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")


def _write_private_file(path: Path, data: bytes) -> None:
    tmp = path.parent / f".{path.name}.{secrets.token_hex(6)}.tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(tmp, path)
        path.chmod(0o600)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


def _backup_and_inspect_directory(db_path: Path) -> tuple[bytes, dict[str, Any]]:
    if not db_path.is_file():
        raise FileNotFoundError(f"Directory database missing: {db_path}")
    with tempfile.NamedTemporaryFile(prefix="traza-6cat-", suffix=".sqlite", delete=False) as tmp:
        snap_path = Path(tmp.name)
    try:
        with closing(sqlite3.connect(db_path)) as src, closing(sqlite3.connect(snap_path)) as dst:
            src.backup(dst)
            dst.execute("PRAGMA journal_mode=DELETE")
            check = dst.execute("PRAGMA quick_check").fetchone()
            if check != ("ok",):
                raise ValueError(f"Directory quick_check failed: {check}")
            row = dst.execute(
                "SELECT manifest FROM directory_snapshot WHERE singleton=1"
            ).fetchone()
            if row is None or not isinstance(row[0], str):
                raise ValueError("Directory snapshot manifest missing")
            snapshot_manifest = json.loads(row[0])
            count_row = dst.execute("SELECT count(*) FROM directory_candidate").fetchone()
            candidate_count = int(count_row[0]) if count_row else 0
            if candidate_count <= 0:
                raise ValueError("Directory contains zero candidates")
        raw_bytes = snap_path.read_bytes()
        if len(raw_bytes) > MAX_UNCOMPRESSED_BYTES:
            raise ValueError("Directory exceeds uncompressed size bound")
        return raw_bytes, {
            "candidate_count": candidate_count,
            "snapshot_manifest": snapshot_manifest,
        }
    finally:
        snap_path.unlink(missing_ok=True)


def _gzip_deterministic(raw_bytes: bytes) -> bytes:
    buf = io.BytesIO()
    with gzip.GzipFile(filename="", mode="wb", fileobj=buf, compresslevel=6, mtime=0) as gz:
        gz.write(raw_bytes)
    return buf.getvalue()


def _gunzip_bounded(gz_bytes: bytes, *, max_bytes: int = MAX_UNCOMPRESSED_BYTES) -> bytes:
    with gzip.GzipFile(fileobj=io.BytesIO(gz_bytes), mode="rb") as gz:
        data = gz.read(max_bytes + 1)
    if len(data) > max_bytes:
        raise ValueError("Decompressed directory exceeds size bound")
    return data


def _transport_from_env() -> R2HttpTransport | None:
    bridge_url = os.environ.get("TRAZA_R2_BRIDGE_URL", "").strip()
    if not bridge_url:
        return None
    token_file_raw = os.environ.get("TRAZA_EVIDENCE_TOKEN_FILE", "").strip()
    token_file = Path(token_file_raw) if token_file_raw else None
    token = None if token_file else os.environ.get("TRAZA_CHECKPOINT_TOKEN", "").strip()
    if not token and not (token_file and token_file.is_file()):
        return None
    return R2HttpTransport(bridge_url, token=token, token_file=token_file, timeout_seconds=30.0)


def publish_directory_release(
    directory_root: Path,
    transport: R2Transport,
    *,
    refresh: bool = True,
) -> dict[str, Any]:
    """Refresh (optional), verify, compress, and publish a versioned 6cat release to R2."""
    directory_root = Path(directory_root)
    directory_root.mkdir(mode=0o700, parents=True, exist_ok=True)
    directory_root.chmod(0o700)

    if refresh:
        from ops.runtime.company_directory import CompanyDirectory

        with tempfile.TemporaryDirectory(prefix="stage-6cat-", dir=directory_root) as stage_dir:
            stage_root = Path(stage_dir)
            stage_root.chmod(0o700)
            asyncio.run(CompanyDirectory(stage_root).refresh())
            raw_bytes, info = _backup_and_inspect_directory(stage_root / "directory.sqlite")
    else:
        raw_bytes, info = _backup_and_inspect_directory(directory_root / "directory.sqlite")

    gz_bytes = _gzip_deterministic(raw_bytes)
    if len(gz_bytes) > MAX_RELEASE_OBJECT_BYTES:
        raise ValueError("Compressed directory exceeds R2 object bound")

    compressed_sha = hashlib.sha256(gz_bytes).hexdigest()
    uncompressed_sha = hashlib.sha256(raw_bytes).hexdigest()

    existing = transport.get(CURRENT_KEY, max_bytes=256 * 1024)
    previous_sha: str | None = None
    existing_etag: str | None = None
    if existing is not None:
        existing_etag = existing.etag
        try:
            prev_payload = json.loads(existing.data.decode("utf-8"))
            prev_gen = prev_payload.get("generation_sha256")
            if isinstance(prev_gen, str) and _SHA256_RE.fullmatch(prev_gen):
                previous_sha = prev_gen
        except (UnicodeDecodeError, json.JSONDecodeError):
            previous_sha = None

    archive_key = f"{RELEASE_PREFIX}/{compressed_sha}/directory.sqlite.gz"
    manifest_key = f"{RELEASE_PREFIX}/{compressed_sha}/manifest.json"
    if not transport.put_immutable(archive_key, gz_bytes, content_type="application/gzip"):
        raise OSError("Failed to publish directory release archive")

    snapshot_manifest = info["snapshot_manifest"]
    published_at = datetime.now(UTC).isoformat()
    manifest = {
        "schema_version": "directory-release/1",
        "source_id": "www.datos.gov.co:6cat-2gcs",
        "generation_sha256": compressed_sha,
        "compressed_sha256": compressed_sha,
        "uncompressed_sha256": uncompressed_sha,
        "compressed_bytes": len(gz_bytes),
        "uncompressed_bytes": len(raw_bytes),
        "candidate_count": info["candidate_count"],
        "revision_id": snapshot_manifest.get("revision_id"),
        "observed_at": snapshot_manifest.get("observed_at"),
        "published_at": published_at,
        "previous_generation_sha256": (previous_sha if previous_sha != compressed_sha else None),
    }
    manifest_bytes = canonical_json_dumps(manifest).encode("utf-8")
    if not transport.put_immutable(
        manifest_key, manifest_bytes, content_type="application/json; charset=utf-8"
    ):
        raise OSError("Failed to publish directory release manifest")

    if previous_sha != compressed_sha:
        pointer_bytes = canonical_json_dumps(
            {
                "schema_version": "directory-release-current/1",
                "generation_sha256": compressed_sha,
                "previous_generation_sha256": previous_sha,
                "manifest_key": manifest_key,
                "archive_key": archive_key,
                "candidate_count": info["candidate_count"],
                "published_at": published_at,
            }
        ).encode("utf-8")
        saved_etag = transport.put_conditional(CURRENT_KEY, pointer_bytes, etag=existing_etag)
        if saved_etag is None:
            raise OSError("Failed conditional update of directory release pointer")

    if refresh:
        _install_verified_directory(directory_root, raw_bytes, compressed_sha)
    return manifest


def _install_verified_directory(
    directory_root: Path, raw_bytes: bytes, generation_sha: str
) -> None:
    directory_root.mkdir(mode=0o700, parents=True, exist_ok=True)
    directory_root.chmod(0o700)
    target = directory_root / "directory.sqlite"
    staged = directory_root / f".directory.hydrate.{secrets.token_hex(6)}.sqlite"
    try:
        _write_private_file(staged, raw_bytes)
        with closing(sqlite3.connect(staged)) as conn:
            if conn.execute("PRAGMA quick_check").fetchone() != ("ok",):
                raise ValueError("Hydrated directory quick_check failed")
            count_row = conn.execute("SELECT count(*) FROM directory_candidate").fetchone()
            if not count_row or int(count_row[0]) <= 0:
                raise ValueError("Hydrated directory contains zero candidates")
        for sidecar in ("-wal", "-shm"):
            Path(f"{target}{sidecar}").unlink(missing_ok=True)
        os.replace(staged, target)
        target.chmod(0o600)
        _write_private_file(directory_root / ".release-sha256", generation_sha.encode("ascii"))
    except BaseException:
        staged.unlink(missing_ok=True)
        raise


def hydrate_directory_release(
    directory_root: Path,
    transport: R2Transport,
) -> dict[str, Any]:
    """Download and verify the approved R2 6cat generation when newer than local."""
    directory_root = Path(directory_root)
    current = transport.get(CURRENT_KEY, max_bytes=256 * 1024)
    if current is None:
        return {"status": "not_published"}
    pointer = json.loads(current.data.decode("utf-8"))
    if (
        not isinstance(pointer, dict)
        or pointer.get("schema_version") != "directory-release-current/1"
    ):
        raise ValueError("Invalid directory release pointer")
    generation_sha = pointer.get("generation_sha256")
    if not isinstance(generation_sha, str) or not _SHA256_RE.fullmatch(generation_sha):
        raise ValueError("Invalid directory generation SHA-256")

    marker = directory_root / ".release-sha256"
    target = directory_root / "directory.sqlite"
    if (
        target.is_file()
        and marker.is_file()
        and marker.read_text("ascii", errors="ignore").strip() == generation_sha
    ):
        return {"status": "up_to_date", "generation_sha256": generation_sha}

    manifest_key = f"{RELEASE_PREFIX}/{generation_sha}/manifest.json"
    archive_key = f"{RELEASE_PREFIX}/{generation_sha}/directory.sqlite.gz"
    manifest_obj = transport.get(manifest_key, max_bytes=MAX_MANIFEST_BYTES)
    if manifest_obj is None:
        raise FileNotFoundError("Directory release manifest missing")
    manifest = json.loads(manifest_obj.data.decode("utf-8"))
    if (
        not isinstance(manifest, dict)
        or manifest.get("schema_version") != "directory-release/1"
        or manifest.get("compressed_sha256") != generation_sha
        or not isinstance(manifest.get("uncompressed_sha256"), str)
        or not _SHA256_RE.fullmatch(manifest["uncompressed_sha256"])
        or type(manifest.get("candidate_count")) is not int
        or manifest["candidate_count"] <= 0
    ):
        raise ValueError("Directory release manifest failed validation")

    archive_obj = transport.get(archive_key, max_bytes=MAX_RELEASE_OBJECT_BYTES)
    if archive_obj is None:
        raise FileNotFoundError("Directory release archive missing")
    if (
        len(archive_obj.data) != manifest.get("compressed_bytes")
        or hashlib.sha256(archive_obj.data).hexdigest() != generation_sha
    ):
        raise ValueError("Directory release archive hash mismatch")

    raw_bytes = _gunzip_bounded(archive_obj.data)
    if (
        len(raw_bytes) != manifest.get("uncompressed_bytes")
        or hashlib.sha256(raw_bytes).hexdigest() != manifest["uncompressed_sha256"]
    ):
        raise ValueError("Decompressed directory hash mismatch")

    _install_verified_directory(directory_root, raw_bytes, generation_sha)
    return {
        "status": "hydrated",
        "generation_sha256": generation_sha,
        "candidate_count": manifest["candidate_count"],
    }


def main(argv: list[str] | None = None) -> int:
    args = argv if argv is not None else sys.argv[1:]
    if not args or args[0] not in {"publish", "hydrate"}:
        print(
            "Usage: python -m ops.runtime.directory_release <publish|hydrate> "
            "--root <path> [--no-refresh]",
            file=sys.stderr,
        )
        return 2
    action = args[0]
    root: Path | None = None
    refresh = True
    idx = 1
    while idx < len(args):
        if args[idx] == "--root" and idx + 1 < len(args):
            root = Path(args[idx + 1])
            idx += 2
        elif args[idx] == "--no-refresh":
            refresh = False
            idx += 1
        else:
            print(f"Unknown argument: {args[idx]}", file=sys.stderr)
            return 2
    if root is None:
        root = (
            Path(os.environ.get("TRAZA_RUNTIME_ROOT", "/app/runtime")) / "state/company-directory"
        )
    transport = _transport_from_env()
    if transport is None:
        if action == "publish" and refresh:
            # Fall back to local-only refresh if R2 bridge is unconfigured.
            from ops.runtime.company_directory import CompanyDirectory

            result = asyncio.run(CompanyDirectory(root).refresh())
            print(json.dumps({"status": "local_only", **result}, sort_keys=True), flush=True)
            return 0
        print(json.dumps({"status": "r2_unconfigured"}, sort_keys=True), flush=True)
        return 0
    if action == "publish":
        result = publish_directory_release(root, transport, refresh=refresh)
    else:
        result = hydrate_directory_release(root, transport)
    print(json.dumps(result, sort_keys=True), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
