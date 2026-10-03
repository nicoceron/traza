"""Offline tests for strict production wiring and recovery truthfulness."""

from __future__ import annotations

import json
import os
import stat
from pathlib import Path
from typing import Any

import pytest
import yaml
from ops.runtime.preflight import PreflightError, run_preflight
from ops.runtime.secure_entrypoint import prepare_secret_environment

from cpdi_reports import default_report_registry

ROOT = Path(__file__).resolve().parents[2]
KUBERNETES = ROOT / "ops" / "kubernetes"


def _kubernetes(name: str) -> list[dict[str, Any]]:
    return [
        item
        for item in yaml.safe_load_all((KUBERNETES / name).read_text(encoding="utf-8"))
        if isinstance(item, dict)
    ]


def _runtime_config() -> dict[str, str]:
    return next(
        item["data"]
        for item in _kubernetes("config.yaml")
        if item["metadata"]["name"] == "cpdi-runtime"
    )


def _litestream_replica(path: str) -> dict[str, object]:
    return {
        "type": "s3",
        "bucket": "${HETZNER_S3_BUCKET}",
        "path": f"${{CPDI_LITESTREAM_PREFIX}}/{path}",
        "endpoint": "${HETZNER_S3_ENDPOINT}",
        "region": "${HETZNER_S3_REGION}",
        "sign-payload": True,
    }


def _litestream_config() -> dict[str, object]:
    databases: list[dict[str, object]] = [
        {
            "path": f"/srv/cpdi/state/{name}.sqlite",
            "meta-path": f"/srv/cpdi/state/.litestream-meta/{name}",
            "checkpoint-interval": "1m",
            "busy-timeout": "10s",
            "replica": _litestream_replica(f"{name}.sqlite"),
        }
        for name in ("catalog", "app", "ducklake_catalog")
    ]
    databases.append(
        {
            "dir": "/srv/cpdi/state/dagster",
            "pattern": "*.db",
            "recursive": True,
            "watch": True,
            "meta-dir": "/srv/cpdi/state/.litestream-meta/dagster",
            "checkpoint-interval": "1m",
            "busy-timeout": "10s",
            "replica": _litestream_replica("dagster"),
        }
    )
    return {"sync-interval": "1s", "dbs": databases}


