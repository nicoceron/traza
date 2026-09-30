"""P20 executes one leased investigation step through a closed capability adapter.

Every adapter calls an existing bounded reader with typed parameters from the
approved plan. Source reads happen outside SQLite transactions; P05 alone claims,
heartbeats and completes steps. Nothing here accepts SQL, URLs or free text as an
instruction, and no reader output can add a capability, host or step.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import re
from collections.abc import Callable
from datetime import UTC, date, datetime
from decimal import Decimal

from pydantic import ValidationError
from starlette.concurrency import run_in_threadpool

from cpdi_api.decision_models import DecisionCatalog, DecisionResult
from cpdi_api.organization_models import OrganizationScreening
from cpdi_api.survey_brief_models import SurveyBrief
from cpdi_contracts import ContractViolation, canonical_json_dumps, canonical_json_hash
from cpdi_contracts.investigations import (
    LOCATOR_HOSTS,
    ObservationDraft,
    PlanContext,
    StepClaim,
    StepOutcome,
    decimal_text,
)
from cpdi_contracts.opportunities import BuyerResult, BuyerScope

SAFE_CODE = re.compile(r"^[A-Z][A-Z0-9_]{2,79}$")
PRIMARY_METRIC = {
    "crop-supply": "production_tonnes",
    "tourism-register": "registrations",
    "public-contracts": "contracts",
    "procurement-methods": "contracts",
    "procurement-sectors": "contracts",
}
EXTRA_FIELDS = {
    "value_cop": "Valor registrado",
    "harvested_hectares": "Área cosechada",
    "yield_t_ha": "Rendimiento",
}
SCREENING_LABELS = {"OFAC_SDN": "OFAC SDN", "UN_SECURITY_COUNCIL": "Lista consolidada ONU"}
STAGE_LABELS = {
    "plans": "SECOP: planes anuales publicados",
    "processes": "SECOP: procesos publicados",
    "contracts": "SECOP: contratos registrados",
}


def _aware(value: str | datetime) -> datetime:
    stamp = value if isinstance(value, datetime) else datetime.fromisoformat(value)
    if stamp.tzinfo is None:
        raise ValueError("INVESTIGATION_SOURCE_TIME_NAIVE")
    return stamp.astimezone(UTC)


def _text(value: object, limit: int = 4000) -> str | None:
    if value is None:
        return None
    text = " ".join(str(value).split())
    return text[:limit] if text else None


def _fact(field: str, label: str, value: object, kind: str = "text", unit: str | None = None):
    if kind == "number":
        rendered = decimal_text(value)
    elif kind == "boolean":
        rendered = None if value is None else ("true" if value else "false")
    else:
        rendered = _text(value)
    return {"field": field, "label": label, "kind": kind, "value": rendered, "unit": unit}


def _url(value: str | None) -> str | None:
    """Only allowlisted official HTTPS hosts survive as clickable locators."""
    if not value or not value.startswith("https://"):
        return None
    host = value[8:].split("/", 1)[0].lower()
    return value if host in LOCATOR_HOSTS else None


def _record(value: str) -> str:
    return value if len(value) <= 300 else "sha256:" + canonical_json_hash(value)


def _limitations(values) -> list[str]:
    return [text[:500] for text in (_text(item, 500) for item in values or []) if text][:10]


def _size(value) -> int:
    return len(canonical_json_dumps(value).encode())


def _iso_date(value: str | None) -> date | None:
    if not value or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}(?:[T ].*)?", value):
        return None
    try:
        return date.fromisoformat(value[:10])
    except ValueError:
        return None


class InvestigationExecutor:
    """Closed adapters over already-bounded readers; P05 remains the only writer."""

    def __init__(self, services, *, heartbeat_seconds: float = 60.0):
        self.services = services
        self.state = services.application_state
        self.heartbeat_seconds = heartbeat_seconds
        self.adapters: dict[str, Callable] = {
            "company_directory_lookup": self._directory,
            "organization_screening": self._screening,
            "procurement_stage_lookup": self._procurement,
            "decision_recipe_read": self._decision,
            "consumer_survey_brief": self._survey,
            "territory_comparison": self._comparison,
        }

    # Availability ------------------------------------------------------------
    def plan_context(self) -> PlanContext:
        services = self.services
        available: list[str] = []
        departments: dict[str, str] = {}
        if services.company_directory is not None:
            available.append("company_directory_lookup")
        if services.organization_reads is not None:
            available.append("organization_screening")
        if services.opportunity_reads is not None:
            available.append("procurement_stage_lookup")
        if services.survey_briefs is not None:
            available.append("consumer_survey_brief")
        if services.decision_reads is not None:
            try:
                catalog = DecisionCatalog.model_validate(services.decision_reads.catalog())
            except (ValidationError, ContractViolation):
                catalog = None
            if catalog is not None:
                departments = {item.code: item.name for item in catalog.departments}
                available.extend(["decision_recipe_read", "territory_comparison"])
        return PlanContext(available=available, departments=departments)

    # P05 transactions --------------------------------------------------------
    def _write(self, context, method, *args, **kwargs):
        with self.state.write(context) as session:
            return getattr(session.investigations, method)(*args, context, **kwargs)

    def _read(self, context, method, *args, **kwargs):
        with self.state.read(context) as session:
            return getattr(session.investigations, method)(*args, context, **kwargs)

    async def _heartbeat(self, claim: StepClaim, context):
        while True:
            await asyncio.sleep(self.heartbeat_seconds)
            try:
                claim = await run_in_threadpool(self._write, context, "heartbeat", claim)
            except ContractViolation:
                return

    async def execute_next(self, run_id, context, *, executor, ticket=None):
        """Claim and execute at most one step; return the persisted run and step state."""
        claim = await run_in_threadpool(
            self._write, context, "claim", run_id, executor=executor, ticket=ticket
        )
        if claim is None:
            return await run_in_threadpool(self._write_read_run, context, run_id), None
        pulse = asyncio.create_task(self._heartbeat(claim, context))
        try:
            async with asyncio.timeout(claim.limits.timeout_seconds):
                outcome = await self.adapters[claim.capability_id](claim, context)
        except TimeoutError:
            outcome = StepOutcome(state="failed", error_code="STEP_TIMEOUT")
        except ContractViolation as error:
            code = error.to_error_detail().code
            outcome = StepOutcome(
                state="failed", error_code=code if SAFE_CODE.match(code) else "SOURCE_READ_FAILED"
            )
        except (ValidationError, ValueError, KeyError, TypeError):
            # Reader output that fails its contract is never retained as evidence.
            outcome = StepOutcome(state="failed", error_code="SOURCE_RESPONSE_INVALID")
        except asyncio.CancelledError:
            # The lease stays; after expiry P05 reclaims the step for a later attempt.
            raise
        except Exception:
            outcome = StepOutcome(state="failed", error_code="SOURCE_READ_FAILED")
        finally:
            pulse.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await pulse
        run = await run_in_threadpool(self._write, context, "complete", claim, outcome)
        return run, next(step for step in run.steps if step.step_id == claim.step_id)

    def _write_read_run(self, context, run_id):
        # A read-only session bound to the same caller context; no write lock is taken.
        with self.state.read(context) as session:
            return session.investigations.run(run_id, context)

    # Adapters ----------------------------------------------------------------
    async def _directory(self, claim: StepClaim, context) -> StepOutcome:
        service = self.services.company_directory
        params = claim.parameters
        result = await run_in_threadpool(service.discover, params["query"], params["limit"])
        freshness = result["freshness"]
        observed = _aware(freshness["observed_at"])
        revision = _text(freshness.get("revision_id"), 300) or "sin-revision-declarada"
        candidates = result["candidates"][: claim.limits.max_rows - 1]
        drafts = [
            {
                "kind": "directory_search",
                "processing": "original_observation",
                "label": f"Directorio de empresas: {result['query']}"[:500],
                "facts": [
                    _fact("query", "Consulta enviada", result["query"]),
                    _fact("candidate_count", "Candidatos devueltos", len(candidates), "number"),
                    _fact("truncated", "Resultado truncado", result["truncated"], "boolean"),
                    _fact("partial", "Búsqueda parcial", result["partial"], "boolean"),
                    _fact("ambiguous", "Resultado ambiguo", result["ambiguous"], "boolean"),
                    _fact(
                        "sources_loaded",
                        "Fuentes consultadas",
                        ", ".join(result["coverage"]["source_ids"]) or "ninguna",
                    ),
                    _fact("freshness", "Frescura", freshness.get("status")),
                ],
                "locator": {
                    "source_id": "company-directory",
                    "source_url": None,
                    "source_revision": revision,
                    "retrieved_at": observed,
                    "record": f"query:{result['kind']}",
                    "content_sha256": canonical_json_hash(candidates),
                    "query_sha256": canonical_json_hash(params),
                },
                "limitations": _limitations(result.get("warnings")),
            }
        ]
        for candidate in candidates:
            drafts.append(
                {
                    "kind": "directory_candidate",
                    "processing": "original_observation",
                    "label": candidate["name"],
                    "entity": {
                        "kind": "organization",
                        "label": candidate["name"],
                        "key": candidate["candidate_id"],
                        "identifier": candidate.get("identifier_masked"),
                        "identifier_scheme": candidate.get("identifier_scheme"),
                    },
                    "facts": [
                        _fact("match_method", "Método de coincidencia", candidate["match_method"]),
                        _fact(
                            "identity_status", "Estado de identidad", candidate["identity_status"]
                        ),
                        _fact(
                            "observation_count",
                            "Registros fuente",
                            candidate["observation_count"],
                            "number",
                        ),
                        _fact(
                            "literal_name_conflict",
                            "Conflicto de nombre literal",
                            candidate["literal_name_conflict"],
                            "boolean",
                        ),
                        _fact(
                            "check_digit_status",
                            "Dígito de verificación",
                            candidate.get("check_digit_status"),
                        ),
                        _fact("source_ids", "Fuentes", ", ".join(candidate["source_ids"])),
                    ],
                    "locator": {
                        "source_id": (candidate["source_ids"] or ["company-directory"])[0],
                        "source_url": None,
                        "source_revision": _text(",".join(candidate["source_revision_ids"]), 300)
                        or revision,
                        "retrieved_at": observed,
                        "record": candidate["candidate_id"],
                        "content_sha256": canonical_json_hash(candidate),
                    },
                    "limitations": [
                        "Observación de registro; no es la entidad canónica ni prueba capacidad."
                    ],
                }
            )
        return StepOutcome(
            state="partial" if result["partial"] else "succeeded",
            error_code="SOURCE_PARTIAL" if result["partial"] else None,
            observations=[ObservationDraft.model_validate(item) for item in drafts],
            rows_read=int(result["search"].get("total_candidates_scanned", 0)),
            bytes_read=_size(result),
        )

    async def _screening(self, claim: StepClaim, context) -> StepOutcome:
        raw = await self.services.organization_reads.screening(claim.parameters["name"])
        screening = OrganizationScreening.model_validate(raw)
        drafts, statuses, calls, size = [], [], 0, 0
        per_source = max(1, (claim.limits.max_rows - len(screening.checks)) // 2)
        for check in screening.checks:
            statuses.append(check.status)
            if check.status == "unavailable":
                continue
            evidence = check.evidence[0]
            if check.cache_status in {"fetched", "partial"}:
                calls += len(check.evidence)
            size += sum(item.source_bytes for item in check.evidence)
            label = SCREENING_LABELS[check.source_id]
            locator = {
                "source_id": check.source_id,
                "source_url": _url(evidence.source_url),
                "source_revision": check.list_version,
                "retrieved_at": check.checked_at,
                "record": f"name:{check.normalization_version}",
                "content_sha256": evidence.projection_sha256,
            }
            drafts.append(
                {
                    "kind": "screening_check",
                    "processing": "original_observation",
                    "label": label,
                    "facts": [
                        _fact("status", "Estado de la verificación", check.status),
                        _fact("candidate_count", "Candidatos", len(check.candidates), "number"),
                        _fact(
                            "primary_checked",
                            "Organizaciones revisadas",
                            check.primary_organizations_checked,
                            "number",
                        ),
                        _fact(
                            "aliases_complete", "Alias completos", check.aliases_complete, "boolean"
                        ),
                        _fact("truncated", "Candidatos truncados", check.truncated, "boolean"),
                        _fact("cache_status", "Lectura", check.cache_status),
                        _fact("source_updated_at", "Actualización fuente", check.source_updated_at),
                        _fact("not_checked", "No consultado", ", ".join(check.not_checked)),
                        _fact("errors", "Errores", ", ".join(check.errors)),
                    ],
                    "locator": locator,
                    "limitations": [
                        "Coincidencia por nombre normalizado; no es identidad ni hallazgo "
                        "confirmado. Sin candidatos no es una autorización."
                    ],
                }
            )
            for candidate in check.candidates[:per_source]:
                drafts.append(
                    {
                        "kind": "screening_candidate",
                        "processing": "original_observation",
                        "label": candidate.name[:500],
                        "entity": {
                            "kind": "sanctions_listing",
                            "label": candidate.name[:500],
                            "key": f"{check.source_id}:{candidate.listing_id}",
                            "identifier": candidate.listing_id,
                            "identifier_scheme": check.source_id,
                        },
                        "facts": [
                            _fact("matched_name", "Nombre coincidente", candidate.matched_name),
                            _fact("method", "Método", candidate.method),
                            _fact("programs", "Programas", candidate.programs),
                            _fact("listed_on", "Fecha literal de listado", candidate.listed_on),
                        ],
                        "locator": {**locator, "record": f"listing:{candidate.listing_id}"},
                        "limitations": ["Candidato por nombre; requiere revisión humana."],
                    }
                )
        if not drafts:
            return StepOutcome(state="failed", error_code="SOURCE_UNAVAILABLE", source_calls=calls)
        complete = all(status in {"matched", "no_name_candidate"} for status in statuses)
        return StepOutcome(
            state="succeeded" if complete else "partial",
            error_code=None if complete else "SOURCE_PARTIAL",
            observations=[ObservationDraft.model_validate(item) for item in drafts],
            source_calls=calls,
            rows_read=sum(
                check.primary_organizations_checked + check.strong_aliases_checked
                for check in screening.checks
            ),
            bytes_read=size,
        )

    async def _procurement(self, claim: StepClaim, context) -> StepOutcome:
        params = claim.parameters
        scope = BuyerScope(
            stage=params["stage"],
            term=params["term"],
            year=params["year"],
            department=params["department"],
            limit=params["limit"],
        )
        result = BuyerResult.model_validate(await self.services.opportunity_reads.read(scope))
        snapshot = result.snapshot
        if snapshot.scope != scope:
            raise ValueError("INVESTIGATION_SCOPE_MISMATCH")
        observed = _aware(snapshot.observed_at)
        dataset = snapshot.dataset_id
        base = {
            "source_id": f"socrata:{dataset}",
            "source_url": _url(snapshot.source_url),
            "source_revision": snapshot.source_revision,
            "retrieved_at": observed,
            "query_sha256": snapshot.query_sha256,
        }
        geography = (
            {
                "code": scope.department,
                "name": _text(params.get("department_name"), 300) or scope.department,
                "basis": "Departamento de registro del comprador (filtro de la consulta)",
            }
            if scope.department
            else None
        )
        drafts = [
            {
                "kind": "procurement_search",
                "processing": "original_observation",
                "label": STAGE_LABELS[scope.stage],
                "facts": [
                    _fact("query", "Frase literal", scope.term),
                    _fact("stage", "Etapa", scope.stage),
                    _fact("year", "Año", scope.year, "number"),
                    _fact("department", "Departamento", scope.department or "Nacional"),
                    _fact(
                        "returned_count", "Registros devueltos", snapshot.returned_count, "number"
                    ),
                    _fact("truncated", "Resultado truncado", snapshot.truncated, "boolean"),
                    _fact("date_basis", "Base de fecha", snapshot.date_basis),
                    _fact("geography_basis", "Base geográfica", snapshot.geography_basis),
                    _fact("cache_state", "Lectura", result.cache_state),
                ],
                "geography": geography,
                "period": str(scope.year),
                "locator": {
                    **base,
                    "record": snapshot.snapshot_id,
                    "content_sha256": snapshot.projection_sha256,
                },
                "limitations": _limitations(snapshot.limitations),
            }
        ]
        for row in snapshot.rows[: claim.limits.max_rows - 1]:
            buyer_key = f"buyer:{row.buyer_identifier or row.buyer_name}"[:300]
            drafts.append(
                {
                    "kind": "procurement_record",
                    "processing": "original_observation",
                    "label": row.record_id,
                    "entity": {
                        "kind": "public_buyer",
                        "label": row.buyer_name,
                        "key": buyer_key,
                        "identifier": row.buyer_identifier,
                        "identifier_scheme": "Identificador literal del comprador en SECOP",
                    },
                    "facts": [
                        _fact("buyer_name", "Entidad compradora", row.buyer_name),
                        _fact("buyer_department", "Departamento literal", row.buyer_department),
                        _fact("buyer_city", "Ciudad literal", row.buyer_city),
                        _fact("description", "Descripción publicada", row.description),
                        _fact("classification", "Clasificación publicada", row.classification),
                        _fact("source_status", "Estado literal", row.source_status),
                        _fact("reference_date", "Fecha publicada", row.reference_date),
                        _fact("end_date", "Fecha de fin publicada", row.end_date),
                    ],
                    "geography": geography,
                    "period": str(scope.year),
                    "event_date": _iso_date(row.reference_date),
                    "relation": {
                        "relation_type": "procurement_buyer_of_record",
                        "source_key": buyer_key,
                        "source_label": row.buyer_name,
                        "target_key": f"record:{dataset}:{row.source_row_id}"[:300],
                        "target_label": row.record_id,
                    },
                    "locator": {
                        **base,
                        "source_url": _url(row.source_url) or base["source_url"],
                        "record": _record(row.source_row_id),
                        "content_sha256": canonical_json_hash(row.model_dump(mode="json")),
                    },
                    "limitations": [
                        "Coincidencia literal; no acredita ajuste, vigencia ni oportunidad abierta."
                    ],
                }
            )
        return StepOutcome(
            state="partial" if snapshot.truncated else "succeeded",
            error_code="RESULT_TRUNCATED" if snapshot.truncated else None,
            observations=[ObservationDraft.model_validate(item) for item in drafts],
            source_calls=3 if result.cache_state == "fetched" else 0,
            rows_read=snapshot.returned_count,
            bytes_read=_size(snapshot.model_dump(mode="json")),
        )

    async def _decision(self, claim: StepClaim, context) -> StepOutcome:
        params = claim.parameters
        recipe_id, department, year = params["recipe_id"], params["department"], params["year"]
        raw = await self.services.decision_reads.read(recipe_id, department, year)
        result = DecisionResult.model_validate(raw)
        if (result.recipe.recipe_id, result.department.code, result.year) != (
            recipe_id,
            department,
            year,
        ):
            raise ValueError("INVESTIGATION_SCOPE_MISMATCH")
        receipt = next(item for item in result.evidence if item.year == year)
        metric = PRIMARY_METRIC[recipe_id]
        dimensions = result.recipe.dimensions
        current = [row for row in result.rows if row.year == year]
        prior = {
            tuple(getattr(row, key) for key in dimensions): row
            for row in result.rows
            if row.year == year - 1
        }
        ranked = sorted(
            current,
            key=lambda row: (
                -(getattr(row, metric) or 0),
                json.dumps([getattr(row, key) for key in dimensions], ensure_ascii=False),
            ),
        )
        kept = ranked[: claim.limits.max_rows - 1]
        geography = {
            "code": department,
            "name": result.department.name,
            "basis": "Departamento publicado por la fuente para el grupo agregado",
        }
        base = {
            "source_id": f"socrata:{result.recipe.dataset_id}",
            "source_url": _url(result.recipe.source_url),
            "source_revision": receipt.revision_id,
            "retrieved_at": _aware(receipt.retrieved_at),
            "content_sha256": receipt.body_sha256,
            "query_sha256": canonical_json_hash(receipt.query),
        }
        units = result.recipe.units
        drafts = [
            {
                "kind": "aggregate_read",
                "processing": "original_observation",
                "label": f"{result.recipe.title} · {result.department.name}",
                "facts": [
                    _fact("year", "Año", year, "number"),
                    _fact("group_count", "Grupos en el año", len(current), "number"),
                    _fact("retained_groups", "Grupos retenidos", len(kept), "number"),
                    _fact("truncated", "Grupos truncados", len(current) > len(kept), "boolean"),
                    _fact("cache_status", "Lectura", result.cache_status),
                    _fact(
                        "empty_periods",
                        "Periodos sin grupos",
                        ", ".join(str(item) for item in result.empty_periods) or "ninguno",
                    ),
                ],
                "geography": geography,
                "period": str(year),
                "locator": {**base, "record": f"{recipe_id}:{department}:{year}"},
                "limitations": _limitations(result.recipe.limitations),
            }
        ]
        for row in kept:
            key = tuple(getattr(row, item) for item in dimensions)
            label = " · ".join(str(value) if value is not None else "Sin etiqueta" for value in key)
            before = prior.get(key)
            numbers = [
                _fact(
                    "value", "Valor observado", getattr(row, metric), "number", units.get(metric)
                ),
                _fact("year", "Año", year, "number"),
                _fact("records", "Filas fuente", row.records, "number", units.get("records")),
                _fact(
                    "prior_value",
                    f"Valor {year - 1} con la misma clave",
                    getattr(before, metric, None) if before else None,
                    "number",
                    units.get(metric),
                ),
            ]
            for extra, title in EXTRA_FIELDS.items():
                if hasattr(row, extra):
                    numbers.append(
                        _fact(extra, title, getattr(row, extra), "number", units.get(extra))
                    )
            drafts.append(
                {
                    "kind": "aggregate_group",
                    "processing": "original_observation",
                    "label": label[:500],
                    "facts": numbers,
                    "geography": geography,
                    "period": str(year),
                    "locator": {
                        **base,
                        "record": _record("group:" + json.dumps(list(key), ensure_ascii=False)),
                    },
                    "limitations": _limitations(row.warnings),
                }
            )
        stale = result.cache_status == "stale"
        state = "partial" if stale or not current or len(current) > len(kept) else "succeeded"
        code = (
            "SOURCE_STALE"
            if stale
            else "NO_GROUPS_IN_PERIOD"
            if not current
            else "RESULT_TRUNCATED"
            if len(current) > len(kept)
            else None
        )
        fetched = result.cache_status == "fetched"
        return StepOutcome(
            state=state,
            error_code=code,
            observations=[ObservationDraft.model_validate(item) for item in drafts],
            source_calls=2 if fetched else 0,
            rows_read=len(result.rows),
            bytes_read=sum(item.size_bytes for item in result.evidence) if fetched else 0,
        )

    async def _survey(self, claim: StepClaim, context) -> StepOutcome:
        raw = await run_in_threadpool(self.services.survey_briefs.build, "", "", 20)
        brief = SurveyBrief.model_validate(raw)
        read_at = datetime.now(UTC)
        drafts = [
            {
                "kind": "survey_brief",
                "processing": "original_observation",
                "label": brief.title[:500],
                "facts": [
                    _fact("status", "Estado", brief.status),
                    _fact("indicator_count", "Indicadores publicados", brief.total, "number"),
                    _fact("truncated", "Resultado truncado", brief.truncated, "boolean"),
                ],
                "locator": {
                    "source_id": "dane-survey-briefs",
                    "source_url": None,
                    "source_revision": f"registry:{brief.registry_revision[:48]}",
                    "retrieved_at": read_at,
                    "record": brief.brief_id,
                    "content_sha256": brief.result_hash,
                },
                "limitations": _limitations([*brief.limitations, *brief.unanswered_questions]),
            }
        ]
        for item in brief.items[: claim.limits.max_rows - 1]:
            interval = item.confidence_interval
            drafts.append(
                {
                    "kind": "survey_indicator",
                    "processing": "original_observation",
                    # The same published label recurs per domain; the domain keeps it distinct.
                    "label": f"{item.label} · {item.geography.label}"[:500],
                    "facts": [
                        _fact("value", "Estimación publicada", item.value, "number", "%"),
                        _fact("population", "Población / denominador", item.population),
                        _fact("geography", "Dominio publicado", item.geography.label),
                        _fact(
                            "lower",
                            "Límite inferior",
                            interval.lower if interval else None,
                            "number",
                            "%",
                        ),
                        _fact(
                            "upper",
                            "Límite superior",
                            interval.upper if interval else None,
                            "number",
                            "%",
                        ),
                        _fact("vintage", "Edición", item.vintage),
                    ],
                    "period": item.period[:40],
                    "locator": {
                        "source_id": f"dane:{item.study_id}",
                        "source_url": _url(item.source_url),
                        "source_revision": f"sha256:{item.source_sha256}",
                        "retrieved_at": read_at,
                        "record": _record(
                            f"{item.source_locator.worksheet}!{item.source_locator.cell}"
                        ),
                        "content_sha256": item.source_sha256,
                    },
                    "limitations": _limitations(item.limitations),
                }
            )
        partial = brief.status != "published_context"
        return StepOutcome(
            state="partial" if partial else "succeeded",
            error_code="PUBLISHED_CONTEXT_PARTIAL" if partial else None,
            observations=[ObservationDraft.model_validate(value) for value in drafts],
            rows_read=brief.total,
            bytes_read=_size(raw),
        )

    async def _comparison(self, claim: StepClaim, context) -> StepOutcome:
        inputs = await run_in_threadpool(self._read_dependencies, context, claim)
        left_step, right_step = claim.depends_on
        params = claim.parameters

        def groups(step_id):
            return {
                item.label: item
                for item in inputs
                if item.step_id == step_id and item.kind == "aggregate_group"
            }

        def value(item, field):
            return next((fact for fact in item.facts if fact.field == field), None)

        left, right = groups(left_step), groups(right_step)
        drafts = []
        shared = sorted(
            (label for label in left if label in right),
            key=lambda label: (-Decimal(value(left[label], "value").value or "0"), label),
        )
        for label in shared[: claim.limits.max_rows]:
            a, b = left[label], right[label]
            first, second = value(a, "value"), value(b, "value")
            if first is None or second is None or first.value is None or second.value is None:
                continue
            if first.unit != second.unit:
                continue
            drafts.append(
                {
                    "kind": "comparison_row",
                    "processing": "deterministic_calculation",
                    "label": label,
                    "facts": [
                        _fact(
                            "left_value",
                            f"Valor {a.geography.name}",
                            first.value,
                            "number",
                            first.unit,
                        ),
                        _fact(
                            "right_value",
                            f"Valor {b.geography.name}",
                            second.value,
                            "number",
                            second.unit,
                        ),
                        _fact("left_name", "Departamento A", a.geography.name),
                        _fact("right_name", "Departamento B", b.geography.name),
                        _fact("year", "Año", params["year"], "number"),
                    ],
                    "period": a.period,
                    "derived_from": [a.observation_id, b.observation_id],
                    "locator": {
                        "source_id": "investigation-observations",
                        "source_url": None,
                        "source_revision": canonical_json_hash([a.sha256, b.sha256])[:40],
                        "retrieved_at": max(a.locator.retrieved_at, b.locator.retrieved_at),
                        "record": _record(f"{params['recipe_id']}:{label}"),
                        "content_sha256": canonical_json_hash([a.sha256, b.sha256]),
                    },
                    "limitations": [
                        "Misma receta, año, unidad y clave de grupo; no ordena territorios ni "
                        "declara un ganador."
                    ],
                }
            )
        if not drafts:
            return StepOutcome(state="failed", error_code="NO_COMPARABLE_GROUPS")
        return StepOutcome(
            state="succeeded",
            observations=[ObservationDraft.model_validate(item) for item in drafts],
            rows_read=len(inputs),
        )

    def _read_dependencies(self, context, claim):
        with self.state.read(context) as session:
            return session.investigations.dependency_observations(claim, context)
