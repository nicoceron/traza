"""Evidence-backed curated models for the first analytical domain set.

The domain models deliberately share one narrow row contract.  Source-specific
parsing stays upstream; P15 only accepts rows that have already been typed,
geography-resolved by P14, quality-evaluated by P13, and tied to immutable P01
revision/evidence identifiers.  This keeps a missing join or source revision
from becoming a plausible-looking metric.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Literal

import polars as pl

from cpdi_contracts import ContractViolation, CuratedBuildContext

from .contracts import curated_domain_contract
from .curation import CuratedModel, CuratedModelRegistry, SourceFrameLoader

_EVIDENCE_TYPES = frozenset(
    {"source_revision", "source_manifest", "query_execution", "metric_observation"}
)
_AMBIGUOUS = frozenset({"ambiguous", "unresolved", "multiple", "review_required"})
_PERSONAL_NAME_PARTS = frozenset(
    {"email", "phone", "mobile", "address", "birth", "cedula", "personal", "private"}
)
_REQUIRED_COLUMNS = (
    "domain",
    "metric_code",
    "geography_code",
    "geography_version_id",
    "period_start",
    "period_end",
    "period_semantics",
    "unit",
    "estimate_status",
    "quality_status",
    "source_asset_id",
    "source_revision_id",
    "evidence_id",
    "evidence_type",
    "geography_resolution_status",
    "geography_resolution_method",
    "entity_resolution_status",
)


@dataclass(frozen=True)
class CuratedDomainSpec:
    """Immutable source and semantic requirements for one curated domain."""

    model_id: str
    source_table: str
    value_column: str
    period_semantics: Literal["instant", "period", "cumulative", "stock"]
    allowed_units: tuple[str, ...]
    description: str


CURATED_DOMAIN_SPECS = (
    CuratedDomainSpec(
        "departmental_gdp_activity",
        "silver.departmental_gdp_activity",
        "gdp_value",
        "period",
        ("COP_millions", "percent", "index_points"),
        "Departmental GDP and economic activity observations.",
    ),
    CuratedDomainSpec(
        "labor_geih_aggregates",
        "silver.labor_geih_aggregates",
        "indicator_value",
        "period",
        ("percent", "persons", "COP", "index_points"),
        "GEIH labor-market aggregates, never individual microdata.",
    ),
    CuratedDomainSpec(
        "sipsa_price_availability_trends",
        "silver.sipsa_price_availability_trends",
        "indicator_value",
        "period",
        ("COP_per_kg", "tons", "index_points"),
        "SIPSA wholesale price and availability trends.",
    ),
    CuratedDomainSpec(
        "cenu_business_density",
        "silver.cenu_business_density",
        "business_density",
        "period",
        ("businesses_per_1000", "business_count", "percent"),
        "CENU establishment counts and business density aggregates.",
    ),
    CuratedDomainSpec(
        "population_projections",
        "silver.population_projections",
        "population_value",
        "period",
        ("persons", "persons_thousands"),
        "DANE population projections by reviewed territorial geography and period.",
    ),
    CuratedDomainSpec(
        "secop_procurement_demand",
        "silver.secop_procurement_demand",
        "demand_value",
        "period",
        ("COP", "contract_count", "COP_per_contract", "percent"),
        "SECOP procurement demand aggregates without personal supplier rows.",
    ),
    CuratedDomainSpec(
        "supersociedades_company_financial_ratios",
        "silver.supersociedades_company_financial_ratios",
        "ratio_value",
        "period",
        ("ratio", "percent", "COP"),
        "Supersociedades company-level financial ratios.",
    ),
    CuratedDomainSpec(
        "banrep_macro_series",
        "silver.banrep_macro_series",
        "indicator_value",
        "period",
        ("percent", "COP_per_USD", "index_points", "basis_points"),
        "Banco de la República macroeconomic series.",
    ),
    CuratedDomainSpec(
        "dian_trade",
        "silver.dian_trade",
        "trade_value",
        "period",
        ("COP", "USD", "tons", "percent"),
        "DIAN import and export aggregates.",
    ),
)

CURATED_DOMAIN_TABLE_CONTRACTS = tuple(
    curated_domain_contract(spec.model_id, spec.source_table) for spec in CURATED_DOMAIN_SPECS
)


def _text(value: pl.Expr) -> pl.Expr:
    return value.cast(pl.String, strict=False).str.strip_chars()


def _date(value: pl.Expr, dtype: pl.DataType) -> pl.Expr:
    if dtype == pl.Date:
        return value
    return value.cast(pl.Date, strict=False)


def _unsafe_columns(columns: set[str]) -> list[str]:
    unsafe = []
    for name in sorted(columns):
        parts = set(name.casefold().replace("-", "_").split("_"))
        if parts.intersection(_PERSONAL_NAME_PARTS):
            unsafe.append(name)
    return unsafe


def _raise(code: str, message: str, *, details: dict[str, Any] | None = None) -> None:
    raise ContractViolation(message, code=code, details=details or {})


def _validate_input(
    frame: pl.LazyFrame,
    context: CuratedBuildContext,
    spec: CuratedDomainSpec,
) -> dict[str, pl.DataType]:
    schema = frame.collect_schema()
    columns = set(schema.names())
    required = {*_REQUIRED_COLUMNS, spec.value_column}
    missing = sorted(required - columns)
    if missing:
        _raise(
            "CURATED_INPUT_SCHEMA_MISSING",
            "Curated input is missing required evidence or semantic columns.",
            details={"columns": missing, "model_id": spec.model_id},
        )
    if _unsafe_columns(columns):
        _raise(
            "CURATED_PERSONAL_COLUMNS_REJECTED",
            "Curated models reject inputs carrying personal-row fields.",
            details={"columns": _unsafe_columns(columns), "model_id": spec.model_id},
        )

    snapshot_tables = {item.table_name for item in context.source_snapshots}
    if spec.source_table not in snapshot_tables:
        _raise(
            "CURATED_SOURCE_SNAPSHOT_MISSING",
            "Curated input source table is not pinned to a P06 snapshot.",
            details={"source_table": spec.source_table},
        )
    if not context.source_revision_ids:
        _raise("CURATED_SOURCE_REVISION_REQUIRED", "Curated input requires a source revision.")
    if len(set(context.source_revision_ids)) != 1:
        _raise(
            "CURATED_SOURCE_REVISION_AMBIGUOUS",
            "Each domain model requires exactly one pinned source revision.",
            details={"source_revision_count": len(set(context.source_revision_ids))},
        )

    checks: list[pl.Expr] = [pl.len().alias("row_count")]
    required_values = required - {spec.value_column}
    for name in required_values:
        checks.append(pl.col(name).null_count().alias(f"null__{name}"))
    for name in (
        "domain",
        "metric_code",
        "geography_code",
        "geography_version_id",
        "period_semantics",
        "unit",
        "estimate_status",
        "quality_status",
        "source_asset_id",
        "source_revision_id",
        "evidence_id",
        "evidence_type",
        "geography_resolution_status",
        "geography_resolution_method",
        "entity_resolution_status",
    ):
        checks.append(
            ((_text(pl.col(name)).is_null()) | (_text(pl.col(name)) == ""))
            .sum()
            .alias(f"empty__{name}")
        )
    checks.extend(
        [
            (~pl.col("source_revision_id").is_in(list(context.source_revision_ids)))
            .sum()
            .alias("foreign_revision"),
            (pl.col("source_revision_id").n_unique() > 1).alias("multiple_row_revisions"),
            (~pl.col("unit").is_in(list(spec.allowed_units))).sum().alias("invalid_unit"),
            (~pl.col("quality_status").is_in(["pass", "warning"])).sum().alias("invalid_quality"),
            (~pl.col("evidence_type").is_in(list(_EVIDENCE_TYPES))).sum().alias("invalid_evidence"),
            (~pl.col("domain").eq(spec.model_id)).sum().alias("wrong_domain"),
            (~pl.col("period_semantics").eq(spec.period_semantics))
            .sum()
            .alias("wrong_period_semantics"),
            _text(pl.col("geography_resolution_status"))
            .str.to_lowercase()
            .is_in(list(_AMBIGUOUS))
            .sum()
            .alias("ambiguous_geography"),
            _text(pl.col("entity_resolution_status"))
            .str.to_lowercase()
            .is_in(list(_AMBIGUOUS))
            .sum()
            .alias("ambiguous_entity"),
            _text(pl.col("geography_resolution_method"))
            .str.to_lowercase()
            .is_in(["", "name", "name_only", "name-only"])
            .sum()
            .alias("name_only_geography"),
            (_text(pl.col("geography_resolution_status")).str.to_lowercase() != "resolved")
            .sum()
            .alias("unresolved_geography"),
            (~pl.col("source_revision_id").is_null()).sum().alias("revision_present"),
            (
                pl.col(spec.value_column).is_not_null()
                & pl.col(spec.value_column).cast(pl.Float64, strict=False).is_null()
            )
            .sum()
            .alias("non_numeric_value"),
            (
                pl.col(spec.value_column).is_null()
                & (_text(pl.col("estimate_status")).str.to_lowercase() != "suppressed")
            )
            .sum()
            .alias("unexpected_null_value"),
            (
                pl.col("period_start").is_not_null()
                & _date(pl.col("period_start"), schema["period_start"]).is_null()
            )
            .sum()
            .alias("invalid_period_start"),
            (
                pl.col("period_end").is_not_null()
                & _date(pl.col("period_end"), schema["period_end"]).is_null()
            )
            .sum()
            .alias("invalid_period_end"),
            (
                _date(pl.col("period_start"), schema["period_start"])
                > _date(pl.col("period_end"), schema["period_end"])
            )
            .fill_null(False)
            .sum()
            .alias("period_order_invalid"),
        ]
    )
    if "is_person" in columns:
        checks.append(
            pl.col("is_person").fill_null(False).cast(pl.Boolean).sum().alias("personal_flag")
        )
    if "row_subject_type" in columns:
        checks.append(
            _text(pl.col("row_subject_type"))
            .str.to_lowercase()
            .is_in(["person", "natural_person", "individual"])
            .sum()
            .alias("personal_subject")
        )
    for name in ("join_status", "geography_join_status", "entity_join_status"):
        if name in columns:
            checks.append(
                _text(pl.col(name))
                .str.to_lowercase()
                .is_in(list(_AMBIGUOUS))
                .sum()
                .alias(f"ambiguous__{name}")
            )
    for name in ("join_candidate_count", "geography_candidate_count", "entity_candidate_count"):
        if name in columns:
            checks.append((pl.col(name).fill_null(0) > 1).sum().alias(f"multiple__{name}"))

    summary = frame.select(checks).collect(engine="streaming").row(0, named=True)
    if summary["row_count"] == 0:
        _raise(
            "CURATED_INPUT_EMPTY", "Curated input has no rows.", details={"model_id": spec.model_id}
        )
    nulls = sorted(
        name.removeprefix("null__")
        for name, value in summary.items()
        if name.startswith("null__") and value
    )
    empties = sorted(
        name.removeprefix("empty__")
        for name, value in summary.items()
        if name.startswith("empty__") and value
    )
    if nulls or empties:
        _raise(
            "CURATED_REQUIRED_VALUE_MISSING",
            "Curated input has missing required semantic or evidence values.",
            details={"null_columns": nulls, "empty_columns": empties},
        )
    failures = {
        key: value
        for key, value in summary.items()
        if key
        in {
            "foreign_revision",
            "multiple_row_revisions",
            "invalid_unit",
            "invalid_quality",
            "invalid_evidence",
            "wrong_domain",
            "wrong_period_semantics",
            "ambiguous_geography",
            "ambiguous_entity",
            "name_only_geography",
            "unresolved_geography",
            "non_numeric_value",
            "unexpected_null_value",
            "invalid_period_start",
            "invalid_period_end",
            "period_order_invalid",
            "personal_flag",
            "personal_subject",
        }
        and value
    }
    failures.update(
        {
            key: value
            for key, value in summary.items()
            if (key.startswith("ambiguous__") or key.startswith("multiple__")) and value
        }
    )
    if failures:
        code = (
            "CURATED_PERSONAL_ROWS_REJECTED"
            if {"personal_flag", "personal_subject"}.intersection(failures)
            else "CURATED_AMBIGUOUS_JOIN_REJECTED"
            if any(
                key.startswith(("ambiguous", "multiple", "name_only", "unresolved"))
                for key in failures
            )
            else "CURATED_INPUT_QUALITY_REJECTED"
        )
        _raise(
            code,
            "Curated input failed an evidence, quality, join, or typing requirement.",
            details={"failures": failures, "model_id": spec.model_id},
        )
    return dict(schema)


def _transform_domain(
    frames: Mapping[str, pl.LazyFrame],
    context: CuratedBuildContext,
    spec: CuratedDomainSpec,
) -> pl.LazyFrame:
    try:
        frame = frames[spec.source_table]
    except KeyError:
        _raise(
            "CURATED_SOURCE_FRAME_MISSING",
            "Curated source loader did not return the declared source table.",
            details={"source_table": spec.source_table},
        )
    schema = _validate_input(frame, context, spec)
    entity_id = (
        pl.col("entity_id").cast(pl.String, strict=False)
        if "entity_id" in schema
        else pl.lit(None, dtype=pl.String)
    )
    entity_type = (
        pl.col("entity_type").cast(pl.String, strict=False)
        if "entity_type" in schema
        else pl.lit(None, dtype=pl.String)
    )
    return frame.select(
        pl.lit(spec.model_id).alias("domain"),
        pl.col("metric_code").cast(pl.String, strict=True),
        pl.col("geography_code").cast(pl.String, strict=True),
        pl.col("geography_version_id").cast(pl.String, strict=True),
        _date(pl.col("period_start"), schema["period_start"]).alias("period_start"),
        _date(pl.col("period_end"), schema["period_end"]).alias("period_end"),
        pl.lit(spec.period_semantics).alias("period_semantics"),
        entity_id.alias("entity_id"),
        entity_type.alias("entity_type"),
        pl.col(spec.value_column).cast(pl.Float64, strict=True).alias("value"),
        pl.col("unit").cast(pl.String, strict=True),
        pl.col("estimate_status").cast(pl.String, strict=True),
        pl.col("quality_status").cast(pl.String, strict=True),
        pl.col("source_asset_id").cast(pl.String, strict=True),
        pl.col("source_revision_id").cast(pl.String, strict=True),
        pl.col("evidence_id").cast(pl.String, strict=True),
        pl.col("evidence_type").cast(pl.String, strict=True),
    )


class CuratedDomainModel(CuratedModel):
    """P15 model that validates one domain before emitting P06 ParsedBatch rows."""

    spec: CuratedDomainSpec

    def __init__(self, spec: CuratedDomainSpec, source_loader: SourceFrameLoader) -> None:
        self.spec = spec

        def transform(
            frames: Mapping[str, pl.LazyFrame], context: CuratedBuildContext
        ) -> pl.LazyFrame:
            return _transform_domain(frames, context, spec)

        contract = curated_domain_contract(spec.model_id, spec.source_table)
        super().__init__(
            model_id=spec.model_id,
            version="1.0.0",
            output_contract=contract,
            source_loader=source_loader,
            transform=transform,
        )


def curated_domain_registry(source_loader: SourceFrameLoader) -> CuratedModelRegistry:
    """Create the deterministic curated-domain registry with an injected P06 loader."""

    return CuratedModelRegistry(
        [CuratedDomainModel(spec, source_loader) for spec in CURATED_DOMAIN_SPECS]
    )


__all__ = [
    "CURATED_DOMAIN_SPECS",
    "CURATED_DOMAIN_TABLE_CONTRACTS",
    "CuratedDomainModel",
    "CuratedDomainSpec",
    "curated_domain_registry",
]
