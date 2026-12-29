"""Durable, bounded investigations over closed approved capabilities.

A question never becomes SQL, a URL, a join, a source choice or an invented step.
Deterministic, versioned topic rules and explicit user choices select steps from
the code-owned capability registry below. Everything else is retained as an
explicit unanswered subquestion with its reason. Observations are immutable,
hashed and carry an exact source locator; the summary may only state what those
observations support. Tenant state stays in P05; this module has no I/O.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable, Mapping, Sequence
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Annotated, Literal, Self
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

from pydantic import (
    AfterValidator,
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    field_validator,
    model_validator,
)

from cpdi_contracts.buyer_intent import BuyerChannel, BuyerIndustry, IndustryDeclaration
from cpdi_contracts.canonical import canonical_json_hash
from cpdi_contracts.industry_crosswalk import load_industry_crosswalk
from cpdi_contracts.market_answerability import (
    REFUSED,
    EvidenceClass,
    PlanAnswerability,
    Population,
    answerability_cell,
    effective_channel,
    plan_answerability,
)

PLANNER_VERSION = "investigation-planner/1"
CAPABILITY_VERSION = "investigation-capabilities/1"
MAX_STEPS = 8
MAX_RUN_OBSERVATIONS = 400
MAX_ATTEMPTS = 3
LEASE_SECONDS = 300

Identifier = Annotated[
    str, Field(min_length=1, max_length=160, pattern=r"^[A-Za-z0-9][A-Za-z0-9._:-]*$")
]
Digest = Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]
Department = Annotated[str, Field(pattern=r"^[0-9]{2}$")]
Label = Annotated[str, Field(min_length=1, max_length=500)]
ShortText = Annotated[str, Field(min_length=1, max_length=300)]
ObservationId = Annotated[str, Field(pattern=r"^obs-[a-f0-9]{40}$")]
Stage = Literal["plans", "processes", "contracts"]
CapabilityId = Literal[
    "company_directory_lookup",
    "organization_screening",
    "procurement_stage_lookup",
    "decision_recipe_read",
    "consumer_survey_brief",
    "territory_comparison",
]
CapabilityKey = Literal[
    "company_directory_lookup",
    "organization_screening",
    "procurement_stage_lookup",
    "decision:procurement-methods",
    "decision:procurement-sectors",
    "decision:public-contracts",
    "decision:crop-supply",
    "decision:tourism-register",
    "consumer_survey_brief",
    "territory_comparison",
]
StepState = Literal["queued", "running", "succeeded", "partial", "failed", "cancelled", "skipped"]
RunState = Literal["queued", "running", "succeeded", "partial", "failed", "cancelled"]
TERMINAL_STEPS = frozenset({"succeeded", "partial", "failed", "cancelled", "skipped"})
Disposition = Literal[
    "no_approved_capability",
    "missing_scope",
    "capability_not_configured",
    "excluded_by_user",
    "step_budget",
    "channel_incompatible",
]
ObservationKind = Literal[
    "directory_search",
    "directory_candidate",
    "screening_check",
    "screening_candidate",
    "procurement_search",
    "procurement_record",
    "aggregate_read",
    "aggregate_group",
    "survey_brief",
    "survey_indicator",
    "comparison_row",
]
# Official hosts a retained locator may link to. Anything else stays a textual
# locator; source metadata can never add a host or an executable link.
LOCATOR_HOSTS = frozenset(
    {
        "www.datos.gov.co",
        "community.secop.gov.co",
        "www.colombiacompra.gov.co",
        "sanctionslistservice.ofac.treas.gov",
        "scsanctions.un.org",
        "www.dane.gov.co",
    }
)


class InvestigationModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, allow_inf_nan=False)


def _structural_literal(value: str | None, code: str, forbidden: str) -> str | None:
    """A literal phrase: single-spaced, no control characters, URLs or markup."""
    if value is None:
        return None
    if (
        value != " ".join(value.split())
        or any(ord(char) < 32 for char in value)
        or "://" in value
        or any(char in value for char in forbidden)
    ):
        raise ValueError(code)
    return value


class StepLimits(InvestigationModel):
    max_rows: Annotated[int, Field(ge=1, le=200)]
    max_bytes: Annotated[int, Field(ge=0, le=64 * 1024 * 1024)]
    timeout_seconds: Annotated[int, Field(ge=1, le=120)]
    max_source_calls: Annotated[int, Field(ge=0, le=6)]
    cost_units: Annotated[int, Field(ge=0, le=10)]


class Capability(InvestigationModel):
    capability_id: CapabilityId
    version: Literal["investigation-capabilities/1"] = CAPABILITY_VERSION
    title: ShortText
    description: Label
    source_ids: list[ShortText]
    processing: Literal["original_observation", "deterministic_calculation"]
    observation_kinds: list[ObservationKind]
    limits: StepLimits
    limitations: list[Label]


CAPABILITIES: dict[str, Capability] = {
    item.capability_id: item
    for item in (
        Capability(
            capability_id="company_directory_lookup",
            title="Búsqueda en el directorio de empresas",
            description=(
                "Candidatos de registros empresariales retenidos para el nombre o NIT literal "
                "indicado. La selección de identidad sigue siendo humana."
            ),
            source_ids=["company-directory"],
            processing="original_observation",
            observation_kinds=["directory_search", "directory_candidate"],
            limits=StepLimits(
                max_rows=21,
                max_bytes=1_048_576,
                timeout_seconds=15,
                max_source_calls=0,
                cost_units=1,
            ),
            limitations=[
                "Un registro en el directorio no prueba capacidad, actividad ni estado vigente.",
                "No se fusionan candidatos ni se elige el primero automáticamente.",
            ],
        ),
        Capability(
            capability_id="organization_screening",
            title="Verificación en listas OFAC SDN y ONU",
            description=(
                "Coincidencias por nombre normalizado en las listas públicas; cada candidato "
                "requiere revisión humana y ninguna ausencia es una autorización."
            ),
            source_ids=["OFAC_SDN", "UN_SECURITY_COUNCIL"],
            processing="original_observation",
            observation_kinds=["screening_check", "screening_candidate"],
            limits=StepLimits(
                max_rows=102,
                max_bytes=48 * 1024 * 1024,
                timeout_seconds=100,
                max_source_calls=3,
                cost_units=3,
            ),
            limitations=[
                "Solo organizaciones; PEP, procesos judiciales y medios adversos no se consultan.",
                "Sin candidatos dentro del alcance no equivale a aprobación ni a riesgo bajo.",
            ],
        ),
        Capability(
            capability_id="procurement_stage_lookup",
            title="Búsqueda literal en SECOP por etapa",
            description=(
                "Planes, procesos o contratos publicados que contienen la frase literal; "
                "cada etapa es una consulta independiente."
            ),
            source_ids=["socrata:9sue-ezhx", "socrata:p6dx-8zbt", "socrata:jbjy-vk9h"],
            processing="original_observation",
            observation_kinds=["procurement_search", "procurement_record"],
            limits=StepLimits(
                max_rows=51,
                max_bytes=3 * 2 * 1024 * 1024,
                timeout_seconds=60,
                max_source_calls=3,
                cost_units=2,
            ),
            limitations=[
                "Coincidencia literal, no equivalencia de producto ni oportunidad vigente.",
                "No se suman montos ni se unen planes, procesos y contratos.",
            ],
        ),
        Capability(
            capability_id="decision_recipe_read",
            title="Receta agregada revisada por departamento",
            description=(
                "Grupos agregados de una fuente pública para el departamento y año elegidos, "
                "con el año anterior como referencia."
            ),
            source_ids=["socrata:jbjy-vk9h", "socrata:uejq-wxrr", "socrata:thwd-ivmp"],
            processing="original_observation",
            observation_kinds=["aggregate_read", "aggregate_group"],
            limits=StepLimits(
                max_rows=51,
                max_bytes=2 * 2 * 1024 * 1024,
                timeout_seconds=50,
                max_source_calls=2,
                cost_units=2,
            ),
            limitations=[
                "Se retienen los 50 grupos de mayor valor del año elegido; el resto se declara "
                "truncado.",
                "Un grupo sin observación no significa actividad cero.",
            ],
        ),
        Capability(
            capability_id="consumer_survey_brief",
            title="Contexto publicado de acceso digital y uso de IA",
            description=(
                "Celdas revisadas de anexos oficiales DANE (ECV/ENTIC) reproducidas desde "
                "evidencia retenida; alcance nacional."
            ),
            source_ids=["dane-ecv", "dane-entic"],
            processing="original_observation",
            observation_kinds=["survey_brief", "survey_indicator"],
            limits=StepLimits(
                max_rows=21,
                max_bytes=1_048_576,
                timeout_seconds=15,
                max_source_calls=0,
                cost_units=1,
            ),
            limitations=[
                "Estimaciones publicadas nacionales; no se filtran por el departamento elegido.",
                "Porcentajes con su población publicada; no son demanda ni ventas.",
            ],
        ),
        Capability(
            capability_id="territory_comparison",
            title="Comparación entre dos departamentos",
            description=(
                "Cálculo determinista sobre las observaciones retenidas de la misma receta, "
                "año y grupo exacto en ambos departamentos; sin nueva consulta."
            ),
            source_ids=["investigation-observations"],
            processing="deterministic_calculation",
            observation_kinds=["comparison_row"],
            limits=StepLimits(
                max_rows=50, max_bytes=0, timeout_seconds=10, max_source_calls=0, cost_units=1
            ),
            limitations=[
                "Solo compara grupos presentes en ambos lados; no ordena ni declara ganador.",
                "Un grupo ausente en un departamento queda sin comparación, no en cero.",
            ],
        ),
    )
}

RECIPE_TITLES = {
    "procurement-methods": "Modalidades de contratación pública",
    "procurement-sectors": "Sectores compradores públicos",
    "public-contracts": "Tipos de contrato público",
    "crop-supply": "Producción agrícola reportada",
    "tourism-register": "Registros turísticos por categoría",
}
STAGE_TITLES = {
    "plans": "planes anuales publicados",
    "processes": "procesos publicados",
    "contracts": "contratos registrados",
}


class Topic(InvestigationModel):
    topic_id: Identifier
    label: ShortText
    pattern: str
    capabilities: list[CapabilityKey] = []
    reason: str = ""


# Versioned deterministic rules over accent-folded lower-case text. A rule only
# proposes closed capabilities; it never contributes a parameter, source or join.
TOPICS = (
    Topic(
        topic_id="company",
        label="Identificar la organización",
        pattern=r"\b(empresa|compania|proveedor|contraparte|sociedad|razon social|nit\b|"
        r"organizacion)",
        capabilities=["company_directory_lookup"],
    ),
    Topic(
        topic_id="screening",
        label="Listas restrictivas internacionales",
        pattern=r"\b(sancion|lista restrictiva|listas restrictivas|ofac|onu\b|naciones unidas|"
        r"terroris|lavado|debida diligencia|screening)",
        capabilities=["organization_screening"],
    ),
    Topic(
        topic_id="public_procurement",
        label="Compras públicas registradas",
        pattern=r"\b(compras? publicas?|contrat|licitac|secop|plan anual|paa\b|"
        r"entidad(es)? (publica|estatal)|comprador|compras? (del|el) estado|estado compra)",
        capabilities=[
            "procurement_stage_lookup",
            "decision:procurement-methods",
            "decision:procurement-sectors",
        ],
    ),
    Topic(
        topic_id="agriculture",
        label="Producción agrícola",
        pattern=r"\b(agricol|cultivo|cosecha|agro)",
        capabilities=["decision:crop-supply"],
    ),
    Topic(
        topic_id="tourism",
        label="Prestadores turísticos",
        pattern=r"\b(turis|hotel|rnt\b)",
        capabilities=["decision:tourism-register"],
    ),
    Topic(
        topic_id="digital",
        label="Acceso digital y uso de IA",
        pattern=r"\b(internet|digital|conectividad|inteligencia artificial|ia\b)",
        capabilities=["consumer_survey_brief"],
    ),
    Topic(
        topic_id="comparison",
        label="Comparar territorios",
        pattern=r"\b(compar|versus|frente a|diferencia entre)",
        capabilities=["territory_comparison"],
    ),
    Topic(
        topic_id="unit_prices",
        label="Precios unitarios o el proveedor más barato",
        pattern=r"\b(precio|barat|costo unitario|tarifa|cotizac)",
        reason=(
            "Los precios unitarios exigen ítem, cantidad, unidad y base comparables; ninguna "
            "capacidad aprobada los calcula ni ordena proveedores por precio."
        ),
    ),
    Topic(
        topic_id="forecast",
        label="Pronósticos o probabilidad de adjudicación",
        pattern=r"\b(pronostic|predic|proyecc|crecera|futur|probabilidad)",
        reason="No hay pronósticos ni probabilidades validados con pruebas retrospectivas.",
    ),
    Topic(
        topic_id="ownership",
        label="Propiedad y beneficiarios finales",
        pattern=r"\b(beneficiario final|beneficiarios finales|accionista|propietari|dueno|"
        r"socios\b)",
        reason=(
            "La propiedad y los beneficiarios finales requieren declaraciones o fuentes "
            "licenciadas que no están conectadas."
        ),
    ),
    Topic(
        topic_id="legal_media",
        label="Procesos judiciales, PEP o medios adversos",
        pattern=r"\b(judicial|demanda judicial|penal\b|pep\b|peps\b|medios adversos|"
        r"noticias|prensa)",
        reason=(
            "Procesos judiciales, PEP y medios adversos no están conectados; su ausencia no "
            "es un resultado negativo."
        ),
    ),
    Topic(
        topic_id="financials",
        label="Estados financieros o ventas",
        pattern=r"\b(ingresos|utilidad|estados financieros|estado financiero|balance|rentabil|"
        r"ventas\b)",
        reason=(
            "Los estados financieros comparables no forman parte de las capacidades aprobadas "
            "de investigación."
        ),
    ),
    Topic(
        topic_id="market_total",
        label="Tamaño o participación de mercado",
        pattern=r"\b(tamano de mercado|tamano del mercado|demanda total|participacion de mercado|"
        r"market share)",
        reason="No se suman registros de fuentes distintas como demanda o mercado total.",
    ),
    Topic(
        topic_id="natural_person",
        label="Personas naturales",
        pattern=r"\b(persona natural|personas naturales|cedula|direccion de casa|"
        r"telefono personal|correo personal)",
        reason="La búsqueda de personas naturales está excluida por propósito y privacidad.",
    ),
)
_KEY_ORDER: tuple[str, ...] = (
    "company_directory_lookup",
    "organization_screening",
    "procurement_stage_lookup",
    "decision:procurement-methods",
    "decision:procurement-sectors",
    "decision:public-contracts",
    "decision:crop-supply",
    "decision:tourism-register",
    "consumer_survey_brief",
    "territory_comparison",
)
# The evidence class each step produces; identity steps describe no market population.
CAPABILITY_EVIDENCE: dict[str, EvidenceClass | None] = {
    "company_directory_lookup": None,
    "organization_screening": None,
    "procurement_stage_lookup": "published_procurement",
    "decision:procurement-methods": "published_procurement",
    "decision:procurement-sectors": "published_procurement",
    "decision:public-contracts": "published_procurement",
    "decision:crop-supply": "sector_activity",
    "decision:tourism-register": "sector_activity",
    "consumer_survey_brief": "published_incidence",
    "territory_comparison": None,
}


def _absent(value: object) -> bool:
    # Optional scope added after plans were persisted; omitted values keep old hashes.
    return value is None


def fold_text(value: str) -> str:
    """Accent-folded, lower-case, single-spaced text used only by topic rules."""
    decomposed = unicodedata.normalize("NFKD", value.casefold())
    plain = "".join(char for char in decomposed if not unicodedata.combining(char))
    return " ".join(re.sub(r"[^a-z0-9 ]+", " ", plain).split())


def _not_future_investigation_year(value: int) -> int:
    if value > max(2025, datetime.now(ZoneInfo("America/Bogota")).year):
        raise ValueError("INVESTIGATION_YEAR_FUTURE")
    return value


class PlanInput(InvestigationModel):
    """Explicit scope. Only closed fields reach a capability; the question never does."""

    question: Annotated[str, Field(min_length=8, max_length=500)]
    subject_name: Annotated[str, Field(min_length=3, max_length=120)] | None = None
    subject_nit: Annotated[str, Field(pattern=r"^[89][0-9]{8}$")] | None = None
    department: Department | None = None
    comparator_department: Department | None = None
    year: Annotated[int, Field(ge=2022), AfterValidator(_not_future_investigation_year)]
    procurement_term: Annotated[str, Field(min_length=3, max_length=80)] | None = None
    procurement_stages: Annotated[list[Stage], Field(max_length=3)] = []
    requested_capabilities: Annotated[list[CapabilityKey], Field(max_length=10)] = []
    excluded_steps: Annotated[list[Identifier], Field(max_length=20)] = []
    population: Population | None = Field(default=None, exclude_if=_absent)
    buyer_channel: BuyerChannel | None = Field(default=None, exclude_if=_absent)
    buyer_industry: BuyerIndustry | None = Field(default=None, exclude_if=_absent)

    @field_validator("subject_name")
    @classmethod
    def subject_literal(cls, value: str | None) -> str | None:
        return _structural_literal(value, "INVESTIGATION_SUBJECT_INVALID", "<>\\;%=|")

    @field_validator("procurement_term")
    @classmethod
    def term_literal(cls, value: str | None) -> str | None:
        # The same literal-phrase rule as buyer discovery: no SoQL wildcard or URL syntax.
        return _structural_literal(value, "INVESTIGATION_TERM_INVALID", "%_\\;<>=?&")

    @model_validator(mode="after")
    def coherent(self) -> Self:
        if any(ord(char) < 32 and char not in "\n\t" for char in self.question):
            raise ValueError("INVESTIGATION_QUESTION_INVALID")
        if self.comparator_department and (
            not self.department or self.comparator_department == self.department
        ):
            raise ValueError("INVESTIGATION_COMPARATOR_INVALID")
        try:
            effective_channel(self.population, self.buyer_channel)
        except ValueError:
            raise ValueError("INVESTIGATION_POPULATION_CHANNEL_MISMATCH") from None
        for items, code in (
            (self.procurement_stages, "INVESTIGATION_STAGE_DUPLICATE"),
            (self.requested_capabilities, "INVESTIGATION_CAPABILITY_DUPLICATE"),
            (self.excluded_steps, "INVESTIGATION_EXCLUSION_DUPLICATE"),
        ):
            if len(set(items)) != len(items):
                raise ValueError(code)
        return self


class PlanContext(InvestigationModel):
    """Server-owned availability. Absent capabilities stay explicit, never substituted."""

    available: list[CapabilityId]
    departments: dict[Department, ShortText]


class PlanStep(InvestigationModel):
    step_id: Identifier
    ordinal: Annotated[int, Field(ge=1, le=MAX_STEPS)]
    capability_id: CapabilityId
    capability_version: Literal["investigation-capabilities/1"] = CAPABILITY_VERSION
    title: ShortText
    subquestion: Label
    parameters: dict[str, str | int | None]
    depends_on: Annotated[list[Identifier], Field(max_length=2)] = []
    topic_ids: Annotated[list[Identifier], Field(min_length=1, max_length=10)]
    source_ids: list[ShortText]
    limits: StepLimits
    limitations: list[Label]


class UnsupportedSubquestion(InvestigationModel):
    item_id: Identifier
    topic_id: Identifier
    label: ShortText
    matched_text: Annotated[str, Field(max_length=80)]
    disposition: Disposition
    reason: Label


class TopicMatch(InvestigationModel):
    topic_id: Identifier
    label: ShortText
    matched_text: Annotated[str, Field(max_length=80)]


class RunBudget(InvestigationModel):
    steps: Annotated[int, Field(ge=0, le=MAX_STEPS)]
    max_rows: Annotated[int, Field(ge=0, le=MAX_RUN_OBSERVATIONS)]
    max_bytes: Annotated[int, Field(ge=0)]
    max_duration_seconds: Annotated[int, Field(ge=0)]
    max_source_calls: Annotated[int, Field(ge=0)]
    cost_units: Annotated[int, Field(ge=0)]
    max_attempts_per_step: Literal[3] = MAX_ATTEMPTS
    provider_cost: Literal["no_paid_provider_authorized"] = "no_paid_provider_authorized"


class PlanPreview(InvestigationModel):
    planner_version: Literal["investigation-planner/1"] = PLANNER_VERSION
    capability_version: Literal["investigation-capabilities/1"] = CAPABILITY_VERSION
    input: PlanInput
    context: PlanContext
    topics: list[TopicMatch]
    steps: Annotated[list[PlanStep], Field(max_length=MAX_STEPS)]
    unsupported: Annotated[list[UnsupportedSubquestion], Field(max_length=40)]
    budget: RunBudget
    executable: bool
    answerability: PlanAnswerability | None = Field(default=None, exclude_if=_absent)
    preview_sha256: Digest

    @model_validator(mode="after")
    def integrity(self) -> Self:
        if canonical_json_hash(self.model_dump(mode="json", exclude={"preview_sha256"})) != (
            self.preview_sha256
        ):
            raise ValueError("INVESTIGATION_PREVIEW_HASH_MISMATCH")
        return self


def _step(
    step_id: str,
    capability_id: str,
    title: str,
    subquestion: str,
    parameters: dict,
    topics: Iterable[str],
    depends_on: Sequence[str] = (),
) -> dict:
    capability = CAPABILITIES[capability_id]
    return {
        "step_id": step_id,
        "capability_id": capability_id,
        "title": title,
        "subquestion": subquestion,
        "parameters": parameters,
        "depends_on": list(depends_on),
        "topic_ids": sorted(set(topics)),
        "source_ids": list(capability.source_ids),
        "limits": capability.limits.model_dump(),
        "limitations": list(capability.limitations),
    }


def _capability_label(key: str) -> str:
    if key.startswith("decision:"):
        return RECIPE_TITLES[key.split(":", 1)[1]]
    return CAPABILITIES[key].title


def _unsupported(prefix, key, topics, disposition, reason, label=None, matched="") -> dict:
    return {
        "item_id": f"{prefix}-{key.replace(':', '-')}",
        "topic_id": sorted(topics)[0],
        "label": label or _capability_label(key),
        "matched_text": matched,
        "disposition": disposition,
        "reason": reason,
    }


def plan_investigation(raw_input: PlanInput | Mapping, raw_context: PlanContext | Mapping):
    """Compile explicit scope into a bounded plan; the result is fully reproducible."""
    data = PlanInput.model_validate(
        raw_input.model_dump(mode="json") if isinstance(raw_input, BaseModel) else raw_input
    )
    context = PlanContext.model_validate(
        raw_context.model_dump(mode="json") if isinstance(raw_context, BaseModel) else raw_context
    )
    departments = [code for code in (data.department, data.comparator_department) if code]
    if any(code not in context.departments for code in departments):
        raise ValueError("INVESTIGATION_DEPARTMENT_UNAVAILABLE")
    folded = fold_text(data.question)
    matches: list[dict] = []
    unsupported: list[dict] = []
    wanted: dict[str, set[str]] = {}
    for topic in TOPICS:
        found = re.search(topic.pattern, folded)
        if not found:
            continue
        matches.append(
            {"topic_id": topic.topic_id, "label": topic.label, "matched_text": found.group(0)}
        )
        if topic.reason:
            unsupported.append(
                _unsupported(
                    "topic",
                    topic.topic_id,
                    {topic.topic_id},
                    "no_approved_capability",
                    topic.reason,
                    topic.label,
                    found.group(0),
                )
            )
        for key in topic.capabilities:
            wanted.setdefault(key, set()).add(topic.topic_id)
    for key in data.requested_capabilities:
        wanted.setdefault(key, set()).add("user_selected")
    if (data.subject_name or data.subject_nit) and not wanted.keys() & {
        "company_directory_lookup",
        "organization_screening",
    }:
        # An explicit subject is explicit intent to identify it, never to screen it.
        wanted.setdefault("company_directory_lookup", set()).add("explicit_subject")
    answerability = (
        plan_answerability(data.population, data.buyer_channel, data.buyer_industry)
        if data.population or data.buyer_channel or data.buyer_industry
        else None
    )
    channel = answerability.buyer_channel if answerability else None
    industry = answerability.industry if answerability else None
    if (
        industry is not None
        and isinstance(data.buyer_industry, IndustryDeclaration)
        and channel in {None, "private_businesses"}
        and industry.selected_packs
    ):
        # Only a reviewed crosswalk relation selects a sector pack; the step stays reviewable.
        recipes = {item.code: item.recipe_id for item in load_industry_crosswalk().packs}
        matches.append(
            {
                "topic_id": "buyer_industry",
                "label": "Paquete sectorial de la industria declarada",
                "matched_text": f"CIIU {data.buyer_industry.code}",
            }
        )
        for pack in industry.selected_packs:
            wanted.setdefault(f"decision:{recipes[pack]}", set()).add("buyer_industry")
    if not wanted and not unsupported:
        unsupported.append(
            _unsupported(
                "topic",
                "unrecognized",
                {"unrecognized"},
                "no_approved_capability",
                "Ninguna regla revisada reconoce la pregunta. Indica un sujeto, territorio o "
                "frase pública, o elige una capacidad aprobada.",
                "Pregunta sin tema soportado reconocido",
            )
        )
    available = set(context.available)
    steps: list[dict] = []
    for key in _KEY_ORDER:
        topics = wanted.get(key)
        if topics is None:
            continue
        evidence = CAPABILITY_EVIDENCE[key]
        if channel and evidence:
            cell = answerability_cell(channel, evidence)
            if cell.status in REFUSED:
                # Never presented as another channel's demand: refused with the matrix reason.
                unsupported.append(
                    _unsupported("channel", key, topics, "channel_incompatible", cell.statement)
                )
                continue
        capability = "decision_recipe_read" if key.startswith("decision:") else key
        if capability not in available:
            unsupported.append(
                _unsupported(
                    "unavailable",
                    key,
                    topics,
                    "capability_not_configured",
                    "La capacidad aprobada no está configurada en este servidor; no se "
                    "sustituye por otra fuente.",
                )
            )
            continue

        def missing(reason: str, key=key, topics=topics) -> None:
            unsupported.append(_unsupported("scope", key, topics, "missing_scope", reason))

        if key == "company_directory_lookup":
            if not (data.subject_name or data.subject_nit):
                missing("Indica el nombre o NIT de la organización; no se infiere de la pregunta.")
                continue
            steps.append(
                _step(
                    "directory",
                    key,
                    CAPABILITIES[key].title,
                    "¿Qué registros empresariales retenidos corresponden al sujeto indicado?",
                    {"query": data.subject_nit or data.subject_name, "limit": 20},
                    topics,
                )
            )
        elif key == "organization_screening":
            if not data.subject_name:
                missing("La verificación en listas requiere el nombre literal de la organización.")
                continue
            steps.append(
                _step(
                    "screening",
                    key,
                    CAPABILITIES[key].title,
                    "¿Hay candidatos por nombre en OFAC SDN o en la lista de la ONU?",
                    {"name": data.subject_name},
                    topics,
                )
            )
        elif key == "procurement_stage_lookup":
            if not data.procurement_term:
                missing("Indica una frase pública literal para SECOP (de 3 a 80 caracteres).")
                continue
            if not data.procurement_stages:
                missing("Elige explícitamente las etapas de SECOP que se consultarán.")
                continue
            for stage in ("plans", "processes", "contracts"):
                if stage not in data.procurement_stages:
                    continue
                steps.append(
                    _step(
                        f"procurement-{stage}",
                        key,
                        f"SECOP: {STAGE_TITLES[stage]}",
                        f"¿Qué {STAGE_TITLES[stage]} contienen la frase literal en {data.year}?",
                        {
                            "stage": stage,
                            "term": data.procurement_term,
                            "year": data.year,
                            # The PAA projection has no department column; it stays national.
                            "department": None if stage == "plans" else data.department,
                            "department_name": None
                            if stage == "plans" or not data.department
                            else context.departments[data.department],
                            "limit": 50,
                        },
                        topics,
                    )
                )
        elif key.startswith("decision:"):
            recipe = key.split(":", 1)[1]
            if not departments:
                missing("Elige un departamento para esta receta territorial.")
                continue
            for code in departments:
                steps.append(
                    _step(
                        f"decision-{recipe}-{code}",
                        "decision_recipe_read",
                        f"{RECIPE_TITLES[recipe]} · {context.departments[code]}",
                        f"¿Qué registra «{RECIPE_TITLES[recipe]}» en "
                        f"{context.departments[code]} en {data.year}?",
                        {"recipe_id": recipe, "department": code, "year": data.year},
                        topics,
                    )
                )
        elif key == "consumer_survey_brief":
            steps.append(
                _step(
                    "survey-digital-access",
                    key,
                    CAPABILITIES[key].title,
                    "¿Qué publicó el DANE sobre acceso a internet y uso de IA?",
                    {"brief_id": "digital-access-ai-use/1"},
                    topics,
                )
            )
        elif key == "territory_comparison":
            if len(departments) != 2:
                missing("Elige un departamento principal y uno comparador distintos.")
                continue
            recipes = [
                item["parameters"]["recipe_id"]
                for item in steps
                if item["capability_id"] == "decision_recipe_read"
                and item["parameters"]["department"] == departments[0]
            ]
            if not recipes:
                missing("La comparación requiere al menos una receta territorial aprobada.")
                continue
            for recipe in recipes:
                steps.append(
                    _step(
                        f"comparison-{recipe}",
                        key,
                        f"Comparar {RECIPE_TITLES[recipe]}",
                        f"¿Cómo difieren {context.departments[departments[0]]} y "
                        f"{context.departments[departments[1]]} en «{RECIPE_TITLES[recipe]}»?",
                        {
                            "recipe_id": recipe,
                            "left": departments[0],
                            "right": departments[1],
                            "year": data.year,
                        },
                        topics,
                        [
                            f"decision-{recipe}-{departments[0]}",
                            f"decision-{recipe}-{departments[1]}",
                        ],
                    )
                )
    excluded = set(data.excluded_steps)
    if excluded - {item["step_id"] for item in steps}:
        raise ValueError("INVESTIGATION_EXCLUSION_UNKNOWN")
    kept: list[dict] = []
    for item in steps:
        topics = set(item["topic_ids"])
        if item["step_id"] in excluded:
            unsupported.append(
                _unsupported(
                    "excluded",
                    item["step_id"],
                    topics,
                    "excluded_by_user",
                    "Excluido del plan por la persona que lo revisó.",
                    item["title"],
                )
            )
        elif set(item["depends_on"]) - {value["step_id"] for value in kept}:
            unsupported.append(
                _unsupported(
                    "dependency",
                    item["step_id"],
                    topics,
                    "excluded_by_user" if set(item["depends_on"]) & excluded else "step_budget",
                    "Un paso requerido para este cálculo quedó fuera del plan.",
                    item["title"],
                )
            )
        elif (
            len(kept) >= MAX_STEPS
            or sum(value["limits"]["max_rows"] for value in kept) + item["limits"]["max_rows"]
            > MAX_RUN_OBSERVATIONS
        ):
            unsupported.append(
                _unsupported(
                    "budget",
                    item["step_id"],
                    topics,
                    "step_budget",
                    f"Supera el máximo de {MAX_STEPS} pasos o {MAX_RUN_OBSERVATIONS} "
                    "observaciones por investigación; divide la pregunta.",
                    item["title"],
                )
            )
        else:
            kept.append({**item, "ordinal": len(kept) + 1})
    budget = {
        "steps": len(kept),
        "max_rows": sum(item["limits"]["max_rows"] for item in kept),
        "max_bytes": sum(item["limits"]["max_bytes"] for item in kept),
        "max_duration_seconds": sum(item["limits"]["timeout_seconds"] for item in kept),
        "max_source_calls": sum(item["limits"]["max_source_calls"] for item in kept),
        "cost_units": sum(item["limits"]["cost_units"] for item in kept),
    }
    raw = {
        "planner_version": PLANNER_VERSION,
        "capability_version": CAPABILITY_VERSION,
        "input": data.model_dump(mode="json"),
        "context": {
            "available": sorted(context.available),
            # Only the department labels this plan uses are pinned into its hash.
            "departments": {code: context.departments[code] for code in departments},
        },
        "topics": [TopicMatch.model_validate(item).model_dump(mode="json") for item in matches],
        "steps": [PlanStep.model_validate(item).model_dump(mode="json") for item in kept],
        "unsupported": [
            UnsupportedSubquestion.model_validate(item).model_dump(mode="json")
            for item in unsupported
        ],
        "budget": RunBudget.model_validate(budget).model_dump(mode="json"),
        "executable": bool(kept),
        **({"answerability": answerability.model_dump(mode="json")} if answerability else {}),
    }
    return PlanPreview.model_validate({**raw, "preview_sha256": canonical_json_hash(raw)})


class RelationType(InvestigationModel):
    relation_type: Literal["procurement_buyer_of_record"]
    label: ShortText
    review: Literal["reviewed_source_field_binding"]
    contract: ShortText
    meaning: Label


class CapabilityCatalog(InvestigationModel):
    """What this server can plan; shown before any question is approved."""

    planner_version: Literal["investigation-planner/1"] = PLANNER_VERSION
    capabilities: list[Capability]
    context: PlanContext
    topics: list[Topic]
    relation_types: list[RelationType]
    max_steps: Literal[8] = MAX_STEPS
    max_observations: Literal[400] = MAX_RUN_OBSERVATIONS


def capability_catalog(context: PlanContext) -> CapabilityCatalog:
    return CapabilityCatalog(
        capabilities=list(CAPABILITIES.values()),
        context=context,
        topics=list(TOPICS),
        relation_types=[
            RelationType(relation_type=key, **value) for key, value in RELATION_TYPES.items()
        ],
    )


class ApproveInvestigation(InvestigationModel):
    input: PlanInput
    preview_sha256: Digest


class RevisePlan(ApproveInvestigation):
    expected_version: Annotated[int, Field(ge=1)]


class PlanVersion(InvestigationModel):
    schema_version: Literal["investigation-plan/1"] = "investigation-plan/1"
    investigation_id: Identifier
    tenant_id: Identifier
    version: Annotated[int, Field(ge=1)]
    plan: PlanPreview
    approved_by: Identifier
    approved_at: AwareDatetime
    previous_sha256: Digest | None
    sha256: Digest

    @model_validator(mode="after")
    def integrity(self) -> Self:
        if canonical_json_hash(self.model_dump(mode="json", exclude={"sha256"})) != self.sha256:
            raise ValueError("INVESTIGATION_PLAN_HASH_MISMATCH")
        if (self.version == 1) != (self.previous_sha256 is None):
            raise ValueError("INVESTIGATION_PLAN_CHAIN_INVALID")
        return self


class RunSummary(InvestigationModel):
    run_id: Identifier
    plan_version: Annotated[int, Field(ge=1)]
    state: RunState
    created_by: Identifier
    created_at: AwareDatetime
    updated_at: AwareDatetime


class Investigation(InvestigationModel):
    investigation_id: Identifier
    tenant_id: Identifier
    title: Label
    created_by: Identifier
    created_at: AwareDatetime
    latest_plan_version: Annotated[int, Field(ge=1)]
    plan: PlanVersion
    runs: Annotated[list[RunSummary], Field(max_length=20)]


class InvestigationListItem(InvestigationModel):
    investigation_id: Identifier
    title: Label
    created_by: Identifier
    created_at: AwareDatetime
    latest_plan_version: Annotated[int, Field(ge=1)]
    latest_run: RunSummary | None


class InvestigationPage(InvestigationModel):
    items: Annotated[list[InvestigationListItem], Field(max_length=50)]
    next_cursor: str | None


class StartRun(InvestigationModel):
    plan_version: Annotated[int, Field(ge=1)]
    plan_sha256: Digest


class RunCommand(InvestigationModel):
    """User commands use a control version; executor progress never invalidates them."""

    expected_control_version: Annotated[int, Field(ge=1)]


class StepProgress(InvestigationModel):
    step_id: Identifier
    ordinal: Annotated[int, Field(ge=1, le=MAX_STEPS)]
    capability_id: CapabilityId
    title: ShortText
    state: StepState
    depends_on: list[Identifier]
    generation: Annotated[int, Field(ge=1)]
    attempts: Annotated[int, Field(ge=0, le=MAX_ATTEMPTS)]
    lease_until: AwareDatetime | None
    lease_expired: bool
    heartbeat_at: AwareDatetime | None
    started_at: AwareDatetime | None
    completed_at: AwareDatetime | None
    error_code: str | None
    observation_count: Annotated[int, Field(ge=0)]
    result_sha256: Digest | None
    source_calls: Annotated[int, Field(ge=0)]
    cost_units: Annotated[int, Field(ge=0)]
    rows_read: Annotated[int, Field(ge=0)]
    bytes_read: Annotated[int, Field(ge=0)]
    executor: Literal["api_session", "p21_dagster"] | None


class RunEvent(InvestigationModel):
    sequence: Annotated[int, Field(ge=1)]
    event_type: Literal[
        "run_started",
        "step_claimed",
        "step_completed",
        "step_skipped",
        "step_lease_expired",
        "cancel_requested",
        "run_resumed",
        "evidence_attached",
    ]
    step_id: Identifier | None
    actor_id: Identifier
    at: AwareDatetime
    detail: dict[str, str | int | None]


class RunUsage(InvestigationModel):
    source_calls: Annotated[int, Field(ge=0)]
    cost_units: Annotated[int, Field(ge=0)]
    rows_read: Annotated[int, Field(ge=0)]
    bytes_read: Annotated[int, Field(ge=0)]


class InvestigationRun(InvestigationModel):
    run_id: Identifier
    investigation_id: Identifier
    tenant_id: Identifier
    plan_version: Annotated[int, Field(ge=1)]
    plan_sha256: Digest
    state: RunState
    control_version: Annotated[int, Field(ge=1)]
    version: Annotated[int, Field(ge=1)]
    cancel_requested: bool
    created_by: Identifier
    created_at: AwareDatetime
    updated_at: AwareDatetime
    budget: RunBudget
    used: RunUsage
    steps: Annotated[list[StepProgress], Field(max_length=MAX_STEPS)]
    events: Annotated[list[RunEvent], Field(max_length=50)]
    observation_count: Annotated[int, Field(ge=0, le=MAX_RUN_OBSERVATIONS)]


class Fact(InvestigationModel):
    field: Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]{0,63}$")]
    label: ShortText
    kind: Literal["number", "text", "date", "boolean"]
    # Numbers are canonical decimal strings: identical hashes in Python and browsers.
    value: Annotated[str, Field(max_length=4000)] | None
    unit: Annotated[str, Field(max_length=160)] | None = None

    @model_validator(mode="after")
    def typed(self) -> Self:
        if self.value is None:
            return self
        if self.kind == "number" and not re.fullmatch(
            r"-?(?:0|[1-9][0-9]{0,29})(?:\.[0-9]{0,5}[1-9])?", self.value
        ):
            raise ValueError("INVESTIGATION_FACT_NUMBER_INVALID")
        if self.kind == "date":
            date.fromisoformat(self.value)
        if self.kind == "boolean" and self.value not in {"true", "false"}:
            raise ValueError("INVESTIGATION_FACT_BOOLEAN_INVALID")
        return self


def decimal_text(value: object) -> str | None:
    """Canonical decimal string (at most six decimals) for a finite source number."""
    if value is None or isinstance(value, bool):
        return None
    try:
        number = Decimal(str(value))
    except InvalidOperation:
        return None
    if not number.is_finite():
        return None
    text = format(number.quantize(Decimal("0.000001")), "f").rstrip("0").rstrip(".")
    return "0" if text in {"-0", ""} else text


class EntityRef(InvestigationModel):
    kind: Literal["organization", "public_buyer", "sanctions_listing"]
    label: Label
    key: Annotated[str, Field(min_length=1, max_length=300)]
    identifier: Annotated[str, Field(max_length=160)] | None = None
    identifier_scheme: Annotated[str, Field(max_length=80)] | None = None


class GeographyRef(InvestigationModel):
    scheme: Literal["DIVIPOLA"] = "DIVIPOLA"
    level: Literal["department"] = "department"
    code: Department
    name: ShortText
    basis: ShortText


class Relation(InvestigationModel):
    """Only edge types in RELATION_TYPES may be drawn; each has a reviewed source binding."""

    relation_type: Literal["procurement_buyer_of_record"]
    source_key: Annotated[str, Field(min_length=1, max_length=300)]
    source_label: Label
    target_key: Annotated[str, Field(min_length=1, max_length=300)]
    target_label: Label

    @property
    def key(self) -> str:
        return f"{self.relation_type}:{self.source_key}->{self.target_key}"


RELATION_TYPES = {
    "procurement_buyer_of_record": {
        "label": "Entidad compradora que publica el registro",
        "review": "reviewed_source_field_binding",
        "contract": "docs/product/BUYER_DISCOVERY_CONTRACT.md",
        "meaning": (
            "El registro público de SECOP nombra a esta entidad compradora. No prueba "
            "adjudicación, pago, vigencia ni relación con un proveedor."
        ),
    }
}


class Locator(InvestigationModel):
    source_id: ShortText
    source_url: Annotated[str, Field(max_length=2000)] | None
    source_revision: ShortText
    retrieved_at: AwareDatetime
    record: Annotated[str, Field(min_length=1, max_length=300)]
    content_sha256: Digest | None = None
    query_sha256: Digest | None = None

    @field_validator("source_url")
    @classmethod
    def official(cls, value: str | None) -> str | None:
        if value is None:
            return None
        parts = urlsplit(value)
        if (
            parts.scheme != "https"
            or parts.hostname not in LOCATOR_HOSTS
            or parts.username
            or parts.password
            or parts.port not in (None, 443)
        ):
            raise ValueError("INVESTIGATION_LOCATOR_URL_INVALID")
        return value


class ObservationDraft(InvestigationModel):
    """Executor output; P05 assigns identity, tenant, ordinal and the integrity hash."""

    kind: ObservationKind
    processing: Literal["original_observation", "deterministic_calculation"]
    label: Label
    entity: EntityRef | None = None
    facts: Annotated[list[Fact], Field(max_length=30)] = []
    geography: GeographyRef | None = None
    period: Annotated[str, Field(max_length=40)] | None = None
    event_date: date | None = None
    relation: Relation | None = None
    locator: Locator
    derived_from: Annotated[list[ObservationId], Field(max_length=10)] = []
    limitations: Annotated[list[Label], Field(max_length=10)] = []

    @model_validator(mode="after")
    def derivation(self) -> Self:
        if (self.processing == "deterministic_calculation") != bool(self.derived_from):
            raise ValueError("INVESTIGATION_DERIVATION_INVALID")
        if len({fact.field for fact in self.facts}) != len(self.facts):
            raise ValueError("INVESTIGATION_FACT_DUPLICATE")
        return self


def observation_id(run_id: str, step_id: str, generation: int, ordinal: int) -> str:
    return "obs-" + canonical_json_hash([run_id, step_id, generation, ordinal])[:40]


class ObservationBody(ObservationDraft):
    schema_version: Literal["investigation-observation/1"] = "investigation-observation/1"
    observation_id: ObservationId
    tenant_id: Identifier
    investigation_id: Identifier
    run_id: Identifier
    step_id: Identifier
    capability_id: CapabilityId
    generation: Annotated[int, Field(ge=1)]
    ordinal: Annotated[int, Field(ge=1, le=200)]
    observed_at: AwareDatetime


class Observation(ObservationBody):
    sha256: Digest

    @model_validator(mode="after")
    def integrity(self) -> Self:
        if canonical_json_hash(self.model_dump(mode="json", exclude={"sha256"})) != self.sha256:
            raise ValueError("INVESTIGATION_OBSERVATION_HASH_MISMATCH")
        if self.observation_id != observation_id(
            self.run_id, self.step_id, self.generation, self.ordinal
        ):
            raise ValueError("INVESTIGATION_OBSERVATION_ID_MISMATCH")
        return self


def seal_observation(content: Mapping) -> Observation:
    """Normalize every default and timestamp before hashing, exactly as it is served."""
    body = ObservationBody.model_validate(content).model_dump(mode="json")
    return Observation.model_validate({**body, "sha256": canonical_json_hash(body)})


class ObservationPage(InvestigationModel):
    items: Annotated[list[Observation], Field(max_length=100)]
    next_cursor: str | None


class StepOutcome(InvestigationModel):
    """Bounded executor result. Budget excess is rejected, never silently expanded."""

    state: Literal["succeeded", "partial", "failed"]
    error_code: Annotated[str, Field(pattern=r"^[A-Z][A-Z0-9_]{2,79}$")] | None = None
    observations: Annotated[list[ObservationDraft], Field(max_length=200)] = []
    source_calls: Annotated[int, Field(ge=0)] = 0
    rows_read: Annotated[int, Field(ge=0)] = 0
    bytes_read: Annotated[int, Field(ge=0)] = 0

    @model_validator(mode="after")
    def coherent(self) -> Self:
        if (self.state == "succeeded") == bool(self.error_code):
            raise ValueError("INVESTIGATION_OUTCOME_INCONSISTENT")
        if self.state == "failed" and self.observations:
            raise ValueError("INVESTIGATION_FAILED_OBSERVATIONS")
        if self.state != "failed" and not self.observations:
            raise ValueError("INVESTIGATION_OUTCOME_WITHOUT_OBSERVATIONS")
        return self


class StepClaim(InvestigationModel):
    tenant_id: Identifier
    investigation_id: Identifier
    run_id: Identifier
    step_id: Identifier
    capability_id: CapabilityId
    parameters: dict[str, str | int | None]
    depends_on: list[Identifier]
    limits: StepLimits
    generation: Annotated[int, Field(ge=1)]
    attempt: Annotated[int, Field(ge=1, le=MAX_ATTEMPTS)]
    lease_token: Identifier
    lease_until: AwareDatetime
    operation_key: Annotated[str, Field(min_length=1, max_length=300)]


class AttachEvidence(InvestigationModel):
    case_id: Identifier
    expected_case_revision: Annotated[int, Field(ge=1)]
    observation_ids: Annotated[list[ObservationId], Field(min_length=1, max_length=20)]

    @model_validator(mode="after")
    def distinct(self) -> Self:
        if len(set(self.observation_ids)) != len(self.observation_ids):
            raise ValueError("INVESTIGATION_ATTACH_DUPLICATE")
        return self


class AttachedEvidence(InvestigationModel):
    observation_id: ObservationId
    observation_sha256: Digest
    evidence_id: Identifier
    evidence_sha256: Digest


class AttachmentReceipt(InvestigationModel):
    run_id: Identifier
    case_id: Identifier
    case_revision: Annotated[int, Field(ge=1)]
    case_sha256: Digest
    attached: Annotated[list[AttachedEvidence], Field(min_length=1, max_length=20)]
    attached_by: Identifier
    attached_at: AwareDatetime


class CaseAttachment(InvestigationModel):
    observation_id: ObservationId
    case_id: Identifier
    case_revision: Annotated[int, Field(ge=1)]
    evidence_id: Identifier
    attached_by: Identifier
    attached_at: AwareDatetime


class AttachmentPage(InvestigationModel):
    items: Annotated[list[CaseAttachment], Field(max_length=400)]


class InvestigationOperation(InvestigationModel):
    action: Literal["create", "revise", "start", "cancel", "resume", "attach"]
    investigation: Investigation | None = None
    run: InvestigationRun | None = None
    attachment: AttachmentReceipt | None = None


class Claim(InvestigationModel):
    claim_id: Identifier
    step_id: Identifier
    text: Annotated[str, Field(min_length=1, max_length=600)]
    observation_ids: Annotated[list[ObservationId], Field(min_length=1, max_length=20)]
    relations: Annotated[list[Annotated[str, Field(max_length=700)]], Field(max_length=5)] = []


class Unanswered(InvestigationModel):
    item_id: Identifier
    subquestion: Label
    status: Literal["sin_respuesta", "sin_capacidad_aprobada", "pendiente"]
    reason: Label


class InvestigationSummary(InvestigationModel):
    schema_version: Literal["investigation-summary/1"] = "investigation-summary/1"
    run_id: Identifier
    plan_version: Annotated[int, Field(ge=1)]
    run_state: RunState
    claims: Annotated[list[Claim], Field(max_length=80)]
    unanswered: Annotated[list[Unanswered], Field(max_length=80)]
    removed_claims: Annotated[int, Field(ge=0)]
    conclusion: Literal["human_review_required"] = "human_review_required"
    sha256: Digest

    @model_validator(mode="after")
    def integrity(self) -> Self:
        if canonical_json_hash(self.model_dump(mode="json", exclude={"sha256"})) != self.sha256:
            raise ValueError("INVESTIGATION_SUMMARY_HASH_MISMATCH")
        return self


class InvestigationPoll(InvestigationModel):
    cursor: Annotated[str, Field(max_length=300)] = ""
    limit: Annotated[int, Field(ge=1, le=10)] = 10


class InvestigationTicket(InvestigationModel):
    run_id: Identifier
    step_id: Identifier
    attempt: Annotated[int, Field(ge=1, le=MAX_ATTEMPTS)]


class InvestigationTicketPage(InvestigationModel):
    items: Annotated[list[InvestigationTicket], Field(max_length=10)]
    next_cursor: Annotated[str, Field(max_length=300)]


class InvestigationTicketReceipt(InvestigationModel):
    run_id: Identifier
    step_id: Identifier
    state: StepState | Literal["not_claimed"]
    run_state: RunState


# Claims are the only generated statements. The verifier is independent of the
# templates, so any future drafting component is held to the same exact support rule:
# quoted text, ISO dates, numbers and relations must appear in the cited observations.
QUOTED = re.compile(r"«([^«»]{1,500})»")
DATE_TOKEN = re.compile(r"(?<![0-9])[0-9]{4}-[0-9]{2}-[0-9]{2}(?![0-9])")
NUMBER_TOKEN = re.compile(
    r"(?<![\w.,\u202f-])-?(?:[0-9]{1,3}(?:\u202f[0-9]{3})+|[0-9]+)(?:,[0-9]+)?(?![\w\u202f]|,[0-9])"
)
CENT = Decimal("0.01")


def format_number(value: str) -> str:
    """Spanish display for a retained decimal: narrow no-break thousands, decimal comma."""
    number = Decimal(value).quantize(CENT)
    sign = "-" if number < 0 else ""
    whole, _, fraction = format(abs(number), "f").partition(".")
    groups: list[str] = []
    while len(whole) > 3:
        groups.insert(0, whole[-3:])
        whole = whole[:-3]
    groups.insert(0, whole)
    fraction = fraction.rstrip("0")
    return sign + "\u202f".join(groups) + ("," + fraction if fraction else "")


def verify_claims(
    claims: Sequence[Claim], observations: Mapping[str, Observation]
) -> tuple[list[Claim], list[Claim]]:
    """Keep only claims whose quoted text, numbers, dates and relations are cited exactly."""
    kept: list[Claim] = []
    removed: list[Claim] = []
    for claim in claims:
        cited = [observations.get(item) for item in claim.observation_ids]
        if any(item is None for item in cited):
            removed.append(claim)
            continue
        texts: set[str] = set()
        numbers: set[Decimal] = set()
        dates: set[str] = set()
        relations: set[str] = set()
        for item in cited:
            texts.add(item.label)
            if item.entity:
                texts.update(
                    value for value in (item.entity.label, item.entity.identifier) if value
                )
            if item.geography:
                texts.add(item.geography.name)
            if item.relation:
                texts.update({item.relation.source_label, item.relation.target_label})
                relations.add(item.relation.key)
            if item.period:
                texts.add(item.period)
            if item.event_date:
                dates.add(item.event_date.isoformat())
            for fact in item.facts:
                if fact.value is None:
                    continue
                if fact.kind == "number":
                    numbers.add(Decimal(fact.value).quantize(CENT))
                elif fact.kind == "date":
                    dates.add(fact.value)
                else:
                    texts.add(fact.value)
        supported = all(key in relations for key in claim.relations)
        supported &= all(match.group(1) in texts for match in QUOTED.finditer(claim.text))
        remainder = QUOTED.sub(" ", claim.text)
        supported &= all(match.group(0) in dates for match in DATE_TOKEN.finditer(remainder))
        remainder = DATE_TOKEN.sub(" ", remainder)
        for match in NUMBER_TOKEN.finditer(remainder):
            token = match.group(0).replace("\u202f", "").replace(",", ".")
            supported &= Decimal(token).quantize(CENT) in numbers
        (kept if supported else removed).append(claim)
    return kept, removed


def _fact(observation: Observation, field: str) -> str | None:
    return next((fact.value for fact in observation.facts if fact.field == field), None)


def _unit(observation: Observation, field: str) -> str:
    return next((fact.unit or "" for fact in observation.facts if fact.field == field), "")


STATE_REASONS = {
    "queued": "El paso está en cola; todavía no hay observaciones.",
    "running": "El paso está en ejecución; todavía no hay observaciones.",
    "failed": "La fuente o el paso falló; esto no equivale a ausencia de registros.",
    "cancelled": "El paso se canceló antes de producir observaciones.",
    "skipped": "Se omitió porque un paso del que depende no produjo observaciones.",
}


def build_summary(
    plan: PlanVersion, run: InvestigationRun, observations: Sequence[Observation]
) -> InvestigationSummary:
    """Deterministic templated claims, kept only when the verifier finds exact support."""
    if run.plan_sha256 != plan.sha256 or {step.step_id for step in run.steps} != {
        step.step_id for step in plan.plan.steps
    }:
        raise ValueError("INVESTIGATION_SUMMARY_PLAN_MISMATCH")
    by_step: dict[str, list[Observation]] = {}
    for item in sorted(observations, key=lambda value: (value.step_id, value.ordinal)):
        if item.run_id != run.run_id:
            raise ValueError("INVESTIGATION_SUMMARY_RUN_MISMATCH")
        by_step.setdefault(item.step_id, []).append(item)
    progress = {step.step_id: step for step in run.steps}
    claims: list[Claim] = []
    unanswered = [
        Unanswered(
            item_id=item.item_id,
            subquestion=item.label,
            # Only a missing, unconfigured or channel-incompatible capability is "sin
            # capacidad aprobada"; missing scope, exclusions and budget limits are by choice.
            status="sin_capacidad_aprobada"
            if item.disposition
            in {"no_approved_capability", "capability_not_configured", "channel_incompatible"}
            else "sin_respuesta",
            reason=item.reason,
        )
        for item in plan.plan.unsupported
    ]
    for step in plan.plan.steps:
        state = progress[step.step_id].state
        items = by_step.get(step.step_id, [])
        step_claims = _step_claims(step, items) if items else []
        if not step_claims:
            unanswered.append(
                Unanswered(
                    item_id=f"step-{step.step_id}",
                    subquestion=step.subquestion,
                    status="pendiente" if state in {"queued", "running"} else "sin_respuesta",
                    reason=STATE_REASONS.get(
                        state, "La fuente no devolvió observaciones que respondan esta pregunta."
                    ),
                )
            )
        claims.extend(step_claims)
    kept, removed = verify_claims(claims, {item.observation_id: item for item in observations})
    subquestions = {step.step_id: step.subquestion for step in plan.plan.steps}
    for claim in removed:
        unanswered.append(
            Unanswered(
                item_id=f"removed-{claim.claim_id}",
                subquestion=subquestions[claim.step_id],
                status="sin_respuesta",
                reason=(
                    "Se retiró una afirmación sin soporte exacto en las observaciones retenidas."
                ),
            )
        )
    raw = {
        "schema_version": "investigation-summary/1",
        "run_id": run.run_id,
        "plan_version": run.plan_version,
        "run_state": run.state,
        "claims": [item.model_dump(mode="json") for item in kept],
        "unanswered": [item.model_dump(mode="json") for item in unanswered][:80],
        "removed_claims": len(removed),
        "conclusion": "human_review_required",
    }
    return InvestigationSummary.model_validate({**raw, "sha256": canonical_json_hash(raw)})


def _claim(step: PlanStep, number: int, text: str, cited: Sequence[Observation], relations=()):
    return Claim(
        claim_id=f"{step.step_id}-c{number}",
        step_id=step.step_id,
        text=text[:600],
        observation_ids=[item.observation_id for item in cited][:20],
        relations=list(relations),
    )


def _step_claims(step: PlanStep, items: Sequence[Observation]) -> list[Claim]:
    head, rest = items[0], list(items[1:])
    out: list[Claim] = []
    kind = step.capability_id
    if kind == "company_directory_lookup" and _fact(head, "candidate_count") is not None:
        out.append(
            _claim(
                step,
                1,
                f"Candidatos del directorio retenido para «{_fact(head, 'query')}»: "
                f"{format_number(_fact(head, 'candidate_count'))}; ninguno se fusiona ni se elige "
                "automáticamente.",
                [head],
            )
        )
        for number, item in enumerate(rest[:3], start=2):
            if item.entity and item.entity.identifier:
                out.append(
                    _claim(
                        step,
                        number,
                        f"«{item.entity.label}» figura como candidato con identificador "
                        f"«{item.entity.identifier}»; requiere selección humana.",
                        [item],
                    )
                )
    elif kind == "organization_screening":
        checks = [value for value in items if value.kind == "screening_check"]
        for number, item in enumerate(checks, start=1):
            status = _fact(item, "status")
            if status in {"matched", "partial"} and _fact(item, "candidate_count") is not None:
                text = (
                    f"«{item.label}»: candidatos por coincidencia de nombre que requieren "
                    f"revisión humana: {format_number(_fact(item, 'candidate_count'))}."
                )
            elif status == "no_name_candidate":
                text = (
                    f"«{item.label}»: sin candidatos por nombre en el alcance consultado; no es "
                    "una autorización."
                )
            else:
                continue
            out.append(_claim(step, number, text, [item]))
    elif kind == "procurement_stage_lookup" and _fact(head, "returned_count") is not None:
        truncated = _fact(head, "truncated") == "true"
        out.append(
            _claim(
                step,
                1,
                f"Registros de «{head.label}» para «{_fact(head, 'query')}»: "
                f"{format_number(_fact(head, 'returned_count'))}"
                + ("; el resultado llegó al límite y está truncado." if truncated else "."),
                [head],
            )
        )
        for number, item in enumerate(rest[:3], start=2):
            if item.relation is not None:
                out.append(
                    _claim(
                        step,
                        number,
                        f"«{item.relation.source_label}» figura como entidad compradora del "
                        f"registro «{item.relation.target_label}».",
                        [item],
                        [item.relation.key],
                    )
                )
    elif kind == "decision_recipe_read":
        groups = sorted(
            (item for item in rest if item.kind == "aggregate_group" and _fact(item, "value")),
            key=lambda value: (-Decimal(_fact(value, "value")), value.ordinal),
        )
        for number, item in enumerate(groups[:3], start=1):
            out.append(
                _claim(
                    step,
                    number,
                    f"En «{item.geography.name}» ({_fact(item, 'year')}), «{item.label}» registró "
                    f"{format_number(_fact(item, 'value'))} {_unit(item, 'value')}.",
                    [item],
                )
            )
    elif kind == "consumer_survey_brief":
        indicators = [value for value in items if value.kind == "survey_indicator"]
        for number, item in enumerate(indicators[:4], start=1):
            if _fact(item, "value") is not None:
                out.append(
                    _claim(
                        step,
                        number,
                        f"«{item.label}»: {format_number(_fact(item, 'value'))} % de "
                        f"«{_fact(item, 'population')}» («{item.period}»).",
                        [item],
                    )
                )
    elif kind == "territory_comparison":
        for number, item in enumerate(items[:3], start=1):
            left, right = _fact(item, "left_value"), _fact(item, "right_value")
            if left is not None and right is not None:
                out.append(
                    _claim(
                        step,
                        number,
                        f"«{item.label}»: {format_number(left)} en «{_fact(item, 'left_name')}» y "
                        f"{format_number(right)} en «{_fact(item, 'right_name')}» "
                        f"({_unit(item, 'left_value')}).",
                        [item],
                    )
                )
    return out


def run_state(steps: Sequence[str], cancel_requested: bool) -> RunState:
    """One persisted state per run; unfinished work is never reported as success."""
    states = set(steps)
    if "running" in states:
        return "running"
    if cancel_requested:
        return "cancelled"
    if "queued" in states:
        return "running" if states - {"queued"} else "queued"
    if states == {"succeeded"}:
        return "succeeded"
    if states & {"succeeded", "partial"}:
        return "partial"
    if states == {"cancelled"}:
        return "cancelled"
    return "failed"
