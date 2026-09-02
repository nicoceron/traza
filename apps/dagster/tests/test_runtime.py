"""Offline execution proofs for the concrete P21 runtime composition."""

from __future__ import annotations

import hashlib
import json
from contextlib import contextmanager
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import polars as pl
import pyarrow as pa
import pytest

from cpdi_config import ApiSettings, CommonSettings, DagsterSettings, EdgeSettings, QuerySettings
from cpdi_contracts import (
    BatchLineage,
    CatalogSearchRequest,
    ContractViolation,
    CuratedBuildContext,
    CursorPageRequest,
    DependencyUnavailable,
    DiscoveredResource,
    DiscoveryBatch,
    EvidenceRef,
    FetchRequest,
    HashRef,
    HttpObservation,
    LakeCommitRequest,
    LakeSnapshotRef,
    MetricFilters,
    ParsedBatch,
    PlannedFetch,
    QualityEvaluationContext,
    QualityResult,
    QualityRunResult,
    ReadContext,
    RunContext,
    SnapshotPlan,
    SourceAsset,
    SourceInterpretation,
    SourcePureDependencies,
    SourceRevisionSummary,
    canonical_json_hash,
)
from cpdi_ingest import FetchedResponse, HostPolicyRegistry
from cpdi_lakehouse import schema_hash
from cpdi_metrics import (
    COMPANY_PROFILE_DATASET_ID,
    P15_APPROVED_VIEWS,
    SECOP_CONTRACT_DATASET_ID,
    SECOP_PROVIDER_BRIDGE_DATASET_ID,
    EntityResolutionObservation,
    build_company_counterparty_graph,
    curated_domain_registry,
    resolve_entity_match_candidates,
)
from cpdi_object_store import LocalFilesystemObjectStore
from cpdi_orchestration.runtime import (
    QUALITY_PROFILE_TABLE_CONTRACT,
    RuntimeConfigurationError,
    RuntimeOverrides,
    _declared_partition_values,
    _empty_contract_batch,
    _geography_reference_path,
    _geography_references,
    _host_policies,
    _ManagedSourceProvider,
    _partition_commit_groups,
    _partition_values_for_batches,
    _policy_lookup,
    _PortfolioPolicy,
    _producer_silver_normalizer_registry,
    _quality_table_frame,
    _runtime_contracts,
    _source_bindings,
    _SourceBinding,
    _SystemClock,
    _table_contracts,
    _UuidFactory,
    build_configured_resources,
    load_configured_resources,
)
from cpdi_quality import build_production_quality_registry
from cpdi_source_socrata import (
    SOCRATA_SILVER_TABLE_CONTRACTS,
    SOCRATA_SOURCE_DESCRIPTOR,
    SOCRATA_TABLE_CONTRACTS,
)
from cpdi_source_web import OFFICIAL_ENDPOINT_PROFILES, OFFICIAL_SOURCE_DESCRIPTORS

ROOT = Path(__file__).resolve().parents[3]
RELEASE_PORTFOLIO = (
    ROOT / "releases" / "native_stack_r1" / "data" / "priority-source-portfolio.json"
)


def _partition_test_batch(
    contract: Any, rows: list[dict[str, Any]], *, revision: str = "partition-revision"
) -> ParsedBatch:
    batch = pa.RecordBatch.from_pylist(rows)
    return ParsedBatch(
        contract=contract,
        batch=batch,
        lineage=BatchLineage(
            source_asset_id="partition-asset",
            source_revision_id=revision,
            source_file_key="partition-test/source.json",
            source_row_start=0,
            source_row_end=batch.num_rows,
            parser_id="pytest.partition",
            parser_version="1.0.0",
            pipeline_run_id="partition-pipeline",
        ),
    )


def test_replace_partition_values_are_derived_from_normalized_output() -> None:
    contract = next(
        item
        for item in SOCRATA_SILVER_TABLE_CONTRACTS
        if item.table_name == "supersociedades_company_financial_ratios"
    )
    parsed = _partition_test_batch(
        contract,
        [
            {"source_dataset_id": "pfdp-zks5", "statement_date": date(2024, 12, 31)},
            {"source_dataset_id": "pfdp-zks5", "statement_date": date(2024, 12, 31)},
        ],
    )

    assert _partition_values_for_batches(contract, (parsed,)) == {
        "source_dataset_id": "pfdp-zks5",
        "statement_date": "2024-12-31",
    }


@pytest.mark.parametrize(
    ("rows", "code", "field"),
    [
        (
            [
                {"source_dataset_id": "pfdp-zks5", "statement_date": date(2024, 12, 31)},
                {"source_dataset_id": "pfdp-zks5", "statement_date": date(2025, 12, 31)},
            ],
            "PARTITION_VALUE_AMBIGUOUS",
            "statement_date",
        ),
        (
            [{"source_dataset_id": "pfdp-zks5", "statement_date": None}],
            "PARTITION_VALUE_NULL",
            "statement_date",
        ),
    ],
)
def test_replace_partition_values_fail_closed_for_unsafe_cardinality(
    rows: list[dict[str, Any]], code: str, field: str
) -> None:
    contract = next(
        item
        for item in SOCRATA_SILVER_TABLE_CONTRACTS
        if item.table_name == "supersociedades_company_financial_ratios"
    )
    parsed = _partition_test_batch(contract, rows)

    with pytest.raises(ContractViolation) as caught:
        _partition_values_for_batches(contract, (parsed,))

    assert caught.value.to_error_detail().code == code
    assert caught.value.to_error_detail().field == field


def test_replace_partition_groups_preserve_every_composite_partition_and_row() -> None:
    contract = next(
        item
        for item in SOCRATA_SILVER_TABLE_CONTRACTS
        if item.table_name == "supersociedades_company_financial_ratios"
    )
    first = _partition_test_batch(
        contract,
        [
            {"source_dataset_id": "pfdp-zks5", "statement_date": date(2024, 12, 31)},
            {"source_dataset_id": "pfdp-zks5", "statement_date": date(2025, 12, 31)},
        ],
    )
    second = _partition_test_batch(
        contract,
        [{"source_dataset_id": "pfdp-zks5", "statement_date": date(2024, 12, 31)}],
    )

    groups = _partition_commit_groups(contract, (first, second))

    assert [group.values for group in groups] == [
        {"source_dataset_id": "pfdp-zks5", "statement_date": "2024-12-31"},
        {"source_dataset_id": "pfdp-zks5", "statement_date": "2025-12-31"},
    ]
    assert [sum(batch.batch.num_rows for batch in group.batches) for group in groups] == [2, 1]
    assert sum(batch.batch.num_rows for group in groups for batch in group.batches) == 3


def test_empty_partition_requires_exact_governed_values_and_keeps_target_schema() -> None:
    contract = next(
        item
        for item in SOCRATA_SILVER_TABLE_CONTRACTS
        if item.table_name == "supersociedades_company_financial_ratios"
    )
    values = _declared_partition_values(
        contract,
        {"source_dataset_id": "pfdp-zks5", "statement_date": "2024-12-31"},
    )
    empty = _empty_contract_batch(
        contract,
        asset_id="asset-empty",
        revision_id="revision-empty",
        source_file_key="raw/empty.json",
        pipeline_run_id="pipeline-empty",
    )

    assert values == {
        "source_dataset_id": "pfdp-zks5",
        "statement_date": "2024-12-31",
    }
    assert empty.batch.num_rows == 0
    assert empty.batch.schema.names == [column.name for column in contract.columns]
    with pytest.raises(ContractViolation) as caught:
        _declared_partition_values(contract, {"source_dataset_id": "pfdp-zks5"})
    assert caught.value.to_error_detail().code == "PARTITION_VALUES_MISMATCH"


def test_default_producer_registry_resolves_exact_silver_targets() -> None:
    registry = _producer_silver_normalizer_registry()
    source_contract = _table_contracts()["cpdi.socrata.row-envelope.v1"]
    runtime_contracts = _runtime_contracts()
    cases = (
        (
            "socrata-www-datos-gov-co",
            "asset-secops-demand",
            "www.datos.gov.co:p6dx-8zbt",
            "native_dataset",
            "cpdi.silver.secop_procurement_demand.v1",
            "silver.secop_procurement_demand",
        ),
        (
            "socrata-www-datos-gov-co",
            "asset-supersoc",
            "www.datos.gov.co:6hqw-m3dm",
            "native_dataset",
            "cpdi.silver.supersociedades_company_financial_ratios.v1",
            "silver.supersociedades_company_financial_ratios",
        ),
        (
            "dane-sipsa-rest",
            "asset-sipsa",
            "dane-sipsa-rest:fixture",
            "official_endpoint",
            "cpdi.silver.sipsa_price_availability_trends.v1",
            "silver.sipsa_price_availability_trends",
        ),
        (
            "dane-anda-nada",
            "asset-geih",
            "microdatos.dane.gov.co:study:DANE-DIMPE-GEIH-2026",
            "nada_study",
            "cpdi.nada.geih-labor-aggregate.v1",
            "silver.labor_geih_aggregates",
        ),
    )
    for source_id, asset_id, external_id, resource_kind, contract_id, table_name in cases:
        asset = SourceAsset(
            asset_id=asset_id,
            source_system_id=source_id,
            external_id=external_id,
            canonical_url="https://example.com/source",
            resource_kind=resource_kind,
            title="fixture",
            access_class="PUBLIC",
            materialization_tier=0,
            source_metadata={"profile_id": source_id},
        )
        normalizer = registry.resolve(
            source_system_id=source_id,
            source_asset_id=asset_id,
            source_contract=source_contract,
            target_contract=source_contract,
            source_asset=asset,
        )
        expected = _table_contracts()[contract_id]
        assert normalizer is not None
        assert normalizer.target_contract == expected
        assert normalizer.target_contract.table_name == table_name
        assert runtime_contracts[contract_id] == expected


def test_default_configured_resources_bind_producer_registry(tmp_path: Path) -> None:
    dagster, api, query = _settings(tmp_path)
    resources = build_configured_resources(
        dagster,
        api,
        None,
        query,
        local_object_store_root=tmp_path / "objects",
    )
    registry = resources.lake_commit._runner.normalizer_registry
    assert registry is not None
    assert len(registry.contracts) >= 4


