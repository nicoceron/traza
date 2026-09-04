"""Profile-driven source-to-silver normalization for P12 official sources.

This module accepts already parsed source records.  It never reads raw bytes,
contacts a source, or persists a result.  Source differences live in the
immutable profile registry; the normalizer itself has no source-ID branches.
"""

from __future__ import annotations

import math
import re
import unicodedata
from calendar import monthrange
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from types import MappingProxyType
from typing import Any, Literal

import pyarrow as pa

from cpdi_contracts import (
    BatchLineage,
    ContractViolation,
    GeographyResolutionRequest,
    ParsedBatch,
    ReadContext,
    TableContract,
)

SilverInput = Sequence[Mapping[str, object]] | Mapping[str, object]
EvidenceType = Literal["source_revision", "source_manifest", "query_execution"]
SilverNormalizerKey = tuple[str, str]

_NORMALIZATION_VERSION = "p12.silver.v1"
_MAX_RECORDS = 100_000
_MAX_BATCH_ROWS = 50_000
_SAFE_FIELD = re.compile(r"^[A-Za-z0-9_.:-]{1,256}$")
_METRIC_CODE = re.compile(r"^[A-Za-z0-9_.:-]{1,128}$")
_NUMBER = re.compile(r"^-?(?:0|[1-9][0-9]*)(?:\.[0-9]+)?$")
_DATE_SHAPES = ("%Y-%m-%d", "%Y%m%d")
_ROW_KEYS = ("data", "rows", "records", "results", "values", "items")
_ALLOWED_EVIDENCE_TYPES = frozenset({"source_revision", "source_manifest", "query_execution"})
_ALLOWED_QUALITY = frozenset({"pass", "warning", "pending_review"})
_ALLOWED_ESTIMATE = frozenset({"available", "final", "provisional", "suppressed"})
_AMBIGUOUS = frozenset({"ambiguous", "multiple", "review_required"})
_PII_FIELD_PARTS = frozenset(
    {
        "email",
        "correo",
        "phone",
        "telefono",
        "mobile",
        "celular",
        "fax",
        "address",
        "direccion",
        "cedula",
        "birth",
        "nacimiento",
        "representante",
        "personal_document",
        "documento_personal",
        "bank_account",
        "numero_cuenta",
        "tarjeta",
        "contact",
    }
)


def _fail(
    code: str, message: str, *, field: str | None = None, details: dict[str, Any] | None = None
) -> None:
    """Raise a safe contract error without copying source values."""
    raise ContractViolation(message, code=code, field=field, details=details or {})


def _field_key(value: object) -> str:
    normalized = unicodedata.normalize("NFKD", str(value)).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", "_", normalized.casefold()).strip("_")


def _is_pii_field(value: object) -> bool:
    parts = set(_field_key(value).split("_"))
    return bool(parts & _PII_FIELD_PARTS)


def _safe_name(value: object, *, field: str) -> str:
    if not isinstance(value, str) or not value.strip() or not _SAFE_FIELD.fullmatch(value.strip()):
        _fail("SILVER_FIELD_INVALID", "A required normalized field is invalid.", field=field)
    return value.strip()


def _safe_file_key(value: object) -> str:
    if not isinstance(value, str) or not value.strip():
        _fail(
            "SILVER_FIELD_INVALID",
            "A required source file key is invalid.",
            field="source_file_key",
        )
    key = value.strip()
    if (
        key.startswith("/")
        or "\\" in key
        or any(part == ".." for part in key.split("/"))
        or any(ord(char) < 32 for char in key)
    ):
        _fail(
            "SILVER_FIELD_INVALID",
            "A required source file key is invalid.",
            field="source_file_key",
        )
    return key


def _lookup(
    record: Mapping[str, object], aliases: tuple[str, ...], *, field: str, required: bool = True
) -> object | None:
    values: list[tuple[str, object]] = []
    normalized: dict[str, list[tuple[str, object]]] = {}
    for key, value in record.items():
        normalized.setdefault(_field_key(key), []).append((str(key), value))
    seen_columns: set[str] = set()
    for alias in aliases:
        for found in normalized.get(_field_key(alias), []):
            if found[0] not in seen_columns and found[1] is not None and found[1] != "":
                values.append(found)
                seen_columns.add(found[0])
        if "." in alias:
            current: object = record
            for segment in alias.split("."):
                if not isinstance(current, Mapping):
                    current = None
                    break
                matches = [
                    value
                    for key, value in current.items()
                    if _field_key(key) == _field_key(segment)
                ]
                if len(matches) != 1:
                    current = None
                    break
                current = matches[0]
            if current is not None and current != "":
                values.append((alias, current))
                seen_columns.add(alias)
    if len(values) > 1:
        _fail(
            "SILVER_AMBIGUOUS_COLUMN",
            "Multiple source columns match one normalized field.",
            field=field,
            details={"candidate_count": len(values)},
        )
    if not values:
        if required:
            _fail(
                "SILVER_REQUIRED_FIELD_MISSING", "A required source field is missing.", field=field
            )
        return None
    return values[0][1]


def _text(
    record: Mapping[str, object], aliases: tuple[str, ...], *, field: str, required: bool = True
) -> str | None:
    value = _lookup(record, aliases, field=field, required=required)
    if value is None:
        return None
    if not isinstance(value, str) or not value.strip():
        _fail("SILVER_TEXT_INVALID", "A normalized text field must be non-empty text.", field=field)
    return value.strip()


def _number(record: Mapping[str, object], aliases: tuple[str, ...], *, field: str) -> float | None:
    value = _lookup(record, aliases, field=field, required=False)
    if value is None:
        return None
    if isinstance(value, bool):
        _fail("SILVER_NUMBER_INVALID", "Boolean values are not numeric observations.", field=field)
    if isinstance(value, (int, float, Decimal)):
        number = float(value)
    elif isinstance(value, str) and _NUMBER.fullmatch(value.strip()):
        try:
            number = float(Decimal(value.strip()))
        except InvalidOperation:
            _fail("SILVER_NUMBER_INVALID", "A source value is not a finite number.", field=field)
    else:
        _fail("SILVER_NUMBER_INVALID", "A source value is not a finite number.", field=field)
    if not math.isfinite(number):
        _fail("SILVER_NUMBER_INVALID", "A source value is not a finite number.", field=field)
    return number


def _date_value(value: object, *, field: str) -> date:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if isinstance(value, str):
        for shape in _DATE_SHAPES:
            try:
                return datetime.strptime(value.strip(), shape).date()
            except ValueError:
                continue
    _fail(
        "SILVER_DATE_INVALID",
        "A source period is not a supported ISO or YYYYMMDD date.",
        field=field,
    )


