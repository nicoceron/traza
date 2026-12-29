"""Additive, closed retained and serving contracts for reviewed aggregate decision reads.

These are serving contracts, not modifications to the frozen P01/R1 schema.
Rows discriminate on their source recipe. Unknown fields, non-finite values,
wrong periods, and receipt/row mismatches fail before reaching the browser.
"""

from __future__ import annotations

from collections import Counter
from datetime import datetime
from typing import Annotated, Literal, Self
from zoneinfo import ZoneInfo

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, model_validator

from cpdi_contracts import GeographyUnit, HashRef, MetricResult

_BOGOTA = ZoneInfo("America/Bogota")


def _current_bogota_year() -> int:
    return max(2025, datetime.now(_BOGOTA).year)


def _not_future_year(value: int) -> int:
    if value > _current_bogota_year():
        raise ValueError("DECISION_YEAR_FUTURE")
    return value


RecipeId = Literal[
    "crop-supply",
    "tourism-register",
    "public-contracts",
    "procurement-methods",
    "procurement-sectors",
]
Count = Annotated[int, Field(ge=0, le=2**53 - 1)]
Amount = Annotated[float, Field(ge=0, allow_inf_nan=False)]
Label = Annotated[str, Field(max_length=300)]
Digest = Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]
Year = Annotated[int, Field(ge=2021), AfterValidator(_not_future_year)]


class ClosedModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)


class DecisionDepartment(ClosedModel):
    code: Annotated[str, Field(pattern=r"^[0-9]{2}$")]
    name: Label


class DecisionRecipe(ClosedModel):
    recipe_id: RecipeId
    title: Label
    dataset_id: Annotated[str, Field(pattern=r"^[a-z0-9]{4}-[a-z0-9]{4}$")]
    source_url: str
    version: Literal["decision-reads/4"]
    dimensions: list[Label]
    numbers: list[Label]
    units: dict[str, Label]
    limitations: list[str]
    status: Literal["bounded_live_read"]
    years: list[Year]

    @model_validator(mode="after")
    def official_source(self) -> Self:
        expected = {
            "crop-supply": ("uejq-wxrr", ["crop_code", "crop", "physical_state", "cycle"]),
            "tourism-register": ("thwd-ivmp", ["category", "registration_status"]),
            "public-contracts": ("jbjy-vk9h", ["category"]),
            "procurement-methods": ("jbjy-vk9h", ["procurement_method"]),
            "procurement-sectors": ("jbjy-vk9h", ["buyer_sector"]),
        }[self.recipe_id]
        if (self.dataset_id, self.dimensions) != expected:
            raise ValueError("DECISION_RECIPE_SCHEMA_MISMATCH")
        numbers = (
            ["records", "production_tonnes", "harvested_hectares"]
            if self.recipe_id == "crop-supply"
            else ["records", "registrations"]
            if self.recipe_id == "tourism-register"
            else ["records", "contracts", "value_cop"]
        )
        if self.numbers != numbers:
            raise ValueError("DECISION_RECIPE_SCHEMA_MISMATCH")
        units = (
            {
                "records": "filas fuente",
                "production_tonnes": "toneladas",
                "harvested_hectares": "hectáreas",
                "yield_t_ha": "toneladas/hectárea",
            }
            if self.recipe_id == "crop-supply"
            else {"records": "filas fuente", "registrations": "RNT distintos dentro del grupo"}
            if self.recipe_id == "tourism-register"
            else {
                "records": "filas fuente",
                "contracts": "contratos distintos dentro del grupo",
                "value_cop": "COP nominales; solo si no hay IDs duplicados",
            }
        )
        max_year = _current_bogota_year()
        if (
            self.units != units
            or not self.years
            or self.years[0] != 2022
            or self.years[-1] < 2025
            or self.years[-1] > max_year
            or self.years != list(range(2022, self.years[-1] + 1))
        ):
            raise ValueError("DECISION_RECIPE_SCHEMA_MISMATCH")
        if self.source_url != f"https://www.datos.gov.co/d/{self.dataset_id}":
            raise ValueError("DECISION_SOURCE_URL_INVALID")
        return self


