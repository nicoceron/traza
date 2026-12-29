"""Cloudflare Container lifecycle helper for Traza.

Top-level imports stay stdlib-only so the container supervisor uses minimal RAM
and starts immediately. Heavy analytical/API modules load only inside build-time
`prewarm` or the short-lived `mint-viewer` helper.

Subcommands:
  prewarm      Build secret-free public artifacts directly inside RUNTIME_ROOT
               at image build time: optional SECOP II fixture tables, DANE
               Market Profile activation manifest, DuckLake catalog, empty
               migrated app.sqlite schema, pre-seeded catalog.sqlite, and
               optionally the Supersociedades 6cat company directory
               (`--with-company-directory`). Zero secrets are written.
  mint-viewer  Mint an ephemeral least-privilege viewer bearer token for the BFF.
  serve        Restore durable state from Cloudflare R2 (when configured), boot
               FastAPI (127.0.0.1:8000) and Node Web/BFF (0.0.0.0:3000), sync
               changes periodically, and checkpoint to R2 on SIGTERM shutdown.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import http.client
import io
import json
import os
import secrets
import shutil
import signal
import socketserver
import sqlite3
import subprocess
import sys
import tarfile
import tempfile
import time
import urllib.error
import urllib.request
import zipfile
from contextlib import closing
from pathlib import Path
from typing import Any

if __package__:
    from .private_files import MANIFEST, PrivateFiles, files
else:
    from private_files import MANIFEST, PrivateFiles, files

REPOSITORY_ROOT = Path(__file__).resolve().parents[2]
DATA_ROOT = REPOSITORY_ROOT / "releases" / "native_stack_r1" / "data"
WEB_ROOT = REPOSITORY_ROOT / "apps" / "web"

CLOUDFLARE_TRUSTED_PROXY_CIDRS = (
    "127.0.0.1/32,::1/128,10.0.0.0/8,172.16.0.0/12,192.168.0.0/16,100.64.0.0/10"
)
_PERSISTED_SECRET_NAMES = ("callback", "pepper", "entity-key", "oidc-cookie-secret")
_OIDC_ENV_KEYS = (
    "CPDI_OIDC_ISSUER",
    "CPDI_OIDC_CLIENT_ID",
    "CPDI_OIDC_CLIENT_SECRET",
    "CPDI_OIDC_COOKIE_SECRET",
    "CPDI_OIDC_CLIENT_SECRET_FILE",
    "CPDI_OIDC_COOKIE_SECRET_FILE",
    "CPDI_CUSTOMER_PUBLIC_ORIGIN",
)


def _runtime_root() -> Path:
    return Path(os.environ.get("TRAZA_RUNTIME_ROOT", "/app/runtime"))


def _release_id() -> str:
    return os.environ.get("TRAZA_RELEASE_ID", "traza-cloudflare-worker")


def _ensure_repo_on_path() -> None:
    root = str(REPOSITORY_ROOT)
    if root not in sys.path:
        sys.path.insert(0, root)


def _write_private_secret(path: Path, payload: bytes, *, overwrite: bool = False) -> None:
    if path.exists() and not overwrite:
        path.chmod(0o600)
        return
    tmp = path.parent / f".{path.name}.{secrets.token_hex(6)}.tmp"
    descriptor = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(tmp, path)
        path.chmod(0o600)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


def _wait_for_http(
    url: str,
    process: subprocess.Popen[bytes],
    *,
    timeout_seconds: float,
    label: str,
    log_path: Path,
) -> None:
    deadline = time.monotonic() + timeout_seconds
    last_error = ""
    while time.monotonic() < deadline:
        if process.poll() is not None:
            tail = log_path.read_text("utf-8", errors="replace")[-3000:]
            raise RuntimeError(f"{label} exited early (code {process.returncode}):\n{tail}")
        try:
            with urllib.request.urlopen(url, timeout=3.0) as response:  # noqa: S310
                if response.status == 200:
                    return
                last_error = f"HTTP {response.status}"
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            last_error = str(exc)
        time.sleep(0.2)
    tail = log_path.read_text("utf-8", errors="replace")[-3000:]
    raise TimeoutError(f"Timed out waiting for {label} at {url} ({last_error}):\n{tail}")


def _terminate_process(process: subprocess.Popen[bytes] | None) -> None:
    if process is None or process.poll() is not None:
        return
    process.terminate()
    try:
        process.wait(timeout=10)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=5)


def _checkpoint_sqlite(db_path: Path) -> None:
    if not db_path.is_file():
        return
    with closing(sqlite3.connect(db_path)) as conn:
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")


def _sqlite_backup_bytes(db_path: Path) -> bytes:
    """Create a crash-consistent online SQLite snapshot and return its bytes."""
    with tempfile.NamedTemporaryFile(prefix="traza-snap-", suffix=".sqlite", delete=False) as tmp:
        snap_path = Path(tmp.name)
    try:
        with closing(sqlite3.connect(db_path)) as src, closing(sqlite3.connect(snap_path)) as dst:
            src.backup(dst)
            # R2 stores one file. No committed pages may depend on a WAL sidecar.
            dst.execute("PRAGMA journal_mode=DELETE")
            dst.execute("SELECT tenant_id FROM billing_workspace LIMIT 1").fetchone()
            if dst.execute("PRAGMA quick_check").fetchone() != ("ok",):
                raise sqlite3.DatabaseError("Invalid application checkpoint")
        return snap_path.read_bytes()
    finally:
        snap_path.unlink(missing_ok=True)


def _safe_extract_tar_gz(archive_bytes: bytes, destination: Path) -> None:
    destination.mkdir(parents=True, exist_ok=True)
    root = destination.resolve()
    with tarfile.open(fileobj=io.BytesIO(archive_bytes), mode="r:gz") as archive:
        for member in archive.getmembers():
            if member.issym() or member.islnk() or member.isdev():
                raise ValueError(f"Unsafe archive member type: {member.name}")
            if member.name.startswith("/") or ".." in Path(member.name).parts:
                raise ValueError(f"Unsafe archive member path: {member.name}")
            target = (root / member.name).resolve()
            if target != root and root not in target.parents:
                raise ValueError(f"Archive member escapes destination: {member.name}")
            if member.isdir():
                target.mkdir(parents=True, exist_ok=True)
            elif member.isfile():
                target.parent.mkdir(parents=True, exist_ok=True)
                extracted = archive.extractfile(member)
                if extracted is None:
                    continue
                tmp = target.parent / f".{target.name}.{secrets.token_hex(4)}.tmp"
                try:
                    tmp.write_bytes(extracted.read())
                    os.replace(tmp, target)
                finally:
                    tmp.unlink(missing_ok=True)


def _dir_fingerprint(directory: Path) -> tuple[tuple[str, int, int], ...]:
    if not directory.is_dir():
        return ()
    entries: list[tuple[str, int, int]] = []
    for path in sorted(directory.rglob("*")):
        if path.is_file() and not path.is_symlink():
            st = path.stat()
            entries.append((str(path.relative_to(directory)), st.st_size, st.st_mtime_ns))
    return tuple(entries)


def _sqlite_fingerprint(db_path: Path) -> tuple[tuple[str, int, int], ...]:
    entries: list[tuple[str, int, int]] = []
    for suffix in ("", "-wal"):
        candidate = Path(f"{db_path}{suffix}")
        if candidate.is_file():
            st = candidate.stat()
            entries.append((candidate.name, st.st_size, st.st_mtime_ns))
    return tuple(entries)


_CHECKPOINT = "state/checkpoint-v2.zip"
_BUDGET = "state/buyer-attempts.sqlite"
_PARTS = (
    "state/app.sqlite",
    "state/runtime-secrets.json",
    "work/object-store.tar.gz",
    "work/tenant-documents.tar.gz",
    _BUDGET,
)


class _R2Bridge:
    """Persist mutable runtime state to Cloudflare R2 via the Worker outbound proxy."""

    def __init__(self, base_url: str) -> None:
        self.node = os.getenv("TRAZA_NODE", "local")
        self.generation = os.getenv("TRAZA_GENERATION", "offline")
        self.preparing = os.environ.get("TRAZA_PREPARE") == "1"
        self.objects = PrivateFiles()
        self.base_url = base_url.rstrip("/")
        self._bridge_token = os.environ.pop("TRAZA_CHECKPOINT_TOKEN", "")
        if (
            self._bridge_token
            and self.base_url != "https://traza.nicocerond.workers.dev/api/origin"
        ):
            raise RuntimeError("TRAZA_INVALID_CHECKPOINT_ORIGIN")
        self.etag: str | None = None
        self.demoted = False
        self._pending_nonce: str | None = None
        self._budget_fp = ()
        self._last_app_fp: tuple[tuple[str, int, int], ...] = ()
        self._last_obj_fp: tuple[tuple[str, int, int], ...] = ()
        self._last_doc_fp: tuple[tuple[str, int, int], ...] = ()

    def pulse(self):
        """The elected generation must come directly from the routing authority."""
        req = urllib.request.Request(self.base_url + "/pulse", method="POST")  # noqa: S310
        req.add_header("User-Agent", "TrazaCheckpoint/1.0 (+https://traza.nicocerond.workers.dev)")
        req.add_unredirected_header("X-Traza-Node", self.node)
        req.add_unredirected_header("X-Traza-Generation", self.generation)
        req.add_unredirected_header("Authorization", f"Bearer {self._bridge_token}")
        with urllib.request.urlopen(req, timeout=7) as response:  # noqa: S310
            if response.status != 200 or response.url != req.full_url:
                raise RuntimeError("TRAZA_PULSE_INVALID")
            return json.loads(response.read(2048))

    def _get(self, key: str) -> bytes | None:
        url = f"{self.base_url}/{key}"
        req = urllib.request.Request(url, method="GET")  # noqa: S310
        if self._bridge_token:
            req.add_header(
                "User-Agent", "TrazaCheckpoint/1.0 (+https://traza.nicocerond.workers.dev)"
            )
            if self.preparing:
                req.add_unredirected_header("X-Traza-Prepare", "1")
            req.add_unredirected_header("X-Traza-Node", self.node)
            req.add_unredirected_header("X-Traza-Generation", self.generation)
            req.add_unredirected_header("Authorization", f"Bearer {self._bridge_token}")
        try:
            with urllib.request.urlopen(req, timeout=15.0) as resp:  # noqa: S310
                if resp.status != 200:
                    raise RuntimeError(f"TRAZA_R2_READ_FAILED key={key} status={resp.status}")
                if key == _CHECKPOINT:
                    self.etag = resp.headers.get("ETag")
                    if not self.etag:
                        raise RuntimeError("TRAZA_R2_ETAG_REQUIRED")
                body = resp.read()
                if not body:
                    raise RuntimeError(f"TRAZA_R2_EMPTY_OBJECT key={key}")
                return body
        except urllib.error.HTTPError as exc:
            if exc.code == 404:
                return None
            raise RuntimeError(f"TRAZA_R2_READ_FAILED key={key} status={exc.code}") from None
        except (urllib.error.URLError, TimeoutError, OSError):
            raise RuntimeError(f"TRAZA_R2_READ_FAILED key={key}") from None

    def _put_blob(self, key: str, data: bytes) -> bool:
        return self._send(data, key)

    def _put(self, payload: bytes) -> bool:
        return self._send(payload, _CHECKPOINT)

    def _probe_checkpoint(self) -> tuple[str, dict[str, Any] | None] | None:
        req = urllib.request.Request(f"{self.base_url}/{_CHECKPOINT}", method="GET")  # noqa: S310
        if self._bridge_token:
            req.add_header(
                "User-Agent", "TrazaCheckpoint/1.0 (+https://traza.nicocerond.workers.dev)"
            )
            req.add_unredirected_header("X-Traza-Node", self.node)
            req.add_unredirected_header("X-Traza-Generation", self.generation)
            req.add_unredirected_header("Authorization", f"Bearer {self._bridge_token}")
        try:
            with urllib.request.urlopen(req, timeout=15.0) as resp:  # noqa: S310
                if resp.status != 200:
                    return None
                etag = resp.headers.get("ETag")
                body = resp.read()
                if not etag or not body:
                    return None
        except urllib.error.HTTPError as exc:
            if exc.code == 409:
                self.demoted = True
                print("TRAZA_R2_DEMOTED", file=sys.stderr, flush=True)
            return None
        except (urllib.error.URLError, http.client.HTTPException, TimeoutError, OSError):
            return None
        writer: dict[str, Any] | None = None
        try:
            with zipfile.ZipFile(io.BytesIO(body)) as archive:
                if "state/writer.json" in archive.namelist():
                    parsed = json.loads(archive.read("state/writer.json").decode("utf-8"))
                    if isinstance(parsed, dict):
                        writer = parsed
        except (zipfile.BadZipFile, KeyError, UnicodeDecodeError, json.JSONDecodeError, OSError):
            return None
        return etag, writer

    def _reconcile_checkpoint(self, *, on_precondition: bool) -> str:
        """Reconcile remote checkpoint ownership after 412 or an ambiguous PUT timeout."""
        probed = self._probe_checkpoint()
        if self.demoted:
            return "conflict"
        if probed is None:
            return "unknown"
        remote_etag, writer = probed
        same_writer = (
            isinstance(writer, dict)
            and writer.get("node") == self.node
            and writer.get("generation") == self.generation
        )
        if not same_writer:
            if not on_precondition and self.etag and remote_etag == self.etag:
                return "unknown"
            self.demoted = True
            print("TRAZA_R2_WRITER_CONFLICT", file=sys.stderr, flush=True)
            return "conflict"
        if self._pending_nonce and writer.get("nonce") == self._pending_nonce:
            self.etag = remote_etag
            print("TRAZA_R2_CHECKPOINT_RECONCILED", file=sys.stderr, flush=True)
            return "committed"
        self.etag = remote_etag
        print("TRAZA_R2_ETAG_REFRESHED", file=sys.stderr, flush=True)
        return "refresh"

    def _send(self, payload: bytes, key: str, *, _retrying: bool = False) -> bool:
        if self.preparing:
            raise RuntimeError("TRAZA_STANDBY_READ_ONLY")
        if self.demoted:
            return False
        condition = {"If-Match": self.etag} if self.etag else {"If-None-Match": "*"}
        if key != _CHECKPOINT:
            condition = {"If-None-Match": "*"}
        req = urllib.request.Request(  # noqa: S310
            f"{self.base_url}/{key}",
            data=payload,
            method="PUT",
            headers={"Content-Type": "application/zip", **condition},
        )
        if self._bridge_token:
            req.add_header(
                "User-Agent", "TrazaCheckpoint/1.0 (+https://traza.nicocerond.workers.dev)"
            )
            req.add_unredirected_header("X-Traza-Node", self.node)
            req.add_unredirected_header("X-Traza-Generation", self.generation)
            req.add_unredirected_header("Authorization", f"Bearer {self._bridge_token}")
        try:
            with urllib.request.urlopen(req, timeout=20.0) as resp:  # noqa: S310
                etag = resp.headers.get("ETag")
                if resp.status != 200 or not etag:
                    return False
                if key == _CHECKPOINT:
                    self.etag = etag
                return True
        except urllib.error.HTTPError as exc:
            if exc.code == 409:
                self.demoted = True
                print("TRAZA_R2_DEMOTED", file=sys.stderr, flush=True)
                return False
            if exc.code == 412 and key == _CHECKPOINT:
                outcome = self._reconcile_checkpoint(on_precondition=True)
                if outcome == "committed":
                    return True
                if outcome == "refresh" and not _retrying:
                    return self._send(payload, key, _retrying=True)
                return False
            print(
                f"TRAZA_R2_CHECKPOINT_UNCONFIRMED status={exc.code}",
                file=sys.stderr,
                flush=True,
            )
            return False
        except (urllib.error.URLError, http.client.HTTPException, TimeoutError, OSError):
            if key == _CHECKPOINT:
                outcome = self._reconcile_checkpoint(on_precondition=False)
                if outcome == "committed":
                    return True
                if outcome == "refresh" and not _retrying:
                    return self._send(payload, key, _retrying=True)
            print("TRAZA_R2_CHECKPOINT_UNCONFIRMED", file=sys.stderr, flush=True)
            return False

    def restore(self, runtime_root: Path, *, offline: Path | None = None) -> None:
        checkpoint = offline.read_bytes() if offline else self._get(_CHECKPOINT)
        parts = {}
        if checkpoint is not None:
            with zipfile.ZipFile(io.BytesIO(checkpoint)) as archive:
                expected = (
                    ("state/app.sqlite", "state/runtime-secrets.json", _BUDGET, MANIFEST)
                    if MANIFEST in archive.namelist()
                    else _PARTS
                )
                if MANIFEST in expected and "state/writer.json" in archive.namelist():
                    expected = (*expected, "state/writer.json")
                if sorted(archive.namelist()) != sorted(expected):
                    raise RuntimeError("TRAZA_R2_INCOMPLETE_CHECKPOINT")
                parts = {key: archive.read(key) for key in expected}
                if MANIFEST in parts and archive.comment != hashlib.sha256(
                    parts[MANIFEST]
                ).hexdigest().encode("ascii"):
                    raise RuntimeError("TRAZA_INVALID_FILE_MANIFEST")
            budget = runtime_root / "state/buyer-discovery/cache.sqlite"
            budget.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            for suffix in ("-wal", "-shm"):
                Path(f"{budget}{suffix}").unlink(missing_ok=True)
            if parts[_BUDGET]:
                _write_private_secret(budget, parts[_BUDGET], overwrite=True)
                with closing(sqlite3.connect(budget)) as ledger:
                    if ledger.execute("PRAGMA quick_check").fetchone() != ("ok",):
                        raise RuntimeError("TRAZA_R2_INVALID_LEDGER")
                self._budget_fp = _sqlite_fingerprint(budget)
        elif os.getenv("TRAZA_MIGRATE_LEGACY") == "1":
            # One release only. Never initialize an empty or mismatched bucket.
            parts = {key: self._get(key) for key in _PARTS if key != _BUDGET}
        else:
            raise RuntimeError("TRAZA_R2_CHECKPOINT_REQUIRED")
        secrets_dir = runtime_root / "secrets"
        state_dir = runtime_root / "state"
        work_dir = runtime_root / "work"
        secrets_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        secrets_dir.chmod(0o700)

        raw_secrets = parts["state/runtime-secrets.json"]
        raw_db = parts["state/app.sqlite"]
        if not raw_db or not raw_secrets:
            raise RuntimeError("TRAZA_R2_INCOMPLETE_STATE")
        if raw_secrets is not None:
            try:
                parsed = json.loads(raw_secrets.decode("utf-8"))
                if not isinstance(parsed, dict) or any(
                    not isinstance(parsed.get(name), str)
                    or len(parsed[name].strip()) < 32
                    or not parsed[name].isascii()
                    for name in _PERSISTED_SECRET_NAMES
                ):
                    raise ValueError("Incomplete runtime configuration")
                for name in _PERSISTED_SECRET_NAMES:
                    _write_private_secret(
                        secrets_dir / name, parsed[name].encode("ascii"), overwrite=True
                    )
                print("TRAZA_R2_RESTORE_SECRETS_OK", flush=True)
            except (ValueError, OSError):
                raise RuntimeError("TRAZA_R2_INVALID_SECRET_BUNDLE") from None

        if raw_db is not None:
            app_db = state_dir / "app.sqlite"
            tmp_db = state_dir / f".app.restore.{secrets.token_hex(4)}.sqlite"
            try:
                _write_private_secret(tmp_db, raw_db)
                # sqlite3.Connection.__exit__ only ends a transaction. Close the
                # handle before rename so future opens use the live WAL path.
                with closing(sqlite3.connect(tmp_db)) as conn:
                    check = conn.execute("PRAGMA quick_check").fetchone()
                    if not check or check[0] != "ok":
                        raise ValueError("SQLite quick_check failed")
                    # A structurally valid but unrelated SQLite file must not bootstrap.
                    conn.execute("SELECT tenant_id FROM identity_tenant LIMIT 1").fetchone()
                    if conn.execute("PRAGMA foreign_key_check").fetchone():
                        raise ValueError("Invalid foreign key in checkpoint")
                for sidecar in ("-wal", "-shm"):
                    Path(f"{app_db}{sidecar}").unlink(missing_ok=True)
                os.replace(tmp_db, app_db)
                self._last_app_fp = _sqlite_fingerprint(app_db)
                print(f"TRAZA_R2_RESTORE_DB_OK bytes={len(raw_db)}", flush=True)
            except (sqlite3.Error, ValueError, OSError):
                tmp_db.unlink(missing_ok=True)
                raise RuntimeError("TRAZA_R2_INVALID_DATABASE") from None

        if MANIFEST in parts:
            self.objects.restore(work_dir, parts[MANIFEST], self._get, _write_private_secret)
            print(f"TRAZA_FILES_RESTORED count={len(self.objects.known)}", flush=True)
        else:
            # Legacy snapshots contain both directories. Never merge in stale cached files.
            for name in files(work_dir):
                (work_dir / name).unlink()
            for key, subdir in (
                ("work/object-store.tar.gz", work_dir / "object-store"),
                ("work/tenant-documents.tar.gz", work_dir / "tenant-documents"),
            ):
                archive_bytes = parts[key]
                if archive_bytes:
                    if raw_db is None:
                        raise RuntimeError("TRAZA_R2_ORPHAN_ARCHIVE")
                    try:
                        _safe_extract_tar_gz(archive_bytes, subdir)
                        print(f"TRAZA_R2_RESTORE_DIR_OK key={key}", flush=True)
                    except (tarfile.TarError, ValueError, OSError, EOFError):
                        raise RuntimeError(f"TRAZA_R2_INVALID_ARCHIVE key={key}") from None
        self._last_obj_fp = _dir_fingerprint(work_dir / "object-store")
        self._last_doc_fp = _dir_fingerprint(work_dir / "tenant-documents")
        if MANIFEST not in parts:
            # Migrate existing objects before admitting traffic, even on an idle deployment.
            self._last_app_fp = ()

    def sync(self, runtime_root: Path, *, force: bool = False) -> bool:
        try:
            return self._checkpoint(runtime_root, force)
        except (sqlite3.Error, OSError, ValueError, tarfile.TarError):
            print("TRAZA_R2_SYNC_FAILED", file=sys.stderr, flush=True)
            return False

    def _checkpoint(self, root: Path, force: bool) -> bool:
        db = root / "state/app.sqlite"
        budget = root / "state/buyer-discovery/cache.sqlite"
        obj = root / "work/object-store"
        docs = root / "work/tenant-documents"
        if not db.is_file():
            raise RuntimeError("TRAZA_DATABASE_MISSING")
        for attempt in range(3):
            if self.demoted:
                return False
            current = (
                _sqlite_fingerprint(db),
                _sqlite_fingerprint(budget),
                _dir_fingerprint(obj),
                _dir_fingerprint(docs),
            )
            if (
                not force
                and self.etag
                and current
                == (self._last_app_fp, self._budget_fp, self._last_obj_fp, self._last_doc_fp)
            ):
                return True
            bundle = {
                name: (root / "secrets" / name).read_text("ascii").strip()
                for name in _PERSISTED_SECRET_NAMES
            }
            if any(len(value) < 32 for value in bundle.values()):
                raise RuntimeError("TRAZA_R2_INVALID_SECRET_BUNDLE")
            nonce = secrets.token_hex(16)
            buf = io.BytesIO()
            with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED, compresslevel=2) as archive:
                archive.writestr("state/runtime-secrets.json", json.dumps(bundle, sort_keys=True))
                archive.writestr("state/app.sqlite", _sqlite_backup_bytes(db))
                archive.writestr(_BUDGET, _budget_copy(budget) if budget.is_file() else b"")
                manifest = self.objects.snapshot(root / "work", self._put_blob)
                # Make each takeover a new ETag even when restoring an unchanged database.
                archive.writestr(
                    "state/writer.json",
                    json.dumps(
                        {
                            "node": self.node,
                            "generation": self.generation,
                            "nonce": nonce,
                        }
                    ),
                )
                archive.writestr(MANIFEST, manifest)
                archive.comment = hashlib.sha256(manifest).hexdigest().encode("ascii")
            # If files changed during packing, retry from a new database snapshot.
            if current[2:] != (_dir_fingerprint(obj), _dir_fingerprint(docs)):
                if attempt < 2:
                    continue
                return False
            self._pending_nonce = nonce
            try:
                if not self._put(buf.getvalue()):
                    return False
            finally:
                self._pending_nonce = None
            self._last_app_fp, self._budget_fp, self._last_obj_fp, self._last_doc_fp = current
            return True
        return False


class _LocalCheckpoint(_R2Bridge):
    """Local offline recovery exercise with the same archive format as R2."""

    def __init__(self, path: Path):
        super().__init__("")
        self.path = path

    def _get(self, key: str) -> bytes:
        return (self.path.parent / key).read_bytes()

    def _put_blob(self, key: str, data: bytes) -> bool:
        path = self.path.parent / key
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        _write_private_secret(path, data)
        return True

    def _put(self, payload: bytes) -> bool:
        _write_private_secret(self.path, payload, overwrite=True)
        self.etag = hashlib.sha256(payload).hexdigest()
        return True


def _budget_copy(path: Path) -> bytes:
    # Carry only metering into the next instance. Public object references
    # must never survive without the corresponding disposable cache files.
    with closing(sqlite3.connect(path)) as src, closing(sqlite3.connect(":memory:")) as ledger:
        src.backup(ledger)
        ledger.execute("DELETE FROM cache")
        ledger.execute("DELETE FROM attempts WHERE started <= ?", (time.time() - 86400,))
        ledger.commit()
        ledger.execute("VACUUM")
        return ledger.serialize()


def _checkpoint_server(root: Path, bridge: _R2Bridge, env: dict):
    # Only the local BFF can request a barrier. One supervisor writes R2,
    # serializing browser saves with timed and shutdown checkpoints.
    class Barrier(socketserver.BaseRequestHandler):
        def handle(self):
            success = bridge.sync(root, force=True)
            self.request.sendall(b"OK" if success else b"ERROR")

    path = root / "secrets/checkpoint.sock"
    path.unlink(missing_ok=True)
    env["TRAZA_CHECKPOINT_SOCKET"] = str(path)
    server = socketserver.UnixStreamServer(str(path), Barrier)
    server.timeout = 0.25
    return server


def _configure_oidc(
    api_env: dict[str, str],
    web_env: dict[str, str],
    *,
    secrets_dir: Path,
    public_base_url: str,
) -> bool:
    """Wire Authlib OIDC settings into API and BFF when provider credentials are set."""
    issuer = os.environ.get("CPDI_OIDC_ISSUER", "").strip()
    client_id = os.environ.get("CPDI_OIDC_CLIENT_ID", "").strip()
    client_secret = os.environ.get("CPDI_OIDC_CLIENT_SECRET", "").strip()
    cookie_secret_override = os.environ.get("CPDI_OIDC_COOKIE_SECRET", "").strip()
    customer_origin = (
        os.environ.get("CPDI_CUSTOMER_PUBLIC_ORIGIN", "").strip() or public_base_url
    ).rstrip("/")

    for key in _OIDC_ENV_KEYS:
        api_env.pop(key, None)
        web_env.pop(key, None)

    if not any((issuer, client_id, client_secret, cookie_secret_override)):
        return False
    if not (issuer and client_id and client_secret):
        raise RuntimeError("TRAZA_OIDC_CONFIGURATION_INCOMPLETE")
    if cookie_secret_override and len(cookie_secret_override.strip()) < 32:
        raise RuntimeError("TRAZA_OIDC_COOKIE_SECRET_TOO_SHORT")

    client_secret_file = secrets_dir / "oidc-client-secret"
    cookie_secret_file = secrets_dir / "oidc-cookie-secret"
    _write_private_secret(client_secret_file, client_secret.encode("utf-8"), overwrite=True)
    if cookie_secret_override:
        _write_private_secret(
            cookie_secret_file, cookie_secret_override.encode("utf-8"), overwrite=True
        )
    else:
        _write_private_secret(cookie_secret_file, secrets.token_hex(32).encode("ascii"))

    api_env.update(
        {
            "CPDI_OIDC_ISSUER": issuer,
            "CPDI_OIDC_CLIENT_ID": client_id,
            "CPDI_OIDC_CLIENT_SECRET_FILE": str(client_secret_file),
            "CPDI_OIDC_COOKIE_SECRET_FILE": str(cookie_secret_file),
            "CPDI_CUSTOMER_PUBLIC_ORIGIN": customer_origin,
        }
    )
    web_env["CPDI_CUSTOMER_PUBLIC_ORIGIN"] = customer_origin
    return True


def prewarm(
    *,
    catalog_mode: str = "full",
    with_company_directory: bool = False,
    skip_secop_fixtures: bool = False,
) -> int:
    """Build secret-free public demo artifacts at container image build time."""
    _ensure_repo_on_path()
    from ops.runtime.company_directory import CompanyDirectory
    from scripts.run_local_demo import (
        build_secop_fixture_tables,
        ensure_dane_activation,
        ensure_ducklake_initialized,
    )

    from cpdi_api.runtime import (
        RuntimeClock,
        RuntimeIds,
        _reconcile_legacy_socrata_catalog_aliases,
        _seed_external_metadata_manifest,
        _seed_materialized_registry,
        _seed_socrata_public_metadata_registry,
    )
    from cpdi_app_state import SQLiteApplicationState
    from cpdi_catalog_state import SQLiteCatalogState

    runtime_root = _runtime_root()
    release_id = _release_id()
    state = runtime_root / "state"
    work = runtime_root / "work"
    cache = runtime_root / "cache"
    for directory in (state, work, cache, work / "query-temp", work / "object-store"):
        directory.mkdir(parents=True, exist_ok=True)

    summary = {} if skip_secop_fixtures else build_secop_fixture_tables(work / "tables")
    activation_path = ensure_dane_activation(runtime_root, release_id=release_id)
    ensure_ducklake_initialized(runtime_root)

    # Pre-apply the empty app.sqlite schema migrations using a throwaway pepper
    # (no tenants, no API clients, and no secrets are written to app.sqlite).
    app_db = state / "app.sqlite"
    clock = RuntimeClock()
    ids = RuntimeIds()
    with tempfile.TemporaryDirectory() as tmpdir:
        throwaway_pepper = Path(tmpdir) / "pepper"
        _write_private_secret(throwaway_pepper, secrets.token_hex(32).encode("ascii"))
        app_state = SQLiteApplicationState(
            app_db,
            clock=clock,
            id_factory=ids,
            pepper_file=throwaway_pepper,
            production=False,
        )
        app_state.initialize()
    _checkpoint_sqlite(app_db)

    # Pre-seed public catalog metadata records directly into runtime_root/state/catalog.sqlite
    # so container wake-up does zero copying or JSONL seeding.
    catalog_db = state / "catalog.sqlite"
    catalog_state = SQLiteCatalogState(
        catalog_db,
        clock=clock,
        id_factory=ids,
        production=False,
    )
    catalog_state.initialize()
    if catalog_mode == "full":
        socrata_seeded = _seed_socrata_public_metadata_registry(
            catalog_state,
            DATA_ROOT / "socrata-public-metadata-manifest.json",
            clock=clock,
        )
        _reconcile_legacy_socrata_catalog_aliases(catalog_state)
        external_seeded = _seed_external_metadata_manifest(
            catalog_state,
            DATA_ROOT / "external-metadata-manifest.json",
            clock=clock,
        )
        external_count = sum(external_seeded.values())
    elif catalog_mode == "materialized":
        socrata_seeded = _seed_materialized_registry(
            catalog_state,
            DATA_ROOT / "materialized-socrata-registry.json",
            clock=clock,
        )
        external_count = 0
    else:
        raise ValueError(f"Unsupported catalog_mode: {catalog_mode}")
    _checkpoint_sqlite(catalog_db)

    company_candidates = 0
    if with_company_directory:
        company_dir = state / "company-directory"
        company_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        company_dir.chmod(0o700)
        directory_result = asyncio.run(CompanyDirectory(company_dir).refresh())
        company_candidates = int(directory_result.get("candidate_count", 0))
        _checkpoint_sqlite(company_dir / "directory.sqlite")
        (company_dir / "refresh.lock").unlink(missing_ok=True)

    total_rows = sum(item["rows"] for item in summary.values())
    print(
        f"TRAZA_PREWARM_OK tables={len(summary)} rows={total_rows} "
        f"catalog_socrata={socrata_seeded} catalog_external={external_count} "
        f"company_candidates={company_candidates} activation={activation_path}",
        flush=True,
    )
    return 0


def mint_viewer() -> int:
    """Mint an ephemeral viewer-only bearer token into runtime_root/secrets."""
    _ensure_repo_on_path()
    from scripts.run_local_demo import ensure_viewer_token

    runtime_root = _runtime_root()
    token = ensure_viewer_token(
        runtime_root / "state" / "app.sqlite",
        runtime_root / "secrets" / "pepper",
        runtime_root / "secrets" / "public-reader-token",
    )
    sys.stdout.write(token)
    return 0


def public_app():
    """Prepare the catalog before election and bootstrap only against the final restore."""
    from ops.runtime.api_entrypoint import app
    from scripts.run_local_demo import ensure_viewer_token

    root = _runtime_root()
    if os.getenv("TRAZA_PREPARE") == "1":
        from ops.runtime.api_entrypoint import (
            RuntimeClock,
            logger,
            runtime_startup_lock,
            services,
            settings,
        )

        from cpdi_api.runtime import bootstrap_runtime_database

        # All catalog work is complete. No listener, application DB handles
        # or bootstrap credentials may carry over from this disposable copy.
        (root / "secrets/prepared").touch(mode=0o600)
        generation = sys.stdin.readline().strip()
        if not generation:
            raise RuntimeError("TRAZA_ACTIVATION_MISSING")
        os.environ["TRAZA_GENERATION"] = generation
        os.environ.pop("TRAZA_PREPARE", None)
        with runtime_startup_lock(settings.common.state_dir):
            state = services.application_state
            state.initialize()
            bootstrap_runtime_database(state, settings, logger, RuntimeClock())
            state.register_internal_service("source-monitor")

    ensure_viewer_token(
        root / "state/app.sqlite", root / "secrets/pepper", root / "secrets/public-reader-token"
    )
    return app


def serve() -> int:
    """Restore R2 state if configured, boot FastAPI + Node BFF, and sync on exit."""
    os.umask(0o077)
    api_port = int(os.environ.get("TRAZA_API_PORT", "8000"))
    web_port = int(os.environ.get("PORT", "3000"))
    public_base_url = os.environ.get(
        "TRAZA_PUBLIC_BASE_URL", "https://traza.nicocerond.workers.dev"
    )
    r2_bridge_url = os.environ.get("TRAZA_R2_BRIDGE_URL", "").strip()
    sync_interval = float(os.environ.get("TRAZA_R2_SYNC_INTERVAL_SECONDS", "10"))
    runtime_root = _runtime_root()
    release_id = _release_id()

    state = runtime_root / "state"
    work = runtime_root / "work"
    cache = runtime_root / "cache"
    secrets_dir = runtime_root / "secrets"
    logs_dir = runtime_root / "logs"
    for directory in (
        state,
        work,
        cache,
        logs_dir,
        work / "query-temp",
        work / "object-store",
        work / "tenant-documents",
    ):
        directory.mkdir(parents=True, exist_ok=True)
    secrets_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    secrets_dir.chmod(0o700)

    r2_bridge = _R2Bridge(r2_bridge_url) if r2_bridge_url else None
    preparing = os.getenv("TRAZA_PREPARE") == "1"
    if preparing and not r2_bridge:
        raise RuntimeError("TRAZA_STANDBY_NEEDS_R2")
    if r2_bridge is not None:
        r2_bridge.restore(runtime_root)
    elif offline := os.environ.get("TRAZA_OFFLINE_CHECKPOINT"):
        if (
            public_base_url != "https://localhost:9443"
            or os.getenv("TRAZA_POLAR_ENVIRONMENT") == "production"
        ):
            raise RuntimeError("TRAZA_OFFLINE_RESTORE_LOCAL_ONLY")
        target = Path(offline)
        if not target.is_absolute() or target.is_symlink() or target.parent.stat().st_mode & 0o077:
            raise RuntimeError("TRAZA_OFFLINE_ARCHIVE_REQUIRES_PRIVATE_DIRECTORY")
        r2_bridge = _LocalCheckpoint(target)
        if target.is_file():
            r2_bridge.restore(runtime_root, offline=target)
        elif not (state / "app.sqlite").is_file():
            raise RuntimeError("TRAZA_OFFLINE_CHECKPOINT_REQUIRED")

    callback_file = secrets_dir / "callback"
    pepper_file = secrets_dir / "pepper"
    entity_key_file = secrets_dir / "entity-key"
    oidc_cookie_file = secrets_dir / "oidc-cookie-secret"
    for path in (callback_file, pepper_file, entity_key_file, oidc_cookie_file):
        _write_private_secret(path, secrets.token_hex(32).encode("ascii"))

    receiver = os.environ.pop("TRAZA_RECEIVER_KEY", "").encode()
    api_env = dict(os.environ)
    api_env.pop("TRAZA_MANAGED_CHECKPOINT", None)
    if receiver:
        if len(receiver) != 64 or not r2_bridge or os.getenv("TRAZA_JOBS_ENABLED") != "1":
            raise RuntimeError("TRAZA_RECEIVER_CONFIGURATION_INVALID")
        for name, data in {
            "TRAZA_RECEIVER_FILE": receiver,
            "CPDI_WEBHOOK_VAULT_KEY_FILE": base64.urlsafe_b64encode(
                hmac.digest(receiver, b"traza-webhook-vault-v1", "sha256")
            ),
            "CPDI_WEBHOOK_ENDPOINTS_FILE": b'{"version":1,"tenants":{}}',
        }.items():
            path = secrets_dir / name.lower()
            _write_private_secret(path, data, overwrite=True)
            api_env[name] = str(path)
        api_env["TRAZA_CHECKPOINT_SOCKET"] = str(secrets_dir / "checkpoint.sock")
    jobs = os.getenv("TRAZA_JOBS_ENABLED") == "1"
    if jobs:
        if r2_bridge is None or not all(
            os.getenv(k) for k in ("CPDI_CLAMD_HOST", "CPDI_CLAMD_PORT")
        ):
            raise RuntimeError("TRAZA_JOBS_REQUIRE_STORAGE_AND_SCANNER")
        for folder in ("object-store", "tenant-documents"):
            (work / folder).chmod(0o700)
        shared = Path("/run/traza-jobs")
        shared.chmod(0o700)
        _write_private_secret(shared / "callback", callback_file.read_bytes(), overwrite=True)
        api_env["TRAZA_MANAGED_CHECKPOINT"] = "1"
        api_env["CPDI_COUNTERPARTY_PORTAL_ORIGIN"] = public_base_url
    api_env["TRAZA_RUNTIME_ROOT"] = str(runtime_root)
    api_env.update(
        {
            "CPDI_ENVIRONMENT": "production",
            "CPDI_RELEASE_ID": release_id,
            "CPDI_API_ACTIVATION_FILE": str(state / "release-activation.json"),
            "CPDI_STATE_DIR": str(state),
            "CPDI_WORK_DIR": str(work),
            "CPDI_CACHE_DIR": str(cache),
            "CPDI_LOG_LEVEL": "INFO",
            "LITESTREAM_ENABLED": "false",
            "CPDI_LITESTREAM_REQUIRED": "false",
            "EDGE_MODE": "direct",
            "TRUSTED_PROXY_CIDRS": CLOUDFLARE_TRUSTED_PROXY_CIDRS,
            "PUBLIC_BASE_URL": public_base_url,
            "CORS_ALLOWED_ORIGINS": public_base_url,
            "API_BIND_HOST": "127.0.0.1",
            "API_BIND_PORT": str(api_port),
            "API_MAX_REQUEST_BYTES": "5000000",
            "API_MAX_CONCURRENT_REQUESTS": "32",
            "CATALOG_DB_PATH": str(state / "catalog.sqlite"),
            "APP_DB_PATH": str(state / "app.sqlite"),
            "DUCKLAKE_CATALOG_PATH": str(state / "ducklake_catalog.sqlite"),
            "QUERY_TEMPORARY_DIRECTORY": str(work / "query-temp"),
            "QUERY_APPROVED_SCHEMAS": "gold,report",
            "QUERY_DEFAULT_MAX_ROWS": "250",
            "QUERY_HARD_MAX_ROWS": "1000",
            "QUERY_MAX_RESULT_BYTES": "2000000",
            "QUERY_TIMEOUT_SECONDS": "15",
            "QUERY_MAX_THREADS": "1",
            "QUERY_MEMORY_LIMIT_MB": "512",
            "INTERNAL_CALLBACK_SECRET_FILE": str(callback_file),
            "APP_TOKEN_PEPPER_FILE": str(pepper_file),
            "ENTITY_IDENTIFIER_KEY_FILE": str(entity_key_file),
            "CPDI_BOOTSTRAP_API_TOKEN_FILE": str(state / "bootstrap-api-token"),
            "CPDI_OBJECT_STORE": "local",
            "OBJECT_STORE_LOCAL_ROOT": str(work / "object-store"),
            "CPDI_RETAINED_TABLES_ROOT": str(work / "tables"),
            "CPDI_RELEASE_PORTFOLIO_PATH": str(DATA_ROOT / "priority-source-portfolio.json"),
            "CPDI_GEOGRAPHY_REFERENCE_PATH": str(DATA_ROOT / "geography"),
            "CPDI_DANE_MARKET_PROFILE_PATH": str(
                DATA_ROOT / "dane-decision-backbone-2026-09-04.json.gz"
            ),
            "CPDI_MATERIALIZED_REGISTRY_PATH": str(
                DATA_ROOT / "materialized-socrata-registry.json"
            ),
            "CPDI_DECISION_READS_ENABLED": "true",
            "CPDI_BUYER_DISCOVERY_ENABLED": "true",
            "CPDI_ORGANIZATION_READS_ENABLED": "true",
            "CPDI_ONTOLOGY_COVERAGE_ENABLED": "true",
            "CPDI_ENTITY_GOLD_READY": "false",
            "AGENT_ENABLED": "false",
            "PYTHONUNBUFFERED": "1",
        }
    )

    web_env = dict(os.environ)
    oidc_enabled = _configure_oidc(
        api_env,
        web_env,
        secrets_dir=secrets_dir,
        public_base_url=public_base_url,
    )

    polar_keys = (
        "TRAZA_POLAR_ENVIRONMENT",
        "TRAZA_POLAR_ORGANIZATION",
        "TRAZA_POLAR_PRODUCT",
        "TRAZA_POLAR_TOKEN",
        "TRAZA_POLAR_WEBHOOK",
    )
    for key in polar_keys:
        web_env.pop(key, None)
    if any(api_env.get(key) for key in polar_keys):
        if not oidc_enabled or not all(api_env.get(key) for key in polar_keys):
            raise RuntimeError("TRAZA_POLAR_CONFIGURATION_INCOMPLETE")
        for name in ("TRAZA_POLAR_TOKEN", "TRAZA_POLAR_WEBHOOK"):
            path = secrets_dir / name.lower()
            _write_private_secret(path, api_env.pop(name).encode(), overwrite=True)
            api_env[name + "_FILE"] = str(path)

    api_log_path = logs_dir / "api.log"
    web_log_path = logs_dir / "web.log"
    api_proc: subprocess.Popen[bytes] | None = None
    web_proc: subprocess.Popen[bytes] | None = None
    private_proc: subprocess.Popen[bytes] | None = None
    barrier = None
    checkpoint_enabled = False
    stop_requested = False

    def _handle_signal(_signum: int, _frame: Any) -> None:
        nonlocal stop_requested
        stop_requested = True

    signal.signal(signal.SIGINT, _handle_signal)
    signal.signal(signal.SIGTERM, _handle_signal)

    try:
        with api_log_path.open("wb") as api_log, web_log_path.open("wb") as web_log:
            prepared = secrets_dir / "prepared"
            prepared.unlink(missing_ok=True)
            api_proc = subprocess.Popen(  # noqa: S603
                [
                    sys.executable,
                    "-m",
                    "uvicorn",
                    "deploy.cloudflare.container_runtime:public_app",
                    "--factory",
                    "--no-access-log",
                    "--host",
                    "127.0.0.1",
                    "--port",
                    str(api_port),
                ],
                cwd=REPOSITORY_ROOT,
                env=api_env,
                stdout=api_log,
                stderr=api_log,
                stdin=subprocess.PIPE if preparing else subprocess.DEVNULL,
            )
            if preparing:
                if not r2_bridge or not api_proc.stdin:
                    raise RuntimeError("TRAZA_STANDBY_PIPE_MISSING")
                deadline = time.monotonic() + 120
                while not prepared.exists():
                    if stop_requested:
                        return 0
                    if api_proc.poll() is not None or time.monotonic() > deadline:
                        raise RuntimeError("TRAZA_PREPARATION_FAILED")
                    time.sleep(0.1)
                print("TRAZA_STANDBY_PREPARED", flush=True)
                while not stop_requested:
                    if api_proc.poll() is not None:
                        raise RuntimeError("TRAZA_STANDBY_EXITED")
                    if shutil.disk_usage(work).free < 5 * 1024**3:
                        raise RuntimeError("TRAZA_STANDBY_LOW_DISK")
                    try:
                        assignment = r2_bridge.pulse()
                    except (OSError, ValueError):
                        time.sleep(2)
                        continue
                    if assignment["active"] == r2_bridge.node:
                        if assignment.get("parent") != r2_bridge.generation:
                            raise RuntimeError("TRAZA_STANDBY_STALE")
                        break
                    if assignment["generation"] != r2_bridge.generation:
                        raise RuntimeError("TRAZA_STANDBY_STALE")
                    prepared.touch()
                    time.sleep(1.1 if assignment["failures"] else 2.5)
                if stop_requested:
                    return 0
                prepared.unlink()
                r2_bridge.generation = assignment["generation"]
                r2_bridge.preparing = False
                # Always re-read the elected checkpoint, even when the standby
                # snapshot looks identical. All process-local credentials must
                # match. Rotation forces a clean bootstrap via the controller.
                bundle = [(secrets_dir / n).read_bytes() for n in _PERSISTED_SECRET_NAMES]
                r2_bridge.restore(runtime_root)
                if bundle != [(secrets_dir / n).read_bytes() for n in _PERSISTED_SECRET_NAMES]:
                    raise RuntimeError("TRAZA_STANDBY_KEYS_ROTATED")
                api_env["TRAZA_GENERATION"] = r2_bridge.generation
                web_env["TRAZA_GENERATION"] = r2_bridge.generation
                api_env.pop("TRAZA_PREPARE", None)
                api_proc.stdin.write((r2_bridge.generation + "\n").encode("ascii"))
                api_proc.stdin.close()
                print("TRAZA_STANDBY_ACTIVATED", flush=True)
            _wait_for_http(
                f"http://127.0.0.1:{api_port}/health/ready",
                api_proc,
                timeout_seconds=90.0,
                label="Traza API",
                log_path=api_log_path,
            )

            if jobs:
                with (logs_dir / "internal.log").open("wb") as private_log:
                    private_proc = subprocess.Popen(
                        [
                            sys.executable,
                            "-m",
                            "uvicorn",
                            "ops.runtime.api_entrypoint:internal_app",
                            "--no-access-log",
                            "--host",
                            "127.0.0.1",
                            "--port",
                            "8001",
                        ],
                        cwd=REPOSITORY_ROOT,
                        env=api_env,
                        stdout=private_log,
                        stderr=private_log,
                    )
            viewer_token = (secrets_dir / "public-reader-token").read_text("ascii").strip()
            web_env.update(
                {
                    "PORT": str(web_port),
                    "CPDI_UPSTREAM_API_BASE_URL": f"http://127.0.0.1:{api_port}",
                    "CPDI_ALLOW_LOCAL_HTTP_UPSTREAM": "true",
                    "CPDI_PUBLIC_READ_BEARER": viewer_token,
                }
            )
            # Prove the initial checkpoint before opening the public port.
            if r2_bridge is not None and not r2_bridge.sync(runtime_root, force=True):
                raise RuntimeError("TRAZA_R2_INITIAL_SYNC_FAILED")
            if r2_bridge is not None:
                barrier = _checkpoint_server(runtime_root, r2_bridge, web_env)
            checkpoint_enabled = True
            node_bin = shutil.which("node") or "/usr/local/bin/node"
            web_proc = subprocess.Popen(  # noqa: S603
                [node_bin, str(WEB_ROOT / "server.mjs")],
                cwd=REPOSITORY_ROOT,
                env=web_env,
                stdout=web_log,
                stderr=web_log,
            )
            _wait_for_http(
                f"http://127.0.0.1:{web_port}/healthz",
                web_proc,
                timeout_seconds=30.0,
                label="Traza Web/BFF",
                log_path=web_log_path,
            )
            _wait_for_http(
                f"http://127.0.0.1:{web_port}/api/cpdi-public?path=%2Fhealth%2Fready",
                web_proc,
                timeout_seconds=30.0,
                label="Traza BFF->API proxy",
                log_path=web_log_path,
            )

            print(
                f"TRAZA_CLOUDFLARE_CONTAINER_READY port={web_port} "
                f"r2={'on' if r2_bridge else 'off'} oidc={'on' if oidc_enabled else 'off'}",
                flush=True,
            )

            last_sync = time.monotonic()
            while not stop_requested:
                if private_proc is not None and private_proc.poll() is not None:
                    print("TRAZA_INTERNAL_LISTENER_STOPPED", file=sys.stderr, flush=True)
                    return 1
                if api_proc.poll() is not None:
                    sys.stderr.write(api_log_path.read_text("utf-8", errors="replace")[-4000:])
                    return 1
                if web_proc.poll() is not None:
                    sys.stderr.write(web_log_path.read_text("utf-8", errors="replace")[-4000:])
                    return 1
                if r2_bridge is not None and (time.monotonic() - last_sync) >= sync_interval:
                    if not r2_bridge.sync(runtime_root):
                        print("TRAZA_R2_SYNC_FAILED", file=sys.stderr, flush=True)
                    last_sync = time.monotonic()
                if r2_bridge is not None and r2_bridge.demoted:
                    print("TRAZA_R2_DEMOTED_STOPPING", file=sys.stderr, flush=True)
                    return 1
                if barrier:
                    barrier.handle_request()
                    if r2_bridge is not None and r2_bridge.demoted:
                        print("TRAZA_R2_DEMOTED_STOPPING", file=sys.stderr, flush=True)
                        return 1
                else:
                    time.sleep(0.25)
            return 0
    finally:
        if barrier:
            barrier.server_close()
        _terminate_process(web_proc)
        _terminate_process(private_proc)
        _terminate_process(api_proc)
        if checkpoint_enabled and r2_bridge is not None and not r2_bridge.demoted:
            _checkpoint_sqlite(state / "app.sqlite")
            if not r2_bridge.sync(runtime_root, force=True):
                raise RuntimeError("TRAZA_R2_FINAL_SYNC_FAILED")


def main(argv: list[str] | None = None) -> int:
    args = argv if argv is not None else sys.argv[1:]
    command = args[0] if args else "serve"
    if command == "prewarm":
        catalog_mode = "full"
        with_company_directory = False
        skip_secop_fixtures = False
        idx = 1
        while idx < len(args):
            if args[idx] == "--catalog" and idx + 1 < len(args):
                catalog_mode = args[idx + 1]
                idx += 2
            elif args[idx] == "--skip-secop-fixtures":
                skip_secop_fixtures = True
                idx += 1
            elif args[idx] == "--with-company-directory":
                with_company_directory = True
                idx += 1
            else:
                print(
                    "Usage: container_runtime.py prewarm [--catalog full|materialized] "
                    "[--with-company-directory] [--skip-secop-fixtures]",
                    file=sys.stderr,
                )
                return 2
        return prewarm(
            catalog_mode=catalog_mode,
            with_company_directory=with_company_directory,
            skip_secop_fixtures=skip_secop_fixtures,
        )
    if command == "mint-viewer":
        return mint_viewer()
    if command == "serve":
        return serve()
    print(f"Unknown command: {command}", file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
