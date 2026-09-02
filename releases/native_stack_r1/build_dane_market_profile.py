#!/usr/bin/env python3
"""Build the compact, source-pinned DANE territory profile release artifact.

The source workbooks remain outside Git.  This builder reads operator-supplied
official DANE downloads and emits only public aggregate observations needed by
the read-only territory profile.  It never embeds workbook rows wholesale.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import statistics
import unicodedata
from collections import defaultdict
from datetime import date, datetime
from pathlib import Path
from typing import Any

import fastexcel

SCHEMA_VERSION = "1.0"
PROVIDER_VERSION = "dane-market-profile-2026-09-02-v1"
GEOGRAPHY_VERSION_ID = "divipola-observed-2024-12-30"

SOURCE_SPECS = {
    "departmental_gdp": {
        "source_system_id": "dane-departmental-gdp",
        "title": "PIB departamental, total por departamento, 2005-2025pr",
        "url": "https://www.dane.gov.co/files/operaciones/PIB/anex-PIBDep-TotalDep-2025pr.xlsx",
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
    # Workbook labels legitimately differ in punctuation and naming order for
    # Bogotá and San Andrés. Codes are the join key; names come from the pinned
    # DIVIPOLA reference instead of being trusted as identity.
    if any(not gdp_names.get(code) or not population_names.get(code) for code in gdp):
        raise ValueError("a DANE workbook department label is missing")
    cenu = _cenu(Path(args.cenu_business_units))
    departments: dict[str, Any] = {}
    for code in sorted(gdp):
        pop_2024 = next(
            row["total_population"] for row in population[code] if row["period"] == "2024"
        )
        count = cenu[code]["business_unit_count"]
        departments[code] = {
            "name": canonical_names[code],
            "gdp": gdp[code],
            "population": population[code],
            "cenu": {
                **cenu[code],
                "business_units_per_1000_people": round(count / pop_2024 * 1000, 3),
                "population_denominator_period": "2024",
            },
        }
    return {
        "schema_version": SCHEMA_VERSION,
        "provider_version": PROVIDER_VERSION,
        "geography_version_id": GEOGRAPHY_VERSION_ID,
        "generated_on": args.retrieved_on,
        "access_class": "PUBLIC",
        "raw_or_bronze": False,
        "sources": sources,
        "departments": departments,
        "national": {
            "labor_geih": _geih(Path(args.labor_geih)),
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
    args.output.write_text(encoded, encoding="utf-8")
    print(
        json.dumps(
            {
                "output": str(args.output),
                "sha256": hashlib.sha256(encoded.encode()).hexdigest(),
                "departments": len(payload["departments"]),
                "geih_rows": len(payload["national"]["labor_geih"]),
                "sipsa_signals": len(payload["national"]["sipsa_market_pulse"]["signals"]),
            },
            sort_keys=True,
        )
    )


if __name__ == "__main__":
    main()