def test_sipsa_raw_shaped_batch_receives_p14_and_p13_context() -> None:
    from cpdi_orchestration.runtime import _producer_silver_normalizer_registry

    source_id = "dane-sipsa-rest"
    asset_id = "asset-sipsa-fixture"
    revision_id = "revision-sipsa-fixture"
    asset = SourceAsset(
        asset_id=asset_id,
        source_system_id=source_id,
        external_id="dane-sipsa-rest:fixture",
        canonical_url="https://www.dane.gov.co/sipsa",
        resource_kind="official_endpoint",
        title="SIPSA fixture",
        access_class="PUBLIC",
        materialization_tier=0,
        source_metadata={"profile_id": source_id},
    )
    revision = SourceRevisionSummary(
        revision_id=revision_id,
        asset_id=asset_id,
        body_hash=HashRef(hex_digest="a" * 64),
        retrieved_at=datetime(2026, 8, 27, tzinfo=UTC),
        source_updated_at=None,
        status="raw",
    )
    evidence = EvidenceRef(
        evidence_id="evidence-sipsa-fixture",
        evidence_type="source_revision",
        object_id=revision_id,
        source_revision_id=revision_id,
        label="SIPSA source fixture",
        access_class="PUBLIC",
    )
    source_contract = _table_contracts()["cpdi.web.official.dane-sipsa-rest.v1"]
    registry = _producer_silver_normalizer_registry(
        _geography_references(_geography_reference_path())
    )
    normalizer = registry.resolve(
        source_system_id=source_id,
        source_asset_id=asset_id,
        source_contract=source_contract,
        target_contract=source_contract,
        source_asset=asset,
        source_revision=revision,
        evidence=(evidence,),
    )
    assert normalizer is not None
    parsed = ParsedBatch(
        contract=source_contract,
        batch=pa.RecordBatch.from_pylist(
            [{"codmun": "05", "precio": 100, "unit": "COP_per_kg", "period": "2026-01"}]
        ),
        lineage=BatchLineage(
            source_asset_id=asset_id,
            source_revision_id=revision_id,
            source_file_key="raw/sipsa/fixture.json",
            source_row_start=1,
            source_row_end=1,
            parser_id="p08.fixture",
            parser_version="1.0.0",
            pipeline_run_id="p21-sipsa-fixture",
        ),
    )
    output = normalizer.normalize(
        (parsed,),
        quality_result={
            "status": "pass",
            "source_revision_ids": [revision_id],
        },
        context=RunContext(
            trace_id="sipsa-fixture",
            pipeline_run_id="p21-sipsa-fixture",
            package_id="P21",
            idempotency_key="sipsa-fixture-0001",
            requested_by="pytest",
        ),
    )
    assert output[0].contract == normalizer.target_contract
    assert output[0].batch.column("geography_resolution_status")[0].as_py() == "resolved"
    assert output[0].batch.column("quality_status")[0].as_py() == "pass"

    normalized_frame = pl.from_arrow(pa.Table.from_batches([item.batch for item in output])).lazy()
    model = curated_domain_registry(
        lambda _context: {"silver.sipsa_price_availability_trends": normalized_frame}
    ).get("sipsa_price_availability_trends", "1.0.0")
    snapshot = LakeSnapshotRef(
        table_name="silver.sipsa_price_availability_trends",
        snapshot_id="sipsa-silver-snapshot",
        schema_hash=HashRef(hex_digest="b" * 64),
        row_count=1,
        committed_at=datetime(2026, 8, 27, tzinfo=UTC),
    )
    curated = tuple(
        model.build(
            CuratedBuildContext(
                model_id="sipsa_price_availability_trends",
                model_version="1.0.0",
                source_snapshots=[snapshot],
                source_revision_ids=[revision_id],
                target_contract=model.output_contract,
                pipeline_run_id="p21-sipsa-fixture",
            )
        )
    )
    assert curated and curated[0].contract == model.output_contract

    quality_snapshot = snapshot.model_copy(update={"table_name": model.output_contract.table_name})
    quality_reader = _FakeReleaseReader(quality_snapshot, curated[0].batch.to_pylist())
    quality_lake = SimpleNamespace(reader_factory=_FakeReleaseReaderFactory(quality_reader))
    quality_context = QualityEvaluationContext(
        target_id=asset_id,
        table_contract_id=model.output_contract.contract_id,
        source_revision_ids=[revision_id],
        lake_snapshot=quality_snapshot,
        pipeline_run_id="p21-sipsa-fixture",
    )
    quality_registry = build_production_quality_registry(
        lambda evaluation: _quality_table_frame(quality_lake, evaluation)
    )
    quality_result = quality_registry.get(
        "curated.sipsa_price_availability_trends.non_empty"
    ).evaluate(quality_context)
    assert quality_result.status == "pass"


def test_sipsa_normalizer_preserves_absent_p13_context_as_review_required() -> None:
    source_id = "dane-sipsa-rest"
    source_contract = _table_contracts()["cpdi.web.official.dane-sipsa-rest.v1"]
    asset = SourceAsset(
        asset_id="asset-sipsa-no-quality",
        source_system_id=source_id,
        external_id="dane-sipsa-rest:fixture",
        canonical_url="https://www.dane.gov.co/sipsa",
        resource_kind="official_endpoint",
        title="SIPSA fixture",
        access_class="PUBLIC",
        materialization_tier=0,
        source_metadata={"profile_id": source_id},
    )
    revision = SourceRevisionSummary(
        revision_id="revision-sipsa-no-quality",
        asset_id=str(asset.asset_id),
        body_hash=HashRef(hex_digest="a" * 64),
        retrieved_at=datetime(2026, 8, 27, tzinfo=UTC),
        source_updated_at=None,
        status="raw",
    )
    evidence = EvidenceRef(
        evidence_id="evidence-sipsa-no-quality",
        evidence_type="source_revision",
        object_id=str(revision.revision_id),
        source_revision_id=str(revision.revision_id),
        label="SIPSA source fixture",
        access_class="PUBLIC",
    )
    normalizer = _producer_silver_normalizer_registry(
        _geography_references(_geography_reference_path())
    ).resolve(
        source_system_id=source_id,
        source_asset_id=str(asset.asset_id),
        source_contract=source_contract,
        target_contract=source_contract,
        source_asset=asset,
        source_revision=revision,
        evidence=(evidence,),
    )
    parsed = ParsedBatch(
        contract=source_contract,
        batch=pa.RecordBatch.from_pylist(
            [{"codmun": "05", "precio": 100, "unit": "COP_per_kg", "period": "2026-01"}]
        ),
        lineage=BatchLineage(
            source_asset_id=str(asset.asset_id),
            source_revision_id=str(revision.revision_id),
            source_file_key="raw/sipsa/no-quality.json",
            source_row_start=1,
            source_row_end=1,
            parser_id="p08.fixture",
            parser_version="1.0.0",
            pipeline_run_id="p21-sipsa-no-quality",
        ),
    )
    output = normalizer.normalize(
        (parsed,),
        context=RunContext(
            trace_id="sipsa-no-quality",
            pipeline_run_id="p21-sipsa-no-quality",
            package_id="P21",
            idempotency_key="sipsa-no-quality-0001",
            requested_by="pytest",
        ),
    )
    assert output[0].batch.column("quality_status")[0].as_py() == "pending_review"


class RecordedHttp:
    def __init__(self, workspace: Path) -> None:
        self.workspace = workspace
        self.workspace.mkdir(parents=True, exist_ok=True)
        self.calls: list[FetchRequest] = []
        self.failure: Exception | None = None

    async def fetch(self, request: FetchRequest, context: RunContext) -> FetchedResponse:
        if self.failure is not None:
            raise self.failure
        self.calls.append(request)
        path = self.workspace / f"recorded-{len(self.calls)}.csv"
        path.write_bytes(
            b"socrata_domain,socrata_id,resource_kind,source_metadata_json,source_fingerprint\n"
            b"www.datos.gov.co,abcd-1234,native_dataset,{}," + b"a" * 64 + b"\n"
        )
        return FetchedResponse(
            request=request,
            observation=HttpObservation(
                request_url=request.url,
                final_url=request.url,
                status_code=200,
                retrieved_at=datetime(2026, 8, 27, tzinfo=UTC),
                duration_ms=1,
                selected_headers={"content-type": "text/csv"},
                redirect_chain=[],
                content_signature=None,
            ),
            local_spool_path=path,
            sha256=HashRef(hex_digest=hashlib.sha256(path.read_bytes()).hexdigest()),
            size_bytes=path.stat().st_size,
            detected_content_type="text/csv",
            classification="expected_data",
            warning_codes=[],
        )


class RecordedDiscoveryJsonHttp:
    def __init__(self, workspace: Path) -> None:
        self.workspace = workspace
        self.calls: list[FetchRequest] = []

    async def fetch(self, request: FetchRequest, context: RunContext) -> FetchedResponse:
        del context
        self.calls.append(request)
        self.workspace.mkdir(parents=True, exist_ok=True)
        path = self.workspace / "cenu-openapi.json"
        path.write_text(
            json.dumps(
                {
                    "openapi": "3.1.0",
                    "paths": {
                        "/api/v1/structural/modules-universes": {
                            "get": {"summary": "Module universes"}
                        }
                    },
                    "rows": [{"must_not": "enter_catalog_metadata"}],
                }
            ),
            encoding="utf-8",
        )
        return FetchedResponse(
            request=request,
            observation=HttpObservation(
                request_url=request.url,
                final_url=request.url,
                status_code=200,
                retrieved_at=datetime(2026, 8, 29, tzinfo=UTC),
                duration_ms=1,
                selected_headers={"content-type": "application/json"},
                redirect_chain=[],
                content_signature=None,
            ),
            local_spool_path=path,
            sha256=HashRef(hex_digest=hashlib.sha256(path.read_bytes()).hexdigest()),
            size_bytes=path.stat().st_size,
            detected_content_type="application/json",
            classification="expected_data",
            warning_codes=[],
        )


class RecordedPlanner:
    def plan_snapshot(self, asset, previous):
        del previous
        request = FetchRequest(
            source_system_id=asset.source_system_id,
            asset_id=asset.asset_id,
            url="https://www.datos.gov.co/resource/abcd-1234.csv",
            host_policy_id="recorded-policy",
            expected_content_types=["text/csv"],
            idempotency_key="recorded-fetch-0001",
        )
        return SnapshotPlan(
            asset_id=asset.asset_id,
            mode="full_snapshot",
            parts=[
                PlannedFetch(
                    part_id="recorded", role="data", request=request, parser_hint="delimited"
                )
            ],
            access_class=asset.access_class,
        )


class RecordedInterpreter:
    def interpret(self, manifest):
        return SourceInterpretation(
            asset_id=manifest.asset_id,
            revision_id=manifest.revision_id,
            parser_contract_ids=[SOCRATA_TABLE_CONTRACTS[0].contract_id],
        )


class EmptyRecordedDiscoverer:
    descriptor = SOCRATA_SOURCE_DESCRIPTOR

    async def discover(self, request):
        yield DiscoveryBatch(
            items=[],
            next_cursor=None,
            terminal=True,
            observations={"source_system_id": str(request.source_system_id)},
        )


