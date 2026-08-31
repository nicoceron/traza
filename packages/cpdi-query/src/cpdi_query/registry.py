"""Production approved-query and decision-journey registry.

The registry is deliberately closed-world.  It contains only P15 curated and
reviewed profile gold views whose contracts are present in the release, while
journey records may report dependencies owned by another package as
source-pending.  Report-template coverage is explicit so unsupported queries
cannot disappear silently.
No raw, bronze, case, user, or arbitrary SQL relation is registered here.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal

import sqlglot
from sqlglot import exp

from cpdi_contracts import ApprovedView, ColumnContract, QueryLimits
from cpdi_query.models import (
    ApprovedQueryDefinition,
    ApprovedQueryParameter,
    ApprovedQueryRegistry,
)

RegistryStatus = Literal["approved", "source_pending", "unavailable"]
ReportQueryStatus = Literal["registered", "unavailable"]
SourceReadiness = Literal["validated_source", "source_pending"]

_IDENTIFIER_PATTERN = r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,119}"
_SOURCE_REVISION_PATTERN = r"[A-Za-z0-9][A-Za-z0-9_.:/+-]{0,199}"
_UNIT_PATTERN = r"[A-Za-z0-9][A-Za-z0-9_./%() -]{0,63}"

_CURATED_MODELS: tuple[tuple[str, str, str], ...] = (
    (
        "departmental_gdp_activity",
        "PIB y actividad departamental",
        "cpdi.curated.departmental_gdp_activity.v1",
    ),
    (
        "sipsa_price_availability_trends",
        "Precios y disponibilidad SIPSA",
        "cpdi.curated.sipsa_price_availability_trends.v1",
    ),
    (
        "labor_geih_aggregates",
        "Mercado laboral GEIH agregado",
        "cpdi.curated.labor_geih_aggregates.v1",
    ),
    (
        "cenu_business_density",
        "Densidad empresarial CENU",
        "cpdi.curated.cenu_business_density.v1",
    ),
    (
        "population_projections",
        "Proyecciones de población DANE",
        "cpdi.curated.population_projections.v1",
    ),
    (
        "dian_trade",
        "Comercio exterior DIAN",
        "cpdi.curated.dian_trade.v1",
    ),
    (
        "banrep_macro_series",
        "Series macroeconómicas BanRep",
        "cpdi.curated.banrep_macro_series.v1",
    ),
    (
        "secop_procurement_demand",
        "Demanda de contratación SECOP",
        "cpdi.curated.secop_procurement_demand.v1",
    ),
    (
        "supersociedades_company_financial_ratios",
        "Ratios financieros de Supersociedades",
        "cpdi.curated.supersociedades_company_financial_ratios.v1",
    ),
)

_SQL_BY_MODEL: dict[str, str] = {
    "departmental_gdp_activity": (
        "SELECT domain, metric_code, geography_code, geography_version_id, period_start, "
        "period_end, period_semantics, entity_id, entity_type, value, unit, estimate_status, "
        "quality_status, source_asset_id, source_revision_id, evidence_id, evidence_type "
        "FROM gold.curated_departmental_gdp_activity_observations "
        "WHERE geography_version_id = $geography_version_id "
        "AND geography_code = $geography_code AND period_start >= $period_start "
        "AND period_end <= $period_end AND unit = $unit "
        "AND source_revision_id = $source_revision_id "
        "ORDER BY period_start, period_end, metric_code, source_revision_id"
    ),
    "sipsa_price_availability_trends": (
        "SELECT domain, metric_code, geography_code, geography_version_id, period_start, "
        "period_end, period_semantics, entity_id, entity_type, value, unit, estimate_status, "
        "quality_status, source_asset_id, source_revision_id, evidence_id, evidence_type "
        "FROM gold.curated_sipsa_price_availability_trends_observations "
        "WHERE geography_version_id = $geography_version_id "
        "AND geography_code = $geography_code AND period_start >= $period_start "
        "AND period_end <= $period_end AND unit = $unit "
        "AND source_revision_id = $source_revision_id "
        "ORDER BY period_start, period_end, metric_code, source_revision_id"
    ),
    "labor_geih_aggregates": (
        "SELECT domain, metric_code, geography_code, geography_version_id, period_start, "
        "period_end, period_semantics, entity_id, entity_type, value, unit, estimate_status, "
        "quality_status, source_asset_id, source_revision_id, evidence_id, evidence_type "
        "FROM gold.curated_labor_geih_aggregates_observations "
        "WHERE geography_version_id = $geography_version_id "
        "AND geography_code = $geography_code AND period_start >= $period_start "
        "AND period_end <= $period_end AND unit = $unit "
        "AND source_revision_id = $source_revision_id "
        "ORDER BY period_start, period_end, metric_code, source_revision_id"
    ),
    "cenu_business_density": (
        "SELECT domain, metric_code, geography_code, geography_version_id, period_start, "
        "period_end, period_semantics, entity_id, entity_type, value, unit, estimate_status, "
        "quality_status, source_asset_id, source_revision_id, evidence_id, evidence_type "
        "FROM gold.curated_cenu_business_density_observations "
        "WHERE geography_version_id = $geography_version_id "
        "AND geography_code = $geography_code AND period_start >= $period_start "
        "AND period_end <= $period_end AND unit = $unit "
        "AND source_revision_id = $source_revision_id "
        "ORDER BY period_start, period_end, metric_code, source_revision_id"
    ),
    "population_projections": (
        "SELECT domain, metric_code, geography_code, geography_version_id, period_start, "
        "period_end, period_semantics, entity_id, entity_type, value, unit, estimate_status, "
        "quality_status, source_asset_id, source_revision_id, evidence_id, evidence_type "
        "FROM gold.curated_population_projections_observations "
        "WHERE geography_version_id = $geography_version_id "
        "AND geography_code = $geography_code AND period_start >= $period_start "
        "AND period_end <= $period_end AND unit = $unit "
        "AND source_revision_id = $source_revision_id "
        "ORDER BY period_start, period_end, metric_code, source_revision_id"
    ),
    "dian_trade": (
        "SELECT domain, metric_code, geography_code, geography_version_id, period_start, "
        "period_end, period_semantics, entity_id, entity_type, value, unit, estimate_status, "
        "quality_status, source_asset_id, source_revision_id, evidence_id, evidence_type "
        "FROM gold.curated_dian_trade_observations "
        "WHERE geography_version_id = $geography_version_id "
        "AND geography_code = $geography_code AND period_start >= $period_start "
        "AND period_end <= $period_end AND unit = $unit "
        "AND source_revision_id = $source_revision_id "
        "ORDER BY period_start, period_end, metric_code, source_revision_id"
    ),
    "banrep_macro_series": (
        "SELECT domain, metric_code, geography_code, geography_version_id, period_start, "
        "period_end, period_semantics, entity_id, entity_type, value, unit, estimate_status, "
        "quality_status, source_asset_id, source_revision_id, evidence_id, evidence_type "
        "FROM gold.curated_banrep_macro_series_observations "
        "WHERE geography_version_id = $geography_version_id "
        "AND geography_code = $geography_code AND period_start >= $period_start "
        "AND period_end <= $period_end AND unit = $unit "
        "AND source_revision_id = $source_revision_id "
        "ORDER BY period_start, period_end, metric_code, source_revision_id"
    ),
    "secop_procurement_demand": (
        "SELECT domain, metric_code, geography_code, geography_version_id, period_start, "
        "period_end, period_semantics, entity_id, entity_type, value, unit, estimate_status, "
        "quality_status, source_asset_id, source_revision_id, evidence_id, evidence_type "
        "FROM gold.curated_secop_procurement_demand_observations "
        "WHERE geography_version_id = $geography_version_id "
        "AND geography_code = $geography_code AND period_start >= $period_start "
        "AND period_end <= $period_end AND unit = $unit "
        "AND source_revision_id = $source_revision_id "
        "ORDER BY period_start, period_end, metric_code, source_revision_id"
    ),
    "supersociedades_company_financial_ratios": (
        "SELECT domain, metric_code, geography_code, geography_version_id, period_start, "
        "period_end, period_semantics, entity_id, entity_type, value, unit, estimate_status, "
        "quality_status, source_asset_id, source_revision_id, evidence_id, evidence_type "
        "FROM gold.curated_supersociedades_company_financial_ratios_observations "
        "WHERE geography_version_id = $geography_version_id "
        "AND geography_code = $geography_code AND period_start >= $period_start "
        "AND period_end <= $period_end AND unit = $unit "
        "AND source_revision_id = $source_revision_id "
        "ORDER BY period_start, period_end, metric_code, source_revision_id"
    ),
}

_CURATED_COLUMNS: tuple[tuple[str, str, str, bool], ...] = (
    ("domain", "string", "Stable analytical domain identifier.", False),
    ("metric_code", "string", "Source-defined indicator code.", False),
    ("geography_code", "string", "Resolved geography code.", False),
    ("geography_version_id", "string", "Pinned P14 geography version.", False),
    ("period_start", "date", "Inclusive observation period start.", False),
    ("period_end", "date", "Inclusive observation period end.", False),
    ("period_semantics", "string", "Instant, period, cumulative, or stock.", False),
    ("entity_id", "string", "Optional P15 entity identifier.", True),
    ("entity_type", "string", "Entity type when an entity dimension exists.", True),
    ("value", "float", "Normalized numeric observation.", True),
    ("unit", "string", "Explicit observation unit.", False),
    ("estimate_status", "string", "Final, provisional, available, or suppressed.", False),
    ("quality_status", "string", "P13 quality status.", False),
    ("source_asset_id", "string", "P01 source asset identifier.", False),
    ("source_revision_id", "string", "Pinned P01 source revision.", False),
    ("evidence_id", "string", "P01 evidence reference identifier.", False),
    ("evidence_type", "string", "Evidence reference type.", False),
)
_CURATED_COLUMN_NAMES = tuple(item[0] for item in _CURATED_COLUMNS)
_RELEASE_COLUMNS = (
    "estimate_status",
    "quality_status",
    "source_asset_id",
    "source_revision_id",
    "evidence_id",
    "evidence_type",
)
_GRAIN = (
    "domain",
    "metric_code",
    "geography_code",
    "geography_version_id",
    "period_start",
    "period_end",
    "entity_id",
    "source_revision_id",
)

_OFAC_QUERY_ID = "ofac-sanctions-match-candidates-v1"
_OFAC_VIEW_NAME = "gold.ofac_sanctions_match_candidates"
_OFAC_SOURCE_DEPENDENCY = "cpdi.silver.ofac_match_candidates.v1"
_OFAC_CANDIDATE_COLUMNS = (
    "candidate_ref",
    "candidate_type",
    "programs",
    "match_status",
    "match_reason_codes",
    "review_status",
    "promotion_status",
    "quality_status",
    "entity_resolution_status",
    "entity_resolution_method",
    "source_system_id",
    "source_asset_id",
    "source_revision_id",
    "evidence_id",
    "evidence_type",
    "source_row_number",
    "normalization_version",
)
_OFAC_RELEASE_COLUMNS = (
    "match_reason_codes",
    "review_status",
    "promotion_status",
    "source_revision_id",
    "evidence_id",
    "evidence_type",
)
_OFAC_GRAIN = ("candidate_ref", "source_revision_id")

_COMPANY_COUNTERPARTY_QUERY_IDS = (
    "company-counterparty-financials-v1",
    "company-counterparty-procurement-v1",
    "company-counterparty-profile-v1",
    "company-counterparty-relationships-v1",
    "company-counterparty-review-signals-v1",
)
_COMPANY_COUNTERPARTY_OBSERVATION_COLUMNS = tuple(
    (
        name,
        logical_type,
        "Company-scoped entity identifier." if name == "entity_id" else description,
        False if name == "entity_id" else nullable,
    )
    for name, logical_type, description, nullable in _CURATED_COLUMNS
)

_REPORT_QUERY_COLUMNS: dict[str, tuple[tuple[str, str, str, bool], ...]] = {
    "organization-profile-v1": (
        ("entity_id", "string", "Stable reviewed entity identifier.", False),
        ("entity_type", "string", "Entity classification.", False),
        ("preferred_name", "string", "Reviewed preferred name.", False),
        ("status", "string", "Reviewed entity status.", False),
        ("identifier_summaries", "json", "Masked identifier summaries only.", False),
        ("evidence", "json", "Authorized evidence references.", False),
        ("names", "list<string>", "Reviewed public names.", False),
        ("facts", "json", "Reviewed public, non-personal facts.", False),
        ("source_asset_ids", "list<string>", "Supporting source assets.", False),
        ("warnings", "list<string>", "Projection caveats.", False),
        ("source_revision_ids", "list<string>", "Supporting source revisions.", False),
        ("updated_at", "timestamp", "Projection update time.", False),
    ),
    "entity-relationships-v1": (
        ("relationship_id", "string", "Stable relationship identifier.", False),
        ("relationship_type", "string", "Typed relationship predicate.", False),
        ("source_entity_id", "string", "Source entity identifier.", False),
        ("target_entity_id", "string", "Target entity identifier.", False),
        ("valid_from", "date", "Inclusive relationship start.", True),
        ("valid_to", "date", "Inclusive relationship end.", True),
        ("confidence", "float", "Reviewed relationship confidence.", True),
        ("review_status", "string", "Approved or source-asserted state.", False),
        ("evidence", "json", "Authorized evidence references.", False),
        ("source_revision_ids", "list<string>", "Supporting source revisions.", False),
    ),
    "quality-profile-v1": (
        ("target_id", "string", "Quality target identifier.", False),
        ("status", "string", "Current quality state.", False),
        ("severity", "string", "Highest open severity.", False),
        ("source_revision_ids", "list<string>", "Supporting source revisions.", False),
    ),
    "company-counterparty-financials-v1": _COMPANY_COUNTERPARTY_OBSERVATION_COLUMNS,
    "company-counterparty-procurement-v1": _COMPANY_COUNTERPARTY_OBSERVATION_COLUMNS,
    "company-counterparty-profile-v1": (
        ("entity_id", "string", "Stable reviewed company identifier.", False),
        ("entity_type", "string", "Entity classification.", False),
        ("preferred_name", "string", "Reviewed preferred name.", False),
        ("status", "string", "Reviewed entity status.", False),
        ("identifier_summaries", "json", "Masked identifier summaries only.", False),
        ("evidence", "json", "Authorized evidence references.", False),
        ("names", "list<string>", "Reviewed public names.", False),
        ("facts", "json", "Reviewed public, non-personal facts.", False),
        ("source_asset_ids", "list<string>", "Supporting source assets.", False),
        ("warnings", "list<string>", "Projection caveats.", False),
        ("source_revision_ids", "list<string>", "Supporting source revisions.", False),
        ("updated_at", "timestamp", "Projection update time.", False),
    ),
    "company-counterparty-relationships-v1": (
        ("relationship_id", "string", "Stable relationship identifier.", False),
        ("relationship_type", "string", "Typed relationship predicate.", False),
        ("source_entity_id", "string", "Source entity identifier.", False),
        ("target_entity_id", "string", "Target entity identifier.", False),
        ("valid_from", "date", "Inclusive relationship start.", True),
        ("valid_to", "date", "Inclusive relationship end.", True),
        ("confidence", "float", "Reviewed relationship confidence.", True),
        ("review_status", "string", "Approved or source-asserted state.", False),
        ("evidence", "json", "Authorized evidence references.", False),
        ("source_revision_ids", "list<string>", "Supporting source revisions.", False),
    ),
    "company-counterparty-review-signals-v1": (
        ("signal_id", "string", "Stable deterministic signal identifier.", False),
        ("entity_id", "string", "Company identifier receiving the signal.", False),
        ("signal_type", "string", "Non-adverse deterministic signal type.", False),
        ("reason_code", "string", "Machine-readable review reason.", False),
        ("summary", "string", "Non-conclusive signal explanation.", False),
        ("review_status", "string", "Deterministic review-required state.", False),
        ("rule_id", "string", "Versioned deterministic rule identifier.", False),
        ("rule_version", "string", "Deterministic rule version.", False),
        ("input_hash", "string", "Canonical non-sensitive input hash.", False),
        ("evidence_ids", "list<string>", "Supporting evidence references.", False),
        ("source_revision_ids", "list<string>", "Supporting source revisions.", False),
    ),
}

_REPORT_QUERY_SQL: dict[str, str] = {
    "organization-profile-v1": (
        "SELECT entity_id, entity_type, preferred_name, status, identifier_summaries, "
        "evidence, names, facts, source_asset_ids, warnings, source_revision_ids, updated_at "
        "FROM gold.entity_current WHERE entity_id = $entity_id "
        "AND entity_type IN ('legal_entity', 'public_body') "
        "AND review_status IN ('approved', 'source_asserted') "
        "AND $source_revision_id = ANY(source_revision_ids) ORDER BY entity_id"
    ),
    "entity-relationships-v1": (
        "SELECT relationship_id, relationship_type, source_entity_id, target_entity_id, "
        "valid_from, valid_to, confidence, review_status, evidence, source_revision_ids "
        "FROM gold.entity_relationship WHERE (source_entity_id = $entity_id "
        "OR target_entity_id = $entity_id) "
        "AND review_status IN ('approved', 'source_asserted') "
        "AND $source_revision_id = ANY(source_revision_ids) ORDER BY relationship_id"
    ),
    "quality-profile-v1": (
        "SELECT target_id, status, severity, source_revision_ids FROM gold.quality_profiles "
        "WHERE $source_revision_id = ANY(source_revision_ids) ORDER BY target_id"
    ),
    "company-counterparty-financials-v1": (
        "SELECT domain, metric_code, geography_code, geography_version_id, period_start, "
        "period_end, period_semantics, entity_id, entity_type, value, unit, estimate_status, "
        "quality_status, source_asset_id, source_revision_id, "
        "evidence_id, evidence_type "
        "FROM gold.company_counterparty_financial_observations "
        "WHERE entity_id = $entity_id AND materialization_id = $materialization_id "
        "ORDER BY period_start, period_end, metric_code, source_revision_id"
    ),
    "company-counterparty-procurement-v1": (
        "SELECT domain, metric_code, geography_code, geography_version_id, period_start, "
        "period_end, period_semantics, entity_id, entity_type, value, unit, estimate_status, "
        "quality_status, source_asset_id, source_revision_id, "
        "evidence_id, evidence_type "
        "FROM gold.company_counterparty_procurement_observations "
        "WHERE entity_id = $entity_id AND materialization_id = $materialization_id "
        "ORDER BY period_start, period_end, metric_code, source_revision_id"
    ),
    "company-counterparty-profile-v1": (
        "SELECT entity_id, entity_type, preferred_name, status, identifier_summaries, "
        "evidence, names, facts, source_asset_ids, warnings, source_revision_ids, updated_at "
        "FROM gold.company_counterparty_entity_profiles WHERE entity_id = $entity_id "
        "AND entity_type IN ('legal_entity', 'public_body') "
        "AND review_status IN ('approved', 'source_asserted') "
        "AND materialization_id = $materialization_id ORDER BY entity_id"
    ),
    "company-counterparty-relationships-v1": (
        "SELECT relationship_id, relationship_type, source_entity_id, target_entity_id, "
        "valid_from, valid_to, confidence, review_status, evidence, source_revision_ids "
        "FROM gold.company_counterparty_entity_relationships WHERE (source_entity_id = $entity_id "
        "OR target_entity_id = $entity_id) "
        "AND review_status IN ('approved', 'source_asserted') "
        "AND materialization_id = $materialization_id ORDER BY relationship_id"
    ),
    "company-counterparty-review-signals-v1": (
        "SELECT signal_id, entity_id, signal_type, reason_code, summary, review_status, "
        "rule_id, rule_version, input_hash, evidence_ids, source_revision_ids "
        "FROM gold.company_counterparty_review_signals WHERE entity_id = $entity_id "
        "AND materialization_id = $materialization_id ORDER BY signal_type, signal_id"
    ),
}

_REPORT_QUERY_METADATA: dict[str, tuple[str, str, tuple[str, ...], tuple[str, ...]]] = {
    "organization-profile-v1": (
        "Perfil de organización",
        "cpdi.entity.current.v1",
        ("entity_id", "source_revision_id"),
        ("evidence", "source_revision_ids"),
    ),
    "entity-relationships-v1": (
        "Relaciones de entidad",
        "cpdi.entity.relationship.v1",
        ("entity_id", "source_revision_id"),
        ("evidence", "source_revision_ids"),
    ),
    "quality-profile-v1": (
        "Estado de calidad y disponibilidad de fuentes",
        "gold.quality_profiles",
        ("source_revision_id",),
        ("source_revision_ids",),
    ),
    "company-counterparty-financials-v1": (
        "Company 360: financieros de Supersociedades",
        "cpdi.company_counterparty.financial_observation.v1",
        ("entity_id", "materialization_id"),
        (
            "estimate_status",
            "quality_status",
            "source_asset_id",
            "source_revision_id",
            "evidence_id",
            "evidence_type",
        ),
    ),
    "company-counterparty-procurement-v1": (
        "Company 360: demanda SECOP",
        "cpdi.company_counterparty.procurement_observation.v1",
        ("entity_id", "materialization_id"),
        (
            "estimate_status",
            "quality_status",
            "source_asset_id",
            "source_revision_id",
            "evidence_id",
            "evidence_type",
        ),
    ),
    "company-counterparty-profile-v1": (
        "Company 360: perfil de compañía",
        "cpdi.company_counterparty.entity_profile.v1",
        ("entity_id", "materialization_id"),
        ("evidence", "source_revision_ids"),
    ),
    "company-counterparty-relationships-v1": (
        "Company 360: relaciones de compañía",
        "cpdi.company_counterparty.entity_relationship.v1",
        ("entity_id", "materialization_id"),
        ("evidence", "source_revision_ids"),
    ),
    "company-counterparty-review-signals-v1": (
        "Company 360: señales deterministas de revisión",
        "cpdi.company_counterparty.review_signal.v1",
        ("entity_id", "materialization_id"),
        ("review_status", "evidence_ids", "source_revision_ids"),
    ),
}

_REPORT_VIEW_NAMES = {
    "organization-profile-v1": "gold.entity_current",
    "entity-relationships-v1": "gold.entity_relationship",
    "quality-profile-v1": "gold.quality_profiles",
    "company-counterparty-financials-v1": "gold.company_counterparty_financial_observations",
    "company-counterparty-procurement-v1": "gold.company_counterparty_procurement_observations",
    "company-counterparty-profile-v1": "gold.company_counterparty_entity_profiles",
    "company-counterparty-relationships-v1": "gold.company_counterparty_entity_relationships",
    "company-counterparty-review-signals-v1": "gold.company_counterparty_review_signals",
}


def _curated_view_name(model_id: str) -> str:
    return f"gold.curated_{model_id}_observations"


def _curated_columns() -> list[ColumnContract]:
    return [
        ColumnContract(
            name=name,
            logical_type=logical_type,
            nullable=nullable,
            description=description,
        )
        for name, logical_type, description, nullable in _CURATED_COLUMNS
    ]


def _ofac_candidate_columns() -> list[ColumnContract]:
    return [
        ColumnContract(
            name="candidate_ref",
            logical_type="string",
            nullable=False,
            description="Opaque candidate reference; raw source identity is excluded.",
            privacy_class="PSEUDONYMOUS_RESTRICTED",
        ),
        ColumnContract(
            name="candidate_type",
            logical_type="string",
            nullable=False,
            description="Source-designated candidate type; not an entity resolution.",
        ),
        ColumnContract(
            name="programs",
            logical_type="list<string>",
            nullable=False,
            description="Source sanctions program literals.",
        ),
        ColumnContract(
            name="match_status",
            logical_type="string",
            nullable=False,
            description="Always candidate_only; this surface never concludes a match.",
            accepted_values=["candidate_only"],
        ),
        ColumnContract(
            name="match_reason_codes",
            logical_type="list<string>",
            nullable=False,
            description="Non-adverse candidate-only match reasons.",
        ),
        ColumnContract(
            name="review_status",
            logical_type="string",
            nullable=False,
            description="Analyst review is required.",
            accepted_values=["review_required"],
        ),
        ColumnContract(
            name="promotion_status",
            logical_type="string",
            nullable=False,
            description="No reviewed snapshot has been promoted.",
            accepted_values=["source_pending"],
        ),
        ColumnContract(
            name="quality_status",
            logical_type="string",
            nullable=False,
            description="Structural quality state of the normalized source row.",
            accepted_values=["pass", "warning", "pending_review"],
        ),
        ColumnContract(
            name="entity_resolution_status",
            logical_type="string",
            nullable=False,
            description="Entity resolution is intentionally unresolved.",
            accepted_values=["unresolved"],
        ),
        ColumnContract(
            name="entity_resolution_method",
            logical_type="string",
            nullable=False,
            description="Explicit no-merge policy for a source-list candidate.",
            accepted_values=["candidate_only_no_merge"],
        ),
        ColumnContract(
            name="source_system_id",
            logical_type="string",
            nullable=False,
            description="Effective public source system.",
        ),
        ColumnContract(
            name="source_asset_id",
            logical_type="string",
            nullable=False,
            description="Pinned source asset reference.",
        ),
        ColumnContract(
            name="source_revision_id",
            logical_type="string",
            nullable=False,
            description="Pinned immutable source revision reference.",
        ),
        ColumnContract(
            name="evidence_id",
            logical_type="string",
            nullable=False,
            description="Evidence reference for the normalized source row.",
        ),
        ColumnContract(
            name="evidence_type",
            logical_type="string",
            nullable=False,
            description="Evidence reference type.",
            accepted_values=["source_revision", "source_manifest", "query_execution"],
        ),
        ColumnContract(
            name="source_row_number",
            logical_type="integer",
            nullable=False,
            description="1-based normalized source row ordinal.",
        ),
        ColumnContract(
            name="normalization_version",
            logical_type="string",
            nullable=False,
            description="Normalizer version that produced the input.",
        ),
    ]


def production_curated_views() -> tuple[ApprovedView, ...]:
    """Return P15 curated and safe candidate view contracts exposed to P17."""

    curated = tuple(
        ApprovedView(
            view_name=_curated_view_name(model_id),
            owner_package_id="P15",
            contract_version="1.0",
            allowed_roles=[
                "platform_admin",
                "data_steward",
                "analyst",
                "api_client",
                "internal_service",
            ],
            columns=_curated_columns(),
            max_default_rows=1000,
            evidence_columns=["source_revision_id", "evidence_id"],
        )
        for model_id, _display_name, _contract_id in _CURATED_MODELS
    )
    candidate = ApprovedView(
        view_name=_OFAC_VIEW_NAME,
        owner_package_id="P15",
        contract_version="1.0",
        allowed_roles=["platform_admin", "data_steward", "analyst", "internal_service"],
        columns=_ofac_candidate_columns(),
        max_default_rows=1000,
        evidence_columns=["source_revision_id", "evidence_id"],
    )
    return (*curated, candidate)


def _report_columns(query_id: str) -> list[ColumnContract]:
    try:
        columns = _REPORT_QUERY_COLUMNS[query_id]
    except KeyError:
        raise ValueError("PRODUCTION_REPORT_QUERY_NOT_REGISTERED") from None
    return [
        ColumnContract(
            name=name,
            logical_type=logical_type,
            nullable=nullable,
            description=description,
        )
        for name, logical_type, description, nullable in columns
    ]


def _report_view_columns(query_id: str) -> list[ColumnContract]:
    columns = _report_columns(query_id)
    if query_id in _COMPANY_COUNTERPARTY_QUERY_IDS:
        columns.append(
            ColumnContract(
                name="materialization_id",
                logical_type="string",
                nullable=False,
                description="Stable bounded Company 360 materialization ID.",
            )
        )
    if query_id in {"organization-profile-v1", "company-counterparty-profile-v1"}:
        columns.append(
            ColumnContract(
                name="review_status",
                logical_type="string",
                nullable=False,
                description="Approved or source-asserted projection state.",
            )
        )
    return columns


def production_report_views() -> tuple[ApprovedView, ...]:
    """Return only report-facing views with reviewed P15 backing contracts."""

    views: dict[str, ApprovedView] = {}
    for query_id in _REPORT_QUERY_COLUMNS:
        view_name = _REPORT_VIEW_NAMES[query_id]
        evidence_columns = [
            name
            for name, _logical_type, _description, _nullable in _REPORT_QUERY_COLUMNS[query_id]
            if name
            in {
                "evidence",
                "evidence_id",
                "source_revision_id",
                "source_revision_ids",
            }
        ]
        current = views.get(view_name)
        if current is None:
            views[view_name] = ApprovedView(
                view_name=view_name,
                owner_package_id="P15",
                contract_version="1.0",
                allowed_roles=[
                    "platform_admin",
                    "data_steward",
                    "analyst",
                    "api_client",
                    "internal_service",
                ],
                columns=_report_view_columns(query_id),
                max_default_rows=1000,
                evidence_columns=evidence_columns,
            )
            continue

        known_columns = {column.name for column in current.columns}
        merged_columns = [*current.columns]
        merged_columns.extend(
            column for column in _report_view_columns(query_id) if column.name not in known_columns
        )
        merged_evidence = list(dict.fromkeys([*current.evidence_columns, *evidence_columns]))
        views[view_name] = ApprovedView(
            view_name=current.view_name,
            owner_package_id=current.owner_package_id,
            contract_version=current.contract_version,
            allowed_roles=list(current.allowed_roles),
            columns=merged_columns,
            max_default_rows=current.max_default_rows,
            evidence_columns=merged_evidence,
        )
    return tuple(views.values())


def _parameters() -> tuple[ApprovedQueryParameter, ...]:
    return (
        ApprovedQueryParameter(
            "geography_version_id",
            "string",
            min_length=1,
            max_length=120,
            pattern=_IDENTIFIER_PATTERN,
        ),
        ApprovedQueryParameter(
            "geography_code",
            "string",
            min_length=1,
            max_length=120,
            pattern=_IDENTIFIER_PATTERN,
        ),
        ApprovedQueryParameter("period_start", "date"),
        ApprovedQueryParameter("period_end", "date"),
        ApprovedQueryParameter(
            "unit",
            "string",
            min_length=1,
            max_length=64,
            pattern=_UNIT_PATTERN,
        ),
        ApprovedQueryParameter(
            "source_revision_id",
            "string",
            min_length=1,
            max_length=200,
            pattern=_SOURCE_REVISION_PATTERN,
        ),
    )


def _report_parameters(query_id: str) -> tuple[ApprovedQueryParameter, ...]:
    if query_id in _COMPANY_COUNTERPARTY_QUERY_IDS:
        return (
            ApprovedQueryParameter(
                "entity_id", "string", min_length=1, max_length=200, pattern=_IDENTIFIER_PATTERN
            ),
            ApprovedQueryParameter(
                "materialization_id",
                "string",
                min_length=1,
                max_length=200,
                pattern=_IDENTIFIER_PATTERN,
            ),
        )
    if query_id in {"organization-profile-v1", "entity-relationships-v1"}:
        return (
            ApprovedQueryParameter(
                "entity_id", "string", min_length=1, max_length=200, pattern=_IDENTIFIER_PATTERN
            ),
            ApprovedQueryParameter(
                "source_revision_id",
                "string",
                min_length=1,
                max_length=200,
                pattern=_SOURCE_REVISION_PATTERN,
            ),
        )
    if query_id == "quality-profile-v1":
        return (
            ApprovedQueryParameter(
                "source_revision_id",
                "string",
                min_length=1,
                max_length=200,
                pattern=_SOURCE_REVISION_PATTERN,
            ),
        )
    raise ValueError("PRODUCTION_REPORT_QUERY_NOT_REGISTERED")


def _sql(model_id: str) -> str:
    try:
        return _SQL_BY_MODEL[model_id]
    except KeyError:
        raise ValueError("PRODUCTION_QUERY_MODEL_NOT_REGISTERED") from None


def _ofac_candidate_query_definition() -> ApprovedQueryDefinition:
    return ApprovedQueryDefinition(
        approved_query_id=_OFAC_QUERY_ID,
        version=1,
        sql=(
            "SELECT candidate_ref, candidate_type, programs, match_status, "
            "match_reason_codes, review_status, promotion_status, quality_status, "
            "entity_resolution_status, entity_resolution_method, source_system_id, "
            "source_asset_id, source_revision_id, evidence_id, evidence_type, "
            "source_row_number, normalization_version "
            "FROM gold.ofac_sanctions_match_candidates "
            "WHERE review_status = 'review_required' "
            "AND promotion_status = 'source_pending' "
            "AND source_system_id = 'ofac-sanctions-list-service' "
            "AND source_revision_id = $source_revision_id "
            "ORDER BY candidate_ref"
        ),
        parameters=(
            ApprovedQueryParameter(
                "source_revision_id",
                "string",
                min_length=1,
                max_length=200,
                pattern=_SOURCE_REVISION_PATTERN,
            ),
        ),
        limits=QueryLimits(
            max_rows=1000,
            max_result_bytes=1_000_000,
            timeout_seconds=15,
            max_threads=2,
            memory_limit_mb=1024,
        ),
        allowed_view_names=(_OFAC_VIEW_NAME,),
        display_name="Candidatos de revisión de lista OFAC",
        source_readiness="source_pending",
        source_dependencies=(_OFAC_SOURCE_DEPENDENCY,),
        grain=_OFAC_GRAIN,
        release_columns=_OFAC_RELEASE_COLUMNS,
        result_columns=_OFAC_CANDIDATE_COLUMNS,
    )


def production_report_query_definitions() -> tuple[ApprovedQueryDefinition, ...]:
    """Build fixed definitions for report queries backed by reviewed gold views."""

    limits = QueryLimits(
        max_rows=1000,
        max_result_bytes=1_000_000,
        timeout_seconds=15,
        max_threads=2,
        memory_limit_mb=1024,
    )
    definitions: list[ApprovedQueryDefinition] = []
    for query_id, (
        display_name,
        source_dependency,
        _parameter_names,
        release_columns,
    ) in _REPORT_QUERY_METADATA.items():
        view_name = _REPORT_VIEW_NAMES[query_id]
        definitions.append(
            ApprovedQueryDefinition(
                approved_query_id=query_id,
                version=1,
                sql=_REPORT_QUERY_SQL[query_id],
                parameters=_report_parameters(query_id),
                limits=limits,
                allowed_view_names=(view_name,),
                display_name=display_name,
                source_dependencies=(source_dependency,),
                release_columns=release_columns,
                result_columns=tuple(item[0] for item in _REPORT_QUERY_COLUMNS[query_id]),
                source_readiness=(
                    "validated_source"
                    if query_id in _COMPANY_COUNTERPARTY_QUERY_IDS
                    else "source_pending"
                ),
            )
        )
    return tuple(definitions)


def production_query_definitions() -> tuple[ApprovedQueryDefinition, ...]:
    """Build all executable production definitions, including report queries."""

    limits = QueryLimits(
        max_rows=1000,
        max_result_bytes=1_000_000,
        timeout_seconds=15,
        max_threads=2,
        memory_limit_mb=1024,
    )
    curated = tuple(
        ApprovedQueryDefinition(
            approved_query_id=f"{model_id}_v1",
            version=1,
            sql=_sql(model_id),
            parameters=_parameters(),
            limits=limits,
            allowed_view_names=(_curated_view_name(model_id),),
            display_name=display_name,
            source_dependencies=(contract_id,),
            grain=_GRAIN,
            release_columns=_RELEASE_COLUMNS,
            result_columns=_CURATED_COLUMN_NAMES,
            max_period_days=3665,
            source_readiness="source_pending",
        )
        for model_id, display_name, contract_id in _CURATED_MODELS
    )
    return (*curated, _ofac_candidate_query_definition(), *production_report_query_definitions())


@dataclass(frozen=True, slots=True)
class ApprovedQueryCatalogEntry:
    """Operational status for a query contract, separate from its SQL."""

    approved_query_id: str
    display_name: str
    status: RegistryStatus
    source_readiness: SourceReadiness
    definition: ApprovedQueryDefinition | None
    reason_code: str | None = None
    reason: str | None = None


@dataclass(frozen=True, slots=True)
class ProductionReportQueryCoverage:
    """Closed-world status for every query referenced by production reports."""

    report_query_id: str
    status: ReportQueryStatus
    approved_query_id: str | None
    backing_view: str | None
    template_owner_package_id: str
    source_readiness: SourceReadiness = "source_pending"
    blocker_code: str | None = None
    blocker: str | None = None


def production_report_query_coverage() -> tuple[ProductionReportQueryCoverage, ...]:
    """Return registered and explicitly unavailable report-query contracts."""

    report_query_ids = {
        *(f"{model_id}_v1" for model_id, _display_name, _contract_id in _CURATED_MODELS),
        *_REPORT_QUERY_COLUMNS,
    }
    registered = tuple(
        ProductionReportQueryCoverage(
            report_query_id=definition.approved_query_id,
            status="registered",
            approved_query_id=definition.approved_query_id,
            backing_view=definition.allowed_view_names[0],
            template_owner_package_id="P18",
            source_readiness=definition.source_readiness,
        )
        for definition in production_query_definitions()
        if definition.approved_query_id in report_query_ids
    )
    unavailable = (
        ProductionReportQueryCoverage(
            report_query_id="territorial-demand-by-department",
            status="unavailable",
            approved_query_id=None,
            backing_view=None,
            template_owner_package_id="P18",
            blocker_code="P15_DEPARTMENT_DEMAND_CONTRACT_MISSING",
            blocker=(
                "The template requires a department_code demand series, but the reviewed "
                "gold.territorial_profiles contract exposes only generic metric observations "
                "and no department-level demand field."
            ),
        ),
    )
    return (*registered, *unavailable)


@dataclass(frozen=True, slots=True)
class DecisionJourneyDefinition:
    """A deterministic journey plan; it never executes SQL itself."""

    journey_id: str
    display_name: str
    required_query_ids: tuple[str, ...]
    missing_dependencies: tuple[str, ...]
    status: RegistryStatus
    source_readiness: SourceReadiness
    reason_code: str | None = None
    reason: str | None = None


class ProductionApprovedQueryRegistry:
    """Closed registry for P17 queries and the three decision journeys."""

    def __init__(
        self,
        definitions: Sequence[ApprovedQueryDefinition] | None = None,
        journeys: Sequence[DecisionJourneyDefinition] | None = None,
    ) -> None:
        definitions = tuple(definitions or production_query_definitions())
        self._validate_definitions(definitions)
        self._validate_report_coverage()
        self.query_registry = ApprovedQueryRegistry(definitions)
        entries = [
            ApprovedQueryCatalogEntry(
                approved_query_id=definition.approved_query_id,
                display_name=definition.display_name,
                status=(
                    "source_pending"
                    if definition.source_readiness == "source_pending"
                    else "approved"
                ),
                source_readiness=definition.source_readiness,
                definition=definition,
            )
            for definition in definitions
        ]
        for item in production_report_query_coverage():
            if item.status == "unavailable":
                entries.append(
                    ApprovedQueryCatalogEntry(
                        approved_query_id=item.report_query_id,
                        display_name=item.report_query_id,
                        status="unavailable",
                        source_readiness=item.source_readiness,
                        definition=None,
                        reason_code=item.blocker_code,
                        reason=item.blocker,
                    )
                )
        self._entries = tuple(entries)
        self._journeys = tuple(journeys or production_decision_journeys())
        self._validate_journeys(self._journeys)

    @staticmethod
    def _validate_definitions(definitions: Sequence[ApprovedQueryDefinition]) -> None:
        expected_views = (
            {_curated_view_name(model_id) for model_id, _, _ in _CURATED_MODELS}
            | {_OFAC_VIEW_NAME}
            | {view.view_name for view in production_report_views()}
        )
        if len(definitions) != len(_CURATED_MODELS) + len(_REPORT_QUERY_COLUMNS) + 1:
            raise ValueError("PRODUCTION_QUERY_DOMAIN_COUNT_INVALID")
        if any(len(item.allowed_view_names) != 1 for item in definitions):
            raise ValueError("PRODUCTION_QUERY_VIEW_COUNT_INVALID")
        if {item.allowed_view_names[0] for item in definitions} != expected_views:
            raise ValueError("PRODUCTION_QUERY_DOMAIN_SET_INVALID")
        for definition in definitions:
            if re.fullmatch(r"[a-z][a-z0-9_-]{2,127}", definition.approved_query_id) is None:
                raise ValueError("PRODUCTION_QUERY_ID_INVALID")
            if definition.approval_status != "approved":
                raise ValueError("PRODUCTION_QUERY_NOT_APPROVED")
            if definition.source_readiness not in {"validated_source", "source_pending"}:
                raise ValueError("PRODUCTION_QUERY_SOURCE_READINESS_INVALID")
            view_name = definition.allowed_view_names[0]
            if view_name not in expected_views:
                raise ValueError("PRODUCTION_QUERY_VIEW_NOT_CURATED")
            sql_lower = definition.sql.casefold()
            if any(token in sql_lower for token in ("raw", "bronze", "join", "case")):
                raise ValueError("PRODUCTION_QUERY_BOUNDARY_VIOLATION")
            if "*" in definition.sql or re.search(r"\b(limit|offset)\b", sql_lower):
                raise ValueError("PRODUCTION_QUERY_LIMIT_MUST_BE_SERVER_ENFORCED")
            if definition.limits.max_rows > 1000:
                raise ValueError("PRODUCTION_QUERY_RESULT_CAP_INVALID")
            if definition.approved_query_id in _REPORT_QUERY_COLUMNS:
                expected_columns = tuple(
                    item[0] for item in _REPORT_QUERY_COLUMNS[definition.approved_query_id]
                )
                expected_release = _REPORT_QUERY_METADATA[definition.approved_query_id][3]
                if tuple(definition.result_columns) != expected_columns:
                    raise ValueError("PRODUCTION_QUERY_RESULT_COLUMNS_INVALID")
                if tuple(definition.release_columns) != expected_release:
                    raise ValueError("PRODUCTION_QUERY_RELEASE_COLUMNS_INVALID")
                if definition.grain:
                    raise ValueError("PRODUCTION_QUERY_GRAIN_INVALID")
            elif definition.approved_query_id == _OFAC_QUERY_ID:
                if definition.source_readiness != "source_pending":
                    raise ValueError("OFAC_QUERY_SOURCE_READINESS_INVALID")
                if tuple(definition.result_columns) != _OFAC_CANDIDATE_COLUMNS:
                    raise ValueError("PRODUCTION_QUERY_RESULT_COLUMNS_INVALID")
                if tuple(definition.release_columns) != _OFAC_RELEASE_COLUMNS:
                    raise ValueError("PRODUCTION_QUERY_RELEASE_COLUMNS_INVALID")
                if tuple(definition.grain) != _OFAC_GRAIN:
                    raise ValueError("PRODUCTION_QUERY_GRAIN_INVALID")
                if definition.source_dependencies != (_OFAC_SOURCE_DEPENDENCY,):
                    raise ValueError("OFAC_QUERY_SOURCE_DEPENDENCY_INVALID")
            else:
                if tuple(definition.result_columns) != _CURATED_COLUMN_NAMES:
                    raise ValueError("PRODUCTION_QUERY_RESULT_COLUMNS_INVALID")
                if tuple(definition.release_columns) != _RELEASE_COLUMNS:
                    raise ValueError("PRODUCTION_QUERY_RELEASE_COLUMNS_INVALID")
                if tuple(definition.grain) != _GRAIN:
                    raise ValueError("PRODUCTION_QUERY_GRAIN_INVALID")
            statement = sqlglot.parse_one(definition.sql, read="duckdb")
            placeholders = {placeholder.name for placeholder in statement.find_all(exp.Placeholder)}
            if placeholders != {parameter.name for parameter in definition.parameters}:
                raise ValueError("PRODUCTION_QUERY_PARAMETERS_INVALID")
            tables = tuple(statement.find_all(exp.Table))
            referenced = {_table_name(table) for table in tables}
            if referenced != {view_name}:
                raise ValueError("PRODUCTION_QUERY_RELATIONS_INVALID")

    @staticmethod
    def _validate_journeys(journeys: Sequence[DecisionJourneyDefinition]) -> None:
        expected = {
            "territorial-investment",
            "company-counterparty",
            "market-monitoring",
        }
        ids = [journey.journey_id for journey in journeys]
        if set(ids) != expected or len(ids) != len(expected):
            raise ValueError("PRODUCTION_JOURNEY_SET_INVALID")
        query_ids = {definition.approved_query_id for definition in production_query_definitions()}
        for journey in journeys:
            if not journey.required_query_ids:
                raise ValueError("PRODUCTION_JOURNEY_QUERIES_REQUIRED")
            missing = set(journey.required_query_ids) - query_ids
            if missing != set(journey.missing_dependencies):
                raise ValueError("PRODUCTION_JOURNEY_QUERY_SET_INVALID")
            if journey.status == "approved" and journey.missing_dependencies:
                raise ValueError("PRODUCTION_JOURNEY_STATUS_INVALID")
            if journey.source_readiness == "validated_source" and journey.status != "approved":
                raise ValueError("PRODUCTION_JOURNEY_READINESS_INVALID")

    @staticmethod
    def _validate_report_coverage() -> None:
        coverage = production_report_query_coverage()
        ids = [item.report_query_id for item in coverage]
        if len(ids) != len(set(ids)):
            raise ValueError("PRODUCTION_REPORT_QUERY_COVERAGE_DUPLICATE")
        registered = {
            item.approved_query_id
            for item in coverage
            if item.status == "registered" and item.approved_query_id is not None
        }
        expected_registered = {
            *(f"{model_id}_v1" for model_id, _display_name, _contract_id in _CURATED_MODELS),
            *_REPORT_QUERY_COLUMNS,
        }
        if registered != expected_registered:
            raise ValueError("PRODUCTION_REPORT_QUERY_COVERAGE_REGISTRY_MISMATCH")
        for item in coverage:
            if item.status == "registered":
                if item.blocker_code or item.blocker or item.backing_view is None:
                    raise ValueError("PRODUCTION_REPORT_QUERY_REGISTERED_BLOCKER_INVALID")
            elif not item.blocker_code or not item.blocker or item.approved_query_id is not None:
                raise ValueError("PRODUCTION_REPORT_QUERY_UNAVAILABLE_BLOCKER_INVALID")

    def get(self, approved_query_id: str) -> ApprovedQueryDefinition:
        return self.query_registry.get(approved_query_id)

    def get_report_query_coverage(self, report_query_id: str) -> ProductionReportQueryCoverage:
        for item in production_report_query_coverage():
            if item.report_query_id == report_query_id:
                return item
        raise KeyError(report_query_id)

    def list_report_query_coverage(self) -> tuple[ProductionReportQueryCoverage, ...]:
        return production_report_query_coverage()

    def list_entries(self) -> tuple[ApprovedQueryCatalogEntry, ...]:
        return self._entries

    def get_journey(self, journey_id: str) -> DecisionJourneyDefinition:
        for journey in self._journeys:
            if journey.journey_id == journey_id:
                return journey
        raise KeyError(journey_id)

    def list_journeys(self) -> tuple[DecisionJourneyDefinition, ...]:
        return self._journeys


def _table_name(table: exp.Table) -> str:
    return ".".join(part.name for part in table.parts).casefold()


def production_decision_journeys() -> tuple[DecisionJourneyDefinition, ...]:
    """Return the three journeys with honest cross-package readiness states."""

    return (
        DecisionJourneyDefinition(
            journey_id="territorial-investment",
            display_name="Brief territorial para decisión",
            required_query_ids=(
                "departmental_gdp_activity_v1",
                "labor_geih_aggregates_v1",
                "cenu_business_density_v1",
                "sipsa_price_availability_trends_v1",
                "population_projections_v1",
                "dian_trade_v1",
                "secop_procurement_demand_v1",
            ),
            missing_dependencies=(),
            status="approved",
            source_readiness="source_pending",
            reason_code="SOURCE_MATERIALIZATION_PENDING",
            reason=(
                "Every territorial query contract exists; source-backed gold promotion remains "
                "explicit and fail-closed."
            ),
        ),
        DecisionJourneyDefinition(
            journey_id="company-counterparty",
            display_name="Revisión de compañía y contraparte",
            required_query_ids=(
                "company-counterparty-financials-v1",
                "company-counterparty-procurement-v1",
                "company-counterparty-profile-v1",
                "company-counterparty-relationships-v1",
                "company-counterparty-review-signals-v1",
            ),
            missing_dependencies=(),
            status="approved",
            source_readiness="validated_source",
            reason_code=None,
            reason=(
                "Company-scoped observations, profile, relationships, and review signals are "
                "materialized atomically from bounded, raw-preserved public-source requests."
            ),
        ),
        DecisionJourneyDefinition(
            journey_id="market-monitoring",
            display_name="Monitoreo de mercado",
            required_query_ids=(
                "sipsa_price_availability_trends_v1",
                "banrep_macro_series_v1",
                "dian_trade_v1",
                "secop_procurement_demand_v1",
            ),
            missing_dependencies=(),
            status="approved",
            source_readiness="source_pending",
            reason_code="SOURCE_MATERIALIZATION_PENDING",
            reason="All four curated view contracts exist; live source promotion remains explicit.",
        ),
    )


def production_approved_query_registry() -> ProductionApprovedQueryRegistry:
    """Construct the validated release registry for application composition."""

    return ProductionApprovedQueryRegistry()


__all__ = [
    "ApprovedQueryCatalogEntry",
    "DecisionJourneyDefinition",
    "ProductionApprovedQueryRegistry",
    "production_approved_query_registry",
    "production_curated_views",
    "production_decision_journeys",
    "production_query_definitions",
]
