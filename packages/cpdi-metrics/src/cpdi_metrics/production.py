"""The producer-owned metric catalog for the R1 curated domains.

This module contains contracts, not observations.  Every metric is approved as
an executable shape, while availability remains ``source_pending`` until P21
binds a real, quality-passing gold snapshot and immutable source revision.
Keeping the catalog in code makes its IDs, SQL, and hashes deterministic in an
installed application; the SQL files under ``sql/metrics`` are the reviewed
human-readable copies and are cross-checked by tests.
"""

from __future__ import annotations

import hashlib
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date
from types import MappingProxyType

from cpdi_contracts import MetricDefinition, MetricVersion, QueryLimits

from .contracts import CURATED_DOMAIN_COLUMNS
from .models import MetricPolicy
from .registry import MetricRegistry

_PARAMETER_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "properties": {
        "geography_version_id": {
            "type": "string",
            "maxLength": 120,
            "pattern": r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,119}$",
        },
        "geography_code": {
            "type": "string",
            "maxLength": 120,
            "pattern": r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,119}$",
        },
        "period_start": {"type": "date"},
        "period_end": {"type": "date"},
        "unit": {
            "type": "string",
            "maxLength": 64,
            "pattern": r"^[A-Za-z0-9][A-Za-z0-9_./%() -]{0,63}$",
        },
        "source_revision_id": {
            "type": "string",
            "maxLength": 200,
            "pattern": r"^[A-Za-z0-9][A-Za-z0-9_.:/+-]{0,199}$",
        },
    },
    "required": [
        "geography_version_id",
        "geography_code",
        "period_start",
        "period_end",
        "unit",
        "source_revision_id",
    ],
}

_LIMITS = QueryLimits(
    max_rows=1000,
    max_result_bytes=1_000_000,
    timeout_seconds=15,
    max_threads=2,
    memory_limit_mb=1024,
)

_RESULT_COLUMNS = tuple(CURATED_DOMAIN_COLUMNS)

_DOMAIN_SPECS = (
    (
        "departmental_gdp_activity",
        "PIB y actividad departamental",
        "Observaciones departamentales de PIB y actividad económica; no es un pronóstico causal.",
        "COP_millions",
        "DIVIPOLA",
        ("dane-departmental-gdp",),
        ("Annual or published-period GDP/activity totals; source revision required.",),
    ),
    (
        "sipsa_price_availability_trends",
        "Precios y disponibilidad SIPSA",
        (
            "Tendencias agregadas de precios mayoristas y disponibilidad; "
            "no contiene filas personales."
        ),
        "COP_per_kg",
        "DIVIPOLA",
        ("dane-sipsa-rest",),
        ("Published market observation period and resolved DIVIPOLA geography required.",),
    ),
    (
        "labor_geih_aggregates",
        "Mercado laboral GEIH agregado",
        "Indicadores agregados del mercado laboral GEIH; nunca expone microdatos individuales.",
        "percent",
        "DIVIPOLA",
        ("nada:900", "dane-geih-2026"),
        ("Aggregate or official tabulation only; individual GEIH rows are not an API input.",),
    ),
    (
        "cenu_business_density",
        "Densidad empresarial CENU",
        "Densidad de establecimientos agregada por territorio y periodo observado.",
        "businesses_per_1000",
        "DIVIPOLA",
        ("dane-cenu-public-rest",),
        ("Establishment aggregate and population denominator must share geography and period.",),
    ),
    (
        "population_projections",
        "Proyecciones de población DANE",
        "Población territorial proyectada por DANE con geografía y periodo explícitos.",
        "persons",
        "DIVIPOLA",
        ("dane-population-projections",),
        (
            "Only reviewed aggregate projections with resolved territorial codes are exposed; "
            "no individual records are accepted.",
        ),
    ),
    (
        "dian_trade",
        "Comercio exterior DIAN",
        "Valor agregado de importaciones o exportaciones por territorio y periodo publicado.",
        "USD",
        "DIVIPOLA",
        ("dian-trade-attachments",),
        (
            "Trade direction and published currency must be represented in the upstream metric "
            "code.",
        ),
    ),
    (
        "banrep_macro_series",
        "Series macroeconómicas BanRep",
        "Serie macroeconómica agregada del Banco de la República con semántica temporal explícita.",
        "basis_points",
        "COUNTRY",
        ("banrep-sdmx",),
        ("Country-level series only; a country geography version is required.",),
    ),
    (
        "secop_procurement_demand",
        "Demanda de contratación SECOP",
        "Agregados de demanda de contratación pública, sin exponer campos ni filas personales.",
        "COP",
        "DIVIPOLA",
        (
            "socrata:p6dx-8zbt",
            "socrata:jbjy-vk9h",
            "socrata:qmzu-gj57",
            "socrata:it5q-hg94",
            "socrata:4n4q-k399",
        ),
        (
            "Recent partitioned extraction is bounded; historical and null-date coverage "
            "remains a review queue.",
        ),
    ),
    (
        "supersociedades_company_financial_ratios",
        "Ratios financieros de Supersociedades",
        "Ratios financieros de entidades jurídicas identificadas, sujetos a revisión de identidad.",
        "ratio",
        "DIVIPOLA",
        (
            "socrata:6hqw-m3dm",
            "socrata:pfdp-zks5",
            "socrata:prwj-nzxa",
            "socrata:ctcp-462n",
            "socrata:y3gh-x5g7",
        ),
        (
            "Only reviewed legal-entity projections qualify; source rows and personal fields "
            "are excluded.",
        ),
    ),
)