def _settings(root: Path) -> tuple[DagsterSettings, ApiSettings, QuerySettings]:
    root.mkdir(parents=True, exist_ok=True)
    secret = root / "secret"
    secret.write_bytes(b"runtime-test-secret-0123456789012345")
    common = CommonSettings(
        environment="test",
        release_id="runtime-test-release",
        service_name="dagster",
        state_dir=root / "state",
        work_dir=root / "work",
        cache_dir=root / "cache",
    )
    api_common = common.model_copy(update={"service_name": "api"})
    dagster = DagsterSettings(
        common=common,
        dagster_home=root / "dagster-home",
        catalog_db_path=root / "catalog.sqlite",
        ducklake_catalog_path=root / "lake.sqlite",
        internal_callback_url="http://127.0.0.1:8000",
        internal_callback_secret_file=secret,
    )
    api = ApiSettings(
        common=api_common,
        edge=EdgeSettings(public_base_url="http://localhost:8000"),
        cors_allowed_origins=["http://localhost:3000"],
        catalog_db_path=root / "catalog.sqlite",
        app_db_path=root / "app.sqlite",
        internal_callback_secret_file=secret,
        app_token_pepper_file=secret,
    )
    query = QuerySettings(
        ducklake_catalog_path=root / "lake.sqlite",
        temporary_directory=root / "query-tmp",
    )
    return dagster, api, query


def test_first_discovery_bootstraps_released_source_descriptor(tmp_path: Path) -> None:
    dagster, api, query = _settings(tmp_path)
    binding = _SourceBinding(
        descriptor=SOCRATA_SOURCE_DESCRIPTOR,
        discoverer=EmptyRecordedDiscoverer(),
        planner=RecordedPlanner(),
        interpreter=RecordedInterpreter(),
    )
    resources = build_configured_resources(
        dagster,
        api,
        None,
        query,
        local_object_store_root=tmp_path / "objects",
        overrides=RuntimeOverrides(
            object_store=LocalFilesystemObjectStore(tmp_path / "objects"),
            source_bindings={str(SOCRATA_SOURCE_DESCRIPTOR.source_system_id): binding},
        ),
    )
    context = RunContext(
        trace_id="first-discovery",
        pipeline_run_id="first-discovery-pipeline",
        package_id="P21",
        idempotency_key="first-discovery-0001",
        requested_by="pytest",
    )

    result = resources.ingestion.discovery.run_stage(
        "catalog/source_scan",
        {
            "source_system_id": str(SOCRATA_SOURCE_DESCRIPTOR.source_system_id),
            "run_context": context,
        },
    )

    assert result.scan.status == "completed"
    with resources.catalog_state._runner.catalog.read(
        ReadContext(trace_id="first-discovery-check", purpose_code="test")
    ) as session:
        registered = session.source_systems.get(SOCRATA_SOURCE_DESCRIPTOR.source_system_id)
    assert registered == SOCRATA_SOURCE_DESCRIPTOR


def test_official_json_discovery_uses_managed_document_and_discards_rows(
    tmp_path: Path,
) -> None:
    dagster, api, query = _settings(tmp_path)
    recorded_http = RecordedDiscoveryJsonHttp(tmp_path / "recorded-json")
    resources = build_configured_resources(
        dagster,
        api,
        None,
        query,
        local_object_store_root=tmp_path / "objects",
        overrides=RuntimeOverrides(http=recorded_http),
    )
    context = RunContext(
        trace_id="official-json-discovery",
        pipeline_run_id="official-json-discovery-pipeline",
        package_id="P21",
        idempotency_key="official-json-discovery-0001",
        requested_by="pytest",
    )

    result = resources.ingestion.discovery.run_stage(
        "catalog/source_scan",
        {"source_system_id": "dane-cenu-public-rest", "run_context": context},
    )

    assert result.discovered_count == 1
    assert len(recorded_http.calls) == 1
    with resources.catalog_state._runner.catalog.read(
        ReadContext(trace_id="official-json-check", purpose_code="test")
    ) as session:
        page = session.assets.search(
            CatalogSearchRequest(
                query="",
                source_system_ids=["dane-cenu-public-rest"],
                limit=10,
            )
        )
        asset = session.assets.get(page.items[0].asset_id)
    assert "must_not" not in json.dumps(asset.source_metadata)
    assert str(asset.canonical_url).endswith("/api/v1/structural/modules-universes")


def test_silver_rejects_missing_source_normalizer(tmp_path: Path) -> None:
    dagster, api, query = _settings(tmp_path)
    recorded_http = RecordedHttp(dagster.common.work_dir / "recorded")
    binding = _SourceBinding(
        descriptor=SOCRATA_SOURCE_DESCRIPTOR,
        discoverer=type("Discoverer", (), {"descriptor": SOCRATA_SOURCE_DESCRIPTOR})(),
        planner=RecordedPlanner(),
        interpreter=RecordedInterpreter(),
    )
    resources = build_configured_resources(
        dagster,
        api,
        None,
        query,
        local_object_store_root=tmp_path / "objects",
        overrides=RuntimeOverrides(
            object_store=LocalFilesystemObjectStore(tmp_path / "objects"),
            http=recorded_http,
            source_bindings={str(SOCRATA_SOURCE_DESCRIPTOR.source_system_id): binding},
        ),
    )
    context = RunContext(
        trace_id="runtime-test",
        pipeline_run_id="runtime-pipeline",
        package_id="P21",
        idempotency_key="runtime-test-0001",
        requested_by="pytest",
    )
    with resources.catalog_state._runner.catalog.write(context) as session:
        session.source_systems.upsert_descriptor(SOCRATA_SOURCE_DESCRIPTOR)
        scan = session.scans.begin_scan(
            SOCRATA_SOURCE_DESCRIPTOR.source_system_id,
            SOCRATA_SOURCE_DESCRIPTOR.connector_version,
            datetime(2026, 8, 27, tzinfo=UTC),
        )
        asset = session.assets.upsert_discovered(
            DiscoveredResource(
                source_system_id=SOCRATA_SOURCE_DESCRIPTOR.source_system_id,
                external_id="www.datos.gov.co:abcd-1234",
                canonical_url="https://www.datos.gov.co/d/abcd-1234",
                resource_kind="native_dataset",
                title="Recorded dataset",
                parent_external_id=None,
                relation_type=None,
                source_metadata={"resource": {"id": "abcd-1234"}},
                access_hint="PUBLIC",
                fingerprint=HashRef(hex_digest="b" * 64),
            ),
            scan.scan_run_id,
        )
    payload = {
        "source_system_id": str(asset.source_system_id),
        "asset_id": str(asset.asset_id),
        "run_context": context,
        "table_contract_id": str(SOCRATA_TABLE_CONTRACTS[0].contract_id),
        "request": {"execution_intent": "analysis"},
    }
    raw = resources.ingestion.snapshots.run_stage("raw/source_revisions", payload)
    resources.catalog_state._runner.clock = SimpleNamespace(
        now_utc=lambda: raw.revision.retrieved_at + timedelta(seconds=1)
    )
    cache_context = context.model_copy(
        update={
            "pipeline_run_id": "runtime-cache-pipeline",
            "idempotency_key": "runtime-cache-0001",
        }
    )
    cached = resources.ingestion.snapshots.run_stage(
        "raw/source_revisions", {**payload, "run_context": cache_context}
    )
    assert cached.revision.revision_id == raw.revision.revision_id
    assert cached.warnings == ["MATERIALIZATION_CACHE_HIT"]
    assert len(recorded_http.calls) == 1

    resources.catalog_state._runner.clock = SimpleNamespace(
        now_utc=lambda: raw.revision.retrieved_at + timedelta(days=2)
    )
    recorded_http.failure = DependencyUnavailable(
        "The recorded source is unavailable.", code="FETCH_RETRIES_EXHAUSTED"
    )
    stale_context = context.model_copy(
        update={
            "pipeline_run_id": "runtime-stale-pipeline",
            "idempotency_key": "runtime-stale-0001",
        }
    )
    stale = resources.ingestion.snapshots.run_stage(
        "raw/source_revisions",
        {
            **payload,
            "run_context": stale_context,
            "request": {"execution_intent": "force_refresh"},
        },
    )
    assert stale.revision.revision_id == raw.revision.revision_id
    assert stale.warnings == ["MATERIALIZATION_STALE_FALLBACK_FETCH_RETRIES_EXHAUSTED"]
    with resources.catalog_state._runner.catalog.read(
        ReadContext(trace_id="materialization-events", purpose_code="test")
    ) as session:
        current = session.revisions.get_current(asset.asset_id)
        event_types = {
            event.event_type
            for event in session.events.list_for_object(
                "asset", str(asset.asset_id), CursorPageRequest(limit=100)
            ).items
        }
    assert current is not None and current.revision_id == raw.revision.revision_id
    assert {
        "materialization_cache_hit",
        "materialization_stale_fallback",
    }.issubset(event_types)

    payload["revision_id"] = str(raw.revision.revision_id)
    bronze = resources.parsers.run_stage("lake/bronze_tables", payload)
    assert raw.status == "created"
    assert bronze["commit"].target_table == "bronze.socrata_asset_inventory"
    with pytest.raises(ContractViolation) as error:
        resources.lake_commit.run_stage("lake/silver_tables", payload)
    assert error.value.to_error_detail().code == "SOURCE_NORMALIZER_UNAVAILABLE"
    assert recorded_http.calls


