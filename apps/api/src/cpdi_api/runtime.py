"""Production API composition with real state, catalog and fail-closed optional domains."""

# pyright: reportAttributeAccessIssue=false

from __future__ import annotations

import json
import os
import threading
import time
import uuid
from collections.abc import Callable, Mapping
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from pydantic import SecretStr

from cpdi_api.activation import (
    P15_APPROVED_VIEWS_HASH,
    ActivationConfig,
    activated_domains,
    apply_domain_activation,
    load_activation_config,
)
from cpdi_api.models import ApiServices, ServingDependencies
from cpdi_api.services import StaticHealthService
from cpdi_app_state import SQLiteApplicationState
from cpdi_catalog_state import SQLiteCatalogQueryService, SQLiteCatalogState
from cpdi_contracts import (
    ContractViolation,
    CoverageBucket,
    CreateApiClientRequest,
    DependencyCheck,
    DependencyUnavailable,
    DiscoveredResource,
    HashRef,
    MutationContext,
    ReadContext,
    SourceDescriptor,
    canonical_json_hash,
)
from cpdi_metrics import MetricRegistry, MetricService, curated_domain_registry
from cpdi_quality import QualityReviewService
from cpdi_query import (
    ApprovedQueryService,
    LakeQueryExecutor,
    QueryService,
    SqlPolicy,
)
from cpdi_reports import (
    ClaimVerifier,
    JinjaReportRenderer,
    P05ReportStateGateway,
    PdfRenderer,
    ReportArtifactService,
    ReportDraftService,
    ReportInputBuilder,
    ReportReadService,
)
from cpdi_search import DocumentSearchService


class RuntimeClock:
    def now_utc(self) -> datetime:
        return datetime.now(UTC)


class RuntimeIds:
    def new_uuid(self) -> str:
        return str(uuid.uuid4())


class DisabledDomainService:
    """A deliberate typed boundary for domains that have no promoted release artifact."""

    def __init__(self, name: str, safe_code: str) -> None:
        self.name = name
        self.safe_code = safe_code

    def __getattr__(self, operation: str) -> Any:
        raise DependencyUnavailable(
            f"The {self.name} release artifact is not configured.",
            code=self.safe_code,
            details={"operation": operation},
        )


class DisabledObjectStore:
    def open_reader(self, _reference: Any) -> Any:
        raise DependencyUnavailable(
            "Report artifact storage is not configured.",
            code="REPORT_PIPELINE_NOT_PROMOTED",
        )


def _unconfigured_curated_source_loader(_context: Any) -> Mapping[str, Any]:
    """Keep P15 models registered without allowing API reads to build from raw input."""

    raise DependencyUnavailable(
        "Curated source revisions are not configured.",
        code="CURATED_SOURCE_REVISION_REQUIRED",
    )


def _require_methods(value: Any, methods: tuple[str, ...], *, code: str) -> Any:
    if value is None or any(not callable(getattr(value, method, None)) for method in methods):
        raise DependencyUnavailable(
            "A serving producer dependency is unavailable.",
            code=code,
        )
    return value


