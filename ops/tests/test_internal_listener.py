"""The released ASGI listener and deployment topology keep callbacks private."""

import socket
import threading
import time
from pathlib import Path

import httpx
import uvicorn
import yaml
from test_runtime_composition import _entrypoint

ROOT = Path(__file__).resolve().parents[2]


def test_actual_internal_listener_serves_health_and_rejects_public_routes(tmp_path, monkeypatch):
    monkeypatch.setenv("CPDI_ORGANIZATION_READS_ENABLED", "true")
    module = _entrypoint(tmp_path, monkeypatch)
    assert module.services.repeated_work is not None
    assert module.services.organization_reads is not None
    token_path = tmp_path / "state/bootstrap-api-token"
    initial_token = token_path.read_bytes()
    # A second process startup uses this same serialized factory. Trusted
    # re-composition must preserve the existing credential and adapters.
    with module.runtime_startup_lock(module.settings.common.state_dir):
        second = module.compose_runtime_services(module.settings, module.logger)
    assert second.repeated_work is not None and token_path.read_bytes() == initial_token
    assert all(not route.path.startswith("/internal/") for route in module.app.routes)
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(module.internal_app, log_level="error", lifespan="off"))
    thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
    thread.start()
    try:
        deadline = time.monotonic() + 10
        while not server.started and thread.is_alive() and time.monotonic() < deadline:
            time.sleep(0.01)
        assert server.started
        with httpx.Client(base_url=f"http://127.0.0.1:{port}", trust_env=False) as client:
            assert client.get("/internal/health/details").status_code == 200
            assert client.get("/v1/workflows").status_code == 404
            assert (
                client.post(
                    "/internal/v1/repeated-work:due",
                    json={},
                    headers={
                        "X-CPDI-Run-Id": "probe",
                        "X-CPDI-Internal-Signature": "v1=" + "0" * 64,
                    },
                ).status_code
                == 401
            )
    finally:
        server.should_exit = True
        thread.join(timeout=10)
        sock.close()
    assert not thread.is_alive()


def test_private_port_is_cluster_only_and_has_independent_secret_tmpfs():
    deployment, service = list(yaml.safe_load_all((ROOT / "ops/kubernetes/api.yaml").read_text()))
    pod = deployment["spec"]["template"]["spec"]
    public, private = pod["containers"]
    assert public["image"] == private["image"]
    assert private["command"][4] == "ops.runtime.api_entrypoint:internal_app"
    assert private["ports"] == [{"name": "internal", "containerPort": 8001, "protocol": "TCP"}]
    assert public["volumeMounts"][-1]["name"] != private["volumeMounts"][-1]["name"]
    assert service["spec"]["type"] == "ClusterIP"
    assert {item["port"] for item in service["spec"]["ports"]} == {8000, 8001}
    assert "hostNetwork" not in pod
    assert private["env"] == public["env"]
    assert private["envFrom"] == public["envFrom"]
    assert private["readinessProbe"]["httpGet"] == {
        "path": "/internal/health/details",
        "port": "internal",
    }
    ingresses = list(yaml.safe_load_all((ROOT / "ops/kubernetes/ingress.yaml").read_text()))
    backends = [
        path["backend"]["service"]
        for ingress in ingresses
        for rule in ingress["spec"]["rules"]
        for path in rule["http"]["paths"]
    ]
    assert all(backend["port"] == {"name": "http"} for backend in backends)
    runtime = next(
        item
        for item in yaml.safe_load_all((ROOT / "ops/kubernetes/config.yaml").read_text())
        if item["metadata"]["name"] == "cpdi-runtime"
    )
    assert service["metadata"]["name"] == "api"
    assert runtime["data"]["INTERNAL_CALLBACK_URL"] == "http://api:8001"


def test_startup_lock_excludes_an_independent_process(tmp_path, monkeypatch):
    import subprocess
    import sys

    module = _entrypoint(tmp_path, monkeypatch)
    probe = """
import fcntl, os, sys
fd = os.open(sys.argv[1], os.O_RDWR)
try:
    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
except BlockingIOError:
    print("blocked")
else:
    print("acquired")
finally:
    os.close(fd)
"""
    args = [sys.executable, "-c", probe, str(tmp_path / "state/.api-runtime.lock")]
    with module.runtime_startup_lock(module.settings.common.state_dir):
        locked = subprocess.run(args, capture_output=True, text=True, check=True, timeout=5)
        assert locked.stdout.strip() == "blocked"
    released = subprocess.run(args, capture_output=True, text=True, check=True, timeout=5)
    assert released.stdout.strip() == "acquired"
