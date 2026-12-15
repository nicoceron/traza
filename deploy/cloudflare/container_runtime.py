"""Cloudflare Container lifecycle helper for Traza.

Top-level imports stay stdlib-only so the container supervisor uses minimal RAM
and starts immediately. Heavy analytical/API modules load only inside build-time
`prewarm` or the short-lived `mint-viewer` helper.

Subcommands:
  prewarm      Build secret-free public artifacts directly inside RUNTIME_ROOT
               at image build time: 6 SECOP II fixture retained tables, DANE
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
import io
import json
import os
import secrets
import shutil
import signal
import sqlite3
import subprocess
import sys
import tarfile
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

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
    with sqlite3.connect(db_path) as conn:
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")


def _sqlite_backup_bytes(db_path: Path) -> bytes:
    """Create a crash-consistent online SQLite snapshot and return its bytes."""
    with tempfile.NamedTemporaryFile(prefix="traza-snap-", suffix=".sqlite", delete=False) as tmp:
        snap_path = Path(tmp.name)
    try:
        with sqlite3.connect(db_path) as src, sqlite3.connect(snap_path) as dst:
            src.backup(dst)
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


def _pack_dir_tar_gz(source_dir: Path) -> bytes | None:
    if not source_dir.is_dir():
        return None
    files = sorted(p for p in source_dir.rglob("*") if p.is_file() and not p.is_symlink())
    if not files:
        return None
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as archive:
        for file_path in files:
            arcname = str(file_path.relative_to(source_dir))
            archive.add(file_path, arcname=arcname, recursive=False)
    return buf.getvalue()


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


class _R2Bridge:
    """Persist mutable runtime state to Cloudflare R2 via the Worker outbound proxy."""

    def __init__(self, base_url: str) -> None:
        self.base_url = base_url.rstrip("/")
        self._secrets_synced = False
        self._blocked_sync_keys: set[str] = set()
        self._last_app_fp: tuple[tuple[str, int, int], ...] = ()
        self._last_obj_fp: tuple[tuple[str, int, int], ...] = ()
        self._last_doc_fp: tuple[tuple[str, int, int], ...] = ()

    def _block_sync(self, key: str, reason: str) -> None:
        if key not in self._blocked_sync_keys:
            self._blocked_sync_keys.add(key)
            print(
                f"TRAZA_R2_SYNC_BLOCKED key={key} reason={reason}",
                file=sys.stderr,
                flush=True,
            )

    def _get(self, key: str) -> tuple[str, bytes | None]:
        """Fetch an object from the R2 bridge, distinguishing 404 absence from read failures."""
        url = f"{self.base_url}/{key}"
        req = urllib.request.Request(url, method="GET")  # noqa: S310
        try:
            with urllib.request.urlopen(req, timeout=15.0) as resp:  # noqa: S310
                if resp.status == 200:
                    return ("ok", resp.read())
                print(
                    f"TRAZA_R2_GET_WARN key={key} status={resp.status}", file=sys.stderr, flush=True
                )
                return ("error", None)
        except urllib.error.HTTPError as exc:
            if exc.code == 404:
                return ("missing", None)
            print(f"TRAZA_R2_GET_WARN key={key} status={exc.code}", file=sys.stderr, flush=True)
            return ("error", None)
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            print(f"TRAZA_R2_GET_WARN key={key} err={exc}", file=sys.stderr, flush=True)
            return ("error", None)

    def _put(self, key: str, payload: bytes, content_type: str) -> bool:
        if key in self._blocked_sync_keys:
            return False
        url = f"{self.base_url}/{key}"
        req = urllib.request.Request(  # noqa: S310
            url,
            data=payload,
            method="PUT",
            headers={"Content-Type": content_type},
        )
        try:
            with urllib.request.urlopen(req, timeout=20.0) as resp:  # noqa: S310
                return resp.status == 200
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            print(f"TRAZA_R2_PUT_WARN key={key} err={exc}", file=sys.stderr, flush=True)
            return False

    def restore(self, runtime_root: Path) -> None:
        secrets_dir = runtime_root / "secrets"
        state_dir = runtime_root / "state"
        work_dir = runtime_root / "work"
        secrets_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        secrets_dir.chmod(0o700)

        secrets_key = "state/runtime-secrets.json"
        secrets_status, raw_secrets = self._get(secrets_key)
        if secrets_status == "error":
            self._block_sync(secrets_key, "restore_read_failed")
        elif secrets_status == "ok":
            try:
                parsed = json.loads((raw_secrets or b"").decode("utf-8"))
                if not isinstance(parsed, dict):
                    raise ValueError("runtime-secrets payload is not a JSON object")
                restored_any = False
                for name in _PERSISTED_SECRET_NAMES:
                    value = parsed.get(name)
                    if isinstance(value, str) and len(value) >= 32:
                        _write_private_secret(
                            secrets_dir / name, value.encode("ascii"), overwrite=True
                        )
                        restored_any = True
                if restored_any:
                    self._secrets_synced = True
                    print("TRAZA_R2_RESTORE_SECRETS_OK", flush=True)
                else:
                    self._block_sync(secrets_key, "restore_empty_payload")
            except (UnicodeDecodeError, json.JSONDecodeError, ValueError) as exc:
                self._block_sync(secrets_key, "restore_corrupt")
                print(f"TRAZA_R2_RESTORE_SECRETS_WARN err={exc}", file=sys.stderr, flush=True)

        db_key = "state/app.sqlite"
        db_status, raw_db = self._get(db_key)
        if db_status == "error":
            self._block_sync(db_key, "restore_read_failed")
        elif db_status == "ok":
            app_db = state_dir / "app.sqlite"
            tmp_db = state_dir / f".app.restore.{secrets.token_hex(4)}.sqlite"
            try:
                if not raw_db:
                    raise ValueError("empty SQLite payload")
                tmp_db.write_bytes(raw_db)
                with sqlite3.connect(tmp_db) as conn:
                    check = conn.execute("PRAGMA quick_check").fetchone()
                    if not check or check[0] != "ok":
                        raise ValueError(f"SQLite quick_check failed: {check}")
                for sidecar in ("-wal", "-shm"):
                    Path(f"{app_db}{sidecar}").unlink(missing_ok=True)
                os.replace(tmp_db, app_db)
                self._last_app_fp = _sqlite_fingerprint(app_db)
                print(f"TRAZA_R2_RESTORE_DB_OK bytes={len(raw_db)}", flush=True)
            except (sqlite3.Error, ValueError, OSError) as exc:
                tmp_db.unlink(missing_ok=True)
                self._block_sync(db_key, "restore_corrupt")
                print(f"TRAZA_R2_RESTORE_DB_WARN err={exc}", file=sys.stderr, flush=True)

        for key, subdir in (
            ("work/object-store.tar.gz", work_dir / "object-store"),
            ("work/tenant-documents.tar.gz", work_dir / "tenant-documents"),
        ):
            dir_status, archive_bytes = self._get(key)
            if dir_status == "error":
                self._block_sync(key, "restore_read_failed")
            elif dir_status == "ok":
                try:
                    if not archive_bytes:
                        raise ValueError("empty archive payload")
                    _safe_extract_tar_gz(archive_bytes, subdir)
                    print(f"TRAZA_R2_RESTORE_DIR_OK key={key}", flush=True)
                except (tarfile.TarError, ValueError, OSError) as exc:
                    self._block_sync(key, "restore_corrupt")
                    print(
                        f"TRAZA_R2_RESTORE_DIR_WARN key={key} err={exc}",
                        file=sys.stderr,
                        flush=True,
                    )
        self._last_obj_fp = _dir_fingerprint(work_dir / "object-store")
        self._last_doc_fp = _dir_fingerprint(work_dir / "tenant-documents")

    def sync(self, runtime_root: Path, *, force: bool = False) -> None:
        secrets_dir = runtime_root / "secrets"
        state_dir = runtime_root / "state"
        work_dir = runtime_root / "work"

        secrets_key = "state/runtime-secrets.json"
        if secrets_key not in self._blocked_sync_keys and (force or not self._secrets_synced):
            bundle: dict[str, str] = {}
            for name in _PERSISTED_SECRET_NAMES:
                path = secrets_dir / name
                if path.is_file():
                    bundle[name] = path.read_text("ascii").strip()
            if bundle:
                payload = json.dumps(bundle, sort_keys=True).encode("utf-8")
                if self._put(secrets_key, payload, "application/json"):
                    self._secrets_synced = True

        db_key = "state/app.sqlite"
        app_db = state_dir / "app.sqlite"
        if db_key not in self._blocked_sync_keys and app_db.is_file():
            app_fp = _sqlite_fingerprint(app_db)
            if force or app_fp != self._last_app_fp:
                try:
                    snap = _sqlite_backup_bytes(app_db)
                    if self._put(db_key, snap, "application/vnd.sqlite3"):
                        self._last_app_fp = app_fp
                except (sqlite3.Error, OSError) as exc:
                    print(f"TRAZA_R2_SYNC_DB_WARN err={exc}", file=sys.stderr, flush=True)

        obj_key = "work/object-store.tar.gz"
        obj_dir = work_dir / "object-store"
        obj_fp = _dir_fingerprint(obj_dir)
        if (
            obj_key not in self._blocked_sync_keys
            and obj_fp
            and (force or obj_fp != self._last_obj_fp)
        ):
            packed = _pack_dir_tar_gz(obj_dir)
            if packed and self._put(obj_key, packed, "application/gzip"):
                self._last_obj_fp = obj_fp

        doc_key = "work/tenant-documents.tar.gz"
        doc_dir = work_dir / "tenant-documents"
        doc_fp = _dir_fingerprint(doc_dir)
        if (
            doc_key not in self._blocked_sync_keys
            and doc_fp
            and (force or doc_fp != self._last_doc_fp)
        ):
            packed = _pack_dir_tar_gz(doc_dir)
            if packed and self._put(doc_key, packed, "application/gzip"):
                self._last_doc_fp = doc_fp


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

    if not (issuer and client_id and client_secret):
        return False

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


def prewarm(*, catalog_mode: str = "full", with_company_directory: bool = False) -> int:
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

    summary = build_secop_fixture_tables(work / "tables")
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


def serve() -> int:
    """Restore R2 state if configured, boot FastAPI + Node BFF, and sync on exit."""
    api_port = int(os.environ.get("TRAZA_API_PORT", "8000"))
    web_port = int(os.environ.get("PORT", "3000"))
    public_base_url = os.environ.get(
        "TRAZA_PUBLIC_BASE_URL", "https://traza.nicocerond.workers.dev"
    )
    r2_bridge_url = os.environ.get("TRAZA_R2_BRIDGE_URL", "").strip()
    sync_interval = float(os.environ.get("TRAZA_R2_SYNC_INTERVAL_SECONDS", "30"))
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
    if r2_bridge is not None:
        r2_bridge.restore(runtime_root)

    callback_file = secrets_dir / "callback"
    pepper_file = secrets_dir / "pepper"
    entity_key_file = secrets_dir / "entity-key"
    oidc_cookie_file = secrets_dir / "oidc-cookie-secret"
    for path in (callback_file, pepper_file, entity_key_file, oidc_cookie_file):
        _write_private_secret(path, secrets.token_hex(32).encode("ascii"))

    api_env = dict(os.environ)
    api_env.update(
        {
            "CPDI_ENVIRONMENT": "development",
            "CPDI_RELEASE_ID": release_id,
            "CPDI_API_ACTIVATION_FILE": str(state / "release-activation.json"),
            "CPDI_STATE_DIR": str(state),
            "CPDI_WORK_DIR": str(work),
            "CPDI_CACHE_DIR": str(cache),
            "CPDI_LOG_LEVEL": "INFO",
            "LITESTREAM_ENABLED": "false",
            "CPDI_LITESTREAM_REQUIRED": "false",
            "CPDI_RUN_PRODUCTION_PREFLIGHT": "false",
            "EDGE_MODE": "direct",
            "TRUSTED_PROXY_CIDRS": CLOUDFLARE_TRUSTED_PROXY_CIDRS,
            "PUBLIC_BASE_URL": public_base_url,
            "CORS_ALLOWED_ORIGINS": public_base_url,
            "API_BIND_HOST": "127.0.0.1",
            "API_BIND_PORT": str(api_port),
            "API_MAX_REQUEST_BYTES": "5000000",
            "API_MAX_CONCURRENT_REQUESTS": "16",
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
            "CPDI_DOCUMENT_STORE_LOCAL_ROOT": str(work / "tenant-documents"),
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

    api_log_path = logs_dir / "api.log"
    web_log_path = logs_dir / "web.log"
    api_proc: subprocess.Popen[bytes] | None = None
    web_proc: subprocess.Popen[bytes] | None = None
    stop_requested = False

    def _handle_signal(_signum: int, _frame: Any) -> None:
        nonlocal stop_requested
        stop_requested = True

    signal.signal(signal.SIGINT, _handle_signal)
    signal.signal(signal.SIGTERM, _handle_signal)

    try:
        with api_log_path.open("wb") as api_log, web_log_path.open("wb") as web_log:
            api_proc = subprocess.Popen(  # noqa: S603
                [
                    sys.executable,
                    "-m",
                    "uvicorn",
                    "ops.runtime.api_entrypoint:app",
                    "--host",
                    "127.0.0.1",
                    "--port",
                    str(api_port),
                ],
                cwd=REPOSITORY_ROOT,
                env=api_env,
                stdout=api_log,
                stderr=api_log,
            )
            _wait_for_http(
                f"http://127.0.0.1:{api_port}/health/ready",
                api_proc,
                timeout_seconds=90.0,
                label="Traza API",
                log_path=api_log_path,
            )

            mint_env = dict(os.environ)
            mint_env["TRAZA_RUNTIME_ROOT"] = str(runtime_root)
            viewer_token = subprocess.check_output(  # noqa: S603
                [sys.executable, str(Path(__file__).resolve()), "mint-viewer"],
                cwd=REPOSITORY_ROOT,
                env=mint_env,
                text=True,
            ).strip()

            web_env.update(
                {
                    "PORT": str(web_port),
                    "CPDI_UPSTREAM_API_BASE_URL": f"http://127.0.0.1:{api_port}",
                    "CPDI_ALLOW_LOCAL_HTTP_UPSTREAM": "true",
                    "CPDI_PUBLIC_READ_BEARER": viewer_token,
                }
            )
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

            if r2_bridge is not None:
                r2_bridge.sync(runtime_root)

            print(
                f"TRAZA_CLOUDFLARE_CONTAINER_READY port={web_port} "
                f"r2={'on' if r2_bridge else 'off'} oidc={'on' if oidc_enabled else 'off'}",
                flush=True,
            )

            last_sync = time.monotonic()
            while not stop_requested:
                if api_proc.poll() is not None:
                    sys.stderr.write(api_log_path.read_text("utf-8", errors="replace")[-4000:])
                    return 1
                if web_proc.poll() is not None:
                    sys.stderr.write(web_log_path.read_text("utf-8", errors="replace")[-4000:])
                    return 1
                if r2_bridge is not None and (time.monotonic() - last_sync) >= sync_interval:
                    r2_bridge.sync(runtime_root)
                    last_sync = time.monotonic()
                time.sleep(0.25)
            return 0
    finally:
        _terminate_process(web_proc)
        _terminate_process(api_proc)
        if r2_bridge is not None:
            _checkpoint_sqlite(state / "app.sqlite")
            r2_bridge.sync(runtime_root, force=True)


def main(argv: list[str] | None = None) -> int:
    args = argv if argv is not None else sys.argv[1:]
    command = args[0] if args else "serve"
    if command == "prewarm":
        catalog_mode = "full"
        with_company_directory = False
        idx = 1
        while idx < len(args):
            if args[idx] == "--catalog" and idx + 1 < len(args):
                catalog_mode = args[idx + 1]
                idx += 2
            elif args[idx] == "--with-company-directory":
                with_company_directory = True
                idx += 1
            else:
                print(
                    "Usage: container_runtime.py prewarm [--catalog full|materialized] "
                    "[--with-company-directory]",
                    file=sys.stderr,
                )
                return 2
        return prewarm(
            catalog_mode=catalog_mode,
            with_company_directory=with_company_directory,
        )
    if command == "mint-viewer":
        return mint_viewer()
    if command == "serve":
        return serve()
    print(f"Unknown command: {command}", file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
