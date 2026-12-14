"""Fail-closed API process entrypoint used by the Compose image."""

from __future__ import annotations

import fcntl
import hashlib
import json
import os
import threading
from collections.abc import Mapping
from contextlib import contextmanager
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from cpdi_api import (
    RepeatedWorkService,
    ServingDependencies,
    build_runtime_services,
    create_app,
    create_internal_callback_app,
)
from cpdi_catalog_state import SQLiteCatalogState
from cpdi_config import load_api_settings, load_query_settings, load_storage_settings
from cpdi_contracts import (
    DependencyUnavailable,
    EvidenceRef,
    ReadContext,
    canonical_json_hash,
)
from cpdi_geography import (
    GEOGRAPHY_APPROVED_VIEWS,
    GEOGRAPHY_TABLE_CONTRACTS,
    DaneMarketProfileProvider,
    DivipolaReferenceLoader,
    GeographyReferenceService,
    GeometryService,
)
from cpdi_lakehouse import DuckLakeRuntime
from cpdi_metrics import (
    CURATED_DOMAIN_TABLE_CONTRACTS,
    METRIC_TABLE_CONTRACTS,
    P15_APPROVED_VIEWS,
    MetricExecutionOutput,
    MetricInputBinding,
    MetricRegistry,
    build_entity_read_service,
    production_metric_catalog,
)
from cpdi_object_store import (
    TENANT_DOCUMENT_PREFIX,
    LocalFilesystemObjectStore,
    PyArrowS3ObjectStore,
    ReportArtifactPurgeStore,
    TenantDocumentStore,
)
from cpdi_query import (
    LakeQueryExecutor,
    production_approved_query_registry,
)
from cpdi_reports import default_report_registry
from cpdi_search import SearchIndexReader, SearchSnapshotCache


class JsonLogger:
    def _write(self, level: str, event: str, **fields: Any) -> None:
        print(
            json.dumps(
                {
                    "timestamp": datetime.now(UTC).isoformat(),
                    "level": level,
                    "service": "api",
                    "component": "runtime",
                    "package_id": "P22",
                    "operation": event,
                    "status": fields.pop("status", "ok"),
                    **fields,
                },
                sort_keys=True,
                default=str,
            ),
            flush=True,
        )

    def info(self, event: str, **fields: Any) -> None:
        self._write("INFO", event, **fields)

    def debug(self, event: str, **fields: Any) -> None:
        self._write("DEBUG", event, **fields)

    def warning(self, event: str, **fields: Any) -> None:
        self._write("WARNING", event, **fields)

    def error(self, event: str, **fields: Any) -> None:
        self._write("ERROR", event, **fields)


class JsonlQueryAuditSink:
    """Append only safe P17 audit events; query values never enter the receipt."""

    def __init__(self, path: Path) -> None:
        self._path = path
        self._lock = threading.Lock()

    def record(self, event: Mapping[str, Any]) -> None:
        payload = json.dumps(dict(event), sort_keys=True, separators=(",", ":"), default=str)
        self._path.parent.mkdir(parents=True, exist_ok=True)
        with self._lock:
            descriptor = os.open(self._path, os.O_APPEND | os.O_CREAT | os.O_WRONLY, 0o600)
            try:
                os.write(descriptor, (payload + "\n").encode("utf-8"))
                os.fsync(descriptor)
            finally:
                os.close(descriptor)


class QueryAuditEvidenceResolver:
    """Resolve report evidence only from succeeded, tenant-scoped query receipts."""

    _MAX_SCAN_BYTES = 16 * 1024 * 1024

    def __init__(self, path: Path) -> None:
        self._path = path

    def resolve(self, evidence: EvidenceRef, context: ReadContext) -> bool:
        execution_id = str(evidence.object_id)
        if (
            evidence.evidence_type != "query_execution"
            or str(evidence.evidence_id) != f"evidence_query_{execution_id}"
            or not execution_id
        ):
            return False
        try:
            descriptor = self._path.stat()
            if self._path.is_symlink() or not self._path.is_file() or descriptor.st_size <= 0:
                return False
            with self._path.open("rb") as stream:
                offset = max(0, descriptor.st_size - self._MAX_SCAN_BYTES)
                stream.seek(offset)
                if offset:
                    stream.readline()
                lines = stream.readlines()
        except OSError:
            return False
        for raw in reversed(lines):
            try:
                event = json.loads(raw)
            except (UnicodeDecodeError, TypeError, ValueError, json.JSONDecodeError):
                continue
            if (
                isinstance(event, dict)
                and event.get("event_type") == "analytical_query"
                and event.get("status") == "succeeded"
                and event.get("query_execution_id") == execution_id
                and event.get("tenant_id") == context.tenant_id
            ):
                return True
        return False


