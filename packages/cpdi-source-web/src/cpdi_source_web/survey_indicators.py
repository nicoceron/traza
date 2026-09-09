"""Validated, aggregate-only official survey indicators. No network on reads.

Workbook extraction takes an explicit A1-addressed grid. Estimates are copied
from published tables; ratios are checked, never used to manufacture estimates.
"""

from __future__ import annotations

import gzip
import hashlib
import json
import math
import re
from pathlib import Path
from urllib.parse import urlsplit

VERSION = "survey-indicators/1"
STUDIES = {"ECC": "691", "ENUT": "910", "ENLEC": "550"}
LIMITATIONS = [
    "Published aggregate estimates only; no respondent data or estimated survey weights.",
    "Coverage is selected verified annex tables, not all survey variables or all DANE families.",
    "Survey estimation domains must not be distributed to municipalities or joined to individuals.",
    "Different populations, reference windows and geographic scopes are not interchangeable.",
]


def clean(value) -> str:
    if isinstance(value, float) and math.isfinite(value) and value.is_integer():
        return str(int(value))
    return " ".join(str(value).split()) if value is not None else ""


def address(row: int, column: int) -> str:
    letters = ""
    while column:
        column, remainder = divmod(column - 1, 26)
        letters = chr(65 + remainder) + letters
    return f"{letters}{row}"


def number(value) -> float:
    if isinstance(value, bool) or not re.fullmatch(
        r"-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?", clean(value)
    ):
        raise ValueError("SURVEY_NON_NUMERIC_OR_SUPPRESSED")
    result = float(value)
    if not math.isfinite(result):
        raise ValueError("SURVEY_NON_FINITE")
    return result


def minutes(value) -> int:
    """Only explicit published hh:mm strings; never Excel serials or decimal hours."""
    match = re.fullmatch(r"(\d{1,2}):([0-5]\d)", clean(value))
    if not match:
        raise ValueError("SURVEY_TIME_FORMAT")
    return int(match[1]) * 60 + int(match[2])


class Grid:
    def __init__(self, name: str, cells: dict):
        self.name = name
        self.cells = cells

    def get(self, row, col):
        return self.cells.get(address(row, col))

    def text(self, row, col):
        return clean(self.get(row, col))

    def notes(self):
        return {
            cell: clean(value)
            for cell, value in self.cells.items()
            if isinstance(value, str)
            and (clean(value).startswith(("Nota:", "*", "L Inf")) or "nivel de confianza" in value)
        }


def observation(
    source,
    grid,
    row,
    col,
    *,
    label,
    topic,
    period,
    reference_period,
    geography,
    cohort,
    population,
    denominator,
    unit="percent",
    scope=None,
    support=None,
    interval=None,
    cve=None,
    question=None,
):
    raw = grid.get(row, col)
    value = minutes(raw) if unit == "minutes_per_participant_day" else number(raw)
    result = {
        "study_id": STUDIES[source["study"]],
        "family": source["study"],
        "topic": topic,
        "label": label,
        "question": question or label,
        "period": period,
        "reference_period": reference_period,
        "geography": geography,
        "geographic_scope": scope
        or ("national_urban" if source["study"] == "ECC" else "published_survey_domains"),
        "cohort": cohort,
        "population": population,
        "denominator": denominator,
        "unit": unit,
        "value": value,
        "published_value": raw,
        "source_url": source["url"],
        "source_sha256": source["sha256"],
        "source_locator": {
            "sheet": grid.name,
            "cell": address(row, col),
            "supporting_cells": support or [],
            "notes": list(grid.notes()),
        },
        "confidence_interval": interval,
        "coefficient_of_variation_percent": cve,
        "method": "official_published_estimate",
        "caveats": list(grid.notes().values()),
    }
    if unit == "minutes_per_participant_day":
        result["transformation"] = (
            "Published hh:mm converted exactly to minutes; not a population mean."
        )
    if source["study"] == "ENUT":
        result["caveats"].insert(
            0,
            "Ámbito del anexo: "
            + result["geographic_scope"]
            + "; no intercambiar con el otro ámbito ENUT publicado.",
        )
    exclusions = list(
        dict.fromkeys(note for note in grid.notes().values() if "excluyen" in note.lower())
    )
    if exclusions:
        result["population"] += "; " + " ".join(exclusions)
    if cve is not None and cve > 15:
        result["caveats"].append(
            "Published coefficient of variation exceeds 15%; interpret with uncertainty."
        )
    identity = [result[key] for key in ("study_id", "source_url", "source_locator")]
    result["indicator_id"] = (
        "dane-" + hashlib.sha256(json.dumps(identity, sort_keys=True).encode()).hexdigest()[:24]
    )
    validate_row(result)
    return result


