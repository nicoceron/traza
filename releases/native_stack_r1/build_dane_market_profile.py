#!/usr/bin/env python3
"""Build the compact, source-pinned DANE territory profile release artifact.

The source workbooks remain outside Git.  This builder reads operator-supplied
official DANE downloads and emits only public aggregate observations needed by
the read-only territory profile.  It never embeds workbook rows wholesale.
"""

from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import math
import re
import statistics
import unicodedata
from collections import defaultdict
from datetime import date, datetime
from pathlib import Path
from typing import Any

import fastexcel

SCHEMA_VERSION = "2.0"
PROVIDER_VERSION = "dane-decision-backbone-2026-09-04-v2"
GEOGRAPHY_VERSION_ID = "divipola-observed-2024-12-30"

SOURCE_SPECS = {
    "departmental_gdp": {
        "source_system_id": "dane-departmental-gdp",
        "title": "PIB departamental, total por departamento, 2005-2025pr",
        "url": "https://www.dane.gov.co/files/operaciones/PIB/anex-PIBDep-TotalDep-2025pr.xlsx",
    },
    "departmental_gdp_activity": {
        "source_system_id": "dane-departmental-gdp",
        "title": "PIB departamental por actividad económica, 2005-2025pr",
        "url": "https://www.dane.gov.co/files/operaciones/PIB/anex-PIBDep-Activecono-2025pr.xlsx",
    },
    "municipal_value_added": {
        "source_system_id": "dane-departmental-gdp",
        "title": "Valor agregado municipal, 2011-2024p",
        "url": "https://www.dane.gov.co/files/operaciones/PIB/anex-PIBDep-ValorAgreMuni-2011-2024p.xlsx",
    },
    "population_projections": {
        "source_system_id": "dane-population-projections",
        "title": "Proyecciones de población departamental por área, 2018-2050",
        "url": "https://www.dane.gov.co/files/censo2018/proyecciones-de-poblacion/Departamental/PPED-AreaDep-2018-2050_VP.xlsx",
    },
    "labor_geih": {
        "source_system_id": "dane-geih-current",
        "title": "GEIH, series mensuales de mercado laboral, total nacional",
        "url": "https://www.dane.gov.co/files/operaciones/GEIH/anex-GEIH-jul2026.xlsx",
    },
    "sipsa_wholesale": {
        "source_system_id": "dane-sipsa",
        "title": "SIPSA, serie histórica mensual de precios mayoristas, 2025",
        "url": "https://www.dane.gov.co/files/operaciones/SIPSA/anex-SIPSA-SerieHistoricaMayorista-2025.xlsx",
    },
    "cenu_business_units": {
        "source_system_id": "dane-cenu-public-rest",
        "title": "CENU, unidades económicas por departamento",
        "url": "https://censoeconomiconacionalurbano.dane.gov.co/backend/api/v1/structural/map-count-departments",
    },
    "departmental_poverty": {
        "source_system_id": "dane-departmental-poverty",
        "title": "Pobreza monetaria departamental, 2021-2025",
        "url": "https://www.dane.gov.co/files/operaciones/PM/anex-PMDepartamental-2025.xlsx",
    },
    "ipc_snapshot": {
        "source_system_id": "dane-ipc",
        "title": "IPC, anexo nacional y por divisiones, julio de 2026",
        "url": "https://www.dane.gov.co/files/operaciones/IPC/jul2026/anex-IPC-jul2026.xlsx",
    },
    "ipc_city_series": {
        "source_system_id": "dane-ipc",
        "title": "IPC, variación mensual según ciudades, 2017-julio de 2026",
        "url": "https://www.dane.gov.co/files/operaciones/IPC/jul2026/anex-IPC-CiudadesMensuales-jul2026.xlsx",
    },
}

ACTIVITY_CODES = (
    "A",
    "B",
    "C",
    "D+E",
    "F",
    "G+H+I",
    "J",
    "K",
    "L",
    "M+N",
    "O+P+Q",
    "R+S+T",
)

IPC_CITY_CODES = {
    "medellin": "05001",
    "barranquilla": "08001",
    "bogota d c": "11001",
    "cartagena": "13001",
    "tunja": "15001",
    "manizales": "17001",
    "florencia": "18001",
    "popayan": "19001",
    "valledupar": "20001",
    "monteria": "23001",
    "quibdo": "27001",
    "neiva": "41001",
    "riohacha": "44001",
    "santa marta": "47001",
    "villavicencio": "50001",
    "pasto": "52001",
    "cucuta": "54001",
    "armenia": "63001",
    "pereira": "66001",
    "bucaramanga": "68001",
    "sincelejo": "70001",
    "ibague": "73001",
    "cali": "76001",
    "san andres": "88001",
}

MONTHS = {
    "ene": 1,
    "feb": 2,
    "mar": 3,
    "abr": 4,
    "may": 5,
    "jun": 6,
    "jul": 7,
    "ago": 8,
    "sep": 9,
    "oct": 10,
    "nov": 11,
    "dic": 12,
}


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _source(name: str, path: Path, retrieved_on: str) -> dict[str, Any]:
    digest = _sha256(path)
    return {
        **SOURCE_SPECS[name],
        "source_revision_id": f"revision-{name.replace('_', '-')}-{digest[:24]}",
        "body_sha256": digest,
        "retrieved_on": retrieved_on,
    }