class RuntimeClock:
    def now_utc(self) -> datetime:
        return datetime.now(UTC)


class RuntimeIds:
    def new_uuid(self) -> str:
        import uuid

        return str(uuid.uuid4())


def _read_entity_identifier_key() -> bytes | None:
    """Read the entity HMAC key only from a private, operator-mounted file."""

    raw_path = os.environ.get("ENTITY_IDENTIFIER_KEY_FILE", "").strip()
    if not raw_path:
        return None
    path = Path(raw_path)
    try:
        descriptor = path.stat()
        payload = path.read_bytes()
    except OSError:
        return None
    if (
        path.is_symlink()
        or not path.is_absolute()
        or not path.is_file()
        or descriptor.st_mode & 0o077
        or len(payload) < 16
        or len(payload) > 4096
        or not payload.strip()
    ):
        return None
    return payload.strip()


_ENTITY_GOLD_TABLES = ("gold.entity_current", "gold.entity_relationship")


def _entity_lineage_sql(table_name: str) -> str:
    # Keep each relation literal so this readiness probe cannot become a
    # caller-controlled SQL construction site.
    if table_name == "gold.entity_current":
        return """
            SELECT
                count(*) AS row_count,
                count(*) FILTER (
                    WHERE coalesce(array_length(source_revision_ids), 0) > 0
                      AND coalesce(array_length(source_asset_ids), 0) > 0
                ) AS lineage_count
            FROM gold.entity_current
        """.strip()
    if table_name == "gold.entity_relationship":
        return """
            SELECT
                count(*) AS row_count,
                count(*) FILTER (
                    WHERE coalesce(array_length(source_revision_ids), 0) > 0
                      AND coalesce(array_length(source_asset_ids), 0) > 0
                ) AS lineage_count
            FROM gold.entity_relationship
        """.strip()
    raise ValueError(f"Unsupported entity gold table: {table_name}")


def entity_gold_readiness_code(reader_factory: Any, identifier_key: bytes | None) -> str | None:
    """Return a safe reason when entity gold cannot be exposed by the API.

    P22 is the composition boundary that has both the private identifier key
    and the P06 reader factory.  The probe reads only snapshot aggregates and
    lineage counts; entity rows never leave the lake reader.
    """

    if not isinstance(identifier_key, bytes) or len(identifier_key) < 16:
        return "ENTITY_IDENTIFIER_KEY_NOT_CONFIGURED"
    try:
        with reader_factory.open(
            ReadContext(trace_id="api-entity-gold-readiness", purpose_code="release_activation"),
            purpose="query",
        ) as reader:
            if any(
                not callable(getattr(reader, method, None))
                for method in ("current_snapshot", "execute_arrow_bounded")
            ):
                return "ENTITY_GOLD_SNAPSHOT_UNAVAILABLE"
            snapshots = {
                table_name: reader.current_snapshot(table_name)
                for table_name in _ENTITY_GOLD_TABLES
            }
            for table_name, snapshot in snapshots.items():
                if snapshot.table_name != table_name:
                    return "ENTITY_GOLD_SNAPSHOT_UNAVAILABLE"
                if table_name == "gold.entity_current" and snapshot.row_count < 1:
                    return "ENTITY_GOLD_SNAPSHOT_UNAVAILABLE"
                if snapshot.row_count < 0:
                    return "ENTITY_GOLD_SNAPSHOT_UNAVAILABLE"
                result = reader.execute_arrow_bounded(
                    _entity_lineage_sql(table_name),
                    (),
                    timeout_seconds=2,
                )
                rows = result.to_pylist()
                if len(rows) != 1:
                    return "ENTITY_GOLD_SOURCE_LINEAGE_UNAVAILABLE"
                observed_rows = rows[0].get("row_count")
                lineage_rows = rows[0].get("lineage_count")
                # Both entity tables are contractually merge-mode. A snapshot
                # receipt reports rows written by the latest commit, while the
                # live table intentionally retains previously accepted
                # entities and relationships. The total must therefore cover
                # at least the latest commit, not equal it.
                if (
                    not isinstance(observed_rows, int)
                    or observed_rows < 0
                    or observed_rows < snapshot.row_count
                    or (table_name == "gold.entity_current" and observed_rows < 1)
                ):
                    return "ENTITY_GOLD_SNAPSHOT_UNAVAILABLE"
                if (
                    not isinstance(lineage_rows, int)
                    or lineage_rows < 0
                    or lineage_rows != observed_rows
                ):
                    return "ENTITY_GOLD_SOURCE_LINEAGE_UNAVAILABLE"
    except Exception:
        return "ENTITY_GOLD_SNAPSHOT_UNAVAILABLE"
    return None


