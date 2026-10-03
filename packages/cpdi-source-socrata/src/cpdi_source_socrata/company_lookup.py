"""Closed organization discovery in the reviewed Supersociedades publication.

This is a source observation, not a universal registry or canonical entity.
No fields from personal providers, contacts or representatives are requested.
"""

from __future__ import annotations

import re
from typing import Literal

from cpdi_contracts import ContractViolation

from .number_literals import integer_literal

DATASET = "6cat-2gcs"
URL = f"https://www.datos.gov.co/resource/{DATASET}.json"
VERSION = "supersoc-organization-lookup/1"
FIELDS = (
    "nit",
    "raz_n_social",
    "departamento_domicilio",
    "ciudad_domicilio",
    "ciiu",
    "a_o_de_corte",
)
ROW_LIMIT = 101


def lookup_query(kind: Literal["nit", "name"], value: str) -> list[tuple[str, str]]:
    value = value.strip()
    if kind == "nit":
        # No silent removal of a check digit, leading zero or identifier scheme.
        if not re.fullmatch(r"[1-9][0-9]{8}", value):
            raise ContractViolation("Use the nine-digit base NIT.", code="LOOKUP_NIT_INVALID")
        predicate = f"nit='{value}'"
    elif (
        kind == "name"
        and 3 <= len(value) <= 120
        and all(c.isalnum() or c in " .,&'()-" for c in value)
        and any(c.isalpha() for c in value)
    ):
        literal = value.upper().replace("'", "''")
        predicate = f"upper(raz_n_social) like '%{literal}%'"
    else:
        raise ContractViolation("Use a company name or base NIT.", code="LOOKUP_QUERY_INVALID")
    return [
        ("$select", ",".join(FIELDS)),
        ("$where", predicate),
        ("$order", "a_o_de_corte DESC,nit,raz_n_social,:id"),
        ("$limit", str(ROW_LIMIT)),
    ]


def normalize_lookup(payload: object) -> dict:
    if not isinstance(payload, list) or len(payload) > ROW_LIMIT:
        raise ContractViolation("Company source failed validation.", code="LOOKUP_SOURCE_INVALID")
    observed = []
    for row in payload:
        if not isinstance(row, dict) or set(row) - set(FIELDS):
            raise ContractViolation(
                "Company fields failed validation.", code="LOOKUP_SOURCE_INVALID"
            )
        if not all(isinstance(value, str) and len(value) <= 500 for value in row.values()):
            raise ContractViolation(
                "Company types failed validation.", code="LOOKUP_SOURCE_INVALID"
            )
        # nit and a_o_de_corte are Socrata numbers: "899999068" and "899999068.00"
        # are the same value; any other fraction still fails the checks below.
        nit = integer_literal(row.get("nit"))
        if (
            nit is None
            or not re.fullmatch(r"[1-9][0-9]{8}", nit)
            or not row.get("raz_n_social", "").strip()
        ):
            raise ContractViolation(
                "Company identifier failed validation.", code="LOOKUP_SOURCE_INVALID"
            )
        year = row.get("a_o_de_corte")
        if year is not None:
            year = integer_literal(year)
            if year is None or not re.fullmatch(r"20[0-9]{2}", year):
                raise ContractViolation(
                    "Company year failed validation.", code="LOOKUP_SOURCE_INVALID"
                )
        observed.append(
            {
                "nit": nit,
                "name": row["raz_n_social"],
                "department_label": row.get("departamento_domicilio"),
                "municipality_label": row.get("ciudad_domicilio"),
                "ciiu_literal": row.get("ciiu"),
                "source_year": int(year) if year else None,
                "identifier_scheme": "NIT_CO_BASE",
                "identity_status": "source_observation_not_canonical",
            }
        )
    # Keep differing names/year observations; do not collapse an identity conflict.
    unique = {tuple(row.values()): row for row in observed[:100]}
    return {
        "observations": list(unique.values()),
        "source_rows": len(observed),
        "truncated": len(observed) == ROW_LIMIT,
        "coverage": "supersoc_publication_only_not_all_companies",
        "auto_merge": False,
    }