def validate_row(row: dict) -> None:
    for key in ("indicator_id", "label", "period", "population", "source_url", "source_sha256"):
        if not isinstance(row.get(key), str) or not row[key].strip():
            raise ValueError(f"SURVEY_REQUIRED_{key.upper()}")
    if STUDIES.get(row.get("family")) != row.get("study_id"):
        raise ValueError("SURVEY_STUDY_OWNER")
    url = urlsplit(row["source_url"])
    if url.scheme != "https" or url.netloc != "www.dane.gov.co" or url.query or url.fragment:
        raise ValueError("SURVEY_SOURCE_ORIGIN")
    if not re.fullmatch(r"[a-f0-9]{64}", row["source_sha256"]):
        raise ValueError("SURVEY_SOURCE_HASH")
    locator = row.get("source_locator", {})
    if not locator.get("sheet") or not re.fullmatch(r"[A-Z]+[1-9]\d*", locator.get("cell", "")):
        raise ValueError("SURVEY_SOURCE_LOCATOR")
    if not isinstance(row.get("value"), (float, int)) or isinstance(row["value"], bool):
        raise ValueError("SURVEY_VALUE_TYPE")
    value = number(row["value"])
    if row.get("unit") not in {"percent", "books_per_person", "minutes_per_participant_day"}:
        raise ValueError("SURVEY_UNIT")
    if value < 0 or (row["unit"] == "percent" and value > 100):
        raise ValueError("SURVEY_VALUE_RANGE")
    if row.get("method") != "official_published_estimate":
        raise ValueError("SURVEY_ESTIMATOR_NOT_AUTHORIZED")
    geography = row.get("geography", {})
    if not geography.get("level") or not geography.get("label") or "code" not in geography:
        raise ValueError("SURVEY_GEOGRAPHY")
    denominator = row.get("denominator", {})
    if not denominator.get("label") or not denominator.get("kind"):
        raise ValueError("SURVEY_DENOMINATOR")
    if "confidence_interval" not in row or not isinstance(row.get("caveats"), list):
        raise ValueError("SURVEY_UNCERTAINTY_REQUIRED")
    interval = row["confidence_interval"]
    if interval is not None:
        if interval.get("level") not in {None, 0.95}:
            raise ValueError("SURVEY_CONFIDENCE_LEVEL")
        if interval.get("unit") != row["unit"]:
            raise ValueError("SURVEY_CONFIDENCE_UNIT")
        if interval.get("half_width") is not None and number(interval["half_width"]) < 0:
            raise ValueError("SURVEY_CONFIDENCE_WIDTH")
        if interval.get("lower") is not None:
            if not number(interval["lower"]) <= value <= number(interval["upper"]):
                raise ValueError("SURVEY_CONFIDENCE_BOUNDS")


