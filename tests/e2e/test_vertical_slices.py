from __future__ import annotations

import asyncio
import hashlib
import json
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

import polars as pl
import pyarrow as pa
import pytest

from cpdi_agent import (
    AgentRunner,
    AgentRuntimeLimits,
    AgentToolRegistry,
    DeterministicAgentGuardrails,
    ModelRunReceipt,
    RecordingAgentAuditRecorder,
    TokenCostPolicy,
    ToolServices,
)
from cpdi_app_state import SQLiteApplicationState
from cpdi_catalog_state import SQLiteCatalogState
from cpdi_contracts import (
    AgentClaim,
    AgentContext,
    AgentDraft,
    AgentRunRequest,
    ApprovedView,
    ColumnContract,
    DiscoveryRequest,
    GeometryValidationRequest,
    HashRef,
    HttpObservation,
    LakeCommitRequest,
    LakeSnapshotRef,
    ObjectKey,
    ObjectMetadata,
    ObjectRef,
    PolicyRejected,
    PromotionTarget,
    QualityRuleSpec,
    QualityRunRequest,
    QueryLimits,
    RawArtifactManifest,
    ReadContext,
    ReportDraftRequest,
    RunContext,
    SearchBuildRequest,
    SearchFilters,
    SearchRequest,
    SourceAsset,
    SourcePureDependencies,
    TableContract,
)
from cpdi_geography import (
    DivipolaReferenceLoader,
    GeographyReferenceService,
    GeometryRevisionRecord,
    GeometryService,
)
from cpdi_ingest import FetchedResponse, RawPreservationService
from cpdi_lakehouse import DuckLakeRuntime, SpatialRuntime, schema_hash
from cpdi_object_store import LocalFilesystemObjectStore, search_snapshot_prefix
from cpdi_parsers import ParseService, default_parser_registry
from cpdi_quality import (
    PolarsQualityRule,
    PromotionGate,
    QualityRuleRegistry,
    QualityRunner,
)
from cpdi_query import (
    ApprovedQueryDefinition,
    ApprovedQueryParameter,
    ApprovedQueryRegistry,
    ApprovedQueryService,
    LakeQueryExecutor,
    QueryService,
    RecordingQueryAuditSink,
    SqlPolicy,
)
from cpdi_reports import (
    ClaimVerifier,
    InMemoryEvidenceResolver,
    JinjaReportRenderer,
    P05ReportStateGateway,
    PdfRenderer,
    ReportArtifactService,
    ReportDraftService,
    ReportInputBuilder,
    default_report_registry,
)
from cpdi_search import (
    DocumentChunkProjector,
    DocumentSearchService,
    InMemoryDocumentChunkSource,
    SearchIndexBuilder,
    SearchIndexPromoter,
    SearchIndexReader,
    SearchSnapshotCache,
    SourceDocument,
)
from cpdi_source_arcgis import (
    ARCGIS_SOURCE_SYSTEM_ID,
    ArcGisPaginationStrategy,
    ArcGisSnapshotPlanner,
    arcgis_external_identity,
)
from cpdi_source_nada import (
    NADA_SOURCE_SYSTEM_ID,
    NadaDiscoverer,
    NadaSnapshotPlanner,
    nada_study_identity,
)
from cpdi_source_socrata import (
    SOCRATA_SOURCE_SYSTEM_ID,
    SocrataSnapshotPlanner,
    external_identity,
)
from cpdi_source_web import (
    WEB_SOURCE_SYSTEM_ID,
    WebInterpreter,
    WebSnapshotPlanner,
    parse_web_page,
)

ROOT = Path(__file__).resolve().parents[2]
FIXTURES = ROOT / "fixtures"
NOW = datetime(2026, 8, 27, 12, 0, tzinfo=UTC)


class Clock:
    def now_utc(self) -> datetime:
        return NOW


class Ids:
    def __init__(self) -> None:
        self.value = 0

    def new_uuid(self) -> str:
        self.value += 1
        return f"{self.value:08d}"


def _deps() -> SourcePureDependencies:
    return SourcePureDependencies(
        clock=Clock(), id_factory=Ids(), canonicalize_url=lambda value: value
    )


