"""P22 immutable image, Kubernetes, and process-topology tests."""

from __future__ import annotations

import tomllib
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parents[2]
KUBERNETES = ROOT / "ops" / "kubernetes"


def _documents(name: str) -> list[dict[str, Any]]:
    return [
        item
        for item in yaml.safe_load_all((KUBERNETES / name).read_text(encoding="utf-8"))
        if isinstance(item, dict)
    ]


def _pods() -> dict[str, dict[str, Any]]:
    return {
        item["metadata"]["name"]: item["spec"]["template"]["spec"]
        for name in ("api.yaml", "dagster.yaml")
        for item in _documents(name)
        if item["kind"] == "Deployment"
    }


def _containers() -> dict[str, dict[str, Any]]:
    return {item["name"]: item for pod in _pods().values() for item in pod["containers"]}


def _config(name: str) -> dict[str, str]:
    return next(
        item["data"] for item in _documents("config.yaml") if item["metadata"]["name"] == name
    )


def test_kubernetes_rollout_has_exact_resources_and_processes() -> None:
    rollout = yaml.safe_load((KUBERNETES / "kustomization.yaml").read_text(encoding="utf-8"))
    assert rollout["resources"] == [
        "namespace.yaml",
        "storage.yaml",
        "config.yaml",
        "api.yaml",
        "web.yaml",
        "clamd.yaml",
        "dagster.yaml",
        "visitor-rate-limits.yaml",
        "ingress.yaml",
        "cloudflared-tunnel.yaml",
    ]
    pods = _pods()
    processes = {name: [item["name"] for item in pod["containers"]] for name, pod in pods.items()}
    assert processes == {
        "cpdi-api": ["api", "api-internal"],
        "dagster-code": ["dagster-code"],
        "dagster-web": ["dagster-web"],
        "dagster-daemon": ["dagster-daemon"],
    }


def test_only_api_and_web_http_ports_are_routed_and_none_is_host_published() -> None:
    ports = {name: container.get("ports", []) for name, container in _containers().items()}
    assert ports == {
        "api": [{"name": "http", "containerPort": 8000, "protocol": "TCP"}],
        "api-internal": [{"name": "internal", "containerPort": 8001, "protocol": "TCP"}],
        "dagster-code": [{"name": "grpc", "containerPort": 4000, "protocol": "TCP"}],
        "dagster-web": [{"name": "http", "containerPort": 3000, "protocol": "TCP"}],
        "dagster-daemon": [],
    }
    assert all("hostNetwork" not in pod for pod in _pods().values())
    backends = {
        (path["backend"]["service"]["name"], path["backend"]["service"]["port"]["name"])
        for ingress in _documents("ingress.yaml")
        for rule in ingress["spec"]["rules"]
        for path in rule["http"]["paths"]
    }
    assert backends == {("api", "http"), ("web", "http")}


def test_kubernetes_uses_readiness_probes_not_sleeps() -> None:
    containers = _containers()
    assert containers["api-internal"]["readinessProbe"]["httpGet"] == {
        "path": "/internal/health/details",
        "port": "internal",
    }
    assert containers["dagster-code"]["readinessProbe"]["grpc"] == {"port": 4000}
    for container in containers.values():
        command = [*container.get("command", []), *container.get("args", [])]
        assert "sleep" not in str(command).casefold()


def test_kubernetes_has_probes_limits_hardening_and_no_host_mounts() -> None:
    for name in ("api.yaml", "dagster.yaml"):
        assert ".sock" not in (KUBERNETES / name).read_text(encoding="utf-8")
    for pod in _pods().values():
        assert pod["securityContext"]["runAsNonRoot"] is True
        assert pod["securityContext"]["runAsUser"] == 10001
        assert pod["securityContext"]["runAsGroup"] == 10001
        assert all("hostPath" not in volume for volume in pod["volumes"])
        for container in pod["containers"]:
            if container["name"] != "dagster-daemon":
                for probe in ("startupProbe", "readinessProbe", "livenessProbe"):
                    assert probe in container
            assert container["securityContext"] == {
                "allowPrivilegeEscalation": False,
                "capabilities": {"drop": ["ALL"]},
                "readOnlyRootFilesystem": True,
            }
            assert container["resources"]["limits"]["memory"]


def test_kubernetes_mounts_secrets_as_files_and_keeps_them_out_of_configuration() -> None:
    assert "secret" not in yaml.safe_dump(_config("cpdi-runtime")).casefold()
    for pod in _pods().values():
        volumes = {item["name"]: item for item in pod["volumes"]}
        assert volumes["runtime-secrets"]["secret"] == {
            "secretName": "cpdi-runtime-secrets",
            "defaultMode": 0o440,
        }
        for container in pod["containers"]:
            assert all(set(item) == {"name", "value"} for item in container["env"])
            assert all(
                item["readOnly"] is True
                for item in container["volumeMounts"]
                if item["mountPath"].startswith("/run/secrets/")
            )