def load_registry(directory: Path) -> dict:
    """Verify the release manifest and aggregate payload before any local serving."""
    directory = Path(directory)
    manifest = json.loads((directory / "manifest.json").read_text())
    if manifest.get("version") != VERSION:
        raise ValueError("SURVEY_MANIFEST_VERSION")
    for name, declaration in manifest["files"].items():
        path = directory / name
        if Path(name).name != name or path.stat().st_size > 32 * 1024 * 1024:
            raise ValueError("SURVEY_ARTIFACT_PATH_OR_SIZE")
        if hashlib.sha256(path.read_bytes()).hexdigest() != declaration["sha256"]:
            raise ValueError("SURVEY_ARTIFACT_HASH")
    spec = manifest["files"]["indicators.jsonl.gz"]
    payload = (directory / "indicators.jsonl.gz").read_bytes()
    if hashlib.sha256(payload).hexdigest() != spec["sha256"]:
        raise ValueError("SURVEY_ARTIFACT_HASH")
    registry = {
        "version": VERSION,
        "rows": [json.loads(line) for line in gzip.decompress(payload).splitlines()],
    }
    if len(registry["rows"]) != spec["records"]:
        raise ValueError("SURVEY_ARTIFACT_CONTRACT")
    seen = set()
    for row in registry["rows"]:
        validate_row(row)
        if row["indicator_id"] in seen:
            raise ValueError("SURVEY_DUPLICATE_INDICATOR")
        seen.add(row["indicator_id"])
    acquisition = json.loads((directory / "acquisition.json").read_text())
    sources = {(s["url"], s["sha256"]): s["study"] for s in acquisition["sources"]}
    tables = json.loads(gzip.decompress((directory / "evidence.json.gz").read_bytes()))["tables"]
    evidence = {(t["source_url"], t["source_sha256"], t["sheet"]): t["cells"] for t in tables}
    for row in registry["rows"]:
        key = (row["source_url"], row["source_sha256"])
        if sources.get(key) != row["family"]:
            raise ValueError("SURVEY_EVIDENCE_SOURCE_OWNER")
        locator = row["source_locator"]
        cells = evidence.get((*key, locator["sheet"]), {})
        published = cells.get(locator["cell"])
        if published != row["published_value"]:
            raise ValueError("SURVEY_EVIDENCE_CELL_VALUE")
        converted = (
            minutes(published)
            if row["unit"] == "minutes_per_participant_day"
            else number(published)
        )
        if converted != row["value"]:
            raise ValueError("SURVEY_EVIDENCE_VALUE_TRANSFORMATION")
    return registry


def reference_window(title):
    for phrase in (
        "en los últimos 12 meses",
        "en los últimos seis meses",
        "en el último mes",
        "en la última semana",
    ):
        if phrase in title:
            return phrase
    return None  # No recall window invented for status questions / under-five activities.


