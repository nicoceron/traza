"""Real end-to-end verification of the Cloudflare Container runtime helper.

Exercises ``deploy/cloudflare/container_runtime.py`` without mocks:
1. ``prewarm --catalog materialized`` builds secret-free public artifacts into
   an isolated runtime root (6 SECOP II retained-table fixtures, DANE activation
   manifest, DuckLake catalog, empty migrated app.sqlite, and catalog.sqlite).
2. ``serve`` boots FastAPI on loopback + Node Web/BFF on an ephemeral port,
   verifies BFF->API readiness, serves live Colombian public data, enforces
   private-route boundaries, and shuts down cleanly on SIGTERM.
"""

from __future__ import annotations

import hashlib
import os
import socket
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import httpx
from ops.runtime import retained_tables

from cpdi_lakehouse import RetainedTableStore
from cpdi_source_socrata import SECOP_TABLES

ROOT = Path(__file__).resolve().parents[2]
RUNTIME_SCRIPT = ROOT / "deploy" / "cloudflare" / "container_runtime.py"


def _free_port() -> int:
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        return int(listener.getsockname()[1])


def test_cloudflare_container_prewarm_is_secret_free_and_serves_public_data(
    tmp_path: Path,
) -> None:
    runtime_root = tmp_path / "cf-runtime"
    base_env = dict(os.environ)
    base_env["TRAZA_RUNTIME_ROOT"] = str(runtime_root)
    base_env["TRAZA_RELEASE_ID"] = "traza-cloudflare-test"

    prewarm = subprocess.run(
        [sys.executable, str(RUNTIME_SCRIPT), "prewarm", "--catalog", "materialized"],
        cwd=ROOT,
        env=base_env,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert prewarm.returncode == 0, prewarm.stdout + prewarm.stderr
    assert "TRAZA_PREWARM_OK" in prewarm.stdout
    assert not (runtime_root / "secrets").exists()
    assert not (runtime_root / "state" / "bootstrap-api-token").exists()

    with sqlite3.connect(runtime_root / "state" / "app.sqlite") as conn:
        client_count = conn.execute("SELECT COUNT(*) FROM identity_api_client").fetchone()[0]
        tenant_count = conn.execute("SELECT COUNT(*) FROM identity_tenant").fetchone()[0]
        assert client_count == 0
        assert tenant_count == 0
    with sqlite3.connect(runtime_root / "state" / "catalog.sqlite") as conn:
        asset_count = conn.execute("SELECT COUNT(*) FROM registry_source_asset").fetchone()[0]
        assert asset_count >= 213

    tables_root = runtime_root / "work" / "tables"
    store = RetainedTableStore(tables_root)
    status_report = retained_tables.status(tables_root, verify=True)["tables"]
    for definition in SECOP_TABLES:
        manifest = store.current(definition.table_id)
        assert manifest is not None
        entry = status_report[definition.table_id]["current"]
        assert entry["servable"] is True
        assert entry["verified"] is True
        assert manifest.quality.rows > 0

    api_port = _free_port()
    web_port = _free_port()
    serve_env = dict(base_env)
    serve_env["TRAZA_API_PORT"] = str(api_port)
    serve_env["PORT"] = str(web_port)
    serve_env["TRAZA_PUBLIC_BASE_URL"] = "https://traza.test"

    output_lines: list[str] = []
    with subprocess.Popen(
        [sys.executable, str(RUNTIME_SCRIPT), "serve"],
        cwd=ROOT,
        env=serve_env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    ) as process:
        try:
            assert process.stdout is not None
            ready = False
            deadline = time.monotonic() + 120.0
            for line in process.stdout:
                output_lines.append(line.rstrip())
                if "TRAZA_CLOUDFLARE_CONTAINER_READY" in line:
                    ready = True
                    break
                if time.monotonic() > deadline:
                    break
            assert ready, "Cloudflare container runtime did not become ready:\n" + "\n".join(
                output_lines
            )

            with httpx.Client(
                base_url=f"http://127.0.0.1:{web_port}",
                timeout=15.0,
                follow_redirects=False,
                trust_env=False,
            ) as client:
                healthz = client.get("/healthz")
                assert healthz.status_code == 200
                assert healthz.json() == {"ready": True}

                api_ready = client.get("/api/cpdi-public", params={"path": "/health/ready"})
                assert api_ready.status_code == 200
                assert api_ready.json()["ready"] is True

                departments = client.get(
                    "/api/cpdi-public",
                    params={
                        "path": "/v1/geographies",
                        "schemes": "DIVIPOLA",
                        "levels": "department",
                        "limit": "50",
                    },
                )
                assert departments.status_code == 200
                assert len(departments.json()["items"]) == 33

                antioquia = client.get(
                    "/api/cpdi-public",
                    params={"path": "/v1/geographies/geo-divipola-05/profile"},
                )
                assert antioquia.status_code == 200
                assert len(antioquia.json()["metrics"]) == 11

                geo_manifest = client.get("/api/cpdi-geo", params={"view": "manifest"})
                assert geo_manifest.status_code == 200
                assert geo_manifest.json()["total"] == 121_714

                boundaries = client.get("/api/dane-department-boundaries")
                assert boundaries.status_code == 200
                assert len(boundaries.json()["features"]) == 33

                # Public gateway refuses private endpoints; private gateway rejects anonymous reads.
                assert (
                    client.get("/api/cpdi-public", params={"path": "/v1/cases"}).status_code == 404
                )
                assert (
                    client.get("/api/cpdi-private", params={"path": "/v1/cases"}).status_code == 401
                )
        finally:
            process.terminate()
            try:
                process.wait(timeout=15)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)


