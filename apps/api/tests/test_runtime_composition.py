from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from cpdi_api import build_runtime_services, create_app
from cpdi_config import ApiSettings

ROOT = Path(__file__).resolve().parents[3]
REGISTRY = ROOT / "releases/native_stack_r1/data/materialized-socrata-registry.json"


class Logger:
    def bind(self, **_context: Any) -> Logger:
        return self

    def debug(self, _event: str, **_fields: Any) -> None:
        return None

    info = debug
    warning = debug
    error = debug


def test_runtime_composition_seeds_verified_catalog_and_reports_degraded_domains(
    tmp_path: Path, monkeypatch
) -> None:
    pepper = tmp_path / "pepper"
    pepper.write_bytes(b"p" * 32)
    pepper.chmod(0o600)
    callback = tmp_path / "callback"
    callback.write_bytes(b"c" * 32)
    callback.chmod(0o600)
    token_file = tmp_path / "bootstrap-token"
    monkeypatch.setenv("CPDI_BOOTSTRAP_API_TOKEN_FILE", str(token_file))
    monkeypatch.setenv("CPDI_MATERIALIZED_REGISTRY_PATH", str(REGISTRY))
    settings = ApiSettings.model_validate(
        {
            "common": {
                "environment": "test",
                "release_id": "runtime-test",
                "service_name": "api",
                "state_dir": str(tmp_path / "state"),
                "work_dir": str(tmp_path / "work"),
                "cache_dir": str(tmp_path / "cache"),
            },
            "edge": {"mode": "direct", "public_base_url": "https://api.example.test"},
            "cors_allowed_origins": ["https://app.example.test"],
            "catalog_db_path": str(tmp_path / "state/catalog.sqlite"),
            "app_db_path": str(tmp_path / "state/app.sqlite"),
            "internal_callback_secret_file": str(callback),
            "app_token_pepper_file": str(pepper),
            "agent_enabled": False,
        }
    )
    services = build_runtime_services(settings, Logger())
    app = create_app(settings, services)
    token = token_file.read_text().strip()
    with TestClient(app) as client:
        ready = client.get("/health/ready")
        assert ready.status_code == 200
        assert ready.json()["ready"] is True
        assert set(ready.json()["degraded_features"]) == {
            "agent",
            "analytical_query",
            "document_search",
            "entities",
            "geography_profiles",
            "metric_execution",
            "report_drafts",
        }
        response = client.get(
            "/v1/catalog/assets",
            params={"query": "MATRICULA", "limit": 100},
            headers={"Authorization": f"Bearer {token}"},
        )
        assert response.status_code == 200
        assert response.json()["total_estimate"] >= 1
        assert all(
            item["access_class"] == "UNKNOWN_REVIEW_REQUIRED" for item in response.json()["items"]
        )

        disabled = client.post(
            "/v1/query",
            json={
                "sql": "SELECT 1 FROM gold.example",
                "parameters": {},
                "limits": {
                    "max_rows": 10,
                    "max_result_bytes": 10000,
                    "timeout_seconds": 5,
                    "max_threads": 1,
                    "memory_limit_mb": 128,
                },
            },
            headers={"Authorization": f"Bearer {token}"},
        )
        assert disabled.status_code == 503
        assert disabled.json()["error"]["code"] == "APPROVED_VIEWS_NOT_PROMOTED"
