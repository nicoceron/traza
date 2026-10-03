"""P02 model, loader, secret-file, and redaction acceptance tests."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from pydantic import SecretStr, ValidationError

import cpdi_config.loaders as loaders
from cpdi_config import (
    REDACTED,
    AgentSettings,
    ApiSettings,
    CommonSettings,
    EdgeSettings,
    QuerySettings,
    StorageSettings,
    load_agent_settings,
    load_api_settings,
    load_storage_settings,
    redact,
)
from cpdi_config.export import canonical_contract_bytes, contract_document

REPO_ROOT = Path(__file__).resolve().parents[3]


def _secret(path: Path, value: str = "test-secret-value") -> Path:
    path.write_text(value, encoding="utf-8")
    path.chmod(0o600)
    return path


def _base_environment(tmp_path: Path) -> dict[str, str]:
    callback = _secret(tmp_path / "callback.secret")
    pepper = _secret(tmp_path / "pepper.secret")
    return {
        "CPDI_ENVIRONMENT": "test",
        "CPDI_RELEASE_ID": "test-r1",
        "CPDI_STATE_DIR": str(tmp_path / "state"),
        "CPDI_WORK_DIR": str(tmp_path / "work"),
        "CPDI_CACHE_DIR": str(tmp_path / "cache"),
        "LITESTREAM_ENABLED": "false",
        "EDGE_MODE": "direct",
        "PUBLIC_BASE_URL": "https://api.example.test",
        "CORS_ALLOWED_ORIGINS": "https://web.example.test",
        "CATALOG_DB_PATH": str(tmp_path / "state" / "catalog.sqlite"),
        "APP_DB_PATH": str(tmp_path / "state" / "app.sqlite"),
        "INTERNAL_CALLBACK_SECRET_FILE": str(callback),
        "APP_TOKEN_PEPPER_FILE": str(pepper),
    }


def test_models_are_frozen_strict_and_require_absolute_paths(tmp_path: Path) -> None:
    common = CommonSettings(
        environment="test",
        release_id="r1",
        service_name="api",
        state_dir=tmp_path / "state",
        work_dir=tmp_path / "work",
        cache_dir=tmp_path / "cache",
    )
    assert common.litestream_enabled is False
    with pytest.raises(ValidationError):
        common.release_id = "changed"
    with pytest.raises(ValidationError):
        CommonSettings(
            environment="test",
            release_id="r1",
            service_name="api",
            state_dir=Path("relative"),
            work_dir=tmp_path,
            cache_dir=tmp_path,
        )
    with pytest.raises(ValidationError):
        CommonSettings(
            environment="test",
            release_id="r1",
            service_name="api",
            state_dir=tmp_path,
            work_dir=tmp_path,
            cache_dir=tmp_path,
            unknown=True,
        )


def test_api_loader_reads_environment_once(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    environment = _base_environment(tmp_path)
    calls = 0

    def snapshot() -> dict[str, str]:
        nonlocal calls
        calls += 1
        return environment

    monkeypatch.setattr(loaders, "_snapshot_environment", snapshot)
    settings = load_api_settings()
    assert calls == 1
    assert settings.common.service_name == "api"
    assert settings.common.litestream_enabled is False
    assert settings.catalog_db_path.is_absolute()


def test_litestream_can_be_enabled_for_a_recovery_validated_release(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    environment = _base_environment(tmp_path)
    environment["LITESTREAM_ENABLED"] = "true"
    monkeypatch.setattr(loaders, "_snapshot_environment", lambda: environment)
    assert load_api_settings().common.litestream_enabled is True


def test_production_refuses_public_listener_and_weak_secret_permissions(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    environment = _base_environment(tmp_path)
    environment["CPDI_ENVIRONMENT"] = "production"
    environment["API_BIND_HOST"] = "0.0.0.0"  # noqa: S104 - negative production test
    environment["INTERNAL_CALLBACK_SECRET_FILE"] = str(
        _secret(tmp_path / "prod-callback.secret", "a-production-callback-secret")
    )
    environment["APP_TOKEN_PEPPER_FILE"] = str(
        _secret(tmp_path / "prod-pepper.secret", "a-production-token-pepper")
    )
    monkeypatch.setattr(loaders, "_snapshot_environment", lambda: environment)
    with pytest.raises(ValidationError, match="PUBLIC_APPLICATION_LISTENER_FORBIDDEN"):
        load_api_settings()

    environment["API_BIND_HOST"] = "127.0.0.1"
    Path(environment["APP_TOKEN_PEPPER_FILE"]).chmod(0o644)
    with pytest.raises(ValueError, match="PRODUCTION_SECRET_FILE_PERMISSIONS_INVALID"):
        load_api_settings()


def test_cloudflare_requires_valid_proxy_and_external_key_material(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    environment = _base_environment(tmp_path)
    environment["EDGE_MODE"] = "cloudflare"
    environment["TRUSTED_PROXY_CIDRS"] = "173.245.48.0/20"
    environment["CLOUDFLARE_ORIGIN_CERT_FILE"] = str(
        _secret(tmp_path / "origin.pem", "certificate")
    )
    environment["CLOUDFLARE_ORIGIN_KEY_FILE"] = str(_secret(tmp_path / "origin.key", "private-key"))
    monkeypatch.setattr(loaders, "_snapshot_environment", lambda: environment)
    settings = load_api_settings()
    assert settings.edge.mode == "cloudflare"
    assert settings.edge.trusted_proxy_cidrs == ["173.245.48.0/20"]

    with pytest.raises(ValidationError, match="CLOUDFLARE_KEY_MATERIAL_REQUIRED"):
        EdgeSettings(
            mode="cloudflare",
            public_base_url="https://api.example.test",
            trusted_proxy_cidrs=["173.245.48.0/20"],
        )


def test_direct_edge_names_in_cluster_proxies_and_tunnel_connectors(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    environment = _base_environment(tmp_path)
    environment["TRUSTED_PROXY_CIDRS"] = "10.42.0.0/16"
    environment["TUNNEL_CONNECTOR_HOSTS"] = "tunnel-connector.cpdi.svc.cluster.local"
    monkeypatch.setattr(loaders, "_snapshot_environment", lambda: environment)
    edge = load_api_settings().edge
    assert edge.mode == "direct"
    assert edge.trusted_proxy_cidrs == ["10.42.0.0/16"]
    assert edge.tunnel_connector_hosts == ["tunnel-connector.cpdi.svc.cluster.local"]

    base = {"public_base_url": "https://api.example.test", "trusted_proxy_cidrs": ["10.42.0.0/16"]}
    assert EdgeSettings(**base, tunnel_connector_hosts=["10.42.0.30"]).tunnel_connector_hosts
    for host in ("bad_host.local", "Tunnel.local", "tunnel..local", "-tunnel.local", "a" * 64):
        with pytest.raises(ValidationError, match="TUNNEL_CONNECTOR_HOST_INVALID"):
            EdgeSettings(**base, tunnel_connector_hosts=[host])
    with pytest.raises(ValidationError, match="TUNNEL_CONNECTOR_REQUIRES_TRUSTED_PROXIES"):
        EdgeSettings(
            public_base_url="https://api.example.test", tunnel_connector_hosts=["tunnel.local"]
        )


def test_storage_loader_validates_prefixes_and_secret_references(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    environment = {
        "CPDI_ENVIRONMENT": "test",
        "HETZNER_S3_ENDPOINT": "https://fsn1.example.test",
        "HETZNER_S3_REGION": "fsn1",
        "HETZNER_S3_BUCKET": "cpdi-private",
        "HETZNER_S3_ACCESS_KEY_ID_FILE": str(_secret(tmp_path / "access")),
        "HETZNER_S3_SECRET_ACCESS_KEY_FILE": str(_secret(tmp_path / "secret")),
        "OBJECT_STORE_LOCAL_SPOOL_DIR": str(tmp_path / "spool"),
    }
    monkeypatch.setattr(loaders, "_snapshot_environment", lambda: environment)
    settings = load_storage_settings()
    assert settings.raw_prefix == "raw/"
    with pytest.raises(ValidationError, match="OBJECT_PREFIX_INVALID"):
        StorageSettings(**{**settings.model_dump(), "raw_prefix": "/raw"})


def test_agent_loader_requires_key_and_model_only_when_enabled(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    environment = {"CPDI_ENVIRONMENT": "test", "AGENT_ENABLED": "false"}
    monkeypatch.setattr(loaders, "_snapshot_environment", lambda: environment)
    assert load_agent_settings() == AgentSettings()

    environment["AGENT_ENABLED"] = "true"
    with pytest.raises(ValidationError, match="ENABLED_AGENT_REQUIRES_KEY_AND_MODEL"):
        load_agent_settings()
    environment["OPENAI_API_KEY_FILE"] = str(_secret(tmp_path / "openai", "sk-test-value"))
    environment["OPENAI_MODEL"] = "gpt-test"
    assert load_agent_settings().enabled is True


def test_query_limit_cross_validation(tmp_path: Path) -> None:
    with pytest.raises(ValidationError, match="DEFAULT_QUERY_LIMIT_EXCEEDS_HARD_LIMIT"):
        QuerySettings(
            ducklake_catalog_path=tmp_path / "ducklake.sqlite",
            temporary_directory=tmp_path / "query",
            default_max_rows=1000,
            hard_max_rows=100,
        )


def test_redaction_scrubs_nested_keys_secret_types_and_registered_values(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    secret_value = "sk-live-super-secret"
    environment = {
        "CPDI_ENVIRONMENT": "test",
        "AGENT_ENABLED": "true",
        "OPENAI_API_KEY_FILE": str(_secret(tmp_path / "key", secret_value)),
        "OPENAI_MODEL": "gpt-test",
    }
    monkeypatch.setattr(loaders, "_snapshot_environment", lambda: environment)
    load_agent_settings()
    payload = {
        "authorization": "Bearer visible",
        "nested": [SecretStr("hidden"), f"failure contained {secret_value}"],
    }
    redacted = redact(payload)
    assert redacted["authorization"] == REDACTED
    assert redacted["nested"] == [REDACTED, f"failure contained {REDACTED}"]
    assert secret_value not in json.dumps(redacted)


def test_settings_contract_is_deterministic_and_checked_in() -> None:
    path = REPO_ROOT / "contracts" / "config" / "settings-v1.json"
    assert path.read_bytes() == canonical_contract_bytes()
    document = contract_document()
    assert document["rules"]["litestream_enabled"].startswith("boolean")
    assert document["environment_mapping"]["OPENAI_API_KEY_FILE"]["secret"] is True


def test_exact_public_model_fields() -> None:
    assert list(ApiSettings.model_fields) == [
        "common",
        "edge",
        "bind_host",
        "bind_port",
        "cors_allowed_origins",
        "max_request_bytes",
        "max_concurrent_requests",
        "catalog_db_path",
        "app_db_path",
        "internal_callback_secret_file",
        "app_token_pepper_file",
        "agent_enabled",
    ]