def _period(record: Mapping[str, object], profile: SilverNormalizationProfile) -> tuple[date, date]:
    start = _lookup(record, profile.period_start_aliases, field="period_start", required=False)
    end = _lookup(record, profile.period_end_aliases, field="period_end", required=False)
    if (start is None) != (end is None):
        _fail("SILVER_PERIOD_INCOMPLETE", "Both period bounds are required when either is present.")
    if start is not None and end is not None:
        period_start = _date_value(start, field="period_start")
        period_end = _date_value(end, field="period_end")
    else:
        period = _lookup(record, profile.period_aliases, field="period", required=False)
        year = _lookup(record, profile.year_aliases, field="year", required=False)
        if period is not None and year is not None:
            _fail("SILVER_AMBIGUOUS_PERIOD", "Multiple source period representations are present.")
        if period is not None:
            if not isinstance(period, str) or not re.fullmatch(
                r"[0-9]{4}(?:-[0-9]{2})?(?:-[0-9]{2})?", period.strip()
            ):
                _fail(
                    "SILVER_PERIOD_INVALID",
                    "A source period is outside the supported bounded shape.",
                )
            raw_period = period.strip()
            if len(raw_period) == 4:
                year = int(raw_period)
                period_start, period_end = date(year, 1, 1), date(year, 12, 31)
            elif len(raw_period) == 7:
                year, month = (int(item) for item in raw_period.split("-"))
                period_start = date(year, month, 1)
                period_end = date(year, month, monthrange(year, month)[1])
            else:
                period_start = period_end = _date_value(raw_period, field="period")
        elif year is not None:
            if isinstance(year, bool) or not isinstance(year, (int, str)):
                _fail("SILVER_YEAR_INVALID", "A source year is invalid.", field="year")
            try:
                parsed_year = int(str(year))
                period_start, period_end = date(parsed_year, 1, 1), date(parsed_year, 12, 31)
            except (TypeError, ValueError):
                _fail("SILVER_YEAR_INVALID", "A source year is invalid.", field="year")
        else:
            _fail("SILVER_PERIOD_MISSING", "A source period is required.")
    if period_start > period_end:
        _fail("SILVER_PERIOD_ORDER_INVALID", "A source period ends before it starts.")
    return period_start, period_end


@dataclass(frozen=True, slots=True)
class SilverNormalizationContext:
    """Evidence and execution context required for every emitted silver row."""

    source_system_id: str
    source_asset_id: str
    source_revision_id: str
    evidence_id: str
    evidence_type: EvidenceType
    source_file_key: str
    pipeline_run_id: str
    access_class: str = "PUBLIC"
    access_mode: str = "automatic_public"
    response_status: int | None = None
    access_status: str | None = None
    fallback_source_system_id: str | None = None
    fallback_validated: bool = False
    fallback_source_asset_id: str | None = None
    fallback_source_revision_id: str | None = None
    fallback_evidence_id: str | None = None
    fallback_evidence_type: EvidenceType | None = None
    fallback_source_file_key: str | None = None
    fallback_pipeline_run_id: str | None = None
    geography_resolver: Any | None = None
    geography_version_id: str | None = None
    geography_scheme: str | None = None
    geography_reference_date: date | None = None
    quality_result: Any | None = None
    fallback_quality_result: Any | None = None

    def __post_init__(self) -> None:
        for name in (
            "source_system_id",
            "source_asset_id",
            "source_revision_id",
            "evidence_id",
            "pipeline_run_id",
        ):
            _safe_name(getattr(self, name), field=name)
        _safe_file_key(self.source_file_key)
        for name in (
            "fallback_source_system_id",
            "fallback_source_asset_id",
            "fallback_source_revision_id",
            "fallback_evidence_id",
            "fallback_pipeline_run_id",
        ):
            value = getattr(self, name)
            if value is not None:
                _safe_name(value, field=name)
        if self.fallback_source_file_key is not None:
            _safe_file_key(self.fallback_source_file_key)
        if (
            self.fallback_evidence_type is not None
            and self.fallback_evidence_type not in _ALLOWED_EVIDENCE_TYPES
        ):
            _fail(
                "SILVER_EVIDENCE_TYPE_INVALID",
                "Fallback evidence type is not supported.",
                field="fallback_evidence_type",
            )
        if self.geography_version_id is not None:
            _safe_name(self.geography_version_id, field="geography_version_id")
        if self.evidence_type not in _ALLOWED_EVIDENCE_TYPES:
            _fail(
                "SILVER_EVIDENCE_TYPE_INVALID",
                "Evidence type is not supported.",
                field="evidence_type",
            )
        if self.access_mode == "lookup_receipt_only":
            _fail(
                "SILVER_LOOKUP_ONLY_INPUT", "Lookup-only source input cannot become a silver batch."
            )
        if self.response_status is not None and not 100 <= self.response_status <= 599:
            _fail(
                "SILVER_RESPONSE_STATUS_INVALID",
                "Source response status is invalid.",
                field="response_status",
            )


@dataclass(frozen=True, slots=True)
class SilverNormalizationProfile:
    """Declarative source mapping and safety policy for one silver domain."""

    source_system_id: str
    table_name: str
    contract: TableContract
    value_column: str
    value_aliases: tuple[str, ...]
    metric_aliases: tuple[str, ...]
    default_metric_code: str
    geography_code_aliases: tuple[str, ...]
    geography_name_aliases: tuple[str, ...]
    unit_aliases: tuple[str, ...]
    allowed_units: tuple[str, ...]
    period_start_aliases: tuple[str, ...]
    period_end_aliases: tuple[str, ...]
    period_aliases: tuple[str, ...]
    year_aliases: tuple[str, ...]
    entity_id_aliases: tuple[str, ...] = ("entity_id",)
    entity_type_aliases: tuple[str, ...] = ("entity_type",)
    fallback_source_system_ids: tuple[str, ...] = ()
    descriptor_id: str | None = None
    source_contract_id: str | None = None
    normalizer_kind: Literal["aggregate", "analyst_match_candidate"] = "aggregate"
    default_unit: str | None = None
    agency_aliases: tuple[str, ...] = ("agency_id", "agencyID")
    flow_aliases: tuple[str, ...] = ("flow_id", "flow", "series_code")
    dataset_version_aliases: tuple[str, ...] = ("version", "dataset_version")

    def __post_init__(self) -> None:
        if (
            self.source_system_id not in self.fallback_source_system_ids
            and not self.source_system_id
        ):
            raise ValueError("silver profile source identity is required")
        if self.value_column not in {column.name for column in self.contract.columns}:
            raise ValueError("silver profile value column must be declared by its contract")
        if self.descriptor_id is not None:
            _safe_name(self.descriptor_id, field="descriptor_id")
        if self.source_contract_id is not None:
            _safe_name(self.source_contract_id, field="source_contract_id")
        if self.default_unit is not None and self.default_unit not in self.allowed_units:
            raise ValueError("silver profile default unit must be allowed by its contract")

    @property
    def descriptor_identity(self) -> str:
        """Stable descriptor identity used by the orchestration registry."""
        return self.descriptor_id or self.source_system_id

    @property
    def source_contract_identity(self) -> str:
        """Stable parsed-source contract identity used by the registry."""
        return self.source_contract_id or self.contract.contract_id

    @property
    def registry_key(self) -> SilverNormalizerKey:
        return (self.descriptor_identity, self.source_contract_identity)