def percent_table(source, grid, topic):
    """ECC / ENLEC published Persons, % blocks, with explicit denominator rows.

    National/urban/rural ENLEC blocks and ECC sex/age/region columns are supported.
    City and non-percentage layouts are deliberately separate coverage gaps.
    """
    title = grid.text(7, 1)
    if not title.startswith("Cuadro ") or "por ciudad" in title:
        return []
    study = source["study"]
    if study not in {"ECC", "ENLEC"}:
        raise ValueError("SURVEY_PERCENT_FAMILY")
    if study == "ECC" and "Colombia cabeceras municipales" not in title:
        raise ValueError("SURVEY_ECC_UNIVERSE")
    period = "2020" if study == "ECC" else "2017"
    if not any(grid.text(r, 1) == period for r in range(8, 12)):
        raise ValueError("SURVEY_PERCENT_PERIOD")
    max_row = max(int(re.search(r"\d+$", a)[0]) for a in grid.cells)
    headers = [
        r
        for r in range(8, max_row)
        if any(grid.text(r, c) == "Personas" and grid.text(r, c + 1) == "%" for c in range(2, 18))
    ]
    result = []
    for h in headers:
        columns = [
            c for c in range(2, 18) if grid.text(h, c) == "Personas" and grid.text(h, c + 1) == "%"
        ]
        start = min(columns)
        denom_r = h + 1
        denom_label = next(
            (
                grid.text(denom_r, c)
                for c in range(1, start)
                if grid.text(denom_r, c).lower().startswith("total")
                and "personas" in grid.text(denom_r, c)
            ),
            None,
        )
        if not denom_label:
            continue
        if number(grid.get(denom_r, start + 1)) != 100:
            raise ValueError("SURVEY_PERCENT_TOTAL_LAYOUT")
        question = grid.text(h - 1, 1)
        block_geo, geo_r = None, None
        if study == "ENLEC":
            for r in range(h - 1, 10, -1):
                if grid.text(r, 1) in {
                    "TOTAL NACIONAL",
                    "CABECERAS",
                    "CENTROS POBLADOS Y RURAL DISPERSO",
                }:
                    block_geo = grid.text(r, 1)
                    geo_r = r
                    break
            if block_geo is None or columns != [start]:
                raise ValueError("SURVEY_ENLEC_GEOGRAPHY_LAYOUT")
        parent, parent_r = "", None
        for r in range(h + 4, max_row + 1):
            a, b = grid.text(r, 1), grid.text(r, 2)
            if a.startswith("Fuente:") or r in headers:
                break
            labels = [grid.text(r, c) for c in range(1, start)]
            if any(v in {"c.v.e.%", "c,v,e,%", "IC±"} for v in labels) or not any(labels):
                continue
            new_denom = next(
                (v for v in labels if v.lower().startswith("total") and "personas" in v), None
            )
            if new_denom:
                denom_r, denom_label = r, new_denom
                parent = a if a != new_denom else ""
                parent_r = r
                continue
            if start == 3:
                if a:
                    parent = a
                    parent_r = r
                if not b or not parent:
                    continue
                label = f"{parent} — {b}"
            else:
                label = f"{question} — {a}"
            # Every point must be followed by its published sampling-uncertainty rows.
            if not any(
                grid.text(r + 1, c) in {"c.v.e.%", "c,v,e,%"} for c in range(1, start)
            ) or not any(grid.text(r + 2, c) == "IC±" for c in range(1, start)):
                raise ValueError(f"SURVEY_PERCENT_UNCERTAINTY_LAYOUT: {grid.name}!A{r}")
            for c in columns:
                axis = grid.text(h - 1, c)
                cohort = {"sex": None, "age": None, "label": "Total"}
                if study == "ECC":
                    geography = {
                        "level": "national_urban",
                        "code": None,
                        "label": "Colombia, cabeceras municipales",
                    }
                    if axis != "Total":
                        if "por regiones" in title:
                            geography = {
                                "level": "survey_region_urban",
                                "code": None,
                                "label": axis,
                            }
                        elif "por sexo" in title and axis in {"Hombres", "Mujeres"}:
                            cohort.update(sex=axis, label=axis)
                        elif "por rangos de edad" in title:
                            cohort.update(age=axis, label=axis)
                        else:
                            raise ValueError("SURVEY_ECC_COHORT_LAYOUT")
                else:
                    level = {
                        "TOTAL NACIONAL": "national",
                        "CABECERAS": "national_urban",
                        "CENTROS POBLADOS Y RURAL DISPERSO": "national_rural",
                    }[block_geo]
                    geography = {"level": level, "code": None, "label": block_geo}
                value = number(grid.get(r, c + 1))
                count, denominator_count = number(grid.get(r, c)), number(grid.get(denom_r, c))
                # Percentages may have been rounded to one decimal and counts to 0.1 thousand.
                if (
                    denominator_count <= 0
                    or abs(value - 100 * count / denominator_count) > 0.11 + 10 / denominator_count
                ):
                    raise ValueError(f"SURVEY_DENOMINATOR_RATIO: {grid.name}!{address(r, c + 1)}")
                denom = {
                    "kind": "population",
                    "label": denom_label + (f"; {axis}" if axis != "Total" else ""),
                    "published_value": denominator_count,
                    "unit": "thousand_persons",
                    "source_cell": address(denom_r, c),
                }
                width = number(grid.get(r + 2, c + 1))
                interval = {
                    "lower": None,
                    "upper": None,
                    "half_width": width,
                    "level": None,
                    "unit": "percent",
                    "source_cells": [address(r + 2, c + 1)],
                    "method": "published_IC_plus_minus",
                }
                result.append(
                    observation(
                        source,
                        grid,
                        r,
                        c + 1,
                        label=label,
                        topic=topic,
                        period=period,
                        reference_period=reference_window(title),
                        geography=geography,
                        cohort=cohort,
                        population=denom["label"],
                        denominator=denom,
                        support=[
                            *[f"A{i}" for i in range(7, 12)],
                            address(h - 1, 1),
                            address(h - 1, c),
                            address(h, c + 1),
                            address(r, 1),
                            address(r, 2),
                            address(denom_r, 1),
                            address(denom_r, start - 1),
                            address(denom_r, c),
                            address(r, c),
                            address(r + 1, c + 1),
                            *([address(parent_r, 1)] if parent_r else []),
                            *([address(geo_r, 1)] if geo_r else []),
                        ],
                        interval=interval,
                        cve=number(grid.get(r + 1, c + 1)),
                        question=question,
                    )
                )
    return result


