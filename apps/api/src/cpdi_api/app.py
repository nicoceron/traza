"""R1 FastAPI composition root and its separate private callback listener."""

import asyncio
import hashlib
import json
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager, suppress
from datetime import date, datetime
from pathlib import Path
from typing import Annotated, Any
from uuid import uuid4
from zoneinfo import ZoneInfo

from fastapi import Depends, FastAPI, Header, Path as ApiPath, Query, Request, Response, status
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import ValidationError
from starlette.concurrency import run_in_threadpool
from starlette.middleware.gzip import GZipMiddleware

from cpdi_api.decision_models import DecisionCatalog, DecisionResult
from cpdi_api.middleware import RequestBoundaryMiddleware
from cpdi_api.models import ApiServices
from cpdi_api.organization_models import CaseListQuery, OrganizationLookup, OrganizationScreening
from cpdi_api.organization_procurement_models import OrganizationProcurement
from cpdi_api.security import ApiSecurity, CallbackSigner, require_idempotency
from cpdi_api.survey_brief_models import SurveyBrief
from cpdi_api.survey_models import SurveyDetail, SurveyIndicators, SurveyPage
from cpdi_api.visitor import ConnectorAddresses, VisitorResolver
from cpdi_config import ApiSettings
from cpdi_contracts import (
    AddCaseNoteRequest,
    AgentCompleteCallback,
    AgentRunAccepted,
    AgentRunId,
    AgentRunRequest,
    AgentRunResult,
    AgentRunState,
    AnalyticalQueryRequest,
    AnalyticalQueryResponse,
    AssetDetail,
    AssetId,
    CaseDetail,
    CaseFilters,
    CaseNote,
    CaseSummary,
    CatalogAssetDetailOptions,
    CatalogSearchRequest,
    CatalogSearchResult,
    Conflict,
    ContractViolation,
    CoverageQuery,
    CoverageResult,
    CreateAgentRunRequest,
    CreateCaseRequest,
    CreateReportRequest,
    CursorPage,
    CursorPageRequest,
    DependencyUnavailable,
    DetailedHealthResponse,
    EntityDetail,
    EntityRelationship,
    EntityRelationshipQuery,
    EntitySearchRequest,
    EntitySummary,
    ErrorDetail,
    ErrorEnvelope,
    Forbidden,
    GeographyProfile,
    GeographySearchRequest,
    GeographyUnit,
    LivenessResponse,
    MetricDefinition,
    MetricFilters,
    MetricRequest,
    MetricResult,
    MetricRunBody,
    MetricVersionId,
    MutationContext,
    NotFound,
    PolicyRejected,
    Principal,
    QualityAnomaly,
    QualityAnomalyFilters,
    RateLimited,
    ReadinessResponse,
    ReportArtifactKind,
    ReportCompleteCallback,
    ReportFailCallback,
    ReportId,
    ReportRequest,
    ReportRequestState,
    ReportRunningCallback,
    ResourceLimitExceeded,
    ReviewAnomalyRequest,
    ReviewDecision,
    SearchFilters,
    SearchRequest,
    SearchResponse,
    SourceRevisionSummary,
    StartupResponse,
    TraceId,
    Unauthorized,
)
from cpdi_contracts.market_answerability import (
    MarketAnswerabilityCatalog,
    market_answerability_catalog,
)
from cpdi_contracts.opportunities import (
    BuyerResult,
    BuyerScope,
    BuyerSnapshot,
    OpportunityCaseEvidence,
    SaveOpportunityRequest,
)
from cpdi_metrics import align_decision_context

ERROR_RESPONSES = {
    code: {"model": ErrorEnvelope}
    for code in (400, 401, 403, 404, 409, 413, 415, 422, 429, 500, 503)
}


def _trace_id(request: Request) -> str:
    return getattr(request.state, "trace_id", "trace-unavailable")


def _closed_parameters(request: Request, allowed: set[str]) -> None:
    if set(request.query_params) - allowed or any(
        len(request.query_params.getlist(key)) != 1 for key in request.query_params
    ):
        raise ContractViolation(
            "Unexpected or repeated query parameters.", code="PARAMETERS_INVALID"
        )


def _error_response(request: Request, status_code: int, detail: ErrorDetail) -> JSONResponse:
    envelope = ErrorEnvelope(trace_id=TraceId(_trace_id(request)), error=detail)
    return JSONResponse(status_code=status_code, content=envelope.model_dump(mode="json"))


def _status_for(error: ContractViolation) -> int:
    if isinstance(error, Unauthorized):
        return 401
    if isinstance(error, Forbidden):
        return 403
    if isinstance(error, NotFound):
        return 404
    if isinstance(error, Conflict):
        return 409
    if isinstance(error, RateLimited):
        return 429
    if isinstance(error, DependencyUnavailable):
        return 503
    if isinstance(error, ResourceLimitExceeded):
        return 413
    if isinstance(error, PolicyRejected):
        return 422
    return 400


def _install_error_handlers(app: FastAPI, logger: Any) -> None:
    @app.exception_handler(ContractViolation)
    async def contract_error(request: Request, error: ContractViolation) -> JSONResponse:
        detail = error.to_error_detail()
        logger.warning(
            "api_contract_error",
            trace_id=_trace_id(request),
            code=detail.code,
            path=request.url.path,
        )
        return _error_response(request, _status_for(error), detail)

    @app.exception_handler(RequestValidationError)
    async def validation_error(request: Request, error: RequestValidationError) -> JSONResponse:
        first = error.errors()[0] if error.errors() else {}
        location = first.get("loc", ())
        field = ".".join(str(item) for item in location[1:]) or None
        return _error_response(
            request,
            422,
            ErrorDetail(
                code="REQUEST_VALIDATION_FAILED",
                safe_message="The request did not match the API contract.",
                field=field,
                details={},
            ),
        )

    @app.exception_handler(KeyError)
    async def key_error(request: Request, _error: KeyError) -> JSONResponse:
        return _error_response(
            request,
            404,
            ErrorDetail(code="NOT_FOUND", safe_message="The requested resource was not found."),
        )

    @app.exception_handler(Exception)
    async def unexpected_error(request: Request, _error: Exception) -> JSONResponse:
        logger.error("api_unhandled_error", trace_id=_trace_id(request), path=request.url.path)
        return _error_response(
            request,
            500,
            ErrorDetail(
                code="INTERNAL_ERROR",
                safe_message="The request could not be completed.",
                retryable=False,
            ),
        )


def _request_id(prefix: str, tenant: str | None, key: str) -> str:
    digest = hashlib.sha256(f"{tenant or 'global'}\0{key}".encode()).hexdigest()[:32]
    return f"{prefix}-{digest}"


def _page(limit: int, cursor: str | None) -> CursorPageRequest:
    return CursorPageRequest(limit=limit, cursor=cursor)


def _query_limits(request: AnalyticalQueryRequest) -> AnalyticalQueryRequest:
    limits = request.limits.model_copy(
        update={
            "max_rows": min(request.limits.max_rows, 10_000),
            "max_result_bytes": min(request.limits.max_result_bytes, 5_000_000),
            "timeout_seconds": min(request.limits.timeout_seconds, 60),
            "max_threads": min(request.limits.max_threads, 4),
            "memory_limit_mb": min(request.limits.memory_limit_mb, 1_024),
        }
    )
    return request.model_copy(update={"limits": limits})


