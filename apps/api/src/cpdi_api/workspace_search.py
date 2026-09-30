"""Bounded typed workspace search: fixed groups, per-group limits and deadlines.

Each group calls one existing reader at most once. A missing dependency is
``not_configured``, a failed or late reader is ``unavailable`` and a missing
permission is ``not_authorized``; none of them is reported as an empty match.
Capability results describe what the product can answer, never an answer.
"""

from __future__ import annotations

import asyncio
import unicodedata
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import Any

from pydantic import ValidationError

from cpdi_app_state import R1AuthorizationService
from cpdi_contracts import (
    CatalogSearchRequest,
    ContractViolation,
    CursorPageRequest,
    Forbidden,
    GeographySearchRequest,
    Principal,
    ReadContext,
    ResourceRef,
    Unauthorized,
)
from cpdi_contracts.workspace import (
    SEARCH_GROUP_LIMIT,
    CaseGroup,
    CaseHit,
    CompanyGroup,
    CompanyHit,
    LibraryFilters,
    QuestionGroup,
    QuestionHit,
    SourceGroup,
    SourceHit,
    TerritoryGroup,
    TerritoryHit,
    WorkspaceSearch,
)

# Abandoned late readers finish in these threads, never in the event loop or the
# shared request pool; a saturated pool makes the next group late, not unbounded.
_EXECUTOR = ThreadPoolExecutor(max_workers=8, thread_name_prefix="cpdi-search")
_POLICY = R1AuthorizationService()
DEADLINES = {"companies": 4.0, "territories": 2.0, "questions": 2.0, "cases": 3.0, "sources": 3.0}
_GROUPS = {
    "companies": CompanyGroup,
    "territories": TerritoryGroup,
    "questions": QuestionGroup,
    "cases": CaseGroup,
    "sources": SourceGroup,
}


@dataclass(frozen=True)
class Capability:
    capability_id: str
    title: str
    answers: str
    limitation: str
    route: str
    kind: str
    keywords: str


CAPABILITIES = (
    Capability(
        "customers.public_buyers",
        "Encontrar compradores públicos",
        "Planes, procesos y contratos publicados en SECOP II para una frase literal, año y etapa.",
        "Una coincidencia textual no prueba ajuste del producto ni un proceso abierto.",
        "/customers",
        "workflow",
        "clientes cliente compradores comprador secop licitacion licitaciones contratos "
        "procesos planes compras publicas entidades estatales vender ventas oportunidad",
    ),
    Capability(
        "suppliers.directory",
        "Buscar proveedores por razón social o NIT",
        "Observaciones de registro corporativo con su identidad fuente y cobertura.",
        "El directorio no acredita productos, capacidad, certificados ni cotizaciones.",
        "/suppliers",
        "workflow",
        "proveedor proveedores empresa empresas nit razon social abastecimiento compras "
        "cotizacion cotizaciones lista corta comparar",
    ),
    Capability(
        "relationship.review",
        "Revisar una relación con una organización",
        "Verificaciones por fuente, identidad seleccionada y decisión responsable del caso.",
        "La falta de evidencia nunca se convierte en aprobación ni en ausencia de hallazgos.",
        "/screening",
        "workflow",
        "revisar revision relacion contraparte debida diligencia screening sanciones ofac onu "
        "listas cumplimiento kyb riesgo organizacion",
    ),
    Capability(
        "markets.territory",
        "Perfil territorial por departamento o municipio",
        "Contexto económico, demográfico y laboral oficial con base geográfica DIVIPOLA.",
        "Es contexto territorial; no mide ventas ni demanda de un producto.",
        "/markets",
        "workflow",
        "territorio territorial mercado mercados departamento municipio poblacion pib economia "
        "dane divipola region empleo",
    ),
    Capability(
        "markets.surveys",
        "Encuestas publicadas de consumo y hogares",
        "Celdas publicadas de gasto, cultura, lectura, uso del tiempo y tecnología.",
        "Solo estimaciones publicadas y revisadas, con su denominador original.",
        "/markets",
        "workflow",
        "encuesta encuestas consumo consumidor hogares gasto cultura lectura tiempo tic "
        "tecnologia audiencia enph ecv",
    ),
    Capability(
        "scenarios.templates",
        "Escenarios con supuestos explícitos",
        "Pintura, lavandería y costo entregado a partir de entradas con unidad y origen.",
        "Un escenario no es demanda observada ni un pronóstico validado.",
        "/scenarios",
        "scenario_template",
        "escenario escenarios supuesto supuestos pintura lavanderia costo entregado flete "
        "simulacion estimar calcular",
    ),
    Capability(
        "investigations.plan",
        "Preparar una investigación acotada",
        "Un plan con preguntas soportadas y fuentes candidatas para revisar.",
        "La ejecución completa y reanudable de investigaciones aún no está disponible.",
        "/investigations",
        "workflow",
        "investigar investigacion investigaciones pregunta preguntas fuentes plan analisis",
    ),
)


