"""Runtime composition checks against the real released geography artifact."""

from __future__ import annotations

import importlib
import json
import sys
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path

from cpdi_contracts import EvidenceRef, HashRef, LakeSnapshotRef, ReadContext
from cpdi_lakehouse import DuckLakeRuntime


def _entrypoint(tmp_path: Path, monkeypatch):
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
    return importlib.import_module("ops.runtime.api_entrypoint")


class _ReadinessResult:
    def __init__(self, row_count: int, lineage_count: int) -> None:
        self._rows = [{"row_count": row_count, "lineage_count": lineage_count}]

    def to_pylist(self) -> list[dict[str, int]]:
        return self._rows


class _ReadinessReader:
    def __init__(self) -> None:
        self.snapshots = {
            table_name: LakeSnapshotRef(
                table_name=table_name,
                snapshot_id=f"snapshot-{table_name}",
                schema_hash=HashRef(hex_digest="a" * 64),
                row_count=row_count,
                committed_at=datetime(2026, 8, 30, tzinfo=UTC),
            )
            for table_name, row_count in (
                ("gold.entity_current", 3),
                ("gold.entity_relationship", 0),
            )
        }
        self.lineage = {
            "gold.entity_current": (3, 3),
            "gold.entity_relationship": (0, 0),
        }

    def current_snapshot(self, table_name: str) -> LakeSnapshotRef:
        return self.snapshots[table_name]

    def execute_arrow_bounded(
        self,
        sql: str,
        parameters: tuple[object, ...],
        *,
        timeout_seconds: int,
    ) -> _ReadinessResult:
        del parameters, timeout_seconds
        table_name = next(name for name in self.lineage if name in sql)
        row_count, lineage_count = self.lineage[table_name]
        return _ReadinessResult(row_count, lineage_count)


class _ReadinessReaderFactory:
    def __init__(self, reader: _ReadinessReader) -> None:
        self.reader = reader

    @contextmanager
    def open(self, context: ReadContext, *, purpose: str):
        del context, purpose
        yield self.reader


def test_real_divipola_release_binds_geography_and_metric_dependencies(
    tmp_path: Path, monkeypatch
) -> None:
    module = _entrypoint(tmp_path, monkeypatch)
    geography = module._load_geography_reference()
    assert geography is not None
    assert len(geography.all_units()) == 9316
    dane_profile = module._load_dane_market_profile()
    assert dane_profile is not None
    assert dane_profile.provider_version == "dane-decision-backbone-2026-09-04-v2"

    dependencies = module.compose_serving_dependencies(module.settings, module.logger)
    assert dependencies.geography_reference is not None
    assert dependencies.geography_profiles is not None
    profile = dependencies.geography_profiles.build_profile(
        "geo-divipola-05", None, ReadContext(trace_id="dane-profile-test")
    )
    assert profile.geography.code == "05"
    assert len(profile.metrics) == 11
    assert len(profile.source_revision_ids) == 10
    assert set(profile.source_revision_ids) < set(
        dependencies.geography_profiles.source_revision_ids
    )
    assert not any("municipal-value-added" in item for item in profile.source_revision_ids)
    assert dependencies.metric_registry is not None
    assert dependencies.metric_input_resolver is not None
    assert dependencies.metric_query_executor is not None
    # The legacy boolean attestation is insufficient: this fixture has no
    # readable, lineage-complete entity gold snapshot, so P15 remains absent.
    assert dependencies.entities is None