def _iter_reader(reader: Any, chunk_size: int = 64 * 1024) -> Iterator[bytes]:
    try:
        while chunk := reader.read(chunk_size):
            yield chunk
    finally:
        reader.close()


def _principal_dependency(security: ApiSecurity, action: str, resource: str):
    return Annotated[Principal, Depends(security.require(action, resource_type=resource))]


def _configure_common(app: FastAPI, settings: ApiSettings, services: ApiServices) -> None:
    app.add_middleware(GZipMiddleware, minimum_size=512, compresslevel=5)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=[str(item).rstrip("/") for item in settings.cors_allowed_origins],
        allow_credentials=False,
        allow_methods=["GET", "POST", "OPTIONS"],
        allow_headers=[
            "Authorization",
            "Content-Type",
            "Idempotency-Key",
            "If-None-Match",
            "X-Purpose-Code",
            "X-Request-ID",
            "X-Trace-ID",
        ],
        expose_headers=["ETag", "X-Request-ID", "X-Trace-ID"],
        max_age=600,
    )
    from cpdi_api.document_intake import MAX_MULTIPART_BYTES
    from cpdi_api.document_routes import UPLOAD_PATHS

    app.add_middleware(
        RequestBoundaryMiddleware,
        max_request_bytes=settings.max_request_bytes,
        max_concurrent_requests=settings.max_concurrent_requests,
        allowed_origins=frozenset(str(item).rstrip("/") for item in settings.cors_allowed_origins),
        multipart_paths=UPLOAD_PATHS,
        max_multipart_bytes=MAX_MULTIPART_BYTES,
        visitors=VisitorResolver(
            settings.edge.trusted_proxy_cidrs,
            ConnectorAddresses(settings.edge.tunnel_connector_hosts)
            if settings.edge.tunnel_connector_hosts
            else None,
        ),
    )
    _install_error_handlers(app, services.logger)