def normalize(text: str) -> str:
    folded = unicodedata.normalize("NFKD", text.casefold())
    return " ".join("".join(c for c in folded if not unicodedata.combining(c)).split())


def _matches(query: str, haystack: str) -> bool:
    words = normalize(haystack).split()
    return all(any(word.startswith(token) for word in words) for token in normalize(query).split())


def _allowed(principal: Principal, action: str) -> bool:
    resource = ResourceRef(
        resource_type="workspace_search", resource_id="query", tenant_id=principal.tenant_id
    )
    return _POLICY.authorize(principal, action, resource).allowed


class WorkspaceSearchService:
    def __init__(self, services: Any) -> None:
        self._services = services

    def companies(self, query: str, _context: ReadContext) -> CompanyGroup:
        directory = self._services.company_directory
        if directory is None:
            return CompanyGroup(status="not_configured", safe_code="COMPANY_DIRECTORY_DISABLED")
        if len(query.strip()) < 3:
            return CompanyGroup(status="query_too_short", safe_code="SEARCH_QUERY_TOO_SHORT")
        raw = directory.discover(query.strip(), SEARCH_GROUP_LIMIT + 1)
        candidates = raw["candidates"]
        return CompanyGroup(
            status="ok",
            items=[
                CompanyHit(
                    candidate_id=item["candidate_id"],
                    name=item["name"],
                    identifier_masked=item["identifier_masked"],
                    source_ids=item["source_ids"][:10],
                    match_method=item["match_method"],
                )
                for item in candidates[:SEARCH_GROUP_LIMIT]
            ],
            truncated=len(candidates) > SEARCH_GROUP_LIMIT or bool(raw["truncated"]),
            partial=bool(raw.get("partial", False)),
        )

    def territories(self, query: str, context: ReadContext) -> TerritoryGroup:
        page = self._services.geographies.search(
            GeographySearchRequest(
                query=query, schemes=["DIVIPOLA"], levels=["department", "municipality"]
            ),
            CursorPageRequest(limit=SEARCH_GROUP_LIMIT + 1),
            context,
        )
        units = [
            unit
            for unit in page.items
            if unit.scheme == "DIVIPOLA" and unit.level in {"department", "municipality"}
        ]
        return TerritoryGroup(
            status="ok",
            items=[
                TerritoryHit(
                    geography_id=unit.geography_id,
                    scheme="DIVIPOLA",
                    level=unit.level,
                    code=unit.code,
                    name=unit.name,
                    parent_geography_id=unit.parent_geography_id,
                    geography_version_id=unit.geography_version_id,
                )
                for unit in units[:SEARCH_GROUP_LIMIT]
            ],
            truncated=len(units) > SEARCH_GROUP_LIMIT or page.next_cursor is not None,
        )

    def questions(self, query: str, principal: Principal) -> QuestionGroup:
        found = [
            QuestionHit(
                capability_id=item.capability_id,
                title=item.title,
                answers=item.answers,
                limitation=item.limitation,
                route=item.route,
                kind=item.kind,
            )
            for item in CAPABILITIES
            if _matches(query, f"{item.title} {item.answers} {item.keywords}")
        ]
        reader = self._services.decision_reads
        if reader is not None and _allowed(principal, "geography:read"):
            from cpdi_api.decision_models import DecisionCatalog

            catalog = DecisionCatalog.model_validate(reader.catalog())
            for recipe in catalog.recipes:
                haystack = " ".join((recipe.title, *recipe.dimensions, *recipe.numbers))
                if _matches(query, haystack):
                    found.append(
                        QuestionHit(
                            capability_id="decision." + recipe.recipe_id,
                            title=recipe.title,
                            answers="Agregados publicados por departamento y año, con recibos.",
                            limitation=(recipe.limitations[0] if recipe.limitations else "")[:500],
                            route="/investigations",
                            kind="reviewed_recipe",
                        )
                    )
        return QuestionGroup(
            status="ok",
            items=found[:SEARCH_GROUP_LIMIT],
            truncated=len(found) > SEARCH_GROUP_LIMIT,
        )

    def cases(self, query: str, context: ReadContext) -> CaseGroup:
        with self._services.application_state.read(context) as session:
            page = session.case_library.list(
                LibraryFilters(query=query), context, limit=SEARCH_GROUP_LIMIT
            )
        return CaseGroup(
            status="ok",
            items=[
                CaseHit(
                    case_id=item.case_id,
                    title=item.title,
                    kind=item.kind,
                    status=item.status,
                    revision=item.revision,
                    owner=item.owner,
                    updated_at=item.updated_at,
                )
                for item in page.items
            ],
            truncated=page.next_cursor is not None,
        )

    def sources(self, query: str, context: ReadContext) -> SourceGroup:
        result = self._services.catalog.search_assets(
            CatalogSearchRequest(query=query, limit=SEARCH_GROUP_LIMIT + 1), context
        )
        return SourceGroup(
            status="ok",
            items=[
                SourceHit(
                    asset_id=item.asset_id,
                    title=item.title or item.asset_id,
                    resource_kind=item.resource_kind,
                    source_system_id=item.source_system_id,
                    publisher_name=item.publisher_name,
                    status=item.status,
                    access_class=item.access_class,
                )
                for item in result.items[:SEARCH_GROUP_LIMIT]
            ],
            truncated=len(result.items) > SEARCH_GROUP_LIMIT or result.next_cursor is not None,
        )

    async def search(
        self, query: str, principal: Principal, context: ReadContext, *, private: bool
    ) -> WorkspaceSearch:
        plan: list[tuple[str, str | None, Callable[[], Any]]] = [
            ("companies", "entity:read", lambda: self.companies(query, context)),
            ("territories", "geography:read", lambda: self.territories(query, context)),
            ("questions", None, lambda: self.questions(query, principal)),
        ]
        if private:
            plan.append(("cases", "case:read", lambda: self.cases(query, context)))
        plan.append(("sources", "catalog:read", lambda: self.sources(query, context)))
        logger = self._services.logger

        async def run(kind: str, action: str | None, reader: Callable[[], Any]):
            model = _GROUPS[kind]
            if action and not _allowed(principal, action):
                return model(status="not_authorized", safe_code="SEARCH_GROUP_NOT_AUTHORIZED")
            if kind == "cases" and principal.tenant_id is None:
                return model(status="not_authorized", safe_code="TENANT_CONTEXT_REQUIRED")
            loop = asyncio.get_running_loop()
            try:
                return await asyncio.wait_for(
                    loop.run_in_executor(_EXECUTOR, reader), timeout=DEADLINES[kind]
                )
            except TimeoutError:
                return model(status="unavailable", safe_code="SEARCH_GROUP_DEADLINE")
            except (Forbidden, Unauthorized):
                return model(status="not_authorized", safe_code="SEARCH_GROUP_NOT_AUTHORIZED")
            except ContractViolation as error:
                return model(status="unavailable", safe_code=error.to_error_detail().code)
            except (ValidationError, KeyError, TypeError, ValueError):
                return model(status="unavailable", safe_code="SEARCH_GROUP_RESPONSE_INVALID")
            except Exception:  # reported as an unavailable group, never as an empty match
                logger.error("workspace_search_group_failed", group=kind)
                return model(status="unavailable", safe_code="SEARCH_GROUP_FAILED")

        groups = await asyncio.gather(*(run(*item) for item in plan))
        return WorkspaceSearch(
            query=query,
            scope="private" if private else "public",
            groups=list(groups),
            deadline_ms=int(max(DEADLINES.values()) * 1000),
        )