def _geography_path() -> Path | None:
    configured = os.environ.get("CPDI_GEOGRAPHY_REFERENCE_PATH", "").strip()
    if configured:
        path = Path(configured)
        return path if (path.exists() and path.is_file()) or path.is_dir() else None
    here = Path(__file__).resolve()
    for parent in here.parents:
        candidate = parent / "releases" / "native_stack_r1" / "data" / "geography"
        if candidate.exists():
            return candidate
    return None


def _load_geography_reference() -> GeographyReferenceService | None:
    path = _geography_path()
    if path is None:
        return None
    paths = (path,) if path.is_file() else tuple(sorted(path.glob("divipola-*.json")))
    if not paths:
        return None
    loader = DivipolaReferenceLoader()
    bundles = tuple(loader.load_json(item) for item in paths)
    return GeographyReferenceService(
        [bundle.version for bundle in bundles],
        [unit for bundle in bundles for unit in bundle.units],
        identifiers=[item for bundle in bundles for item in bundle.identifiers],
        boundary_fingerprints={
            key: value for bundle in bundles for key, value in bundle.boundary_fingerprints.items()
        },
    )


def _dane_market_profile_path() -> Path | None:
    configured = os.environ.get("CPDI_DANE_MARKET_PROFILE_PATH", "").strip()
    if configured:
        candidate = Path(configured)
        return candidate if candidate.is_file() else None
    here = Path(__file__).resolve()
    for parent in here.parents:
        candidate = (
            parent
            / "releases"
            / "native_stack_r1"
            / "data"
            / "dane-decision-backbone-2026-09-04.json.gz"
        )
        if candidate.is_file():
            return candidate
    return None


def _load_dane_market_profile() -> DaneMarketProfileProvider | None:
    path = _dane_market_profile_path()
    return DaneMarketProfileProvider(path) if path is not None else None


def _unavailable_publisher(*_args: Any, **_kwargs: Any) -> Any:
    raise DependencyUnavailable(
        "A promoted geometry artifact publisher is not configured.",
        code="GEOGRAPHY_ARTIFACT_NOT_PROMOTED",
    )


_CURATED_CONTRACT_BY_ID = {
    str(contract.contract_id): contract for contract in CURATED_DOMAIN_TABLE_CONTRACTS
}


def _metric_source_evidence(
    reader_factory: Any,
    dependency: str,
    *,
    source_revision_id: str | None = None,
) -> tuple[Any, tuple[str, ...], tuple[str, ...]] | None:
    contract = _CURATED_CONTRACT_BY_ID.get(dependency)
    if contract is None:
        return None
    table_name = str(contract.table_name)
    try:
        with reader_factory.open(
            ReadContext(trace_id="metric-input-evidence", purpose_code="metric_plan"),
            purpose="metric",
        ) as reader:
            snapshot = reader.current_snapshot(table_name)
            sql = f"SELECT DISTINCT source_revision_id, quality_status FROM {table_name}"  # noqa: S608 - immutable P15 contract
            parameters: tuple[object, ...] = ()
            if source_revision_id is not None:
                sql += " WHERE source_revision_id = ?"
                parameters = (source_revision_id,)
            rows = reader.execute_arrow_bounded(
                sql,
                parameters,
                timeout_seconds=15,
            ).to_pylist()
    except Exception:
        return None
    revisions = tuple(
        sorted(
            {
                str(row["source_revision_id"])
                for row in rows
                if row.get("source_revision_id") is not None
            }
        )
    )
    statuses = tuple(
        sorted(
            {
                str(row["quality_status"]).strip().casefold()
                for row in rows
                if row.get("quality_status") is not None
            }
        )
    )
    if (
        snapshot.row_count < 1
        or not rows
        or not revisions
        or not statuses
        or not set(statuses).issubset({"pass", "warning"})
        or (source_revision_id is not None and set(revisions) != {source_revision_id})
    ):
        return None
    return snapshot, revisions, statuses


