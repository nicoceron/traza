from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from cpdi_api import build_runtime_services, create_app
from cpdi_config import ApiSettings

ROOT = Path(__file__).resolve().parents[3]
REGISTRY = ROOT / "releases/native_stack_r1/data/materialized-socrata-registry.json"
SOCRATA_PUBLIC_MANIFEST = (
    ROOT / "releases/native_stack_r1/data/socrata-public-metadata-manifest.json"
)
EXTERNAL_MANIFEST = ROOT / "releases/native_stack_r1/data/external-metadata-manifest.json"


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
    legacy_registry = json.loads(REGISTRY.read_text(encoding="utf-8"))
    withdrawn = dict(legacy_registry["datasets"][0])
    withdrawn["dataset_id"] = "zzzz-zzzz"
    withdrawn["title_untrusted"] = "Withdrawn upgrade-path fixture"
    legacy_registry["datasets"].append(withdrawn)
    legacy_registry["registry_sha256"] = "f" * 64
    legacy_registry_path = tmp_path / "legacy-materialized-registry.json"
    legacy_registry_path.write_text(json.dumps(legacy_registry), encoding="utf-8")
    monkeypatch.setenv("CPDI_MATERIALIZED_REGISTRY_PATH", str(legacy_registry_path))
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
    # Exercise the live pilot's actual upgrade path: first compose the former
    # 213-snapshot catalog, then upgrade that same SQLite state in place.
    build_runtime_services(settings, Logger())
    monkeypatch.setenv("CPDI_SOCRATA_PUBLIC_METADATA_MANIFEST_PATH", str(SOCRATA_PUBLIC_MANIFEST))
    monkeypatch.setenv("CPDI_EXTERNAL_METADATA_MANIFEST_PATH", str(EXTERNAL_MANIFEST))
    services = build_runtime_services(settings, Logger())
    # A restart validates release hashes but reuses completed scan receipts
    # instead of inserting the 22,120 metadata assets a second time.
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
        complete_socrata = client.get(
            "/v1/catalog/assets",
            params={
                "query": "datos.gov.co/d/",
                "source_system_ids": "source-socrata-materialized",
                "statuses": "active",
                "limit": 1,
            },
            headers={"Authorization": f"Bearer {token}"},
        )
        assert complete_socrata.status_code == 200
        assert complete_socrata.json()["total_estimate"] == 8_390
        withdrawn_result = client.get(
            "/v1/catalog/assets",
            params={
                "query": "zzzz-zzzz",
                "source_system_ids": "source-socrata-materialized",
                "statuses": "missing",
                "limit": 10,
            },
            headers={"Authorization": f"Bearer {token}"},
        )
        assert withdrawn_result.status_code == 200
        assert withdrawn_result.json()["total_estimate"] == 1
        assert withdrawn_result.json()["items"][0]["status"] == "missing"

        response = client.get(
            "/v1/catalog/assets",
            params={
                "query": "MATRICULA",
                "source_system_ids": "source-socrata-materialized",
                "limit": 100,
            },
            headers={"Authorization": f"Bearer {token}"},
        )
        assert response.status_code == 200
        assert response.json()["total_estimate"] >= 1
        assert all(item["access_class"] == "PUBLIC_METADATA" for item in response.json()["items"])
        socrata_detail = client.get(
            f"/v1/catalog/assets/{response.json()['items'][0]['asset_id']}",
            headers={"Authorization": f"Bearer {token}"},
        )
        assert socrata_detail.status_code == 200
        socrata_metadata = socrata_detail.json()["asset"]["source_metadata"]
        assert isinstance(socrata_metadata["exact_count"], int)
        assert socrata_metadata["count_status"] == "exact"
        assert socrata_metadata["raw_rows_retained"] is False
        assert socrata_metadata["value_profiles_retained"] is False

        external = client.get(
            "/v1/catalog/assets",
            params={
                "query": "Cartografía Básica Digital",
                "source_system_ids": "icde-geonetwork",
                "limit": 10,
            },
            headers={"Authorization": f"Bearer {token}"},
        )
        assert external.status_code == 200
        assert external.json()["total_estimate"] >= 1
        assert all(
            item["source_system_id"] == "icde-geonetwork" for item in external.json()["items"]
        )
        external_detail = client.get(
            f"/v1/catalog/assets/{external.json()['items'][0]['asset_id']}",
            headers={"Authorization": f"Bearer {token}"},
        )
        assert external_detail.status_code == 200
        assert external_detail.json()["asset"]["materialization_tier"] == 0
        assert external_detail.json()["asset"]["source_metadata"]["review_required"] is True
        assert external_detail.json()["asset"]["source_metadata"]["auto_queryable"] is False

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
