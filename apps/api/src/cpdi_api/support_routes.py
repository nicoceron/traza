"""Customer-safe service status, failure receipts and tenant-private support requests."""

# ruff: noqa: B008
import hashlib
import json
import re
from datetime import UTC, datetime

from fastapi import Depends, Query, Request
from starlette.concurrency import run_in_threadpool

from cpdi_api.security import require_idempotency
from cpdi_contracts import ContractViolation, MutationContext, Principal, TraceId
from cpdi_contracts.geo_capabilities import GEO_CAPABILITY_IDS
from cpdi_contracts.source_operations import (
    CAPABILITY_BINDINGS,
    AffectedWorkPage,
    WorkflowSourceImpact,
)
from cpdi_contracts.support import (
    AddSupportInformation,
    FailedOperationPage,
    RespondSupportRequest,
    ServiceComponent,
    ServiceStatus,
    SubmitSupportRequest,
    SupportRequestPage,
    SupportRequestRevision,
)

# Internal health contributors mapped to customer-readable components. Unknown
# contributors are counted, never named, so no internal topology is disclosed.
_COMPONENTS = {
    "application_state": ("workspace_records", "Casos, informes y registros privados"),
    "catalog_state": ("source_catalog", "Catálogo de fuentes"),
    "ducklake_read": ("published_analytics", "Consultas analíticas publicadas"),
    "company_360": ("company_profiles", "Perfiles consolidados de empresa"),
    "entities": ("entity_reads", "Entidades publicadas"),
    "document_search": ("document_search", "Búsqueda documental"),
    "geography_profiles": ("territory_profiles", "Perfiles territoriales"),
    "metric_execution": ("metric_execution", "Cálculo de indicadores"),
    "analytical_query": ("analytical_query", "Consultas analíticas aprobadas"),
    "report_drafts": ("report_drafts", "Borradores de informe asistidos"),
    "agent": ("assistant", "Asistente de investigación"),
}
_HEALTH = {
    "ok": ("operational", "Disponible."),
    "degraded": ("degraded", "Funciona con limitaciones; algunos resultados pueden faltar."),
    "disabled": ("disabled", "No habilitado en este despliegue."),
    "unavailable": ("unavailable", "No disponible temporalmente."),
}
_SERVICES = {
    "organization_lookup": "organization_reads",
    "organization_screening": "organization_reads",
    "company_directory": "company_directory",
    "buyer_discovery": "opportunity_reads",
    "decision_reads": "decision_reads",
    "survey_reads": "survey_reads",
    "dane_profiles": "source_operations",
    **dict.fromkeys(GEO_CAPABILITY_IDS, "city_geo"),
}
_RECORDED = {429, 500, 502, 503, 504}
_CODE = re.compile(r"^[A-Z][A-Z0-9_]{1,119}$")


def _dane_profiles(services) -> tuple[bool, bool]:
    """Configured means the DANE provider is composed, not merely the geometry service."""

    index = services.source_operations
    if index is None or not hasattr(index, "profile_contracts"):
        return False, False
    runtime = index.capability("dane_profiles")
    return runtime["configured"], any(
        gate["gate"] == "schema" and gate["state"] == "passed" for gate in runtime["gates"]
    )


def service_status(services) -> ServiceStatus:
    """Derive customer-safe status from readiness checks and capability decisions."""

    details = services.health.details()
    components, unlisted = [], 0
    for check in details.dependencies:
        if check.name not in _COMPONENTS:
            unlisted += check.status == "unavailable"
            continue
        key, label = _COMPONENTS[check.name]
        status, explanation = _HEALTH[check.status]
        components.append(
            ServiceComponent(
                key=key,
                label=label,
                status=status,
                checked_at=check.checked_at,
                explanation=explanation,
            )
        )
    now = datetime.now(UTC)
    gate = services.capability_gate
    for capability_id, binding in CAPABILITY_BINDINGS.items():
        configured = getattr(services, _SERVICES[capability_id]) is not None
        verified = True
        if capability_id == "dane_profiles":
            configured, verified = _dane_profiles(services)
        if not configured:
            status, explanation = "disabled", "No configurado en este despliegue."
        elif not verified:
            status, explanation = (
                "unavailable",
                "La proyección retenida no superó su verificación local.",
            )
        else:
            serving = gate.state(capability_id)
            if serving.state == "active":
                status, explanation = (
                    "operational",
                    "Disponible; cada consulta informa su resultado, fuente y frescura.",
                )
            else:
                status, explanation = "unavailable", serving.customer_message
        components.append(
            ServiceComponent(
                key=capability_id,
                label=binding.label,
                status=status,
                checked_at=now,
                explanation=explanation,
            )
        )
    return ServiceStatus(
        ready=details.readiness.ready,
        checked_at=now,
        components=components,
        unlisted_unavailable=unlisted,
    )