def _validated_views(dependencies: ServingDependencies) -> tuple[Any, ...]:
    views = dependencies.approved_views
    if not views:
        raise DependencyUnavailable(
            "No P15-approved gold views were supplied.",
            code="APPROVED_VIEWS_NOT_SUPPLIED",
        )
    if any(
        not item.view_name.startswith(("gold.", "report."))
        or any(token in item.view_name.casefold() for token in ("raw", "bronze", "external"))
        for item in views
    ):
        raise DependencyUnavailable(
            "Serving views include a raw or bronze relation.",
            code="APPROVED_VIEWS_RAW_FORBIDDEN",
        )
    actual_hash = canonical_json_hash([item.model_dump(mode="json") for item in views])
    if actual_hash != P15_APPROVED_VIEWS_HASH:
        raise DependencyUnavailable(
            "Supplied serving views do not match the P15 release registry.",
            code="APPROVED_VIEWS_HASH_MISMATCH",
        )
    reader_factory = _require_methods(
        dependencies.lake_reader_factory,
        ("open",),
        code="LAKE_READER_UNAVAILABLE",
    )
    required_views = {
        definition.allowed_view_names[0]
        for entry in dependencies.approved_query_registry.list_entries()
        if (definition := entry.definition) is not None
        and definition.source_readiness == "validated_source"
    }
    try:
        with reader_factory.open(
            ReadContext(trace_id="api-serving-views", purpose_code="release_activation"),
            purpose="query",
        ) as reader:
            _require_methods(reader, ("current_snapshot",), code="LAKE_READER_UNAVAILABLE")
            for view_name in sorted(required_views):
                snapshot = reader.current_snapshot(view_name)
                if snapshot.table_name != view_name or snapshot.row_count < 0:
                    raise DependencyUnavailable(
                        "A source-validated P15 Gold surface has no promoted snapshot.",
                        code="APPROVED_VIEW_SNAPSHOT_UNAVAILABLE",
                    )
    except ContractViolation:
        raise
    except Exception:
        raise DependencyUnavailable(
            "A P15-approved gold surface has no promoted snapshot.",
            code="APPROVED_VIEW_SNAPSHOT_UNAVAILABLE",
        ) from None
    return views


