"""Which buyer channel and population a market question can honestly be answered for.

Published procurement, published incidence, published expenditure, population and
economic context, observed sector activity, customer measurement and scenarios are
different products, never a blended demand total (FINAL_PRODUCT_PLAN, "Exact market
workspace and calculations"). This closed matrix states, for every buyer channel and
evidence class, whether an approved capability answers it, gives context only, is
unconnected, does not apply, or is prohibited, and which route answers it. Execution
stays separately guarded: a prohibited cell is refused, never relabelled as another
channel's demand. The declared buyer industry only resolves through the reviewed
crosswalk. This module has no I/O.
"""

from __future__ import annotations

from functools import lru_cache
from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from cpdi_contracts.buyer_intent import BuyerChannel, BuyerIndustry
from cpdi_contracts.canonical import canonical_json_hash
from cpdi_contracts.industry_crosswalk import (
    ClassMatches,
    IndustryCrosswalk,
    IndustryResolution,
    class_matches,
    load_industry_crosswalk,
    resolve_industry,
)
from cpdi_contracts.published_consumer import Family

VERSION = "market-answerability/1"

EvidenceClass = Literal[
    "published_procurement",
    "published_incidence",
    "published_expenditure",
    "population_economic_context",
    "sector_activity",
    "customer_measurement",
    "scenario",
]
CellStatus = Literal[
    "answerable", "context_only", "scenario_only", "not_connected", "not_applicable", "prohibited"
]
Route = Literal[
    "customers_procurement",
    "published_consumer_builder",
    "markets_territory_profile",
    "markets_sector_recipes",
    "company_lookup",
    "scenarios",
]
Verdict = Literal[
    "answerable", "routed_to_published_consumer", "not_answerable_with_current_sources"
]
Population = Literal[
    "public_entities",
    "households",
    "persons",
    "registered_companies",
    "micro_businesses",
    "territory",
]
CHANNELS: tuple[BuyerChannel, ...] = ("public_institutions", "households", "private_businesses")
EVIDENCE_ORDER: tuple[EvidenceClass, ...] = (
    "published_procurement",
    "published_incidence",
    "published_expenditure",
    "population_economic_context",
    "sector_activity",
    "customer_measurement",
    "scenario",
)
# A population implies its buyer channel; territorial context belongs to none.
POPULATION_CHANNEL: dict[Population, BuyerChannel | None] = {
    "public_entities": "public_institutions",
    "households": "households",
    "persons": "households",
    "registered_companies": "private_businesses",
    "micro_businesses": "private_businesses",
    "territory": None,
}
REFUSED = frozenset({"not_applicable", "prohibited"})
ROUTED = frozenset({"answerable", "context_only", "scenario_only"})

Text = Annotated[str, Field(min_length=1, max_length=1000)]


class AnswerabilityModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class EvidenceClassDefinition(AnswerabilityModel):
    evidence_class: EvidenceClass
    label: Text
    permitted: Text
    prohibited: Text


class PopulationDefinition(AnswerabilityModel):
    population: Population
    label: Text
    buyer_channel: BuyerChannel | None


class AnswerabilityCell(AnswerabilityModel):
    buyer_channel: BuyerChannel
    evidence_class: EvidenceClass
    status: CellStatus
    statement: Text
    routes: Annotated[list[Route], Field(max_length=3)]
    source_ids: Annotated[list[Text], Field(max_length=6)]
    survey_families: Annotated[list[Family], Field(max_length=9)]

    @model_validator(mode="after")
    def coherent(self) -> Self:
        if (self.status in ROUTED) != bool(self.routes) or (
            bool(self.survey_families) and "published_consumer_builder" not in self.routes
        ):
            raise ValueError("ANSWERABILITY_CELL_INVALID")
        # Procurement answers only public purchasing; it is never another channel's demand.
        if self.evidence_class == "published_procurement" and self.status != (
            "answerable" if self.buyer_channel == "public_institutions" else "prohibited"
        ):
            raise ValueError("ANSWERABILITY_PROCUREMENT_CHANNEL")
        if "customers_procurement" in self.routes and (
            self.evidence_class != "published_procurement"
        ):
            raise ValueError("ANSWERABILITY_PROCUREMENT_ROUTE")
        return self