_SQL_TEMPLATE = (
    "SELECT domain, metric_code, geography_code, geography_version_id, period_start, "
    "period_end, period_semantics, entity_id, entity_type, value, unit, estimate_status, "
    "quality_status, source_asset_id, source_revision_id, evidence_id, evidence_type "
    "FROM VIEW_NAME WHERE geography_version_id = $geography_version_id "
    "AND geography_code = $geography_code AND period_start >= $period_start "
    "AND period_end <= $period_end AND unit = $unit "
    "AND source_revision_id = $source_revision_id "
    "ORDER BY period_start, period_end, metric_code, source_revision_id"
)


def _sql(model_id: str) -> str:
    """Return one canonical gold-only SQL statement for a domain."""

    view = f"gold.curated_{model_id}_observations"
    return _SQL_TEMPLATE.replace("VIEW_NAME", view)


@dataclass(frozen=True, slots=True)
class ProductionMetricCatalog:
    """Deterministic P15 records consumed by P20/P21 composition."""

    definitions: tuple[MetricDefinition, ...]
    versions: tuple[MetricVersion, ...]
    policies: Mapping[str, MetricPolicy]

    def registry(self) -> MetricRegistry:
        return MetricRegistry(self.definitions, self.versions, self.policies)


def production_metric_catalog() -> ProductionMetricCatalog:
    """Build all production records without I/O or source claims."""

    definitions: list[MetricDefinition] = []
    versions: list[MetricVersion] = []
    policies: dict[str, MetricPolicy] = {}
    for (
        model_id,
        display_name,
        description,
        unit,
        geography_scheme,
        source_requirements,
        notes,
    ) in _DOMAIN_SPECS:
        version_id = f"metric-{model_id.replace('_', '-')}-v1"
        policy_id = f"policy-{model_id.replace('_', '-')}-v1"
        query_id = f"{model_id}_v1"
        sql = _sql(model_id)
        definitions.append(
            MetricDefinition(
                metric_code=model_id,
                display_name=display_name,
                description=description,
                unit=unit,
                dimensions=(
                    ["geography", "period", "entity"]
                    if model_id == "supersociedades_company_financial_ratios"
                    else ["geography", "period"]
                ),
                current_version_id=version_id,
                methodology_document_ids=(f"methodology-{model_id}-v1",),
            )
        )
        versions.append(
            MetricVersion(
                metric_version_id=version_id,
                metric_code=model_id,
                version=1,
                approved_query_id=query_id,
                query_hash={
                    "algorithm": "sha256",
                    "hex_digest": hashlib.sha256(sql.encode()).hexdigest(),
                },
                parameter_schema=_PARAMETER_SCHEMA,
                source_dependencies=[f"cpdi.curated.{model_id}.v1"],
                geography_scheme=geography_scheme,
                valid_from=date(2025, 1, 1),
                valid_to=None,
            )
        )
        policies[version_id] = MetricPolicy(
            policy_id=policy_id,
            approval_status="approved",
            normalized_query=sql,
            result_columns=_RESULT_COLUMNS,
            limits=_LIMITS,
            comparability_group=f"{model_id}-v1",
            period_semantics="period",
            unit=unit,
            quality_policy="allow_warnings",
            availability_status="source_pending",
            availability_reason=(
                "Source-backed gold snapshot and immutable source revision are not promoted; "
                "the contract is executable only after P21 binds both."
            ),
            source_requirements=source_requirements,
            geography_semantics=(
                "Resolved DIVIPOLA code and pinned geography version."
                if geography_scheme == "DIVIPOLA"
                else "Resolved country code and pinned country geography version."
            ),
            coverage_notes=notes,
            personal_row_policy="reject",
        )
    return ProductionMetricCatalog(tuple(definitions), tuple(versions), MappingProxyType(policies))


def production_metric_registry() -> MetricRegistry:
    """Return the validated deterministic registry for every curated domain."""

    return production_metric_catalog().registry()


__all__ = ["ProductionMetricCatalog", "production_metric_catalog", "production_metric_registry"]