def test_entity_gold_readiness_requires_snapshot_key_and_lineage(
    tmp_path: Path, monkeypatch
) -> None:
    module = _entrypoint(tmp_path, monkeypatch)
    reader = _ReadinessReader()
    factory = _ReadinessReaderFactory(reader)
    key = b"entity-readiness-test-key"

    assert module.entity_gold_readiness_code(factory, key) is None
    assert (
        module.entity_gold_readiness_code(factory, None) == "ENTITY_IDENTIFIER_KEY_NOT_CONFIGURED"
    )

    reader.lineage["gold.entity_current"] = (3, 2)
    assert (
        module.entity_gold_readiness_code(factory, key) == "ENTITY_GOLD_SOURCE_LINEAGE_UNAVAILABLE"
    )

    # Merge-mode entity tables retain prior accepted rows. The current
    # snapshot count is the latest commit delta, so a larger fully-lineaged
    # live table is valid.
    reader.snapshots["gold.entity_current"] = reader.snapshots["gold.entity_current"].model_copy(
        update={"row_count": 1}
    )
    reader.snapshots["gold.entity_relationship"] = reader.snapshots[
        "gold.entity_relationship"
    ].model_copy(update={"row_count": 0})
    reader.lineage["gold.entity_current"] = (3, 3)
    reader.lineage["gold.entity_relationship"] = (2, 2)
    assert module.entity_gold_readiness_code(factory, key) is None

    reader.snapshots["gold.entity_current"] = reader.snapshots["gold.entity_current"].model_copy(
        update={"row_count": 4}
    )
    assert module.entity_gold_readiness_code(factory, key) == "ENTITY_GOLD_SNAPSHOT_UNAVAILABLE"

    reader.snapshots["gold.entity_current"] = reader.snapshots["gold.entity_current"].model_copy(
        update={"row_count": 0}
    )
    reader.lineage["gold.entity_current"] = (0, 0)
    assert module.entity_gold_readiness_code(factory, key) == "ENTITY_GOLD_SNAPSHOT_UNAVAILABLE"


def test_entity_gold_lineage_sql_executes_against_duckdb_list_columns(
    tmp_path: Path, monkeypatch
) -> None:
    module = _entrypoint(tmp_path, monkeypatch)
    lakehouse = DuckLakeRuntime(
        tmp_path / "lineage-catalog.sqlite",
        tmp_path / "lineage-data",
        table_contracts=(),
        approved_views=(),
        clock=None,
        id_factory=None,
        migrations_dir=tmp_path / "lineage-migrations",
        memory_limit_mb=128,
        threads=1,
        temporary_directory=tmp_path / "lineage-temp",
    )
    connection = lakehouse.connect(read_only=False)
    try:
        connection.execute("CREATE SCHEMA gold")
        for table_name in ("entity_current", "entity_relationship"):
            connection.execute(
                f"CREATE TABLE gold.{table_name} "
                "(source_revision_ids VARCHAR[], source_asset_ids VARCHAR[])"
            )
            connection.execute(
                f"INSERT INTO gold.{table_name} VALUES (['revision-1'], ['asset-1'])"  # noqa: S608 - fixed fixture relation
            )
            observed = connection.execute(
                module._entity_lineage_sql(f"gold.{table_name}")
            ).fetchone()
            assert observed == (1, 1)
    finally:
        connection.close()


def test_entity_service_stays_disabled_without_reviewed_gold_attestation(
    tmp_path: Path, monkeypatch
) -> None:
    module = _entrypoint(tmp_path, monkeypatch)
    monkeypatch.delenv("CPDI_ENTITY_GOLD_READY")
    dependencies = module.compose_serving_dependencies(module.settings, module.logger)
    assert dependencies.entities is None


def test_report_evidence_resolves_only_succeeded_tenant_scoped_query_receipt(
    tmp_path: Path, monkeypatch
) -> None:
    module = _entrypoint(tmp_path, monkeypatch)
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


def test_document_store_never_uses_local_storage_in_production(tmp_path: Path, monkeypatch) -> None:
    from types import SimpleNamespace

    module = _entrypoint(tmp_path, monkeypatch)
    local = tmp_path / "local-documents"
    monkeypatch.setenv("CPDI_DOCUMENT_STORE_LOCAL_ROOT", str(local))
    # Production ignores the development store and, without S3 settings, stays disabled.
    assert module.compose_document_store(module.settings, module.logger) is None
    assert not local.exists()
    development = SimpleNamespace(common=SimpleNamespace(environment="development"))
    store = module.compose_document_store(development, module.logger)
    assert store is not None and local.is_dir()
    reference = store.reference("tenant-a", "document_1", "a" * 64, 1)
    assert reference.key.startswith("tenant-documents/tenant-a/document_1/")
    assert (
        module.compose_serving_dependencies(module.settings, module.logger).document_object_store
        is None
    )