def _compose_serving_dependencies(
    candidate: ApiServices,
    dependencies: ServingDependencies,
    *,
    report_state: P05ReportStateGateway,
    clock: RuntimeClock,
    ids: RuntimeIds,
    logger: Any,
) -> ApiServices:
    """Build serving facades from the closed P22 dependency bundle.

    Each domain is composed independently.  A malformed or incomplete group
    is logged with a safe code and left on the typed disabled implementation;
    it cannot partially replace a public service.
    """

    query_service: QueryService | None = None
    if (
        dependencies.lake_reader_factory is not None
        and dependencies.approved_query_registry is not None
        and dependencies.query_audit_sink is not None
    ):
        try:
            views = _validated_views(dependencies)
            _require_methods(
                dependencies.lake_reader_factory, ("open",), code="LAKE_READER_UNAVAILABLE"
            )
            _require_methods(
                dependencies.approved_query_registry.query_registry,
                ("list",),
                code="APPROVED_QUERY_REGISTRY_INVALID",
            )
            _require_methods(
                dependencies.query_audit_sink, ("record",), code="QUERY_AUDIT_UNAVAILABLE"
            )
            query_service = QueryService(
                policy=SqlPolicy(),
                executor=LakeQueryExecutor(dependencies.lake_reader_factory),
                approved_views=views,
                audit_sink=dependencies.query_audit_sink,
                role_resolver=dependencies.query_role_resolver,
                id_factory=ids,
            )
            candidate = replace(candidate, queries=query_service)
        except Exception as error:
            logger.warning(
                "api_serving_query_not_composed",
                safe_code=(
                    error.to_error_detail().code
                    if isinstance(error, ContractViolation)
                    else "QUERY_SERVING_DEPENDENCY_INVALID"
                ),
            )

    if (
        dependencies.metric_registry is not None
        and dependencies.metric_input_resolver is not None
        and dependencies.metric_query_executor is not None
        and dependencies.geography_reference is not None
    ):
        try:
            _require_methods(
                dependencies.metric_registry,
                ("list", "registry_hash"),
                code="METRIC_REGISTRY_UNAVAILABLE",
            )
            _require_methods(
                dependencies.geography_reference,
                ("get_version", "get_unit_by_id", "search"),
                code="GEOGRAPHY_REFERENCE_UNAVAILABLE",
            )
            candidate = replace(
                candidate,
                metric_registry=dependencies.metric_registry,
                metrics=MetricService(
                    dependencies.metric_registry,
                    dependencies.metric_input_resolver,
                    dependencies.metric_query_executor,
                    geographies=dependencies.geography_reference,
                    observation_sink=dependencies.metric_observation_sink,
                ),
            )
        except Exception as error:
            logger.warning(
                "api_serving_metrics_not_composed",
                safe_code=(
                    error.to_error_detail().code
                    if isinstance(error, ContractViolation)
                    else "METRIC_SERVING_DEPENDENCY_INVALID"
                ),
            )

    if dependencies.entities is not None:
        try:
            candidate = replace(
                candidate,
                entities=_require_methods(
                    dependencies.entities,
                    ("search", "get", "relationships"),
                    code="ENTITY_SERVICE_UNAVAILABLE",
                ),
            )
        except Exception as error:
            logger.warning(
                "api_serving_entities_not_composed",
                safe_code=(
                    error.to_error_detail().code
                    if isinstance(error, ContractViolation)
                    else "ENTITY_SERVING_DEPENDENCY_INVALID"
                ),
            )

    if dependencies.geography_reference is not None and dependencies.geography_profiles is not None:
        try:
            candidate = replace(
                candidate,
                geographies=_require_methods(
                    dependencies.geography_reference,
                    ("search",),
                    code="GEOGRAPHY_REFERENCE_UNAVAILABLE",
                ),
                geometry=_require_methods(
                    dependencies.geography_profiles,
                    ("build_profile",),
                    code="GEOGRAPHY_PROFILE_UNAVAILABLE",
                ),
            )
        except Exception as error:
            logger.warning(
                "api_serving_geography_not_composed",
                safe_code=(
                    error.to_error_detail().code
                    if isinstance(error, ContractViolation)
                    else "GEOGRAPHY_SERVING_DEPENDENCY_INVALID"
                ),
            )

    if dependencies.search_reader is not None:
        try:
            candidate = replace(
                candidate,
                documents=DocumentSearchService(
                    _require_methods(
                        dependencies.search_reader,
                        ("open_current",),
                        code="SEARCH_SNAPSHOT_UNAVAILABLE",
                    ),
                    index_name=dependencies.search_index_name,
                ),
            )
        except Exception as error:
            logger.warning(
                "api_serving_search_not_composed",
                safe_code=(
                    error.to_error_detail().code
                    if isinstance(error, ContractViolation)
                    else "SEARCH_SERVING_DEPENDENCY_INVALID"
                ),
            )

    report_store = dependencies.report_object_store
    if report_store is not None:
        try:
            report_store = _require_methods(
                report_store,
                ("open_reader",),
                code="REPORT_OBJECT_STORE_UNAVAILABLE",
            )
            candidate = replace(candidate, reports=ReportReadService(report_state, report_store))
            if (
                query_service is not None
                and dependencies.approved_query_registry is not None
                and dependencies.report_evidence is not None
                and dependencies.report_templates is not None
                and dependencies.report_workspace is not None
            ):
                workspace = dependencies.report_workspace.resolve(strict=False)
                if workspace.is_symlink():
                    raise DependencyUnavailable(
                        "Report workspace is a symbolic link.", code="REPORT_WORKSPACE_INVALID"
                    )
                _require_methods(
                    report_store,
                    ("put_file",),
                    code="REPORT_OBJECT_STORE_WRITE_UNAVAILABLE",
                )
                _require_methods(
                    dependencies.report_evidence,
                    ("resolve",),
                    code="REPORT_EVIDENCE_UNAVAILABLE",
                )
                report_queries = ApprovedQueryService(
                    dependencies.approved_query_registry.query_registry,
                    query_service,
                )
                verifier = ClaimVerifier(dependencies.report_evidence)
                artifacts = ReportArtifactService(
                    report_store,
                    verifier,
                    clock=clock,
                    workspace=workspace,
                )
                candidate = replace(
                    candidate,
                    report_drafts=ReportDraftService(
                        registry=dependencies.report_templates,
                        input_builder=ReportInputBuilder(
                            dependencies.report_templates,
                            report_queries,
                            clock=clock,
                        ),
                        verifier=verifier,
                        html_renderer=JinjaReportRenderer(),
                        pdf_renderer=PdfRenderer(),
                        artifacts=artifacts,
                        state=report_state,
                        workspace=workspace,
                        id_factory=ids,
                    ),
                )
            else:
                logger.warning(
                    "api_serving_report_drafts_not_composed",
                    safe_code="REPORT_DRAFT_DEPENDENCIES_INCOMPLETE",
                )
        except Exception as error:
            logger.warning(
                "api_serving_reports_not_composed",
                safe_code=(
                    error.to_error_detail().code
                    if isinstance(error, ContractViolation)
                    else "REPORT_SERVING_DEPENDENCY_INVALID"
                ),
            )

    if dependencies.agent is not None:
        try:
            candidate = replace(
                candidate,
                agents=_require_methods(dependencies.agent, ("run",), code="AGENT_UNAVAILABLE"),
            )
        except Exception as error:
            logger.warning(
                "api_serving_agent_not_composed",
                safe_code=(
                    error.to_error_detail().code
                    if isinstance(error, ContractViolation)
                    else "AGENT_SERVING_DEPENDENCY_INVALID"
                ),
            )
    return candidate