def _column(name: str, logical_type: str, description: str, *, nullable: bool = False) -> Any:
    from cpdi_contracts import ColumnContract

    return ColumnContract(
        name=name,
        logical_type=logical_type,
        nullable=nullable,
        description=description,
    )


_COMMON_COLUMNS = [
    _column(
        "source_system_id", "string", "Effective source system for the normalized observation."
    ),
    _column("domain", "string", "Stable P15 analytical domain."),
    _column("metric_code", "string", "Stable source indicator code."),
    _column("geography_code", "string", "Source geography code; never name-only."),
    _column(
        "geography_name",
        "string",
        "Source geography label, not used for resolution.",
        nullable=True,
    ),
    _column("geography_version_id", "string", "Pinned geography reference version."),
    _column("period_start", "date", "Inclusive observation period start."),
    _column("period_end", "date", "Inclusive observation period end."),
    _column("period_semantics", "string", "Normalized period semantics."),
    _column("entity_id", "string", "Optional non-person entity identifier.", nullable=True),
    _column("entity_type", "string", "Entity type when present.", nullable=True),
    _column("unit", "string", "Explicit source or declared canonical unit."),
    _column("estimate_status", "string", "Available, final, provisional, or suppressed."),
    _column("quality_status", "string", "Structural P12 quality status."),
    _column("record_status", "string", "Accepted record status."),
    _column("source_asset_id", "string", "P01 source asset identifier."),
    _column("source_revision_id", "string", "P01 immutable source revision identifier."),
    _column("evidence_id", "string", "Evidence reference identifier."),
    _column("evidence_type", "string", "Evidence reference type."),
    _column("source_agency_id", "string", "Literal source agency identifier.", nullable=True),
    _column("source_flow_id", "string", "Literal source flow or series identifier.", nullable=True),
    _column(
        "source_dataset_version",
        "string",
        "Literal source dataset version.",
        nullable=True,
    ),
    _column(
        "geography_resolution_status", "string", "P14 resolution state; unresolved is explicit."
    ),
    _column("geography_resolution_method", "string", "Resolution method or unvalidated state."),
    _column("entity_resolution_status", "string", "P15 entity resolution state."),
    _column("entity_resolution_method", "string", "Entity resolution method or not applicable."),
    _column(
        "quality_anomaly_ids", "list<string>", "Stable quality anomaly references.", nullable=False
    ),
    _column("source_row_number", "integer", "1-based source row ordinal."),
    _column("normalization_version", "string", "P12 mapping version."),
]


def _silver_contract(
    domain: str, value_column: str, description: str, source_system_id: str
) -> TableContract:
    return TableContract(
        contract_id=f"cpdi.silver.{domain}.v1",
        contract_version="1.0",
        zone="silver",
        table_name=f"silver.{domain}",
        owner_package_id="P12",
        columns=[*_COMMON_COLUMNS, _column(value_column, "float", description, nullable=True)],
        key_columns=["source_asset_id", "source_revision_id", "source_row_number"],
        partition_columns=["geography_code", "period_start"],
        write_mode="replace_snapshot",
        source_dependencies=[source_system_id],
        quality_rule_ids=[
            "silver.provenance.complete",
            "silver.quality.status",
            "silver.geography.resolution",
            "silver.no_personal_columns",
        ],
    )


def _analyst_match_contract(source_system_id: str) -> TableContract:
    return TableContract(
        contract_id="cpdi.silver.ofac_match_candidates.v1",
        contract_version="1.0",
        zone="silver",
        table_name="silver.ofac_match_candidates",
        owner_package_id="P12",
        columns=[
            _column("source_system_id", "string", "Effective public source system."),
            _column("candidate_id", "string", "OFAC source entry number."),
            _column("candidate_name", "string", "Literal public designated name."),
            _column("candidate_type", "string", "Source-designated candidate type."),
            _column("programs", "list<string>", "Source sanctions program literals."),
            _column("match_status", "string", "Always candidate_only; no adverse conclusion."),
            _column("quality_status", "string", "P13 quality status."),
            _column("record_status", "string", "Analyst review record status."),
            _column("source_asset_id", "string", "P01 source asset identifier."),
            _column("source_revision_id", "string", "P01 immutable source revision identifier."),
            _column("evidence_id", "string", "Evidence reference identifier."),
            _column("evidence_type", "string", "Evidence reference type."),
            _column("entity_resolution_status", "string", "No automatic entity merge."),
            _column("entity_resolution_method", "string", "Explicitly not resolved."),
            _column("source_row_number", "integer", "1-based source row ordinal."),
            _column("normalization_version", "string", "P12 mapping version."),
        ],
        key_columns=["source_asset_id", "source_revision_id", "candidate_id"],
        partition_columns=["candidate_type"],
        write_mode="replace_snapshot",
        source_dependencies=[source_system_id],
        quality_rule_ids=["silver.provenance.complete", "silver.ofac.candidate_only"],
    )


def _profile(
    source_system_id: str,
    domain: str,
    value_column: str,
    value_description: str,
    *,
    value_aliases: tuple[str, ...],
    metric_aliases: tuple[str, ...] = ("metric_code", "indicator_code", "series_code"),
    default_metric_code: str,
    geography_code_aliases: tuple[str, ...],
    geography_name_aliases: tuple[str, ...] = (
        "geography_name",
        "department_name",
        "municipality_name",
        "departamento",
        "municipio",
    ),
    unit_aliases: tuple[str, ...] = ("unit",),
    allowed_units: tuple[str, ...],
    period_start_aliases: tuple[str, ...] = ("period_start", "start_date"),
    period_end_aliases: tuple[str, ...] = ("period_end", "end_date"),
    period_aliases: tuple[str, ...] = ("period", "date", "fecha", "TIME_PERIOD"),
    year_aliases: tuple[str, ...] = ("year", "anio", "año"),
    fallback_source_system_ids: tuple[str, ...] = (),
    descriptor_id: str | None = None,
    source_contract_id: str | None = None,
    default_unit: str | None = None,
) -> SilverNormalizationProfile:
    return SilverNormalizationProfile(
        source_system_id=source_system_id,
        table_name=f"silver.{domain}",
        contract=_silver_contract(domain, value_column, value_description, source_system_id),
        value_column=value_column,
        value_aliases=value_aliases,
        metric_aliases=metric_aliases,
        default_metric_code=default_metric_code,
        geography_code_aliases=geography_code_aliases,
        geography_name_aliases=geography_name_aliases,
        unit_aliases=unit_aliases,
        allowed_units=allowed_units,
        period_start_aliases=period_start_aliases,
        period_end_aliases=period_end_aliases,
        period_aliases=period_aliases,
        year_aliases=year_aliases,
        fallback_source_system_ids=fallback_source_system_ids,
        descriptor_id=descriptor_id or source_system_id,
        source_contract_id=source_contract_id or f"cpdi.web.official.{source_system_id}.v1",
        default_unit=default_unit,
    )


