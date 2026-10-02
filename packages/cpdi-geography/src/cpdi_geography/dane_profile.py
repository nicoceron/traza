"""Source-pinned DANE aggregate provider for territorial read profiles."""

from __future__ import annotations

import gzip
import hashlib
import json
import re
from collections.abc import Mapping, Sequence
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

from cpdi_contracts import (
    ColumnContract,
    ContractViolation,
    EvidenceRef,
    GeographyUnit,
    HashRef,
    MetricResult,
    canonical_json_hash,
)

_MAX_PROFILE_BYTES = 20 * 1024 * 1024
_SHA256 = re.compile(r"^[0-9a-f]{64}$")
_DEPARTMENT_CODE = re.compile(r"^[0-9]{2}$")
_MUNICIPALITY_CODE = re.compile(r"^[0-9]{5}$")
_SAFE_DATA_KEY = re.compile(r"^[a-z][a-z0-9_]{0,63}$")
_LEGACY_EXPECTED_SOURCES = frozenset(
    {
        "departmental_gdp",
        "population_projections",
        "labor_geih",
        "sipsa_wholesale",
        "cenu_business_units",
    }
)


def _dynamic_columns(definition: Mapping[str, Any]) -> tuple[ColumnContract, ...]:
    return tuple(
        _column(
            str(column["name"]),
            str(column["logical_type"]),
            str(column["description"]),
            nullable=bool(column.get("nullable", False)),
        )
        for column in definition["columns"]
    )


def _data_at(root: Mapping[str, Any], path: Sequence[str]) -> Any:
    value: Any = root
    for part in path:
        if not isinstance(value, Mapping):
            return None
        value = value.get(part)
    return value


def _rows_at(root: Mapping[str, Any], path: Sequence[str]) -> tuple[Mapping[str, Any], ...]:
    value = _data_at(root, path)
    if isinstance(value, Mapping):
        return (value,)
    if isinstance(value, list) and all(isinstance(row, Mapping) for row in value):
        return tuple(value)
    return ()


def _column(
    name: str, logical_type: str, description: str, *, nullable: bool = False
) -> ColumnContract:
    return ColumnContract(
        name=name,
        logical_type=logical_type,
        nullable=nullable,
        description=description,
        privacy_class="PUBLIC",
    )


_GDP_COLUMNS = (
    _column("period", "year", "DANE publication year."),
    _column(
        "current_price_cop_billions", "decimal", "Departmental GDP at current prices, COP billions."
    ),
    _column(
        "chained_volume_cop_billions", "decimal", "Departmental chained-volume GDP, COP billions."
    ),
    _column(
        "annual_real_growth_percent",
        "decimal",
        "Annual chained-volume growth, percent.",
        nullable=True,
    ),
    _column(
        "current_price_per_capita_cop",
        "decimal",
        "Departmental GDP per capita at current prices, COP.",
    ),
)
_POPULATION_COLUMNS = (
    _column("period", "year", "Projection year."),
    _column("total_population", "integer", "Projected departmental population."),
    _column(
        "urban_population",
        "integer",
        "Projected municipal-seat population; published through 2045.",
        nullable=True,
    ),
    _column(
        "rural_population",
        "integer",
        "Projected populated-centre and dispersed-rural population; published through 2045.",
        nullable=True,
    ),
)
_CENU_COLUMNS = (
    _column("period", "year", "CENU product period."),
    _column("business_unit_count", "integer", "CENU economic-unit count."),
    _column(
        "business_units_per_1000_people", "decimal", "Economic units per 1,000 projected residents."
    ),
    _column("population_denominator_period", "year", "DANE projection year used as denominator."),
    _column("period_basis", "string", "How the CENU observation period was assigned."),
)
_GEIH_COLUMNS = (
    _column("period", "month", "GEIH monthly period."),
    _column("scope", "string", "Published geographic scope."),
    _column("participation_rate_percent", "decimal", "Tasa Global de Participación."),
    _column("employment_rate_percent", "decimal", "Tasa de Ocupación."),
    _column("unemployment_rate_percent", "decimal", "Tasa de Desocupación."),
)
_SIPSA_COLUMNS = (
    _column("product", "string", "SIPSA product label."),
    _column("group", "string", "SIPSA product group."),
    _column("previous_period", "month", "Previous comparison month."),
    _column("latest_period", "month", "Latest comparison month."),
    _column(
        "median_market_change_percent",
        "decimal",
        "Median month-over-month change across matched markets.",
    ),
    _column("comparable_markets", "integer", "Markets with both monthly observations."),
)


