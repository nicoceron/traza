"""Pinned published household indicators; pure offline replay, no workbook dependencies."""

from __future__ import annotations

import gzip
import hashlib
import json
import math
from pathlib import Path

__all__ = [
    "PINNED_HASHES",
    "SOURCES",
    "VERSION",
    "assemble_household_indicators_from_cells",
    "build_household_indicators",
    "build_publications",
    "cell_coordinates",
    "egit_publication_id",
    "load_household_indicators",
    "validate_household_manifest_files",
]

SOURCES = {
    "enph": {
        "family": "ENPH",
        "study_id": "566",
        "period": "2016-2017",
        "url": "https://www.dane.gov.co/files/investigaciones/boletines/enph/total-nacional-enph-2017.xls",
    },
    "entic": {
        "family": "ENTIC Hogares",
        "study_id": "909",
        "period": "2024",
        "url": "https://www.dane.gov.co/files/operaciones/ENTIC/anex-ENTICHogares-2024.xlsx",
    },
    "ecv": {
        "family": "ECV",
        "study_id": "905",
        "period": "2025",
        "url": "https://www.dane.gov.co/files/operaciones/ECV/anex-ECV-Series-2025.xlsx",
    },
    "egit": {
        "family": "EGIT",
        "study_id": None,
        "period": "2026-Q1",
        "url": "https://www.dane.gov.co/files/operaciones/EGIT/anex-EGIT-Itrim2026.xlsx",
    },
    "emicron": {
        "family": "EMICRON",
        "study_id": "914",
        "period": "2025",
        "url": "https://www.dane.gov.co/files/operaciones/EMICRON/anex-EMICRON-24Ciudades-2025.xlsx",
    },
    "multipurpose": {
        "family": "Multipurpose",
        "study_id": "743",
        "period": "2021",
        "url": "https://www.dane.gov.co/files/investigaciones/multi/Anexo_hogares_EM_2021.xlsx",
    },
}

VERSION = "survey-indicators/1"
CELL_EVIDENCE_SHA256 = "3669aaf2ca4633968bab4888c068660672c96ed30097e63d64069860d81745bd"
ANDA_IDENTIFIERS = {
    "566": "DANE-DIMPE-ENPH-2016-2017",
    "909": "DANE-DIMPE-ENTIC-H-2024",
    "905": "DANE-DIMPE-ECV-2025",
    "743": "DANE-DIMPE-EM-2021",
    "914": "DANE-DIMPE-EMICRON-2025",
    "864": "DANE-DIMPE-EGIT-2024",
}
PUBLICATIONS_VERSION = "survey-publications/1"
EGIT_THEMATIC_URL = (
    "https://www.dane.gov.co/index.php/estadisticas-por-tema/servicios/turismo/"
    "encuesta-de-gasto-interno-en-turismo-egit"
)
PINNED_HASHES = dict(
    zip(
        SOURCES,
        (
            "30cf737d73a215379414a3442e4e0bbb38f54fbb551bf1ee7b538636646d9ad4",
            "6283b263022f53beeeac489c4b8aa9246fefe24653521929b0ab35439d4441e7",
            "cc5b59fe5cb6998d14c9391ae2c38760c9c67b6450789a9eda22a07b27ea221d",
            "5ab212455285eab924c569cdb99b94f76716d590f86449128cf6cad9a7f8ea17",
            "51cdf94bdae4c3473dd3cc5c1b581824edf052a1e2fbb5a4626b6aca85f2468f",
            "a5ca1b42fb059a32eee1f881804f0dd9ed98f6cac32182c68dc1e8b2315bfc65",
        ),
        strict=True,
    )
)
LIMITATIONS = [
    "Published survey estimates, not census counts or respondent records.",
    "Aggregate context only: no person, household, company identity or social-profile joins.",
    "No geographic disaggregation, interpolation, inflation adjustment "
    "or cross-wave comparability inferred.",
    "Geographic codes remain null: annex labels are not independently approved code crosswalks.",
]
GAPS = [
    {
        "family": "ENPH",
        "code": "HISTORICAL_ONLY",
        "detail": (
            "2016-2017 nominal monthly expenditure; not current demand or prices. "
            "Category means condition on acquiring households."
        ),
    },
    {
        "family": "ENTIC Hogares",
        "code": "CONDITIONAL_POPULATION",
        "detail": (
            "2024 specialized AI activities among AI users aged 5+. Basic C.1 credits ECV, "
            "so excluded from ENTIC coverage. Study 909 is 2024, not 2025."
        ),
    },
    {
        "family": "ECV",
        "code": "SELECTED_TABLES_ONLY",
        "detail": (
            "2025 internet access and housing deficit; no complete ECV semantic coverage. "
            "Deficit excludes traditional indigenous dwellings."
        ),
    },
    {
        "family": "EGIT",
        "code": "NO_2025_RESULTS",
        "detail": (
            "Source explicitly reports statistical operation inactive in 2025. "
            "2024 collection mode/reference period changed. 2026-Q1 covers 24 cities/AM only; "
            "exact 2026 ANDA study ID unverified and null, never 864 (2024)."
        ),
    },
    {
        "family": "EMICRON",
        "code": "24_CITIES_ONLY",
        "detail": (
            "Study 914 is 2025; selected annex covers 24 cities/AM, "
            "not national or formal-company universe. No business identity joins."
        ),
    },
    {
        "family": "Multipurpose",
        "code": "HISTORICAL_REGIONAL_ONLY",
        "detail": (
            "2021 Bogotá urban pet ownership and selected Cundinamarca municipality/area "
            "internet estimates; not national or current."
        ),
    },
    {
        "family": "all",
        "code": "UNCERTAINTY_NOT_IMPUTED",
        "detail": (
            "Missing intervals and unverified confidence levels remain null. "
            "Published margins/CV/endpoint cells are retained without inventing a confidence level."
        ),
    },
]


