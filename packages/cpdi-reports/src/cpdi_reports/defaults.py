"""Frozen first-release report templates."""

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from cpdi_reports.models import (
    ReportParameterSpec,
    ReportQuerySpec,
    ReportTemplateDefinition,
)
from cpdi_reports.templates import COMPANY_REVIEW_SIGNAL_SECTION_KEY, ReportTemplateRegistry

REPOSITORY_ROOT = Path(__file__).resolve().parents[4]
REPORT_TEMPLATE_DIR = Path(
    os.environ.get("CPDI_REPORT_TEMPLATE_DIR", REPOSITORY_ROOT / "templates/reports")
)

DECISION_BRIEF_V1 = ReportTemplateDefinition(
    template_code="decision-brief",
    template_version=1,
    input_schema_version="1.0",
    locale="es-CO",
    template_path=REPORT_TEMPLATE_DIR / "decision_brief_v1.html",
    template_sha256="03c1f467a99b2b573fe8db8726b9a4e304cee4c13ab63517f12a9ecf31550b53",
    stylesheet_path=REPORT_TEMPLATE_DIR / "decision_brief_v1.css",
    stylesheet_sha256="65db37df4c73d9f2d4e715b12c78a59cbdb448b4f30095126ebaf2dfd597b52d",
    parameters=(
        ReportParameterSpec(
            name="department_code",
            kind="string",
            min_length=2,
            max_length=5,
        ),
    ),
    queries=(
        ReportQuerySpec(
            approved_query_id="territorial-demand-by-department",
            section_key="territorial-demand",
            section_title="Indicadores territoriales de demanda",
            claim_id="territorial-demand-signal",
            claim_type="metric",
            claim_label="La consulta territorial aprobada produjo evidencia",
            parameter_bindings=(("department_code", "department_code"),),
        ),
    ),
)


@dataclass(frozen=True, slots=True)
class ReportJourneyDefinition:
    """A report journey bound to P15/P14 approved gold projections.

    Coverage entries are deliberately explicit: a source component can be
    listed as unavailable or not promoted without pretending that a queryable
    gold view exists.  The query service remains the only execution boundary.
    """

    code: str
    label: str
    template: ReportTemplateDefinition
    approved_gold_views: tuple[str, ...]
    coverage: tuple[tuple[str, str, str], ...]


_JOURNEY_PARAMETERS = (
    ReportParameterSpec("geography_version_id", "string", min_length=1, max_length=120),
    ReportParameterSpec("geography_code", "string", min_length=1, max_length=32),
    ReportParameterSpec("period_start", "date"),
    ReportParameterSpec("period_end", "date"),
    ReportParameterSpec("unit", "string", min_length=1, max_length=64),
    ReportParameterSpec("source_revision_id", "string", min_length=1, max_length=200),
    ReportParameterSpec("entity_id", "string", required=False, min_length=1, max_length=200),
)

_COMPANY_COUNTERPARTY_PARAMETERS = (
    ReportParameterSpec("entity_id", "string", min_length=1, max_length=200),
    ReportParameterSpec("materialization_id", "string", min_length=1, max_length=200),
    # These optional fields are retained so callers can reuse a journey request
    # envelope without weakening the entity/revision bindings below.
    ReportParameterSpec(
        "geography_version_id", "string", required=False, min_length=1, max_length=120
    ),
    ReportParameterSpec("geography_code", "string", required=False, min_length=1, max_length=32),
    ReportParameterSpec("period_start", "date", required=False),
    ReportParameterSpec("period_end", "date", required=False),
    ReportParameterSpec("unit", "string", required=False, min_length=1, max_length=64),
)


def _metric_query(
    query_id: str,
    section_key: str,
    title: str,
    claim_id: str,
    *,
    claim_type: Literal["source_fact", "metric", "inference"] = "metric",
    bindings: tuple[tuple[str, str], ...] = (
        ("geography_version_id", "geography_version_id"),
        ("geography_code", "geography_code"),
        ("period_start", "period_start"),
        ("period_end", "period_end"),
        ("unit", "unit"),
        ("source_revision_id", "source_revision_id"),
    ),
) -> ReportQuerySpec:
    return ReportQuerySpec(
        approved_query_id=query_id,
        section_key=section_key,
        section_title=title,
        claim_id=claim_id,
        claim_type=claim_type,
        claim_label="La vista gold aprobada produjo evidencia para esta sección",
        parameter_bindings=bindings,
    )