def _run(package_id: str, suffix: str) -> RunContext:
    return RunContext(
        trace_id=f"trace-{suffix}",
        pipeline_run_id=f"pipeline-{suffix}",
        package_id=package_id,
        idempotency_key=f"idempotency-{suffix}",
        requested_by="integration-test",
    )


def _read() -> ReadContext:
    return ReadContext(
        trace_id="trace-e2e",
        principal_id="analyst-a",
        tenant_id="tenant-a",
        purpose_code="decision_support",
        as_of=NOW,
    )


def _source_manifest(
    *, source_system_id: str, asset_id: str, revision_id: str, url: str, media_type: str
) -> RawArtifactManifest:
    body = ObjectRef(
        bucket="raw",
        key=ObjectKey(f"fixtures/{revision_id}"),
        sha256=HashRef(hex_digest="8" * 64),
        size_bytes=100,
        content_type=media_type,
    )
    return RawArtifactManifest.model_validate(
        {
            "source_system_id": source_system_id,
            "asset_id": asset_id,
            "revision_id": revision_id,
            "external_id": f"fixture:{revision_id}",
            "canonical_url": url,
            "access_class": "PUBLIC",
            "retrieved_at": NOW,
            "source_updated_at": NOW,
            "http": {
                "request_url": url,
                "final_url": url,
                "status_code": 200,
                "retrieved_at": NOW,
                "duration_ms": 1,
                "selected_headers": {"content-type": media_type},
                "redirect_chain": [],
                "content_signature": None,
            },
            "body": body,
            "source_metadata": None,
            "software": {"cpdi-ingest": "0.1.0"},
            "scan_run_id": "scan-e2e",
            "pipeline_run_id": "pipeline-e2e",
        }
    )


def _approved_view() -> ApprovedView:
    return ApprovedView(
        view_name="gold.territorial_profiles",
        owner_package_id="P15",
        contract_version="1.0",
        allowed_roles=["analyst"],
        columns=[
            ColumnContract(
                name="department_code",
                logical_type="string",
                nullable=False,
                description="Observed territorial code.",
            ),
            ColumnContract(
                name="demand_index",
                logical_type="float64",
                nullable=False,
                description="Observed demand signal.",
            ),
        ],
        max_default_rows=1000,
        evidence_columns=["department_code"],
    )


def _query_services(executor: Any) -> tuple[QueryService, ApprovedQueryService]:
    view = _approved_view()
    query = QueryService(
        policy=SqlPolicy(),
        executor=executor,
        approved_views=[view],
        audit_sink=RecordingQueryAuditSink(),
        role_resolver=lambda _context: ("analyst",),
        id_factory=lambda: "query-territorial-001",
    )
    definition = ApprovedQueryDefinition(
        approved_query_id="territorial-demand-by-department",
        version=1,
        sql=(
            "SELECT department_code, demand_index FROM gold.territorial_profiles "
            "WHERE department_code = $department_code"
        ),
        parameters=(ApprovedQueryParameter("department_code", "string"),),
        limits=QueryLimits(max_rows=100, max_result_bytes=100_000),
        allowed_view_names=("gold.territorial_profiles",),
    )
    return query, ApprovedQueryService(ApprovedQueryRegistry([definition]), query)


def _application_state(tmp_path: Path) -> SQLiteApplicationState:
    pepper = tmp_path / "app-pepper"
    pepper.write_bytes(b"p" * 32)
    pepper.chmod(0o600)
    state = SQLiteApplicationState(
        tmp_path / "app.sqlite",
        clock=Clock(),
        id_factory=Ids(),
        pepper_file=pepper,
    )
    state.initialize()
    state.bootstrap_tenant("tenant-a", "analyst-a")
    state.register_internal_service("report-callback")
    return state