def _number(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ValueError("NON_NUMERIC_PUBLISHED_CELL")
    return value


def cell_coordinates(ref):
    letters = ref.rstrip("0123456789")
    column = 0
    for c in letters:
        column = column * 26 + ord(c) - 64
    return int(ref[len(letters) :]) - 1, column - 1


def egit_publication_id():
    """Local publication identity, explicitly not an ANDA catalog identifier."""
    identity = json.dumps(
        [SOURCES["egit"]["url"], SOURCES["egit"]["period"]],
        separators=(",", ":"),
        ensure_ascii=False,
    ).encode("utf-8")
    return "publication-" + hashlib.sha256(identity).hexdigest()[:24]


def assemble_household_indicators_from_cells(get):
    """Reviewed cell semantics shared by workbook extraction and offline receipt replay."""
    rows = []

    def read(key, sheet, ref):
        return get(key, sheet, ref)

    def context(key, sheet, refs):
        for ref in refs:
            read(key, sheet, ref)
        return refs

    def add(
        key,
        sheet,
        ref,
        measure,
        label,
        geo,
        population,
        unit,
        anchors,
        margin=None,
        cv=None,
        bounds=None,
        level=None,
        cohort=None,
        period=None,
        study_id=None,
    ):
        source = SOURCES[key]
        period = period or source["period"]
        anda_study_id = study_id or source["study_id"]
        if anda_study_id is None and (key != "egit" or period != "2026-Q1"):
            raise ValueError("UNREVIEWED_PUBLICATION_IDENTITY")
        value = _number(read(key, sheet, ref))
        if unit == "percent" and not 0 <= value <= 100:
            raise ValueError("PERCENT_OUT_OF_RANGE")
        context(key, sheet, anchors)
        uncertainty = {
            "method": "published_annex",
            "level": level,
            "margin": None,
            "coefficient_of_variation_as_published": None,
            "source_cells": {},
        }
        interval = None
        if margin:
            uncertainty["margin"] = _number(read(key, sheet, margin))
            uncertainty["source_cells"]["margin"] = margin
        if cv:
            uncertainty["coefficient_of_variation_as_published"] = read(key, sheet, cv)
            uncertainty["source_cells"]["coefficient_of_variation"] = cv
        if bounds:
            interval = {
                "lower": _number(read(key, sheet, bounds[0])),
                "upper": _number(read(key, sheet, bounds[1])),
                "level": level,
                "method": "published_endpoints",
            }
            uncertainty["source_cells"].update(lower=bounds[0], upper=bounds[1])
        elif margin and level is not None:
            interval = {
                "lower": value - uncertainty["margin"],
                "upper": value + uncertainty["margin"],
                "level": level,
                "method": "published_estimate_plus_minus_published_margin",
            }
        limitations = list(LIMITATIONS) + [
            g["detail"] for g in GAPS if g["family"] in (source["family"], "all")
        ]
        rows.append(
            {
                "indicator_id": f"dane-{key}-{period}-{measure}-{ref.lower()}",
                "label": label,
                "study_id": anda_study_id or egit_publication_id(),
                "record_type": "anda_study" if anda_study_id else "official_publication",
                "anda_study_id": anda_study_id,
                "unbound_anda": anda_study_id is None,
                "family": source["family"],
                "period": period,
                "geography": {"level": geo[0], "code": None, "label": geo[1]},
                "population": population,
                "unit": unit,
                "value": value,
                "source_url": source["url"],
                "source_sha256": PINNED_HASHES[key],
                "source_locator": {"worksheet": sheet, "cell": ref, "context_cells": anchors},
                "confidence_interval": interval,
                "uncertainty": uncertainty,
                "cohort": cohort,
                "vintage": source["period"],
                "historical": key in ("enph", "multipurpose")
                or (period.startswith("2024") and key == "egit"),
                "status": "verified_published_aggregate_scoped",
                "limitations": limitations,
            }
        )

    k, s = "enph", "Cuadro 13_División"
    for n in range(17, 30):
        category = read(k, s, f"A{n}")
        add(
            k,
            s,
            f"F{n}",
            "monthly-expenditure",
            f"Gasto promedio mensual por hogar adquirente: {category}",
            ("national", read(k, s, "A14")),
            "Hogares que adquieren el bien o servicio de la división CCIF indicada",
            "thousand_COP_per_acquiring_household_month",
            ["A7", "A14", "F15", f"A{n}", "G15"],
            cv=f"G{n}",
            cohort={"classification": "CCIF división", "label": category},
        )

    k, s = "entic", "Mod.4-10"
    for n in (16, 19, 22):
        geo = (
            "national" if n == 16 else "national_area",
            read(k, s, "A16" if n == 16 else f"B{n}"),
        )
        for col, title, margin, cv in (
            ("J", "G13", "K", "L"),
            ("P", "M13", "Q", "R"),
            ("V", "S13", "W", "X"),
        ):
            add(
                k,
                s,
                f"{col}{n}",
                "ai-activity",
                read(k, s, title),
                geo,
                read(k, s, "D12"),
                "percent",
                [
                    "A7",
                    "D12",
                    title,
                    f"{col}14",
                    "A125",
                    "A128",
                    "A129",
                    "A131",
                    "A16" if n == 16 else f"B{n}",
                ],
                margin=f"{margin}{n}",
                cv=f"{cv}{n}",
                level=0.95,
            )
    # Provenance boundary: basic ICT figures here are explicitly attributed to ECV.
    context("entic", "C.1", ["A117", "A119"])

    k = "ecv"
    for s, start, col, population, label, anchors in (
        (
            "Cuadro 7",
            16,
            "BV",
            "Hogares",
            "Hogares con acceso a internet",
            ["BT12", "BU13", "BV15", "A53", "A54", "A55"],
        ),
        (
            "Cuadro 9",
            15,
            "BD",
            "Hogares en viviendas distintas de tradicional indígena",
            "Hogares en déficit habitacional",
            ["AX11", "AX12", "BC12", "BD14", "A52", "A53"],
        ),
    ):
        for n in range(start, start + 3):
            add(
                k,
                s,
                f"{col}{n}",
                "internet" if s == "Cuadro 7" else "housing-deficit",
                label,
                ("national" if n == start else "national_area", read(k, s, f"A{n}")),
                population,
                "percent",
                [*anchors, f"A{n}"],
            )

    k, s = "egit", "1. Visitante interno"
    for col, cvcol, micol, period, study_id in (
        ("BJ", "BK", "BL", "2024-Q1", "864"),
        ("BW", "BX", "BY", "2026-Q1", None),
    ):
        for n, sex in ((11, "Total"), (17, "Hombres"), (23, "Mujeres")):
            add(
                k,
                s,
                f"{col}{n}",
                "internal-visitor-share",
                "Personas que realizaron turismo interno y/o excursionismo interno",
                ("survey_domain", read(k, s, "A7")),
                f"Personas de 10 años y más; sexo: {sex}",
                "percent",
                [
                    "A5",
                    "A7",
                    f"{col}8",
                    f"A{n}",
                    "A7" if n == 11 else f"A{n - 4}",
                    "A29",
                    "A30",
                    "A31",
                    "A32",
                ],
                margin=f"{micol}{n}",
                cv=f"{cvcol}{n}",
                cohort={"sex": sex},
                period=period,
                study_id=study_id,
            )
    s = "8. Gasto promedio día turismo"
    for col, cvcol, micol, period, study_id in (
        ("BJ", "BK", "BL", "2024-Q1", "864"),
        ("BW", "BX", "BY", "2026-Q1", None),
    ):
        for n in (10, 11, 15):
            add(
                k,
                s,
                f"{col}{n}",
                "tourism-daily-spend",
                f"Gasto promedio per cápita día: {read(k, s, f'A{n}')}",
                ("survey_domain", read(k, s, "A7")),
                "Total de personas que viajaron por turismo interno",
                "COP_per_person_day",
                ["A5", "A7", f"{col}8", f"A{n}", "A23", "A25", "A26", "A27"],
                margin=f"{micol}{n}",
                cv=f"{cvcol}{n}",
                period=period,
                study_id=study_id,
            )

    k, s = "emicron", "A1.10_24C"
    for n in (15, 16, 17):
        add(
            k,
            s,
            f"B{n}",
            "microbusiness-count",
            f"Micronegocios por situación del propietario: {read(k, s, f'A{n}')}",
            ("survey_domain", "24 ciudades y áreas metropolitanas"),
            "Micronegocios en el dominio publicado; hasta 9 personas ocupadas",
            "estimated_microbusinesses",
            ["A10", "A11", "A12", "B14", "C14", "D14", "F14", f"A{n}"],
            bounds=(f"C{n}", f"D{n}"),
            cv=f"F{n}",
            cohort={"owner_employment_status": read(k, s, f"A{n}")},
        )
    s = "G.1_24C"
    add(
        k,
        s,
        "B28",
        "devices-share",
        "Micronegocios que tienen computador de escritorio, portátil o tableta",
        ("survey_domain", "24 ciudades y áreas metropolitanas"),
        "Micronegocios del dominio publicado",
        "percent",
        ["A22", "A23", "A24", "A28", "B26", "C26", "D26"],
        bounds=("C28", "D28"),
        cv="F28",
    )
    s = "I.1_24C"
    for col, measure in (
        ("C", "persons-occupied"),
        ("H", "annual-sales"),
        ("J", "annual-value-added"),
    ):
        add(
            k,
            s,
            f"{col}15",
            measure,
            read(k, s, f"{col}14"),
            ("survey_domain", read(k, s, "A15")),
            "Micronegocios del dominio publicado; no solo empresas formales",
            "estimated_persons_occupied" if col == "C" else "thousand_COP_nominal_annual",
            ["A10", "A11", "A12", f"{col}14", "A15", "A43", "A45", "A46"],
        )

    k, s = "multipurpose", "Cuadro 204A"
    add(
        k,
        s,
        "I16",
        "pet-households-share",
        "Hogares con al menos una mascota",
        ("city_urban_area", read(k, s, "A9")),
        "Hogares de Bogotá urbana",
        "percent",
        ["A8", "A9", "A12", "F13", "I15", "A16", "J15", "K15"],
        margin="K16",
        cv="J16",
    )
    s = "Cuadro 205D"
    for n in range(15, 23):
        area = read(k, s, f"B{n}")
        add(
            k,
            s,
            f"J{n}",
            "internet-households-share",
            "Hogares con acceso a internet",
            (
                "municipality" if area == "Total" else "municipality_area",
                f"{read(k, s, f'A{n}')} — {area}",
            ),
            "Hogares del municipio y área explícitos; Cundinamarca",
            "percent",
            ["A8", "A9", "A12", "G13", "J14", f"A{n}", f"B{n}", "A51", "A52"],
            margin=f"L{n}",
            cv=f"K{n}",
        )
    return {
        "version": VERSION,
        "rows": rows,
        "gaps": GAPS,
        "limitations": LIMITATIONS,
        "status": "verified_published_aggregates_partial_coverage",
    }


def build_household_indicators(output):
    """Pure offline rebuild from retained actual cell receipts; no workbook/network dependencies."""
    output = Path(output)
    if _sha(output / "cell-evidence.json") != CELL_EVIDENCE_SHA256:
        raise ValueError("HOUSEHOLD_CELL_EVIDENCE_PIN_MISMATCH")
    evidence = json.loads((output / "cell-evidence.json").read_text())
    if evidence["version"] != VERSION or set(evidence["sources"]) != set(SOURCES):
        raise ValueError("EVIDENCE_SCHEMA_OR_SOURCE_MISMATCH")
    for key, source in evidence["sources"].items():
        if source["source_sha256"] != PINNED_HASHES[key] or source["url"] != SOURCES[key]["url"]:
            raise ValueError("SOURCE_PIN_MISMATCH")
    result = assemble_household_indicators_from_cells(
        lambda k, s, c: evidence["sources"][k]["cells"][s][c]
    )
    result["sources"] = [
        {k: v for k, v in s.items() if k != "cells"} for s in evidence["sources"].values()
    ]
    if len({r["indicator_id"] for r in result["rows"]}) != len(result["rows"]):
        raise ValueError("DUPLICATE_INDICATOR_ID")
    result["publications"] = build_publications(output)["items"]
    return result


def build_publications(output):
    """Describe the reviewed publication using exact retained source headers."""
    path = Path(output) / "cell-evidence.json"
    if _sha(path) != CELL_EVIDENCE_SHA256:
        raise ValueError("HOUSEHOLD_CELL_EVIDENCE_PIN_MISMATCH")
    evidence = json.loads(path.read_text())
    source = evidence["sources"]["egit"]
    if source["source_sha256"] != PINNED_HASHES["egit"] or source["url"] != SOURCES["egit"]["url"]:
        raise ValueError("PUBLICATION_SOURCE_PIN_MISMATCH")
    sheet = "1. Visitante interno"
    cells = source["cells"][sheet]
    if cells["BW8"] != "I - 2026":
        raise ValueError("PUBLICATION_PERIOD_MISMATCH")
    publication = {
        "study_id": egit_publication_id(),
        "record_type": "official_publication",
        "title": cells["A5"],
        "title_basis": "exact_published_table_header",
        "family": "EGIT",
        "study_url": EGIT_THEMATIC_URL,
        "publication_url": source["url"],
        "period": "2026-Q1",
        "source_sha256": source["source_sha256"],
        "source_locator": {"worksheet": sheet, "cell": "A5", "context_cells": ["A7", "BW8"]},
        "geography": {"level": "survey_domain", "code": None, "label": cells["A7"]},
        "additional_source_headers": [
            {
                "title": source["cells"]["8. Gasto promedio día turismo"]["A5"],
                "source_locator": {"worksheet": "8. Gasto promedio día turismo", "cell": "A5"},
            }
        ],
        "anda_study_id": None,
        "unbound_anda": True,
        "semantic_approved": False,
        "semantic_approval": {
            "status": "validated_source_scope",
            "scope": "selected_published_aggregate_cells_only",
            "indicator_count": 6,
            "whole_publication_approved": False,
            "microdata_semantics_approved": False,
        },
        "status": "verified_published_aggregate_scoped",
        "limitations": [*LIMITATIONS, *[g["detail"] for g in GAPS if g["family"] == "EGIT"]],
    }
    return {"version": PUBLICATIONS_VERSION, "items": [publication]}


def validate_household_manifest_files(output):
    manifest = json.loads((output / "manifest.json").read_text())
    if manifest["version"] != VERSION or "indicators.jsonl.gz" not in manifest["files"]:
        raise ValueError("MANIFEST_SCHEMA_MISMATCH")
    for filename, entry in manifest["files"].items():
        if Path(filename).name != filename or _sha(output / filename) != entry["sha256"]:
            raise ValueError("ARTIFACT_DIGEST_MISMATCH")
    return manifest


def _validate_anda_bindings(output, bindings):
    """Bind six actual waves to the current co-shipped registry, never a publication alias."""
    registry = output.parent / "survey-discovery" / "studies.jsonl.gz"
    if _sha(registry) != bindings["registry_sha256"]:
        raise ValueError("HOUSEHOLD_CURRENT_ANDA_REGISTRY_HASH_MISMATCH")
    selected = {}
    with gzip.open(registry, "rt", encoding="utf-8") as stream:
        for ordinal, line in enumerate(stream, 1):
            study = json.loads(line)
            sid = str(study["study_id"])
            if sid not in ANDA_IDENTIFIERS:
                continue
            if sid in selected or study["idno_untrusted"] != ANDA_IDENTIFIERS[sid]:
                raise ValueError("HOUSEHOLD_ANDA_WAVE_MISMATCH")
            selected[sid] = {
                "study_id": sid,
                "idno": study["idno_untrusted"],
                "title": study["title_untrusted"],
                "metadata_url": study["metadata_url"],
                "registry_record_ordinal": ordinal,
                "registry_provenance": study["provenance"],
            }
    if (
        len(bindings["bindings"]) != len(ANDA_IDENTIFIERS)
        or {b["study_id"]: b for b in bindings["bindings"]} != selected
        or set(selected) != set(ANDA_IDENTIFIERS)
    ):
        raise ValueError("HOUSEHOLD_ANDA_BINDINGS_MISMATCH")
    if bindings["unbound"] != [{"family": "EGIT", "period": "2026-Q1", "study_id": None}]:
        raise ValueError("HOUSEHOLD_UNBOUND_ANDA_CLAIM_CHANGED")


def load_household_indicators(output):
    """Validate manifest file hashes/counts and replay cell evidence before returning UI rows."""
    output = Path(output)
    manifest = validate_household_manifest_files(output)
    result = build_household_indicators(output)
    with gzip.open(output / "indicators.jsonl.gz", "rt") as stream:
        live_rows = [json.loads(line) for line in stream]
    for row in live_rows:
        _number(row["value"])
    if live_rows != result["rows"]:
        raise ValueError("LIVE_ROWS_REPLAY_MISMATCH")
    if len(live_rows) != manifest["files"]["indicators.jsonl.gz"]["records"]:
        raise ValueError("LIVE_ROW_COUNT_MISMATCH")
    publications = json.loads((output / "publications.json").read_text())
    if publications != build_publications(output):
        raise ValueError("PUBLICATION_CELL_REPLAY_MISMATCH")
    if manifest["files"]["publications.json"]["records"] != len(publications["items"]):
        raise ValueError("PUBLICATION_RECORD_COUNT_MISMATCH")
    bindings = json.loads((output / "study-bindings.json").read_text())
    _validate_anda_bindings(output, bindings)
    if manifest["files"]["study-bindings.json"]["records"] != len(bindings["bindings"]):
        raise ValueError("ANDA_BINDINGS_RECORD_COUNT_MISMATCH")
    anda_ids = {b["study_id"] for b in bindings["bindings"]}
    if {r["study_id"] for r in live_rows if r["record_type"] == "anda_study"} != anda_ids:
        raise ValueError("ANDA_BINDING_SET_MISMATCH")
    publication_ids = {p["study_id"] for p in publications["items"]}
    if {
        r["study_id"] for r in live_rows if r["record_type"] == "official_publication"
    } != publication_ids or publication_ids & anda_ids:
        raise ValueError("PUBLICATION_IDENTITY_SET_MISMATCH")
    return result


def _sha(path):
    with Path(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()
