"""Closed, evidence-preserving market context over an initialized SurveyReads.

No source requests, builders, microdata, inferred joins or arbitrary calculations.
The source-specific reader replays the retained official publication evidence;
this layer selects twelve explicitly reviewed cells, not meanings guessed from
survey titles or variable codes. See docs/UNDERUSED_DATA_PRODUCT_MATRIX.md.
"""

from __future__ import annotations

import math
import re
from copy import deepcopy
from typing import Any

from cpdi_contracts import ContractViolation, NotFound, canonical_json_hash

from .survey_reads import SurveyReads

VERSION = "survey-briefs/1"
BRIEF_ID = "digital-access-ai-use/1"
MAX_ITEMS = 20
_TERMS = frozenset(
    "digital internet conectividad connectivity acceso access inteligencia artificial ai ia".split()
)
_AI_POPULATION = (
    "TOTAL PERSONAS DE 5 Y MÁS AÑOS QUE USARON HERRAMIENTAS DE INTELIGENCIA "
    "ARTIFICIAL A TRAVÉS DE INTERNET"
)
# These are explicit annex cell/domain assignments, not a geography crosswalk.
_SECTIONS = (
    {
        "section_id": "household-internet-access",
        "question": "¿Qué porcentaje de hogares tenía acceso a internet en 2025?",
        "study_id": "905",
        "family": "ECV",
        "period": "2025",
        "population": "Hogares",
        "prefix": "dane-ecv-2025-internet-",
        "source_url": "https://www.dane.gov.co/files/operaciones/ECV/anex-ECV-Series-2025.xlsx",
        "source_sha256": "cc5b59fe5cb6998d14c9391ae2c38760c9c67b6450789a9eda22a07b27ea221d",
        "worksheet": "Cuadro 7",
        "cells": (
            ("BV16", "national", "Total nacional"),
            ("BV17", "national_area", "Cabecera"),
            ("BV18", "national_area", "Centros poblados y rural disperso"),
        ),
    },
    {
        "section_id": "activities-among-ai-users",
        "question": (
            "Entre las personas de 5 años y más que usaron IA por internet en 2024, "
            "¿qué actividades realizaron?"
        ),
        "study_id": "909",
        "family": "ENTIC Hogares",
        "period": "2024",
        "population": _AI_POPULATION,
        "prefix": "dane-entic-2024-ai-activity-",
        "source_url": "https://www.dane.gov.co/files/operaciones/ENTIC/anex-ENTICHogares-2024.xlsx",
        "source_sha256": "6283b263022f53beeeac489c4b8aa9246fefe24653521929b0ab35439d4441e7",
        "worksheet": "Mod.4-10",
        "cells": tuple(
            (f"{column}{row}", level, label)
            for row, level, label in (
                (16, "national", "TOTAL NACIONAL"),
                (19, "national_area", "CABECERA"),
                (22, "national_area", "CENTROS POBLADOS Y RURAL DISPERSO"),
            )
            for column in ("J", "P", "V")
        ),
    },
)


def _require(condition: bool, code: str = "SURVEY_BRIEF_EVIDENCE_MISMATCH") -> None:
    if not condition:
        raise ContractViolation("Survey brief evidence or scope is invalid.", code=code)


def _validate(row: dict, spec: dict, cell: str, level: str, label: str) -> None:
    for field in ("study_id", "family", "period", "population", "source_url", "source_sha256"):
        _require(row.get(field) == spec[field])
    _require(row.get("unit") == "percent")
    _require(row.get("status") == "verified_published_aggregate_scoped")
    _require(row.get("record_type") == "anda_study")
    _require(row.get("anda_study_id") == spec["study_id"] and row.get("unbound_anda") is False)
    _require(row.get("geography") == {"level": level, "code": None, "label": label})
    locator = row.get("source_locator")
    _require(isinstance(locator, dict))
    _require(locator.get("worksheet") == spec["worksheet"] and locator.get("cell") == cell)
    _require(bool(locator.get("context_cells")) and bool(row.get("label")))
    value = row.get("value")
    _require(type(value) in (int, float) and math.isfinite(value) and 0 <= value <= 100)
    # Keep missing uncertainty as null, not zero or fabricated confidence.
    _require("confidence_interval" in row and isinstance(row.get("limitations"), list))