def test_socrata_raw_to_quality_query_rejects_stale_report_alias(tmp_path: Path) -> None:
    metadata = json.loads(
        (FIXTURES / "sources/socrata/dataset-schema.json").read_text(encoding="utf-8")
    )
    metadata.update({"soda3_query": True, "soda3_export": True, "soda2": True})
    asset = SourceAsset.model_validate(
        {
            "asset_id": "asset-socrata-demand",
            "source_system_id": SOCRATA_SOURCE_SYSTEM_ID,
            "external_id": external_identity("www.datos.gov.co", "cb9c-h8sn"),
            "canonical_url": "https://www.datos.gov.co/d/cb9c-h8sn",
            "resource_kind": "native_dataset",
            "title": "untrusted fixture label",
            "access_class": "PUBLIC",
            "materialization_tier": 1,
            "source_metadata": metadata,
        }
    )
    snapshot_plan = SocrataSnapshotPlanner(_deps()).plan_snapshot(asset, None)
    data_request = next(part.request for part in snapshot_plan.parts if part.role == "data")
    assert ("query", "SELECT :*, * ORDER BY :id ASC") in data_request.query

    csv_bytes = b"department_code,demand_index\nD11,1.7\nD05,1.2\n"
    spool = tmp_path / "socrata.csv.part"
    spool.write_bytes(csv_bytes)
    fetched = FetchedResponse(
        request=data_request,
        observation=HttpObservation(
            request_url=data_request.url,
            final_url=data_request.url,
            status_code=200,
            retrieved_at=NOW,
            duration_ms=2,
            selected_headers={"content-type": "text/csv"},
            redirect_chain=[],
            content_signature=csv_bytes[:32].hex(),
        ),
        local_spool_path=spool,
        sha256=HashRef(hex_digest=hashlib.sha256(csv_bytes).hexdigest()),
        size_bytes=len(csv_bytes),
        detected_content_type="text/csv",
        classification="expected_data",
        warning_codes=[],
    )
    store = LocalFilesystemObjectStore(tmp_path / "objects")
    preservation = RawPreservationService(store, lambda _asset_id: asset, tmp_path / "raw-work")
    preserved = preservation.preserve(
        data_request,
        fetched,
        json.dumps(metadata, sort_keys=True).encode(),
        _run("P07", "socrata-raw"),
    )
    assert not spool.exists()
    assert preserved.manifest.body.sha256.hex_digest == hashlib.sha256(csv_bytes).hexdigest()

    contract = TableContract(
        contract_id="p25.socrata.demand.v1",
        contract_version="1.0",
        zone="bronze",
        table_name="bronze.p25_socrata_demand",
        owner_package_id="P25",
        columns=_approved_view().columns,
        key_columns=["department_code"],
        partition_columns=[],
        write_mode="replace_snapshot",
        source_dependencies=["source-socrata"],
        quality_rule_ids=["p25-row-count"],
    )
    parser = ParseService(
        default_parser_registry(),
        store,
        quarantine_workspace=tmp_path / "quarantine",
    )
    artifact = parser.prepare(preserved.body, tmp_path / "prepared")
    parse_plan = parser.plan(
        artifact,
        contract,
        {
            "source_asset_id": str(asset.asset_id),
            "source_revision_id": str(preserved.manifest.revision_id),
            "batch_rows": 1_000,
        },
    )
    parsed = list(parser.parse(artifact, parse_plan, _run("P08", "socrata-parse")))
    assert sum(item.batch.num_rows for item in parsed) == 2

    lake = DuckLakeRuntime(
        tmp_path / "ducklake.sqlite",
        tmp_path / "lake-data",
        table_contracts=[contract],
        approved_views=[_approved_view()],
        clock=Clock(),
        id_factory=Ids(),
        memory_limit_mb=256,
        threads=1,
        temporary_directory=tmp_path / "duckdb-tmp",
    )
    lake.initialize(_run("P06", "lake-init"))
    commit = lake.commit_service.commit(
        LakeCommitRequest(
            idempotency_key="lake-commit-socrata-v1",
            table_contract_id=contract.contract_id,
            table_contract_version=contract.contract_version,
            target_table=contract.table_name,
            write_mode=contract.write_mode,
            source_revision_ids=[preserved.manifest.revision_id],
            partition_values={},
            expected_schema_hash=schema_hash(parsed[0].batch.schema),
            pipeline_run_id=parsed[0].lineage.pipeline_run_id,
        ),
        parsed,
        _run("P06", "lake-commit"),
    )
    connection = lake.connect(read_only=False)
    try:
        connection.execute("CREATE SCHEMA IF NOT EXISTS gold")
        connection.execute(
            "CREATE OR REPLACE VIEW gold.territorial_profiles AS "
            "SELECT department_code, demand_index FROM bronze.p25_socrata_demand"
        )
    finally:
        connection.close()

    table = pa.Table.from_batches([item.batch for item in parsed])
    quality_spec = QualityRuleSpec(
        rule_id="p25-row-count",
        version=1,
        owner_package_id="P13",
        target_contract_id=contract.contract_id,
        mode="block",
        severity="critical",
        description="Reconcile the raw Socrata row count.",
        parameters={"kind": "row_count_reconciliation", "expected_count": 2},
    )
    registry = QualityRuleRegistry(
        [PolarsQualityRule(quality_spec, lambda _context: pl.from_arrow(table).lazy())]
    )
    lake_snapshot = LakeSnapshotRef(
        table_name=contract.table_name,
        snapshot_id=commit.snapshot_id,
        schema_hash=commit.schema_hash,
        row_count=commit.rows_written,
        committed_at=commit.committed_at,
    )
    quality = QualityRunner(registry, lambda _request: lake_snapshot, Clock().now_utc).run(
        QualityRunRequest(
            target_id="materialization-socrata-demand",
            table_contract_id=contract.contract_id,
            source_revision_ids=[preserved.manifest.revision_id],
        ),
        _run("P13", "quality"),
    )
    decision = PromotionGate(registry).evaluate(
        PromotionTarget(
            target_type="materialization",
            target_id="materialization-socrata-demand",
            current_version=None,
            candidate_version=commit.snapshot_id,
        ),
        quality.results,
    )
    assert quality.passed == 1 and decision.decision == "allow"

    query, approved_queries = _query_services(LakeQueryExecutor(lake.reader_factory))
    response = approved_queries.execute_by_id(
        "territorial-demand-by-department", {"department_code": "D11"}, _read()
    )
    assert response.rows == [["D11", 1.7]]
    assert response.evidence and response.evidence[0].evidence_type == "query_execution"

    state = _application_state(tmp_path)
    gateway = P05ReportStateGateway(state)
    evidence = response.evidence
    verifier = ClaimVerifier(InMemoryEvidenceResolver(evidence))
    report_store = LocalFilesystemObjectStore(tmp_path / "report-objects")
    report_service = ReportDraftService(
        registry=default_report_registry(),
        input_builder=ReportInputBuilder(
            default_report_registry(), approved_queries, clock=Clock()
        ),
        verifier=verifier,
        html_renderer=JinjaReportRenderer(),
        pdf_renderer=PdfRenderer(timeout_seconds=30),
        artifacts=ReportArtifactService(
            report_store,
            verifier,
            clock=Clock(),
            workspace=tmp_path / "report-artifacts",
        ),
        state=gateway,
        workspace=tmp_path / "report-pdf",
        id_factory=lambda: "socrata-demand-001",
    )
    # The legacy query remains executable for this isolated P17 slice, but it
    # is not backed by a current P15 gold contract. P18 must reject the stale
    # report alias before rendering it as decision evidence.
    with pytest.raises(PolicyRejected) as exc_info:
        report_service.prepare(
            ReportDraftRequest(
                template_code="decision-brief",
                template_version=1,
                locale="es-CO",
                parameters={"department_code": "D11"},
                idempotency_key="report-socrata-demand-001",
            ),
            _read(),
        )
    assert exc_info.value.to_error_detail().code == "REPORT_QUERY_VIEW_UNAVAILABLE"
    del query