def _production_api_metric_registry(reader_factory: Any) -> MetricRegistry:
    """Expose a version only when its current gold evidence is executable."""

    catalog = production_metric_catalog()
    policies = dict(catalog.policies)
    for version in catalog.versions:
        if all(
            _metric_source_evidence(reader_factory, str(dependency)) is not None
            for dependency in version.source_dependencies
        ):
            version_id = str(version.metric_version_id)
            policies[version_id] = replace(
                policies[version_id],
                availability_status="available",
                availability_reason="Promoted gold snapshot and P13 quality evidence verified.",
            )
    return MetricRegistry(catalog.definitions, catalog.versions, policies)


def _metric_input_resolver(reader_factory: Any):
    def resolve(version: Any, parameters: Mapping[str, Any], _as_of: Any) -> MetricInputBinding:
        revision = str(parameters["source_revision_id"])
        snapshots: list[Any] = []
        statuses: set[str] = set()
        for dependency in version.source_dependencies:
            evidence = _metric_source_evidence(
                reader_factory,
                str(dependency),
                source_revision_id=revision,
            )
            if evidence is None:
                raise DependencyUnavailable(
                    "Metric source revision has no promoted gold evidence.",
                    code="METRIC_SOURCE_EVIDENCE_UNAVAILABLE",
                )
            snapshot, _revisions, observed_statuses = evidence
            snapshots.append(snapshot)
            statuses.update(observed_statuses)
        return MetricInputBinding(
            source_snapshots=tuple(snapshots),
            source_revision_ids=(revision,),
            geography_version_id=(
                str(parameters["geography_version_id"])
                if parameters.get("geography_version_id") is not None
                else None
            ),
            source_contract_ids=tuple(str(item) for item in version.source_dependencies),
            quality_statuses=tuple(sorted(statuses)),
        )

    return resolve


def _metric_query_executor(reader_factory: Any):
    lake_executor = LakeQueryExecutor(reader_factory)

    def execute(
        policy: Any, parameters: Mapping[str, Any], inputs: MetricInputBinding
    ) -> MetricExecutionOutput:
        ordered = (
            parameters["geography_version_id"],
            parameters["geography_code"],
            parameters["period_start"],
            parameters["period_end"],
            parameters["unit"],
            parameters["source_revision_id"],
        )
        table = lake_executor.execute(
            policy.normalized_query,
            ordered,
            policy.limits,
            ReadContext(trace_id="metric-execution", purpose_code="metric_run"),
        )
        execution_fingerprint = canonical_json_hash(
            {"query": policy.normalized_query, "parameters": dict(parameters)}
        )
        execution_id = hashlib.sha256(execution_fingerprint.encode()).hexdigest()[:32]
        evidence = tuple(
            EvidenceRef(
                evidence_id=f"metric-source-{canonical_json_hash(revision)[:32]}",
                evidence_type="source_revision",
                object_id=revision,
                source_revision_id=revision,
                label="PINNED_METRIC_INPUT",
                access_class="PUBLIC",
            )
            for revision in inputs.source_revision_ids
        )
        return MetricExecutionOutput(
            query_execution_id=f"metric-query-{execution_id}",
            table=table,
            evidence=evidence,
            bytes_processed=table.nbytes,
        )

    return execute