class DaneMarketProfileProvider:
    """Serve bounded DANE aggregates from one immutable release artifact."""

    def __init__(self, path: Path) -> None:
        candidate = Path(path)
        try:
            descriptor = candidate.stat()
        except OSError as error:
            raise ContractViolation(
                "DANE market profile artifact is unavailable.",
                code="DANE_PROFILE_ARTIFACT_UNAVAILABLE",
            ) from error
        if (
            candidate.is_symlink()
            or not candidate.is_file()
            or descriptor.st_size > _MAX_PROFILE_BYTES
        ):
            raise ContractViolation(
                "DANE market profile artifact is invalid.",
                code="DANE_PROFILE_ARTIFACT_INVALID",
            )
        try:
            artifact_bytes = candidate.read_bytes()
            decoded = (
                gzip.decompress(artifact_bytes) if candidate.suffix == ".gz" else artifact_bytes
            )
            if len(decoded) > _MAX_PROFILE_BYTES:
                raise ValueError("decompressed profile exceeds its byte limit")
            payload = json.loads(decoded.decode("utf-8"))
        except (OSError, UnicodeError, ValueError, gzip.BadGzipFile, json.JSONDecodeError) as error:
            raise ContractViolation(
                "DANE market profile artifact is unreadable.",
                code="DANE_PROFILE_ARTIFACT_INVALID",
            ) from error
        if not isinstance(payload, dict):
            raise ContractViolation(
                "DANE market profile artifact must contain an object.",
                code="DANE_PROFILE_ARTIFACT_INVALID",
            )
        self._validate(payload)
        self._payload = payload
        self.artifact_sha256 = hashlib.sha256(artifact_bytes).hexdigest()
        # Trusted configured path is canonicalized once at construction. Capture
        # subsequently refuses descriptor/path changes instead of resolving them.
        self._artifact_path = candidate.resolve(strict=True)
        self.provider_version = str(payload["provider_version"])
        self.geography_version_id = str(payload["geography_version_id"])
        self.source_revision_ids = tuple(
            sorted(str(source["source_revision_id"]) for source in payload["sources"].values())
        )

    def profile_catalog(self, geography, version, as_of, meanings):
        from .profile_capture import profile_catalog

        return profile_catalog(self._payload, self._artifact_path, geography, version, as_of, meanings)

    def profile_snapshot(self, geography, version, selector, groups, meanings):
        from .profile_capture import profile_snapshot

        return profile_snapshot(self._payload, self._artifact_path, geography, version, selector, groups, meanings)

    def profile_proof(self, meanings):
        from .profile_capture import verified_definitions, verify_artifact

        identity = verify_artifact(self._artifact_path)
        verified_definitions(self._payload, meanings)
        return {
            "provider_version": self.provider_version,
            "artifact_sha256": self.artifact_sha256,
            "file_identity": identity,
            "geography_version_id": self.geography_version_id,
            "sources": self._payload["sources"],
        }

    @staticmethod
    def _validate(payload: Mapping[str, Any]) -> None:
        schema_version = payload.get("schema_version")
        if (
            schema_version not in {"1.0", "2.0"}
            or payload.get("access_class") != "PUBLIC"
            or payload.get("raw_or_bronze") is not False
            or not isinstance(payload.get("provider_version"), str)
            or not payload["provider_version"].strip()
            or not isinstance(payload.get("geography_version_id"), str)
            or not payload["geography_version_id"].strip()
        ):
            raise ContractViolation(
                "DANE market profile header is invalid.", code="DANE_PROFILE_ARTIFACT_INVALID"
            )
        sources = payload.get("sources")
        if not isinstance(sources, dict) or not sources or len(sources) > 64:
            raise ContractViolation(
                "DANE market profile source set is invalid.", code="DANE_PROFILE_SOURCE_SET_INVALID"
            )
        if schema_version == "1.0" and set(sources) != _LEGACY_EXPECTED_SOURCES:
            raise ContractViolation(
                "DANE market profile source set is invalid.", code="DANE_PROFILE_SOURCE_SET_INVALID"
            )
        for source in sources.values():
            if (
                not isinstance(source, dict)
                or not isinstance(source.get("source_revision_id"), str)
                or not source["source_revision_id"].strip()
                or not isinstance(source.get("body_sha256"), str)
                or _SHA256.fullmatch(source["body_sha256"]) is None
                or not isinstance(source.get("url"), str)
                or not source["url"].startswith("https://")
                or not isinstance(source.get("retrieved_on"), str)
            ):
                raise ContractViolation(
                    "DANE market profile source evidence is invalid.",
                    code="DANE_PROFILE_SOURCE_EVIDENCE_INVALID",
                )
            try:
                date.fromisoformat(source["retrieved_on"])
            except ValueError as error:
                raise ContractViolation(
                    "DANE market profile source evidence is invalid.",
                    code="DANE_PROFILE_SOURCE_EVIDENCE_INVALID",
                ) from error
        departments = payload.get("departments")
        if (
            not isinstance(departments, dict)
            or len(departments) != 33
            or any(_DEPARTMENT_CODE.fullmatch(str(code)) is None for code in departments)
        ):
            raise ContractViolation(
                "DANE market profile department set is invalid.",
                code="DANE_PROFILE_DEPARTMENT_SET_INVALID",
            )
        national = payload.get("national")
        if not isinstance(national, dict):
            raise ContractViolation(
                "DANE market profile national comparators are invalid.",
                code="DANE_PROFILE_NATIONAL_COVERAGE_INVALID",
            )
        if schema_version == "1.0":
            DaneMarketProfileProvider._validate_legacy_coverage(departments, national)
        else:
            DaneMarketProfileProvider._validate_metric_definitions(
                payload.get("metric_definitions"),
                sources,
                departments,
                payload.get("municipalities"),
                national,
            )

    @staticmethod
    def _validate_legacy_coverage(
        departments: Mapping[str, Any], national: Mapping[str, Any]
    ) -> None:
        for department in departments.values():
            if (
                not isinstance(department, dict)
                or not isinstance(department.get("name"), str)
                or len(department.get("gdp", ())) != 21
                or len(department.get("population", ())) != 33
                or not isinstance(department.get("cenu"), dict)
            ):
                raise ContractViolation(
                    "DANE market profile department coverage is invalid.",
                    code="DANE_PROFILE_DEPARTMENT_COVERAGE_INVALID",
                )
        if (
            not isinstance(national.get("labor_geih"), list)
            or not national["labor_geih"]
            or not isinstance(national.get("sipsa_market_pulse"), dict)
            or not isinstance(national["sipsa_market_pulse"].get("signals"), list)
        ):
            raise ContractViolation(
                "DANE market profile national comparators are invalid.",
                code="DANE_PROFILE_NATIONAL_COVERAGE_INVALID",
            )

    @staticmethod
    def _validate_metric_definitions(
        definitions: Any,
        sources: Mapping[str, Any],
        departments: Mapping[str, Any],
        municipalities: Any,
        national: Mapping[str, Any],
    ) -> None:
        if municipalities is not None and (
            not isinstance(municipalities, dict)
            or not municipalities
            or any(_MUNICIPALITY_CODE.fullmatch(str(code)) is None for code in municipalities)
            or any(
                not isinstance(value, dict) or not isinstance(value.get("name"), str)
                for value in municipalities.values()
            )
        ):
            raise ContractViolation(
                "DANE market profile municipality set is invalid.",
                code="DANE_PROFILE_MUNICIPALITY_SET_INVALID",
            )
        if not isinstance(definitions, list) or not 1 <= len(definitions) <= 64:
            raise ContractViolation(
                "DANE profile metric definitions are invalid.",
                code="DANE_PROFILE_METRIC_DEFINITIONS_INVALID",
            )
        metric_ids: set[str] = set()
        for definition in definitions:
            if not isinstance(definition, dict):
                raise ContractViolation(
                    "DANE profile metric definition is invalid.",
                    code="DANE_PROFILE_METRIC_DEFINITIONS_INVALID",
                )
            metric_id = definition.get("metric_version_id")
            scope = definition.get("scope")
            path = definition.get("data_path")
            columns = definition.get("columns")
            source_keys = definition.get("source_keys")
            warnings = definition.get("warnings")
            required = definition.get("required_coverage", False)
            if (
                not isinstance(metric_id, str)
                or not metric_id.startswith("profile-")
                or metric_id in metric_ids
                or scope not in {"department", "municipality", "national"}
                or not isinstance(path, list)
                or not 1 <= len(path) <= 4
                or any(
                    not isinstance(part, str) or not _SAFE_DATA_KEY.fullmatch(part) for part in path
                )
                or not isinstance(columns, list)
                or not 1 <= len(columns) <= 32
                or not isinstance(source_keys, list)
                or not source_keys
                or any(key not in sources for key in source_keys)
                or not isinstance(warnings, list)
                or any(not isinstance(warning, str) or not warning for warning in warnings)
                or not isinstance(required, bool)
            ):
                raise ContractViolation(
                    "DANE profile metric definition is invalid.",
                    code="DANE_PROFILE_METRIC_DEFINITIONS_INVALID",
                )
            metric_ids.add(metric_id)
            try:
                _dynamic_columns(definition)
            except (KeyError, TypeError, ValueError) as error:
                raise ContractViolation(
                    "DANE profile metric columns are invalid.",
                    code="DANE_PROFILE_METRIC_DEFINITIONS_INVALID",
                ) from error
            if scope == "department":
                roots = departments.values()
            elif scope == "municipality":
                if not isinstance(municipalities, Mapping):
                    raise ContractViolation(
                        "DANE profile municipality metric has no municipality data.",
                        code="DANE_PROFILE_MUNICIPALITY_SET_INVALID",
                    )
                roots = municipalities.values()
            else:
                roots = (national,)
            observed = [_rows_at(root, path) for root in roots if isinstance(root, Mapping)]
            if not any(observed) or (required and any(not rows for rows in observed)):
                raise ContractViolation(
                    "DANE market profile metric coverage is invalid.",
                    code=(
                        "DANE_PROFILE_DEPARTMENT_COVERAGE_INVALID"
                        if scope == "department"
                        else "DANE_PROFILE_MUNICIPALITY_COVERAGE_INVALID"
                        if scope == "municipality"
                        else "DANE_PROFILE_NATIONAL_COVERAGE_INVALID"
                    ),
                )

    def _evidence(self, source_name: str) -> EvidenceRef:
        source = self._payload["sources"][source_name]
        revision = str(source["source_revision_id"])
        observed = datetime.combine(
            date.fromisoformat(str(source["retrieved_on"])), datetime.min.time(), UTC
        )
        return EvidenceRef(
            evidence_id=f"evidence-{source_name.replace('_', '-')}-{source['body_sha256'][:24]}",
            evidence_type="source_revision",
            object_id=revision,
            source_revision_id=revision,
            label=str(source["title"]),
            access_class="PUBLIC",
            as_of=observed,
            uri=str(source["url"]),
        )

    @staticmethod
    def _within_as_of(row: Mapping[str, Any], as_of: date | None) -> bool:
        if as_of is None:
            return True
        period = str(row.get("period") or row.get("latest_period") or "")
        return bool(period) and period[:10] <= as_of.isoformat()[: len(period[:10])]

    def _result(
        self,
        metric_version_id: str,
        rows: Sequence[Mapping[str, Any]],
        columns: Sequence[ColumnContract],
        sources: Sequence[str],
        warnings: Sequence[str],
        geography_code: str,
    ) -> MetricResult:
        public_rows = [dict(row) for row in rows]
        result_digest = canonical_json_hash(
            {
                "provider_version": self.provider_version,
                "metric_version_id": metric_version_id,
                "geography_code": geography_code,
                "rows": public_rows,
            }
        )
        return MetricResult(
            metric_version_id=metric_version_id,
            query_execution_id=f"profile-{result_digest[:32]}",
            columns=list(columns),
            rows=public_rows,
            result_hash=HashRef(hex_digest=result_digest),
            evidence=[self._evidence(name) for name in sources],
            warnings=sorted(set(warnings)),
        )

    def _dynamic_results(
        self,
        geography_data: Mapping[str, Any],
        geography_level: str,
        geography_code: str,
        as_of: date | None,
    ) -> tuple[MetricResult, ...]:
        results: list[MetricResult] = []
        for definition in self._payload["metric_definitions"]:
            if definition["scope"] == "national":
                root = self._payload["national"]
            elif definition["scope"] == geography_level:
                root = geography_data
            else:
                continue
            rows = [
                row
                for row in _rows_at(root, definition["data_path"])
                if self._within_as_of(row, as_of)
            ]
            if not rows:
                continue
            results.append(
                self._result(
                    str(definition["metric_version_id"]),
                    rows,
                    _dynamic_columns(definition),
                    tuple(str(key) for key in definition["source_keys"]),
                    tuple(str(warning) for warning in definition["warnings"]),
                    geography_code,
                )
            )
        return tuple(results)

    def __call__(self, geography: GeographyUnit, as_of: date | None) -> Sequence[MetricResult]:
        if (
            geography.scheme != "DIVIPOLA"
            or geography.geography_version_id != self.geography_version_id
        ):
            return ()
        if self._payload["schema_version"] == "2.0":
            collection = (
                self._payload["departments"]
                if geography.level == "department"
                else self._payload.get("municipalities", {})
                if geography.level == "municipality"
                else {}
            )
            geography_data = (
                collection.get(geography.code) if isinstance(collection, Mapping) else None
            )
            if not isinstance(geography_data, Mapping):
                return ()
            return self._dynamic_results(geography_data, geography.level, geography.code, as_of)
        if geography.level != "department":
            return ()
        department = self._payload["departments"].get(geography.code)
        if not isinstance(department, dict):
            return ()
        gdp = [row for row in department["gdp"] if self._within_as_of(row, as_of)]
        population = [row for row in department["population"] if self._within_as_of(row, as_of)]
        labor = [
            row for row in self._payload["national"]["labor_geih"] if self._within_as_of(row, as_of)
        ]
        sipsa = [
            row
            for row in self._payload["national"]["sipsa_market_pulse"]["signals"]
            if self._within_as_of(row, as_of)
        ]
        results: list[MetricResult] = []
        if gdp:
            results.append(
                self._result(
                    "profile-dane-department-gdp-v1",
                    gdp,
                    _GDP_COLUMNS,
                    ("departmental_gdp",),
                    ("2025pr is preliminary; 2024p is provisional.",),
                    geography.code,
                )
            )
        if population:
            results.append(
                self._result(
                    "profile-dane-department-population-v1",
                    population,
                    _POPULATION_COLUMNS,
                    ("population_projections",),
                    ("Projection series; not an observed census count.",),
                    geography.code,
                )
            )
        if self._within_as_of(department["cenu"], as_of):
            results.append(
                self._result(
                    "profile-dane-department-cenu-v1",
                    (department["cenu"],),
                    _CENU_COLUMNS,
                    ("cenu_business_units", "population_projections"),
                    (
                        "CENU period comes from the 2024 product identity, not a field "
                        "in the endpoint response.",
                    ),
                    geography.code,
                )
            )
        if labor:
            results.append(
                self._result(
                    "profile-dane-national-geih-comparator-v1",
                    labor,
                    _GEIH_COLUMNS,
                    ("labor_geih",),
                    ("National comparator only; it is not a department estimate.",),
                    geography.code,
                )
            )
        if sipsa:
            results.append(
                self._result(
                    "profile-dane-national-sipsa-pulse-v1",
                    sipsa,
                    _SIPSA_COLUMNS,
                    ("sipsa_wholesale",),
                    (
                        "National market pulse; not a department estimate.",
                        str(self._payload["national"]["sipsa_market_pulse"]["unit_caveat"]),
                    ),
                    geography.code,
                )
            )
        return tuple(results)


__all__ = ["DaneMarketProfileProvider"]
