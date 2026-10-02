"""P22 immutable image, Compose, and process-topology tests."""

from __future__ import annotations

import os
import subprocess
import tomllib
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parents[2]


def _compose() -> dict[str, Any]:
    return yaml.safe_load((ROOT / "compose.yaml").read_text(encoding="utf-8"))


def test_compose_cli_accepts_frozen_configuration(tmp_path: Path) -> None:
    secrets = tmp_path / "secrets"
    secrets.mkdir()
    for name in ("internal_callback_secret", "app_token_pepper"):
        (secrets / name).write_text("x" * 40, encoding="utf-8")
    environment = {
        **os.environ,
        "CPDI_RELEASE_ID": "test-r1",
        "CPDI_SECRETS_DIR": str(secrets),
    }
    result = subprocess.run(
        ["docker", "compose", "--file", "compose.yaml", "config", "--quiet"],
        cwd=ROOT,
        env=environment,
        check=False,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr


def test_compose_has_exact_services_and_one_private_network() -> None:
    compose = _compose()
    assert set(compose["services"]) == {
        "api",
        "api-internal",
        "dagster-web",
        "dagster-daemon",
        "dagster-code",
    }
    assert compose["networks"] == {"backend": {"name": "cpdi-backend", "internal": True}}


def test_only_edge_api_and_dagster_loopback_ports_are_published() -> None:
    compose = _compose()
    published: dict[str, list[str]] = {
        name: service.get("ports", []) for name, service in compose["services"].items()
    }
    assert published == {
        "api": ["${CPDI_API_BIND_IP:-127.0.0.1}:${CPDI_API_HOST_PORT:-8000}:8000"],
        "api-internal": [],
        "dagster-code": [],
        "dagster-web": ["127.0.0.1:3000:3000"],
        "dagster-daemon": [],
    }
    assert compose["services"]["dagster-code"]["expose"] == ["4000"]


def test_compose_uses_readiness_dependencies_not_sleeps() -> None:
    compose = _compose()
    daemon = compose["services"]["dagster-daemon"]
    assert daemon["depends_on"]["api-internal"]["condition"] == "service_healthy"
    assert daemon["depends_on"]["dagster-code"]["condition"] == "service_healthy"
    for service in compose["services"].values():
        assert "sleep" not in str(service.get("command", "")).casefold()


def test_compose_has_health_limits_hardening_and_no_docker_socket() -> None:
    compose = _compose()
    rendered = (ROOT / "compose.yaml").read_text(encoding="utf-8")
    assert "/var/run/docker.sock" not in rendered
    for name, service in compose["services"].items():
        if name != "dagster-daemon":
            assert "healthcheck" in service
        assert service["user"] == "10001:10001"
        assert service["read_only"] is True
        assert service["security_opt"] == ["no-new-privileges:true"]
        assert service["cap_drop"] == ["ALL"]
        assert service["deploy"]["resources"]["limits"]["memory"]


def test_compose_uses_external_files_for_secrets() -> None:
    compose = _compose()
    assert set(compose["secrets"]) == {"internal_callback_secret", "app_token_pepper"}
    for secret in compose["secrets"].values():
        assert set(secret) == {"file"}
        assert "CPDI_SECRETS_DIR" in secret["file"]
    assert "secret" not in (ROOT / "ops/env/production.env").read_text(encoding="utf-8").casefold()
    expected = {
        "uid": "10001",
        "gid": "10001",
        "mode": 0o400,
    }
    for service_name in ("api", "api-internal", "dagster-code", "dagster-web", "dagster-daemon"):
        for mounted in compose["services"][service_name]["secrets"]:
            assert {key: mounted[key] for key in expected} == expected


def test_persistent_volume_paths_are_overridable_with_production_defaults() -> None:
    rendered = (ROOT / "compose.yaml").read_text(encoding="utf-8")
    for name in ("STATE", "WORK", "CACHE"):
        assert f"${{CPDI_{name}_HOST_DIR:-/srv/cpdi/{name.casefold()}}}" in rendered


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
    workspace = yaml.safe_load((ROOT / "ops/dagster/workspace.yaml").read_text(encoding="utf-8"))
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
    compose = _compose()
    for name in ("dagster-code", "dagster-web", "dagster-daemon"):
        assert compose["services"][name]["environment"]["DAGSTER_HOME"] == "/etc/cpdi/dagster"
        assert "./ops/dagster:/etc/cpdi/dagster:ro" in compose["services"][name]["volumes"]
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
    compose = _compose()
    for name in ("dagster-code", "dagster-web", "dagster-daemon"):
        service = compose["services"][name]
        assert service["environment"]["APP_TOKEN_PEPPER_FILE"] == (
            "/tmp/cpdi-secrets/app_token_pepper"  # noqa: S108 - bounded container tmpfs
        )
        assert service["environment"]["CPDI_APP_TOKEN_PEPPER_INPUT_FILE"] == (
            "/run/secrets/app_token_pepper"
        )
        assert any(item["source"] == "app_token_pepper" for item in service["secrets"])


def test_dagster_instance_is_bounded_and_monitored() -> None:
    instance = yaml.safe_load((ROOT / "ops/dagster/dagster.yaml").read_text(encoding="utf-8"))
    assert instance["run_launcher"]["class"] == "DefaultRunLauncher"
    assert instance["run_coordinator"]["class"] == "QueuedRunCoordinator"
    assert instance["concurrency"]["runs"]["max_concurrent_runs"] == 2
    assert instance["run_monitoring"] == {
        "enabled": True,
        "free_slots_after_run_end_seconds": 300,
    }
    assert instance["concurrency"]["pools"]["granularity"] == "op"