def _analyst_profile(source_system_id: str) -> SilverNormalizationProfile:
    return SilverNormalizationProfile(
        source_system_id=source_system_id,
        table_name="silver.ofac_match_candidates",
        contract=_analyst_match_contract(source_system_id),
        value_column="candidate_name",
        value_aliases=("candidate_name", "sdn_name"),
        metric_aliases=(),
        default_metric_code="ofac_sdn_candidate",
        geography_code_aliases=(),
        geography_name_aliases=(),
        unit_aliases=(),
        allowed_units=(),
        period_start_aliases=(),
        period_end_aliases=(),
        period_aliases=(),
        year_aliases=(),
        fallback_source_system_ids=(),
        descriptor_id=source_system_id,
        source_contract_id=f"cpdi.web.official.{source_system_id}.v1",
        normalizer_kind="analyst_match_candidate",
    )


SILVER_NORMALIZATION_PROFILES: tuple[SilverNormalizationProfile, ...] = (
    _profile(
        "dane-sipsa-rest",
        "sipsa_price_availability_trends",
        "indicator_value",
        "Normalized SIPSA price or availability observation.",
        value_aliases=(
            "indicator_value",
            "precio",
            "price",
            "abastecimiento",
            "supply",
            "obs_value",
        ),
        default_metric_code="sipsa_indicator",
        geography_code_aliases=(
            "geography_code",
            "codmun",
            "municipality_code",
            "codigo_municipio",
        ),
        allowed_units=("COP_per_kg", "tons", "index_points"),
    ),
    _profile(
        "dane-cenu-public-rest",
        "cenu_business_density",
        "business_density",
        "Normalized CENU establishment count or density.",
        value_aliases=("business_density", "business_count", "economic_unit_count", "value"),
        default_metric_code="cenu_business_count",
        geography_code_aliases=(
            "geography_code",
            "municipality_code",
            "codigo_municipio",
            "cod_municipio",
        ),
        allowed_units=("businesses_per_1000", "business_count", "percent"),
    ),
    _profile(
        "dane-departmental-gdp",
        "departmental_gdp_activity",
        "gdp_value",
        "Normalized departmental GDP observation.",
        value_aliases=("gdp_value", "valor_pib", "value"),
        default_metric_code="departmental_gdp",
        geography_code_aliases=(
            "geography_code",
            "department_code",
            "codigo_departamento",
            "municipality_code",
        ),
        allowed_units=("COP_millions", "percent", "index_points"),
    ),
    _profile(
        "dane-departmental-poverty",
        "departmental_poverty",
        "indicator_value",
        "Normalized DANE departmental poverty or inequality observation.",
        value_aliases=(
            "indicator_value",
            "monetary_poverty_percent",
            "extreme_poverty_percent",
            "gini",
            "per_capita_income_cop",
            "value",
        ),
        metric_aliases=("metric_code", "indicator_code", "measure"),
        default_metric_code="departmental_poverty",
        geography_code_aliases=(
            "geography_code",
            "department_code",
            "codigo_departamento",
        ),
        geography_name_aliases=("geography_name", "department_name", "departamento"),
        allowed_units=("percent", "ratio", "COP", "persons"),
    ),
    _profile(
        "dane-ipc",
        "consumer_price_index",
        "indicator_value",
        "Normalized DANE consumer-price index observation.",
        value_aliases=(
            "indicator_value",
            "monthly_variation_percent",
            "year_to_date_variation_percent",
            "annual_variation_percent",
            "annual_contribution_points",
            "index_value",
            "value",
        ),
        metric_aliases=("metric_code", "indicator_code", "division_code", "measure"),
        default_metric_code="ipc_variation",
        geography_code_aliases=(
            "geography_code",
            "municipality_code",
            "city_code",
        ),
        geography_name_aliases=("geography_name", "city_name", "ciudad"),
        allowed_units=("percent", "percentage_points", "index_points"),
    ),
    _profile(
        "banrep-sdmx",
        "banrep_macro_series",
        "indicator_value",
        "Normalized Banco de la República macro observation.",
        value_aliases=("indicator_value", "OBS_VALUE", "obs_value", "value"),
        metric_aliases=("metric_code", "series_code", "flow_id", "id"),
        default_metric_code="banrep_macro_series",
        geography_code_aliases=("geography_code", "country_code", "COUNTRY", "country"),
        unit_aliases=("unit", "CURRENCY", "currency"),
        allowed_units=("percent", "COP_per_USD", "index_points", "basis_points"),
    ),
    _profile(
        "dian-trade-attachments",
        "dian_trade",
        "trade_value",
        "Normalized DIAN import/export aggregate.",
        value_aliases=("trade_value", "valor", "value", "export_value", "import_value"),
        default_metric_code="dian_trade",
        geography_code_aliases=(
            "geography_code",
            "partner_country_code",
            "country_code",
            "origin_country_code",
            "destination_country_code",
        ),
        allowed_units=("COP", "USD", "tons", "percent"),
        fallback_source_system_ids=("socrata-www-datos-gov-co",),
    ),
    _profile(
        "dane-siep-sdmx",
        "siep_statistical_indicators",
        "indicator_value",
        "Normalized SIEP SDMX observation with preserved dataflow identity.",
        value_aliases=("indicator_value", "OBS_VALUE", "obs_value", "value"),
        metric_aliases=("metric_code", "flow_id", "series_code", "id"),
        default_metric_code="siep_indicator",
        geography_code_aliases=("geography_code", "country_code", "COUNTRY", "country.iso3code"),
        geography_name_aliases=("geography_name", "country_name", "country.value"),
        unit_aliases=("unit", "UNIT_MEASURE", "unit_measure"),
        allowed_units=("percent", "persons", "COP", "tons", "index_points", "ratio", "rate"),
    ),
    _profile(
        "dane-population-projections",
        "population_projections",
        "population_value",
        "DANE population projection count.",
        value_aliases=("population_value", "population", "value"),
        default_metric_code="population_projection",
        geography_code_aliases=(
            "geography_code",
            "department_code",
            "municipality_code",
            "area_code",
        ),
        geography_name_aliases=("geography_name", "department_name", "municipality_name", "area"),
        allowed_units=("persons", "persons_thousands"),
        default_unit="persons",
    ),
    _profile(
        "dnp-terridata",
        "terridata_indicators",
        "indicator_value",
        "Normalized DNP TerriData territorial indicator.",
        value_aliases=("indicator_value", "value"),
        metric_aliases=("metric_code", "indicator_code"),
        default_metric_code="terridata_indicator",
        geography_code_aliases=("geography_code", "department_code", "municipality_code"),
        geography_name_aliases=("geography_name", "department_name", "municipality_name"),
        allowed_units=(
            "persons",
            "count",
            "percent",
            "rate",
            "ratio",
            "COP",
            "COP_millions",
            "index_points",
            "hectares",
            "km2",
            "tons",
        ),
    ),
    _analyst_profile("ofac-sanctions-list-service"),
    _profile(
        "world-bank-colombia-indicators",
        "world_bank_colombia_indicators",
        "indicator_value",
        "Normalized World Bank Colombia indicator observation.",
        value_aliases=("indicator_value", "value"),
        metric_aliases=("metric_code", "indicator_code", "indicator.id"),
        default_metric_code="world_bank_indicator",
        geography_code_aliases=("geography_code", "country_code", "countryiso3code"),
        geography_name_aliases=("geography_name", "country_name", "country.value"),
        unit_aliases=("unit", "unit_name"),
        allowed_units=("USD", "persons", "percent", "index_points", "ratio", "rate"),
    ),
)


