from __future__ import annotations

import hashlib
import json
from contextlib import contextmanager
from datetime import UTC, date, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pyarrow as pa
import pytest

from cpdi_api import (
    ServingDependencies,
    build_runtime_services,
)
from cpdi_api.activation import (
    P15_CURATED_APPROVED_VIEWS_HASH,
    P15_CURATED_REGISTRY_HASH,
    P15_CURATED_TABLE_CONTRACTS_HASH,
)
from cpdi_api.runtime import RefreshingContributor
from cpdi_contracts import (
    AnalyticalQueryRequest,
    DependencyCheck,
    DependencyUnavailable,
    GeographyUnit,
    GeographyVersion,
    HashRef,
    LakeSnapshotRef,
    ReadContext,
)
from cpdi_geography import GeographyReferenceService
from cpdi_metrics import P15_APPROVED_VIEWS, MetricRegistry
from cpdi_query import RecordingQueryAuditSink, production_approved_query_registry
from cpdi_reports import InMemoryEvidenceResolver, default_report_registry

ROOT = Path(__file__).resolve().parents[3]
REGISTRY = ROOT / "releases/native_stack_r1/data/materialized-socrata-registry.json"


class SequencedHealthContributor:
    name = "slow_lake"
    critical_for_startup = False
    critical_for_readiness = True

    def __init__(self) -> None:
        self.calls = 0

    def check(self) -> DependencyCheck:
        self.calls += 1
        available = self.calls == 1
        return DependencyCheck(
            name=self.name,
            status="ok" if available else "unavailable",
            safe_code=None if available else "SLOW_LAKE_UNAVAILABLE",
            checked_at=datetime(2026, 8, 31, tzinfo=UTC),
        )


def test_expensive_health_contributor_returns_cached_value_while_refreshing(
    monkeypatch,
) -> None:
    now = [0.0]
    queued: list[Any] = []

    class DeferredThread:
        def __init__(self, *, target, name: str, daemon: bool) -> None:
            del name, daemon
            self.target = target

        def start(self) -> None:
            queued.append(self.target)

    monkeypatch.setattr("cpdi_api.runtime.threading.Thread", DeferredThread)
    delegate = SequencedHealthContributor()
    contributor = RefreshingContributor(
        delegate,
        refresh_interval_seconds=10,
        monotonic=lambda: now[0],
    ).prime()

    now[0] = 11.0
    cached = contributor.check()

    assert cached.status == "ok"
    assert delegate.calls == 1
    assert len(queued) == 1

    queued[0]()
    refreshed = contributor.check()
    assert refreshed.status == "unavailable"
    assert refreshed.safe_code == "SLOW_LAKE_UNAVAILABLE"


class Reader:
    def current_snapshot(self, table_name: str) -> LakeSnapshotRef:
        from datetime import UTC, datetime

        return LakeSnapshotRef(
            table_name=table_name,
            snapshot_id=f"snapshot-{table_name}",
            schema_hash=HashRef(hex_digest="a" * 64),
            row_count=1,
            committed_at=datetime(2026, 8, 27, tzinfo=UTC),
        )

    def execute_arrow_bounded(
        self,
        sql: str,
        parameters: tuple[object, ...],
        *,
        timeout_seconds: float,
    ) -> pa.Table:
        del sql, parameters, timeout_seconds
        return pa.table({"domain": ["test"]})


class ReaderFactory:
    @contextmanager
    def open(self, context: ReadContext, *, purpose: str):
        del context, purpose
        yield Reader()


class MissingSnapshotReader(Reader):
    def current_snapshot(self, table_name: str) -> LakeSnapshotRef:
        if table_name == "gold.company_counterparty_financial_observations":
            raise RuntimeError("fixture snapshot absent")
        return super().current_snapshot(table_name)


class MissingSnapshotReaderFactory:
    @contextmanager
    def open(self, context: ReadContext, *, purpose: str):
        del context, purpose
        yield MissingSnapshotReader()