def _search_document(
    tmp_path: Path,
    document: SourceDocument,
    *,
    index_name: str,
    version: str,
    query: str,
) -> Any:
    chunks = tuple(
        DocumentChunkProjector(
            maximum_characters=500,
            minimum_characters=20,
            overlap_characters=20,
        ).project(document)
    )
    store = LocalFilesystemObjectStore(tmp_path / "objects")
    cache = SearchSnapshotCache(tmp_path / "cache")
    source_snapshot_id = f"snapshot-{version}"
    builder = SearchIndexBuilder(
        source=InMemoryDocumentChunkSource(source_snapshot_id, chunks),
        object_store=store,
        cache=cache,
        build_root=tmp_path / "build",
        embedding_providers={},
        clock=Clock(),
    )
    request = SearchBuildRequest(
        index_name=index_name,
        index_version=version,
        source_snapshot_id=source_snapshot_id,
        mode="fts",
        object_prefix=search_snapshot_prefix(index_name, version),
    )
    context = _run("P16", f"search-{version}")
    manifest = builder.build(request, context)
    catalog = SQLiteCatalogState(tmp_path / "catalog.sqlite", clock=Clock(), id_factory=Ids())
    catalog.initialize()
    SearchIndexPromoter(catalog, cache).promote(manifest, None, context)
    service = DocumentSearchService(SearchIndexReader(catalog, cache), index_name=index_name)
    return service.search(
        SearchRequest(query=query, mode="fts", filters=SearchFilters(), top_k=10),
        _read(),
    )


