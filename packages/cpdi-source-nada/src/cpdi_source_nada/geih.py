"""Fail-closed GEIH source-to-silver aggregate normalization.

The normalizer accepts a deliberately projected Arrow batch, not a raw person
file.  It computes weighted headline rates in memory and emits only the
aggregate contract columns.  Source packages remain an explicit intake
precondition; this module never downloads, stores, or invents a package.
"""

from __future__ import annotations

import calendar
import json
import math
import re
import time
from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

import pyarrow as pa

GEIH_2026_DICTIONARY_SHA256 = "76657ef8645502aa12e9b24d710d80014e44f8ba8c7dafa88804553de51b0255"
GEIH_2026_PACKAGE_PERIODS = ("2026-01", "2026-02", "2026-03", "2026-04", "2026-05", "2026-06")
GEIH_2026_VARIABLE_FIELDS = {
    "expansion_factor": "FEX_C18",
    "department": "DPTO",
    "metro_area": "AREA",
    "domain": "CLASE",
    "survey_period": "PERIODO",
    "year": "PER",
    "month": "MES",
    "labor_force": "FT",
    "outside_labor_force": "FFT",
    "working_age_population": "PET",
    "employed": "OCI",
    "non_employed": "DSI",
}


class GeihNormalizationError(ValueError):
    """A source-to-silver precondition failed."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(f"{code}: {message}")
        self.code = code


@dataclass(frozen=True)
class GeihIndicatorSpec:
    """An indicator whose numerator/denominator semantics were reviewed."""

    metric_code: str
    numerator_field: str
    denominator_field: str
    numerator_semantics: str
    denominator_semantics: str
    unit: str = "percent"
    explicit_semantics: bool = True

    def validate(self) -> None:
        if not self.metric_code or not re.fullmatch(r"[a-z][a-z0-9_]*", self.metric_code):
            raise GeihNormalizationError("GEIH_INVALID_INDICATOR", "metric_code is not stable")
        if self.unit != "percent":
            raise GeihNormalizationError(
                "GEIH_INVALID_UNIT", "only percent headline rates are supported"
            )
        if not self.numerator_field or not self.denominator_field:
            raise GeihNormalizationError(
                "GEIH_MISSING_SEMANTICS", "numerator and denominator are required"
            )
        if (
            not self.numerator_semantics
            or not self.denominator_semantics
            or not self.explicit_semantics
        ):
            raise GeihNormalizationError(
                "GEIH_MISSING_SEMANTICS",
                f"{self.metric_code} lacks explicit numerator/denominator semantics",
            )


@dataclass(frozen=True)
class GeihVariableMapping:
    """Reviewed dictionary mapping for one source package period."""

    mapping_id: str
    mapping_version: str
    review_status: str
    dictionary_sha256: str
    package_period: str
    study_idno: str
    source_table_ids: Mapping[str, tuple[str, ...]]
    expansion_factor: str = "FEX_C18"
    department: str = "DPTO"
    metro_area: str = "AREA"
    domain: str = "CLASE"
    survey_period: str = "PERIODO"
    year: str = "PER"
    month: str = "MES"
    labor_force: str = "FT"
    outside_labor_force: str = "FFT"
    working_age_population: str = "PET"
    employed: str = "OCI"
    non_employed: str = "DSI"

    def validate(self, expected_dictionary_sha256: str = GEIH_2026_DICTIONARY_SHA256) -> None:
        if self.review_status != "reviewed":
            raise GeihNormalizationError("GEIH_MAPPING_NOT_REVIEWED", "mapping must be reviewed")
        if self.dictionary_sha256 != expected_dictionary_sha256:
            raise GeihNormalizationError(
                "GEIH_MAPPING_HASH_MISMATCH", "dictionary hash is not the reviewed hash"
            )
        if self.package_period not in GEIH_2026_PACKAGE_PERIODS:
            raise GeihNormalizationError(
                "GEIH_INVALID_PACKAGE_PERIOD",
                "package period is not an available GEIH 2026 package",
            )
        if not self.study_idno or not self.mapping_id or not self.mapping_version:
            raise GeihNormalizationError("GEIH_MAPPING_INCOMPLETE", "mapping identity is required")
        if len(self.dictionary_sha256) != 64 or not re.fullmatch(
            r"[0-9a-f]{64}", self.dictionary_sha256
        ):
            raise GeihNormalizationError(
                "GEIH_MAPPING_HASH_INVALID", "dictionary hash must be lowercase SHA-256"
            )
        actual_fields = {name: getattr(self, name) for name in GEIH_2026_VARIABLE_FIELDS}
        if actual_fields != GEIH_2026_VARIABLE_FIELDS:
            raise GeihNormalizationError(
                "GEIH_MAPPING_MISMATCH", "variable names do not match the reviewed 2026 mapping"
            )
        if any(not self.source_table_ids.get(field_name) for field_name in self.all_fields):
            raise GeihNormalizationError(
                "GEIH_MAPPING_INCOMPLETE", "every mapped variable requires documented table context"
            )

    @property
    def all_fields(self) -> frozenset[str]:
        return frozenset(
            {
                self.expansion_factor,
                self.department,
                self.metro_area,
                self.domain,
                self.survey_period,
                self.year,
                self.month,
                self.labor_force,
                self.outside_labor_force,
                self.working_age_population,
                self.employed,
                self.non_employed,
            }
        )


@dataclass(frozen=True)
class GeihAggregateContext:
    """Receipt, geography, and package claims required for one normalization."""

    package_period: str
    source_asset_id: str
    source_revision_id: str
    evidence_id: str
    evidence_type: str
    geography_version_id: str
    geography_map: Mapping[str, str | Sequence[str]]
    geography_resolution_method: str = "reviewed_divipola_department_crosswalk"

    def validate(self) -> None:
        if self.package_period not in GEIH_2026_PACKAGE_PERIODS:
            raise GeihNormalizationError(
                "GEIH_PACKAGE_MISSING", "a valid source package period is required"
            )
        for field_name in (
            "source_asset_id",
            "source_revision_id",
            "evidence_id",
            "evidence_type",
            "geography_version_id",
        ):
            value = getattr(self, field_name)
            if not isinstance(value, str) or not value.strip():
                raise GeihNormalizationError("GEIH_EVIDENCE_MISSING", f"{field_name} is required")
        if not self.geography_map or not self.geography_resolution_method.strip():
            raise GeihNormalizationError(
                "GEIH_GEOGRAPHY_AMBIGUOUS", "a reviewed geography map and method are required"
            )


GEIH_DEFAULT_INDICATORS = (
    GeihIndicatorSpec(
        metric_code="employment_rate",
        numerator_field="OCI",
        denominator_field="PET",
        numerator_semantics="weighted employed population (OCI=1)",
        denominator_semantics="weighted working-age population (PET=1)",
    ),
    GeihIndicatorSpec(
        metric_code="labor_force_participation_rate",
        numerator_field="FT",
        denominator_field="PET",
        numerator_semantics="weighted labor-force population (FT=1)",
        denominator_semantics="weighted working-age population (PET=1)",
    ),
)


def build_geih_2026_mapping(package_period: str) -> GeihVariableMapping:
    """Build the reviewed mapping for one of the six advertised 2026 periods."""

    mapping = GeihVariableMapping(
        mapping_id="geih-2026-labor-headlines",
        mapping_version="1.0",
        review_status="reviewed",
        dictionary_sha256=GEIH_2026_DICTIONARY_SHA256,
        package_period=package_period,
        study_idno="DANE-DIMPE-GEIH-2026",
        source_table_ids={
            "PERIODO": ("SAS50NAL2401", "SAS60NAL2401", "SAS70NAL2401"),
            "PER": ("SAS50NAL2401", "SAS60NAL2401", "SAS70NAL2401"),
            "MES": ("SAS50NAL2401", "SAS60NAL2401", "SAS70NAL2401"),
            "DPTO": ("SAS50NAL2401", "SAS60NAL2401", "SAS70NAL2401"),
            "AREA": ("SAS50NAL2401", "SAS60NAL2401", "SAS70NAL2401"),
            "CLASE": ("SAS50NAL2401", "SAS60NAL2401", "SAS70NAL2401"),
            "FEX_C18": ("SAS50NAL2401", "SAS60NAL2401", "SAS70NAL2401"),
            "FT": ("SAS50NAL2401", "SAS60NAL2401"),
            "FFT": ("SAS50NAL2401", "SAS70NAL2401"),
            "PET": ("SAS50NAL2401",),
            "OCI": ("SAS60NAL2401",),
            "DSI": ("SAS70NAL2401",),
        },
    )
    mapping.validate()
    return mapping


def load_geih_2026_mapping(path: str | Path, package_period: str) -> GeihVariableMapping:
    """Load a reviewed mapping fixture and bind it to one package period."""

    payload = json.loads(Path(path).read_text(encoding="utf-8"))
    if package_period not in payload.get("supported_package_periods", []):
        raise GeihNormalizationError(
            "GEIH_INVALID_PACKAGE_PERIOD", "mapping fixture does not cover package period"
        )
    variables = payload["variables"]
    mapping = GeihVariableMapping(
        mapping_id=payload["mapping_id"],
        mapping_version=payload["mapping_version"],
        review_status=payload["review_status"],
        dictionary_sha256=payload["dictionary_sha256"],
        package_period=package_period,
        study_idno=payload["study_idno"],
        source_table_ids={
            name: tuple(table_ids) for name, table_ids in payload["source_table_ids"].items()
        },
        **variables,
    )
    mapping.validate()
    return mapping


@dataclass
class _Cell:
    numerator_weight: float = 0.0
    denominator_weight: float = 0.0
    eligible_rows: int = 0
    missing_rows: int = 0
    out_of_range_rows: int = 0


class NadaGeihAggregateNormalizer:
    """Normalize projected GEIH Arrow batches into aggregate-only silver rows."""

    def __init__(
        self,
        mapping: GeihVariableMapping,
        context: GeihAggregateContext,
        indicators: Sequence[GeihIndicatorSpec] = GEIH_DEFAULT_INDICATORS,
        *,
        minimum_cells: int = 5,
        max_rows: int = 1000,
        max_input_bytes: int = 1_048_576,
        timeout_seconds: float = 30.0,
    ) -> None:
        mapping.validate()
        context.validate()
        if mapping.package_period != context.package_period:
            raise GeihNormalizationError(
                "GEIH_PACKAGE_MAPPING_MISMATCH", "mapping and source package periods differ"
            )
        if minimum_cells < 1 or max_rows < 1 or max_input_bytes < 1 or timeout_seconds <= 0:
            raise GeihNormalizationError("GEIH_INVALID_CAP", "normalization caps must be positive")
        self.mapping = mapping
        self.context = context
        self.indicators = tuple(indicators)
        for indicator in self.indicators:
            indicator.validate()
            if (
                "unemployment" in indicator.metric_code
                and indicator.numerator_field == mapping.non_employed
            ):
                raise GeihNormalizationError(
                    "GEIH_UNEMPLOYMENT_SEMANTICS_UNREVIEWED",
                    "DSI is documented as non-occupied, not unemployment, in this mapping",
                )
            if (
                indicator.numerator_field not in mapping.all_fields
                or indicator.denominator_field not in mapping.all_fields
            ):
                raise GeihNormalizationError(
                    "GEIH_SCHEMA_DRIFT",
                    f"indicator field is absent from reviewed mapping: {indicator.metric_code}",
                )
        self.minimum_cells = minimum_cells
        self.max_rows = max_rows
        self.max_input_bytes = max_input_bytes
        self.timeout_seconds = timeout_seconds

    def normalize(
        self, batches: pa.Table | pa.RecordBatch | Iterable[pa.Table | pa.RecordBatch]
    ) -> pa.Table:
        """Return only ``silver.labor_geih_aggregates`` columns."""

        if isinstance(batches, pa.Table):
            batch_iterable: Iterable[pa.Table | pa.RecordBatch] = batches.to_batches()
        elif isinstance(batches, pa.RecordBatch):
            batch_iterable = (batches,)
        else:
            batch_iterable = batches

        expected_fields = set(self.mapping.all_fields)
        required_fields = {
            self.mapping.expansion_factor,
            self.mapping.department,
            self.mapping.metro_area,
            self.mapping.domain,
            self.mapping.year,
            self.mapping.month,
        }
        for indicator in self.indicators:
            required_fields.update((indicator.numerator_field, indicator.denominator_field))

        started = time.monotonic()
        rows_seen = 0
        bytes_seen = 0
        schema_fields: set[str] | None = None
        cells: dict[tuple[str, str, date, date, str, str], _Cell] = defaultdict(_Cell)
        any_batch = False
        for batch in batch_iterable:
            any_batch = True
            if not isinstance(batch, (pa.Table, pa.RecordBatch)):
                raise GeihNormalizationError(
                    "GEIH_SCHEMA_DRIFT", "input must be an Arrow table or record batch"
                )
            current_fields = set(batch.schema.names)
            if schema_fields is None:
                schema_fields = current_fields
                extra = current_fields - expected_fields
                if extra:
                    raise GeihNormalizationError(
                        "GEIH_RAW_PERSON_FIELDS", f"unreviewed input fields: {sorted(extra)}"
                    )
                missing = required_fields - current_fields
                if missing:
                    raise GeihNormalizationError(
                        "GEIH_SCHEMA_DRIFT", f"required fields missing: {sorted(missing)}"
                    )
            elif current_fields != schema_fields:
                raise GeihNormalizationError("GEIH_SCHEMA_DRIFT", "Arrow batch schemas differ")

            batch_rows = batch.num_rows
            bytes_seen += batch.nbytes
            rows_seen += batch_rows
            if rows_seen > self.max_rows:
                raise GeihNormalizationError("GEIH_ROW_CAP", f"input exceeds {self.max_rows} rows")
            if bytes_seen > self.max_input_bytes:
                raise GeihNormalizationError(
                    "GEIH_BYTE_CAP", f"input exceeds {self.max_input_bytes} bytes"
                )
            values = {name: batch.column(name).to_pylist() for name in batch.schema.names}
            for index in range(batch_rows):
                if time.monotonic() - started > self.timeout_seconds:
                    raise GeihNormalizationError(
                        "GEIH_TIMEOUT", "normalization exceeded timeout cap"
                    )
                row = {name: values[name][index] for name in batch.schema.names}
                weight = self._number(row[self.mapping.expansion_factor], "weight")
                if weight < 0 or not math.isfinite(weight):
                    raise GeihNormalizationError(
                        "GEIH_INVALID_WEIGHT", "expansion factor must be finite and non-negative"
                    )
                period_start, period_end = self._period(row)
                geography_code = self._resolve_geography(row[self.mapping.department])
                area = self._dimension(row[self.mapping.metro_area], "AREA")
                domain = self._dimension(row[self.mapping.domain], "CLASE")
                for indicator in self.indicators:
                    key = (
                        self._metric_code(indicator.metric_code, area, domain),
                        geography_code,
                        period_start,
                        period_end,
                        area,
                        domain,
                    )
                    cell = cells[key]
                    numerator = row.get(indicator.numerator_field)
                    denominator = row.get(indicator.denominator_field)
                    if numerator is None or denominator is None:
                        cell.missing_rows += 1
                        continue
                    numerator_value = self._indicator_value(numerator, indicator.numerator_field)
                    denominator_value = self._indicator_value(
                        denominator, indicator.denominator_field
                    )
                    cell.eligible_rows += int(denominator_value > 0)
                    cell.numerator_weight += weight * numerator_value
                    cell.denominator_weight += weight * denominator_value
                    if numerator_value > denominator_value:
                        cell.out_of_range_rows += 1
        if not any_batch or not rows_seen:
            raise GeihNormalizationError(
                "GEIH_PACKAGE_MISSING", "no source package rows were supplied"
            )

        output: list[dict[str, Any]] = []
        for (metric_code, geography_code, period_start, period_end, _area, _domain), cell in sorted(
            cells.items()
        ):
            suppressed = cell.eligible_rows < self.minimum_cells or cell.denominator_weight <= 0
            estimate = (
                None
                if suppressed
                else round(100.0 * cell.numerator_weight / cell.denominator_weight, 10)
            )
            quality = (
                "warning" if suppressed or cell.missing_rows or cell.out_of_range_rows else "pass"
            )
            output.append(
                {
                    "domain": "labor_geih",
                    "metric_code": metric_code,
                    "geography_code": geography_code,
                    "geography_version_id": self.context.geography_version_id,
                    "period_start": period_start,
                    "period_end": period_end,
                    "period_semantics": "survey_month",
                    "entity_id": None,
                    "entity_type": None,
                    "indicator_value": estimate,
                    "unit": "percent",
                    "estimate_status": "suppressed" if suppressed else "provisional",
                    "quality_status": quality,
                    "source_asset_id": self.context.source_asset_id,
                    "source_revision_id": self.context.source_revision_id,
                    "evidence_id": self.context.evidence_id,
                    "evidence_type": self.context.evidence_type,
                    "geography_resolution_status": "resolved",
                    "geography_resolution_method": self.context.geography_resolution_method,
                    "entity_resolution_status": "not_applicable",
                }
            )
        schema = pa.schema(
            [
                pa.field("domain", pa.string(), nullable=False),
                pa.field("metric_code", pa.string(), nullable=False),
                pa.field("geography_code", pa.string(), nullable=False),
                pa.field("geography_version_id", pa.string(), nullable=False),
                pa.field("period_start", pa.date32(), nullable=False),
                pa.field("period_end", pa.date32(), nullable=False),
                pa.field("period_semantics", pa.string(), nullable=False),
                pa.field("entity_id", pa.string(), nullable=True),
                pa.field("entity_type", pa.string(), nullable=True),
                pa.field("indicator_value", pa.float64(), nullable=True),
                pa.field("unit", pa.string(), nullable=False),
                pa.field("estimate_status", pa.string(), nullable=False),
                pa.field("quality_status", pa.string(), nullable=False),
                pa.field("source_asset_id", pa.string(), nullable=False),
                pa.field("source_revision_id", pa.string(), nullable=False),
                pa.field("evidence_id", pa.string(), nullable=False),
                pa.field("evidence_type", pa.string(), nullable=False),
                pa.field("geography_resolution_status", pa.string(), nullable=False),
                pa.field("geography_resolution_method", pa.string(), nullable=False),
                pa.field("entity_resolution_status", pa.string(), nullable=False),
            ]
        )
        return pa.Table.from_pylist(output, schema=schema)

    def _period(self, row: Mapping[str, Any]) -> tuple[date, date]:
        year = self._integer(row.get(self.mapping.year), "year")
        month = self._integer(row.get(self.mapping.month), "month")
        if not 1 <= month <= 12:
            raise GeihNormalizationError("GEIH_INVALID_PERIOD", "month is outside 1..12")
        expected_year, expected_month = (
            int(part) for part in self.context.package_period.split("-")
        )
        if (year, month) != (expected_year, expected_month):
            raise GeihNormalizationError(
                "GEIH_PERIOD_MISMATCH", "row period differs from source package period"
            )
        source_period = row.get(self.mapping.survey_period)
        if source_period not in (None, ""):
            normalized = str(source_period).strip()
            if normalized not in {
                self.context.package_period,
                f"{year:04d}-{month:02d}",
                f"{year:04d}{month:02d}",
            }:
                raise GeihNormalizationError(
                    "GEIH_PERIOD_MISMATCH", "PERIODO differs from PER/MES and package period"
                )
        period_start = date(year, month, 1)
        return period_start, date(year, month, calendar.monthrange(year, month)[1])

    def _resolve_geography(self, value: Any) -> str:
        if value is None or not str(value).strip():
            raise GeihNormalizationError("GEIH_GEOGRAPHY_AMBIGUOUS", "DPTO is missing")
        candidate = str(value).strip()
        resolved = self.context.geography_map.get(candidate)
        if isinstance(resolved, Sequence) and not isinstance(resolved, str):
            if len(resolved) != 1:
                raise GeihNormalizationError(
                    "GEIH_GEOGRAPHY_AMBIGUOUS", f"DPTO {candidate} has multiple resolutions"
                )
            resolved = resolved[0]
        if resolved is None or not str(resolved).strip():
            raise GeihNormalizationError(
                "GEIH_GEOGRAPHY_AMBIGUOUS", f"DPTO {candidate} has no resolution"
            )
        return str(resolved).strip()

    @staticmethod
    def _dimension(value: Any, name: str) -> str:
        if value is None or not str(value).strip():
            raise GeihNormalizationError("GEIH_GEOGRAPHY_AMBIGUOUS", f"{name} dimension is missing")
        return re.sub(r"[^a-z0-9]+", "_", str(value).strip().lower()).strip("_") or name.lower()

    @staticmethod
    def _metric_code(metric_code: str, area: str, domain: str) -> str:
        return f"{metric_code}__area_{area}__domain_{domain}"

    @staticmethod
    def _number(value: Any, name: str) -> float:
        if value is None or isinstance(value, bool):
            raise GeihNormalizationError("GEIH_INVALID_WEIGHT", f"{name} is not numeric")
        try:
            number = float(value)
        except (TypeError, ValueError) as error:
            raise GeihNormalizationError("GEIH_INVALID_WEIGHT", f"{name} is not numeric") from error
        return number

    @classmethod
    def _integer(cls, value: Any, name: str) -> int:
        number = cls._number(value, name)
        if not number.is_integer():
            raise GeihNormalizationError("GEIH_INVALID_PERIOD", f"{name} is not an integer")
        return int(number)

    @classmethod
    def _indicator_value(cls, value: Any, name: str) -> float:
        number = cls._number(value, name)
        if number not in (0.0, 1.0):
            raise GeihNormalizationError(
                "GEIH_INVALID_INDICATOR", f"{name} must be a documented 0/1 indicator"
            )
        return number


def normalize_geih_aggregates(
    batches: pa.Table | pa.RecordBatch | Iterable[pa.Table | pa.RecordBatch],
    mapping: GeihVariableMapping,
    context: GeihAggregateContext,
    indicators: Sequence[GeihIndicatorSpec] = GEIH_DEFAULT_INDICATORS,
    **caps: Any,
) -> pa.Table:
    """Functional facade for the generic GEIH aggregate normalizer."""

    return NadaGeihAggregateNormalizer(mapping, context, indicators, **caps).normalize(batches)


__all__ = [
    "GEIH_2026_DICTIONARY_SHA256",
    "GEIH_2026_PACKAGE_PERIODS",
    "GEIH_2026_VARIABLE_FIELDS",
    "GEIH_DEFAULT_INDICATORS",
    "GeihAggregateContext",
    "GeihIndicatorSpec",
    "GeihNormalizationError",
    "GeihVariableMapping",
    "NadaGeihAggregateNormalizer",
    "build_geih_2026_mapping",
    "load_geih_2026_mapping",
    "normalize_geih_aggregates",
]
