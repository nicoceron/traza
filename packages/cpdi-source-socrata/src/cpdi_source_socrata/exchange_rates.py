"""Source-scoped TRM units and date joins; never infer a financial fact's currency.

Authority: Banco de la Republica, Tasas_otras_monedas.pdf page 1, and the
Superfinanciera 32sa-8pi3 source's four literal fields. A TRM observation is COP
per USD, not an executable bank quote. Validate a retained or bounded response
before lookup; no interpolation, implicit time-zone conversion or fall-forward.
"""

import re
from datetime import date
from decimal import Decimal
from itertools import pairwise

from cpdi_contracts import ContractViolation

TRM_SOURCE_IDENTITY = "www.datos.gov.co:32sa-8pi3"
TRM_VERSION = "superfinanciera-trm-intervals/1"
TRM_FIELDS = frozenset({"valor", "unidad", "vigenciadesde", "vigenciahasta"})
TRM_ROW_LIMIT = 20_000


def _reject(code):
    raise ContractViolation("TRM source scope or interval failed validation.", code=code)


def _calendar_date(value):
    if not isinstance(value, str) or not re.fullmatch(
        r"\d{4}-\d{2}-\d{2}(?:T00:00:00(?:\.000)?)?", value
    ):
        _reject("TRM_DATE_INVALID")
    try:
        return date.fromisoformat(value[:10])
    except ValueError:
        _reject("TRM_DATE_INVALID")


def normalize_trm_rates(payload, *, source_identity=TRM_SOURCE_IDENTITY):
    """Validate every supplied row and interval. No whole-source coverage inference."""
    if source_identity != TRM_SOURCE_IDENTITY:
        _reject("TRM_SOURCE_IDENTITY_INVALID")
    if not isinstance(payload, list) or not 1 <= len(payload) <= TRM_ROW_LIMIT:
        _reject("TRM_ROW_BOUND")
    normalized = []
    for row in payload:
        if not isinstance(row, dict) or set(row) != TRM_FIELDS:
            _reject("TRM_FIELD_SET_INVALID")
        if row["unidad"] != "COP":
            _reject("TRM_UNIT_INVALID")
        value = row["valor"]
        if (
            not isinstance(value, str)
            or len(value) > 32
            or not re.fullmatch(r"\d+(?:\.\d+)?", value)
        ):
            _reject("TRM_VALUE_INVALID")
        rate = Decimal(value)
        if rate <= 0:
            _reject("TRM_VALUE_INVALID")
        start, end = _calendar_date(row["vigenciadesde"]), _calendar_date(row["vigenciahasta"])
        if end < start:
            _reject("TRM_INTERVAL_REVERSED")
        normalized.append(
            {
                "cop_per_usd": value,
                "base_currency": "USD",
                "quote_currency": "COP",
                "scale": 1,
                "valid_from": start.isoformat(),
                "valid_through": end.isoformat(),
                "source_identity": source_identity,
                "normalization_version": TRM_VERSION,
            }
        )
    normalized.sort(key=lambda row: (row["valid_from"], row["valid_through"]))
    for previous, current in pairwise(normalized):
        if current["valid_from"] <= previous["valid_through"]:
            _reject("TRM_INTERVAL_OVERLAP")
    return normalized


def trm_for_date(payload, day, *, source_identity=TRM_SOURCE_IDENTITY):
    """Many facts may reference one valid interval; an uncovered date is not guessed."""
    if not isinstance(day, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", day):
        _reject("TRM_JOIN_DATE_INVALID")
    _calendar_date(day)
    rates = normalize_trm_rates(payload, source_identity=source_identity)
    matches = [r for r in rates if r["valid_from"] <= day <= r["valid_through"]]
    if len(matches) != 1:
        _reject("TRM_JOIN_DATE_UNCOVERED")
    return matches[0]


def trm_mapping_contract():
    return {
        "mapping_id": TRM_VERSION,
        "source_identity": TRM_SOURCE_IDENTITY,
        "grain": "one COP-per-USD reference rate per inclusive validity-date interval",
        "statistical_scope": "Colombia reference exchange rate, not an executable dealer quote",
        "current_source_verified": False,
        "whole_resource_usable": False,
        "fields": [
            {
                "source": "valor",
                "target": "ExchangeRate.quote_per_base",
                "unit": "COP_per_USD",
                "rule": "Positive exact decimal, scale 1; no rounding or inverse substitution.",
            },
            {
                "source": "unidad",
                "target": "ExchangeRate.quote_currency",
                "rule": (
                    "Literal COP required; USD base comes from TRM definition, "
                    "not from arbitrary field labels."
                ),
            },
            {
                "source": "vigenciadesde",
                "target": "ExchangeRate.valid_from",
                "rule": "Source calendar-date start; no UTC conversion.",
            },
            {
                "source": "vigenciahasta",
                "target": "ExchangeRate.valid_through",
                "rule": (
                    "Inclusive source calendar-date end. "
                    "Reject overlapping intervals and uncovered join dates."
                ),
            },
        ],
        "join": {
            "type": "many_to_one_date_interval",
            "right_partition_overlap": "reject",
            "missing_match": "reject",
            "financial_fact_currency_inferred": False,
        },
        "warnings": [
            "No automatic conversion of unverified company monetary fields.",
            "Partition validation does not prove currentness or atomic full-source coverage.",
            "TRM is not a bank's buy/sell quote; historical calculation methodology may differ.",
        ],
        "documentation": [
            "https://www.banrep.gov.co/sites/default/files/Tasas_otras_monedas.pdf",
            "https://www.superfinanciera.gov.co/publicaciones/10100375/informes-y-cifrascifrasestablecimientos-de-creditoinformacion-periodicadiariatasa-de-cambio-representativa-del-mercado-trmantecedentes-normativos-trm-10100375/",
        ],
    }