SILVER_TABLE_CONTRACTS: tuple[TableContract, ...] = tuple(
    profile.contract for profile in SILVER_NORMALIZATION_PROFILES
)
_PROFILES = {profile.source_system_id: profile for profile in SILVER_NORMALIZATION_PROFILES}


def _payload_records(
    payload: SilverInput, *, field: str = "payload"
) -> tuple[Mapping[str, object], ...]:
    if isinstance(payload, Mapping):
        for key in _ROW_KEYS:
            candidate = payload.get(key)
            if isinstance(candidate, Sequence) and not isinstance(
                candidate, (str, bytes, bytearray)
            ):
                payload = candidate  # type: ignore[assignment]
                break
        else:
            _fail(
                "SILVER_UNSUPPORTED_SCHEMA", "Payload has no supported row collection.", field=field
            )
    if isinstance(payload, (str, bytes, bytearray)) or not isinstance(payload, Sequence):
        _fail("SILVER_UNSUPPORTED_SCHEMA", "Payload is not a bounded row sequence.", field=field)
    if len(payload) > _MAX_RECORDS:
        _fail(
            "SILVER_ROW_LIMIT", "Payload exceeds the bounded normalization row limit.", field=field
        )
    rows = tuple(payload)
    if any(not isinstance(row, Mapping) for row in rows):
        _fail("SILVER_UNSUPPORTED_SCHEMA", "Every source row must be an object.", field=field)
    if not rows:
        _fail(
            "SILVER_UNSUPPORTED_SCHEMA",
            "An empty source payload has no schema evidence.",
            field=field,
        )
    return rows  # type: ignore[return-value]


def _payload_status(payload: SilverInput) -> tuple[int | None, str | None]:
    if not isinstance(payload, Mapping):
        return None, None
    status = payload.get("status_code", payload.get("status"))
    status_code = status if isinstance(status, int) and not isinstance(status, bool) else None
    access_status = payload.get("access_status")
    return status_code, access_status.strip().casefold() if isinstance(access_status, str) else None


