"""Opt-in real HTTP/BFF/browser case journey using already-validated live caches.

No production tenants, credentials, writes or fresh source requests. The cases
database is the real P05 SQLite service in pytest's temporary directory.
"""

import os
import socket
import subprocess
import threading
import time
from dataclasses import replace
from pathlib import Path

import pytest
import uvicorn
from ops.runtime.ontology_coverage import OntologyCoverage
from ops.runtime.organization_reads import OrganizationReads

from cpdi_api import create_app
from cpdi_contracts import CreateApiClientRequest, MutationContext

ROOT = Path(__file__).resolve().parents[3]


@pytest.mark.skipif(
    not os.getenv("CPDI_BROWSER_ACCEPTANCE"), reason="Explicit browser acceptance opt-in"
)
def test_real_http_browser_saved_company_case(api_bundle):
    async def no_network(*args):
        raise AssertionError("ACCEPTANCE_CACHE_MISS_NO_SOURCE_REQUEST_ALLOWED")

    source = OrganizationReads(Path(os.environ["CPDI_ACCEPTANCE_SOURCE_CACHE"]), fetcher=no_network)
    ctx = MutationContext(
        trace_id="viewer-issue",
        principal_id="admin-a",
        tenant_id="tenant-a",
        purpose_code="acceptance",
        idempotency_key="viewer-issue",
    )
    with api_bundle.state.write(ctx) as session:
        viewer = session.principals.create_api_client(
            CreateApiClientRequest(
                tenant_id="tenant-a", display_name="Acceptance viewer", roles=["viewer"]
            ),
            ctx,
        )
    services = replace(
        api_bundle.services,
        organization_reads=source,
        ontology_coverage=OntologyCoverage(ROOT / "releases/native_stack_r1/data"),
    )
    settings = api_bundle.settings.model_copy(update={"max_request_bytes": 60_000})
    app = create_app(settings, services)
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        sock.listen(128)
        port = sock.getsockname()[1]
        server = uvicorn.Server(uvicorn.Config(app, log_level="error", access_log=False))
        thread = threading.Thread(target=lambda: server.run(sockets=[sock]), daemon=True)
        thread.start()
        for _ in range(500):
            if server.started:
                break
            time.sleep(0.01)
        assert server.started
        try:
            env = {
                **os.environ,
                "CPDI_ACCEPTANCE_API": f"http://127.0.0.1:{port}",
                "CPDI_ACCEPTANCE_ANALYST": api_bundle.token,
                "CPDI_PUBLIC_READ_BEARER": viewer.bearer_token.get_secret_value(),
            }
            result = subprocess.run(
                ["node", "apps/web/acceptance/company-case-browser.mjs"],
                cwd=ROOT,
                env=env,
                capture_output=True,
                text=True,
                timeout=100,
            )
            # The harness never logs credential values or response bodies.
            assert result.returncode == 0, result.stdout + result.stderr
            assert "COMPANY_CASE_BROWSER_PASS" in result.stdout
        finally:
            server.should_exit = True
            thread.join(timeout=5)
        assert not list(source.scratch.iterdir())