class DecisionRetention(ClosedModel):
    cache_seconds: Literal[21600]
    scratch_seconds: Literal[0]
    evidence: Literal["immutable_aggregate_responses_and_results"]


class DecisionCatalog(ClosedModel):
    version: Literal["decision-reads/4"]
    recipes: list[DecisionRecipe]
    departments: list[DecisionDepartment]
    retention: DecisionRetention
    not_implemented: list[str]


class AggregateRow(ClosedModel):
    year: Year
    records: Count
    warnings: list[str]


class CropRow(AggregateRow):
    kind: Literal["crop-supply"]
    crop_code: Label | None
    crop: Label | None
    physical_state: Label | None
    cycle: Label | None
    production_tonnes: Amount | None
    harvested_hectares: Amount | None
    production_count: Count
    area_count: Count
    yield_t_ha: Amount | None


class TourismRow(AggregateRow):
    kind: Literal["tourism-register"]
    category: Label | None
    registration_status: Label | None
    registrations: Count


class ProcurementRow(AggregateRow):
    contracts: Count
    value_cop: Amount | None
    value_count: Count


class ContractRow(ProcurementRow):
    kind: Literal["public-contracts"]
    category: Label | None


class MethodRow(ProcurementRow):
    kind: Literal["procurement-methods"]
    procurement_method: Label | None


class SectorRow(ProcurementRow):
    kind: Literal["procurement-sectors"]
    buyer_sector: Label | None


DecisionRow = Annotated[
    CropRow | TourismRow | ContractRow | MethodRow | SectorRow, Field(discriminator="kind")
]


class DecisionComparison(ClosedModel):
    metric: Literal["production_tonnes", "contracts"]
    previous_year: Year
    year: Year
    previous: Amount | None
    current: Amount | None
    change_percent: Annotated[float, Field(allow_inf_nan=False)] | None
    comparison_status: Literal["comparable", "missing_or_zero_baseline", "methodology_break"]
    crop_code: Label | None = None
    crop: Label | None = None
    physical_state: Label | None = None
    cycle: Label | None = None
    category: Label | None = None
    procurement_method: Label | None = None
    buyer_sector: Label | None = None


class DecisionEvidence(ClosedModel):
    dataset_id: str
    source_url: str
    query: list[Annotated[list[str], Field(min_length=2, max_length=2)]]
    year: Year
    group_count: Annotated[int, Field(ge=0, le=1000)]
    retrieved_at: str
    body_sha256: Digest
    size_bytes: Annotated[int, Field(ge=0, le=2 * 1024 * 1024)]
    revision_id: str
    manifest_sha256: Digest


class DecisionContextMetric(MetricResult):
    source_result_hash: HashRef
    source_query_execution_id: str


class DecisionContext(ClosedModel):
    status: Literal["aligned_context", "partial_context", "no_matching_periods", "unavailable"]
    join_basis: Literal["explicit_department_code_and_reference_year"] | None = None
    geography: GeographyUnit | None = None
    metrics: list[DecisionContextMetric] = Field(default_factory=list, max_length=3)
    missing_metrics: list[str] = Field(default_factory=list)
    missing_periods: dict[str, list[Year]] = Field(default_factory=dict)
    source_revision_ids: list[str] = Field(default_factory=list)
    caveats: list[str] = Field(default_factory=list)
    safe_code: str | None = None