class UnavailableReaderFactory:
    @contextmanager
    def open(self, context: ReadContext, *, purpose: str):
        del context, purpose
        raise DependencyUnavailable("fixture unavailable", code="FIXTURE_UNAVAILABLE")
        yield  # pragma: no cover


class SearchReader:
    def open_current(self, index_name: str, context: ReadContext):
        del index_name, context
        raise AssertionError("search execution is not needed for this composition test")


class ObjectStore:
    def put_file(self, path: Path, key: str, metadata: Any) -> Any:
        del path, key, metadata
        raise AssertionError("report finalization is not needed for this composition test")

    def open_reader(self, reference: Any) -> Any:
        del reference
        raise AssertionError("report artifact reads are not needed for this composition test")


class GeographyProfiles:
    provider_version = "divipola-test-v1"
    source_revision_ids = ("geo-revision-1",)

    def build_profile(self, geography_id: str, as_of: Any, context: ReadContext) -> Any:
        del geography_id, as_of, context
        return SimpleNamespace(source_revision_ids=["geo-revision-1"])


class Agent:
    async def run(self, request: Any, context: Any) -> Any:
        del request, context
        return None


def _geography_reference() -> GeographyReferenceService:
    version = GeographyVersion(
        geography_version_id="divipola-2025",
        scheme="DIVIPOLA",
        label="DIVIPOLA 2025",
        valid_from=date(2025, 1, 1),
        valid_to=None,
        source_revision_id="geo-revision-1",
        boundary_object=None,
        status="current",
    )
    unit = GeographyUnit(
        geography_id="geo-co-11",
        scheme="DIVIPOLA",
        code="11",
        name="Bogotá, D.C.",
        level="department",
        parent_geography_id=None,
        valid_from=date(2025, 1, 1),
        valid_to=None,
        geography_version_id=version.geography_version_id,
    )
    return GeographyReferenceService([version], [unit])


def _dependencies(
    *,
    approved_views=P15_APPROVED_VIEWS,
    report_workspace: Path,
    report_evidence: Any = None,
    lake_reader_factory: Any = "configured",
) -> ServingDependencies:
    metric_registry = MetricRegistry([], [], {})
    return ServingDependencies(
        lake_reader_factory=ReaderFactory()
        if lake_reader_factory == "configured"
        else lake_reader_factory,
        approved_views=tuple(approved_views),
        approved_query_registry=production_approved_query_registry(),
        query_audit_sink=RecordingQueryAuditSink(),
        query_role_resolver=lambda _context: ("analyst",),
        geography_reference=_geography_reference(),
        geography_profiles=GeographyProfiles(),
        metric_registry=metric_registry,
        metric_input_resolver=lambda *_args: None,
        metric_query_executor=lambda *_args: None,
        search_reader=SearchReader(),
        report_object_store=ObjectStore(),
        report_evidence=(
            InMemoryEvidenceResolver([]) if report_evidence is None else report_evidence
        ),
        report_templates=default_report_registry(),
        report_workspace=report_workspace,
        agent=Agent(),
    )


def _settings(api_bundle, tmp_path: Path, monkeypatch) -> Any:
    monkeypatch.setenv("CPDI_BOOTSTRAP_API_TOKEN_FILE", str(tmp_path / "bootstrap-token"))
    monkeypatch.setenv("CPDI_MATERIALIZED_REGISTRY_PATH", str(REGISTRY))
    return api_bundle.settings


