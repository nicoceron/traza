"""Production API composition with real state, catalog and fail-closed optional domains."""

# pyright: reportAttributeAccessIssue=false

from __future__ import annotations

import gzip
import hashlib
import json
import math
import os
import threading
import time
import uuid
from collections import Counter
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
from cpdi_api.identity_configuration import load_customer_identity
from cpdi_api.models import ApiServices, ServingDependencies
from cpdi_api.services import StaticHealthService
from cpdi_api.webhook_delivery import load_webhook_service
from cpdi_app_state import SQLiteApplicationState
from cpdi_catalog_state import SQLiteCatalogQueryService, SQLiteCatalogState
from cpdi_contracts import (
    CatalogSearchRequest,
    ContractViolation,
    CoverageBucket,
    CreateApiClientRequest,
    DependencyCheck,
    DependencyUnavailable,
    DiscoveredResource,
    HashRef,
    MutationContext,
    NotFound,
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


LEGACY_SOCRATA_CATALOG_SOURCE_ID = "socrata-www-datos-gov-co"
CANONICAL_SOCRATA_CATALOG_SOURCE_ID = "source-socrata-materialized"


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
            from cpdi_reports import (
                ReportPublication,
                ReportRetentionService,
                RetainedReportService,
            )

            candidate = replace(
                candidate,
                reports=ReportReadService(report_state, report_store),
                report_views=RetainedReportService(candidate.application_state, report_store),
            )
            if dependencies.report_purge_store is not None:
                candidate = replace(
                    candidate,
                    report_retention=ReportRetentionService(
                        candidate.application_state,
                        dependencies.report_purge_store,
                        ReportPublication(candidate.application_state),
                        report_store,
                    ),
                )
            if dependencies.report_workspace is not None and callable(
                getattr(report_store, "put_file", None)
            ):
                from cpdi_reports import CaseReportExecution, CaseReportService

                candidate = replace(
                    candidate,
                    case_reports=CaseReportService(
                        candidate.application_state,
                        CaseReportExecution(
                            candidate.application_state,
                            report_store,
                            dependencies.report_workspace,
                            clock,
                        ),
                    ),
                )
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
                    publication=ReportPublication(candidate.application_state),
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
        self._full_check_done = False

    def check(self) -> DependencyCheck:
        quick_fn = getattr(self._state, "quick_integrity_check", None)
        if self._full_check_done and callable(quick_fn):
            result = quick_fn()
        else:
            result = self._state.integrity_check()
            self._full_check_done = True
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
    """Refresh expensive checks off-request with a bounded age for cached health."""

    def __init__(
        self,
        delegate: Any,
        *,
        refresh_interval_seconds: float = 30.0,
        max_staleness_seconds: float = 60.0,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        if not math.isfinite(refresh_interval_seconds) or refresh_interval_seconds <= 0:
            raise ValueError("HEALTH_REFRESH_INTERVAL_INVALID")
        if (
            not math.isfinite(max_staleness_seconds)
            or max_staleness_seconds < refresh_interval_seconds
        ):
            raise ValueError("HEALTH_MAX_STALENESS_INVALID")
        self.name = delegate.name
        self.critical_for_startup = delegate.critical_for_startup
        self.critical_for_readiness = delegate.critical_for_readiness
        self._delegate = delegate
        self._refresh_interval_seconds = refresh_interval_seconds
        self._max_staleness_seconds = max_staleness_seconds
        self._monotonic = monotonic
        self._lock = threading.Lock()
        self._cached: DependencyCheck | None = None
        self._checked_at = 0.0
        self._refreshing = False

    def _refresh(self) -> DependencyCheck:
        try:
            try:
                result = self._delegate.check()
            except Exception:
                result = self._unavailable("HEALTH_CHECK_FAILED")
            with self._lock:
                self._cached = result
                self._checked_at = self._monotonic()
            return result
        finally:
            with self._lock:
                self._refreshing = False

    def prime(self) -> RefreshingContributor:
        with self._lock:
            if self._refreshing:
                return self
            self._refreshing = True
        self._refresh()
        return self

    def _unavailable(self, code: str, cached: DependencyCheck | None = None) -> DependencyCheck:
        return DependencyCheck(
            name=self.name,
            status="unavailable",
            safe_code=code,
            checked_at=cached.checked_at if cached is not None else datetime.now(UTC),
        )

    def check(self) -> DependencyCheck:
        now = self._monotonic()
        with self._lock:
            cached = self._cached
            age = now - self._checked_at
            if cached is not None and 0 <= age < self._refresh_interval_seconds:
                return cached
            start_refresh = not self._refreshing
            if start_refresh:
                self._refreshing = True
        if start_refresh:
            try:
                threading.Thread(
                    target=self._refresh,
                    name=f"health-refresh-{self.name}",
                    daemon=True,
                ).start()
            except RuntimeError:
                result = self._unavailable("HEALTH_CHECK_FAILED")
                with self._lock:
                    self._refreshing = False
                    self._cached = result
                    self._checked_at = self._monotonic()
                return result
        if cached is None:
            return self._unavailable("HEALTH_CHECK_PENDING")
        if not 0 <= age < self._max_staleness_seconds:
            return self._unavailable("HEALTH_CHECK_STALE", cached)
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


def _backfill_review_queue(application_state: SQLiteApplicationState, logger: Any) -> None:
    """Trusted bounded projection upgrade, never invoked from request-time health."""
    for batch in range(10):
        context = MutationContext(
            trace_id="runtime-review-queue",
            principal_id="dagster-callback",
            purpose_code="review_queue_backfill",
            idempotency_key=f"runtime-review-queue-{batch}",
        )
        with application_state.write(context) as session:
            projection = session.review_queue.backfill(context, limit=100)
        if not projection.remaining:
            break
    logger.info("review_queue_projection_backfill", remaining=projection.remaining)


def _purge_expired_drafts(application_state: SQLiteApplicationState, logger: Any) -> None:
    """Trusted bounded deletion of expired private draft text at startup."""
    purged = 0
    for batch in range(10):
        context = MutationContext(
            trace_id="runtime-draft-purge",
            principal_id="dagster-callback",
            purpose_code="draft_expiry",
            idempotency_key=f"runtime-draft-purge-{batch}",
        )
        with application_state.write(context) as session:
            result = session.drafts.purge_expired(context, limit=100)
        purged += result.purged
        if not result.remaining:
            break
    logger.info("workspace_draft_expiry_purge", purged=purged, remaining=result.remaining)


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


def _sha256_path(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _active_asset_ids(session: Any, source_system_id: str) -> set[Any]:
    """Collect active assets before a replacement scan so withdrawals stay explicit."""

    active: set[Any] = set()
    cursor: str | None = None
    while True:
        page = session.assets.search(
            CatalogSearchRequest(
                query="",
                source_system_ids=[source_system_id],
                statuses=["active"],
                limit=100,
                cursor=cursor,
            )
        )
        active.update(item.asset_id for item in page.items)
        cursor = page.next_cursor
        if cursor is None:
            return active


def _load_socrata_public_manifest(path: Path) -> tuple[dict[str, Any], Path]:
    manifest = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(manifest, dict):
        raise ContractViolation(
            "Socrata public metadata manifest is not an object.",
            code="SOCRATA_PUBLIC_MANIFEST_INVALID",
        )
    required = {
        "contract_version",
        "source",
        "assets",
        "evidence",
        "counts",
        "invariants",
        "registry_sha256",
    }
    if not required.issubset(manifest):
        raise ContractViolation(
            "Socrata public metadata manifest is incomplete.",
            code="SOCRATA_PUBLIC_MANIFEST_INVALID",
        )
    stable_core = {key: manifest[key] for key in required if key != "registry_sha256"}
    if canonical_json_hash(stable_core) != manifest["registry_sha256"]:
        raise ContractViolation(
            "Socrata public metadata manifest hash does not match its contents.",
            code="SOCRATA_PUBLIC_MANIFEST_HASH_MISMATCH",
        )
    assets = manifest["assets"]
    counts = manifest["counts"]
    invariants = manifest["invariants"]
    if not all(isinstance(item, Mapping) for item in (assets, counts, invariants)):
        raise ContractViolation(
            "Socrata public metadata manifest sections are invalid.",
            code="SOCRATA_PUBLIC_MANIFEST_INVALID",
        )
    records = assets.get("records")
    if (
        not isinstance(records, int)
        or records <= 0
        or counts.get("datasets") != records
        or counts.get("metadata_records") != records
        or counts.get("exact_counts") != records
        or counts.get("metadata_gaps") != 0
        or counts.get("exact_count_gaps") != 0
        or invariants.get("sample_rows_included") is not False
        or invariants.get("value_profiles_retained") is not False
        or invariants.get("account_contact_fields_retained") is not False
        or invariants.get("metadata_bounds_fail_closed") is not True
        or invariants.get("all_review_required") is not True
        or invariants.get("all_auto_queryable_false") is not True
        or invariants.get("all_materialization_tier_zero") is not True
    ):
        raise ContractViolation(
            "Socrata public metadata manifest violates the serving policy.",
            code="SOCRATA_PUBLIC_MANIFEST_POLICY_VIOLATION",
        )
    asset_name = assets.get("path")
    if not isinstance(asset_name, str) or Path(asset_name).name != asset_name:
        raise ContractViolation(
            "Socrata public metadata registry path is invalid.",
            code="SOCRATA_PUBLIC_REGISTRY_PATH_INVALID",
        )
    registry_path = (path.parent / asset_name).resolve(strict=True)
    if registry_path.parent != path.parent.resolve(strict=True):
        raise ContractViolation(
            "Socrata public metadata registry escaped its manifest directory.",
            code="SOCRATA_PUBLIC_REGISTRY_PATH_INVALID",
        )
    if _sha256_path(registry_path) != assets.get("sha256"):
        raise ContractViolation(
            "Socrata public metadata registry hash does not match its manifest.",
            code="SOCRATA_PUBLIC_REGISTRY_HASH_MISMATCH",
        )
    return manifest, registry_path


def _seed_socrata_public_metadata_registry(
    state: SQLiteCatalogState,
    manifest_path: Path,
    *,
    clock: RuntimeClock,
) -> int:
    """Stream the complete safe Socrata catalog into P04 without retaining rows."""

    manifest, registry_path = _load_socrata_public_manifest(manifest_path)
    registry_hash = str(manifest["registry_sha256"])
    source = SourceDescriptor.model_validate(manifest["source"])
    write_context = MutationContext.model_validate(
        {
            "trace_id": "runtime-socrata-public-seed",
            "principal_id": "bootstrap-admin",
            "purpose_code": "catalog_seed",
            "idempotency_key": f"socrata-public-registry-{registry_hash}",
        }
    )
    with state.write(write_context) as session:
        session.source_systems.upsert_descriptor(source)
    read_context = ReadContext.model_validate({"trace_id": "runtime-socrata-public-check"})
    with state.read(read_context) as session:
        latest = session.scans.latest_scan(source.source_system_id)
    if (
        latest is not None
        and latest.status == "completed"
        and latest.scanner_version == registry_hash
    ):
        return latest.classified_count

    expected_records = int(manifest["assets"]["records"])
    expected_row_count_sum = int(manifest["counts"]["exact_row_count_sum"])
    expected_materialized = int(manifest["counts"]["materialized_snapshots"])
    observed_ids: set[str] = set()
    observed_row_count_sum = 0
    observed_materialized = 0
    with state.write(write_context) as session:
        scan = session.scans.begin_scan(source.source_system_id, registry_hash, clock.now_utc())
        missing = _active_asset_ids(session, str(source.source_system_id))
        with gzip.open(registry_path, "rt", encoding="utf-8") as handle:
            for ordinal, line in enumerate(handle, start=1):
                try:
                    item = json.loads(line)
                except json.JSONDecodeError as error:
                    raise ContractViolation(
                        "Socrata public metadata registry contains invalid JSONL.",
                        code="SOCRATA_PUBLIC_REGISTRY_INVALID",
                        details={"ordinal": ordinal},
                    ) from error
                if not isinstance(item, dict):
                    raise ContractViolation(
                        "Socrata public metadata registry record is not an object.",
                        code="SOCRATA_PUBLIC_REGISTRY_INVALID",
                        details={"ordinal": ordinal},
                    )
                metadata = item.get("source_metadata")
                external_id = item.get("external_id")
                if (
                    item.get("source_system_id") != str(source.source_system_id)
                    or not isinstance(external_id, str)
                    or not external_id
                    or external_id in observed_ids
                    or item.get("materialization_tier") != 0
                    or item.get("review_required") is not True
                    or item.get("auto_queryable") is not False
                    or item.get("access_class") != "PUBLIC_METADATA"
                    or not isinstance(metadata, dict)
                    or metadata.get("review_required") is not True
                    or metadata.get("auto_queryable") is not False
                    or metadata.get("countability") != "countable"
                    or metadata.get("count_status") != "exact"
                    or metadata.get("raw_rows_retained") is not False
                    or metadata.get("raw_pii_retained") is not False
                    or metadata.get("value_profiles_retained") is not False
                ):
                    raise ContractViolation(
                        "Socrata public metadata registry record violates serving policy.",
                        code="SOCRATA_PUBLIC_REGISTRY_POLICY_VIOLATION",
                        details={"ordinal": ordinal},
                    )
                exact_count = metadata.get("exact_count")
                materialization = metadata.get("materialized_snapshot")
                if (
                    not isinstance(exact_count, int)
                    or isinstance(exact_count, bool)
                    or exact_count < 0
                    or not isinstance(materialization, dict)
                    or not isinstance(materialization.get("available"), bool)
                ):
                    raise ContractViolation(
                        "Socrata public metadata registry evidence is invalid.",
                        code="SOCRATA_PUBLIC_REGISTRY_EVIDENCE_INVALID",
                        details={"ordinal": ordinal},
                    )
                observed_ids.add(external_id)
                observed_row_count_sum += exact_count
                observed_materialized += int(materialization["available"])
                metadata["socrata_public_registry_sha256"] = registry_hash
                metadata["materialization_tier"] = 0
                resource = DiscoveredResource.model_validate(
                    {
                        "source_system_id": source.source_system_id,
                        "external_id": external_id,
                        "canonical_url": item["canonical_url"],
                        "resource_kind": item["resource_kind"],
                        "title": item.get("title_untrusted"),
                        "parent_external_id": None,
                        "relation_type": None,
                        "source_metadata": metadata,
                        "access_hint": item["access_class"],
                        "fingerprint": HashRef(hex_digest=item["fingerprint_sha256"]),
                    }
                )
                session.scans.record_observation(scan.scan_run_id, resource)
                asset = session.assets.upsert_discovered(resource, scan.scan_run_id)
                missing.discard(asset.asset_id)
        observed_records = len(observed_ids)
        if (
            observed_records != expected_records
            or observed_row_count_sum != expected_row_count_sum
            or observed_materialized != expected_materialized
        ):
            raise ContractViolation(
                "Socrata public metadata registry does not reconcile to its manifest.",
                code="SOCRATA_PUBLIC_REGISTRY_RECONCILIATION_FAILED",
            )
        for asset_id in sorted(missing, key=str):
            session.assets.mark_missing(asset_id, scan.scan_run_id)
        session.scans.finish_scan(
            scan.scan_run_id,
            CoverageBucket(
                dimensions={
                    "registry_sha256": registry_hash,
                    "materialization": "metadata_only_on_demand_rows",
                    "exact_counts": str(observed_records),
                },
                discovered=observed_records,
                classified=observed_records,
                inaccessible=0,
                unresolved=0,
            ),
            clock.now_utc(),
        )
    return observed_records


def _reconcile_legacy_socrata_catalog_aliases(state: SQLiteCatalogState) -> dict[str, int]:
    """Supersede exact canonical-URL aliases without deleting historical evidence."""

    context = MutationContext.model_validate(
        {
            "trace_id": "runtime-socrata-canonical-reconciliation",
            "principal_id": "bootstrap-admin",
            "purpose_code": "catalog_reconciliation",
            "idempotency_key": "socrata-canonical-url-alias-reconciliation-v1",
        }
    )
    read_context = ReadContext.model_validate({"trace_id": "runtime-socrata-legacy-source-check"})
    with state.read(read_context) as session:
        try:
            session.source_systems.get(LEGACY_SOCRATA_CATALOG_SOURCE_ID)
        except NotFound:
            return {"superseded": 0, "missing": 0}
    with state.write(context) as session:
        return session.assets.reconcile_canonical_assets(
            LEGACY_SOCRATA_CATALOG_SOURCE_ID,
            CANONICAL_SOCRATA_CATALOG_SOURCE_ID,
            "EXACT_CANONICAL_URL_ALIAS",
            ["native_dataset"],
        )


def _load_external_metadata_manifest(path: Path) -> tuple[dict[str, Any], Path]:
    manifest = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(manifest, dict):
        raise ContractViolation(
            "External metadata manifest is not an object.",
            code="EXTERNAL_METADATA_MANIFEST_INVALID",
        )
    core_keys = {
        "contract_version",
        "sources",
        "assets",
        "errors",
        "evidence",
        "counts",
        "invariants",
    }
    if not core_keys.issubset(manifest) or "registry_sha256" not in manifest:
        raise ContractViolation(
            "External metadata manifest is incomplete.",
            code="EXTERNAL_METADATA_MANIFEST_INVALID",
        )
    stable_core = {key: manifest[key] for key in core_keys}
    if canonical_json_hash(stable_core) != manifest["registry_sha256"]:
        raise ContractViolation(
            "External metadata manifest hash does not match its contents.",
            code="EXTERNAL_METADATA_MANIFEST_HASH_MISMATCH",
        )
    sources = manifest["sources"]
    assets = manifest["assets"]
    errors = manifest["errors"]
    counts = manifest["counts"]
    invariants = manifest["invariants"]
    if (
        not isinstance(sources, list)
        or not isinstance(assets, Mapping)
        or not isinstance(errors, Mapping)
        or not isinstance(counts, Mapping)
        or not isinstance(invariants, Mapping)
        or counts.get("sources") != len(sources)
        or counts.get("assets") != assets.get("records")
        or not isinstance(counts.get("by_source"), Mapping)
        or sum(counts["by_source"].values()) != counts.get("assets")
        or invariants.get("metadata_only") is not True
        or invariants.get("raw_rows_retained") is not False
        or invariants.get("raw_pii_retained") is not False
        or invariants.get("all_review_required") is not True
        or invariants.get("all_auto_queryable_false") is not True
        or invariants.get("all_materialization_tier_zero") is not True
    ):
        raise ContractViolation(
            "External metadata manifest violates the serving policy.",
            code="EXTERNAL_METADATA_MANIFEST_POLICY_VIOLATION",
        )
    asset_name = assets.get("path")
    if not isinstance(asset_name, str) or Path(asset_name).name != asset_name:
        raise ContractViolation(
            "External metadata registry path is invalid.",
            code="EXTERNAL_METADATA_REGISTRY_PATH_INVALID",
        )
    registry_path = (path.parent / asset_name).resolve(strict=True)
    if registry_path.parent != path.parent.resolve(strict=True):
        raise ContractViolation(
            "External metadata registry escaped its manifest directory.",
            code="EXTERNAL_METADATA_REGISTRY_PATH_INVALID",
        )
    if _sha256_path(registry_path) != assets.get("sha256"):
        raise ContractViolation(
            "External metadata registry hash does not match its manifest.",
            code="EXTERNAL_METADATA_REGISTRY_HASH_MISMATCH",
        )
    error_name = errors.get("path")
    if not isinstance(error_name, str) or Path(error_name).name != error_name:
        raise ContractViolation(
            "External metadata error-ledger path is invalid.",
            code="EXTERNAL_METADATA_ERROR_LEDGER_PATH_INVALID",
        )
    error_path = (path.parent / error_name).resolve(strict=True)
    if error_path.parent != path.parent.resolve(strict=True):
        raise ContractViolation(
            "External metadata error ledger escaped its manifest directory.",
            code="EXTERNAL_METADATA_ERROR_LEDGER_PATH_INVALID",
        )
    if _sha256_path(error_path) != errors.get("sha256"):
        raise ContractViolation(
            "External metadata error ledger hash does not match its manifest.",
            code="EXTERNAL_METADATA_ERROR_LEDGER_HASH_MISMATCH",
        )
    return manifest, registry_path


def _seed_external_metadata_manifest(
    state: SQLiteCatalogState,
    manifest_path: Path,
    *,
    clock: RuntimeClock,
) -> dict[str, int]:
    """Stream the external metadata frontier into P04 without holding it in RAM."""

    manifest, registry_path = _load_external_metadata_manifest(manifest_path)
    registry_hash = str(manifest["registry_sha256"])
    descriptors = {
        str(source.source_system_id): source
        for item in manifest["sources"]
        for source in [SourceDescriptor.model_validate(item)]
    }
    expected = {str(key): int(value) for key, value in manifest["counts"]["by_source"].items()}
    if set(descriptors) != set(expected):
        raise ContractViolation(
            "External metadata source counts do not match its descriptors.",
            code="EXTERNAL_METADATA_MANIFEST_SOURCE_MISMATCH",
        )
    write_context = MutationContext.model_validate(
        {
            "trace_id": "runtime-external-metadata-stream-seed",
            "principal_id": "bootstrap-admin",
            "purpose_code": "catalog_seed",
            "idempotency_key": f"external-metadata-manifest-{registry_hash}",
        }
    )
    with state.write(write_context) as session:
        for source in descriptors.values():
            session.source_systems.upsert_descriptor(source)

    pending: dict[str, str] = {}
    for source_id in descriptors:
        scanner_version = canonical_json_hash([registry_hash, source_id])
        read_context = ReadContext.model_validate(
            {"trace_id": f"runtime-external-metadata-stream-check-{source_id}"}
        )
        with state.read(read_context) as session:
            latest = session.scans.latest_scan(source_id)
        if (
            latest is None
            or latest.status != "completed"
            or latest.scanner_version != scanner_version
        ):
            pending[source_id] = scanner_version
    if not pending:
        return expected

    observed: Counter[str] = Counter()
    identities: set[tuple[str, str]] = set()
    with state.write(write_context) as session:
        scans = {
            source_id: session.scans.begin_scan(source_id, scanner_version, clock.now_utc())
            for source_id, scanner_version in pending.items()
        }
        missing = {source_id: _active_asset_ids(session, source_id) for source_id in pending}
        with gzip.open(registry_path, "rt", encoding="utf-8") as handle:
            for ordinal, line in enumerate(handle, start=1):
                try:
                    item = json.loads(line)
                except json.JSONDecodeError as error:
                    raise ContractViolation(
                        "External metadata registry contains invalid JSONL.",
                        code="EXTERNAL_METADATA_REGISTRY_INVALID",
                        details={"ordinal": ordinal},
                    ) from error
                if not isinstance(item, dict):
                    raise ContractViolation(
                        "External metadata registry record is not an object.",
                        code="EXTERNAL_METADATA_REGISTRY_INVALID",
                        details={"ordinal": ordinal},
                    )
                source_id = str(item.get("source_system_id") or "")
                external_id = str(item.get("external_id") or "")
                identity = (source_id, external_id)
                metadata = item.get("source_metadata")
                if (
                    source_id not in descriptors
                    or not external_id
                    or identity in identities
                    or item.get("materialization_tier") != 0
                    or item.get("review_required") is not True
                    or item.get("auto_queryable") is not False
                    or not isinstance(metadata, dict)
                    or metadata.get("review_required", True) is not True
                    or metadata.get("auto_queryable", False) is not False
                    or metadata.get("countability") != "non_countable"
                    or metadata.get("exact_count") is not None
                    or metadata.get("raw_rows_retained") is not False
                    or metadata.get("raw_pii_retained") is not False
                ):
                    raise ContractViolation(
                        "External metadata registry record violates serving policy.",
                        code="EXTERNAL_METADATA_REGISTRY_POLICY_VIOLATION",
                        details={"ordinal": ordinal},
                    )
                identities.add(identity)
                observed[source_id] += 1
                if source_id not in pending:
                    continue
                metadata["external_metadata_registry_sha256"] = registry_hash
                metadata["review_required"] = True
                metadata["auto_queryable"] = False
                metadata["materialization_tier"] = 0
                resource = DiscoveredResource.model_validate(
                    {
                        "source_system_id": source_id,
                        "external_id": external_id,
                        "canonical_url": item["canonical_url"],
                        "resource_kind": item["resource_kind"],
                        "title": item.get("title_untrusted"),
                        "parent_external_id": None,
                        "relation_type": None,
                        "source_metadata": metadata,
                        "access_hint": item["access_class"],
                        "fingerprint": HashRef(hex_digest=item["fingerprint_sha256"]),
                    }
                )
                scan = scans[source_id]
                session.scans.record_observation(scan.scan_run_id, resource)
                asset = session.assets.upsert_discovered(resource, scan.scan_run_id)
                missing[source_id].discard(asset.asset_id)
        if dict(observed) != expected or len(identities) != int(manifest["counts"]["assets"]):
            raise ContractViolation(
                "External metadata registry does not reconcile to its manifest.",
                code="EXTERNAL_METADATA_REGISTRY_RECONCILIATION_FAILED",
            )
        for source_id, scan in scans.items():
            count = expected[source_id]
            for asset_id in sorted(missing[source_id], key=str):
                session.assets.mark_missing(asset_id, scan.scan_run_id)
            session.scans.finish_scan(
                scan.scan_run_id,
                CoverageBucket(
                    dimensions={
                        "registry_sha256": registry_hash,
                        "materialization": "metadata_only",
                    },
                    discovered=count,
                    classified=count,
                    inaccessible=0,
                    unresolved=0,
                ),
                clock.now_utc(),
            )
    return expected


def bootstrap_runtime_database(
    application_state: SQLiteApplicationState, settings: Any, logger: Any, clock: RuntimeClock
) -> None:
    """Create process-local credentials and run startup work on the serving snapshot."""
    token_path = Path(
        os.environ.get(
            "CPDI_BOOTSTRAP_API_TOKEN_FILE",
            str(settings.common.state_dir / "bootstrap-api-token"),
        )
    ).resolve(strict=False)
    _bootstrap_application_state(application_state, clock=clock, token_path=token_path)
    _backfill_review_queue(application_state, logger)
    _purge_expired_drafts(application_state, logger)


def build_runtime_services(
    settings: Any,
    logger: Any,
    *,
    serving_dependencies: ServingDependencies | None = None,
    defer_bootstrap: bool = False,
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
    if not defer_bootstrap:
        bootstrap_runtime_database(application_state, settings, logger, clock)

    catalog_state = SQLiteCatalogState(
        settings.catalog_db_path,
        clock=clock,
        id_factory=ids,
        production=settings.common.environment == "production",
    )
    catalog_state.initialize()
    configured_socrata_manifest = os.environ.get("CPDI_SOCRATA_PUBLIC_METADATA_MANIFEST_PATH")
    socrata_manifest_path = Path(
        configured_socrata_manifest
        or "/app/releases/native_stack_r1/data/socrata-public-metadata-manifest.json"
    ).resolve(strict=False)
    if socrata_manifest_path.is_file():
        seeded = _seed_socrata_public_metadata_registry(
            catalog_state,
            socrata_manifest_path,
            clock=clock,
        )
        logger.info("socrata_public_metadata_registry_seeded", dataset_count=seeded)
        alias_reconciliation = _reconcile_legacy_socrata_catalog_aliases(catalog_state)
        logger.info(
            "legacy_socrata_catalog_aliases_reconciled",
            superseded_count=alias_reconciliation["superseded"],
            missing_count=alias_reconciliation["missing"],
        )
    elif configured_socrata_manifest:
        raise DependencyUnavailable(
            "Configured Socrata public metadata manifest does not exist.",
            code="SOCRATA_PUBLIC_MANIFEST_NOT_FOUND",
        )
    else:
        registry_path = Path(
            os.environ.get(
                "CPDI_MATERIALIZED_REGISTRY_PATH",
                "/app/releases/native_stack_r1/data/materialized-socrata-registry.json",
            )
        ).resolve(strict=True)
        seeded = _seed_materialized_registry(catalog_state, registry_path, clock=clock)
        logger.warning(
            "legacy_materialized_registry_seeded",
            dataset_count=seeded,
            reason="socrata_public_metadata_manifest_not_configured",
        )

    configured_external_manifest = os.environ.get("CPDI_EXTERNAL_METADATA_MANIFEST_PATH")
    external_manifest_path = Path(
        configured_external_manifest
        or "/app/releases/native_stack_r1/data/external-metadata-manifest.json"
    ).resolve(strict=False)
    if external_manifest_path.is_file():
        external_seeded = _seed_external_metadata_manifest(
            catalog_state,
            external_manifest_path,
            clock=clock,
        )
        logger.info(
            "external_metadata_manifest_seeded",
            dataset_count=sum(external_seeded.values()),
            sources=external_seeded,
        )
    elif configured_external_manifest:
        raise DependencyUnavailable(
            "Configured external metadata manifest does not exist.",
            code="EXTERNAL_METADATA_MANIFEST_NOT_FOUND",
        )
    else:
        logger.warning(
            "external_metadata_manifest_not_configured",
            path=str(external_manifest_path),
        )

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
        customer_identity=load_customer_identity(),
        webhooks=load_webhook_service(application_state),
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
                    LakeReadContributor(serving_dependencies.lake_reader_factory, clock),
                    refresh_interval_seconds=300.0,
                    max_staleness_seconds=600.0,
                ).prime()
            )
        expensive_contributors.append(
            RefreshingContributor(
                Company360Contributor(serving_dependencies.lake_reader_factory, clock),
                refresh_interval_seconds=300.0,
                max_staleness_seconds=600.0,
            ).prime()
        )
    contributors = (
        RefreshingContributor(
            IntegrityContributor("application_state", application_state, clock),
            refresh_interval_seconds=300.0,
            max_staleness_seconds=600.0,
        ).prime(),
        RefreshingContributor(
            IntegrityContributor("catalog_state", catalog_state, clock),
            refresh_interval_seconds=300.0,
            max_staleness_seconds=600.0,
        ).prime(),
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
    from cpdi_api.document_processing import build_tenant_documents
    from cpdi_api.repeated_work_execution import RepeatedWorkService

    return replace(
        candidate,
        health=StaticHealthService(settings.common.release_id, clock, contributors),
        tenant_documents=build_tenant_documents(
            application_state,
            serving_dependencies.document_object_store if serving_dependencies else None,
            settings.common.work_dir,
        ),
        repeated_work=RepeatedWorkService(
            application_state,
            candidate.organization_reads,
            company_directory=candidate.company_directory,
        )
        if candidate.organization_reads is not None or candidate.company_directory is not None
        else None,
    )


__all__ = ["build_runtime_services"]