class SilverNormalizer:
    """Generic deterministic normalizer configured by one profile."""

    def __init__(self, profile: SilverNormalizationProfile) -> None:
        self.profile = profile

    def normalize(
        self,
        records: SilverInput,
        context: SilverNormalizationContext,
        *,
        fallback_records: SilverInput | None = None,
        batch_rows: int = _MAX_BATCH_ROWS,
    ) -> tuple[ParsedBatch, ...]:
        if not 1 <= batch_rows <= _MAX_BATCH_ROWS:
            raise ValueError("batch_rows must be between 1 and 50000")
        if context.source_system_id not in {
            self.profile.source_system_id,
            *self.profile.fallback_source_system_ids,
        }:
            _fail(
                "SILVER_SOURCE_MISMATCH",
                "Evidence source does not match the normalization profile.",
            )
        if context.access_mode == "lookup_receipt_only":
            _fail(
                "SILVER_LOOKUP_ONLY_INPUT", "Lookup-only source input cannot become a silver batch."
            )

        status_code, access_status = _payload_status(records)
        status_code = status_code if status_code is not None else context.response_status
        access_status = access_status or (
            context.access_status.casefold() if context.access_status else None
        )
        fallback_required = status_code in {401, 403} or bool(
            access_status
            and any(token in access_status for token in ("login", "forbidden", "unauthorized"))
        )
        effective_source_system_id = context.source_system_id
        selected_records = records
        if fallback_required:
            if not self.profile.fallback_source_system_ids:
                _fail(
                    "SILVER_SOURCE_ACCESS_ERROR",
                    "Source access failed and no validated fallback is declared.",
                )
            if (
                fallback_records is None
                or not context.fallback_source_system_id
                or not context.fallback_validated
            ):
                _fail(
                    "SILVER_FALLBACK_REQUIRED",
                    "DIAN login or 403 input requires validated fallback bytes.",
                )
            if context.fallback_source_system_id not in self.profile.fallback_source_system_ids:
                _fail(
                    "SILVER_FALLBACK_SOURCE_INVALID",
                    "Fallback source is not declared by the profile.",
                )
            if any(
                value is None
                for value in (
                    context.fallback_source_asset_id,
                    context.fallback_source_revision_id,
                    context.fallback_evidence_id,
                    context.fallback_evidence_type,
                    context.fallback_source_file_key,
                    context.fallback_pipeline_run_id,
                )
            ):
                _fail(
                    "SILVER_FALLBACK_PROVENANCE_REQUIRED",
                    "A validated fallback requires its own complete source lineage.",
                )
            selected_records = fallback_records
            effective_source_system_id = context.fallback_source_system_id
        elif status_code is not None and status_code >= 400:
            _fail("SILVER_SOURCE_RESPONSE_ERROR", "Source response is not materializable.")

        effective_context = context
        if fallback_required:
            effective_context = replace(
                context,
                source_system_id=effective_source_system_id,
                source_asset_id=context.fallback_source_asset_id,
                source_revision_id=context.fallback_source_revision_id,
                evidence_id=context.fallback_evidence_id,
                evidence_type=context.fallback_evidence_type,
                source_file_key=context.fallback_source_file_key,
                pipeline_run_id=context.fallback_pipeline_run_id,
                response_status=None,
                access_status=None,
                fallback_source_system_id=None,
                fallback_validated=False,
                fallback_source_asset_id=None,
                fallback_source_revision_id=None,
                fallback_evidence_id=None,
                fallback_evidence_type=None,
                fallback_source_file_key=None,
                fallback_pipeline_run_id=None,
                quality_result=(
                    context.fallback_quality_result
                    if context.fallback_quality_result is not None
                    else context.quality_result
                ),
            )
        quality_status = self._quality_status(effective_context)
        if self.profile.normalizer_kind == "aggregate":
            self._require_geography_provider(effective_context)
        rows = _payload_records(selected_records)
        normalized_rows = [
            self._normalize_row(
                row,
                effective_context,
                effective_source_system_id,
                row_number,
                quality_status,
            )
            for row_number, row in enumerate(rows, start=1)
        ]
        schema = _arrow_schema(self.profile.contract)
        table = pa.Table.from_pylist(normalized_rows, schema=schema)
        batches: list[ParsedBatch] = []
        for start in range(0, len(normalized_rows), batch_rows):
            end = min(start + batch_rows, len(normalized_rows))
            record_batch = table.slice(start, end - start).to_batches(max_chunksize=end - start)[0]
            batches.append(
                ParsedBatch(
                    contract=self.profile.contract,
                    batch=record_batch,
                    lineage=BatchLineage(
                        source_asset_id=effective_context.source_asset_id,
                        source_revision_id=effective_context.source_revision_id,
                        source_file_key=effective_context.source_file_key,
                        source_row_start=start + 1,
                        source_row_end=end,
                        parser_id=f"p12.silver.{self.profile.source_system_id}",
                        parser_version=_NORMALIZATION_VERSION,
                        pipeline_run_id=effective_context.pipeline_run_id,
                    ),
                )
            )
        return tuple(batches)

    @staticmethod
    def _quality_status(
        context: SilverNormalizationContext,
    ) -> Literal["pass", "warning", "pending_review"]:
        result = context.quality_result
        if result is None:
            return "pending_review"
        status = (
            result.get("status") if isinstance(result, Mapping) else getattr(result, "status", None)
        )
        if status not in {"pass", "warning"}:
            _fail(
                "SILVER_QUALITY_RESULT_BLOCKED",
                "A P13 quality result must be pass or warning before silver emission.",
            )
        revisions = (
            result.get("source_revision_ids", [])
            if isinstance(result, Mapping)
            else getattr(result, "source_revision_ids", [])
        )
        if context.source_revision_id not in {str(revision) for revision in revisions}:
            _fail(
                "SILVER_QUALITY_REVISION_MISMATCH",
                "The P13 quality result is not pinned to the source revision.",
            )
        return "warning" if status == "warning" else "pass"

    @staticmethod
    def _require_geography_provider(context: SilverNormalizationContext) -> None:
        if context.geography_resolver is None or context.geography_version_id is None:
            _fail(
                "SILVER_GEOGRAPHY_RESOLVER_REQUIRED",
                "Aggregate silver emission requires a source-pinned P14 "
                "geography resolver and version.",
            )

    def _resolve_geography(
        self, row: Mapping[str, object], context: SilverNormalizationContext
    ) -> tuple[str, str | None, str, str, str]:
        raw_status = _text(
            row,
            ("geography_resolution_status",),
            field="geography_resolution_status",
            required=False,
        )
        if raw_status is not None and raw_status.casefold() in _AMBIGUOUS:
            _fail(
                "SILVER_AMBIGUOUS_GEOGRAPHY",
                "Ambiguous geography cannot enter silver.",
                field="geography_resolution_status",
            )
        geography_code = _text(row, self.profile.geography_code_aliases, field="geography_code")
        geography_name = _text(
            row, self.profile.geography_name_aliases, field="geography_name", required=False
        )
        request = GeographyResolutionRequest(
            value=geography_name or geography_code,
            scheme=context.geography_scheme,
            code=geography_code,
            reference_date=context.geography_reference_date,
        )
        trace_id = f"p12-{context.pipeline_run_id}"
        resolution = context.geography_resolver.resolve(request, ReadContext(trace_id=trace_id))
        status = (
            resolution.get("status")
            if isinstance(resolution, Mapping)
            else getattr(resolution, "status", None)
        )
        if status != "resolved":
            _fail(
                "SILVER_GEOGRAPHY_RESOLUTION_BLOCKED",
                "P14 did not return one resolved geography candidate.",
            )
        selected = (
            resolution.get("selected")
            if isinstance(resolution, Mapping)
            else getattr(resolution, "selected", None)
        )
        if selected is None:
            _fail(
                "SILVER_GEOGRAPHY_RESOLUTION_BLOCKED",
                "P14 returned resolved status without a selected geography.",
            )
        version_id = (
            selected.get("geography_version_id")
            if isinstance(selected, Mapping)
            else getattr(selected, "geography_version_id", None)
        )
        selected_code = (
            selected.get("code")
            if isinstance(selected, Mapping)
            else getattr(selected, "code", None)
        )
        selected_name = (
            selected.get("name")
            if isinstance(selected, Mapping)
            else getattr(selected, "name", None)
        )
        rule_version = (
            resolution.get("rule_version")
            if isinstance(resolution, Mapping)
            else getattr(resolution, "rule_version", None)
        )
        if version_id != context.geography_version_id or not isinstance(selected_code, str):
            _fail(
                "SILVER_GEOGRAPHY_VERSION_MISMATCH",
                "P14 resolution is not pinned to the requested geography version.",
            )
        if not isinstance(rule_version, str) or not rule_version:
            _fail(
                "SILVER_GEOGRAPHY_EVIDENCE_INVALID",
                "P14 resolution did not include a rule version.",
            )
        return (
            selected_code,
            geography_name or (selected_name if isinstance(selected_name, str) else None),
            context.geography_version_id,
            "p14:" + rule_version,
            status,
        )

    def normalize_payload(
        self,
        payload: SilverInput,
        context: SilverNormalizationContext,
        *,
        fallback_payload: SilverInput | None = None,
        batch_rows: int = _MAX_BATCH_ROWS,
    ) -> tuple[ParsedBatch, ...]:
        """Normalize a parsed response envelope or row sequence."""
        return self.normalize(
            payload,
            context,
            fallback_records=fallback_payload,
            batch_rows=batch_rows,
        )

    def _normalize_row(
        self,
        row: Mapping[str, object],
        context: SilverNormalizationContext,
        effective_source_system_id: str,
        row_number: int,
        effective_quality_status: Literal["pass", "warning", "pending_review"],
    ) -> dict[str, object]:
        if self.profile.normalizer_kind == "analyst_match_candidate":
            return self._normalize_match_candidate_row(
                row,
                context,
                effective_source_system_id,
                row_number,
                effective_quality_status,
            )
        for key in row:
            if _is_pii_field(key):
                _fail(
                    "SILVER_PII_COLUMN_REJECTED",
                    "Personal or contact columns cannot enter a public silver domain.",
                    field="source_columns",
                )
        value = _number(row, self.profile.value_aliases, field=self.profile.value_column)
        estimate_status = (
            _text(row, ("estimate_status", "status"), field="estimate_status", required=False)
            or "available"
        )
        if estimate_status not in _ALLOWED_ESTIMATE:
            _fail(
                "SILVER_ESTIMATE_STATUS_INVALID",
                "Estimate status is outside the silver contract.",
                field="estimate_status",
            )
        if value is None and estimate_status != "suppressed":
            _fail(
                "SILVER_VALUE_MISSING",
                "A non-suppressed silver observation requires a numeric value.",
                field=self.profile.value_column,
            )
        metric_code = (
            _text(row, self.profile.metric_aliases, field="metric_code", required=False)
            or self.profile.default_metric_code
        )
        if not _METRIC_CODE.fullmatch(metric_code):
            _fail(
                "SILVER_METRIC_CODE_INVALID",
                "Metric code is outside the bounded identifier shape.",
                field="metric_code",
            )
        (
            geography_code,
            geography_name,
            geography_version_id,
            geography_method,
            geography_status,
        ) = self._resolve_geography(row, context)
        unit = _text(row, self.profile.unit_aliases, field="unit", required=False)
        unit = unit or self.profile.default_unit
        if unit not in self.profile.allowed_units:
            _fail(
                "SILVER_UNIT_UNSUPPORTED",
                "Unit is missing or outside the profile's explicit unit domain.",
                field="unit",
            )
        period_start, period_end = _period(row, self.profile)
        period_semantics = (
            _text(row, ("period_semantics",), field="period_semantics", required=False) or "period"
        )
        if period_semantics != "period":
            _fail(
                "SILVER_PERIOD_SEMANTICS_INVALID",
                "Only explicit period semantics are supported by this registry.",
                field="period_semantics",
            )
        entity_id = _text(row, self.profile.entity_id_aliases, field="entity_id", required=False)
        entity_type = _text(
            row, self.profile.entity_type_aliases, field="entity_type", required=False
        )
        entity_status = _text(
            row, ("entity_resolution_status",), field="entity_resolution_status", required=False
        )
        if entity_id and not entity_status:
            entity_status = "unresolved"
        entity_status = entity_status or "not_applicable"
        if entity_status.casefold() in _AMBIGUOUS:
            _fail(
                "SILVER_AMBIGUOUS_ENTITY",
                "Ambiguous entity resolution cannot enter silver.",
                field="entity_resolution_status",
            )
        if entity_status not in {"resolved", "unresolved", "not_applicable"}:
            _fail(
                "SILVER_ENTITY_STATUS_INVALID",
                "Entity resolution status is unsupported.",
                field="entity_resolution_status",
            )
        entity_method = _text(
            row, ("entity_resolution_method",), field="entity_resolution_method", required=False
        )
        entity_method = entity_method or (
            "not_applicable"
            if entity_status == "not_applicable"
            else "source_identifier_unvalidated"
        )
        source_quality_status = _text(
            row, ("quality_status",), field="quality_status", required=False
        )
        if source_quality_status is not None and source_quality_status not in _ALLOWED_QUALITY:
            _fail(
                "SILVER_QUALITY_STATUS_INVALID",
                "The source quality state is outside the supported quality domain.",
                field="quality_status",
            )
        if effective_quality_status == "pending_review":
            quality_status = "pending_review"
        elif source_quality_status == "warning" or effective_quality_status == "warning":
            quality_status = "warning"
        else:
            quality_status = "pass"
        record_status = (
            _text(row, ("record_status",), field="record_status", required=False) or "accepted"
        )
        if effective_quality_status == "pending_review":
            record_status = "review_required"
        anomaly_ids = _lookup(
            row, ("quality_anomaly_ids",), field="quality_anomaly_ids", required=False
        )
        if anomaly_ids is None:
            anomaly_ids = []
        if not isinstance(anomaly_ids, list) or any(
            not isinstance(item, str) or not _SAFE_FIELD.fullmatch(item) for item in anomaly_ids
        ):
            _fail(
                "SILVER_ANOMALY_IDS_INVALID",
                "Quality anomaly references must be bounded identifiers.",
                field="quality_anomaly_ids",
            )
        period_semantics = "period"
        return {
            "source_system_id": effective_source_system_id,
            "domain": self.profile.table_name.removeprefix("silver."),
            "metric_code": metric_code,
            "geography_code": geography_code,
            "geography_name": geography_name,
            "geography_version_id": geography_version_id,
            "period_start": period_start,
            "period_end": period_end,
            "period_semantics": period_semantics,
            "entity_id": entity_id,
            "entity_type": entity_type,
            "unit": unit,
            "estimate_status": estimate_status,
            "quality_status": quality_status,
            "record_status": record_status,
            "source_asset_id": context.source_asset_id,
            "source_revision_id": context.source_revision_id,
            "evidence_id": context.evidence_id,
            "evidence_type": context.evidence_type,
            "source_agency_id": _text(
                row, self.profile.agency_aliases, field="source_agency_id", required=False
            ),
            "source_flow_id": _text(
                row, self.profile.flow_aliases, field="source_flow_id", required=False
            ),
            "source_dataset_version": _text(
                row,
                self.profile.dataset_version_aliases,
                field="source_dataset_version",
                required=False,
            ),
            "geography_resolution_status": geography_status,
            "geography_resolution_method": geography_method,
            "entity_resolution_status": entity_status,
            "entity_resolution_method": entity_method,
            "quality_anomaly_ids": anomaly_ids,
            "source_row_number": row_number,
            "normalization_version": _NORMALIZATION_VERSION,
            self.profile.value_column: value,
        }

    def _normalize_match_candidate_row(
        self,
        row: Mapping[str, object],
        context: SilverNormalizationContext,
        effective_source_system_id: str,
        row_number: int,
        effective_quality_status: Literal["pass", "warning", "pending_review"],
    ) -> dict[str, object]:
        for key in row:
            if _is_pii_field(key):
                _fail(
                    "SILVER_PII_COLUMN_REJECTED",
                    "Personal or contact columns cannot enter a public silver domain.",
                    field="source_columns",
                )
        candidate_id = _text(row, ("candidate_id", "ent_num"), field="candidate_id")
        candidate_name = _text(row, ("candidate_name", "sdn_name"), field="candidate_name")
        candidate_type = _text(row, ("candidate_type", "sdn_type"), field="candidate_type")
        program = _lookup(row, ("programs", "program"), field="programs")
        if isinstance(program, str) and program.strip():
            programs = [program.strip()]
        elif (
            isinstance(program, list)
            and program
            and all(isinstance(item, str) and item.strip() for item in program)
        ):
            programs = [item.strip() for item in program]
        else:
            _fail(
                "SILVER_PROGRAM_INVALID",
                "An OFAC candidate requires a non-empty program literal.",
                field="programs",
            )
        return {
            "source_system_id": effective_source_system_id,
            "candidate_id": candidate_id,
            "candidate_name": candidate_name,
            "candidate_type": candidate_type,
            "programs": programs,
            "match_status": "candidate_only",
            "quality_status": effective_quality_status,
            "record_status": (
                "review_required"
                if effective_quality_status == "pending_review"
                else "match_candidate"
            ),
            "source_asset_id": context.source_asset_id,
            "source_revision_id": context.source_revision_id,
            "evidence_id": context.evidence_id,
            "evidence_type": context.evidence_type,
            "entity_resolution_status": "unresolved",
            "entity_resolution_method": "candidate_only_no_merge",
            "source_row_number": row_number,
            "normalization_version": _NORMALIZATION_VERSION,
        }