def _rows(path: Path, sheet: str) -> list[list[Any]]:
    workbook = fastexcel.read_excel(path)
    if sheet not in workbook.sheet_names:
        raise ValueError(f"required sheet missing: {sheet}")
    table = workbook.load_sheet(
        sheet,
        header_row=None,
        dtype_coercion="coerce",
        eager=True,
    )
    return [list(row.values()) for row in table.to_pylist()]


def _text(value: Any) -> str:
    return "" if value is None else str(value).strip()


def _norm(value: Any) -> str:
    text = unicodedata.normalize("NFKD", _text(value)).encode("ascii", "ignore").decode()
    return " ".join(text.casefold().replace("*", "").split())


def _name_key(value: Any) -> str:
    return " ".join(re.sub(r"[^a-z0-9]+", " ", _norm(value)).split())


def _code(value: Any) -> str | None:
    text = _text(value)
    if text.endswith(".0"):
        text = text[:-2]
    return text.zfill(2) if text.isdigit() and len(text) <= 2 else None


def _number(value: Any, *, digits: int | None = None) -> float | int:
    number = float(value)
    if not math.isfinite(number):
        raise ValueError("non-finite numeric observation")
    if digits is not None:
        return round(number, digits)
    return int(number) if number.is_integer() else number


def _year(value: Any) -> int | None:
    text = _text(value).casefold().removesuffix("pr").removesuffix("p")
    try:
        candidate = int(float(text))
    except ValueError:
        return None
    return candidate if 1900 <= candidate <= 2100 else None


def _find_header(rows: list[list[Any]], predicate: Any) -> int:
    for index, row in enumerate(rows):
        if predicate(row):
            return index
    raise ValueError("required workbook header was not found")


def _gdp(path: Path) -> tuple[dict[str, str], dict[str, list[dict[str, Any]]]]:
    current_rows = _rows(path, "Cuadro 1")
    real_rows = _rows(path, "Cuadro 2")
    capita_rows = _rows(path, "Cuadro 3")

    current_header = _find_header(
        current_rows, lambda row: _norm(row[0]) == "codigo departamento (divipola)"
    )
    real_header = _find_header(
        real_rows, lambda row: _norm(row[0]) == "codigo departamento (divipola)"
    )
    capita_header = _find_header(
        capita_rows, lambda row: _norm(row[0]) == "codigo departamento (divipola)"
    )

    current_years = {
        index: year
        for index, value in enumerate(current_rows[current_header])
        if (year := _year(value)) and 2 <= index <= 22
    }
    real_years = {
        index: year
        for index, value in enumerate(real_rows[real_header])
        if (year := _year(value)) and 2 <= index <= 22
    }
    growth_years = {
        index: year
        for index, value in enumerate(real_rows[real_header])
        if (year := _year(value)) and 26 <= index <= 45
    }
    capita_years = {
        index: year
        for index, value in enumerate(capita_rows[capita_header])
        if (year := _year(value)) and 2 <= index <= 22
    }
    if sorted(current_years.values()) != list(range(2005, 2026)):
        raise ValueError("GDP current-price year range changed")
    if sorted(real_years.values()) != list(range(2005, 2026)):
        raise ValueError("GDP chained-volume year range changed")
    if sorted(growth_years.values()) != list(range(2006, 2026)):
        raise ValueError("GDP growth year range changed")
    if sorted(capita_years.values()) != list(range(2005, 2026)):
        raise ValueError("GDP per-capita year range changed")

    names: dict[str, str] = {}
    series: dict[str, dict[int, dict[str, Any]]] = defaultdict(dict)

    def ingest(
        rows: list[list[Any]],
        header: int,
        columns: dict[int, int],
        field: str,
        digits: int,
    ) -> None:
        for row in rows[header + 1 :]:
            code = _code(row[0] if row else None)
            if code is None:
                continue
            name = _text(row[1])
            if not name:
                continue
            names.setdefault(code, name)
            for index, year in columns.items():
                if index < len(row) and row[index] not in (None, ""):
                    series[code].setdefault(year, {"period": str(year)})[field] = _number(
                        row[index], digits=digits
                    )

    ingest(current_rows, current_header, current_years, "current_price_cop_billions", 3)
    ingest(real_rows, real_header, real_years, "chained_volume_cop_billions", 3)
    ingest(real_rows, real_header, growth_years, "annual_real_growth_percent", 3)
    ingest(capita_rows, capita_header, capita_years, "current_price_per_capita_cop", 0)

    result = {code: [values[year] for year in sorted(values)] for code, values in series.items()}
    if len(result) != 33 or any(len(rows) != 21 for rows in result.values()):
        raise ValueError("GDP departmental coverage changed")
    return names, result