def test_injected_source_normalizer_writes_transformed_silver(tmp_path: Path) -> None:
    dagster, api, query = _settings(tmp_path)
    recorded_http = RecordedHttp(dagster.common.work_dir / "recorded")
    binding = _SourceBinding(
        descriptor=SOCRATA_SOURCE_DESCRIPTOR,
        discoverer=type("Discoverer", (), {"descriptor": SOCRATA_SOURCE_DESCRIPTOR})(),
        planner=RecordedPlanner(),
        interpreter=RecordedInterpreter(),
    )

    def normalize(batches, **kwargs):
        target_contract = kwargs["target_contract"]
        for item in batches:
            batch = pa.RecordBatch.from_arrays(
                [*item.batch.columns, pa.array(["normalized"] * item.batch.num_rows)],
                names=[*item.batch.schema.names, "normalization_status"],
            )
            yield ParsedBatch(contract=target_contract, batch=batch, lineage=item.lineage)

    resources = build_configured_resources(
        dagster,
        api,
        None,
        query,
        local_object_store_root=tmp_path / "objects",
        overrides=RuntimeOverrides(
            object_store=LocalFilesystemObjectStore(tmp_path / "objects"),
            http=recorded_http,
            source_bindings={str(SOCRATA_SOURCE_DESCRIPTOR.source_system_id): binding},
            normalizer_registry={str(SOCRATA_SOURCE_DESCRIPTOR.source_system_id): normalize},
        ),
    )
    context = RunContext(
        trace_id="runtime-normalizer-test",
        pipeline_run_id="runtime-normalizer-pipeline",
        package_id="P21",
        idempotency_key="runtime-normalizer-0001",
        requested_by="pytest",
    )
    with resources.catalog_state._runner.catalog.write(context) as session:
        session.source_systems.upsert_descriptor(SOCRATA_SOURCE_DESCRIPTOR)
        scan = session.scans.begin_scan(
            SOCRATA_SOURCE_DESCRIPTOR.source_system_id,
            SOCRATA_SOURCE_DESCRIPTOR.connector_version,
            datetime(2026, 8, 27, tzinfo=UTC),
        )
        asset = session.assets.upsert_discovered(
            DiscoveredResource(
                source_system_id=SOCRATA_SOURCE_DESCRIPTOR.source_system_id,
                external_id="www.datos.gov.co:abcd-1234",
                canonical_url="https://www.datos.gov.co/d/abcd-1234",
                resource_kind="native_dataset",
                title="Recorded dataset",
                parent_external_id=None,
                relation_type=None,
                source_metadata={"resource": {"id": "abcd-1234"}},
                access_hint="PUBLIC",
                fingerprint=HashRef(hex_digest="b" * 64),
            ),
            scan.scan_run_id,
        )
    payload = {
        "source_system_id": str(asset.source_system_id),
        "asset_id": str(asset.asset_id),
        "run_context": context,
        "table_contract_id": str(SOCRATA_TABLE_CONTRACTS[0].contract_id),
        "request": {"execution_intent": "analysis"},
    }
    raw = resources.ingestion.snapshots.run_stage("raw/source_revisions", payload)
    payload["revision_id"] = str(raw.revision.revision_id)
    resources.parsers.run_stage("lake/bronze_tables", payload)
    silver = resources.lake_commit.run_stage("lake/silver_tables", payload)
    assert silver["commit"].target_table == "silver.socrata_asset_inventory"