@pytest.mark.usefixtures("lance_runtime")
def test_nada_metadata_to_search_preserves_access_policy(tmp_path: Path) -> None:
    catalog_page = json.loads(
        (FIXTURES / "sources/nada/catalog-page.json").read_text(encoding="utf-8")
    )

    async def loader(_domain: str, _page: int, _page_size: int):
        return catalog_page

    request = DiscoveryRequest(
        source_system_id=NADA_SOURCE_SYSTEM_ID,
        seed="https://microdatos.dane.gov.co",
        scan_run_id="scan-nada-e2e",
        max_items=100,
    )

    async def collect():
        return [batch async for batch in NadaDiscoverer(_deps(), loader).discover(request)]

    resources = asyncio.run(collect())[0].items
    sipsa = next(item for item in resources if item.resource_kind == "nada_study")
    study = json.loads((FIXTURES / "sources/nada/public-study.json").read_text(encoding="utf-8"))[
        "dataset"
    ]
    assert sipsa.external_id == nada_study_identity("microdatos.dane.gov.co", study["idno"])
    asset = SourceAsset(
        asset_id="asset-nada-sipsa",
        source_system_id=NADA_SOURCE_SYSTEM_ID,
        external_id=sipsa.external_id,
        canonical_url=sipsa.canonical_url,
        resource_kind="nada_study",
        title=sipsa.title,
        access_class="METADATA_ONLY",
        materialization_tier=1,
        source_metadata={"literal": {"dataset": study}},
    )
    plan = NadaSnapshotPlanner(_deps()).plan_snapshot(asset, None)
    assert plan.access_class == "PUBLIC"
    assert any(part.role == "data" for part in plan.parts)
    description = study["metadata"]["study_desc"]["study_info"]
    response = _search_document(
        tmp_path,
        SourceDocument(
            document_id="nada-sipsa-metadata",
            object_type="nada_study",
            object_id=study["idno"],
            title=study["title"],
            text=(
                f"{study['title']}. {description['abstract']} Universo: {description['universe']}"
            ),
            language="es",
            source_revision_id="revision-nada-sipsa",
            access_class="public",
            metadata={"source_system_id": str(NADA_SOURCE_SYSTEM_ID)},
        ),
        index_name="nada-documents",
        version="nada-v1",
        query="precios mayoristas",
    )
    assert response.hits
    assert response.hits[0].evidence.source_revision_id == "revision-nada-sipsa"
    assert "SIPSA" in response.hits[0].title


class Publisher:
    def __init__(self, store: LocalFilesystemObjectStore) -> None:
        self.store = store

    def __call__(self, path: Path, content_type: str) -> ObjectRef:
        return self.store.put_file(
            path,
            ObjectKey(f"geography/{path.name}"),
            ObjectMetadata(content_type=content_type),
        )