class IntegrityContributor:
    def __init__(self, name: str, state: Any, clock: RuntimeClock) -> None:
        self.name = name
        self._state = state
        self._clock = clock
        self.critical_for_startup = True
        self.critical_for_readiness = True

    def check(self) -> DependencyCheck:
        result = self._state.integrity_check()
        return DependencyCheck(
            name=self.name,
            status="ok" if result.status == "pass" else "unavailable",
            safe_code=None if result.status == "pass" else "STATE_INTEGRITY_FAILED",
            checked_at=self._clock.now_utc(),
        )


class LakeReadContributor:
    """Readiness check for the promoted read-only DuckLake attachment."""

    name = "ducklake_read"
    critical_for_startup = False
    critical_for_readiness = True

    def __init__(self, reader_factory: Any, clock: RuntimeClock) -> None:
        self._reader_factory = reader_factory
        self._clock = clock

    def check(self) -> DependencyCheck:
        context = ReadContext.model_validate(
            {"trace_id": "health-ducklake-read", "purpose_code": "health_check"}
        )
        try:
            with self._reader_factory.open(context, purpose="query") as reader:
                result = reader.execute_arrow_bounded(
                    "SELECT 1 AS health_probe",
                    (),
                    timeout_seconds=2.0,
                )
            available = getattr(result, "num_rows", 0) == 1
        except Exception:
            available = False
        return DependencyCheck(
            name=self.name,
            status="ok" if available else "unavailable",
            safe_code=None if available else "DUCKLAKE_READ_UNAVAILABLE",
            checked_at=self._clock.now_utc(),
        )


class DisabledContributor:
    def __init__(self, name: str, safe_code: str, clock: RuntimeClock) -> None:
        self.name = name
        self.safe_code = safe_code
        self._clock = clock
        self.critical_for_startup = False
        self.critical_for_readiness = False

    def check(self) -> DependencyCheck:
        return DependencyCheck(
            name=self.name,
            status="disabled",
            safe_code=self.safe_code,
            checked_at=self._clock.now_utc(),
        )


class ActivatedContributor:
    """Health marker for a domain enabled by a verified promotion manifest."""

    def __init__(self, name: str, clock: RuntimeClock) -> None:
        self.name = name
        self._clock = clock
        self.critical_for_startup = False
        self.critical_for_readiness = False

    def check(self) -> DependencyCheck:
        return DependencyCheck(
            name=self.name,
            status="ok",
            safe_code=None,
            checked_at=self._clock.now_utc(),
        )


class Company360Contributor:
    """Feature health for the bounded, atomically materialized Company 360 read model."""

    name = "company_360"
    critical_for_startup = False
    critical_for_readiness = False
    _TABLES = (
        "gold.company_counterparty_entity_profiles",
        "gold.company_counterparty_entity_relationships",
        "gold.company_counterparty_financial_observations",
        "gold.company_counterparty_procurement_observations",
        "gold.company_counterparty_review_signals",
        "gold.company_counterparty_composite_lineage",
    )

    def __init__(self, reader_factory: Any, clock: RuntimeClock) -> None:
        self._reader_factory = reader_factory
        self._clock = clock

    def check(self) -> DependencyCheck:
        available = False
        try:
            with self._reader_factory.open(
                ReadContext(trace_id="health-company-360", purpose_code="health_check"),
                purpose="query",
            ) as reader:
                snapshots = {
                    table_name: reader.current_snapshot(table_name) for table_name in self._TABLES
                }
            available = (
                snapshots["gold.company_counterparty_entity_profiles"].row_count > 0
                and snapshots["gold.company_counterparty_composite_lineage"].row_count > 0
                and all(
                    snapshot.table_name == table_name and snapshot.row_count >= 0
                    for table_name, snapshot in snapshots.items()
                )
            )
        except Exception:
            available = False
        return DependencyCheck(
            name=self.name,
            status="ok" if available else "unavailable",
            safe_code=None if available else "COMPANY_360_GOLD_NOT_MATERIALIZED",
            checked_at=self._clock.now_utc(),
        )