class DecisionRecord(ClosedModel):
    schema_version: Literal["decision-reads/4"]
    run_id: Annotated[str, Field(pattern=r"^decision-[a-f0-9]{32}$")]
    recipe: DecisionRecipe
    department: DecisionDepartment
    year: Annotated[int, Field(ge=2022), AfterValidator(_not_future_year)]
    rows: list[DecisionRow] = Field(max_length=2000)
    comparisons: list[DecisionComparison] = Field(max_length=1000)
    evidence: list[DecisionEvidence] = Field(min_length=2, max_length=2)
    coverage: Literal["bounded_source_aggregate_not_universal"]
    empty_periods: list[Year]
    scratch_removed: Literal[True]
    created_at: str

    @model_validator(mode="after")
    def reconcile_receipts(self) -> Self:
        periods = {self.year - 1, self.year}
        counts = Counter(row.year for row in self.rows)
        grains = {
            (row.year, *(getattr(row, dimension) for dimension in self.recipe.dimensions))
            for row in self.rows
            if row.kind == self.recipe.recipe_id
        }
        if len(grains) != len(self.rows):
            raise ValueError("DECISION_ROW_GRAIN_MISMATCH")
        if any(row.kind != self.recipe.recipe_id or row.year not in periods for row in self.rows):
            raise ValueError("DECISION_ROWS_SCOPE_MISMATCH")
        if {receipt.year for receipt in self.evidence} != periods:
            raise ValueError("DECISION_EVIDENCE_PERIOD_MISMATCH")
        for receipt in self.evidence:
            if (
                receipt.dataset_id != self.recipe.dataset_id
                or receipt.source_url != self.recipe.source_url
                or receipt.group_count != counts[receipt.year]
            ):
                raise ValueError("DECISION_EVIDENCE_SCOPE_MISMATCH")
        if sorted(self.empty_periods) != sorted(periods - counts.keys()):
            raise ValueError("DECISION_EMPTY_PERIODS_MISMATCH")
        for row in self.rows:
            if isinstance(row, ProcurementRow):
                if max(row.contracts, row.value_count) > row.records:
                    raise ValueError("DECISION_COUNT_MISMATCH")
                if row.value_cop is not None and (
                    row.contracts != row.records or row.value_count != row.records
                ):
                    raise ValueError("DECISION_INCOMPLETE_VALUE_NOT_WITHHELD")
            if isinstance(row, TourismRow) and row.registrations > row.records:
                raise ValueError("DECISION_COUNT_MISMATCH")
            if isinstance(row, CropRow):
                if max(row.production_count, row.area_count) > row.records:
                    raise ValueError("DECISION_COUNT_MISMATCH")
                if (row.production_count != row.records and row.production_tonnes is not None) or (
                    row.area_count != row.records and row.harvested_hectares is not None
                ):
                    raise ValueError("DECISION_INCOMPLETE_VALUE_NOT_WITHHELD")
        if self.recipe.recipe_id == "tourism-register" and self.comparisons:
            raise ValueError("DECISION_COHORT_COMPARISON_FORBIDDEN")
        if any(r.year != self.year or r.previous_year != self.year - 1 for r in self.comparisons):
            raise ValueError("DECISION_COMPARISON_PERIOD_MISMATCH")
        return self


class DecisionResult(DecisionRecord):
    """The retained source record plus current delivery/context annotations."""

    served_at: str
    cache_status: Literal["fetched", "reused", "stale"]
    upstream_error: str | None
    territory_context: DecisionContext | None = None
    retained_result_sha256: Digest | None = None

    @model_validator(mode="after")
    def reconcile_context(self) -> Self:
        periods = {self.year - 1, self.year}
        context = self.territory_context
        if context and context.status in {"aligned_context", "partial_context"}:
            geo = context.geography
            if (
                not geo
                or geo.code != self.department.code
                or geo.scheme != "DIVIPOLA"
                or geo.level != "department"
                or not geo.geography_version_id
            ):
                raise ValueError("DECISION_CONTEXT_SCOPE_MISMATCH")
            if any(
                str(row.get("period")) not in {str(p) for p in periods}
                for metric in context.metrics
                for row in metric.rows
            ):
                raise ValueError("DECISION_CONTEXT_PERIOD_MISMATCH")
        return self