def test_arcgis_extraction_reconciliation_to_geography_profile(tmp_path: Path) -> None:
    layer = json.loads(
        (FIXTURES / "sources/arcgis/layer-municipio.json").read_text(encoding="utf-8")
    )
    service_url = (
        "https://geoportal.dane.gov.co/mparcgis/rest/services/"
        "Divipola/Serv_DIVIPOLA_MGN_2025/FeatureServer"
    )
    asset = SourceAsset.model_validate(
        {
            "asset_id": "asset-arcgis-municipios",
            "source_system_id": ARCGIS_SOURCE_SYSTEM_ID,
            "external_id": arcgis_external_identity(
                "geoportal.dane.gov.co",
                "feature_layer",
                "Divipola/Serv_DIVIPOLA_MGN_2025",
                server_type="FeatureServer",
                layer_id=0,
            ),
            "canonical_url": f"{service_url}/0",
            "resource_kind": "arcgis_feature_layer",
            "title": "untrusted layer label",
            "access_class": "PUBLIC",
            "materialization_tier": 1,
            "source_metadata": {
                "literal": layer,
                "normalized": {"object_ids": [1, 2, 3, 4]},
            },
        }
    )
    strategy = ArcGisPaginationStrategy(batch_size=2, minimum_batch_size=1)
    plan = ArcGisSnapshotPlanner(_deps(), pagination=strategy).plan_snapshot(asset, None)
    feature_parts = [item for item in plan.parts if item.part_id.startswith("features-oid")]
    assert len(feature_parts) == 2
    proof = strategy.reconcile(
        [[1, 2], [3, 4]],
        mode="object_id_batches",
        expected_count=4,
        expected_object_ids=[1, 2, 3, 4],
    )
    assert proof.valid

    loader = DivipolaReferenceLoader()
    history = loader.load_json(FIXTURES / "geography/divipola-2020.json")
    current = loader.load_json(FIXTURES / "geography/divipola-2025.json")
    references = GeographyReferenceService(
        [history.version, current.version],
        [*history.units, *current.units],
        identifiers=[*history.identifiers, *current.identifiers],
        boundary_fingerprints={
            **history.boundary_fingerprints,
            **current.boundary_fingerprints,
        },
    )
    rows = json.loads((FIXTURES / "geography/geometries.json").read_text())["valid"]
    table = pa.Table.from_pylist(rows)
    store = LocalFilesystemObjectStore(tmp_path / "geo-objects")
    geometry = GeometryService(
        references,
        SpatialRuntime(tmp_path / "spatial"),
        [
            GeometryRevisionRecord(
                geometry_revision_id="geometry-arcgis-e2e",
                source_revision_id="revision-arcgis-e2e",
                geography_version_id="divipola-2025",
                table=table,
                geometry_column="geometry",
                source_crs="EPSG:4326",
                source_record_id_column="source_id",
            )
        ],
        artifact_directory=tmp_path / "geoparquet",
        publisher=Publisher(store),
    )
    validation = geometry.validate_revision(
        GeometryValidationRequest(
            geometry_revision_id="geometry-arcgis-e2e",
            source_revision_id="revision-arcgis-e2e",
            source_crs="EPSG:4326",
            repair_mode="none",
        ),
        _run("P14", "arcgis-geometry"),
    )
    assert validation.status == "valid"
    assert validation.normalized_artifact is not None
    profile = geometry.build_profile("geo-la-union-antioquia", date(2025, 6, 1), _read())
    assert profile.geography.scheme == "DIVIPOLA"
    assert profile.boundary_version is not None
    assert profile.boundary_version.geography_version_id == "divipola-2025"


@pytest.mark.usefixtures("lance_runtime")
def test_dane_web_document_to_lance_evidence(tmp_path: Path) -> None:
    page_path = FIXTURES / "sources/web/publication-page.html"
    html = page_path.read_text(encoding="utf-8")
    parsed = parse_web_page(html)
    assert parsed.title == "Encuesta Nacional de Calidad de Vida 2025"
    assert any(link.url.endswith("bol-ECV-2025.pdf") for link in parsed.links)
    asset = SourceAsset.model_validate(
        {
            "asset_id": "asset-web-ecv",
            "source_system_id": WEB_SOURCE_SYSTEM_ID,
            "external_id": "www.dane.gov.co:web:ecv-2025",
            "canonical_url": (
                "https://www.dane.gov.co/index.php/estadisticas-por-tema/"
                "salud/calidad-de-vida-ecv/ecv-2025"
            ),
            "resource_kind": "web_page",
            "title": parsed.title,
            "access_class": "PUBLIC",
            "materialization_tier": 1,
            "source_metadata": {"normalized": {}},
        }
    )
    plan = WebSnapshotPlanner(_deps()).plan_snapshot(asset, None)
    assert plan.parts[0].parser_hint == "html-text"
    interpretation = WebInterpreter(_deps()).interpret(
        _source_manifest(
            source_system_id=str(WEB_SOURCE_SYSTEM_ID),
            asset_id="asset-web-ecv",
            revision_id="revision-web-ecv",
            url=str(asset.canonical_url),
            media_type="text/html",
        )
    )
    assert interpretation.parser_contract_ids == ["cpdi.web.page.v1"]
    link_text = ". ".join(filter(None, (item.text for item in parsed.links)))
    response = _search_document(
        tmp_path,
        SourceDocument(
            document_id="dane-web-ecv-2025",
            object_type="web_publication",
            object_id="ecv-2025",
            title=parsed.title or "DANE ECV 2025",
            text=(
                "Encuesta Nacional de Calidad de Vida 2025. "
                f"Recursos oficiales observados: {link_text}."
            ),
            language="es",
            source_revision_id="revision-web-ecv",
            access_class="public",
            metadata={"source_system_id": str(WEB_SOURCE_SYSTEM_ID)},
        ),
        index_name="web-documents",
        version="web-v1",
        query="calidad de vida",
    )
    assert response.hits
    assert response.hits[0].evidence.evidence_type == "document_chunk"
    assert response.hits[0].evidence.source_revision_id == "revision-web-ecv"