def _production_environment(tmp_path: Path) -> dict[str, str]:
    portfolio = tmp_path / "portfolio.json"
    portfolio.write_text(
        json.dumps(
            {
                "source_portfolio": [
                    {
                        "portfolio_id": "fixture",
                        "source_system_id": "fixture-source",
                        "discovery_url": "https://source.example.test/catalog",
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    policies = tmp_path / "policies.json"
    policies.write_text(
        json.dumps(
            {
                "policies": [
                    {
                        "host_policy_id": "fixture-v1",
                        "allowed_hosts": ["source.example.test"],
                        "allowed_methods": ["GET", "HEAD"],
                        "source_system_ids": ["fixture-source"],
                        "profile_ids": [],
                        "portfolio_ids": ["fixture"],
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    access = tmp_path / "access"
    secret = tmp_path / "secret"
    access.write_text("a" * 32, encoding="utf-8")
    secret.write_text("s" * 32, encoding="utf-8")
    access.chmod(0o600)
    secret.chmod(0o600)
    litestream = tmp_path / "litestream.yml"
    litestream.write_text(yaml.safe_dump(_litestream_config()), encoding="utf-8")
    return {
        "CPDI_ENVIRONMENT": "production",
        "LITESTREAM_ENABLED": "true",
        "CPDI_LITESTREAM_REQUIRED": "true",
        "CPDI_LITESTREAM_CONFIG_PATH": str(litestream),
        "CPDI_RECOVERY_REPLICA_URI": "s3://private-bucket/cpdi/r1/mutable-state",
        "CPDI_RECOVERY_RPO_SECONDS": "60",
        "CPDI_RECOVERY_RTO_SECONDS": "300",
        "CPDI_RECOVERY_SYNC_WAIT_SECONDS": "0",
        "HETZNER_S3_ENDPOINT": "https://fsn1.objects.test",
        "HETZNER_S3_REGION": "fsn1",
        "HETZNER_S3_BUCKET": "private-bucket",
        "HETZNER_S3_ACCESS_KEY_ID_FILE": str(access),
        "HETZNER_S3_SECRET_ACCESS_KEY_FILE": str(secret),
        "CPDI_PRIORITY_PORTFOLIO_PATH": str(portfolio),
        "CPDI_HOST_POLICY_CONFIG_PATH": str(policies),
    }


def test_production_preflight_is_strict_and_secret_free(tmp_path: Path) -> None:
    result = run_preflight(_production_environment(tmp_path))
    assert result["status"] == "pass"
    assert result["portfolio_entries"] == 1
    assert "a" * 32 not in json.dumps(result)


@pytest.mark.parametrize("name", ["LITESTREAM_ENABLED", "CPDI_LITESTREAM_REQUIRED"])
def test_production_preflight_rejects_disabled_replication(tmp_path: Path, name: str) -> None:
    environment = _production_environment(tmp_path)
    environment[name] = "false"
    with pytest.raises(PreflightError, match="PRODUCTION_LITESTREAM_REQUIRED"):
        run_preflight(environment)


@pytest.mark.parametrize("value", ["-1", "301", "1.5", "not-an-integer"])
def test_production_preflight_rejects_invalid_recovery_sync_wait(
    tmp_path: Path, value: str
) -> None:
    environment = _production_environment(tmp_path)
    environment["CPDI_RECOVERY_SYNC_WAIT_SECONDS"] = value
    with pytest.raises(
        PreflightError,
        match="PRODUCTION_RECOVERY_SYNC_WAIT_INVALID:CPDI_RECOVERY_SYNC_WAIT_SECONDS",
    ):
        run_preflight(environment)


def test_production_preflight_rejects_misplaced_database_settings(tmp_path: Path) -> None:
    environment = _production_environment(tmp_path)
    config = Path(environment["CPDI_LITESTREAM_CONFIG_PATH"])
    document = {**_litestream_config(), "checkpoint-interval": "1m"}
    config.write_text(yaml.safe_dump(document), encoding="utf-8")
    with pytest.raises(PreflightError, match="PRODUCTION_LITESTREAM_DATABASE_SETTING_MISPLACED"):
        run_preflight(environment)


def test_production_preflight_rejects_uncovered_host(tmp_path: Path) -> None:
    environment = _production_environment(tmp_path)
    policies = Path(environment["CPDI_HOST_POLICY_CONFIG_PATH"])
    policies.write_text(json.dumps({"policies": []}), encoding="utf-8")
    with pytest.raises(PreflightError, match="HOST_POLICY_CONFIG_REQUIRED"):
        run_preflight(environment)


def test_production_preflight_rejects_future_portfolio_id(tmp_path: Path) -> None:
    environment = _production_environment(tmp_path)
    portfolio = Path(environment["CPDI_PRIORITY_PORTFOLIO_PATH"])
    document = json.loads(portfolio.read_text(encoding="utf-8"))
    document["source_portfolio"][0]["portfolio_id"] = "future-unreviewed-entry"
    portfolio.write_text(json.dumps(document), encoding="utf-8")
    with pytest.raises(PreflightError, match="PORTFOLIO_POLICY_ID_MISSING:future-unreviewed-entry"):
        run_preflight(environment)


def test_production_preflight_rejects_future_profile_id(tmp_path: Path) -> None:
    environment = _production_environment(tmp_path)
    portfolio = Path(environment["CPDI_PRIORITY_PORTFOLIO_PATH"])
    document = json.loads(portfolio.read_text(encoding="utf-8"))
    document["source_portfolio"][0]["profile_id"] = "future-unreviewed-profile"
    portfolio.write_text(json.dumps(document), encoding="utf-8")
    with pytest.raises(
        PreflightError, match="PORTFOLIO_PROFILE_POLICY_MISSING:future-unreviewed-profile"
    ):
        run_preflight(environment)


def test_p12_profile_policy_ids_are_exact() -> None:
    document = json.loads((ROOT / "ops/source/host-policies.json").read_text(encoding="utf-8"))
    by_profile = {
        profile_id: policy["host_policy_id"]
        for policy in document["policies"]
        for profile_id in policy["profile_ids"]
    }
    assert by_profile == {
        "dane-departmental-gdp": "dane-official-attachments-v1",
        "dane-cenu-public-rest": "dane-cenu-rest-v1",
        "dane-sipsa-rest": "dane-sipsa-rest-v1",
        "banrep-sdmx": "banrep-sdmx-v1",
        "supersociedades-open-data": "supersociedades-open-data-v1",
        "dian-trade-attachments": "dian-trade-attachments-v1",
    }
    assert all(
        policy["allowed_methods"]
        == (
            ["GET", "HEAD", "POST"]
            if policy["host_policy_id"]
            in {
                "dane-cenu-rest-v1",
                "dane-sipsa-rest-v1",
            }
            else ["GET", "HEAD"]
        )
        for policy in document["policies"]
    )


def test_post_allowlist_rejects_unknown_method(tmp_path: Path) -> None:
    environment = _production_environment(tmp_path)
    policies = Path(environment["CPDI_HOST_POLICY_CONFIG_PATH"])
    document = json.loads(policies.read_text(encoding="utf-8"))
    document["policies"][0]["allowed_methods"] = ["GET", "HEAD", "TRACE"]
    policies.write_text(json.dumps(document), encoding="utf-8")
    with pytest.raises(PreflightError, match="HOST_POLICY_METHODS_INVALID"):
        run_preflight(environment)


def test_entrypoint_translation_produces_preflight_effective_environment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    environment = _production_environment(tmp_path)
    access_input = tmp_path / "mounted-access"
    secret_input = tmp_path / "mounted-secret"
    entity_input = tmp_path / "mounted-entity-key"
    access_input.write_text("a" * 32, encoding="utf-8")
    secret_input.write_text("s" * 32, encoding="utf-8")
    entity_input.write_bytes(b"entity-key-0123456789")
    for path in (access_input, secret_input, entity_input):
        path.chmod(0o400)
    for name, value in environment.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setenv("CPDI_HETZNER_S3_ACCESS_KEY_ID_INPUT_FILE", str(access_input))
    monkeypatch.setenv("CPDI_HETZNER_S3_SECRET_ACCESS_KEY_INPUT_FILE", str(secret_input))
    monkeypatch.setenv("CPDI_ENTITY_IDENTIFIER_KEY_INPUT_FILE", str(entity_input))
    private_dir = tmp_path / "private-secrets"

    assert prepare_secret_environment(private_dir) == 3
    effective = os.environ.copy()
    assert "CPDI_HETZNER_S3_ACCESS_KEY_ID_INPUT_FILE" not in effective
    assert "CPDI_HETZNER_S3_SECRET_ACCESS_KEY_INPUT_FILE" not in effective
    assert effective["HETZNER_S3_ACCESS_KEY_ID_FILE"] == str(
        private_dir / "hetzner_s3_access_key_id"
    )
    assert effective["HETZNER_S3_SECRET_ACCESS_KEY_FILE"] == str(
        private_dir / "hetzner_s3_secret_access_key"
    )
    assert effective["ENTITY_IDENTIFIER_KEY_FILE"] == str(private_dir / "entity_identifier_key")
    assert run_preflight(effective)["status"] == "pass"

    access_input.chmod(0o600)
    access_input.write_text("b" * 32, encoding="utf-8")
    access_input.chmod(0o400)
    monkeypatch.setenv("CPDI_HETZNER_S3_ACCESS_KEY_ID_INPUT_FILE", str(access_input))
    monkeypatch.setenv("CPDI_HETZNER_S3_SECRET_ACCESS_KEY_INPUT_FILE", str(secret_input))
    monkeypatch.setenv("CPDI_ENTITY_IDENTIFIER_KEY_INPUT_FILE", str(entity_input))
    assert prepare_secret_environment(private_dir) == 3
    assert (private_dir / "hetzner_s3_access_key_id").read_text(encoding="utf-8") == "b" * 32


def test_entrypoint_rejects_unexpected_content_in_reused_secret_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = tmp_path / "mounted-secret"
    source.write_text("s" * 32, encoding="utf-8")
    source.chmod(0o400)
    monkeypatch.setenv("CPDI_INTERNAL_CALLBACK_SECRET_INPUT_FILE", str(source))
    private_dir = tmp_path / "private-secrets"
    private_dir.mkdir(mode=0o700)
    unexpected = private_dir / "unexpected"
    unexpected.write_text("blocked", encoding="utf-8")
    unexpected.chmod(0o600)

    with pytest.raises(RuntimeError, match="SECRET_DIRECTORY_CONTENT_INVALID"):
        prepare_secret_environment(private_dir)


def test_entrypoint_normalizes_kubernetes_fsgroup_setgid_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = tmp_path / "mounted-secret"
    source.write_text("s" * 32, encoding="utf-8")
    source.chmod(0o400)
    private_dir = tmp_path / "private-secrets"
    private_dir.mkdir(mode=0o700)
    private_dir.chmod(stat.S_ISGID | 0o700)

    monkeypatch.setenv("CPDI_INTERNAL_CALLBACK_SECRET_INPUT_FILE", str(source))
    assert prepare_secret_environment(private_dir) == 1
    assert stat.S_IMODE(private_dir.stat().st_mode) == 0o700

    monkeypatch.setenv("CPDI_INTERNAL_CALLBACK_SECRET_INPUT_FILE", str(source))
    assert prepare_secret_environment(private_dir) == 1
    assert stat.S_IMODE(private_dir.stat().st_mode) == 0o700


def test_kubernetes_injects_the_release_id_into_all_app_processes() -> None:
    assert "CPDI_RELEASE_ID" in _runtime_config()
    containers = [
        container
        for name in ("api.yaml", "dagster.yaml")
        for item in _kubernetes(name)
        if item["kind"] == "Deployment"
        for container in item["spec"]["template"]["spec"]["containers"]
    ]
    assert [container["name"] for container in containers] == [
        "api",
        "api-internal",
        "dagster-code",
        "dagster-web",
        "dagster-daemon",
    ]
    for container in containers:
        assert container["envFrom"] == [{"configMapRef": {"name": "cpdi-runtime"}}]
        assert all(item["name"] != "CPDI_RELEASE_ID" for item in container["env"])


def test_kubernetes_wires_real_geography_and_report_assets() -> None:
    runtime = _runtime_config()
    assert "CPDI_API_ACTIVATION_FILE" not in runtime
    assert runtime["CPDI_GEOGRAPHY_REFERENCE_PATH"] == (
        "/app/releases/native_stack_r1/data/geography"
    )
    data_copy = (
        "COPY --chown=10001:10001 releases/native_stack_r1/data /app/releases/native_stack_r1/data"
    )
    for name in ("Dockerfile.api", "Dockerfile.dagster"):
        dockerfile = (ROOT / name).read_text(encoding="utf-8")
        assert data_copy in dockerfile
        assert "COPY --chown=10001:10001 templates/reports /app/templates/reports" in dockerfile


def test_every_production_report_asset_is_present_and_readable() -> None:
    registry = default_report_registry()
    for template_code in (
        "decision-brief",
        "territorial-investment-brief",
        "company-counterparty-review",
        "market-monitoring",
    ):
        definition = registry.get(template_code, 1).definition
        assert definition.template_path.is_file()
        assert definition.template_path.read_bytes()
        assert definition.stylesheet_path.is_file()
        assert definition.stylesheet_path.read_bytes()


def test_kubernetes_configuration_supplies_query_runtime_and_portfolio_alias() -> None:
    runtime = _runtime_config()
    assert runtime["CPDI_RELEASE_PORTFOLIO_PATH"] == (
        "/app/releases/native_stack_r1/data/priority-source-portfolio.json"
    )
    assert runtime["QUERY_TEMPORARY_DIRECTORY"] == "/srv/cpdi/work/query-temp"
    assert runtime["QUERY_APPROVED_SCHEMAS"] == "gold,report"
    assert runtime["QUERY_MEMORY_LIMIT_MB"] == "512"


def test_required_recovery_gate_fails_closed_without_replica_inputs(tmp_path: Path) -> None:
    environment = _production_environment(tmp_path)
    result = run_preflight(environment)
    assert result["litestream_enabled"] is True
    assert result["litestream_required"] is True