def enut_table(source, grid, topic):
    """Current wave only. Scope is tied to the particular published annex.

    Detailed activities: national totals by sex. Umbrella measures additionally
    include published age groups and geographic domains; no small-area inference.
    """
    if grid.text(7, 1) != "Período septiembre 2024 - agosto 2025":
        raise ValueError("SURVEY_ENUT_PERIOD")
    if grid.text(10, 2) != "Población de 10 años y más (estimada)":
        raise ValueError("SURVEY_ENUT_POPULATION")
    if grid.text(13, 1) != "Total nacional":
        raise ValueError("SURVEY_ENUT_NATIONAL_LAYOUT")
    scope = (
        "eight_regions_2024_2025"
        if "OchoRegiones" in source["url"]
        else "comparable_previous_waves_2024_2025"
    )
    result = []
    category = "national"
    # Current verified layouts are at most 200 columns; reject wider drift elsewhere.
    columns = [c for c in range(5, 201) if grid.text(12, c) in {"%", "hh:mm"}]
    if not columns:
        raise ValueError("SURVEY_ENUT_MEASURES")
    for r in range(13, 40):
        row_label = grid.text(r, 1)
        if not row_label or row_label.startswith(("Fuente:", "Cuadro ")):
            break  # Never consume historical B/C blocks under the current period.
        if row_label in {"Dominio geográfico", "Regiones", "Grupos de edad"}:
            category = row_label
            continue
        if category not in {"national", "Dominio geográfico", "Regiones", "Grupos de edad"}:
            raise ValueError("SURVEY_ENUT_ROW_DOMAIN")
        for c in columns:
            if r != 13 and c > 28:
                continue
            unit_text = grid.text(12, c)
            measure_c = max(k for k in range(5, c + 1) if grid.text(10, k))
            measure = grid.text(10, measure_c)
            sex = grid.text(11, c)
            if sex not in {"Total", "Hombre", "Mujer"}:
                raise ValueError("SURVEY_ENUT_SEX_LAYOUT")
            if [grid.text(12, c + k) for k in (1, 2, 3)] != ["L.i.", "L.s.", "cve %"]:
                raise ValueError("SURVEY_ENUT_CI_LAYOUT")
            geography = {"level": "national", "code": None, "label": "Total nacional"}
            cohort = {"sex": None if sex == "Total" else sex, "age": None, "label": sex}
            if category == "Dominio geográfico":
                if row_label not in {"Cabeceras municipales", "Centros poblados y rural disperso"}:
                    raise ValueError("SURVEY_ENUT_GEOGRAPHY")
                geography.update(
                    level="national_urban"
                    if row_label == "Cabeceras municipales"
                    else "national_rural",
                    label=row_label,
                )
            elif category == "Regiones":
                geography.update(level="survey_region", label=row_label)
            elif category == "Grupos de edad":
                if not row_label.startswith("De "):
                    raise ValueError("SURVEY_ENUT_AGE")
                cohort.update(age=row_label, label=f"{row_label}; {sex}")
            duration = unit_text == "hh:mm"
            unit = "minutes_per_participant_day" if duration else "percent"
            conversion = minutes if duration else number
            # Suppressed cells remain gaps, never zeros.
            if grid.text(r, c) in {"-", "..", "...", "*", ""}:
                continue
            lower, upper = conversion(grid.get(r, c + 1)), conversion(grid.get(r, c + 2))
            ci = {
                "lower": lower,
                "upper": upper,
                "half_width": None,
                "level": 0.95,
                "unit": unit,
                "source_cells": [address(r, c + 1), address(r, c + 2)],
                "method": "published_bounds",
            }
            if not any("nivel de confianza del 95%" in value for value in grid.notes().values()):
                raise ValueError("SURVEY_ENUT_CONFIDENCE_LEVEL")
            pop_c = {"Total": 2, "Hombre": 3, "Mujer": 4}[sex]
            population = f"Población de 10 años y más; {cohort['label']}; {geography['label']}"
            denom = {
                "kind": "participants" if duration else "population",
                "label": population + (f" que participa: {measure}" if duration else ""),
                "published_value": None if duration else number(grid.get(r, pop_c)),
                "unit": "thousand_persons",
                "source_cell": None if duration else address(r, pop_c),
            }
            result.append(
                observation(
                    source,
                    grid,
                    r,
                    c,
                    label=measure,
                    topic=topic,
                    period="2024-2025",
                    reference_period=(
                        "Día de referencia de la encuesta; recolección septiembre 2024-agosto 2025"
                    ),
                    geography=geography,
                    cohort=cohort,
                    population=population,
                    denominator=denom,
                    unit=unit,
                    scope=scope,
                    support=[
                        "A6",
                        "A7",
                        "B10",
                        address(10, measure_c),
                        address(11, c),
                        address(12, c),
                        address(r, 1),
                        address(r, pop_c),
                        address(r, c + 3),
                    ],
                    interval=ci,
                    cve=number(grid.text(r, c + 3).removesuffix("%")),
                )
            )
    return result