class ChannelAnswerability(AnswerabilityModel):
    buyer_channel: BuyerChannel
    verdict: Verdict
    summary: Text
    reason: Annotated[str, Field(max_length=1000)]
    cells: Annotated[list[AnswerabilityCell], Field(min_length=7, max_length=7)]

    @model_validator(mode="after")
    def complete(self) -> Self:
        if [item.evidence_class for item in self.cells] != list(EVIDENCE_ORDER) or any(
            item.buyer_channel != self.buyer_channel for item in self.cells
        ):
            raise ValueError("ANSWERABILITY_MATRIX_INCOMPLETE")
        answerable = [item for item in self.cells if item.status == "answerable"]
        expected: Verdict = (
            "answerable"
            if any("customers_procurement" in item.routes for item in answerable)
            else "routed_to_published_consumer"
            if answerable
            else "not_answerable_with_current_sources"
        )
        if self.verdict != expected or (expected != "answerable") != bool(self.reason):
            raise ValueError("ANSWERABILITY_VERDICT_INVALID")
        return self


class IndustryCatalog(AnswerabilityModel):
    """The whole reviewed crosswalk and its per-class matches, so a browser can resolve a
    private industry declaration locally without sending it anywhere."""

    crosswalk: IndustryCrosswalk
    classes: list[ClassMatches]


class MarketAnswerabilityCatalog(AnswerabilityModel):
    schema_version: Literal["market-answerability/1"] = VERSION
    evidence_classes: Annotated[list[EvidenceClassDefinition], Field(min_length=7, max_length=7)]
    populations: Annotated[list[PopulationDefinition], Field(min_length=6, max_length=6)]
    channels: Annotated[list[ChannelAnswerability], Field(min_length=3, max_length=3)]
    industry: IndustryCatalog
    sha256: Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]

    @model_validator(mode="after")
    def integrity(self) -> Self:
        if [item.buyer_channel for item in self.channels] != list(CHANNELS) or [
            item.evidence_class for item in self.evidence_classes
        ] != list(EVIDENCE_ORDER):
            raise ValueError("ANSWERABILITY_MATRIX_INCOMPLETE")
        if canonical_json_hash(self.model_dump(mode="json", exclude={"sha256"})) != self.sha256:
            raise ValueError("ANSWERABILITY_HASH_MISMATCH")
        return self


class PlanAnswerability(AnswerabilityModel):
    """Answerability pinned into an investigation plan for its declared scope."""

    version: Literal["market-answerability/1"] = VERSION
    population: Population | None
    buyer_channel: BuyerChannel | None
    verdict: Verdict | None
    summary: Annotated[str, Field(max_length=1000)]
    cells: Annotated[list[AnswerabilityCell], Field(max_length=7)]
    industry: IndustryResolution | None