class FailureReceiptMiddleware:
    """Retain a bounded receipt of server failures seen by authenticated members.

    Only the route template, method, status and safe error code are kept: no URL,
    query, body, header, host or stack trace. A receipt failure never changes the
    response the member receives.
    """

    def __init__(self, app, *, application_state, logger):
        self.app, self.state, self.logger = app, application_state, logger

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or not scope.get("path", "").startswith("/v1/"):
            await self.app(scope, receive, send)
            return
        observed = {"status": None, "body": bytearray()}

        async def observe(message):
            if message["type"] == "http.response.start":
                observed["status"] = message["status"]
            elif message["type"] == "http.response.body" and observed["status"] in _RECORDED:
                body = observed["body"]
                body.extend(message.get("body", b"")[: 4096 - len(body)])
            await send(message)

        try:
            await self.app(scope, receive, observe)
        except Exception:
            await self._record(scope, 500, "INTERNAL_ERROR")
            raise
        if observed["status"] in _RECORDED:
            try:
                code = json.loads(bytes(observed["body"]))["error"]["code"]
            except (ValueError, KeyError, TypeError):
                code = "REQUEST_FAILED"
            await self._record(scope, observed["status"], code)

    async def _record(self, scope, status, code):
        state = scope.get("state") or {}
        principal, route = state.get("cpdi_principal"), scope.get("route")
        trace = state.get("trace_id")
        if (
            principal is None
            or principal.tenant_id is None
            or principal.principal_type == "internal_service"
            or route is None
            or not trace
            or scope.get("method") not in {"GET", "POST"}
        ):
            return
        context = MutationContext(
            trace_id=TraceId(trace),
            principal_id=principal.principal_id,
            tenant_id=principal.tenant_id,
            purpose_code="support_failure_receipt",
            idempotency_key="failure-" + hashlib.sha256(trace.encode()).hexdigest()[:40],
        )

        def write():
            with self.state.write(context) as session:
                session.support.record_failure(
                    context,
                    method=scope["method"],
                    route=getattr(route, "path", "")[:160] or "unmatched",
                    status_code=status,
                    error_code=code if isinstance(code, str) and _CODE.fullmatch(code) else "",
                )

        try:
            await run_in_threadpool(write)
        except Exception:
            self.logger.warning("support_failure_receipt_unavailable", trace_id=trace)