TERRITORIAL_INVESTMENT_BRIEF_V1 = ReportTemplateDefinition(
    template_code="territorial-investment-brief",
    template_version=1,
    input_schema_version="1.0",
    locale="es-CO",
    template_path=REPORT_TEMPLATE_DIR / "territorial_investment_brief_v1.html",
    template_sha256="c48c825e0dfccb5207c82023fdc30f41de3f7ff3ff10c504fa714b1d3d2532d6",
    stylesheet_path=REPORT_TEMPLATE_DIR / "decision_brief_v1.css",
    stylesheet_sha256="65db37df4c73d9f2d4e715b12c78a59cbdb448b4f30095126ebaf2dfd597b52d",
    parameters=_JOURNEY_PARAMETERS,
    queries=(
        _metric_query(
            "departmental_gdp_activity_v1",
            "gdp-activity",
            "PIB y actividad departamental",
            "territorial-gdp-activity",
        ),
        _metric_query(
            "labor_geih_aggregates_v1",
            "labor",
            "Mercado laboral GEIH agregado",
            "territorial-labor",
        ),
        _metric_query(
            "cenu_business_density_v1", "cenu", "Densidad empresarial CENU", "territorial-cenu"
        ),
        _metric_query(
            "sipsa_price_availability_trends_v1",
            "sipsa",
            "Precios y disponibilidad SIPSA",
            "territorial-sipsa",
        ),
        _metric_query(
            "population_projections_v1",
            "population",
            "Población territorial",
            "territorial-population",
        ),
        _metric_query("dian_trade_v1", "trade", "Comercio exterior DIAN", "territorial-trade"),
        _metric_query(
            "secop_procurement_demand_v1",
            "procurement",
            "Demanda de contratación SECOP",
            "territorial-procurement",
        ),
    ),
)


COMPANY_COUNTERPARTY_REVIEW_V1 = ReportTemplateDefinition(
    template_code="company-counterparty-review",
    template_version=1,
    input_schema_version="1.0",
    locale="es-CO",
    template_path=REPORT_TEMPLATE_DIR / "company_counterparty_review_v1.html",
    template_sha256="e1fa922f034b6ade920679870cd4c788cfd0072a92e0f379c60bcb36fa6a1929",
    stylesheet_path=REPORT_TEMPLATE_DIR / "decision_brief_v1.css",
    stylesheet_sha256="65db37df4c73d9f2d4e715b12c78a59cbdb448b4f30095126ebaf2dfd597b52d",
    parameters=_COMPANY_COUNTERPARTY_PARAMETERS,
    queries=(
        _metric_query(
            "company-counterparty-financials-v1",
            "financials",
            "Company 360: financieros de Supersociedades",
            "counterparty-financials",
            bindings=(
                ("entity_id", "entity_id"),
                ("materialization_id", "materialization_id"),
            ),
        ),
        _metric_query(
            "company-counterparty-procurement-v1",
            "secop-demand",
            "Company 360: demanda SECOP",
            "counterparty-secop-demand",
            bindings=(
                ("entity_id", "entity_id"),
                ("materialization_id", "materialization_id"),
            ),
        ),
        _metric_query(
            "company-counterparty-profile-v1",
            "organization",
            "Company 360: perfil de compañía",
            "counterparty-organization",
            claim_type="source_fact",
            bindings=(
                ("entity_id", "entity_id"),
                ("materialization_id", "materialization_id"),
            ),
        ),
        _metric_query(
            "company-counterparty-relationships-v1",
            "relationships",
            "Company 360: relaciones de compañía",
            "counterparty-relationships",
            claim_type="source_fact",
            bindings=(
                ("entity_id", "entity_id"),
                ("materialization_id", "materialization_id"),
            ),
        ),
        _metric_query(
            "company-counterparty-review-signals-v1",
            COMPANY_REVIEW_SIGNAL_SECTION_KEY,
            "Company 360: señales deterministas de revisión requerida",
            "counterparty-review-required-signals",
            claim_type="source_fact",
            bindings=(
                ("entity_id", "entity_id"),
                ("materialization_id", "materialization_id"),
            ),
        ),
    ),
)


MARKET_MONITORING_V1 = ReportTemplateDefinition(
    template_code="market-monitoring",
    template_version=1,
    input_schema_version="1.0",
    locale="es-CO",
    template_path=REPORT_TEMPLATE_DIR / "market_monitoring_v1.html",
    template_sha256="41ad3666d11e1b8bb9b2f4c67621542af936f0b5de9315f96a5002d14fcdc956",
    stylesheet_path=REPORT_TEMPLATE_DIR / "decision_brief_v1.css",
    stylesheet_sha256="65db37df4c73d9f2d4e715b12c78a59cbdb448b4f30095126ebaf2dfd597b52d",
    parameters=_JOURNEY_PARAMETERS,
    queries=(
        _metric_query(
            "sipsa_price_availability_trends_v1",
            "sipsa",
            "Precios y disponibilidad SIPSA",
            "market-sipsa",
        ),
        _metric_query(
            "banrep_macro_series_v1", "banrep", "Series macroeconómicas BanRep", "market-banrep"
        ),
        _metric_query("dian_trade_v1", "trade", "Comercio exterior DIAN", "market-trade"),
        _metric_query(
            "secop_procurement_demand_v1",
            "regional-demand",
            "Demanda regional SECOP",
            "market-demand",
        ),
    ),
)