def create_app(settings: ApiSettings, services: ApiServices) -> FastAPI:
    """Create the public R1 API; no engine or store is opened in this module."""

    if services.customer_identity is not None and services.customer_identity.public_origin not in {
        str(origin).rstrip("/") for origin in settings.cors_allowed_origins
    }:
        raise ValueError("OIDC_PUBLIC_ORIGIN_NOT_ALLOWED")
    portal = getattr(services.tenant_documents, "portal", None)
    if portal is not None and portal.public_origin not in {
        str(origin).rstrip("/") for origin in settings.cors_allowed_origins
    }:
        raise ValueError("COUNTERPARTY_PORTAL_ORIGIN_NOT_ALLOWED")

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        app.state.started = True
        services.logger.info("api_started", release_id=settings.common.release_id)

        # RefreshingContributor only schedules its bounded refresh when checked.
        # Keep it active between visits, including when no load balancer polls us.
        async def maintain_readiness() -> None:
            while True:
                await asyncio.sleep(15)
                await run_in_threadpool(services.health.readiness)

        refresh = asyncio.create_task(maintain_readiness())
        try:
            yield
        finally:
            refresh.cancel()
            with suppress(asyncio.CancelledError):
                await refresh
            app.state.started = False
            closer = getattr(services.opportunity_reads, "close", None)
            if closer is not None:
                await closer()
            services.logger.info("api_stopped", release_id=settings.common.release_id)

    app = FastAPI(
        title="Colombian Public Data Intelligence API",
        version="1.0.0",
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
        lifespan=lifespan,
        responses=ERROR_RESPONSES,
    )
    from cpdi_api.capability_gate import apply_capability_gates

    # Operator capability decisions are enforced before any route can serve data.
    services = apply_capability_gates(services)
    _configure_common(app, settings, services)
    security = ApiSecurity(services.application_state)

    from cpdi_api.identity_routes import register_identity_routes
    from cpdi_api.scenario_routes import register_scenario_routes
    from cpdi_api.workflow_routes import register_workflow_routes

    register_workflow_routes(app, services, security)
    from cpdi_api.report_view_routes import register_report_view_routes

    register_report_view_routes(app, services, security)
    register_scenario_routes(app, services, security)
    from cpdi_api.commerce import register_commerce

    register_commerce(app, services, security)
    register_identity_routes(app, services, security, services.customer_identity)
    from cpdi_api.repeated_work_routes import register_repeated_work_routes

    register_repeated_work_routes(app, services, security)
    from cpdi_api.policy_routes import register_policy_routes

    register_policy_routes(app, services, security)
    from cpdi_api.lifecycle_routes import register_lifecycle_routes

    register_lifecycle_routes(app, services, security)
    from cpdi_api.feedback_routes import register_feedback_routes

    register_feedback_routes(app, services, security)
    from cpdi_api.identity_mapping_routes import register_identity_mapping_routes
    from cpdi_api.service_account_routes import register_service_account_routes

    register_service_account_routes(app, services, security)
    register_identity_mapping_routes(app, services, security)
    from cpdi_api.workflow_identity_routes import register_workflow_identity_routes

    register_workflow_identity_routes(app, services, security)
    from cpdi_api.webhook_routes import register_webhook_routes

    register_webhook_routes(app, services, security)
    from cpdi_api.review_queue_routes import register_review_queue_routes

    register_review_queue_routes(app, services, security)
    from cpdi_api.geo_routes import register_geo_routes

    register_geo_routes(app, services, security)
    from cpdi_api.geo_brief_routes import register_geo_brief_routes

    register_geo_brief_routes(app, services, security)

    from cpdi_api.consumer_brief_routes import register_consumer_brief_routes

    register_consumer_brief_routes(app, services, security)
    from cpdi_api.published_consumer_routes import register_published_consumer_routes

    register_published_consumer_routes(app, services, security)

    from cpdi_api.territory_brief_routes import register_territory_brief_routes

    register_territory_brief_routes(app, services, security)

    from cpdi_api.profile_brief_routes import register_profile_brief_routes

    register_profile_brief_routes(app, services, security)
    from cpdi_api.private_list_routes import register_private_list_routes

    register_private_list_routes(app, services, security)
    from cpdi_api.investigation_routes import register_investigation_routes

    register_investigation_routes(app, services, security)
    from cpdi_api.workspace_routes import register_workspace_routes

    register_workspace_routes(app, services, security)
    from cpdi_api.unfinished_work_routes import register_unfinished_work_routes

    register_unfinished_work_routes(app, services, security)
    from cpdi_api.case_assignment_routes import register_case_assignment_routes

    register_case_assignment_routes(app, services, security)
    from cpdi_api.commercial_assessment_routes import register_commercial_assessment_routes

    register_commercial_assessment_routes(app, services, security)
    from cpdi_api.relationship_routes import register_relationship_routes

    register_relationship_routes(app, services, security)
    from cpdi_api.renewal_review_routes import register_renewal_review_routes

    register_renewal_review_routes(app, services, security)
    from cpdi_api.review_escalation_routes import register_review_escalation_routes

    register_review_escalation_routes(app, services, security)
    from cpdi_api.source_operation_routes import register_source_operation_routes
    from cpdi_api.support_routes import register_support_routes
    from cpdi_api.usage_routes import register_usage_routes

    register_usage_routes(app, services, security)
    register_support_routes(app, services, security)
    register_source_operation_routes(app, services, security)
    from cpdi_api.source_generation_routes import register_source_generation_routes

    register_source_generation_routes(app, services, security)
    # Customer documents, KYB requests, counterparty portal and declared ownership.
    from cpdi_api.document_routes import register_document_routes
    from cpdi_api.kyb_routes import register_counterparty_routes, register_kyb_routes

    register_document_routes(app, services, security)

    from cpdi_api.document_retention_routes import register_document_retention_routes

    register_document_retention_routes(app, services, security)
    from cpdi_api.report_retention_routes import register_report_retention_routes

    register_report_retention_routes(app, services, security)
    register_kyb_routes(app, services, security)
    register_counterparty_routes(app, services)

    catalog_read = _principal_dependency(security, "catalog:read", "catalog")
    search_read = _principal_dependency(security, "search:read", "document")
    geography_read = _principal_dependency(security, "geography:read", "geography")
    entity_read = _principal_dependency(security, "entity:read", "entity")
    metric_read = _principal_dependency(security, "metric:read", "metric")
    metric_execute = _principal_dependency(security, "metric:execute", "metric")
    query_execute_permission = _principal_dependency(security, "query:execute", "query")
    report_create = _principal_dependency(security, "report:create", "report")
    report_read = _principal_dependency(security, "report:read", "report")
    case_read = _principal_dependency(security, "case:read", "case")
    case_create = _principal_dependency(security, "case:create", "case")
    case_write = _principal_dependency(security, "case:write", "case")
    quality_review = _principal_dependency(security, "quality:review", "anomaly")
    agent_run = _principal_dependency(security, "agent:run", "agent_run")
    agent_read = _principal_dependency(security, "agent:read", "agent_run")

    @app.get("/health/live", response_model=LivenessResponse, operation_id="health.live")
    def health_live() -> LivenessResponse:
        return services.health.liveness()

    @app.get(
        "/health/startup",
        response_model=StartupResponse,
        responses={503: {"model": StartupResponse}},
        operation_id="health.startup",
    )
    def health_startup(response: Response) -> StartupResponse:
        result = services.health.startup()
        if result.status == "failed":
            response.status_code = 503
        return result

    @app.get(
        "/health/ready",
        response_model=ReadinessResponse,
        responses={503: {"model": ReadinessResponse}},
        operation_id="health.ready",
    )
    def health_ready(response: Response) -> ReadinessResponse:
        result = services.health.readiness()
        if not result.ready:
            response.status_code = 503
        return result

    @app.get(
        "/v1/catalog/assets",
        response_model=CatalogSearchResult,
        operation_id="catalog.assets.search",
    )
    def catalog_assets(
        request: Request,
        principal: catalog_read,
        query: str = Query(min_length=1, max_length=500),
        resource_kinds: list[str] = Query(default_factory=list),
        source_system_ids: list[str] = Query(default_factory=list),
        access_classes: list[str] = Query(default_factory=list),
        statuses: list[str] = Query(default_factory=list),
        limit: int = Query(20, ge=1, le=100),
        cursor: str | None = None,
    ) -> CatalogSearchResult:
        model = CatalogSearchRequest(
            query=query,
            resource_kinds=resource_kinds,
            source_system_ids=source_system_ids,
            access_classes=access_classes,
            statuses=statuses,
            limit=limit,
            cursor=cursor,
        )
        return services.catalog.search_assets(model, security.read_context(request, principal))

    @app.get(
        "/v1/catalog/assets/{asset_id}",
        response_model=AssetDetail,
        operation_id="catalog.assets.get",
    )
    def catalog_asset(
        asset_id: AssetId,
        request: Request,
        principal: catalog_read,
        options: Annotated[CatalogAssetDetailOptions, Query()],
    ) -> AssetDetail:
        return services.catalog.get_asset(
            asset_id, options, security.read_context(request, principal, as_of=options.as_of)
        )

    @app.get(
        "/v1/catalog/assets/{asset_id}/revisions",
        response_model=CursorPage[SourceRevisionSummary],
        operation_id="catalog.assets.revisions",
    )
    def catalog_revisions(
        asset_id: AssetId,
        request: Request,
        principal: catalog_read,
        limit: int = Query(50, ge=1, le=100),
        cursor: str | None = None,
    ) -> CursorPage[SourceRevisionSummary]:
        return services.catalog.list_revisions(
            asset_id, _page(limit, cursor), security.read_context(request, principal)
        )

    @app.get(
        "/v1/catalog/coverage",
        response_model=CoverageResult,
        operation_id="catalog.coverage",
    )
    def catalog_coverage(
        request: Request,
        principal: catalog_read,
        query: Annotated[CoverageQuery, Query()],
    ) -> CoverageResult:
        return services.catalog.coverage(query, security.read_context(request, principal))

    @app.get(
        "/v1/search/documents",
        response_model=SearchResponse,
        operation_id="search.documents",
    )
    def search_documents(
        request: Request,
        principal: search_read,
        query: str = Query(min_length=1, max_length=500),
        mode: str = Query("hybrid", pattern="^(fts|vector|hybrid)$"),
        object_types: list[str] = Query(default_factory=list),
        source_system_ids: list[str] = Query(default_factory=list),
        access_classes: list[str] = Query(default_factory=list),
        date_from: date | None = None,
        date_to: date | None = None,
        top_k: int = Query(20, ge=1, le=100),
    ) -> SearchResponse:
        model = SearchRequest(
            query=query,
            mode=mode,
            filters=SearchFilters(
                object_types=object_types,
                source_system_ids=source_system_ids,
                access_classes=access_classes,
                date_from=date_from,
                date_to=date_to,
            ),
            top_k=top_k,
        )
        return services.documents.search(model, security.read_context(request, principal))

    @app.get(
        "/v1/geographies",
        response_model=CursorPage[GeographyUnit],
        operation_id="geographies.search",
    )
    def geographies(
        request: Request,
        principal: geography_read,
        query: str | None = None,
        schemes: list[str] = Query(default_factory=list),
        levels: list[str] = Query(default_factory=list),
        parent_geography_id: str | None = None,
        reference_date: date | None = None,
        limit: int = Query(50, ge=1, le=100),
        cursor: str | None = None,
    ) -> CursorPage[GeographyUnit]:
        geography = GeographySearchRequest(
            query=query,
            schemes=schemes,
            levels=levels,
            parent_geography_id=parent_geography_id,
            reference_date=reference_date,
        )
        return services.geographies.search(
            geography, _page(limit, cursor), security.read_context(request, principal)
        )

    @app.get(
        "/v1/geographies/{geography_id}/profile",
        response_model=GeographyProfile,
        operation_id="geographies.profile",
    )
    def geography_profile(
        geography_id: str,
        request: Request,
        principal: geography_read,
        as_of: date | None = None,
    ) -> GeographyProfile:
        return services.geometry.build_profile(
            geography_id, as_of, security.read_context(request, principal)
        )

    @app.get(
        "/v1/entities",
        response_model=CursorPage[EntitySummary],
        operation_id="entities.search",
    )
    def entities(
        request: Request,
        principal: entity_read,
        query: str = Query(min_length=1, max_length=500),
        entity_types: list[str] = Query(default_factory=list),
        identifier_scheme: str | None = None,
        statuses: list[str] = Query(default_factory=list),
        limit: int = Query(50, ge=1, le=100),
        cursor: str | None = None,
    ) -> CursorPage[EntitySummary]:
        model = EntitySearchRequest(
            query=query,
            entity_types=entity_types,
            identifier_scheme=identifier_scheme,
            statuses=statuses,
        )
        return services.entities.search(
            model, _page(limit, cursor), security.read_context(request, principal)
        )

    @app.get(
        "/v1/entities/{entity_id}",
        response_model=EntityDetail,
        operation_id="entities.get",
    )
    def entity(entity_id: str, request: Request, principal: entity_read) -> EntityDetail:
        return services.entities.get(entity_id, security.read_context(request, principal))

    @app.get(
        "/v1/entities/{entity_id}/relationships",
        response_model=CursorPage[EntityRelationship],
        operation_id="entities.relationships",
    )
    def entity_relationships(
        entity_id: str,
        request: Request,
        principal: entity_read,
        relationship_types: list[str] = Query(default_factory=list),
        direction: str = Query("both", pattern="^(outgoing|incoming|both)$"),
        as_of: date | None = None,
        limit: int = Query(50, ge=1, le=100),
        cursor: str | None = None,
    ) -> CursorPage[EntityRelationship]:
        query = EntityRelationshipQuery(
            relationship_types=relationship_types, direction=direction, as_of=as_of
        )
        return services.entities.relationships(
            entity_id, query, _page(limit, cursor), security.read_context(request, principal)
        )

    @app.get("/v1/me", operation_id="identity.me", response_model=Principal)
    def identity_me(principal: Annotated[Principal, Depends(security.principal_dependency())]):
        return principal

    @app.get(
        "/v1/organizations/lookup",
        operation_id="organizations.lookup",
        response_model=OrganizationLookup,
    )
    async def organization_lookup(
        request: Request,
        principal: entity_read,
        kind: str = Query(pattern="^(nit|name)$"),
        value: str = Query(min_length=3, max_length=120),
    ):
        del principal
        _closed_parameters(request, {"kind", "value"})
        if services.organization_reads is None:
            raise DependencyUnavailable(
                "Organization reads are not configured.", code="ORGANIZATION_READS_DISABLED"
            )
        try:
            return OrganizationLookup.model_validate(
                await services.organization_reads.lookup(kind, value)
            )
        except ValidationError:
            raise DependencyUnavailable(
                "Organization result failed validation.", code="ORGANIZATION_RESPONSE_INVALID"
            ) from None

    @app.get(
        "/v1/organizations/screening",
        operation_id="organizations.screening",
        response_model=OrganizationScreening,
    )
    async def organization_screening(
        request: Request, principal: entity_read, name: str = Query(min_length=3, max_length=160)
    ):
        del principal
        _closed_parameters(request, {"name"})
        if services.organization_reads is None:
            raise DependencyUnavailable(
                "Organization reads are not configured.", code="ORGANIZATION_READS_DISABLED"
            )
        try:
            return OrganizationScreening.model_validate(
                await services.organization_reads.screening(name)
            )
        except ValidationError:
            raise DependencyUnavailable(
                "Screening result failed validation.", code="ORGANIZATION_RESPONSE_INVALID"
            ) from None

    @app.get("/v1/organizations/discover", operation_id="organizations.discover")
    def organization_discover(
        request: Request,
        principal: entity_read,
        query: str = Query(min_length=3, max_length=120),
        limit: int = Query(default=20, ge=1, le=20),
    ):
        del principal
        _closed_parameters(request, {"query", "limit"})
        if services.company_directory is None:
            raise DependencyUnavailable(
                "The company directory is not configured.", code="COMPANY_DIRECTORY_DISABLED"
            )
        return services.company_directory.discover(query, limit)

    @app.get(
        "/v1/organizations/candidates/{candidate_id}/lookup",
        operation_id="organizations.candidate.lookup",
        response_model=OrganizationLookup,
    )
    async def organization_candidate_lookup(
        request: Request,
        principal: entity_read,
        candidate_id: str = ApiPath(pattern=r"^company-candidate-[a-f0-9]{64}$"),
    ):
        del principal
        _closed_parameters(request, set())
        if services.company_directory is None or services.organization_reads is None:
            raise DependencyUnavailable(
                "Organization enrichment is not configured.", code="ORGANIZATION_READS_DISABLED"
            )
        candidate = services.company_directory.lookup_candidate(candidate_id)
        try:
            return OrganizationLookup.model_validate(
                await services.organization_reads.lookup("nit", candidate["nit_base"])
            )
        except ValidationError:
            raise DependencyUnavailable(
                "Organization result failed validation.", code="ORGANIZATION_RESPONSE_INVALID"
            ) from None

    @app.get(
        "/v1/organizations/candidates/{candidate_id}/procurement",
        operation_id="organizations.candidate.procurement",
        response_model=OrganizationProcurement,
    )
    async def organization_candidate_procurement(
        request: Request,
        principal: entity_read,
        candidate_id: str = ApiPath(pattern=r"^company-candidate-[a-f0-9]{64}$"),
        year: int = Query(ge=2022),
    ):
        # Exact directory NIT -> SECOP provider code -> contract join with partition
        # receipts, bound to the accepted candidate; registered values are not revenue.
        del principal
        _closed_parameters(request, {"year"})
        if year > datetime.now(ZoneInfo("America/Bogota")).year:
            raise ContractViolation("Future cohort.", code="COMPANY_PROCUREMENT_YEAR_UNSUPPORTED")
        if services.company_directory is None or services.organization_reads is None:
            raise DependencyUnavailable(
                "Organization procurement is not configured.", code="ORGANIZATION_READS_DISABLED"
            )
        candidate = services.company_directory.lookup_candidate(candidate_id)
        if candidate.get("candidate_id") != candidate_id:
            raise ContractViolation(
                "Directory returned a different candidate.", code="DIRECTORY_CANDIDATE_MISMATCH"
            )
        try:
            result = OrganizationProcurement.model_validate(
                await services.organization_reads.procurement(candidate, year)
            )
        except ValidationError:
            raise DependencyUnavailable(
                "Organization result failed validation.", code="ORGANIZATION_RESPONSE_INVALID"
            ) from None
        if (
            result.directory_identity.candidate_id != candidate_id
            or result.cohort.start_inclusive.year != year
        ):
            raise DependencyUnavailable(
                "Organization result is bound to another scope.",
                code="ORGANIZATION_RESPONSE_INVALID",
            )
        return result

    @app.get(
        "/v1/survey-briefs",
        operation_id="surveys.brief",
        response_model=SurveyBrief,
        response_model_exclude_unset=True,
    )
    def survey_brief(
        request: Request,
        principal: entity_read,
        query: str = Query(default="", max_length=120),
        family: str = Query(default="", max_length=80),
        limit: int = Query(default=20, ge=1, le=20),
    ):
        del principal
        _closed_parameters(request, {"query", "family", "limit"})
        if services.survey_briefs is None:
            raise DependencyUnavailable(
                "Survey briefs are not configured.", code="SURVEY_BRIEFS_DISABLED"
            )
        try:
            return SurveyBrief.model_validate(services.survey_briefs.build(query, family, limit))
        except ValidationError:
            raise DependencyUnavailable(
                "Survey brief failed validation.", code="SURVEY_BRIEF_RESPONSE_INVALID"
            ) from None

    @app.get("/v1/surveys", operation_id="surveys.search", response_model=SurveyPage)
    def survey_search(
        request: Request,
        principal: entity_read,
        query: str = Query(default="", max_length=120),
        family: str = Query(default="", max_length=80),
        offset: int = Query(default=0, ge=0, le=100000),
        limit: int = Query(default=20, ge=1, le=100),
    ):
        del principal
        _closed_parameters(request, {"query", "family", "offset", "limit"})
        if services.survey_reads is None:
            raise DependencyUnavailable("Survey reads are not configured.", code="SURVEYS_DISABLED")
        return services.survey_reads.search(query, family, offset, limit)

    @app.get("/v1/surveys/{study_id}", operation_id="surveys.get", response_model=SurveyDetail)
    def survey_get(
        request: Request,
        principal: entity_read,
        study_id: str = ApiPath(pattern=r"^(?:[0-9]{1,8}|publication-[a-f0-9]{24})$"),
        query: str = Query(default="", max_length=120),
        offset: int = Query(default=0, ge=0, le=100000),
        limit: int = Query(default=100, ge=1, le=100),
    ):
        del principal
        _closed_parameters(request, {"query", "offset", "limit"})
        if services.survey_reads is None:
            raise DependencyUnavailable("Survey reads are not configured.", code="SURVEYS_DISABLED")
        return services.survey_reads.get(study_id, query, offset, limit)

    @app.get(
        "/v1/surveys/{study_id}/indicators",
        operation_id="surveys.indicators",
        response_model=SurveyIndicators,
        response_model_exclude_unset=True,
    )
    def survey_indicators(
        request: Request,
        principal: entity_read,
        study_id: str = ApiPath(pattern=r"^(?:[0-9]{1,8}|publication-[a-f0-9]{24})$"),
        query: str = Query(default="", max_length=120),
        offset: int = Query(default=0, ge=0, le=100000),
        limit: int = Query(default=100, ge=1, le=100),
    ):
        del principal
        _closed_parameters(request, {"query", "offset", "limit"})
        if services.survey_reads is None:
            raise DependencyUnavailable("Survey reads are not configured.", code="SURVEYS_DISABLED")
        return services.survey_reads.indicators(study_id, offset, limit, query)

    @app.get("/v1/ontology", operation_id="ontology.summary")
    def ontology_summary(request: Request, principal: entity_read):
        del principal
        _closed_parameters(request, set())
        if services.ontology_coverage is None:
            raise DependencyUnavailable(
                "Ontology coverage is not configured.", code="ONTOLOGY_COVERAGE_DISABLED"
            )
        return services.ontology_coverage.summary()

    @app.get("/v1/ontology/datasets", operation_id="ontology.datasets")
    def ontology_datasets(
        request: Request,
        principal: entity_read,
        query: str = Query("", max_length=160),
        status: str = Query(
            "all", pattern="^(all|not_profiled|needs_review|executable_projection)$"
        ),
        offset: int = Query(0, ge=0, le=100_000),
        limit: int = Query(25, ge=1, le=100),
    ):
        del principal
        _closed_parameters(request, {"query", "status", "offset", "limit"})
        if services.ontology_coverage is None:
            raise DependencyUnavailable(
                "Ontology coverage is not configured.", code="ONTOLOGY_COVERAGE_DISABLED"
            )
        return services.ontology_coverage.datasets(query, status, offset, limit)

    @app.get("/v1/ontology/resources", operation_id="ontology.resources")
    def ontology_resources(
        request: Request,
        principal: entity_read,
        query: str = Query("", max_length=160),
        kind: str = Query("all", min_length=1, max_length=100),
        access_status: str = Query("all", min_length=1, max_length=100),
        offset: int = Query(0, ge=0, le=1_000_000),
        limit: int = Query(25, ge=1, le=100),
    ):
        del principal
        _closed_parameters(request, {"query", "kind", "access_status", "offset", "limit"})
        if services.ontology_coverage is None:
            raise DependencyUnavailable(
                "Ontology coverage is not configured.", code="ONTOLOGY_COVERAGE_DISABLED"
            )
        return services.ontology_coverage.resources(query, kind, access_status, offset, limit)

    @app.get(
        "/v1/market-answerability",
        operation_id="buyers.answerability",
        response_model=MarketAnswerabilityCatalog,
    )
    def buyers_answerability(
        request: Request, principal: entity_read
    ) -> MarketAnswerabilityCatalog:
        # Reviewed public metadata only: a private industry declaration is resolved by the
        # caller against this catalog and never travels in a public query.
        del principal
        _closed_parameters(request, set())
        return market_answerability_catalog()

    @app.get("/v1/buyer-preview", operation_id="buyers.preview")
    async def buyer_preview(
        request: Request,
        principal: entity_read,
        stage: str = Query(pattern="^(plans|processes|contracts)$"),
        term: str = Query(min_length=3, max_length=80),
        year: int = Query(ge=2022, le=9998),
    ) -> dict[str, Any]:
        del principal
        _closed_parameters(request, {"stage", "term", "year"})
        if services.opportunity_reads is None:
            raise DependencyUnavailable("Índice no disponible.", code="BUYER_INDEX_UNAVAILABLE")
        try:
            scope = BuyerScope(stage=stage, term=term, year=year, department=None, limit=10)
        except ValidationError:
            raise ContractViolation("Consulta no válida.", code="BUYER_SCOPE_INVALID") from None
        return await run_in_threadpool(services.opportunity_reads.preview, scope)

    @app.get("/v1/buyer-discovery", operation_id="buyers.discover", response_model=BuyerResult)
    async def buyers_discover(
        request: Request,
        principal: entity_read,
        stage: str = Query(pattern="^(plans|processes|contracts)$"),
        term: str = Query(min_length=3, max_length=80),
        year: int = Query(
            ge=2022,
            description="Plan, first publication or signature year through the current "
            "Colombian year.",
        ),
        department: str | None = Query(None, pattern="^[0-9]{2}$"),
        limit: int = Query(20, ge=1, le=50),
        order: str | None = Query(
            None,
            pattern="^(recent|upcoming)$",
            description="Processes and contracts only. Recent first, or ascending response/end "
            "dates in a 90-day window.",
        ),
        window_start: str | None = Query(
            None,
            pattern=r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$",
            description="Inclusive calendar date for upcoming only. The year filter still applies.",
        ),
        page: int | None = Query(
            None,
            ge=2,
            le=10,
            description="Omit for the first page. Keep the filters and page size unchanged.",
        ),
        revision: str | None = Query(
            None,
            pattern="^[0-9]{1,20}$",
            description="First page source_revision required for subsequent pages.",
        ),
        buyer_channel: str = Query(
            "public_institutions", pattern="^(public_institutions|private_businesses|households)$"
        ),
    ) -> BuyerResult:
        del principal
        _closed_parameters(
            request,
            {
                "stage",
                "term",
                "year",
                "department",
                "limit",
                "buyer_channel",
                "order",
                "window_start",
                "page",
                "revision",
            },
        )
        if buyer_channel != "public_institutions":
            raise ContractViolation(
                "SECOP cannot answer private-business or household buyer demand; "
                "/v1/market-answerability names the evidence that can.",
                code="BUYER_CHANNEL_UNSUPPORTED",
            )
        if year > datetime.now(ZoneInfo("America/Bogota")).year:
            raise ContractViolation("Future cohort.", code="BUYER_SCOPE_INVALID")
        try:
            scope = BuyerScope(
                stage=stage,
                term=term,
                year=year,
                department=department,
                limit=limit,
                order=order,
                window_start=window_start,
                page=page,
                revision=revision,
            )
        except ValidationError:
            raise ContractViolation(
                "The public search scope is unsupported.", code="BUYER_SCOPE_INVALID"
            ) from None
        if services.opportunity_reads is None:
            raise DependencyUnavailable(
                "Buyer discovery is not configured.", code="BUYER_DISCOVERY_DISABLED"
            )
        raw = await services.opportunity_reads.read(scope)
        try:
            result = BuyerResult.model_validate(raw)
            if result.snapshot.scope != scope:
                raise ValueError("BUYER_REQUEST_SCOPE_MISMATCH")
            return result
        except (ValidationError, ValueError):
            raise DependencyUnavailable(
                "Buyer source evidence failed validation.", code="BUYER_RESPONSE_INVALID"
            ) from None

    @app.get("/v1/decisions", operation_id="decisions.list", response_model=DecisionCatalog)
    def decisions_catalog(principal: geography_read) -> DecisionCatalog:
        del principal
        if services.decision_reads is None:
            raise DependencyUnavailable(
                "Decision reads are not configured.", code="DECISION_READS_DISABLED"
            )
        try:
            return DecisionCatalog.model_validate(services.decision_reads.catalog())
        except ValidationError:
            raise DependencyUnavailable(
                "Decision catalog failed validation.", code="DECISION_RESPONSE_INVALID"
            ) from None

    @app.get(
        "/v1/decisions/{recipe_id}",
        operation_id="decisions.read",
        response_model=DecisionResult,
        response_model_exclude_unset=True,
    )
    async def decision_read(
        recipe_id: str,
        request: Request,
        principal: geography_read,
        department: str = Query(pattern="^[0-9]{2}$"),
        year: int = Query(ge=2022),
    ) -> DecisionResult:
        if set(request.query_params) - {"department", "year"} or any(
            len(request.query_params.getlist(key)) != 1 for key in request.query_params
        ):
            raise ContractViolation(
                "Unexpected decision parameters.", code="DECISION_PARAMETERS_INVALID"
            )
        if year > datetime.now(ZoneInfo("America/Bogota")).year:
            raise ContractViolation("Future decision year.", code="DECISION_PARAMETERS_INVALID")
        if services.decision_reads is None:
            raise DependencyUnavailable(
                "Decision reads are not configured.", code="DECISION_READS_DISABLED"
            )
        result = await services.decision_reads.read(recipe_id, department, year)
        context = security.read_context(request, principal)
        try:
            profile = await run_in_threadpool(
                services.geometry.build_profile, f"geo-divipola-{department}", None, context
            )
            result["territory_context"] = align_decision_context(
                profile.model_dump(mode="json"), department, year
            )
        except ContractViolation as error:
            result["territory_context"] = {
                "status": "unavailable",
                "safe_code": error.to_error_detail().code,
            }
        try:
            validated = DecisionResult.model_validate(result)
            if (
                validated.recipe.recipe_id != recipe_id
                or validated.department.code != department
                or validated.year != year
            ):
                raise ValueError("DECISION_REQUEST_SCOPE_MISMATCH")
            return validated
        except (ValidationError, ValueError):
            raise DependencyUnavailable(
                "Decision result failed validation.", code="DECISION_RESPONSE_INVALID"
            ) from None

    @app.get(
        "/v1/metrics",
        response_model=CursorPage[MetricDefinition],
        operation_id="metrics.list",
    )
    def metrics(
        principal: metric_read,
        query: str | None = None,
        dimensions: list[str] = Query(default_factory=list),
        current_only: bool = True,
        limit: int = Query(50, ge=1, le=100),
        cursor: str | None = None,
    ) -> CursorPage[MetricDefinition]:
        del principal
        return services.metric_registry.list(
            MetricFilters(query=query, dimensions=dimensions, current_only=current_only),
            _page(limit, cursor),
        )

    @app.post(
        "/v1/metrics/{metric_version_id}:run",
        response_model=MetricResult,
        operation_id="metrics.run",
    )
    def metric_run_route(
        metric_version_id: MetricVersionId,
        body: MetricRunBody,
        request: Request,
        principal: metric_execute,
        idempotency_key: Annotated[str, Depends(require_idempotency)],
    ) -> MetricResult:
        del idempotency_key
        model = MetricRequest(
            metric_version_id=metric_version_id, parameters=body.parameters, as_of=body.as_of
        )
        return services.metrics.run(
            model, security.read_context(request, principal, as_of=body.as_of)
        )

    @app.post(
        "/v1/query",
        response_model=AnalyticalQueryResponse,
        operation_id="query.execute",
    )
    def query_execute(
        body: AnalyticalQueryRequest,
        request: Request,
        principal: query_execute_permission,
        idempotency_key: Annotated[
            str | None, Header(alias="Idempotency-Key", max_length=128)
        ] = None,
    ) -> AnalyticalQueryResponse:
        del idempotency_key
        return services.queries.execute(
            _query_limits(body), security.read_context(request, principal)
        )

    @app.post(
        "/v1/reports",
        response_model=ReportRequestState,
        status_code=status.HTTP_202_ACCEPTED,
        operation_id="reports.create",
    )
    def reports_create(
        body: CreateReportRequest,
        request: Request,
        principal: report_create,
        idempotency_key: Annotated[str, Depends(require_idempotency)],
    ) -> ReportRequestState:
        if principal.tenant_id is None:
            raise Forbidden("A tenant-scoped principal is required.", code="TENANT_REQUIRED")
        context = security.mutation_context(request, principal, idempotency_key)
        model = ReportRequest(
            report_id=_request_id("report", principal.tenant_id, idempotency_key),
            template_code=body.template_code,
            template_version=body.template_version,
            tenant_id=principal.tenant_id,
            requested_by=principal.principal_id,
            locale=body.locale,
            parameters=body.parameters,
            idempotency_key=idempotency_key,
        )
        with services.application_state.write(context) as session:
            return session.reports.create(model, context)

    @app.get(
        "/v1/reports/{report_id}",
        response_model=ReportRequestState,
        operation_id="reports.get",
    )
    def reports_get(
        report_id: ReportId, request: Request, principal: report_read
    ) -> ReportRequestState:
        return services.reports.get(report_id, security.read_context(request, principal))

    @app.get(
        "/v1/reports/{report_id}/artifacts/{artifact_kind}",
        response_class=StreamingResponse,
        operation_id="reports.artifact",
    )
    def reports_artifact(
        report_id: ReportId,
        artifact_kind: ReportArtifactKind,
        request: Request,
        principal: report_read,
        if_none_match: Annotated[str | None, Header(alias="If-None-Match")] = None,
    ) -> Response:
        context = security.read_context(request, principal)
        artifact = services.reports.get_artifact(report_id, artifact_kind, context)
        access = MutationContext(
            trace_id=context.trace_id,
            principal_id=context.principal_id,
            tenant_id=context.tenant_id,
            purpose_code=context.purpose_code,
            idempotency_key=str(uuid4()),
        )
        etag = f'"{artifact.artifact_hash.hex_digest}"'
        headers = {
            "ETag": etag,
            "Cache-Control": "no-store, private",
            "Content-Disposition": f'attachment; filename="{report_id}-{artifact_kind}"',
            "X-Content-Type-Options": "nosniff",
        }
        limit = 25_000_000 if artifact_kind == "pdf" else 2_000_000
        if artifact.object.size_bytes > limit:
            raise DependencyUnavailable(
                "Report artifact exceeds the supported download bound.",
                code="REPORT_ARTIFACT_BOUND",
            )
        reader = services.reports.open_artifact(report_id, artifact_kind, context)
        try:
            contents = reader.read(artifact.object.size_bytes + 1)
        finally:
            reader.close()
        if (
            len(contents) != artifact.object.size_bytes
            or hashlib.sha256(contents).hexdigest() != artifact.artifact_hash.hex_digest
        ):
            raise DependencyUnavailable(
                "Report artifact failed exact verification.", code="REPORT_ARTIFACT_INTEGRITY"
            )
        # Recheck current authorization and the permanent removal fence after P03 I/O.
        with services.application_state.write(access) as session:
            current = session.reports.get(report_id, access)
            retained = (
                next((a for a in current.result.artifacts if a.kind == artifact_kind), None)
                if current.result
                else None
            )
            if retained != artifact:
                raise Conflict("Report artifact changed.", code="REPORT_ARTIFACT_CHANGED")
            session.workflows.report_access(report_id, access, audit_access=True)
        if if_none_match == etag:
            return Response(status_code=304, headers=headers)
        media = {
            "input_json": "application/json",
            "evidence_json": "application/json",
            "html": "text/html; charset=utf-8",
            "pdf": "application/pdf",
        }[artifact_kind]
        return Response(
            contents,
            media_type=media,
            headers=headers,
        )

    @app.get("/v1/cases", response_model=CursorPage[CaseSummary], operation_id="cases.list")
    def cases_list(
        request: Request,
        principal: case_read,
        filters: Annotated[CaseListQuery, Query()],
    ) -> CursorPage[CaseSummary]:
        context = security.read_context(request, principal)
        with services.application_state.read(context) as session:
            return session.cases.list(
                CaseFilters.model_validate(filters.model_dump(exclude={"limit", "cursor"})),
                _page(filters.limit, filters.cursor),
                context,
            )

    @app.post(
        "/v1/cases",
        response_model=CaseDetail,
        status_code=status.HTTP_201_CREATED,
        operation_id="cases.create",
    )
    def cases_create(
        body: CreateCaseRequest,
        request: Request,
        principal: case_create,
        idempotency_key: Annotated[str, Depends(require_idempotency)],
    ) -> CaseDetail:
        context = security.mutation_context(
            request, principal, idempotency_key, purpose_code=body.purpose_code
        )
        with services.application_state.write(context) as session:
            return session.cases.create(body, context)

    @app.post(
        "/v1/cases/from-opportunity",
        response_model=OpportunityCaseEvidence,
        status_code=status.HTTP_201_CREATED,
        operation_id="cases.opportunity.create",
    )
    async def cases_from_opportunity(
        body: SaveOpportunityRequest,
        request: Request,
        principal: case_create,
        idempotency_key: Annotated[str, Depends(require_idempotency)],
    ) -> OpportunityCaseEvidence:
        _closed_parameters(request, set())
        context = security.mutation_context(
            request, principal, idempotency_key, purpose_code="public_procurement_research"
        )

        def replay() -> OpportunityCaseEvidence | None:
            with services.application_state.read(context) as session:
                return session.cases.find_opportunity_replay(body, context)

        prior = await run_in_threadpool(replay)
        if prior is not None:
            return prior
        if services.opportunity_reads is None:
            raise DependencyUnavailable(
                "Retained public evidence is unavailable.", code="BUYER_DISCOVERY_DISABLED"
            )
        raw = await run_in_threadpool(services.opportunity_reads.resolve, body.snapshot_id)
        try:
            snapshot = BuyerSnapshot.model_validate(raw)
            if snapshot.snapshot_id != body.snapshot_id:
                raise ValueError("BUYER_SNAPSHOT_MISMATCH")
        except (ValidationError, ValueError):
            raise DependencyUnavailable(
                "Retained source evidence failed validation.", code="BUYER_RESPONSE_INVALID"
            ) from None

        def save() -> OpportunityCaseEvidence:
            with services.application_state.write(context) as session:
                return session.cases.save_opportunity(body, snapshot, context)

        return await run_in_threadpool(save)

    @app.get(
        "/v1/case-operations/{operation_key}",
        response_model=OpportunityCaseEvidence,
        operation_id="cases.opportunity.operation",
    )
    def case_opportunity_operation(
        request: Request,
        principal: case_read,
        operation_key: str = ApiPath(pattern=r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$"),
        request_sha256: str = Query(pattern=r"^[a-f0-9]{64}$"),
    ) -> OpportunityCaseEvidence:
        _closed_parameters(request, {"request_sha256"})
        context = security.read_context(request, principal)
        with services.application_state.read(context) as session:
            return session.cases.get_opportunity_operation(operation_key, request_sha256, context)

    @app.get(
        "/v1/cases/{case_id}/opportunity",
        response_model=OpportunityCaseEvidence,
        operation_id="cases.opportunity.get",
    )
    def case_opportunity(
        case_id: str, request: Request, principal: case_read
    ) -> OpportunityCaseEvidence:
        _closed_parameters(request, set())
        context = security.read_context(request, principal)
        with services.application_state.read(context) as session:
            return session.cases.get_opportunity(case_id, context)

    @app.get("/v1/cases/{case_id}", response_model=CaseDetail, operation_id="cases.get")
    def cases_get(case_id: str, request: Request, principal: case_read) -> CaseDetail:
        context = security.read_context(request, principal)
        with services.application_state.read(context) as session:
            return session.cases.get(case_id, context)

    @app.post(
        "/v1/cases/{case_id}/notes",
        response_model=CaseNote,
        status_code=status.HTTP_201_CREATED,
        operation_id="cases.notes.create",
    )
    def cases_note(
        case_id: str,
        body: AddCaseNoteRequest,
        request: Request,
        principal: case_write,
        idempotency_key: Annotated[str, Depends(require_idempotency)],
    ) -> CaseNote:
        context = security.mutation_context(request, principal, idempotency_key)
        with services.application_state.write(context) as session:
            return session.cases.add_note(case_id, body, context)

    @app.get(
        "/v1/anomalies",
        response_model=CursorPage[QualityAnomaly],
        operation_id="anomalies.list",
    )
    def anomalies_list(
        request: Request,
        principal: quality_review,
        filters: Annotated[QualityAnomalyFilters, Query()],
        limit: int = Query(50, ge=1, le=100),
        cursor: str | None = None,
    ) -> CursorPage[QualityAnomaly]:
        return services.quality.list_anomalies(
            filters,
            _page(limit, cursor),
            security.read_context(request, principal),
        )

    @app.post(
        "/v1/anomalies/{anomaly_id}:review",
        response_model=ReviewDecision,
        operation_id="anomalies.review",
    )
    def anomalies_review(
        anomaly_id: str,
        body: ReviewAnomalyRequest,
        request: Request,
        principal: quality_review,
        idempotency_key: Annotated[str, Depends(require_idempotency)],
    ) -> ReviewDecision:
        return services.quality.review_anomaly(
            anomaly_id,
            body,
            security.mutation_context(request, principal, idempotency_key),
        )

    @app.post(
        "/v1/agent/runs",
        response_model=AgentRunResult | AgentRunAccepted,
        responses={202: {"model": AgentRunAccepted}},
        operation_id="agent.runs.create",
    )
    async def agent_runs_create(
        body: AgentRunRequest,
        request: Request,
        principal: agent_run,
        idempotency_key: Annotated[str, Depends(require_idempotency)],
    ) -> AgentRunResult:
        if not settings.agent_enabled:
            raise DependencyUnavailable("The agent is disabled.", code="AGENT_DISABLED")
        mutation = security.mutation_context(
            request, principal, idempotency_key, purpose_code=body.purpose_code
        )
        with services.application_state.write(mutation) as session:
            state = session.agent_runs.create(
                CreateAgentRunRequest(request=body, idempotency_key=idempotency_key), mutation
            )
        if state.result is not None:
            return state.result
        run_id = state.agent_run_id
        context = security.agent_context(
            request,
            principal,
            run_id,
            body.purpose_code,
            body.locale,
            max_tool_calls=12,
            max_query_rows=1_000,
        )
        return await services.agents.run(body, context)

    @app.get(
        "/v1/agent/runs/{agent_run_id}",
        response_model=AgentRunState,
        operation_id="agent.runs.get",
    )
    def agent_runs_get(
        agent_run_id: AgentRunId, request: Request, principal: agent_read
    ) -> AgentRunState:
        context = security.read_context(request, principal)
        with services.application_state.read(context) as session:
            return session.agent_runs.get(agent_run_id, context)

    return app


def _callback_mutation(
    request: Request, idempotency_key: str, purpose: str, tenant_id: str | None = None
) -> MutationContext:
    return MutationContext(
        trace_id=TraceId(_trace_id(request)),
        principal_id="dagster-callback",
        tenant_id=tenant_id,
        purpose_code=purpose,
        idempotency_key=idempotency_key,
    )


def create_internal_callback_app(settings: ApiSettings, services: ApiServices) -> FastAPI:
    """Create the private-only callback listener, absent from public OpenAPI."""

    app = FastAPI(
        title="CPDI Private Callback API",
        version="1.0.0",
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
        responses=ERROR_RESPONSES,
    )
    from cpdi_api.capability_gate import apply_capability_gates

    # Scheduled refreshes honour the same operator capability decisions.
    services = apply_capability_gates(services)
    _configure_common(app, settings, services)
    signer = CallbackSigner.from_file(settings.internal_callback_secret_file)

    async def verify_callback(
        request: Request,
        signature: Annotated[str, Header(alias="X-CPDI-Internal-Signature")],
        run_id: Annotated[str, Header(alias="X-CPDI-Run-Id")],
    ) -> str:
        body = await request.body()
        signer.verify(signature, run_id, request.method, request.url.path, body)
        return run_id

    from cpdi_api.internal_repeated_work_routes import register_internal_repeated_work_routes

    register_internal_repeated_work_routes(app, services, verify_callback)
    from cpdi_api.webhook_routes import register_internal_webhook_routes

    register_internal_webhook_routes(app, services, verify_callback)
    from cpdi_api.investigation_routes import register_internal_investigation_routes

    register_internal_investigation_routes(app, services, verify_callback)
    from cpdi_api.workspace_routes import register_internal_workspace_routes

    register_internal_workspace_routes(app, services, verify_callback)
    from cpdi_api.decision_expiry_routes import register_internal_decision_expiry_routes

    register_internal_decision_expiry_routes(app, services, verify_callback)
    from cpdi_api.document_routes import register_internal_document_routes

    register_internal_document_routes(app, services, verify_callback)

    @app.get(
        "/internal/health/details",
        response_model=DetailedHealthResponse,
        operation_id="health.details",
        include_in_schema=False,
    )
    def health_details() -> DetailedHealthResponse:
        return services.health.details()

    @app.post(
        "/internal/v1/reports/{report_id}:running",
        response_model=ReportRequestState,
        operation_id="callbacks.reports.running",
        include_in_schema=False,
    )
    async def report_running(
        report_id: ReportId,
        body: ReportRunningCallback,
        request: Request,
        run_id: Annotated[str, Depends(verify_callback)],
    ) -> ReportRequestState:
        if body.report_id != report_id or body.dagster_run_id != run_id:
            raise Conflict(
                "Callback identity does not match its route.", code="CALLBACK_ID_MISMATCH"
            )
        context = _callback_mutation(request, body.idempotency_key, "report_callback")
        with services.application_state.write(context) as session:
            return session.reports.mark_running(report_id, run_id, context)

    @app.post(
        "/internal/v1/reports/{report_id}:complete",
        response_model=ReportRequestState,
        operation_id="callbacks.reports.complete",
        include_in_schema=False,
    )
    async def report_complete(
        report_id: ReportId,
        body: ReportCompleteCallback,
        request: Request,
        run_id: Annotated[str, Depends(verify_callback)],
    ) -> ReportRequestState:
        if body.result.report_id != report_id or body.dagster_run_id != run_id:
            raise Conflict(
                "Callback identity does not match its route.", code="CALLBACK_ID_MISMATCH"
            )
        context = _callback_mutation(request, body.idempotency_key, "report_callback")
        with services.application_state.write(context) as session:
            return session.reports.complete(body.result, context)

    @app.post(
        "/internal/v1/reports/{report_id}:fail",
        response_model=ReportRequestState,
        operation_id="callbacks.reports.fail",
        include_in_schema=False,
    )
    async def report_fail(
        report_id: ReportId,
        body: ReportFailCallback,
        request: Request,
        run_id: Annotated[str, Depends(verify_callback)],
    ) -> ReportRequestState:
        if body.report_id != report_id or body.dagster_run_id != run_id:
            raise Conflict(
                "Callback identity does not match its route.", code="CALLBACK_ID_MISMATCH"
            )
        context = _callback_mutation(request, body.idempotency_key, "report_callback")
        with services.application_state.write(context) as session:
            return session.reports.fail(report_id, body.safe_error_code, context)

    @app.post(
        "/internal/v1/agent-runs/{agent_run_id}:complete",
        response_model=AgentRunState,
        operation_id="callbacks.agent.complete",
        include_in_schema=False,
    )
    async def agent_complete(
        agent_run_id: AgentRunId,
        body: AgentCompleteCallback,
        request: Request,
        run_id: Annotated[str, Depends(verify_callback)],
    ) -> AgentRunState:
        if body.result.agent_run_id != agent_run_id:
            raise Conflict(
                "Callback identity does not match its route.", code="CALLBACK_ID_MISMATCH"
            )
        context = _callback_mutation(request, body.idempotency_key, "agent_callback")
        with services.application_state.write(context) as session:
            return session.agent_runs.complete(agent_run_id, body.result)

    return app


def export_openapi(app: FastAPI, destination: Path) -> str:
    """Write canonical deterministic OpenAPI JSON and return its SHA-256."""

    payload = json.dumps(app.openapi(), sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    output = Path(destination)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(payload + "\n", encoding="utf-8")
    return hashlib.sha256((payload + "\n").encode()).hexdigest()


__all__ = ["create_app", "create_internal_callback_app", "export_openapi"]
