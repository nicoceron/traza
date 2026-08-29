"""Runtime composition checks against the real released geography artifact."""

from __future__ import annotations

import importlib
import json
import sys
from pathlib import Path

from cpdi_contracts import EvidenceRef, ReadContext


def test_real_divipola_release_binds_geography_and_metric_dependencies(
    tmp_path: Path, monkeypatch
) -> None:
    secret_dir = tmp_path / "secrets"
    secret_dir.mkdir()
    callback = secret_dir / "callback"
    pepper = secret_dir / "pepper"
    entity_key = secret_dir / "entity-key"
    callback.write_text("c" * 32, encoding="utf-8")
    pepper.write_text("p" * 32, encoding="utf-8")
    entity_key.write_bytes(b"entity-hmac-key-0123456789")
    for path in (callback, pepper, entity_key):
        path.chmod(0o600)
    state = tmp_path / "state"
    work = tmp_path / "work"
    cache = tmp_path / "cache"
    values = {
        "CPDI_ENVIRONMENT": "production",
        "CPDI_RELEASE_ID": "r1",
        "CPDI_STATE_DIR": str(state),
        "CPDI_WORK_DIR": str(work),
        "CPDI_CACHE_DIR": str(cache),
        "LITESTREAM_ENABLED": "false",
        "PUBLIC_BASE_URL": "https://api.example.test",
        "CORS_ALLOWED_ORIGINS": "https://app.example.test",
        "API_BIND_HOST": "127.0.0.1",
        "CATALOG_DB_PATH": str(state / "catalog.sqlite"),
        "APP_DB_PATH": str(state / "app.sqlite"),
        "DUCKLAKE_CATALOG_PATH": str(state / "ducklake_catalog.sqlite"),
        "QUERY_TEMPORARY_DIRECTORY": str(work / "query-temp"),
        "QUERY_APPROVED_SCHEMAS": "gold,report",
        "INTERNAL_CALLBACK_SECRET_FILE": str(callback),
        "APP_TOKEN_PEPPER_FILE": str(pepper),
        "ENTITY_IDENTIFIER_KEY_FILE": str(entity_key),
        "CPDI_ENTITY_GOLD_READY": "true",
        "CPDI_BOOTSTRAP_API_TOKEN_FILE": str(state / "bootstrap-api-token"),
        "CPDI_MATERIALIZED_REGISTRY_PATH": str(
            Path(__file__).resolve().parents[2]
            / "releases/native_stack_r1/data/materialized-socrata-registry.json"
        ),
    }
    for name, value in values.items():
        monkeypatch.setenv(name, value)

    sys.modules.pop("ops.runtime.api_entrypoint", None)
    module = importlib.import_module("ops.runtime.api_entrypoint")
    geography = module._load_geography_reference()
    assert geography is not None
    assert len(geography.all_units()) == 9316

    dependencies = module.compose_serving_dependencies(module.settings, module.logger)
    assert dependencies.geography_reference is not None
    assert dependencies.geography_profiles is not None
    assert dependencies.metric_registry is not None
    assert dependencies.metric_input_resolver is not None
    assert dependencies.metric_query_executor is not None
    assert dependencies.entities is not None
    assert callable(dependencies.entities.search)


def test_entity_service_stays_disabled_without_reviewed_gold_attestation(
    tmp_path: Path, monkeypatch
) -> None:
    test_real_divipola_release_binds_geography_and_metric_dependencies(tmp_path, monkeypatch)
    module = importlib.import_module("ops.runtime.api_entrypoint")
    monkeypatch.delenv("CPDI_ENTITY_GOLD_READY")
    dependencies = module.compose_serving_dependencies(module.settings, module.logger)
    assert dependencies.entities is None


def test_report_evidence_resolves_only_succeeded_tenant_scoped_query_receipt(
    tmp_path: Path, monkeypatch
) -> None:
    test_real_divipola_release_binds_geography_and_metric_dependencies(tmp_path, monkeypatch)
    module = importlib.import_module("ops.runtime.api_entrypoint")
    audit = tmp_path / "query-audit.jsonl"
    audit.write_text(
        "\n".join(
            json.dumps(item)
            for item in (
                {
                    "event_type": "analytical_query",
                    "status": "failed",
                    "query_execution_id": "query-failed",
                    "tenant_id": "tenant-a",
                },
                {
                    "event_type": "analytical_query",
                    "status": "succeeded",
                    "query_execution_id": "query-ok",
                    "tenant_id": "tenant-a",
                },
            )
        )
        + "\n",
        encoding="utf-8",
    )
    resolver = module.QueryAuditEvidenceResolver(audit)
    evidence = EvidenceRef(
        evidence_id="evidence_query_query-ok",
        evidence_type="query_execution",
        object_id="query-ok",
        label="query receipt",
        access_class="authorized",
    )
    assert resolver.resolve(
        evidence,
        ReadContext(trace_id="report", tenant_id="tenant-a", purpose_code="report"),
    )
    assert not resolver.resolve(
        evidence,
        ReadContext(trace_id="report", tenant_id="tenant-b", purpose_code="report"),
    )