def _gdp_activity(
    path: Path, total_gdp: dict[str, list[dict[str, Any]]]
) -> dict[str, list[dict[str, Any]]]:
    current_rows = _rows(path, "Cuadro 1")
    real_rows = _rows(path, "Cuadro 2")
    current_headers = [
        index
        for index, row in enumerate(current_rows)
        if row and _norm(row[0]) == "codigo departamento (divipola)"
    ]
    real_headers = [
        index
        for index, row in enumerate(real_rows)
        if row and _norm(row[0]) == "codigo departamento (divipola)"
    ]
    if len(current_headers) != 15 or current_headers != real_headers:
        raise ValueError("GDP activity block structure changed")

    totals = {
        (code, int(row["period"])): float(row["current_price_cop_billions"])
        for code, rows in total_gdp.items()
        for row in rows
    }
    observations: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for ordinal, (current_header, activity_code) in enumerate(
        zip(current_headers[:12], ACTIVITY_CODES, strict=True)
    ):
        real_header = real_headers[ordinal]
        title = next(
            (
                _text(current_rows[index][0]).splitlines()[0].strip()
                for index in range(current_header - 1, max(-1, current_header - 8), -1)
                if current_rows[index] and _text(current_rows[index][0])
            ),
            "",
        )
        if not title:
            raise ValueError("GDP activity title is missing")
        real_by_code = {
            code: row
            for row in real_rows[real_header + 1 : real_header + 35]
            if (code := _code(row[0] if row else None)) is not None
        }
        block_codes: set[str] = set()
        for row in current_rows[current_header + 1 : current_header + 35]:
            code = _code(row[0] if row else None)
            if code is None:
                continue
            block_codes.add(code)
            real_row = real_by_code.get(code)
            if real_row is None:
                raise ValueError("GDP activity current and volume rows do not reconcile")
            previous_real: float | None = None
            for offset, year in enumerate(range(2005, 2026), start=2):
                current_value = float(row[offset])
                real_value = float(real_row[offset])
                total = totals[(code, year)]
                observation: dict[str, Any] = {
                    "period": str(year),
                    "activity_code": activity_code,
                    "activity_name": title,
                    "current_price_cop_billions": _number(current_value, digits=3),
                    "chained_volume_cop_billions": _number(real_value, digits=3),
                    "department_gdp_share_percent": round(current_value / total * 100, 3),
                }
                if previous_real not in (None, 0):
                    observation["annual_real_growth_percent"] = round(
                        (real_value / previous_real - 1) * 100, 3
                    )
                observations[code].append(observation)
                previous_real = real_value
        if block_codes != set(total_gdp):
            raise ValueError("GDP activity department coverage changed")
    if set(observations) != set(total_gdp) or any(
        len(rows) != 12 * 21 for rows in observations.values()
    ):
        raise ValueError("GDP activity observation coverage changed")
    return dict(observations)


def _municipal_value_added(
    path: Path, canonical_municipalities: dict[str, dict[str, str]]
) -> dict[str, dict[str, Any]]:
    series_rows = _rows(path, "Cuadro 1")
    latest_rows = _rows(path, "Cuadro 15")
    series_header = _find_header(series_rows, lambda row: _norm(row[0]) == "codigo municipio")
    latest_header = _find_header(latest_rows, lambda row: _norm(row[0]) == "codigo municipio")
    years = {
        index: year
        for index, value in enumerate(series_rows[series_header])
        if (year := _year(value)) and 2011 <= year <= 2024
    }
    if sorted(years.values()) != list(range(2011, 2025)):
        raise ValueError("municipal value-added year range changed")
    latest: dict[str, dict[str, Any]] = {}
    for row in latest_rows[latest_header + 1 :]:
        code = _text(row[0] if row else None).removesuffix(".0").zfill(5)
        if code not in canonical_municipalities or len(row) < 9:
            continue
        latest[code] = {
            "primary_activity_cop_billions": _number(row[4], digits=3),
            "secondary_activity_cop_billions": _number(row[5], digits=3),
            "tertiary_activity_cop_billions": _number(row[6], digits=3),
            "department_value_added_share_percent": _number(row[8], digits=3),
        }
    municipalities: dict[str, dict[str, Any]] = {}
    for row in series_rows[series_header + 1 :]:
        code = _text(row[0] if row else None).removesuffix(".0").zfill(5)
        canonical = canonical_municipalities.get(code)
        if canonical is None or len(row) <= max(years):
            continue
        if not _text(row[1]):
            raise ValueError("municipal value-added source label is missing")
        observations = []
        for index, year in years.items():
            if row[index] in (None, ""):
                continue
            observation = {
                "period": str(year),
                "current_price_cop_billions": _number(row[index], digits=3),
            }
            if year == 2024:
                observation.update(latest.get(code, {}))
            observations.append(observation)
        municipalities[code] = {
            "name": canonical["name"],
            "department_code": canonical["department_code"],
            "value_added": observations,
        }
    if set(municipalities) != set(canonical_municipalities) or any(
        len(value["value_added"]) != 14 for value in municipalities.values()
    ):
        raise ValueError("municipal value-added coverage changed")
    if set(latest) != set(canonical_municipalities):
        raise ValueError("municipal value-added activity coverage changed")
    return municipalities


def _named_department_series(
    path: Path,
    sheet: str,
    field: str,
    canonical_by_name: dict[str, str],
) -> dict[str, dict[int, Any]]:
    rows = _rows(path, sheet)
    header = _find_header(
        rows,
        lambda row: (
            len(row) >= 6 and [_year(value) for value in row[1:6]] == list(range(2021, 2026))
        ),
    )
    years = {index: _year(value) for index, value in enumerate(rows[header]) if _year(value)}
    result: dict[str, dict[int, Any]] = {}
    for row in rows[header + 1 :]:
        normalized = _name_key(row[0] if row else None)
        code = canonical_by_name.get(normalized)
        if code is None:
            if normalized == "total nacional":
                break
            continue
        result[code] = {
            year: _number(
                row[index],
                digits=3 if field == "gini" else 0 if field == "per_capita_income_cop" else 1,
            )
            for index, year in years.items()
            if year is not None and index < len(row) and row[index] not in (None, "")
        }
    if len(result) != 24 or any(
        set(values) != set(range(2021, 2026)) for values in result.values()
    ):
        raise ValueError(f"departmental poverty coverage changed for {sheet}")
    return result