def _promoted_manifest(tmp_path: Path, release_id: str, metric_registry: MetricRegistry) -> Path:
    payloads = {
        "analytical_query": {
            "schema_version": "1.0",
            "kind": "approved_view_registry",
            "views": [item.model_dump(mode="json") for item in P15_APPROVED_VIEWS],
            "approved_view_registry_hash": P15_CURATED_APPROVED_VIEWS_HASH,
            "source_revision_ids": ["query-revision-1"],
        },
        "metric_execution": {
            "schema_version": "1.0",
            "kind": "metric_registry",
            "registry_hash": metric_registry.registry_hash().hex_digest,
            "approved_versions": ["metric-test-v1"],
            "curated_registry_hash": P15_CURATED_REGISTRY_HASH,
            "curated_table_contracts_hash": P15_CURATED_TABLE_CONTRACTS_HASH,
            "source_revision_ids": ["metric-revision-1"],
        },
        "document_search": {
            "schema_version": "1.0",
            "kind": "search_snapshot",
            "index_name": "documents",
            "index_version": "documents-test-v1",
            "manifest_hash": "b" * 64,
        },
        "geography_profiles": {
            "schema_version": "1.0",
            "kind": "geography_profile_provider",
            "provider_version": "divipola-test-v1",
            "source_revision_ids": ["geo-revision-1"],
        },
        "report_drafts": {
            "schema_version": "1.0",
            "kind": "report_policy",
            "policy_version": "report-policy-test-v1",
            "template_hashes": {"territorial-investment-brief:1": "c" * 64},
        },
        "agent": {
            "schema_version": "1.0",
            "kind": "agent_policy",
            "enabled": True,
        },
    }
    evidence_dir = tmp_path / "evidence"
    evidence_dir.mkdir()
    domains: dict[str, Any] = {}
    for domain, payload in payloads.items():
        path = evidence_dir / f"{domain}.json"
        path.write_text(json.dumps(payload, sort_keys=True), encoding="utf-8")
        domains[domain] = {
            "status": "promoted",
            "evidence": [
                {
                    "evidence_id": f"{domain}-evidence",
                    "kind": payload["kind"],
                    "path": str(path),
                    "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
                }
            ],
        }
    manifest = tmp_path / "activation.json"
    manifest.write_text(
        json.dumps(
            {"schema_version": "1.0", "release_id": release_id, "domains": domains},
            sort_keys=True,
        ),
        encoding="utf-8",
    )
    return manifest


def test_runtime_composes_real_producer_objects_only_when_promoted(
    api_bundle, tmp_path: Path, monkeypatch
) -> None:
    settings = _settings(api_bundle, tmp_path, monkeypatch)
    dependencies = _dependencies(report_workspace=tmp_path / "reports")
    manifest = _promoted_manifest(
        tmp_path, settings.common.release_id, dependencies.metric_registry
    )
    monkeypatch.setenv("CPDI_API_ACTIVATION_FILE", str(manifest))

    services = build_runtime_services(
        settings, api_bundle.logger, serving_dependencies=dependencies
    )
    context = ReadContext(
        trace_id="serving-composition-test",
        principal_id="principal-test",
        tenant_id="tenant-test",
        purpose_code="investment_analysis",
    )

    assert services.queries.__class__.__name__ == "_EvidenceCheckedService"
    assert services.metrics.__class__.__name__ == "_EvidenceCheckedService"
    assert services.geographies.__class__.__name__ == "_EvidenceCheckedService"
    assert services.documents.__class__.__name__ == "_EvidenceCheckedService"
    assert services.report_drafts.__class__.__name__ == "_EvidenceCheckedService"
    assert services.agents.__class__.__name__ == "_EvidenceCheckedService"
    assert services.entities.__class__.__name__ == "DisabledDomainService"

    response = services.queries.execute(
        AnalyticalQueryRequest.model_validate(
            {
                "sql": "SELECT domain FROM gold.curated_departmental_gdp_activity_observations",
                "parameters": {},
                "limits": {
                    "max_rows": 10,
                    "max_result_bytes": 10000,
                    "timeout_seconds": 5,
                    "max_threads": 1,
                    "memory_limit_mb": 128,
                },
            }
        ),
        context,
    )
    assert response.row_count == 1
    assert response.rows == [["test"]]


def test_missing_activation_keeps_supplied_services_typed_disabled(
    api_bundle, tmp_path: Path, monkeypatch
) -> None:
    settings = _settings(api_bundle, tmp_path, monkeypatch)
    monkeypatch.delenv("CPDI_API_ACTIVATION_FILE", raising=False)
    services = build_runtime_services(
        settings,
        api_bundle.logger,
        serving_dependencies=_dependencies(report_workspace=tmp_path / "reports"),
    )

    with pytest.raises(DependencyUnavailable) as raised:
        services.queries.execute(None, None)
    assert raised.value.to_error_detail().code == "APPROVED_VIEWS_NOT_PROMOTED"