class RefreshingContributor:
    """Cache expensive health checks and refresh one stale value off-request."""

    def __init__(
        self,
        delegate: Any,
        *,
        refresh_interval_seconds: float = 30.0,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        if refresh_interval_seconds <= 0:
            raise ValueError("HEALTH_REFRESH_INTERVAL_INVALID")
        self.name = delegate.name
        self.critical_for_startup = delegate.critical_for_startup
        self.critical_for_readiness = delegate.critical_for_readiness
        self._delegate = delegate
        self._refresh_interval_seconds = refresh_interval_seconds
        self._monotonic = monotonic
        self._lock = threading.Lock()
        self._cached: DependencyCheck | None = None
        self._checked_at = 0.0
        self._refreshing = False

    def _refresh(self) -> DependencyCheck:
        try:
            result = self._delegate.check()
            with self._lock:
                self._cached = result
                self._checked_at = self._monotonic()
            return result
        finally:
            with self._lock:
                self._refreshing = False

    def prime(self) -> RefreshingContributor:
        with self._lock:
            self._refreshing = True
        self._refresh()
        return self

    def check(self) -> DependencyCheck:
        now = self._monotonic()
        synchronous_fallback = False
        with self._lock:
            cached = self._cached
            fresh = cached is not None and now - self._checked_at < self._refresh_interval_seconds
            if fresh:
                return cached
            if self._refreshing:
                if cached is not None:
                    return cached
                synchronous_fallback = True
            else:
                self._refreshing = True
        if synchronous_fallback:
            return self._delegate.check()
        if cached is None:
            return self._refresh()
        threading.Thread(
            target=self._refresh,
            name=f"health-refresh-{self.name}",
            daemon=True,
        ).start()
        return cached


def _write_secret_once(path: Path, value: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    try:
        os.write(descriptor, value.encode("utf-8") + b"\n")
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def _bootstrap_application_state(
    state: SQLiteApplicationState,
    *,
    clock: RuntimeClock,
    token_path: Path,
) -> None:
    state.bootstrap_tenant("cpdi-default", "bootstrap-admin")
    state.register_internal_service("dagster-callback")
    state.register_internal_service("report-callback")
    if token_path.exists():
        token = token_path.read_text(encoding="utf-8").strip()
        context = ReadContext.model_validate({"trace_id": "runtime-token-check"})
        with state.read(context) as session:
            session.principals.resolve_bearer(SecretStr(token))
        return
    context = MutationContext.model_validate(
        {
            "trace_id": "runtime-bootstrap",
            "principal_id": "bootstrap-admin",
            "tenant_id": "cpdi-default",
            "purpose_code": "runtime_bootstrap",
            "idempotency_key": "runtime-bootstrap-api-client-v1",
        }
    )
    with state.write(context) as session:
        issued = session.principals.create_api_client(
            CreateApiClientRequest(
                tenant_id="cpdi-default",
                display_name="CPDI local pilot client",
                roles=["analyst", "reviewer", "data_steward"],
            ),
            context,
        )
        _write_secret_once(token_path, issued.bearer_token.get_secret_value())


def _seed_materialized_registry(
    state: SQLiteCatalogState,
    registry_path: Path,
    *,
    clock: RuntimeClock,
) -> int:
    registry = json.loads(registry_path.read_text(encoding="utf-8"))
    registry_hash = registry["registry_sha256"]
    source = SourceDescriptor.model_validate(
        {
            "source_system_id": "source-socrata-materialized",
            "code": "socrata_materialized",
            "display_name": "Verified Socrata materialization corpus",
            "source_kind": "socrata",
            "base_urls": ["https://www.datos.gov.co/"],
            "authoritative_scope": (
                "Hash-verified external bronze snapshots; labels remain untrusted"
            ),
            "default_access_class": "UNKNOWN_REVIEW_REQUIRED",
            "connector_version": "1.0.0",
            "supported_resource_kinds": ["dataset"],
        }
    )
    write_context = MutationContext.model_validate(
        {
            "trace_id": "runtime-corpus-seed",
            "principal_id": "bootstrap-admin",
            "purpose_code": "catalog_seed",
            "idempotency_key": f"registry-{registry_hash}",
        }
    )
    with state.write(write_context) as session:
        session.source_systems.upsert_descriptor(source)
    read_context = ReadContext.model_validate({"trace_id": "runtime-corpus-check"})
    with state.read(read_context) as session:
        latest = session.scans.latest_scan(source.source_system_id)
    if (
        latest is not None
        and latest.status == "completed"
        and latest.scanner_version == registry_hash
    ):
        return latest.classified_count

    with state.write(write_context) as session:
        scan = session.scans.begin_scan(source.source_system_id, registry_hash, clock.now_utc())
        for item in registry["datasets"]:
            metadata = {
                "trust_status": "untrusted_source_labels",
                "registry_sha256": registry_hash,
                "selection_rank": item["selection_rank"],
                "rows": item["rows"],
                "parquet_bytes": item["parquet_bytes"],
                "target_use_cases": item["target_use_cases"],
                "observed_capabilities": item["observed_capabilities"],
                "value_score": item["value_score"],
                "score_reasons": item["score_reasons"],
                "sensitivity_signal_present": item["sensitivity_signal_present"],
                "review_required": True,
                "auto_queryable": False,
                "public_api_exposed": False,
                "publisher_untrusted": item["publisher_untrusted"],
                "category_untrusted": item["category_untrusted"],
                "license_untrusted": item["license_untrusted"],
            }
            resource = DiscoveredResource.model_validate(
                {
                    "source_system_id": source.source_system_id,
                    "external_id": item["dataset_id"],
                    "canonical_url": f"https://www.datos.gov.co/d/{item['dataset_id']}",
                    "resource_kind": "dataset",
                    "title": item["title_untrusted"],
                    "parent_external_id": None,
                    "relation_type": None,
                    "source_metadata": metadata,
                    "access_hint": "UNKNOWN_REVIEW_REQUIRED",
                    "fingerprint": HashRef(hex_digest=item["snapshot_manifest_sha256"]),
                }
            )
            session.scans.record_observation(scan.scan_run_id, resource)
            session.assets.upsert_discovered(resource, scan.scan_run_id)
        count = len(registry["datasets"])
        session.scans.finish_scan(
            scan.scan_run_id,
            CoverageBucket(
                dimensions={"registry_sha256": registry_hash},
                discovered=count,
                classified=count,
                inaccessible=0,
                unresolved=0,
            ),
            clock.now_utc(),
        )
    return count


def build_runtime_services(
    settings: Any,
    logger: Any,
    *,
    serving_dependencies: ServingDependencies | None = None,
) -> ApiServices:
    """Compose API fields and optionally bind P22-supplied producer services."""

    clock = RuntimeClock()
    ids = RuntimeIds()
    application_state = SQLiteApplicationState(
        settings.app_db_path,
        clock=clock,
        id_factory=ids,
        pepper_file=settings.app_token_pepper_file,
        production=settings.common.environment == "production",
    )
    application_state.initialize()
    token_path = Path(
        os.environ.get(
            "CPDI_BOOTSTRAP_API_TOKEN_FILE",
            str(settings.common.state_dir / "bootstrap-api-token"),
        )
    ).resolve(strict=False)
    _bootstrap_application_state(application_state, clock=clock, token_path=token_path)

    catalog_state = SQLiteCatalogState(
        settings.catalog_db_path,
        clock=clock,
        id_factory=ids,
        production=settings.common.environment == "production",
    )
    catalog_state.initialize()
    registry_path = Path(
        os.environ.get(
            "CPDI_MATERIALIZED_REGISTRY_PATH",
            "/app/releases/native_stack_r1/data/materialized-socrata-registry.json",
        )
    ).resolve(strict=True)
    seeded = _seed_materialized_registry(catalog_state, registry_path, clock=clock)
    logger.info("materialized_registry_seeded", dataset_count=seeded)

    disabled_codes = {
        "document_search": "SEARCH_INDEX_NOT_PROMOTED",
        "geography_profiles": "GEOGRAPHY_ARTIFACT_NOT_PROMOTED",
        "metric_execution": "METRIC_ARTIFACT_NOT_PROMOTED",
        "analytical_query": "APPROVED_VIEWS_NOT_PROMOTED",
        "report_drafts": "REPORT_PIPELINE_NOT_PROMOTED",
        "agent": "AGENT_DISABLED",
    }
    disabled = {name: DisabledDomainService(name, code) for name, code in disabled_codes.items()}
    report_state = P05ReportStateGateway(application_state)
    reports = ReportReadService(
        report_state,
        DisabledObjectStore(),
    )
    candidate = ApiServices(
        catalog=SQLiteCatalogQueryService(catalog_state, clock=clock),
        application_state=application_state,
        quality=QualityReviewService(clock.now_utc),
        geographies=disabled["geography_profiles"],
        geometry=disabled["geography_profiles"],
        entities=DisabledDomainService("entities", "ENTITY_GOLD_NOT_READY"),
        metric_registry=MetricRegistry([], [], {}),
        metrics=disabled["metric_execution"],
        documents=disabled["document_search"],
        queries=disabled["analytical_query"],
        report_drafts=disabled["report_drafts"],
        reports=reports,
        agents=disabled["agent"],
        health=StaticHealthService(settings.common.release_id, clock),
        logger=logger,
    )
    # Construct the producer-owned P15 registry from its public factory.  The
    # source loader is deliberately unbound here: P21 supplies pinned source
    # revisions, while P20 only activates an already-composed read service.
    curated_registry = curated_domain_registry(_unconfigured_curated_source_loader)

    if serving_dependencies is not None:
        candidate = _compose_serving_dependencies(
            candidate,
            serving_dependencies,
            report_state=report_state,
            clock=clock,
            ids=ids,
            logger=logger,
        )

    try:
        activation = load_activation_config(settings.common.release_id)
    except ContractViolation as error:
        logger.warning(
            "api_activation_disabled",
            safe_code=error.to_error_detail().code,
        )
        activation = ActivationConfig.disabled(settings.common.release_id)

    active = activated_domains(
        candidate,
        activation,
        agent_enabled=settings.agent_enabled,
        curated_registry=curated_registry,
    )
    candidate = apply_domain_activation(
        candidate,
        activation,
        agent_enabled=settings.agent_enabled,
        curated_registry=curated_registry,
    )
    expensive_contributors: list[Any] = []
    if serving_dependencies is not None and serving_dependencies.lake_reader_factory is not None:
        if active.intersection({"analytical_query", "geography_profiles", "metric_execution"}):
            expensive_contributors.append(
                RefreshingContributor(
                    LakeReadContributor(serving_dependencies.lake_reader_factory, clock)
                ).prime()
            )
        expensive_contributors.append(
            RefreshingContributor(
                Company360Contributor(serving_dependencies.lake_reader_factory, clock)
            ).prime()
        )
    contributors = (
        IntegrityContributor("application_state", application_state, clock),
        IntegrityContributor("catalog_state", catalog_state, clock),
        *expensive_contributors,
        *(
            (ActivatedContributor("entities", clock),)
            if serving_dependencies is not None and serving_dependencies.entities is not None
            else (DisabledContributor("entities", "ENTITY_GOLD_NOT_READY", clock),)
        ),
        *(
            ActivatedContributor(name, clock)
            if name in active
            else DisabledContributor(name, code, clock)
            for name, code in disabled_codes.items()
        ),
    )
    return replace(
        candidate,
        health=StaticHealthService(settings.common.release_id, clock, contributors),
    )


__all__ = ["build_runtime_services"]