class SurveyBriefReads:
    """Compose only the hash-validated public indicators of an existing reader.

    ``query`` is discovery text, not a request to estimate an arbitrary outcome.
    Family filters select an exact published family; limit affects presentation,
    never the source universe or a calculation. At most two <=100-row local reads.
    """

    def __init__(self, survey_reads: SurveyReads):
        self.reader = survey_reads

    def build(self, query: str = "", family: str = "", limit: int = 20) -> dict[str, Any]:
        _require(type(limit) is int and 1 <= limit <= MAX_ITEMS, "SURVEY_BRIEF_BOUNDS")
        _require(isinstance(query, str) and len(query) <= 120, "SURVEY_BRIEF_BOUNDS")
        _require(isinstance(family, str) and len(family) <= 80, "SURVEY_BRIEF_BOUNDS")
        terms = re.findall(r"[^\W_]+", query.casefold())
        _require(len(terms) <= 16, "SURVEY_BRIEF_BOUNDS")
        specs = [s for s in _SECTIONS if not family or family == s["family"]]
        if query.strip() and not _TERMS.intersection(terms):
            specs = []
        revision = self.reader.revision
        result: dict[str, Any] = {
            "version": VERSION,
            "brief_id": BRIEF_ID,
            "title": "Acceso digital y actividades entre usuarios de IA",
            "question": (
                "¿Qué contexto publicado tenemos sobre acceso de hogares a internet "
                "y, por separado, actividades de quienes ya usan IA?"
            ),
            "query": query,
            "query_role": "discovery_only",
            "family": family,
            "status": "no_matching_brief",
            "items": [],
            "total": 0,
            "truncated": False,
            "limit": limit,
            "sections": [],
            "comparisons": [],
            "limitations": [
                "Fixed published context, not an answer to arbitrary discovery text.",
                "ECV 2025 households and ENTIC 2024 AI users have different years "
                "and denominators.",
                "No cross-survey subtraction, ratio, trend, population join "
                "or geographic crosswalk.",
                "Within-section domains are displayed separately, not summed "
                "or significance-tested.",
                "AI activities are not an exclusive partition; "
                "their percentages must not be added.",
                "No demand, willingness-to-pay, causal effect, lead score or individual inference.",
                "Only these selected published cells are covered, not entire studies or sources.",
            ],
            "unanswered_questions": [
                "What share of all people or all internet users uses AI?",
                "How many prospective customers or paying customers are there?",
                "What is the estimate for a specific department, municipality or company?",
                "Did access or AI use grow between 2024 and 2025?",
            ],
            "registry_revision": revision,
            "source_revisions": {},
        }
        all_rows = []
        for spec in specs:
            try:
                page = self.reader.indicators(spec["study_id"], offset=0, limit=100, query="")
            except NotFound:
                page = {"status": "not_materialized", "items": [], "total": 0}
            _require(page["status"] in {"published_estimates", "not_materialized"})
            _require(type(page["total"]) is int and 0 <= page["total"] <= 100)
            _require(len(page["items"]) == page["total"])
            if page.get("source_revisions"):
                if result["source_revisions"]:
                    _require(result["source_revisions"] == page["source_revisions"])
                result["source_revisions"] = deepcopy(page["source_revisions"])
            expected = {
                spec["prefix"] + cell.lower(): (cell, level, label)
                for cell, level, label in spec["cells"]
            }
            selected = {}
            for row in page["items"]:
                key = row.get("indicator_id")
                if key in expected:
                    _require(key not in selected)
                    _validate(row, spec, *expected[key])
                    selected[key] = deepcopy(row)
            if selected:
                _require(bool(result["source_revisions"]))
            all_rows.extend(selected[key] for key in expected if key in selected)
            result["sections"].append(
                {
                    **{
                        k: spec[k]
                        for k in (
                            "section_id",
                            "question",
                            "study_id",
                            "family",
                            "period",
                            "population",
                        )
                    },
                    "unit": "percent",
                    "expected_count": len(expected),
                    "available_count": len(selected),
                    "missing_indicator_ids": [key for key in expected if key not in selected],
                    "indicator_ids": [key for key in expected if key in selected],
                }
            )
        _require(self.reader.revision == revision, "SURVEY_BRIEF_RELEASE_CHANGED")
        result["total"] = len(all_rows)
        result["items"] = all_rows[:limit]
        result["truncated"] = len(all_rows) > limit
        displayed = {row["indicator_id"] for row in result["items"]}
        for section in result["sections"]:
            section["indicator_ids"] = [k for k in section["indicator_ids"] if k in displayed]
        if specs:
            result["status"] = (
                "not_materialized"
                if not all_rows
                else "partial_context"
                if any(s["missing_indicator_ids"] for s in result["sections"])
                else "published_context"
            )
        result["result_hash"] = canonical_json_hash(result)
        return result