def compose_serving_dependencies(settings: Any, logger: JsonLogger) -> ServingDependencies:
    """Build the closed P22 bundle from producer-owned public interfaces."""

    clock = RuntimeClock()
    ids = RuntimeIds()
    query_settings = load_query_settings()
    lake = DuckLakeRuntime(
        query_settings.ducklake_catalog_path,
        settings.common.work_dir / "lake-data",
        table_contracts=(
            *GEOGRAPHY_TABLE_CONTRACTS,
            *METRIC_TABLE_CONTRACTS,
            *CURATED_DOMAIN_TABLE_CONTRACTS,
        ),
        approved_views=(
            *GEOGRAPHY_APPROVED_VIEWS,
            *P15_APPROVED_VIEWS,
        ),
        clock=clock,
        id_factory=ids,
        memory_limit_mb=query_settings.memory_limit_mb,
        threads=query_settings.max_threads,
        temporary_directory=query_settings.temporary_directory,
    )
    try:
        query_registry = production_approved_query_registry()
    except (OSError, ValueError):
        # A malformed producer registry must disable analytical queries rather
        # than make the process discover or execute an unvalidated surface.
        query_registry = None
        logger.warning(
            "api_serving_query_registry_not_composed",
            safe_code="APPROVED_QUERY_REGISTRY_INVALID",
        )
    geography = _load_geography_reference()
    profiles = None
    if geography is not None:
        dane_profile = None
        try:
            dane_profile = _load_dane_market_profile()
            if (
                dane_profile is not None
                and geography.get_version(dane_profile.geography_version_id).status != "current"
            ):
                raise DependencyUnavailable(
                    "DANE market profile geography version is not current.",
                    code="DANE_PROFILE_GEOGRAPHY_VERSION_INVALID",
                )
        except Exception as error:
            logger.warning(
                "api_dane_market_profile_not_composed",
                safe_code=(
                    error.to_error_detail().code
                    if isinstance(error, DependencyUnavailable)
                    else "DANE_PROFILE_ARTIFACT_INVALID"
                ),
            )
            dane_profile = None
        profiles = GeometryService(
            geography,
            lake.spatial,
            (),
            artifact_directory=settings.common.work_dir / "geography",
            publisher=_unavailable_publisher,
            metrics=dane_profile,
        )

    catalog = SQLiteCatalogState(
        settings.catalog_db_path,
        clock=clock,
        id_factory=ids,
        production=settings.common.environment == "production",
    )
    catalog.initialize()
    search_reader = SearchIndexReader(
        catalog,
        SearchSnapshotCache(settings.common.cache_dir / "search"),
    )

    if os.getenv("TRAZA_MANAGED_CHECKPOINT") == "1":
        from ops.runtime.checkpoint_store import stores

        object_store, report_purge_store, document_store = stores(settings.common.work_dir)
    else:
        object_store = None
        report_purge_store = None
        try:
            object_store = PyArrowS3ObjectStore(
                load_storage_settings(),
                production=settings.common.environment == "production",
            )
            report_purge_store = ReportArtifactPurgeStore(
                PyArrowS3ObjectStore(
                    load_storage_settings(),
                    production=settings.common.environment == "production",
                    purgeable_prefixes=("reports/",),
                )
            )
        except (OSError, ValueError):
            logger.warning(
                "api_serving_object_store_not_composed",
                safe_code="OBJECT_STORE_NOT_CONFIGURED",
            )

        document_store = compose_document_store(settings, logger)

    # P15's lake service is exposed only after runtime evidence proves that the
    # current gold snapshots, source lineage, and identifier key are usable.
    # The old CPDI_ENTITY_GOLD_READY flag is intentionally not a readiness
    # decision; the service itself still enforces the gold/review/evidence
    # predicates on every read.
    entity_service = None
    identifier_key = _read_entity_identifier_key()
    readiness_code = entity_gold_readiness_code(lake.reader_factory, identifier_key)
    if readiness_code is not None or identifier_key is None:
        logger.warning(
            "api_entity_service_not_composed",
            safe_code=readiness_code,
        )
    else:
        entity_service = build_entity_read_service(
            lake.reader_factory,
            identifier_key=identifier_key,
        )

    query_audit_path = settings.common.work_dir / "query-audit" / "events.jsonl"
    return ServingDependencies(
        lake_reader_factory=lake.reader_factory,
        approved_views=tuple(P15_APPROVED_VIEWS),
        approved_query_registry=query_registry,
        query_audit_sink=JsonlQueryAuditSink(query_audit_path),
        query_role_resolver=lambda context: tuple(context.roles),
        geography_reference=geography,
        geography_profiles=profiles,
        metric_registry=(
            _production_api_metric_registry(lake.reader_factory) if geography is not None else None
        ),
        metric_input_resolver=(
            _metric_input_resolver(lake.reader_factory) if geography is not None else None
        ),
        metric_query_executor=(
            _metric_query_executor(lake.reader_factory) if geography is not None else None
        ),
        search_reader=search_reader,
        entities=entity_service,
        report_object_store=object_store,
        report_evidence=(
            QueryAuditEvidenceResolver(query_audit_path) if object_store is not None else None
        ),
        report_templates=default_report_registry() if object_store is not None else None,
        report_workspace=settings.common.work_dir / "reports",
        document_object_store=document_store,
        report_purge_store=report_purge_store,
    )