def test_images_are_digest_pinned_frozen_and_non_root() -> None:
    for name in ("Dockerfile.api", "Dockerfile.dagster"):
        content = (ROOT / name).read_text(encoding="utf-8")
        assert content.count("@sha256:") >= 3
        assert "uv sync --frozen --no-dev --no-editable" in content
        assert content.count("uv sync ") == (4 if name == "Dockerfile.api" else 2)
        if name == "Dockerfile.api":
            assert (
                "uv sync --locked --no-dev --no-editable --inexact --package cpdi-source-web"
                in content
            )
            assert (
                "uv sync --locked --no-dev --no-editable --inexact --package cpdi-parsers"
                in content
            )
            # Retained tables: the refresh CLI imports and the fts extension loads offline.
            assert "INSTALL fts FROM core" in content
            assert "import ops.runtime.retained_tables" in content
            assert "LOAD fts" in content
        assert "import ops.runtime.geo_population" in content
        assert "--no-install-workspace" in content
        assert "uv sync --locked --no-dev --no-editable --package" in content
        assert "registry.access.redhat.com/ubi9/ubi-micro@sha256:" in content
        assert "dnf install --installroot /mnt/rootfs" in content
        assert "ca-certificates libgomp libstdc++ pango python3.12 python3.12-libs" in content
        assert "tzdata urw-base35-nimbus-sans-fonts" in content
        assert "COPY --chown=10001:10001 templates/reports /app/templates/reports" in content
        assert "CPDI_REPORT_TEMPLATE_DIR=/app/templates/reports" in content
        assert "INSTALL ducklake FROM core" in content
        assert "INSTALL sqlite FROM core" in content
        assert "INSTALL spatial FROM core" in content
        assert "COPY --from=build --chown=10001:10001 /app/.duckdb /app/.duckdb" in content
        assert "HOME=/app" in content
        assert "apt-get" not in content
        assert "uv pip install" not in content
        assert "pip install" not in content
        assert "USER 10001:10001" in content
        assert "--mount=type=cache" in content


def test_runtime_apps_select_polars_legacy_cpu_compatibility() -> None:
    for path in (ROOT / "apps/api/pyproject.toml", ROOT / "apps/dagster/pyproject.toml"):
        project = tomllib.loads(path.read_text(encoding="utf-8"))["project"]
        assert "polars[rtcompat]>=1,<2" in project["dependencies"]


def test_dagster_workspace_is_one_private_grpc_location() -> None:
    workspace = yaml.safe_load(_config("cpdi-dagster")["workspace.yaml"])
    assert workspace == {
        "load_from": [
            {
                "grpc_server": {
                    "host": "dagster-code",
                    "port": 4000,
                    "location_name": "cpdi_orchestration",
                }
            }
        ]
    }


def test_dagster_reads_checked_in_instance_config_and_api_image_has_migrations() -> None:
    assert _config("cpdi-runtime")["DAGSTER_HOME"] == "/etc/cpdi/dagster"
    pods = _pods()
    mount = {"name": "dagster-config", "mountPath": "/etc/cpdi/dagster", "readOnly": True}
    volume = {
        "name": "dagster-config",
        "configMap": {"name": "cpdi-dagster", "defaultMode": 0o440},
    }
    for name in ("dagster-code", "dagster-web", "dagster-daemon"):
        container = pods[name]["containers"][0]
        assert container["envFrom"] == [{"configMapRef": {"name": "cpdi-runtime"}}]
        assert mount in container["volumeMounts"]
        assert volume in pods[name]["volumes"]
    api_dockerfile = (ROOT / "Dockerfile.api").read_text(encoding="utf-8")
    assert "COPY --chown=10001:10001 migrations /app/migrations" in api_dockerfile
    dagster_dockerfile = (ROOT / "Dockerfile.dagster").read_text(encoding="utf-8")
    assert "COPY --chown=10001:10001 migrations /app/migrations" in dagster_dockerfile
    assert (
        "COPY --chown=10001:10001 releases/native_stack_r1/data /app/releases/native_stack_r1/data"
    ) in dagster_dockerfile
    for name in ("Dockerfile.api", "Dockerfile.dagster"):
        dockerfile = (ROOT / name).read_text(encoding="utf-8")
        assert "secure_entrypoint.py" in dockerfile
    entrypoint = (ROOT / "ops/runtime/secure_entrypoint.py").read_text(encoding="utf-8")
    assert "0o600" in entrypoint
    assert "os.execvpe" in entrypoint


def test_dagster_execution_receives_the_p05_pepper_through_a_private_file() -> None:
    pods = _pods()
    for name in ("dagster-code", "dagster-web", "dagster-daemon"):
        container = pods[name]["containers"][0]
        environment = {item["name"]: item["value"] for item in container["env"]}
        assert environment["APP_TOKEN_PEPPER_FILE"] == (
            "/tmp/cpdi-secrets/app_token_pepper"  # noqa: S108 - bounded container tmpfs
        )
        assert environment["CPDI_APP_TOKEN_PEPPER_INPUT_FILE"] == "/run/secrets/app_token_pepper"
        mounts = {(item["mountPath"], item.get("subPath")) for item in container["volumeMounts"]}
        assert ("/run/secrets/app_token_pepper", "app_token_pepper") in mounts


def test_dagster_instance_is_bounded_and_monitored() -> None:
    instance = yaml.safe_load(_config("cpdi-dagster")["dagster.yaml"])
    assert instance["run_launcher"]["class"] == "DefaultRunLauncher"
    assert instance["run_coordinator"]["class"] == "QueuedRunCoordinator"
    assert instance["concurrency"]["runs"]["max_concurrent_runs"] == 1
    assert instance["run_monitoring"] == {
        "enabled": True,
        "free_slots_after_run_end_seconds": 300,
    }
    assert instance["concurrency"]["pools"]["granularity"] == "op"