def test_missing_runtime_configuration_fails_closed(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("CPDI_ENVIRONMENT", raising=False)
    with pytest.raises(RuntimeConfigurationError) as error:
        load_configured_resources()
    assert error.value.to_error_detail().code == "RUNTIME_CONFIGURATION_REQUIRED"
    assert "secret" not in error.value.to_error_detail().safe_message.casefold()


def test_explicit_missing_release_portfolio_fails_closed(tmp_path: Path) -> None:
    with pytest.raises(RuntimeConfigurationError) as error:
        _PortfolioPolicy(tmp_path / "missing-portfolio.json")
    assert error.value.to_error_detail().code == "SOURCE_PORTFOLIO_UNAVAILABLE"


def test_canonical_socrata_registry_enriches_secop_and_supersoc() -> None:
    portfolio = _PortfolioPolicy(RELEASE_PORTFOLIO)
    assert portfolio.loaded_policy_count == 11
    for dataset_id in ("p6dx-8zbt", "6hqw-m3dm"):
        asset = SourceAsset(
            asset_id=f"ast_{hashlib.sha256(dataset_id.encode()).hexdigest()[:32]}",
            source_system_id="socrata-www-datos-gov-co",
            external_id=f"www.datos.gov.co:{dataset_id}",
            canonical_url=f"https://www.datos.gov.co/d/{dataset_id}",
            resource_kind="native_dataset",
            title="fixture",
            access_class="PUBLIC",
            materialization_tier=0,
            source_metadata={},
        )
        enriched = portfolio.enrich(asset)
        policy = enriched.source_metadata.get("extraction_policy")
        assert isinstance(policy, dict)
        assert policy["columns"]
        assert policy["disable_full_export"] is True
        execution = portfolio.execution_policy(asset)
        assert execution is not None
        assert execution.strategy == "scheduled_materialization"
        assert execution.portfolio_id in {"secop-core", "supersoc-financial-statements"}

    generic = SourceAsset(
        asset_id="ast_00000000000000000000000000000000",
        source_system_id="socrata-www-datos-gov-co",
        external_id="www.datos.gov.co:abcd-1234",
        canonical_url="https://www.datos.gov.co/d/abcd-1234",
        resource_kind="native_dataset",
        title="generic fixture",
        access_class="PUBLIC",
        materialization_tier=0,
        source_metadata={},
    )
    generic_execution = portfolio.execution_policy(generic)
    assert generic_execution is not None
    assert generic_execution.portfolio_id == "datos-gov-co-catalog"
    assert generic_execution.strategy == "cache_on_demand"


def test_released_portfolio_execution_policy_is_required_and_valid(tmp_path: Path) -> None:
    path = tmp_path / "portfolio.json"
    path.write_text(
        json.dumps(
            {
                "source_portfolio": [
                    {
                        "portfolio_id": "broken",
                        "source_system_id": "fixture",
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    with pytest.raises(RuntimeConfigurationError) as error:
        _PortfolioPolicy(path)
    assert error.value.to_error_detail().code == "SOURCE_EXECUTION_POLICY_INVALID"


def test_referenced_socrata_registry_missing_or_invalid_fails_closed(tmp_path: Path) -> None:
    portfolio_document = {
        "source_portfolio": [
            {
                "source_system_id": "socrata-www-datos-gov-co",
                "dataset_ids": ["p6dx-8zbt"],
                "extraction_policy_registry": "registry.json",
            }
        ]
    }
    portfolio_path = tmp_path / "portfolio.json"
    portfolio_path.write_text(json.dumps(portfolio_document), encoding="utf-8")
    with pytest.raises(RuntimeConfigurationError) as missing:
        _PortfolioPolicy(portfolio_path)
    assert missing.value.to_error_detail().code == "SOCRATA_POLICY_REGISTRY_UNAVAILABLE"

    registry_path = tmp_path / "registry.json"
    registry_path.write_text("{not-json", encoding="utf-8")
    with pytest.raises(RuntimeConfigurationError) as invalid:
        _PortfolioPolicy(portfolio_path)
    assert invalid.value.to_error_detail().code == "SOCRATA_POLICY_REGISTRY_INVALID"


def test_only_complete_count_receipts_enter_quality_composition(tmp_path: Path) -> None:
    portfolio_path = tmp_path / "portfolio.json"
    registry_path = tmp_path / "registry.json"
    portfolio_path.write_text(
        json.dumps(
            {
                "source_portfolio": [
                    {
                        "source_system_id": "socrata-www-datos-gov-co",
                        "dataset_ids": ["p6dx-8zbt"],
                        "extraction_policy_registry": "registry.json",
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    registry_path.write_text(
        json.dumps(
            {
                "source_system_id": "socrata-www-datos-gov-co",
                "datasets": {
                    "p6dx-8zbt": {
                        "policy": {},
                        "count_receipt": {
                            "receipt_id": "receipt-1",
                            "expected_count": 3,
                            "evidence_id": "evidence-1",
                            "evidence_type": "source_revision",
                            "object_id": "p6dx-8zbt",
                            "source_revision_id": "revision-1",
                            "label": "bounded-count",
                            "access_class": "PUBLIC",
                        },
                    }
                },
            }
        ),
        encoding="utf-8",
    )
    portfolio = _PortfolioPolicy(portfolio_path)
    assert portfolio.verified_count_receipts == {
        "p6dx-8zbt": {
            "receipt_id": "receipt-1",
            "expected_count": 3,
            "evidence_id": "evidence-1",
            "evidence_type": "source_revision",
            "object_id": "p6dx-8zbt",
            "source_revision_id": "revision-1",
            "label": "bounded-count",
            "access_class": "PUBLIC",
        }
    }


def test_all_exported_official_profiles_plan_registered_policies() -> None:
    policies = _host_policies()
    registry = HostPolicyRegistry(policies)
    dependencies = SourcePureDependencies(
        clock=_SystemClock(), id_factory=_UuidFactory(), canonicalize_url=lambda value: value
    )
    provider = _ManagedSourceProvider(object(), _policy_lookup(policies))
    bindings = _source_bindings(
        dependencies,
        provider,
        _PortfolioPolicy(None),
        frozenset(policy.host_policy_id for policy in policies),
    )
    assert [item.profile_id for item in OFFICIAL_ENDPOINT_PROFILES] == [
        str(item.source_system_id) for item in OFFICIAL_SOURCE_DESCRIPTORS
    ]
    assert {str(item.source_system_id) for item in OFFICIAL_SOURCE_DESCRIPTORS}.issubset(bindings)

    post_sources = {"dane-cenu-public-rest", "dane-sipsa-rest"}
    for profile, descriptor in zip(
        OFFICIAL_ENDPOINT_PROFILES, OFFICIAL_SOURCE_DESCRIPTORS, strict=True
    ):
        values = {
            parameter: "fixture-value"
            for template in profile.query_templates
            for parameter in template.parameters
        }
        normalized = {
            "requestable": True,
            # The shared P12 fixture currently exposes CENU's JSON-template
            # validator as a SIPSA validator; exercise its bounded GET plan
            # here while the P12 profile correction remains producer-owned.
            "method": "POST" if profile.source_system_id == "dane-sipsa-rest" else "GET",
            "query_values": values,
        }
        if profile.source_system_id == "dane-sipsa-rest":
            normalized["query_values"] = {
                "depcod": "05",
                "codmun": "001",
                "codart": "0001",
                "archivoCsv": "0010001",
                "fechaIni": "20260101",
                "fechaFin": "20260102",
                "tipoReporte": "day",
            }
        asset = SourceAsset(
            asset_id=f"ast_{hashlib.sha256(profile.profile_id.encode()).hexdigest()[:32]}",
            source_system_id=descriptor.source_system_id,
            external_id=profile.profile_id,
            canonical_url=profile.discovery_url,
            resource_kind=profile.resource_kind,
            title=profile.display_name,
            access_class=profile.default_access_class,
            materialization_tier=0,
            source_metadata={"normalized": normalized},
        )
        plan = bindings[str(descriptor.source_system_id)].planner.plan_snapshot(asset, None)
        for part in plan.parts:
            request = part.request
            policy = registry.by_id(request.host_policy_id)
            host_policy = registry.get_for_url(request.url)
            assert request.host_policy_id == profile.host_policy_id
            assert policy.host_policy_id == request.host_policy_id
            assert str(request.url).split("/", 3)[2] in host_policy.allowed_hosts
            assert request.method in host_policy.allowed_methods
            if request.method == "POST":
                assert request.method in host_policy.retryable_methods
                assert profile.source_system_id in post_sources


def test_production_registries_cover_curated_domains_and_preserve_missing_counts(
    tmp_path: Path,
) -> None:
    dagster, api, query = _settings(tmp_path)
    resources = build_configured_resources(
        dagster,
        api,
        None,
        query,
        local_object_store_root=tmp_path / "objects",
        overrides=RuntimeOverrides(
            object_store=LocalFilesystemObjectStore(tmp_path / "objects"),
        ),
    )
    quality_registry = resources.quality.registry
    for domain in (
        "departmental_gdp_activity",
        "labor_geih_aggregates",
        "sipsa_price_availability_trends",
        "cenu_business_density",
        "population_projections",
        "secop_procurement_demand",
        "supersociedades_company_financial_ratios",
        "banrep_macro_series",
        "dian_trade",
    ):
        assert quality_registry.for_table(f"cpdi.curated.{domain}.v1")
    count_rule = quality_registry.get(
        "ingestion.socrata-www-datos-gov-co.p6dx-8zbt.count_reconciliation"
    )
    assert count_rule.spec.parameters["count_receipt"] is None
    page = resources.metrics._registry.list(
        MetricFilters(),
        CursorPageRequest(limit=100),
    )
    assert len(page.items) == 9
    assert all(
        resources.metrics._registry.get_policy(item.current_version_id).availability_status
        == "source_pending"
        for item in page.items
    )


def test_quality_results_are_persisted_and_materialize_the_p15_quality_profile(
    tmp_path: Path,
) -> None:
    class FakeQuality:
        def __init__(self) -> None:
            self.registry = SimpleNamespace(
                get=lambda _rule_id, _version=None: SimpleNamespace(
                    spec=SimpleNamespace(mode="warn")
                )
            )

        def run(self, request: Any, _context: RunContext) -> QualityRunResult:
            result = QualityResult(
                quality_result_id="quality-profile-fixture",
                rule_id="fixture.warning",
                rule_version=1,
                target_id=request.target_id,
                source_revision_ids=request.source_revision_ids,
                status="fail",
                severity="high",
                affected_rows=1,
                observed={"failed_rows": 1},
                expected={"failed_rows": 0},
                sample_evidence=[],
                pipeline_run_id="quality-profile-pipeline",
            )
            return QualityRunResult(
                target_id=request.target_id,
                results=[result],
                passed=0,
                failed=1,
                errors=0,
                completed_at=datetime(2026, 8, 27, tzinfo=UTC),
            )

    dagster, api, query = _settings(tmp_path)
    resources = build_configured_resources(
        dagster,
        api,
        None,
        query,
        local_object_store_root=tmp_path / "objects",
        overrides=RuntimeOverrides(
            object_store=LocalFilesystemObjectStore(tmp_path / "objects"),
            quality=FakeQuality(),
        ),
    )
    context = RunContext(
        trace_id="quality-profile-test",
        pipeline_run_id="quality-profile-pipeline",
        package_id="P21",
        idempotency_key="quality-profile-run-1",
        requested_by="pytest",
    )
    run = resources.quality.run_stage(
        "quality/results",
        {
            "run_context": context,
            "asset_id": "asset-quality-profile",
            "revision_id": "revision-quality-profile",
            "table_contract_id": "cpdi.curated.sipsa_price_availability_trends.v1",
        },
    )
    assert run.failed == 1

    with resources.catalog_state.read(
        ReadContext(trace_id="quality-profile-read", purpose_code="quality")
    ) as session:
        stored = session.quality.list_for_target(
            "asset-quality-profile", CursorPageRequest(limit=10)
        ).items
    assert [item.quality_result_id for item in stored] == ["quality-profile-fixture"]

    with resources.lake_reader_factory.open(
        ReadContext(trace_id="quality-profile-lake-read", purpose_code="query"), purpose="query"
    ) as reader:
        rows = reader.execute_arrow_bounded(
            "SELECT target_id, status, severity, source_revision_ids FROM gold.quality_profiles",
            timeout_seconds=15,
        ).to_pylist()
    assert rows == [
        {
            "target_id": "asset-quality-profile",
            "status": "warning",
            "severity": "high",
            "source_revision_ids": ["revision-quality-profile"],
        }
    ]


def test_entity_graph_stage_materializes_exact_identity_with_complete_lineage(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    dagster, api, query = _settings(tmp_path)
    resources = build_configured_resources(
        dagster,
        api,
        None,
        query,
        local_object_store_root=tmp_path / "objects",
    )
    runner = resources.metrics._runner
    context = RunContext(
        trace_id="entity-graph-runtime",
        pipeline_run_id="entity-graph-runtime-pipeline",
        package_id="P21",
        idempotency_key="entity-graph-runtime-0001",
        requested_by="pytest",
    )

    def commit_source(contract_id: str, revision_id: str, rows: list[dict[str, Any]]) -> None:
        contract = runner.lake_contracts[contract_id]
        batch = pa.Table.from_pylist(rows).to_batches()[0]
        parsed = ParsedBatch(
            contract=contract,
            batch=batch,
            lineage=BatchLineage(
                source_asset_id=str(rows[0]["source_asset_id"]),
                source_revision_id=revision_id,
                source_file_key=f"silver-test/{contract.table_name}/{revision_id}",
                source_row_start=0,
                source_row_end=batch.num_rows,
                parser_id="pytest.entity-graph",
                parser_version="1.0.0",
                pipeline_run_id=context.pipeline_run_id,
            ),
        )
        runner.lake_commit.commit(
            LakeCommitRequest(
                idempotency_key=f"entity-source:{contract_id}:{revision_id}",
                table_contract_id=contract.contract_id,
                table_contract_version=contract.contract_version,
                target_table=contract.table_name,
                write_mode=contract.write_mode,
                source_revision_ids=[revision_id],
                partition_values={},
                expected_schema_hash=schema_hash(batch.schema),
                pipeline_run_id=context.pipeline_run_id,
            ),
            [parsed],
            context,
        )

    commit_source(
        "cpdi.silver.supersociedades_company_profiles.v1",
        "revision-company",
        [
            {
                "source_dataset_id": "6cat-2gcs",
                "source_row_id": "company-row-1",
                "company_id": "900111222",
                "company_name": "Empresa Exacta SAS",
                "department": "ANTIOQUIA",
                "city": "MEDELLIN",
                "ciiu": "6201",
                "macrosector": "SERVICIOS",
                "financial_year": 2024,
                "operating_revenue": 1000.0,
                "profit_loss": 100.0,
                "total_assets": 1200.0,
                "total_liabilities": 500.0,
                "total_equity": 700.0,
                "source_asset_id": "asset-company",
                "source_revision_id": "revision-company",
                "evidence_id": "evidence-company",
                "quality_state": "pass",
            }
        ],
    )
    commit_source(
        "cpdi.silver.secop_procurement_demand.v1",
        "revision-secop",
        [
            {
                "source_dataset_id": "p6dx-8zbt",
                "source_row_id": "secop-row-1",
                "organization_id": "900111222",
                "organization_name": "EMPRESA EXACTA S.A.S.",
                "counterparty_id": "900333444",
                "counterparty_name": "Contraparte Exacta SAS",
                "event_date": date(2026, 4, 2),
                "source_asset_id": "asset-secop",
                "source_revision_id": "revision-secop",
                "evidence_id": "evidence-secop",
                "quality_state": "warning",
            }
        ],
    )

    class RevisionCatalog:
        @contextmanager
        def read(self, _context: ReadContext):
            revisions = SimpleNamespace(
                get_revision=lambda revision_id: SimpleNamespace(
                    retrieved_at={
                        "revision-company": datetime(2026, 8, 26, tzinfo=UTC),
                        "revision-secop": datetime(2026, 8, 27, tzinfo=UTC),
                    }[str(revision_id)]
                )
            )
            yield SimpleNamespace(revisions=revisions)

    runner.catalog = RevisionCatalog()
    key_file = tmp_path / "entity-identifier-key"
    key_file.write_bytes(b"runtime-entity-key-0123456789")
    key_file.chmod(0o600)
    monkeypatch.setenv("ENTITY_IDENTIFIER_KEY_FILE", str(key_file))
    result = resources.metrics.run_stage(
        "metrics/materializations",
        {"model_id": "entity_graph", "run_context": context},
    )
    assert result["entity_count"] == 2
    assert result["relationship_count"] == 1
    assert result["entity_match_candidate_count"] == 1
    assert result["entity_match_comparison_count"] == 1
    assert result["probabilistic_candidates_auto_usable"] is False
    assert result["entity_match_model"]["calibration_status"] == "bootstrap_unvalidated"
    assert result["literal_identifiers_retained"] is False
    assert result["name_only_joins"] is False
    assert set(result["entity_commit"].source_revision_ids) == {
        "revision-company",
        "revision-secop",
    }
    assert result["relationship_commit"].source_revision_ids == ["revision-secop"]
    assert set(result["entity_match_candidate_commit"].source_revision_ids) == {
        "revision-company",
        "revision-secop",
    }

    with resources.lake_reader_factory.open(
        ReadContext(trace_id="entity-graph-read", purpose_code="query"), purpose="query"
    ) as reader:
        entities = reader.execute_arrow_bounded(
            "SELECT entity_id, identifier_summaries, source_revision_ids "
            "FROM gold.entity_current ORDER BY entity_id",
            timeout_seconds=15,
        ).to_pylist()
        relationships = reader.execute_arrow_bounded(
            "SELECT relationship_type, source_revision_ids FROM gold.entity_relationship",
            timeout_seconds=15,
        ).to_pylist()
        candidates = reader.execute_arrow_bounded(
            "SELECT identifier_signal, review_status, promotion_status, auto_usable, "
            "calibration_status, source_revision_ids FROM gold.entity_match_candidates",
            timeout_seconds=15,
        ).to_pylist()
    assert len(entities) == 2
    assert relationships == [
        {
            "relationship_type": "SOURCE_PROCUREMENT_COUNTERPARTY",
            "source_revision_ids": ["revision-secop"],
        }
    ]
    assert candidates == [
        {
            "identifier_signal": "exact_agreement",
            "review_status": "review_required",
            "promotion_status": "not_promoted",
            "auto_usable": False,
            "calibration_status": "bootstrap_unvalidated",
            "source_revision_ids": ["revision-company", "revision-secop"],
        }
    ]
    serialized = json.dumps([entities, candidates], sort_keys=True)
    assert "900111222" not in serialized
    assert "900333444" not in serialized

    empty_candidates = resolve_entity_match_candidates(
        [
            EntityResolutionObservation(
                source_system_id="empty-snapshot-test",
                source_asset_id="asset-company",
                source_revision_id="revision-company",
                source_record_id="only-observation",
                evidence_id="evidence-company",
                legal_name="Empresa Solitaria SAS",
                identifier_scheme="NIT_CO",
                identifier_value="901999999",
            )
        ],
        token_key=b"runtime-entity-key-0123456789",
    )
    monkeypatch.setattr(
        "cpdi_orchestration.runtime.resolve_public_entity_candidates",
        lambda *_args, **_kwargs: empty_candidates,
    )
    empty_context = context.model_copy(
        update={
            "trace_id": "entity-graph-runtime-empty",
            "pipeline_run_id": "entity-graph-runtime-empty-pipeline",
            "idempotency_key": "entity-graph-runtime-0002",
        }
    )
    empty_result = resources.metrics.run_stage(
        "metrics/materializations",
        {"model_id": "entity_graph", "run_context": empty_context},
    )
    assert empty_result["entity_match_candidate_count"] == 0
    assert empty_result["entity_match_candidate_commit"].rows_written == 0
    assert set(empty_result["entity_match_candidate_commit"].source_revision_ids) == {
        "revision-company",
        "revision-secop",
    }
    with resources.lake_reader_factory.open(
        ReadContext(trace_id="entity-graph-empty-read", purpose_code="query"),
        purpose="query",
    ) as reader:
        assert reader.execute_arrow_bounded(
            "SELECT count(*) AS row_count FROM gold.entity_match_candidates",
            timeout_seconds=15,
        ).to_pylist() == [{"row_count": 0}]


@pytest.mark.parametrize("profile_observed", [True, False])
def test_company_360_materializes_all_request_scoped_gold_tables_atomically(
    tmp_path: Path,
    profile_observed: bool,
) -> None:
    dagster, api, query = _settings(tmp_path)
    resources = build_configured_resources(
        dagster,
        api,
        None,
        query,
        local_object_store_root=tmp_path / "objects",
    )
    runner = resources.metrics._runner
    context = RunContext(
        trace_id="company-360-runtime",
        pipeline_run_id="company-360-runtime-pipeline",
        package_id="P21",
        idempotency_key="company-360-runtime-0001",
        requested_by="pytest",
    )
    observed_by_revision = {
        "revision-profile": datetime(2026, 8, 27, tzinfo=UTC),
        "revision-provider": datetime(2026, 8, 28, tzinfo=UTC),
        "revision-contract": datetime(2026, 8, 29, tzinfo=UTC),
    }
    profile = {
        "source_dataset_id": COMPANY_PROFILE_DATASET_ID,
        "source_row_id": "profile-1",
        "company_id": "900111222",
        "company_name": "Acme Colombia SAS",
        "department": "ANTIOQUIA",
        "city": "MEDELLIN",
        "ciiu": "6201",
        "macrosector": "SERVICIOS",
        "financial_year": 2024,
        "operating_revenue": 1000.0,
        "profit_loss": 100.0,
        "total_assets": 2000.0,
        "total_liabilities": 800.0,
        "total_equity": 1200.0,
        "source_asset_id": "asset-profile",
        "source_revision_id": "revision-profile",
        "evidence_id": "evidence-profile",
        "quality_state": "pass",
        "coverage_state": "bounded_observed_year_partitions",
    }
    provider = {
        "source_dataset_id": SECOP_PROVIDER_BRIDGE_DATASET_ID,
        "source_row_id": "provider-1",
        "organization_id": "900.111.222",
        "organization_name": "Acme Colombia SAS",
        "counterparty_id": "PROV-77",
        "counterparty_name": "Acme Colombia SAS",
        "event_date": date(2023, 6, 1),
        "source_asset_id": "asset-provider",
        "source_revision_id": "revision-provider",
        "evidence_id": "evidence-provider",
        "quality_state": "pass",
        "coverage_state": "bounded_exact_identifier_lookup",
    }
    procurement = {
        "source_dataset_id": SECOP_CONTRACT_DATASET_ID,
        "source_row_id": "contract-1",
        "organization_id": "899999999",
        "organization_name": "Public Buyer",
        "counterparty_id": "PROV-77",
        "counterparty_name": "Acme Colombia SAS",
        "geography_code": "ANTIOQUIA",
        "geography_name": "MEDELLIN",
        "event_date": date(2026, 4, 2),
        "measure_value": 1000.0,
        "measure_unit": "source_currency_unspecified",
        "measure_semantics": "source_monetary_value",
        "status": "Activo",
        "source_asset_id": "asset-contract",
        "source_revision_id": "revision-contract",
        "evidence_id": "evidence-contract",
        "quality_state": "pass",
        "coverage_state": "bounded_recent_activation",
    }
    graph_receipts = tuple(
        {
            "dataset_id": dataset_id,
            "revision_id": revision_id,
            "evidence_id": evidence_id,
            "coverage_state": coverage_state,
            "full_coverage_claimed": False,
            "row_count": 1,
        }
        for dataset_id, revision_id, evidence_id, coverage_state in (
            (
                COMPANY_PROFILE_DATASET_ID,
                "revision-profile",
                "evidence-profile",
                "bounded_observed_year_partitions",
            ),
            (
                SECOP_PROVIDER_BRIDGE_DATASET_ID,
                "revision-provider",
                "evidence-provider",
                "bounded_exact_identifier_lookup",
            ),
            (
                SECOP_CONTRACT_DATASET_ID,
                "revision-contract",
                "evidence-contract",
                "bounded_recent_activation",
            ),
        )
    )
    profile_rows = [profile] if profile_observed else []
    graph = build_company_counterparty_graph(
        profile_rows,
        [provider],
        [procurement],
        company_nit="900111222",
        observed_by_revision=observed_by_revision,
        identifier_key=b"company-360-runtime-key-32bytes",
        source_receipts=graph_receipts,
    )
    source_receipts = tuple(
        SimpleNamespace(
            dataset_id=item["dataset_id"],
            revision_id=item["revision_id"],
            asset_id={
                COMPANY_PROFILE_DATASET_ID: "asset-profile",
                SECOP_PROVIDER_BRIDGE_DATASET_ID: "asset-provider",
                SECOP_CONTRACT_DATASET_ID: "asset-contract",
            }[str(item["dataset_id"])],
            evidence_id=item["evidence_id"],
            revision_evidence_id=f"revision-{item['evidence_id']}",
        )
        for item in graph_receipts
    )
    materialization_id = "company-360-materialization-001"
    materialization = SimpleNamespace(
        source_receipts=source_receipts,
        receipt=SimpleNamespace(run_id=materialization_id),
        graph=graph,
        normalized_rows_by_dataset={
            COMPANY_PROFILE_DATASET_ID: tuple(profile_rows),
            SECOP_PROVIDER_BRIDGE_DATASET_ID: (provider,),
            SECOP_CONTRACT_DATASET_ID: (procurement,),
        },
    )
    committed = runner._commit_company_graph(materialization, context)
    replayed = runner._commit_company_graph(materialization, context)

    assert committed["materialization_id"] == materialization_id
    assert replayed == committed
    assert committed["atomic_commit_count"] == 10
    assert committed["financial_observation_count"] == (5 if profile_observed else 0)
    assert committed["procurement_observation_count"] == 2
    assert committed["composite_lineage_count"] > 0
    assert committed["company_entity_profile_commit"]["rows_written"] == 2
    assert committed["company_entity_relationship_commit"]["rows_written"] == 1
    assert committed["transient_silver_persisted"] is False
    assert committed["raw_evidence_persisted"] is True

    if not profile_observed:
        revision_map = {
            "revision-profile": "revision-profile-fresh",
            "revision-provider": "revision-provider-fresh",
            "revision-contract": "revision-contract-fresh",
        }
        fresh_provider = {
            **provider,
            "source_revision_id": revision_map["revision-provider"],
            "evidence_id": "evidence-provider-fresh",
        }
        fresh_procurement = {
            **procurement,
            "source_revision_id": revision_map["revision-contract"],
            "evidence_id": "evidence-contract-fresh",
        }
        fresh_graph_receipts = tuple(
            {
                **item,
                "revision_id": revision_map[str(item["revision_id"])],
                "evidence_id": f"{item['evidence_id']}-fresh",
            }
            for item in graph_receipts
        )
        fresh_graph = build_company_counterparty_graph(
            [],
            [fresh_provider],
            [fresh_procurement],
            company_nit="900111222",
            observed_by_revision={
                revision_map[revision_id]: observed_at
                for revision_id, observed_at in observed_by_revision.items()
            },
            identifier_key=b"company-360-runtime-key-32bytes",
            source_receipts=fresh_graph_receipts,
        )
        fresh_source_receipts = tuple(
            SimpleNamespace(
                dataset_id=item["dataset_id"],
                revision_id=item["revision_id"],
                asset_id={
                    COMPANY_PROFILE_DATASET_ID: "asset-profile",
                    SECOP_PROVIDER_BRIDGE_DATASET_ID: "asset-provider",
                    SECOP_CONTRACT_DATASET_ID: "asset-contract",
                }[str(item["dataset_id"])],
                evidence_id=item["evidence_id"],
                revision_evidence_id=f"revision-{item['evidence_id']}",
            )
            for item in fresh_graph_receipts
        )
        fresh_materialization_id = "company-360-materialization-002"
        fresh_committed = runner._commit_company_graph(
            SimpleNamespace(
                source_receipts=fresh_source_receipts,
                receipt=SimpleNamespace(run_id=fresh_materialization_id),
                graph=fresh_graph,
                normalized_rows_by_dataset={
                    COMPANY_PROFILE_DATASET_ID: (),
                    SECOP_PROVIDER_BRIDGE_DATASET_ID: (fresh_provider,),
                    SECOP_CONTRACT_DATASET_ID: (fresh_procurement,),
                },
            ),
            context,
        )
        assert fresh_committed["atomic_commit_count"] == 10
        assert fresh_committed["financial_observation_count"] == 0
        assert fresh_committed["financial_observation_commit"]["rows_written"] == 0

    with resources.lake_reader_factory.open(
        ReadContext(trace_id="company-360-lineage", purpose_code="query"),
        purpose="query",
    ) as reader:
        scoped_counts = reader.execute_arrow_bounded(
            "SELECT "
            "(SELECT count(*) FROM gold.company_counterparty_financial_observations "
            "WHERE materialization_id = ?) AS financials, "
            "(SELECT count(*) FROM gold.company_counterparty_procurement_observations "
            "WHERE materialization_id = ?) AS procurement, "
            "(SELECT count(*) FROM gold.company_counterparty_entity_profiles "
            "WHERE materialization_id = ?) AS profiles, "
            "(SELECT count(*) FROM gold.company_counterparty_entity_relationships "
            "WHERE materialization_id = ?) AS relationships, "
            "(SELECT count(*) FROM gold.company_counterparty_review_signals "
            "WHERE materialization_id = ?) AS signals",
            parameters=(materialization_id,) * 5,
            timeout_seconds=15,
        ).to_pylist()
        lineage = reader.execute_arrow_bounded(
            "SELECT target_table, source_asset_ids, source_revision_ids, evidence_ids "
            "FROM gold.company_counterparty_composite_lineage "
            "WHERE materialization_id = ? ORDER BY target_table, target_row_id",
            parameters=(materialization_id,),
            timeout_seconds=15,
        ).to_pylist()
        candidates = reader.execute_arrow_bounded(
            "SELECT review_status, promotion_status, auto_usable "
            "FROM gold.company_counterparty_match_candidates "
            "WHERE materialization_id = ?",
            parameters=(materialization_id,),
            timeout_seconds=15,
        ).to_pylist()
    assert scoped_counts == [
        {
            "financials": 5 if profile_observed else 0,
            "procurement": 2,
            "profiles": 2,
            "relationships": 1,
            "signals": 1 if profile_observed else 2,
        }
    ]
    assert lineage
    assert all(row["source_asset_ids"] for row in lineage)
    assert all(row["source_revision_ids"] for row in lineage)
    assert all(row["evidence_ids"] for row in lineage)
    assert all(
        row
        == {
            "review_status": "review_required",
            "promotion_status": "not_promoted",
            "auto_usable": False,
        }
        for row in candidates
    )
    safe_payload = json.dumps(
        {"committed": committed, "lineage": lineage},
        default=str,
        sort_keys=True,
    )
    assert "900111222" not in safe_payload
    assert "PROV-77" not in safe_payload


def test_quality_run_result_can_recommit_silver_with_reviewed_state(tmp_path: Path) -> None:
    dagster, api, query = _settings(tmp_path)
    resources = build_configured_resources(
        dagster,
        api,
        None,
        query,
        local_object_store_root=tmp_path / "objects",
    )
    runner = resources.lake_commit._runner
    quality_result = QualityRunResult(
        target_id="asset-silver-review",
        results=[
            QualityResult(
                quality_result_id="quality-silver-review",
                rule_id="curated.sipsa_price_availability_trends.non_empty",
                rule_version=1,
                target_id="asset-silver-review",
                source_revision_ids=["revision-silver-review"],
                status="pass",
                severity="critical",
                affected_rows=0,
                observed={"row_count": 1},
                expected={"minimum_row_count": 1},
                sample_evidence=[],
                pipeline_run_id="silver-review-pipeline",
            )
        ],
        passed=1,
        failed=0,
        errors=0,
        completed_at=datetime(2026, 8, 27, tzinfo=UTC),
    )
    reviewed = runner._validated_silver_quality_result(
        quality_result.model_dump(mode="json"), "revision-silver-review"
    )
    assert reviewed == {
        "status": "pass",
        "source_revision_ids": ["revision-silver-review"],
    }
    batch = pa.RecordBatch.from_pylist(
        [{"quality_status": "pending_review", "quality_state": "review_required"}]
    )
    parsed = ParsedBatch(
        contract=QUALITY_PROFILE_TABLE_CONTRACT,
        batch=batch,
        lineage=BatchLineage(
            source_asset_id="asset-silver-review",
            source_revision_id="revision-silver-review",
            source_file_key="raw/fixture",
            source_row_start=0,
            source_row_end=1,
            parser_id="fixture",
            parser_version="1.0.0",
            pipeline_run_id="silver-review-pipeline",
        ),
    )
    recommitted = runner._apply_reviewed_quality_state((parsed,), reviewed)
    assert recommitted[0].batch.to_pylist() == [{"quality_status": "pass", "quality_state": "pass"}]


def test_quality_stage_can_recommit_actual_silver_with_p13_result(tmp_path: Path) -> None:
    class FakeQuality:
        registry = SimpleNamespace(
            get=lambda _rule_id, _version=None: SimpleNamespace(spec=SimpleNamespace(mode="block"))
        )

        def run(self, request: Any, context: RunContext) -> QualityRunResult:
            result = QualityResult(
                quality_result_id="quality-recommit-fixture",
                rule_id="fixture.reviewed",
                rule_version=1,
                target_id=request.target_id,
                source_revision_ids=request.source_revision_ids,
                status="pass",
                severity="info",
                affected_rows=0,
                observed={"checked_rows": 1},
                expected={"checked_rows": 1},
                sample_evidence=[],
                pipeline_run_id=context.pipeline_run_id,
            )
            return QualityRunResult(
                target_id=request.target_id,
                results=[result],
                passed=1,
                failed=0,
                errors=0,
                completed_at=datetime(2026, 8, 27, tzinfo=UTC),
            )

    dagster, api, query = _settings(tmp_path)
    recorded_http = RecordedHttp(dagster.common.work_dir / "recorded")
    binding = _SourceBinding(
        descriptor=SOCRATA_SOURCE_DESCRIPTOR,
        discoverer=type("Discoverer", (), {"descriptor": SOCRATA_SOURCE_DESCRIPTOR})(),
        planner=RecordedPlanner(),
        interpreter=RecordedInterpreter(),
    )

    def normalize(batches, **kwargs):
        target_contract = kwargs["target_contract"]
        quality = kwargs.get("quality_result") or {}
        status = quality.get("status", "pending_review")
        for item in batches:
            names = list(item.batch.schema.names)
            arrays = list(item.batch.columns)
            for name in ("quality_status", "quality_state"):
                if name not in names:
                    names.append(name)
                    arrays.append(pa.array([status] * item.batch.num_rows, type=pa.string()))
            yield ParsedBatch(
                contract=target_contract,
                batch=pa.RecordBatch.from_arrays(arrays, names=names),
                lineage=item.lineage,
            )

    resources = build_configured_resources(
        dagster,
        api,
        None,
        query,
        local_object_store_root=tmp_path / "objects",
        overrides=RuntimeOverrides(
            object_store=LocalFilesystemObjectStore(tmp_path / "objects"),
            http=recorded_http,
            quality=FakeQuality(),
            source_bindings={str(SOCRATA_SOURCE_DESCRIPTOR.source_system_id): binding},
            normalizer_registry={str(SOCRATA_SOURCE_DESCRIPTOR.source_system_id): normalize},
        ),
    )
    initial_context = RunContext(
        trace_id="quality-recommit-fixture",
        pipeline_run_id="quality-recommit-initial",
        package_id="P21",
        idempotency_key="quality-recommit-initial-1",
        requested_by="pytest",
    )
    with resources.catalog_state._runner.catalog.write(initial_context) as session:
        session.source_systems.upsert_descriptor(SOCRATA_SOURCE_DESCRIPTOR)
        scan = session.scans.begin_scan(
            SOCRATA_SOURCE_DESCRIPTOR.source_system_id,
            SOCRATA_SOURCE_DESCRIPTOR.connector_version,
            datetime(2026, 8, 27, tzinfo=UTC),
        )
        asset = session.assets.upsert_discovered(
            DiscoveredResource(
                source_system_id=SOCRATA_SOURCE_DESCRIPTOR.source_system_id,
                external_id="www.datos.gov.co:abcd-1234",
                canonical_url="https://www.datos.gov.co/d/abcd-1234",
                resource_kind="native_dataset",
                title="Recorded dataset",
                parent_external_id=None,
                relation_type=None,
                source_metadata={"resource": {"id": "abcd-1234"}},
                access_hint="PUBLIC",
                fingerprint=HashRef(hex_digest="b" * 64),
            ),
            scan.scan_run_id,
        )
    source_contract_id = str(SOCRATA_TABLE_CONTRACTS[0].contract_id)
    payload = {
        "source_system_id": str(asset.source_system_id),
        "asset_id": str(asset.asset_id),
        "run_context": initial_context,
        "table_contract_id": source_contract_id,
        "request": {"execution_intent": "analysis"},
    }
    raw = resources.ingestion.snapshots.run_stage("raw/source_revisions", payload)
    payload["revision_id"] = str(raw.revision.revision_id)
    resources.parsers.run_stage("lake/bronze_tables", payload)
    initial = resources.lake_commit.run_stage("lake/silver_tables", payload)
    assert initial["commit"].target_table == "silver.socrata_asset_inventory"

    def quality_values() -> list[dict[str, Any]]:
        with resources.lake_reader_factory.open(
            ReadContext(trace_id="quality-recommit-read", purpose_code="query"), purpose="query"
        ) as reader:
            return reader.execute_arrow_bounded(
                "SELECT quality_status, quality_state FROM silver.socrata_asset_inventory",
                timeout_seconds=15,
            ).to_pylist()

    assert quality_values() == [
        {"quality_status": "pending_review", "quality_state": "pending_review"}
    ]
    quality_context = initial_context.model_copy(
        update={
            "pipeline_run_id": "quality-recommit-quality",
            "idempotency_key": "quality-recommit-quality-1",
        }
    )
    result = resources.quality.run_stage(
        "quality/results",
        {
            "run_context": quality_context,
            "source_system_id": str(asset.source_system_id),
            "asset_id": str(asset.asset_id),
            "revision_id": str(raw.revision.revision_id),
            "table_contract_id": source_contract_id,
            "silver_table_contract_id": f"{source_contract_id}:silver",
        },
    )
    assert result["quality_profile"]["status"] == "pass"
    assert result["silver_recommit"]["commit"].target_table == "silver.socrata_asset_inventory"
    assert quality_values() == [{"quality_status": "pass", "quality_state": "pass"}]


class _FakeReleaseReader:
    def __init__(self, current: LakeSnapshotRef, rows: list[dict[str, str]]) -> None:
        self.current = current
        self.rows = rows

    def current_snapshot(self, table_name: str) -> LakeSnapshotRef:
        assert table_name == self.current.table_name
        return self.current

    def execute_arrow_bounded(self, *args, **kwargs):
        del args, kwargs
        return pa.Table.from_pylist(self.rows)


class _FakeReleaseReaderFactory:
    def __init__(self, reader: _FakeReleaseReader) -> None:
        self.reader = reader

    @contextmanager
    def open(self, *args, **kwargs):
        del args, kwargs
        yield self.reader


class _FakeSnapshotReaderFactory:
    def __init__(self, snapshot: LakeSnapshotRef) -> None:
        self.snapshot = snapshot

    @contextmanager
    def open(self, *args, **kwargs):
        del args, kwargs

        class Reader:
            def __init__(self, snapshot: LakeSnapshotRef) -> None:
                self.snapshot = snapshot

            def current_snapshot(self, table_name: str) -> LakeSnapshotRef:
                assert table_name == self.snapshot.table_name
                return self.snapshot

        yield Reader(self.snapshot)


def test_search_document_chunk_route_validates_declared_current_snapshot(tmp_path: Path) -> None:
    dagster, api, query = _settings(tmp_path)
    resources = build_configured_resources(
        dagster,
        api,
        None,
        query,
        local_object_store_root=tmp_path / "objects",
    )
    snapshot = LakeSnapshotRef(
        table_name="silver.document_chunk",
        snapshot_id="search-snapshot-1",
        schema_hash=HashRef(hex_digest="a" * 64),
        row_count=2,
        committed_at=datetime(2026, 8, 27, tzinfo=UTC),
    )
    runner = resources.lake_commit._runner
    runner._lake_reader_factory = _FakeSnapshotReaderFactory(snapshot)
    context = RunContext(
        trace_id="search-route-test",
        pipeline_run_id="search-route-pipeline",
        package_id="P21",
        idempotency_key="search-route-0001",
        requested_by="pytest",
    )
    result = runner.run_stage(
        "search/document_chunks",
        {
            "run_context": context,
            "request": {
                "index_name": "public-documents",
                "index_version": "1",
                "source_snapshot_id": "search-snapshot-1",
                "mode": "fts",
                "object_prefix": "search/public-documents/1",
            },
        },
    )
    assert result["status"] == "ready"
    assert result["source_row_count"] == 2


@pytest.mark.parametrize(
    ("stage", "code"),
    [
        ("metrics/materializations", "METRIC_INPUT_REQUIRED"),
        ("search/lance_index", "SEARCH_INPUT_REQUIRED"),
    ],
)
def test_downstream_materialization_routes_require_declared_inputs(
    tmp_path: Path, stage: str, code: str
) -> None:
    dagster, api, query = _settings(tmp_path)
    resources = build_configured_resources(
        dagster,
        api,
        None,
        query,
        local_object_store_root=tmp_path / "objects",
    )
    context = RunContext(
        trace_id="downstream-input-test",
        pipeline_run_id="downstream-input-pipeline",
        package_id="P21",
        idempotency_key="downstream-input-0001",
        requested_by="pytest",
    )
    with pytest.raises(ContractViolation) as error:
        resources.metrics.run_stage(stage, {"run_context": context})
    assert error.value.to_error_detail().code == code


def test_report_route_requires_a_durable_pending_request(tmp_path: Path) -> None:
    dagster, api, query = _settings(tmp_path)
    resources = build_configured_resources(
        dagster,
        api,
        None,
        query,
        local_object_store_root=tmp_path / "objects",
    )
    context = RunContext(
        trace_id="report-input-test",
        pipeline_run_id="report-input-pipeline",
        package_id="P21",
        idempotency_key="report-input-0001",
        requested_by="pytest",
    )
    with pytest.raises(ContractViolation) as error:
        resources.reports.run_stage("reports/artifacts", {"run_context": context})
    assert error.value.to_error_detail().code == "REPORT_ID_REQUIRED"


def _release_payload(
    snapshot: LakeSnapshotRef, *, revision: str = "revision-1", status: str = "pass"
) -> dict:
    return {
        "release_id": "offline-release",
        "domains": {
            "geography_profiles": {
                "provider_version": "divipola-v1",
                "source_revision_ids": [revision],
                "quality_statuses": [status],
                "source_snapshots": [snapshot.model_dump(mode="json")],
            }
        },
    }


def _release_runner(tmp_path: Path, rows: list[dict[str, str]]):
    dagster, api, query = _settings(tmp_path)
    resources = build_configured_resources(
        dagster,
        api,
        None,
        query,
        local_object_store_root=tmp_path / "objects",
        overrides=RuntimeOverrides(
            object_store=LocalFilesystemObjectStore(tmp_path / "objects"),
        ),
    )
    snapshot = LakeSnapshotRef(
        table_name="gold.curated_departmental_gdp_activity_observations",
        snapshot_id="snapshot-1",
        schema_hash=HashRef(hex_digest="a" * 64),
        row_count=len(rows),
        committed_at=datetime(2026, 8, 27, tzinfo=UTC),
    )
    runner = resources.metrics._runner
    runner._lake_reader_factory = _FakeReleaseReaderFactory(_FakeReleaseReader(snapshot, rows))
    return runner, snapshot


def test_release_evidence_is_disabled_without_explicit_evidence(tmp_path: Path) -> None:
    runner, _snapshot = _release_runner(
        tmp_path, [{"source_revision_id": "revision-1", "quality_status": "pass"}]
    )
    with pytest.raises(ContractViolation) as error:
        runner.run_stage(
            "release/evidence",
            {
                "release_id": "offline-release",
                "run_context": RunContext(
                    trace_id="release-test",
                    pipeline_run_id="release-pipeline",
                    package_id="P21",
                    idempotency_key="release-evidence-1",
                    requested_by="pytest",
                ),
            },
        )
    assert error.value.to_error_detail().code == "RELEASE_EVIDENCE_INPUT_REQUIRED"


def test_release_evidence_rejects_snapshot_hash_revision_and_quality_failures(
    tmp_path: Path,
) -> None:
    runner, snapshot = _release_runner(
        tmp_path / "hash", [{"source_revision_id": "revision-1", "quality_status": "pass"}]
    )
    bad_hash = snapshot.model_copy(update={"schema_hash": HashRef(hex_digest="b" * 64)})
    with pytest.raises(ContractViolation) as hash_error:
        runner._run_release_evidence(
            _release_payload(bad_hash),
            RunContext(
                trace_id="release-test",
                pipeline_run_id="release-pipeline",
                package_id="P21",
                idempotency_key="release-evidence-2",
                requested_by="pytest",
            ),
        )
    assert hash_error.value.to_error_detail().code == "RELEASE_SNAPSHOT_HASH_MISMATCH"

    revision_runner, revision_snapshot = _release_runner(
        tmp_path / "revision", [{"source_revision_id": "different", "quality_status": "pass"}]
    )
    with pytest.raises(ContractViolation) as revision_error:
        revision_runner._run_release_evidence(
            _release_payload(revision_snapshot),
            RunContext(
                trace_id="release-test",
                pipeline_run_id="release-pipeline",
                package_id="P21",
                idempotency_key="release-evidence-3",
                requested_by="pytest",
            ),
        )
    assert revision_error.value.to_error_detail().code == "RELEASE_SOURCE_REVISION_MISMATCH"

    quality_runner, quality_snapshot = _release_runner(
        tmp_path / "quality", [{"source_revision_id": "revision-1", "quality_status": "fail"}]
    )
    with pytest.raises(ContractViolation) as quality_error:
        quality_runner._run_release_evidence(
            _release_payload(quality_snapshot, status="fail"),
            RunContext(
                trace_id="release-test",
                pipeline_run_id="release-pipeline",
                package_id="P21",
                idempotency_key="release-evidence-4",
                requested_by="pytest",
            ),
        )
    assert quality_error.value.to_error_detail().code == "RELEASE_QUALITY_NOT_PASSING"


def test_release_evidence_writes_frozen_p20_manifest_only_for_verified_domain(
    tmp_path: Path,
) -> None:
    runner, snapshot = _release_runner(
        tmp_path, [{"source_revision_id": "revision-1", "quality_status": "pass"}]
    )
    result = runner._run_release_evidence(
        _release_payload(snapshot),
        RunContext(
            trace_id="release-test",
            pipeline_run_id="release-pipeline",
            package_id="P21",
            idempotency_key="release-evidence-success",
            requested_by="pytest",
        ),
    )
    manifest = json.loads(Path(result["manifest_path"]).read_text(encoding="utf-8"))
    assert manifest["schema_version"] == "1.0"
    assert manifest["domains"]["geography_profiles"]["status"] == "promoted"
    assert manifest["domains"]["metric_execution"]["status"] == "disabled"
    assert manifest["domains"]["agent"]["status"] == "disabled"


def test_analytical_release_requires_the_full_p15_approved_view_registry(
    tmp_path: Path,
) -> None:
    runner, snapshot = _release_runner(
        tmp_path, [{"source_revision_id": "revision-1", "quality_status": "pass"}]
    )
    views = [item.model_dump(mode="json") for item in P15_APPROVED_VIEWS]
    payload = _release_payload(snapshot)
    payload["domains"] = {
        "analytical_query": {
            "views": views,
            "approved_view_registry_hash": canonical_json_hash(views),
            "source_revision_ids": ["revision-1"],
            "quality_statuses": ["pass"],
            "source_snapshots": [snapshot.model_dump(mode="json")],
        }
    }
    result = runner._run_release_evidence(
        payload,
        RunContext(
            trace_id="release-test",
            pipeline_run_id="release-pipeline",
            package_id="P21",
            idempotency_key="release-evidence-p15-full",
            requested_by="pytest",
        ),
    )
    assert result["status"] == "promoted"

    incomplete = dict(payload)
    incomplete["domains"] = {
        "analytical_query": {
            "views": views[:1],
            "approved_view_registry_hash": canonical_json_hash(views),
            "source_revision_ids": ["revision-1"],
            "quality_statuses": ["pass"],
            "source_snapshots": [snapshot.model_dump(mode="json")],
        }
    }
    with pytest.raises(ContractViolation) as error:
        runner._run_release_evidence(
            incomplete,
            RunContext(
                trace_id="release-test",
                pipeline_run_id="release-pipeline",
                package_id="P21",
                idempotency_key="release-evidence-p15-incomplete",
                requested_by="pytest",
            ),
        )
    assert error.value.to_error_detail().code == "RELEASE_APPROVED_VIEWS_INVALID"


def test_release_evidence_reads_quality_profile_source_revision_list_and_status(
    tmp_path: Path,
) -> None:
    runner, snapshot = _release_runner(
        tmp_path,
        [
            {
                "target_id": "asset-quality-profile",
                "status": "warning",
                "severity": "high",
                "source_revision_ids": ["revision-1"],
            }
        ],
    )
    profile_snapshot = snapshot.model_copy(
        update={"table_name": "gold.quality_profiles", "row_count": 1}
    )
    runner._lake_reader_factory = _FakeReleaseReaderFactory(
        _FakeReleaseReader(
            profile_snapshot,
            [
                {
                    "target_id": "asset-quality-profile",
                    "status": "warning",
                    "severity": "high",
                    "source_revision_ids": ["revision-1"],
                }
            ],
        )
    )
    result = runner._run_release_evidence(
        _release_payload(profile_snapshot, status="warning"),
        RunContext(
            trace_id="release-quality-profile-test",
            pipeline_run_id="release-quality-profile-pipeline",
            package_id="P21",
            idempotency_key="release-quality-profile-1",
            requested_by="pytest",
        ),
    )
    assert result["status"] == "promoted"