def _arrow_schema(contract: TableContract) -> pa.Schema:
    types = {
        "string": pa.string(),
        "date": pa.date32(),
        "integer": pa.int64(),
        "float": pa.float64(),
        "list<string>": pa.list_(pa.string()),
    }
    return pa.schema(
        [
            pa.field(column.name, types[column.logical_type], nullable=column.nullable)
            for column in contract.columns
        ]
    )


class SilverNormalizerRegistry:
    """Immutable profile registry consumed by P21 without source branching."""

    def __init__(self, profiles: Sequence[SilverNormalizationProfile]) -> None:
        self._profiles = {profile.source_system_id: profile for profile in profiles}
        if len(self._profiles) != len(profiles):
            raise ValueError("silver normalization profile IDs must be unique")
        by_identity: dict[SilverNormalizerKey, SilverNormalizationProfile] = {}
        for profile in profiles:
            key = profile.registry_key
            if key in by_identity:
                raise ValueError("silver descriptor/contract identities must be unique")
            by_identity[key] = profile
        self._profiles_by_identity = MappingProxyType(by_identity)

    @property
    def profiles(self) -> tuple[SilverNormalizationProfile, ...]:
        return tuple(self._profiles.values())

    @property
    def table_contracts(self) -> tuple[TableContract, ...]:
        return tuple(profile.contract for profile in self.profiles)

    @property
    def identities(self) -> Mapping[SilverNormalizerKey, SilverNormalizationProfile]:
        """Exact descriptor/parsed-contract keys available to P21."""
        return self._profiles_by_identity

    def get_by_identity(
        self, descriptor_id: str, source_contract_id: str
    ) -> SilverNormalizationProfile:
        try:
            return self._profiles_by_identity[(descriptor_id, source_contract_id)]
        except KeyError as error:
            raise ContractViolation(
                "No silver normalizer is registered for this descriptor and contract.",
                code="SILVER_NORMALIZER_IDENTITY_UNKNOWN",
            ) from error

    def get(
        self, source_system_id: str, source_contract_id: str | None = None
    ) -> SilverNormalizationProfile:
        if source_contract_id is not None:
            return self.get_by_identity(source_system_id, source_contract_id)
        try:
            return self._profiles[source_system_id]
        except KeyError as error:
            raise ContractViolation(
                "No silver normalization profile is registered for this source.",
                code="SILVER_PROFILE_UNKNOWN",
            ) from error

    def build(
        self, source_system_id: str, source_contract_id: str | None = None
    ) -> SilverNormalizer:
        return SilverNormalizer(self.get(source_system_id, source_contract_id))

    def build_by_identity(self, descriptor_id: str, source_contract_id: str) -> SilverNormalizer:
        return SilverNormalizer(self.get_by_identity(descriptor_id, source_contract_id))