def compose_document_store(settings: Any, logger: JsonLogger) -> TenantDocumentStore | None:
    """Tenant documents use a separate store instance allowed to purge only their prefix.

    Private object storage is required in production. Outside production an operator
    may point CPDI_DOCUMENT_STORE_LOCAL_ROOT at an owner-only local directory for
    development and acceptance; it is never used when production is configured.
    """
    production = settings.common.environment == "production"
    local_root = os.environ.get("CPDI_DOCUMENT_STORE_LOCAL_ROOT", "").strip()
    if local_root and not production:
        root = Path(local_root).resolve(strict=False)
        root.mkdir(mode=0o700, parents=True, exist_ok=True)
        store = LocalFilesystemObjectStore(
            root, bucket="local-documents", purgeable_prefixes=(TENANT_DOCUMENT_PREFIX,)
        )
        logger.warning("api_document_store_local", safe_code="DOCUMENT_STORE_LOCAL_NON_PRODUCTION")
        return TenantDocumentStore(store, bucket="local-documents")
    try:
        storage = load_storage_settings()
        store = PyArrowS3ObjectStore(
            storage, production=production, purgeable_prefixes=(TENANT_DOCUMENT_PREFIX,)
        )
        return TenantDocumentStore(store, bucket=storage.bucket)
    except (OSError, ValueError):
        logger.warning(
            "api_document_store_not_composed", safe_code="DOCUMENT_STORAGE_NOT_CONFIGURED"
        )
        return None


@contextmanager
def runtime_startup_lock(state_dir: Path):
    """Serialize trusted composition across the public/private API processes.

    SQLite serializes ordinary writes. This lock additionally protects startup
    sequences spanning migrations, catalog seeds and initial token publication.
    """
    state_dir.mkdir(parents=True, exist_ok=True)
    descriptor = os.open(state_dir / ".api-runtime.lock", os.O_CREAT | os.O_RDWR, 0o600)
    try:
        fcntl.flock(descriptor, fcntl.LOCK_EX)
        yield
    finally:
        fcntl.flock(descriptor, fcntl.LOCK_UN)
        os.close(descriptor)