def test_cloudflare_r2_bridge_persists_secrets_and_sqlite_across_container_restart(
    tmp_path: Path,
) -> None:
    bucket: dict[str, tuple[bytes, str]] = {}
    lock = threading.Lock()

    class _MockR2Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: object) -> None:
            return

        def do_GET(self) -> None:
            key = self.path.lstrip("/")
            with lock:
                entry = bucket.get(key)
            if entry is None:
                self.send_response(404)
                self.end_headers()
                return
            payload, etag = entry
            self.send_response(200)
            self.send_header("ETag", etag)
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def do_PUT(self) -> None:
            key = self.path.lstrip("/")
            length = int(self.headers.get("Content-Length", "0"))
            body = self.rfile.read(length)
            if_match = self.headers.get("If-Match")
            if_none_match = self.headers.get("If-None-Match")
            with lock:
                existing = bucket.get(key)
                if if_match and (existing is None or existing[1] != if_match):
                    self.send_response(412)
                    self.end_headers()
                    return
                if if_none_match == "*" and existing is not None:
                    self.send_response(412)
                    self.end_headers()
                    return
                etag = f'"{hashlib.sha256(body).hexdigest()[:32]}"'
                bucket[key] = (body, etag)
            self.send_response(200)
            self.send_header("ETag", etag)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(b'{"ok":true}')

    server = ThreadingHTTPServer(("127.0.0.1", 0), _MockR2Handler)
    r2_port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    # Keep Unix socket paths (secrets/checkpoint.sock) below macOS's 104-byte AF_UNIX limit.
    with tempfile.TemporaryDirectory(prefix="traza-", dir="/tmp") as short_dir:
        short_tmp = Path(short_dir).resolve()
        try:
            r2_url = f"http://127.0.0.1:{r2_port}"

            def _boot_prewarmed_root(name: str) -> Path:
                root = short_tmp / name
                env = dict(os.environ)
                env["TRAZA_RUNTIME_ROOT"] = str(root)
                env["TRAZA_RELEASE_ID"] = "traza-r2-test"
                res = subprocess.run(
                    [sys.executable, str(RUNTIME_SCRIPT), "prewarm", "--catalog", "materialized"],
                    cwd=ROOT,
                    env=env,
                    capture_output=True,
                    text=True,
                    timeout=120,
                    check=False,
                )
                assert res.returncode == 0, res.stdout + res.stderr
                return root

            def _run_container_session(
                root: Path,
                *,
                extra_env: dict[str, str] | None = None,
                write_marker: bool = False,
            ) -> tuple[str, str]:
                api_port = _free_port()
                web_port = _free_port()
                env = dict(os.environ)
                env.update(
                    {
                        "TRAZA_RUNTIME_ROOT": str(root),
                        "TRAZA_RELEASE_ID": "traza-r2-test",
                        "TRAZA_API_PORT": str(api_port),
                        "PORT": str(web_port),
                        "TRAZA_PUBLIC_BASE_URL": "https://localhost:9443",
                        **(extra_env or {}),
                    }
                )
                lines: list[str] = []
                with subprocess.Popen(
                    [sys.executable, str(RUNTIME_SCRIPT), "serve"],
                    cwd=ROOT,
                    env=env,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    text=True,
                ) as proc:
                    try:
                        assert proc.stdout is not None
                        ready = False
                        deadline = time.monotonic() + 120.0
                        for line in proc.stdout:
                            lines.append(line.rstrip())
                            if "TRAZA_CLOUDFLARE_CONTAINER_READY" in line:
                                ready = True
                                break
                            if time.monotonic() > deadline:
                                break
                        assert ready, "\n".join(lines)
                        pepper = (root / "secrets" / "pepper").read_text("ascii").strip()
                        with sqlite3.connect(root / "state" / "app.sqlite") as conn:
                            clients = conn.execute(
                                "SELECT COUNT(*) FROM identity_api_client"
                            ).fetchone()[0]
                            assert clients >= 1
                        if write_marker:
                            marker = (
                                root
                                / "work"
                                / "object-store"
                                / "traza-reports"
                                / "reports"
                                / "marker.txt"
                            )
                            marker.parent.mkdir(parents=True, exist_ok=True)
                            marker.write_text("persisted-across-restart", encoding="utf-8")
                        return pepper, "\n".join(lines)
                    finally:
                        proc.terminate()
                        proc.wait(timeout=20)

            # An empty R2 bucket must fail closed rather than initializing blank state.
            empty_root = _boot_prewarmed_root("ephemeral-empty")
            empty_run = subprocess.run(
                [sys.executable, str(RUNTIME_SCRIPT), "serve"],
                cwd=ROOT,
                env={
                    **os.environ,
                    "TRAZA_RUNTIME_ROOT": str(empty_root),
                    "TRAZA_RELEASE_ID": "traza-r2-test",
                    "TRAZA_API_PORT": str(_free_port()),
                    "PORT": str(_free_port()),
                    "TRAZA_PUBLIC_BASE_URL": "https://localhost:9443",
                    "TRAZA_R2_BRIDGE_URL": r2_url,
                },
                capture_output=True,
                text=True,
                timeout=60,
                check=False,
            )
            assert empty_run.returncode != 0
            assert "TRAZA_R2_CHECKPOINT_REQUIRED" in empty_run.stderr

            # Seed a valid atomic v2 checkpoint via local offline mode, then upload it to R2.
            offline_dir = short_tmp / "offline"
            offline_dir.mkdir(mode=0o700)
            offline_zip = offline_dir / "checkpoint-v2.zip"
            root_seed = _boot_prewarmed_root("seed")
            pepper_seed, _ = _run_container_session(
                root_seed,
                extra_env={"TRAZA_OFFLINE_CHECKPOINT": str(offline_zip)},
            )
            seed_bytes = offline_zip.read_bytes()
            bucket["state/checkpoint-v2.zip"] = (
                seed_bytes,
                f'"{hashlib.sha256(seed_bytes).hexdigest()[:32]}"',
            )

            # Restore the checkpoint, write a private object, and checkpoint on exit.
            root_1 = _boot_prewarmed_root("ephemeral-1")
            pepper_1, logs_1 = _run_container_session(
                root_1,
                extra_env={"TRAZA_R2_BRIDGE_URL": r2_url},
                write_marker=True,
            )
            assert pepper_1 == pepper_seed
            assert "TRAZA_R2_RESTORE_SECRETS_OK" in logs_1
            assert "TRAZA_R2_RESTORE_DB_OK" in logs_1
            assert "state/checkpoint-v2.zip" in bucket
            assert any(key.startswith("private/v3/") for key in bucket)

            # Brand-new ephemeral container root must restore pepper, app.sqlite, and objects.
            root_2 = _boot_prewarmed_root("ephemeral-2")
            pepper_2, logs_2 = _run_container_session(
                root_2,
                extra_env={"TRAZA_R2_BRIDGE_URL": r2_url},
            )
            assert pepper_2 == pepper_1
            assert "TRAZA_R2_RESTORE_SECRETS_OK" in logs_2
            assert "TRAZA_R2_RESTORE_DB_OK" in logs_2
            assert (
                root_2 / "work" / "object-store" / "traza-reports" / "reports" / "marker.txt"
            ).read_text("utf-8") == "persisted-across-restart"
        finally:
            server.shutdown()
            server.server_close()
