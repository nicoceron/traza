"""Cloudflare Container lifecycle helper for Traza.

Top-level imports stay stdlib-only so the container supervisor uses minimal RAM
and starts immediately. Heavy analytical/API modules load only inside build-time
`prewarm` or the short-lived `mint-viewer` helper.

Subcommands:
  prewarm      Build secret-free public artifacts directly inside RUNTIME_ROOT
               at image build time: 6 SECOP II fixture retained tables, DANE
               Market Profile activation manifest, DuckLake catalog, empty
               migrated app.sqlite schema, and pre-seeded catalog.sqlite (all
               22,120 public catalog assets). Zero secrets are written.
  mint-viewer  Mint an ephemeral least-privilege viewer bearer token for the BFF.
  serve        Boot FastAPI (127.0.0.1:8000) and Node Web/BFF (0.0.0.0:3000).
"""

from __future__ import annotations

import os
import secrets
import shutil
import signal
import sqlite3
import subprocess
import sys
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


def _runtime_root() -> Path:
    return Path(os.environ.get("TRAZA_RUNTIME_ROOT", "/app/runtime"))


def _release_id() -> str:
    return os.environ.get("TRAZA_RELEASE_ID", "traza-cloudflare-worker")


def _ensure_repo_on_path() -> None:
    root = str(REPOSITORY_ROOT)
    if root not in sys.path:
        sys.path.insert(0, root)


def _write_private_secret(path: Path, payload: bytes) -> None:
    if path.exists():
        path.chmod(0o600)
        return
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
    except BaseException:
        path.unlink(missing_ok=True)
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
    with sqlite3.connect(db_path) as conn:
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")


def prewarm(*, catalog_mode: str = "full") -> int:
    """Build secret-free public demo artifacts at container image build time."""
    _ensure_repo_on_path()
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

    total_rows = sum(item["rows"] for item in summary.values())
    print(
        f"TRAZA_PREWARM_OK tables={len(summary)} rows={total_rows} "
        f"catalog_socrata={socrata_seeded} catalog_external={external_count} "
        f"activation={activation_path}",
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
    """Boot FastAPI on loopback and Node Web/BFF on 0.0.0.0:3000."""
    api_port = int(os.environ.get("TRAZA_API_PORT", "8000"))
    web_port = int(os.environ.get("PORT", "3000"))
    public_base_url = os.environ.get(
        "TRAZA_PUBLIC_BASE_URL", "https://traza.nicocerond.workers.dev"
    )
    runtime_root = _runtime_root()
    release_id = _release_id()

    state = runtime_root / "state"
    work = runtime_root / "work"
    cache = runtime_root / "cache"
    secrets_dir = runtime_root / "secrets"
    logs_dir = runtime_root / "logs"
    for directory in (state, work, cache, logs_dir, work / "query-temp", work / "object-store"):
        directory.mkdir(parents=True, exist_ok=True)
    secrets_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    secrets_dir.chmod(0o700)

    callback_file = secrets_dir / "callback"
    pepper_file = secrets_dir / "pepper"
    entity_key_file = secrets_dir / "entity-key"
    for path in (callback_file, pepper_file, entity_key_file):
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

            web_env = dict(os.environ)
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
            print(f"TRAZA_CLOUDFLARE_CONTAINER_READY port={web_port}", flush=True)

            while not stop_requested:
                if api_proc.poll() is not None:
                    sys.stderr.write(api_log_path.read_text("utf-8", errors="replace")[-4000:])
                    return 1
                if web_proc.poll() is not None:
                    sys.stderr.write(web_log_path.read_text("utf-8", errors="replace")[-4000:])
                    return 1
                time.sleep(0.25)
            return 0
    finally:
        _terminate_process(web_proc)
        _terminate_process(api_proc)


def main(argv: list[str] | None = None) -> int:
    args = argv if argv is not None else sys.argv[1:]
    command = args[0] if args else "serve"
    if command == "prewarm":
        catalog_mode = "full"
        if len(args) == 3 and args[1] == "--catalog":
            catalog_mode = args[2]
        elif len(args) != 1:
            print(
                "Usage: container_runtime.py prewarm [--catalog full|materialized]", file=sys.stderr
            )
            return 2
        return prewarm(catalog_mode=catalog_mode)
    if command == "mint-viewer":
        return mint_viewer()
    if command == "serve":
        return serve()
    print(f"Unknown command: {command}", file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