def _poverty(path: Path, canonical_by_name: dict[str, str]) -> dict[str, list[dict[str, Any]]]:
    fields = {
        "monetary_poverty_percent": _named_department_series(
            path, "Pobreza Monetaria Act.Met.", "monetary_poverty_percent", canonical_by_name
        ),
        "extreme_poverty_percent": _named_department_series(
            path, "Pobreza Extrema Act.Met.", "extreme_poverty_percent", canonical_by_name
        ),
        "gini": _named_department_series(path, "Gini", "gini", canonical_by_name),
        "per_capita_income_cop": _named_department_series(
            path, "Ingpc Act.Met.", "per_capita_income_cop", canonical_by_name
        ),
    }
    codes = set(next(iter(fields.values())))
    if any(set(series) != codes for series in fields.values()):
        raise ValueError("departmental poverty sheets do not reconcile")
    return {
        code: [
            {
                "period": str(year),
                **{field: values[code][year] for field, values in fields.items()},
            }
            for year in range(2021, 2026)
        ]
        for code in sorted(codes)
    }


def _ipc_city_series(path: Path) -> tuple[list[dict[str, Any]], dict[str, list[dict[str, Any]]]]:
    rows = _rows(path, "VarCiudades")
    national: list[dict[str, Any]] = []
    city_rows: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for index, row in enumerate(rows):
        title = _norm(row[0] if row else None)
        match = re.fullmatch(r"variaciones mensuales (20[0-9]{2})", title)
        if match is None:
            continue
        year = int(match.group(1))
        if index + 1 >= len(rows):
            raise ValueError("IPC city month header is missing")
        month_header = rows[index + 1]
        months = {
            column: month
            for column, value in enumerate(month_header)
            if (month := MONTHS.get(_norm(value)[:3])) is not None
        }
        cursor = index + 2
        while cursor < len(rows):
            candidate = rows[cursor]
            label = _text(candidate[0] if candidate else None)
            normalized = _name_key(label)
            if not label or normalized.startswith("variaciones mensuales"):
                break
            target = (
                national
                if normalized == "total ipc"
                else city_rows[IPC_CITY_CODES[normalized]]
                if normalized in IPC_CITY_CODES
                else None
            )
            if target is not None:
                for column, month in months.items():
                    if column < len(candidate) and candidate[column] not in (None, ""):
                        target.append(
                            {
                                "period": f"{year:04d}-{month:02d}",
                                "monthly_variation_percent": _number(candidate[column], digits=2),
                            }
                        )
            cursor += 1
    if not national or national[-1]["period"] != "2026-07" or len(city_rows) != len(IPC_CITY_CODES):
        raise ValueError("IPC city series coverage changed")
    for rows_for_city in city_rows.values():
        rows_for_city.sort(key=lambda item: item["period"])
    national.sort(key=lambda item: item["period"])
    return national, dict(city_rows)


def _ipc_snapshot(path: Path) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    summary_rows = _rows(path, "1")
    summary = next((row for row in summary_rows if _year(row[0] if row else None) == 2026), None)
    if summary is None or len(summary) < 4:
        raise ValueError("IPC national summary changed")
    snapshot = {
        "period": "2026-07",
        "monthly_variation_percent": _number(summary[1], digits=2),
        "year_to_date_variation_percent": _number(summary[2], digits=2),
        "annual_variation_percent": _number(summary[3], digits=2),
    }
    division_rows = _rows(path, "2")
    header = _find_header(division_rows, lambda row: _norm(row[0]) == "divisiones")
    divisions: list[dict[str, Any]] = []
    for row in division_rows[header + 2 :]:
        name = _text(row[0] if row else None)
        if _norm(name).startswith("total"):
            break
        if not name or len(row) < 8 or row[1] in (None, ""):
            continue
        divisions.append(
            {
                "period": "2026-07",
                "division": name,
                "weight_percent": _number(row[1], digits=2),
                "monthly_variation_percent": _number(row[2], digits=2),
                "year_to_date_variation_percent": _number(row[3], digits=2),
                "annual_variation_percent": _number(row[4], digits=2),
                "annual_contribution_points": _number(row[7], digits=2),
            }
        )
    if len(divisions) != 12:
        raise ValueError("IPC division coverage changed")
    return snapshot, divisions


def _population(path: Path) -> tuple[dict[str, str], dict[str, list[dict[str, Any]]]]:
    rows = _rows(path, "PobDepartamentalxÁrea")
    header = _find_header(
        rows,
        lambda row: (
            [_norm(value) for value in row[:5]]
            == ["dp", "dpnom", "ano", "area geografica", "total"]
        ),
    )
    names: dict[str, str] = {}
    series: dict[str, dict[int, dict[str, Any]]] = defaultdict(dict)
    area_fields = {
        "cabecera municipal": "urban_population",
        "centros poblados y rural disperso": "rural_population",
        "total": "total_population",
    }
    for row in rows[header + 1 :]:
        if len(row) < 5:
            continue
        code = _code(row[0])
        year = _year(row[2])
        field = area_fields.get(_norm(row[3]))
        if code is None or year is None or field is None or row[4] in (None, ""):
            continue
        names.setdefault(code, _text(row[1]))
        series[code].setdefault(year, {"period": str(year)})[field] = _number(row[4])
    result = {code: [values[year] for year in sorted(values)] for code, values in series.items()}
    if len(result) != 33 or any(len(items) != 33 for items in result.values()):
        raise ValueError("population departmental coverage changed")
    for items in result.values():
        for item in items:
            if "total_population" not in item:
                raise ValueError("population total coverage is incomplete")
            # The official area workbook stops its urban/rural split at 2045,
            # while the departmental total continues through 2050.
            if int(item["period"]) <= 2045 and not {
                "urban_population",
                "rural_population",
            }.issubset(item):
                raise ValueError("population area coverage is incomplete")
    return names, result