EVIDENCE_CLASSES = (
    EvidenceClassDefinition(
        evidence_class="published_procurement",
        label="Compras públicas publicadas",
        permitted="Planes, procesos o contratos registrados en una cohorte declarada de la fuente.",
        prohibited="Todo el gasto del mercado o una oportunidad abierta actual.",
    ),
    EvidenceClassDefinition(
        evidence_class="published_incidence",
        label="Incidencia publicada por el DANE",
        permitted="Porcentaje de la población publicada que adquiere, accede, usa o participa, "
        "según el cuestionario exacto.",
        prohibited="Gasto en pesos cuando la celda no tiene un campo monetario.",
    ),
    EvidenceClassDefinition(
        evidence_class="published_expenditure",
        label="Gasto publicado (ENPH histórica, EGIT)",
        permitted="Gasto publicado con su denominador original: hogar adquirente (ENPH "
        "2016-2017) o persona que viajó, por día (EGIT).",
        prohibited="Ventas actuales por producto, participación de marca o gasto de todos los "
        "hogares.",
    ),
    EvidenceClassDefinition(
        evidence_class="population_economic_context",
        label="Población, empleo y PIB",
        permitted="Contexto demográfico y económico del territorio o de la actividad.",
        prohibited="Compras de productos, ingreso disponible o intención de compra.",
    ),
    EvidenceClassDefinition(
        evidence_class="sector_activity",
        label="Actividad sectorial observada",
        permitted="Actividad observada en la fuente o estimación publicada: registros "
        "turísticos o producción agrícola.",
        prohibited="Pedidos con nombre o compras por establecimiento.",
    ),
    EvidenceClassDefinition(
        evidence_class="customer_measurement",
        label="Datos del cliente o medición licenciada",
        permitted="Ventas, volumen o participación reales del alcance adquirido y permitido.",
        prohibited="Cobertura universal de minoristas o canales.",
    ),
    EvidenceClassDefinition(
        evidence_class="scenario",
        label="Escenario",
        permitted="Consecuencia de entradas y supuestos explícitos.",
        prohibited="Demanda observada o pronóstico validado.",
    ),
)

POPULATIONS = (
    PopulationDefinition(
        population="public_entities",
        label="Entidades públicas compradoras",
        buyer_channel="public_institutions",
    ),
    PopulationDefinition(population="households", label="Hogares", buyer_channel="households"),
    PopulationDefinition(
        population="persons", label="Personas (encuestas por persona)", buyer_channel="households"
    ),
    PopulationDefinition(
        population="registered_companies",
        label="Empresas registradas",
        buyer_channel="private_businesses",
    ),
    PopulationDefinition(
        population="micro_businesses",
        label="Micronegocios (24 ciudades)",
        buyer_channel="private_businesses",
    ),
    PopulationDefinition(
        population="territory", label="Territorio (contexto general)", buyer_channel=None
    ),
)

SECOP = ["socrata:9sue-ezhx", "socrata:p6dx-8zbt", "socrata:jbjy-vk9h"]
TERRITORY = ["dane-population-projections", "dane-departmental-gdp"]
NOT_CONNECTED = "No hay una integración aceptada de ERP, POS o CRM ni una medición licenciada; "
SCENARIO = "Solo un escenario rotulado: consecuencia de tus supuestos, no demanda observada ni "
SCENARIO_TAIL = "pronóstico validado."


def _cell(channel, evidence, status, statement, routes=(), sources=(), families=()) -> dict:
    return {
        "buyer_channel": channel,
        "evidence_class": evidence,
        "status": status,
        "statement": statement,
        "routes": list(routes),
        "source_ids": list(sources),
        "survey_families": list(families),
    }