def register_support_routes(app, services, security):
    member = security.require("support:write", resource_type="support_request")
    operator = security.require("support:triage", resource_type="support_request")
    case_reader = security.require("case:read", resource_type="case")
    app.add_middleware(
        FailureReceiptMiddleware,
        application_state=services.application_state,
        logger=services.logger,
    )

    def query(request, allowed=()):
        if set(request.query_params) - set(allowed) or len(
            request.query_params.multi_items()
        ) != len(request.query_params):
            raise ContractViolation("Unknown support query.", code="SUPPORT_QUERY_INVALID")

    def read(request, principal):
        return security.read_context(request, principal, purpose_code="customer_support")

    def write(request, principal, key):
        return security.mutation_context(request, principal, key, purpose_code="customer_support")

    @app.get("/v1/support/status", response_model=ServiceStatus, operation_id="support.status")
    async def status(request: Request, principal: Principal = Depends(member)):
        del principal
        query(request)
        return await run_in_threadpool(service_status, services)

    @app.get(
        "/v1/support/failures",
        response_model=FailedOperationPage,
        operation_id="support.failures",
    )
    def failures(
        request: Request,
        cursor: str | None = Query(None, max_length=600),
        limit: int = Query(20, ge=1, le=50),
        principal: Principal = Depends(member),
    ):
        query(request, {"cursor", "limit"})
        context = read(request, principal)
        with services.application_state.read(context) as session:
            return session.support.failures(context, cursor=cursor, limit=limit)

    @app.get(
        "/v1/support/affected-work",
        response_model=AffectedWorkPage,
        operation_id="support.affected_work",
    )
    def affected_work(
        request: Request,
        capability_id: str = Query(pattern=r"^[a-z_]{3,40}$"),
        kind: str = Query(pattern=r"^(?:case|report|watch)$"),
        cursor: str | None = Query(None, max_length=600),
        limit: int = Query(20, ge=1, le=50),
        principal: Principal = Depends(case_reader),
    ):
        query(request, {"capability_id", "kind", "cursor", "limit"})
        context = read(request, principal)
        with services.application_state.read(context) as session:
            return session.source_operations.affected_work(
                context, capability_id, kind, cursor=cursor, limit=limit
            )

    @app.get(
        "/v1/workflows/{case_id}/source-impact",
        response_model=WorkflowSourceImpact,
        operation_id="workflows.source_impact",
    )
    def workflow_source_impact(
        case_id: str,
        request: Request,
        revision: int = Query(..., ge=1),
        principal: Principal = Depends(case_reader),
    ):
        query(request, {"revision"})
        context = security.read_context(request, principal, purpose_code="private_workflow")
        with services.application_state.read(context) as session:
            return session.source_operations.workflow_impact(case_id, context, revision=revision)

    @app.get(
        "/v1/support/requests",
        response_model=SupportRequestPage,
        operation_id="support.requests.list",
    )
    def requests(
        request: Request,
        cursor: str = Query("", max_length=200),
        limit: int = Query(20, ge=1, le=50),
        principal: Principal = Depends(member),
    ):
        query(request, {"cursor", "limit"})
        context = read(request, principal)
        with services.application_state.read(context) as session:
            return session.support.list(context, after=cursor, limit=limit)

    @app.post(
        "/v1/support/requests",
        status_code=201,
        response_model=SupportRequestRevision,
        operation_id="support.requests.submit",
    )
    def submit(
        body: SubmitSupportRequest,
        request: Request,
        principal: Principal = Depends(member),
        key: str = Depends(require_idempotency),
    ):
        query(request)
        context = write(request, principal, key)
        with services.application_state.write(context) as session:
            return session.support.submit(body, context)

    @app.get(
        "/v1/support/requests/{request_id}",
        response_model=SupportRequestRevision,
        operation_id="support.requests.get",
    )
    def get(
        request_id: str,
        request: Request,
        revision: int | None = Query(None, ge=1),
        principal: Principal = Depends(member),
    ):
        query(request, {"revision"})
        context = read(request, principal)
        with services.application_state.read(context) as session:
            return session.support.get(request_id, context, revision)

    @app.get(
        "/v1/support/requests/{request_id}/history",
        response_model=SupportRequestPage,
        operation_id="support.requests.history",
    )
    def history(
        request_id: str,
        request: Request,
        before: int | None = Query(None, ge=1),
        limit: int = Query(20, ge=1, le=50),
        principal: Principal = Depends(member),
    ):
        query(request, {"before", "limit"})
        context = read(request, principal)
        with services.application_state.read(context) as session:
            return session.support.history(request_id, context, before=before, limit=limit)

    @app.post(
        "/v1/support/requests/{request_id}/respond",
        response_model=SupportRequestRevision,
        operation_id="support.requests.respond",
    )
    def respond(
        request_id: str,
        body: RespondSupportRequest,
        request: Request,
        principal: Principal = Depends(operator),
        key: str = Depends(require_idempotency),
    ):
        query(request)
        context = write(request, principal, key)
        with services.application_state.write(context) as session:
            return session.support.respond(request_id, body, context)

    @app.post(
        "/v1/support/requests/{request_id}/inform",
        response_model=SupportRequestRevision,
        operation_id="support.requests.inform",
    )
    def inform(
        request_id: str,
        body: AddSupportInformation,
        request: Request,
        principal: Principal = Depends(member),
        key: str = Depends(require_idempotency),
    ):
        query(request)
        context = write(request, principal, key)
        with services.application_state.write(context) as session:
            return session.support.inform(request_id, body, context)

    @app.get(
        "/v1/support-operations/{key}",
        response_model=SupportRequestRevision,
        operation_id="support.operation",
    )
    def operation(
        key: str,
        request: Request,
        request_sha256: str = Query(pattern=r"^[a-f0-9]{64}$"),
        principal: Principal = Depends(member),
    ):
        query(request, {"request_sha256"})
        context = read(request, principal)
        with services.application_state.read(context) as session:
            return session.support.operation(key, request_sha256, context)