def _geih(path: Path) -> list[dict[str, Any]]:
    rows = _rows(path, "Total nacional")
    year_row = _find_header(rows, lambda row: _norm(row[0]) == "concepto" and _year(row[1]) == 2001)
    month_row = year_row + 1
    section_end = next(
        (
            index
            for index in range(month_row + 1, len(rows))
            if _norm(rows[index][0] if rows[index] else None) == "total cabeceras"
        ),
        len(rows),
    )
    indicators: dict[str, list[Any]] = {}
    wanted = {
        "tasa global de participacion (tgp)": "participation_rate_percent",
        "tasa de ocupacion (to)": "employment_rate_percent",
        "tasa de desocupacion (td)": "unemployment_rate_percent",
    }
    for row in rows[month_row + 1 : section_end]:
        field = wanted.get(_norm(row[0] if row else None))
        if field:
            indicators[field] = row
    if set(indicators) != set(wanted.values()):
        raise ValueError("GEIH indicator rows changed")

    periods: dict[int, str] = {}
    current_year: int | None = None
    for index in range(1, min(len(rows[year_row]), len(rows[month_row]))):
        current_year = _year(rows[year_row][index]) or current_year
        month = MONTHS.get(_norm(rows[month_row][index])[:3])
        if current_year and month:
            periods[index] = f"{current_year:04d}-{month:02d}"

    result: list[dict[str, Any]] = []
    for index, period in periods.items():
        row: dict[str, Any] = {"period": period, "scope": "Colombia"}
        for field, values in indicators.items():
            if index >= len(values) or values[index] in (None, ""):
                break
            row[field] = _number(values[index], digits=3)
        else:
            result.append(row)
    if not result or result[-1]["period"] != "2026-07":
        raise ValueError("GEIH latest complete month changed")
    return result


def _sipsa(path: Path) -> dict[str, Any]:
    rows = _rows(path, "2025")
    header = _find_header(
        rows, lambda row: [_norm(value) for value in row[:3]] == ["fecha", "grupo", "producto"]
    )
    observations: dict[tuple[str, str, str], float] = {}
    product_groups: dict[str, str] = {}
    periods: set[str] = set()
    for row in rows[header + 1 :]:
        if len(row) < 6:
            continue
        raw_period, group, product, _cpc, market, raw_price = row[:6]
        if raw_price in (None, "") or not _text(product) or not _text(market):
            continue
        try:
            period = datetime.fromisoformat(_text(raw_period)).date().replace(day=1).isoformat()
            price = float(raw_price)
        except (TypeError, ValueError):
            continue
        if not math.isfinite(price) or price <= 0:
            continue
        periods.add(period)
        product_groups.setdefault(_text(product), _text(group))
        observations[(period, _text(product), _text(market))] = price
    ordered_periods = sorted(periods)
    if ordered_periods[-2:] != ["2025-11-01", "2025-12-01"]:
        raise ValueError("SIPSA comparison months changed")
    previous, latest = ordered_periods[-2:]
    changes: dict[str, list[float]] = defaultdict(list)
    for (period, product, market), price in observations.items():
        if period != latest:
            continue
        prior = observations.get((previous, product, market))
        if prior:
            changes[product].append((price / prior - 1) * 100)
    candidates = [
        {
            "product": product,
            "group": product_groups[product],
            "median_market_change_percent": round(statistics.median(values), 2),
            "comparable_markets": len(values),
            "previous_period": previous[:7],
            "latest_period": latest[:7],
        }
        for product, values in changes.items()
        if len(values) >= 5
    ]
    candidates.sort(key=lambda item: (item["median_market_change_percent"], item["product"]))
    signals = [*candidates[:6], *candidates[-6:]]
    signals.sort(key=lambda item: (-item["median_market_change_percent"], item["product"]))
    return {
        "method": "median of same-product, same-market month-over-month changes; unweighted",
        "latest_period": latest[:7],
        "latest_observation_count": sum(1 for key in observations if key[0] == latest),
        "comparable_product_count": len(candidates),
        "signals": signals,
        "unit_caveat": (
            "Only percentage changes are compared. Absolute prices have "
            "product-specific kg, litre, or unit bases in the source workbook."
        ),
    }


def _cenu(path: Path) -> dict[str, dict[str, Any]]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    departments = payload.get("departments") if isinstance(payload, dict) else None
    if not isinstance(departments, list):
        raise ValueError("CENU department response changed")
    result: dict[str, dict[str, Any]] = {}
    for row in departments:
        if not isinstance(row, dict):
            continue
        code = _code(row.get("dpto_id"))
        value = row.get("total_unidades_economicas")
        if code and value not in (None, ""):
            result[code] = {
                "period": "2024",
                "business_unit_count": _number(value),
                "period_basis": (
                    "CENU 2024 product identity; the endpoint response does not carry "
                    "a period field"
                ),
            }
    if len(result) != 33:
        raise ValueError("CENU departmental coverage changed")
    return result