MATRIX = (
    {
        "buyer_channel": "public_institutions",
        "verdict": "answerable",
        "summary": "Compras públicas registradas en SECOP II: planes, procesos o contratos por "
        "etapa, frase literal, año y ubicación del registro del comprador.",
        "reason": "",
        "cells": [
            _cell(
                "public_institutions",
                "published_procurement",
                "answerable",
                "Una etapa por consulta: planes anuales, procesos publicados o contratos "
                "registrados que contienen la frase literal. No es todo el gasto público ni una "
                "licitación abierta.",
                ["customers_procurement"],
                SECOP,
            ),
            _cell(
                "public_institutions",
                "published_incidence",
                "not_applicable",
                "Las encuestas del DANE a hogares y personas no miden adquisiciones de "
                "entidades públicas.",
            ),
            _cell(
                "public_institutions",
                "published_expenditure",
                "not_applicable",
                "La ENPH y la EGIT miden gasto de hogares y viajeros, no de entidades públicas.",
            ),
            _cell(
                "public_institutions",
                "population_economic_context",
                "context_only",
                "Población proyectada y PIB departamental como contexto del territorio; no son "
                "presupuesto ni compras de las entidades.",
                ["markets_territory_profile"],
                TERRITORY,
            ),
            _cell(
                "public_institutions",
                "sector_activity",
                "not_applicable",
                "Los registros turísticos y la producción agrícola no identifican compras de "
                "entidades públicas.",
            ),
            _cell(
                "public_institutions",
                "customer_measurement",
                "not_connected",
                NOT_CONNECTED + "tus ventas a entidades no se infieren.",
            ),
            _cell(
                "public_institutions",
                "scenario",
                "scenario_only",
                SCENARIO + SCENARIO_TAIL,
                ["scenarios"],
            ),
        ],
    },
    {
        "buyer_channel": "households",
        "verdict": "routed_to_published_consumer",
        "summary": "Estimaciones publicadas por el DANE para hogares y personas, cada una con "
        "su pregunta, población, dominio y periodo, en el constructor de informes de consumo.",
        "reason": "SECOP registra compras de entidades públicas; no mide demanda de hogares y "
        "la consulta de compras públicas se rechaza para este canal.",
        "cells": [
            _cell(
                "households",
                "published_procurement",
                "prohibited",
                "Las compras públicas registradas no son demanda de hogares; la consulta SECOP "
                "se rechaza para este canal.",
            ),
            _cell(
                "households",
                "published_incidence",
                "answerable",
                "Celdas publicadas de participación cultural (ECC), lectura (ENLEC), turismo "
                "interno (EGIT), acceso a internet de hogares (ECV 2025; Multipropósito 2021, "
                "Cundinamarca), tenencia de mascotas en Bogotá urbana (Multipropósito 2021) y "
                "usos de IA entre usuarios de IA (ENTIC Hogares 2024).",
                ["published_consumer_builder"],
                families=["ECC", "ENLEC", "EGIT", "ECV", "Multipurpose", "ENTIC Hogares"],
            ),
            _cell(
                "households",
                "published_expenditure",
                "answerable",
                "ENPH 2016-2017: gasto mensual promedio por hogar adquirente por división CCIF, "
                "histórico y nominal. EGIT 2026-I: gasto per cápita día de quienes viajaron, "
                "24 ciudades. No son ventas actuales.",
                ["published_consumer_builder"],
                families=["ENPH", "EGIT"],
            ),
            _cell(
                "households",
                "population_economic_context",
                "context_only",
                "Población proyectada y PIB departamental, uso del tiempo (ENUT) y déficit "
                "habitacional (ECV): contexto, no compras ni ingreso disponible.",
                ["markets_territory_profile", "published_consumer_builder"],
                TERRITORY,
                ["ENUT", "ECV"],
            ),
            _cell(
                "households",
                "sector_activity",
                "not_applicable",
                "Los registros turísticos y la producción agrícola describen productores y "
                "prestadores, no hogares.",
            ),
            _cell(
                "households",
                "customer_measurement",
                "not_connected",
                NOT_CONNECTED + "no hay ventas POS ni paneles de consumo.",
            ),
            _cell(
                "households", "scenario", "scenario_only", SCENARIO + SCENARIO_TAIL, ["scenarios"]
            ),
        ],
    },
    {
        "buyer_channel": "private_businesses",
        "verdict": "not_answerable_with_current_sources",
        "summary": "Solo contexto: grupo de actividad del PIB departamental, paquetes "
        "sectoriales revisados (RNT, EVA), micronegocios EMICRON y la búsqueda de una empresa "
        "por nombre o NIT.",
        "reason": "Ninguna fuente conectada observa compras ni intención de compra de empresas "
        "privadas: SECOP registra compradores públicos y el directorio identifica empresas, no "
        "su demanda.",
        "cells": [
            _cell(
                "private_businesses",
                "published_procurement",
                "prohibited",
                "SECOP registra compradores públicos; sus registros no se presentan como "
                "demanda de empresas privadas y la consulta se rechaza para este canal.",
            ),
            _cell(
                "private_businesses",
                "published_incidence",
                "context_only",
                "Solo micronegocios de 24 ciudades: porcentaje con computador, portátil o "
                "tableta (EMICRON 2025). No describe empresas formales ni otros productos.",
                ["published_consumer_builder"],
                families=["EMICRON"],
            ),
            _cell(
                "private_businesses",
                "published_expenditure",
                "not_applicable",
                "La ENPH y la EGIT miden gasto de hogares y viajeros, no compras de empresas.",
            ),
            _cell(
                "private_businesses",
                "population_economic_context",
                "context_only",
                "Valor agregado del grupo de actividad del PIB departamental que contiene la "
                "industria declarada, unidades económicas CENU por departamento y micronegocios "
                "EMICRON (24 ciudades); el directorio solo identifica una empresa por nombre o "
                "NIT.",
                ["markets_territory_profile", "published_consumer_builder", "company_lookup"],
                [*TERRITORY, "dane-cenu-public-rest", "company-directory"],
                ["EMICRON"],
            ),
            _cell(
                "private_businesses",
                "sector_activity",
                "context_only",
                "Solo para industrias con paquete revisado: RNT (divisiones CIIU 55 y 79) y EVA "
                "(grupos CIIU 011 y 012). Registros y producción, no compras.",
                ["markets_sector_recipes"],
                ["socrata:thwd-ivmp", "socrata:uejq-wxrr"],
            ),
            _cell(
                "private_businesses",
                "customer_measurement",
                "not_connected",
                NOT_CONNECTED + "las ventas a empresas no se infieren.",
            ),
            _cell(
                "private_businesses",
                "scenario",
                "scenario_only",
                SCENARIO + SCENARIO_TAIL,
                ["scenarios"],
            ),
        ],
    },
)