REPORT_JOURNEYS = (
    ReportJourneyDefinition(
        code="territorial-investment",
        label="Brief territorial para decisión",
        template=TERRITORIAL_INVESTMENT_BRIEF_V1,
        approved_gold_views=(
            "gold.curated_departmental_gdp_activity_observations",
            "gold.curated_labor_geih_aggregates_observations",
            "gold.curated_cenu_business_density_observations",
            "gold.curated_sipsa_price_availability_trends_observations",
            "gold.curated_population_projections_observations",
            "gold.curated_dian_trade_observations",
            "gold.curated_secop_procurement_demand_observations",
        ),
        coverage=(
            (
                "GDP, labor, CENU, SIPSA, población, trade y procurement",
                "queryable",
                "Vistas gold P15 aprobadas.",
            ),
            (
                "Geografía",
                "pinned",
                "La consulta exige geography_version_id y código; no se permite unión "
                "solo por nombre.",
            ),
        ),
    ),
    ReportJourneyDefinition(
        code="company-counterparty",
        label="Revisión de compañía y contraparte",
        template=COMPANY_COUNTERPARTY_REVIEW_V1,
        approved_gold_views=(
            "gold.company_counterparty_financial_observations",
            "gold.company_counterparty_procurement_observations",
            "gold.company_counterparty_entity_profiles",
            "gold.company_counterparty_entity_relationships",
            "gold.company_counterparty_review_signals",
        ),
        coverage=(
            (
                "Financieros Supersociedades, SECOP, perfil, relaciones y señales",
                "queryable",
                "Consultas Company 360 sobre una materialización Gold atómica y acotada.",
            ),
            (
                "SECOP contratos/procesos/sanciones a nivel de registro",
                "not_promoted",
                "No existe una vista gold P15 aprobada para exponerlos en este reporte.",
            ),
            (
                "Decisión final",
                "human_review",
                "Nunca se genera automáticamente; requiere revisión y decisión autorizada.",
            ),
        ),
    ),
    ReportJourneyDefinition(
        code="market-monitoring",
        label="Monitoreo de mercado",
        template=MARKET_MONITORING_V1,
        approved_gold_views=(
            "gold.curated_sipsa_price_availability_trends_observations",
            "gold.curated_banrep_macro_series_observations",
            "gold.curated_dian_trade_observations",
            "gold.curated_secop_procurement_demand_observations",
        ),
        coverage=(
            ("SIPSA, BanRep, DIAN y demanda regional", "queryable", "Vistas gold P15 aprobadas."),
            (
                "Predicción o recomendación de mercado",
                "human_review",
                "El reporte solo muestra observaciones y cálculos aprobados.",
            ),
        ),
    ),
)


APPROVED_QUERY_VIEWS = {
    # The P17 registry explicitly marks territorial-demand-by-department as
    # unavailable until P15 publishes its department-demand contract. Keep it
    # out of this executable view map so P18 cannot present the stale alias as
    # approved evidence.
    "population_projections_v1": "gold.curated_population_projections_observations",
    "departmental_gdp_activity_v1": "gold.curated_departmental_gdp_activity_observations",
    "labor_geih_aggregates_v1": "gold.curated_labor_geih_aggregates_observations",
    "sipsa_price_availability_trends_v1": (
        "gold.curated_sipsa_price_availability_trends_observations"
    ),
    "cenu_business_density_v1": "gold.curated_cenu_business_density_observations",
    "secop_procurement_demand_v1": "gold.curated_secop_procurement_demand_observations",
    "supersociedades_company_financial_ratios_v1": (
        "gold.curated_supersociedades_company_financial_ratios_observations"
    ),
    "banrep_macro_series_v1": "gold.curated_banrep_macro_series_observations",
    "dian_trade_v1": "gold.curated_dian_trade_observations",
    "organization-profile-v1": "gold.entity_current",
    "entity-relationships-v1": "gold.entity_relationship",
    "quality-profile-v1": "gold.quality_profiles",
    "company-counterparty-financials-v1": "gold.company_counterparty_financial_observations",
    "company-counterparty-procurement-v1": "gold.company_counterparty_procurement_observations",
    "company-counterparty-profile-v1": "gold.company_counterparty_entity_profiles",
    "company-counterparty-relationships-v1": "gold.company_counterparty_entity_relationships",
    "company-counterparty-review-signals-v1": "gold.company_counterparty_review_signals",
}


def report_journey_registry() -> dict[str, ReportJourneyDefinition]:
    return {item.template.template_code: item for item in REPORT_JOURNEYS}


def default_report_registry() -> ReportTemplateRegistry:
    return ReportTemplateRegistry([DECISION_BRIEF_V1, *(item.template for item in REPORT_JOURNEYS)])


__all__ = [
    "APPROVED_QUERY_VIEWS",
    "COMPANY_COUNTERPARTY_REVIEW_V1",
    "DECISION_BRIEF_V1",
    "MARKET_MONITORING_V1",
    "REPORT_JOURNEYS",
    "TERRITORIAL_INVESTMENT_BRIEF_V1",
    "ReportJourneyDefinition",
    "default_report_registry",
    "report_journey_registry",
]