class QueryExecutor:
    def execute(self, sql, parameters, limits, context):
        del sql, parameters, limits, context
        return pa.table({"department_code": ["D11"], "demand_index": [1.7]})


class NotInvoked:
    def __getattr__(self, name: str) -> Any:
        raise AssertionError(f"unexpected service call: {name}")


class AgentModel:
    async def run(self, request, context, invoke_tool, schemas):
        del request, context, schemas
        envelope = await invoke_tool(
            "analytics_query",
            {
                "sql": ("SELECT department_code, demand_index FROM gold.territorial_profiles"),
                "parameters": {},
                "limits": {
                    "max_rows": 10,
                    "max_result_bytes": 10000,
                    "timeout_seconds": 5,
                    "max_threads": 1,
                    "memory_limit_mb": 128,
                },
            },
        )
        evidence_id = envelope.evidence[0].evidence_id
        return ModelRunReceipt(
            draft=AgentDraft(
                answer_markdown="El índice observado para D11 es 1.7.",
                claims=[
                    AgentClaim(
                        claim_id="claim-demand",
                        text="El índice observado para D11 es 1.7.",
                        claim_type="metric",
                        evidence_ids=[evidence_id],
                    )
                ],
                caveats=[],
                unresolved_questions=[],
            ),
            requests=1,
            input_tokens=100,
            output_tokens=30,
        )


@pytest.mark.anyio
async def test_agent_uses_safe_query_and_returns_same_run_evidence() -> None:
    query, _approved = _query_services(QueryExecutor())
    tools = AgentToolRegistry(
        ToolServices(
            catalog=NotInvoked(),
            documents=NotInvoked(),
            metrics=NotInvoked(),
            queries=query,
            reports=NotInvoked(),
        )
    )
    audit = RecordingAgentAuditRecorder()
    runner = AgentRunner(
        limits=AgentRuntimeLimits(
            model="fixture-model",
            max_turns=4,
            max_tool_calls=4,
            max_query_rows=25,
            request_timeout_seconds=5,
            max_run_cost_usd=Decimal("1"),
        ),
        model_runtime=AgentModel(),
        tools=tools,
        guardrail_factory=DeterministicAgentGuardrails,
        audit_factory=lambda _context: audit,
        cost_policy=TokenCostPolicy(
            input_per_million_usd=Decimal("1"),
            output_per_million_usd=Decimal("2"),
        ),
        clock=Clock(),
    )
    result = await runner.run(
        AgentRunRequest(
            question="Compare the approved territorial demand signal",
            locale="es-CO",
            purpose_code="decision_support",
            requested_output="analysis",
        ),
        AgentContext(
            agent_run_id="agent-e2e-1",
            principal_id="analyst-a",
            tenant_id="tenant-a",
            roles=["analyst"],
            purpose_code="decision_support",
            locale="es-CO",
            max_tool_calls=4,
            max_query_rows=25,
        ),
    )
    assert result.status == "completed"
    assert result.tool_call_count == 1
    assert len(result.evidence) == 1
    assert result.evidence[0].evidence_type == "query_execution"
    assert audit.tools[0].ok