@lru_cache(maxsize=1)
def market_answerability_catalog() -> MarketAnswerabilityCatalog:
    raw = {
        "schema_version": VERSION,
        "evidence_classes": [item.model_dump(mode="json") for item in EVIDENCE_CLASSES],
        "populations": [item.model_dump(mode="json") for item in POPULATIONS],
        "channels": [
            ChannelAnswerability.model_validate(item).model_dump(mode="json") for item in MATRIX
        ],
        "industry": {
            "crosswalk": load_industry_crosswalk().model_dump(mode="json"),
            "classes": [item.model_dump(mode="json") for item in class_matches()],
        },
    }
    return MarketAnswerabilityCatalog.model_validate({**raw, "sha256": canonical_json_hash(raw)})


def channel_answerability(channel: BuyerChannel) -> ChannelAnswerability:
    return next(
        item for item in market_answerability_catalog().channels if item.buyer_channel == channel
    )


def answerability_cell(channel: BuyerChannel, evidence: EvidenceClass) -> AnswerabilityCell:
    return next(
        item for item in channel_answerability(channel).cells if item.evidence_class == evidence
    )


def effective_channel(
    population: Population | None, channel: BuyerChannel | None
) -> BuyerChannel | None:
    """The explicit channel, or the one a population implies; a conflict is refused."""
    implied = POPULATION_CHANNEL[population] if population else None
    if channel and implied and channel != implied:
        raise ValueError("ANSWERABILITY_POPULATION_CHANNEL_MISMATCH")
    return channel or implied


def plan_answerability(
    population: Population | None,
    channel: BuyerChannel | None,
    industry: BuyerIndustry | None,
) -> PlanAnswerability:
    resolved = effective_channel(population, channel)
    row = channel_answerability(resolved) if resolved else None
    return PlanAnswerability(
        population=population,
        buyer_channel=resolved,
        verdict=row.verdict if row else None,
        summary=row.summary if row else "Sin canal comprador: solo contexto territorial.",
        cells=list(row.cells) if row else [],
        industry=resolve_industry(industry) if industry is not None else None,
    )