def _metric_definitions() -> list[dict[str, Any]]:
    def column(
        name: str, logical_type: str, description: str, *, nullable: bool = False
    ) -> dict[str, Any]:
        return {
            "name": name,
            "logical_type": logical_type,
            "description": description,
            "nullable": nullable,
        }

    return [
        {
            "metric_version_id": "profile-dane-department-gdp-v2",
            "scope": "department",
            "data_path": ["gdp"],
            "required_coverage": True,
            "source_keys": ["departmental_gdp"],
            "warnings": ["2025pr is preliminary; 2024p is provisional."],
            "columns": [
                column("period", "year", "DANE publication year."),
                column(
                    "current_price_cop_billions",
                    "decimal",
                    "Departmental GDP at current prices, COP billions.",
                ),
                column(
                    "chained_volume_cop_billions",
                    "decimal",
                    "Departmental chained-volume GDP, COP billions.",
                ),
                column(
                    "annual_real_growth_percent",
                    "decimal",
                    "Annual chained-volume growth, percent.",
                    nullable=True,
                ),
                column(
                    "current_price_per_capita_cop",
                    "decimal",
                    "Departmental GDP per capita at current prices, COP.",
                ),
            ],
        },
        {
            "metric_version_id": "profile-dane-department-gdp-activity-v1",
            "scope": "department",
            "data_path": ["gdp_by_activity"],
            "required_coverage": True,
            "source_keys": ["departmental_gdp_activity", "departmental_gdp"],
            "warnings": [
                "Activity groups follow the DANE 12-group CIIU Rev. 4 A.C. publication.",
                "2025pr is preliminary; 2024p is provisional.",
            ],
            "columns": [
                column("period", "year", "DANE publication year."),
                column(
                    "activity_code",
                    "string",
                    "Owned code for the published 12-group activity order.",
                ),
                column("activity_name", "string", "DANE activity-group label."),
                column(
                    "current_price_cop_billions",
                    "decimal",
                    "Activity value added at current prices, COP billions.",
                ),
                column(
                    "chained_volume_cop_billions",
                    "decimal",
                    "Activity chained-volume value added, COP billions.",
                ),
                column(
                    "annual_real_growth_percent",
                    "decimal",
                    "Annual real activity growth, percent.",
                    nullable=True,
                ),
                column(
                    "department_gdp_share_percent",
                    "decimal",
                    "Activity current-price value as a share of departmental GDP.",
                ),
            ],
        },
        {
            "metric_version_id": "profile-dane-department-population-v2",
            "scope": "department",
            "data_path": ["population"],
            "required_coverage": True,
            "source_keys": ["population_projections"],
            "warnings": ["Projection series; not an observed census count."],
            "columns": [
                column("period", "year", "Projection year."),
                column("total_population", "integer", "Projected departmental population."),
                column(
                    "urban_population",
                    "integer",
                    "Projected municipal-seat population through 2045.",
                    nullable=True,
                ),
                column(
                    "rural_population",
                    "integer",
                    "Projected populated-centre and dispersed-rural population through 2045.",
                    nullable=True,
                ),
            ],
        },
        {
            "metric_version_id": "profile-dane-department-cenu-v2",
            "scope": "department",
            "data_path": ["cenu"],
            "required_coverage": True,
            "source_keys": ["cenu_business_units", "population_projections"],
            "warnings": [
                "CENU period comes from the 2024 product identity, not a field "
                "in the endpoint response."
            ],
            "columns": [
                column("period", "year", "CENU product period."),
                column("business_unit_count", "integer", "CENU economic-unit count."),
                column(
                    "business_units_per_1000_people",
                    "decimal",
                    "Economic units per 1,000 projected residents.",
                ),
                column(
                    "population_denominator_period",
                    "year",
                    "DANE projection year used as denominator.",
                ),
                column("period_basis", "string", "How the CENU observation period was assigned."),
            ],
        },
        {
            "metric_version_id": "profile-dane-department-poverty-v1",
            "scope": "department",
            "data_path": ["poverty"],
            "required_coverage": False,
            "source_keys": ["departmental_poverty"],
            "warnings": [
                "Official coverage is 23 departments plus Bogota D.C.; nine "
                "departments have no published estimate."
            ],
            "columns": [
                column("period", "year", "Reference year."),
                column("monetary_poverty_percent", "decimal", "Monetary poverty incidence."),
                column("extreme_poverty_percent", "decimal", "Extreme monetary poverty incidence."),
                column("gini", "decimal", "Gini coefficient."),
                column(
                    "per_capita_income_cop",
                    "decimal",
                    "Per-capita income of the spending unit, current COP.",
                ),
            ],
        },
        {
            "metric_version_id": "profile-dane-department-capital-ipc-v1",
            "scope": "department",
            "data_path": ["capital_city_ipc"],
            "required_coverage": False,
            "source_keys": ["ipc_city_series"],
            "warnings": ["Capital-city comparator only; it is not a department-wide IPC estimate."],
            "columns": [
                column("period", "month", "IPC reference month."),
                column(
                    "monthly_variation_percent",
                    "decimal",
                    "Monthly IPC variation for the published city.",
                ),
                column("city_name", "string", "Published city represented by the comparator."),
                column("municipality_code", "string", "Reviewed DIVIPOLA municipality code."),
            ],
        },
        {
            "metric_version_id": "profile-dane-municipality-value-added-v1",
            "scope": "municipality",
            "data_path": ["value_added"],
            "required_coverage": True,
            "source_keys": ["municipal_value_added"],
            "warnings": [
                "Municipal value added is a current-price estimate and is not departmental GDP."
            ],
            "columns": [
                column("period", "year", "Reference year."),
                column(
                    "current_price_cop_billions",
                    "decimal",
                    "Municipal value added at current prices, COP billions.",
                ),
                column(
                    "primary_activity_cop_billions",
                    "decimal",
                    "Primary-activity value added in 2024p.",
                    nullable=True,
                ),
                column(
                    "secondary_activity_cop_billions",
                    "decimal",
                    "Secondary-activity value added in 2024p.",
                    nullable=True,
                ),
                column(
                    "tertiary_activity_cop_billions",
                    "decimal",
                    "Tertiary-activity value added in 2024p.",
                    nullable=True,
                ),
                column(
                    "department_value_added_share_percent",
                    "decimal",
                    "Municipality share of departmental value added in 2024p.",
                    nullable=True,
                ),
            ],
        },
        {
            "metric_version_id": "profile-dane-municipality-ipc-v1",
            "scope": "municipality",
            "data_path": ["ipc"],
            "required_coverage": False,
            "source_keys": ["ipc_city_series"],
            "warnings": [
                "Available only for cities explicitly published in the DANE IPC city series."
            ],
            "columns": [
                column("period", "month", "IPC reference month."),
                column(
                    "monthly_variation_percent", "decimal", "Monthly IPC variation for the city."
                ),
            ],
        },
        {
            "metric_version_id": "profile-dane-national-geih-comparator-v2",
            "scope": "national",
            "data_path": ["labor_geih"],
            "required_coverage": True,
            "source_keys": ["labor_geih"],
            "warnings": [
                "National comparator only; it is not a department or municipality estimate."
            ],
            "columns": [
                column("period", "month", "GEIH monthly period."),
                column("scope", "string", "Published geographic scope."),
                column("participation_rate_percent", "decimal", "Tasa Global de Participacion."),
                column("employment_rate_percent", "decimal", "Tasa de Ocupacion."),
                column("unemployment_rate_percent", "decimal", "Tasa de Desocupacion."),
            ],
        },
        {
            "metric_version_id": "profile-dane-national-ipc-series-v1",
            "scope": "national",
            "data_path": ["ipc_monthly"],
            "required_coverage": True,
            "source_keys": ["ipc_city_series"],
            "warnings": ["Monthly variations are not additive across months."],
            "columns": [
                column("period", "month", "IPC reference month."),
                column("monthly_variation_percent", "decimal", "National monthly IPC variation."),
            ],
        },
        {
            "metric_version_id": "profile-dane-national-ipc-snapshot-v1",
            "scope": "national",
            "data_path": ["ipc_snapshot"],
            "required_coverage": True,
            "source_keys": ["ipc_snapshot"],
            "warnings": ["This snapshot reflects the July 2026 publication revision."],
            "columns": [
                column("period", "month", "IPC reference month."),
                column("monthly_variation_percent", "decimal", "National monthly IPC variation."),
                column(
                    "year_to_date_variation_percent",
                    "decimal",
                    "National year-to-date IPC variation.",
                ),
                column(
                    "annual_variation_percent", "decimal", "National twelve-month IPC variation."
                ),
            ],
        },
        {
            "metric_version_id": "profile-dane-national-ipc-divisions-v1",
            "scope": "national",
            "data_path": ["ipc_divisions"],
            "required_coverage": True,
            "source_keys": ["ipc_snapshot"],
            "warnings": ["Division contributions and variations follow the July 2026 publication."],
            "columns": [
                column("period", "month", "IPC reference month."),
                column("division", "string", "COICOP-based expenditure division."),
                column("weight_percent", "decimal", "Division weight in total IPC."),
                column("monthly_variation_percent", "decimal", "Monthly division variation."),
                column(
                    "year_to_date_variation_percent", "decimal", "Year-to-date division variation."
                ),
                column("annual_variation_percent", "decimal", "Twelve-month division variation."),
                column(
                    "annual_contribution_points",
                    "decimal",
                    "Contribution to annual total IPC in percentage points.",
                ),
            ],
        },
        {
            "metric_version_id": "profile-dane-national-sipsa-pulse-v2",
            "scope": "national",
            "data_path": ["sipsa_market_pulse", "signals"],
            "required_coverage": True,
            "source_keys": ["sipsa_wholesale"],
            "warnings": [
                "National market pulse; not a territorial estimate or an "
                "official national price index."
            ],
            "columns": [
                column("product", "string", "SIPSA product label."),
                column("group", "string", "SIPSA product group."),
                column("previous_period", "month", "Previous comparison month."),
                column("latest_period", "month", "Latest comparison month."),
                column(
                    "median_market_change_percent",
                    "decimal",
                    "Median month-over-month change across matched markets.",
                ),
                column("comparable_markets", "integer", "Markets with both monthly observations."),
            ],
        },
    ]