def compose_runtime_services(settings, logger):
    clock = RuntimeClock()
    catalog = SQLiteCatalogState(
        settings.catalog_db_path,
        clock=clock,
        id_factory=RuntimeIds(),
        production=settings.common.environment == "production",
    )
    dependencies = compose_serving_dependencies(settings, logger)
    services = build_runtime_services(
        settings,
        logger,
        serving_dependencies=dependencies,
        defer_bootstrap=os.getenv("TRAZA_PREPARE") == "1",
    )
    from ops.runtime.r2_evidence_store import RemoteEvidenceStore

    remote_evidence = RemoteEvidenceStore.from_env()
    if os.environ.get("CPDI_DECISION_READS_ENABLED") == "true":
        from ops.runtime.decision_reads import DecisionReads
        from ops.runtime.selective_rollups import SelectiveRollupReader

        services = replace(
            services,
            decision_reads=DecisionReads(
                settings.common.state_dir / "decisions",
                remote_store=remote_evidence,
                rollup_reader=SelectiveRollupReader(settings.common.state_dir / "rollups"),
            ),
        )
    if os.environ.get("CPDI_BUYER_DISCOVERY_ENABLED") == "true":
        from ops.runtime.opportunity_reads import OpportunityReads
        from ops.runtime.source_drift import BuyerSchemaMonitor

        services.application_state.register_internal_service("source-monitor")

        services = replace(
            services,
            opportunity_reads=OpportunityReads(
                settings.common.state_dir / "buyer-discovery",
                scratch_root=settings.common.state_dir / "buyer-discovery-scratch",
                schema_monitor=BuyerSchemaMonitor(services.application_state),
                remote_store=remote_evidence,
            ),
        )
    if os.environ.get("CPDI_ORGANIZATION_READS_ENABLED") == "true":
        from ops.runtime.company_directory import CompanyDirectory
        from ops.runtime.organization_reads import OrganizationReads

        organization_reads = OrganizationReads(
            settings.common.state_dir / "organizations",
            remote_store=remote_evidence,
        )
        directory = CompanyDirectory(
            settings.common.state_dir / "company-directory", catalog=catalog
        )
        services = replace(
            services,
            organization_reads=organization_reads,
            company_directory=directory,
            repeated_work=RepeatedWorkService(
                services.application_state, organization_reads, company_directory=directory
            ),
        )
    if os.environ.get("CPDI_ONTOLOGY_COVERAGE_ENABLED") == "true":
        from ops.runtime.ontology_coverage import OntologyCoverage
        from ops.runtime.survey_briefs import SurveyBriefReads
        from ops.runtime.survey_reads import SurveyReads

        data_dir = Path(__file__).resolve().parents[2] / "releases/native_stack_r1/data"
        survey_reads = None
        survey_briefs = None
        if (data_dir / "survey-discovery" / "manifest.json").is_file():
            survey_reads = SurveyReads(data_dir)
            survey_briefs = SurveyBriefReads(survey_reads)
        else:
            logger.warning(
                "api_survey_reads_not_composed",
                safe_code="SURVEY_DISCOVERY_NOT_INSTALLED",
            )
        services = replace(
            services,
            ontology_coverage=OntologyCoverage(data_dir),
            survey_reads=survey_reads,
            survey_briefs=survey_briefs,
        )
    if geo_root := os.environ.get("CPDI_CITY_GEO_ROOT"):
        from cpdi_geography import CityGeoService
        from ops.runtime.geo_integrity import GeoIntegrityMonitor

        services.application_state.register_internal_service("source-monitor")

        # Read-only: the API never refreshes layers; the operator job publishes them.
        services = replace(
            services,
            city_geo=CityGeoService(
                Path(geo_root),
                scratch=settings.common.cache_dir / "geo-duckdb",
                integrity_observer=GeoIntegrityMonitor(services.application_state, clock),
            ),
        )
    from ops.runtime.directory_schema_probe import DirectorySchemaProbes
    from ops.runtime.source_generations import SourceGenerationService
    from ops.runtime.source_operations import SourceOperationsIndex

    # Operator evidence is derived from exactly the producers composed above.
    if services.company_directory is not None:
        services.application_state.register_internal_service("source-monitor")
    index = SourceOperationsIndex(
        organization_reads=services.organization_reads,
        company_directory=services.company_directory,
        directory_schema_probes=DirectorySchemaProbes(services.application_state, clock)
        if services.company_directory is not None
        else None,
        opportunity_reads=services.opportunity_reads,
        decision_reads=services.decision_reads,
        survey_reads=services.survey_reads,
        ontology_coverage=services.ontology_coverage,
        city_geo=services.city_geo,
        # The same composed geometry owner that serves profiles, when it holds DANE data.
        dane_profiles=dependencies.geography_profiles
        if dependencies.geography_profiles is not None
        and dependencies.geography_profiles.provider_artifact_sha256 is not None
        else None,
    )
    return replace(
        services,
        source_operations=index,
        source_generations=SourceGenerationService(
            services.application_state,
            catalog,
            settings.common.state_dir / "company-directory",
            index,
            clock,
        )
        if services.company_directory is not None
        else None,
    )


settings = load_api_settings()
logger = JsonLogger()
with runtime_startup_lock(settings.common.state_dir):
    services = compose_runtime_services(settings, logger)
# Distinct ASGI applications. Each uvicorn process binds exactly one object;
# creating both objects does not expose either one's routes on the other port.
app = create_app(settings, services)
internal_app = create_internal_callback_app(settings, services)
internal_app.state.commerce = app.state.commerce