def test_raw_or_hash_invalid_views_cannot_compose_query_even_with_promotion(
    api_bundle, tmp_path: Path, monkeypatch
) -> None:
    settings = _settings(api_bundle, tmp_path, monkeypatch)
    dependencies = _dependencies(
        report_workspace=tmp_path / "reports",
        approved_views=(
            P15_APPROVED_VIEWS[0].model_copy(update={"view_name": "bronze.untrusted_source"}),
        ),
    )
    manifest = _promoted_manifest(tmp_path, settings.common.release_id, MetricRegistry([], [], {}))
    monkeypatch.setenv("CPDI_API_ACTIVATION_FILE", str(manifest))
    services = build_runtime_services(
        settings, api_bundle.logger, serving_dependencies=dependencies
    )

    with pytest.raises(DependencyUnavailable) as raised:
        services.queries.execute(None, None)
    assert raised.value.to_error_detail().code == "APPROVED_VIEWS_NOT_PROMOTED"


def test_missing_producer_or_invalid_report_evidence_stays_fail_closed(
    api_bundle, tmp_path: Path, monkeypatch
) -> None:
    settings = _settings(api_bundle, tmp_path, monkeypatch)
    metric_registry = MetricRegistry([], [], {})
    manifest = _promoted_manifest(tmp_path, settings.common.release_id, metric_registry)
    monkeypatch.setenv("CPDI_API_ACTIVATION_FILE", str(manifest))
    services = build_runtime_services(
        settings,
        api_bundle.logger,
        serving_dependencies=_dependencies(
            report_workspace=tmp_path / "reports",
            lake_reader_factory=None,
            report_evidence=object(),
        ),
    )

    with pytest.raises(DependencyUnavailable) as query_error:
        services.queries.execute(None, None)
    assert query_error.value.to_error_detail().code == "APPROVED_VIEWS_NOT_PROMOTED"
    with pytest.raises(DependencyUnavailable) as report_error:
        services.report_drafts.prepare(None, None)
    assert report_error.value.to_error_detail().code == "REPORT_PIPELINE_NOT_PROMOTED"


def test_missing_one_approved_gold_snapshot_disables_analytical_query_domain(
    api_bundle, tmp_path: Path, monkeypatch
) -> None:
    settings = _settings(api_bundle, tmp_path, monkeypatch)
    dependencies = _dependencies(
        report_workspace=tmp_path / "reports",
        lake_reader_factory=MissingSnapshotReaderFactory(),
    )
    manifest = _promoted_manifest(
        tmp_path, settings.common.release_id, dependencies.metric_registry
    )
    monkeypatch.setenv("CPDI_API_ACTIVATION_FILE", str(manifest))
    services = build_runtime_services(
        settings, api_bundle.logger, serving_dependencies=dependencies
    )

    with pytest.raises(DependencyUnavailable) as raised:
        services.queries.execute(None, None)
    assert raised.value.to_error_detail().code == "APPROVED_VIEWS_NOT_PROMOTED"


def test_promoted_lake_domain_blocks_readiness_when_attachment_fails(
    api_bundle, tmp_path: Path, monkeypatch
) -> None:
    settings = _settings(api_bundle, tmp_path, monkeypatch)
    dependencies = _dependencies(
        report_workspace=tmp_path / "reports",
        lake_reader_factory=UnavailableReaderFactory(),
    )
    manifest = _promoted_manifest(
        tmp_path, settings.common.release_id, dependencies.metric_registry
    )
    monkeypatch.setenv("CPDI_API_ACTIVATION_FILE", str(manifest))

    services = build_runtime_services(
        settings, api_bundle.logger, serving_dependencies=dependencies
    )

    readiness = services.health.readiness()
    assert readiness.ready is False
    assert readiness.safe_codes == ["DUCKLAKE_READ_UNAVAILABLE"]