def build(args: argparse.Namespace) -> dict[str, Any]:
    sources = {
        name: _source(name, Path(getattr(args, name)), args.retrieved_on) for name in SOURCE_SPECS
    }
    gdp_names, gdp = _gdp(Path(args.departmental_gdp))
    population_names, population = _population(Path(args.population_projections))
    if set(gdp) != set(population):
        raise ValueError("GDP and population department codes do not reconcile")
    geography_payload = json.loads(Path(args.geography_reference).read_text(encoding="utf-8"))
    canonical_names = {
        str(row["code"]): str(row["name"])
        for row in geography_payload.get("units", [])
        if isinstance(row, dict) and row.get("level") == "department"
    }
    if set(canonical_names) != set(gdp):
        raise ValueError("DANE observations do not match the pinned DIVIPOLA department set")
    canonical_by_name = {_name_key(name): code for code, name in canonical_names.items()}
    canonical_municipalities = {
        str(row["code"]): {
            "name": str(row["name"]),
            "department_code": str(row["parent_geography_id"]).removeprefix("geo-divipola-"),
        }
        for row in geography_payload.get("units", [])
        if isinstance(row, dict) and row.get("level") == "municipality"
    }
    # Workbook labels legitimately differ in punctuation and naming order for
    # Bogotá and San Andrés. Codes are the join key; names come from the pinned
    # DIVIPOLA reference instead of being trusted as identity.
    if any(not gdp_names.get(code) or not population_names.get(code) for code in gdp):
        raise ValueError("a DANE workbook department label is missing")
    cenu = _cenu(Path(args.cenu_business_units))
    gdp_activity = _gdp_activity(Path(args.departmental_gdp_activity), gdp)
    municipalities = _municipal_value_added(
        Path(args.municipal_value_added), canonical_municipalities
    )
    poverty = _poverty(Path(args.departmental_poverty), canonical_by_name)
    national_ipc, city_ipc = _ipc_city_series(Path(args.ipc_city_series))
    ipc_snapshot, ipc_divisions = _ipc_snapshot(Path(args.ipc_snapshot))
    departments: dict[str, Any] = {}
    for code in sorted(gdp):
        pop_2024 = next(
            row["total_population"] for row in population[code] if row["period"] == "2024"
        )
        count = cenu[code]["business_unit_count"]
        departments[code] = {
            "name": canonical_names[code],
            "gdp": gdp[code],
            "gdp_by_activity": gdp_activity[code],
            "population": population[code],
            "cenu": {
                **cenu[code],
                "business_units_per_1000_people": round(count / pop_2024 * 1000, 3),
                "population_denominator_period": "2024",
            },
        }
        if code in poverty:
            departments[code]["poverty"] = poverty[code]
    for municipality_code, rows in city_ipc.items():
        municipality = municipalities[municipality_code]
        municipality["ipc"] = rows
        department_code = municipality["department_code"]
        departments[department_code]["capital_city_ipc"] = [
            {
                **row,
                "city_name": municipality["name"],
                "municipality_code": municipality_code,
            }
            for row in rows
        ]
    return {
        "schema_version": SCHEMA_VERSION,
        "provider_version": PROVIDER_VERSION,
        "geography_version_id": GEOGRAPHY_VERSION_ID,
        "generated_on": args.retrieved_on,
        "access_class": "PUBLIC",
        "raw_or_bronze": False,
        "sources": sources,
        "metric_definitions": _metric_definitions(),
        "departments": departments,
        "municipalities": municipalities,
        "national": {
            "labor_geih": _geih(Path(args.labor_geih)),
            "ipc_monthly": national_ipc,
            "ipc_snapshot": ipc_snapshot,
            "ipc_divisions": ipc_divisions,
            "sipsa_market_pulse": _sipsa(Path(args.sipsa_wholesale)),
        },
        "caveats": [
            "2025 GDP values are preliminary and 2024 values are provisional in the "
            "official workbook.",
            "Population values are DANE projections, not observed census counts.",
            "GEIH is a national comparator in this release and must not be "
            "interpreted as a department estimate.",
            "Long-run GEIH comparisons require review of DANE methodological notes "
            "and marked series breaks.",
            "SIPSA signals are unweighted medians of matched market observations, "
            "not an official national price index.",
            "CENU density combines a 2024 establishment count with the 2024 DANE "
            "population projection.",
            "Departmental poverty covers only the 23 departments and Bogota D.C. "
            "published by DANE.",
            "City IPC is a city comparator and must not be represented as a "
            "department-wide estimate.",
            "Municipal value added is joined by DIVIPOLA code and remains distinct "
            "from departmental GDP.",
        ],
    }


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    for name in SOURCE_SPECS:
        parser.add_argument(f"--{name.replace('_', '-')}", required=True, type=Path)
    parser.add_argument(
        "--geography-reference",
        type=Path,
        default=Path(__file__).resolve().parent
        / "data"
        / "geography"
        / "divipola-observed-2024-12-30.json",
    )
    parser.add_argument("--retrieved-on", required=True, type=date.fromisoformat)
    parser.add_argument("--output", required=True, type=Path)
    values = parser.parse_args()
    values.retrieved_on = values.retrieved_on.isoformat()
    return values


def main() -> None:
    args = parse_args()
    payload = build(args)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    encoded = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n"
    output_bytes = (
        gzip.compress(encoded.encode("utf-8"), compresslevel=9, mtime=0)
        if args.output.suffix == ".gz"
        else encoded.encode("utf-8")
    )
    args.output.write_bytes(output_bytes)
    print(
        json.dumps(
            {
                "output": str(args.output),
                "sha256": hashlib.sha256(output_bytes).hexdigest(),
                "bytes": len(output_bytes),
                "departments": len(payload["departments"]),
                "municipalities": len(payload["municipalities"]),
                "metric_groups": len(payload["metric_definitions"]),
                "geih_rows": len(payload["national"]["labor_geih"]),
                "sipsa_signals": len(payload["national"]["sipsa_market_pulse"]["signals"]),
            },
            sort_keys=True,
        )
    )


if __name__ == "__main__":
    main()
