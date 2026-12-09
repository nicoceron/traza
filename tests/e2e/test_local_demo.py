"""Real end-to-end verification of the local Traza demo launcher.

Starts the actual ``scripts/run_local_demo.py`` launcher (FastAPI + Node web/BFF
gateways + SQLite state + DuckLake + DANE activation + 6 SECOP II retained-table
fixtures) over loopback TCP and exercises the live HTTP endpoints without mocks.
"""

from __future__ import annotations

import socket
import subprocess
import sys
import time
from pathlib import Path

import httpx
from ops.runtime import retained_tables

from cpdi_lakehouse import RetainedTableStore
from cpdi_source_socrata import SECOP_TABLES

ROOT = Path(__file__).resolve().parents[2]
WEB_DIST_INDEX = ROOT / "apps" / "web" / "dist" / "index.html"


def _free_port() -> int:
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        return int(listener.getsockname()[1])


def test_local_demo_launcher_serves_real_public_data_end_to_end(tmp_path: Path) -> None:
    api_port = _free_port()
    web_port = _free_port()
    workspace = tmp_path / "local-demo"
    command = [
        sys.executable,
        str(ROOT / "scripts" / "run_local_demo.py"),
        "--workspace",
        str(workspace),
        "--api-port",
        str(api_port),
        "--web-port",
        str(web_port),
        "--no-web-build",
    ]
    output_lines: list[str] = []
    with subprocess.Popen(
        command,
        cwd=ROOT,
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
                if "TRAZA_LOCAL_DEMO_READY" in line:
                    ready = True
                    break
                if time.monotonic() > deadline:
                    break
            assert ready, "Local demo launcher did not become ready:\n" + "\n".join(output_lines)

            base = f"http://127.0.0.1:{web_port}"
            with httpx.Client(
                base_url=base, timeout=15.0, follow_redirects=False, trust_env=False
            ) as client:
                if WEB_DIST_INDEX.is_file():
                    for route in ("/", "/markets", "/sources", "/customers", "/geo"):
                        page = client.get(route, headers={"Accept": "text/html"})
                        assert page.status_code == 200
                        assert "text/html" in page.headers["content-type"]

                health = client.get("/api/cpdi-public", params={"path": "/health/ready"})
                assert health.status_code == 200
                assert health.json()["ready"] is True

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
                profile = antioquia.json()
                assert profile["geography"]["code"] == "05"
                assert len(profile["metrics"]) == 11

                ontology = client.get("/api/cpdi-public", params={"path": "/v1/ontology"})
                assert ontology.status_code == 200
                assert ontology.json()["records"] == 22_120

                ontology_secop = client.get(
                    "/api/cpdi-public",
                    params={"path": "/v1/ontology/datasets", "query": "SECOP", "limit": "5"},
                )
                assert ontology_secop.status_code == 200
                assert ontology_secop.json()["total"] > 0

                answerability = client.get(
                    "/api/cpdi-public", params={"path": "/v1/market-answerability"}
                )
                assert answerability.status_code == 200

                coverage = client.get("/api/cpdi-public", params={"path": "/v1/catalog/coverage"})
                assert coverage.status_code == 200

                geo_manifest = client.get("/api/cpdi-geo", params={"view": "manifest"})
                assert geo_manifest.status_code == 200
                assert geo_manifest.json()["total"] == 121_714

                geo_catalog = client.get("/api/cpdi-geo", params={"view": "catalog", "limit": "5"})
                assert geo_catalog.status_code == 200
                assert len(geo_catalog.json()["items"]) == 5

                # Public proxy refuses private routes; private proxy requires credentials.
                assert (
                    client.get("/api/cpdi-public", params={"path": "/v1/cases"}).status_code == 404
                )
                assert client.get("/api/cpdi-public", params={"path": "/v1/me"}).status_code == 404
                assert (
                    client.get("/api/cpdi-private", params={"path": "/v1/cases"}).status_code == 401
                )

                analyst_token = (
                    (workspace / "state" / "bootstrap-api-token").read_text("utf-8").strip()
                )
                me = client.get(
                    "/api/cpdi-private",
                    params={"path": "/v1/me"},
                    headers={"Authorization": "Bearer " + analyst_token},
                )
                assert me.status_code == 200
                assert me.json()["tenant_id"] == "cpdi-default"

            tables_root = workspace / "work" / "tables"
            store = RetainedTableStore(tables_root)
            status_report = retained_tables.status(tables_root, verify=True)["tables"]
            for definition in SECOP_TABLES:
                manifest = store.current(definition.table_id)
                assert manifest is not None
                entry = status_report[definition.table_id]["current"]
                assert entry["servable"] is True
                assert entry["verified"] is True
                assert manifest.quality.rows > 0
        finally:
            process.terminate()
            try:
                process.wait(timeout=15)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)
