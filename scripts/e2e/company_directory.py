"""Exercise the real authenticated API over HTTP with accepted retained data.

Run on Pegasus inside its documented serial resource envelope. No pytest,
TestClient, substitute company records, or mocked producer is involved.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import secrets
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
from dataclasses import replace
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[2]


def serve(workspace: Path, port: int) -> None:
    import uvicorn
    from ops.runtime.company_directory import CompanyDirectory

    from cpdi_api import build_runtime_services, create_app
    from cpdi_config import ApiSettings
    from cpdi_observability import CanonicalStructuredLogger

    os.environ["CPDI_BOOTSTRAP_API_TOKEN_FILE"] = str(workspace / "bootstrap-token")
    os.environ["CPDI_MATERIALIZED_REGISTRY_PATH"] = str(
        ROOT / "releases/native_stack_r1/data/materialized-socrata-registry.json"
    )
    settings = ApiSettings.model_validate(
        {
            "common": {
                "environment": "test",
                "release_id": "company-directory-e2e",
                "service_name": "api",
                "state_dir": str(workspace / "state"),
                "work_dir": str(workspace / "work"),
                "cache_dir": str(workspace / "cache"),
            },
            "edge": {"mode": "direct", "public_base_url": f"http://127.0.0.1:{port}"},
            "cors_allowed_origins": [f"http://127.0.0.1:{port}"],
            "catalog_db_path": str(workspace / "catalog.sqlite"),
            "app_db_path": str(workspace / "app.sqlite"),
            "internal_callback_secret_file": str(workspace / "callback"),
            "app_token_pepper_file": str(workspace / "pepper"),
        }
    )
    services = build_runtime_services(
        settings, CanonicalStructuredLogger(service="api", component="runtime", package_id="P22")
    )
    services = replace(services, company_directory=CompanyDirectory(workspace / "directory"))
    uvicorn.run(create_app(settings, services), host="127.0.0.1", port=port, access_log=False)


def digest(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def run(output: Path) -> None:
    source = (
        Path(
            os.environ.get("CPDI_COMPANY_DIRECTORY_TEST_ROOT")
            or ROOT / "releases/native_stack_r1/state/company-directory"
        ).resolve()
        / "directory.sqlite"
    )
    assert source.is_file(), "Accepted retained company directory is required"
    before = digest(source)
    output.mkdir(parents=True, exist_ok=False)
    (ROOT / "artifacts/tmp").mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(
        prefix="company-e2e-", dir=ROOT / "artifacts/tmp"
    ) as temporary:
        workspace = Path(temporary).resolve()
        (workspace / "directory").mkdir()
        for name in ("pepper", "callback"):
            path = workspace / name
            path.write_bytes(secrets.token_bytes(32))
            path.chmod(0o600)
        with sqlite3.connect(source.as_uri() + "?mode=ro", uri=True) as original:
            with sqlite3.connect(workspace / "directory/directory.sqlite") as copied:
                original.backup(copied)
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            port = listener.getsockname()[1]
        with (output / "server.log").open("wb") as log:
            process = subprocess.Popen(
                [
                    sys.executable,
                    "-m",
                    "scripts.e2e.company_directory",
                    "--serve",
                    str(workspace),
                    "--port",
                    str(port),
                ],
                cwd=ROOT,
                stdout=log,
                stderr=log,
            )
            try:
                base = f"http://127.0.0.1:{port}"
                client = httpx.Client(
                    base_url=base, timeout=20, follow_redirects=False, trust_env=False
                )
                deadline = time.monotonic() + 180
                while time.monotonic() < deadline:
                    assert process.poll() is None, "API startup failed; inspect private server log"
                    try:
                        if client.get("/health/live").status_code == 200:
                            break
                    except httpx.HTTPError:
                        time.sleep(0.2)
                else:
                    raise AssertionError("API startup deadline exceeded")
                token = (workspace / "bootstrap-token").read_text().strip()

                def request(
                    query: str, status: int = 200, authenticated: bool = True, extra: str = ""
                ):
                    params = {"query": query, "limit": 20}
                    if extra:
                        params["unknown"] = 1
                    headers = {"Authorization": "Bearer " + token} if authenticated else {}
                    response = client.get(
                        "/v1/organizations/discover", params=params, headers=headers
                    )
                    assert response.status_code == status, (
                        f"Discovery returned HTTP {response.status_code}, expected {status}"
                    )
                    return response.json()

                request("Ecopetrol", 401, authenticated=False)
                request("Ecopetrol", 400, extra="&unknown=1")
                labels = json.loads(
                    (ROOT / "tests/e2e/fixtures/company_discovery_benchmark.json").read_text()
                )
                counts = {}
                with sqlite3.connect(source.as_uri() + "?mode=ro", uri=True) as db:
                    for case in labels["cases"]:
                        expected = set()
                        for name in case["expected"]:
                            rows = db.execute(
                                "SELECT candidate_id FROM directory_candidate WHERE name=?", (name,)
                            ).fetchall()
                            assert rows, "Labels must belong to the accepted retained revision"
                            expected.update(row[0] for row in rows)
                        identifier = None
                        if case["class"] == "exact_nit":
                            rows = db.execute(
                                "SELECT DISTINCT nit_base FROM directory_candidate WHERE name=?",
                                (case["subject"],),
                            ).fetchall()
                            assert len(rows) == 1
                            identifier = rows[0][0]
                        result = request(identifier or case["query"])
                        assert result["freshness"]["revision_id"] == labels["revision_id"]
                        candidates = (
                            result["suggestions"]
                            if case["class"] == "typo"
                            else result["candidates"]
                        )
                        returned = {candidate["candidate_id"] for candidate in candidates}
                        if not expected:
                            assert not returned, (
                                "Out-of-scope names must not produce a company match"
                            )
                        assert expected <= returned, (
                            f"Discovery omitted a labeled {case['class']} candidate"
                        )
                        assert len(result["candidates"]) <= 20
                        if identifier:
                            assert returned == expected
                            assert identifier not in json.dumps(result), (
                                "Public API echoed a company identifier"
                            )
                        counts[case["class"]] = counts.get(case["class"], 0) + 1
                assert digest(source) == before, "Accepted source bytes must remain unchanged"
                receipt = {
                    "passed": True,
                    "scope": "real API process, authentication, accepted SQLite directory, HTTP",
                    "queries": counts,
                    "authentication_rejection": True,
                    "unknown_parameter_rejection": True,
                    "source_sha256": before,
                    "source_unchanged": True,
                }
                (output / "receipt.json").write_text(json.dumps(receipt, indent=2) + "\n")
                print(json.dumps(receipt))
                client.close()
            finally:
                process.terminate()
                try:
                    process.wait(timeout=15)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--serve", type=Path)
    parser.add_argument("--port", type=int)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if args.serve:
        serve(args.serve, args.port)
    else:
        assert args.output is not None
        run(args.output)