def enlec_books(source, grid):
    if grid.name not in {"Cuadro_7", "Cuadro_9"} or "Promedio de libros leídos" not in grid.text(
        7, 1
    ):
        raise ValueError("SURVEY_ENLEC_BOOK_LAYOUT")
    result = []
    for r in range(12, 80):
        geo_label = grid.text(r, 1)
        level = {
            "TOTAL NACIONAL": "national",
            "CABECERAS": "national_urban",
            "CENTROS POBLADOS Y RURAL DISPERSO": "national_rural",
        }.get(geo_label)
        if not level:
            continue
        if grid.text(r + 8, 1).rstrip("*") != "Promedio de libros leídos por persona":
            raise ValueError("SURVEY_ENLEC_BOOK_GEOGRAPHY")
        denom_label = grid.text(r + 2, 1)
        denominator = number(grid.get(r + 2, 2))
        numerator = number(grid.get(r + 5, 2))
        value = number(grid.get(r + 8, 2))
        if abs(value - numerator / denominator) > 0.051:
            raise ValueError("SURVEY_BOOK_DENOMINATOR")
        result.append(
            observation(
                source,
                grid,
                r + 8,
                2,
                label=f"Promedio de libros leídos — {denom_label}",
                topic="lectura",
                period="2017",
                reference_period="en los últimos 12 meses",
                geography={"level": level, "code": None, "label": geo_label},
                cohort={"label": "Total", "sex": None, "age": None},
                population=denom_label,
                denominator={
                    "kind": "book_readers" if grid.name == "Cuadro_7" else "population",
                    "label": denom_label,
                    "published_value": denominator,
                    "unit": "thousand_persons",
                    "source_cell": address(r + 2, 2),
                },
                unit="books_per_person",
                support=[
                    "A7",
                    "A10",
                    address(r, 1),
                    address(r + 2, 1),
                    address(r + 2, 2),
                    address(r + 5, 1),
                    address(r + 5, 2),
                    address(r + 9, 2),
                ],
                interval={
                    "lower": None,
                    "upper": None,
                    "half_width": number(grid.get(r + 10, 2)),
                    "level": None,
                    "unit": "books_per_person",
                    "source_cells": [address(r + 10, 2)],
                    "method": "published_IC_plus_minus",
                },
                cve=number(grid.get(r + 9, 2)),
            )
        )
    return result