class CompositeSilverNormalizerResolver:
    """Resolve a normalizer across exact descriptor/contract registries."""

    def __init__(self, registries: Sequence[SilverNormalizerRegistry] | None = None) -> None:
        self._registries = tuple(registries or (SILVER_NORMALIZER_REGISTRY,))

    def resolve(self, descriptor_id: str, source_contract_id: str) -> SilverNormalizer:
        matches = [
            registry.get_by_identity(descriptor_id, source_contract_id)
            for registry in self._registries
            if (descriptor_id, source_contract_id) in registry.identities
        ]
        if not matches:
            raise ContractViolation(
                "No silver normalizer matches this descriptor and contract.",
                code="SILVER_NORMALIZER_IDENTITY_UNKNOWN",
            )
        if len(matches) != 1:
            raise ContractViolation(
                "Multiple silver normalizers match this descriptor and contract.",
                code="SILVER_NORMALIZER_IDENTITY_AMBIGUOUS",
            )
        return SilverNormalizer(matches[0])


SILVER_NORMALIZER_REGISTRY = SilverNormalizerRegistry(SILVER_NORMALIZATION_PROFILES)


def build_silver_normalizer(source_system_id: str) -> SilverNormalizer:
    """Build the generic normalizer selected by a stable source ID."""
    return SILVER_NORMALIZER_REGISTRY.build(source_system_id)


def build_silver_normalizer_for_identity(
    descriptor_id: str, source_contract_id: str
) -> SilverNormalizer:
    """Build a normalizer from the exact descriptor/parsed-contract identity."""
    return SILVER_NORMALIZER_REGISTRY.build_by_identity(descriptor_id, source_contract_id)


def normalize_to_silver(
    source_system_id: str,
    records: SilverInput,
    context: SilverNormalizationContext,
    *,
    fallback_records: SilverInput | None = None,
    batch_rows: int = _MAX_BATCH_ROWS,
) -> tuple[ParsedBatch, ...]:
    """Normalize parsed records into typed, provenance-complete silver batches."""
    return build_silver_normalizer(source_system_id).normalize(
        records,
        context,
        fallback_records=fallback_records,
        batch_rows=batch_rows,
    )


__all__ = [
    "SILVER_NORMALIZATION_PROFILES",
    "SILVER_NORMALIZER_REGISTRY",
    "SILVER_TABLE_CONTRACTS",
    "CompositeSilverNormalizerResolver",
    "SilverNormalizationContext",
    "SilverNormalizationProfile",
    "SilverNormalizer",
    "SilverNormalizerKey",
    "SilverNormalizerRegistry",
    "build_silver_normalizer",
    "build_silver_normalizer_for_identity",
    "normalize_to_silver",
]
