"""P09 closed SECOP II reads for one accepted directory NIT; no IO and no joins.

The join itself (exact NIT -> provider code -> contract) belongs to P15. This
module only builds the bounded SoQL requests for the two pinned sources and
validates each response before any row can reach the join. Every value is a
literal source observation: names never select rows, no check digit is
stripped or appended, and contract values stay source amounts, never revenue.
"""

from __future__ import annotations

import re
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any

from cpdi_contracts import ContractViolation, canonical_json_hash
from cpdi_source_socrata.procurement_semantics import (
    COMPANY_PROCUREMENT_SCHEMA,
    CONTRACTS_SOURCE,
    PROVIDER_REGISTRY_SOURCE,
)

VERSION = "company-procurement-join/1"
HOST = "https://www.datos.gov.co"
REGISTRY_DATASET = PROVIDER_REGISTRY_SOURCE.rsplit(":", 1)[1]
CONTRACTS_DATASET = CONTRACTS_SOURCE.rsplit(":", 1)[1]
REGISTRY_URL = f"{HOST}/resource/{REGISTRY_DATASET}.json"
CONTRACTS_URL = f"{HOST}/resource/{CONTRACTS_DATASET}.json"
REGISTRY_METADATA_URL = f"{HOST}/api/views/{REGISTRY_DATASET}.json"
CONTRACTS_METADATA_URL = f"{HOST}/api/views/{CONTRACTS_DATASET}.json"
# Complete calendar signature cohorts plus the active cohort ceiling (override via max_year).
FIRST_PROCUREMENT_YEAR = 2022
LATEST_PROCUREMENT_YEAR = 2027


def procurement_years(current_year: int = LATEST_PROCUREMENT_YEAR) -> tuple[int, ...]:
    if type(current_year) is not int or current_year < FIRST_PROCUREMENT_YEAR:
        raise invalid("COMPANY_PROCUREMENT_YEAR_UNSUPPORTED")
    return tuple(range(FIRST_PROCUREMENT_YEAR, current_year + 1))


PROCUREMENT_YEARS = procurement_years()
MAX_PROVIDER_CODES = 10
REGISTRY_ROW_LIMIT = 50
REVERSE_ROW_LIMIT = 100
CONTRACT_ROW_LIMIT = 1000

_NIT_BASE = re.compile(r"[1-9][0-9]{8}")
_PROVIDER_CODE = re.compile(r"[0-9]{1,32}")
_SOURCE_ROW = re.compile(r"[A-Za-z0-9][A-Za-z0-9._~-]{0,127}")
_COUNT = re.compile(r"(?:0|[1-9][0-9]{0,11})")
_NIT_SEPARATORS = str.maketrans("", "", ".- ")


def invalid(code: str) -> ContractViolation:
    return ContractViolation(
        "La lectura de contratación no cumple el contrato de la fuente.", code=code
    )


def procurement_cohort(year: object, *, max_year: int | None = None) -> tuple[date, date]:
    """Half-open signature-year cohort; any other period is refused."""
    ceiling = LATEST_PROCUREMENT_YEAR if max_year is None else max_year
    if (
        type(year) is not int
        or type(ceiling) is not int
        or not FIRST_PROCUREMENT_YEAR <= year <= ceiling
    ):
        raise invalid("COMPANY_PROCUREMENT_YEAR_UNSUPPORTED")
    return date(year, 1, 1), date(year + 1, 1, 1)


def _nit_base(value: object) -> str:
    if not isinstance(value, str) or not _NIT_BASE.fullmatch(value):
        raise invalid("COMPANY_PROCUREMENT_IDENTIFIER_INVALID")
    return value


def supported_provider_code(value: object) -> bool:
    return (
        isinstance(value, str) and _PROVIDER_CODE.fullmatch(value) is not None and int(value) != 0
    )


def _codes(codes: object) -> tuple[str, ...]:
    if (
        not isinstance(codes, (list, tuple))
        or not 1 <= len(codes) <= MAX_PROVIDER_CODES
        or len(set(codes)) != len(codes)
        or not all(supported_provider_code(code) for code in codes)
    ):
        raise invalid("COMPANY_PROCUREMENT_PROVIDER_CODES_INVALID")
    return tuple(sorted(codes))


def _in(field: str, codes: tuple[str, ...]) -> str:
    return f"{field} IN (" + ",".join(f"'{code}'" for code in codes) + ")"


def _cohort_where(codes: tuple[str, ...], year: int, *, max_year: int | None = None) -> str:
    start, end = procurement_cohort(year, max_year=max_year)
    return (
        f"{_in('codigo_proveedor', codes)} AND "
        f"fecha_de_firma >= '{start.isoformat()}T00:00:00' AND "
        f"fecha_de_firma < '{end.isoformat()}T00:00:00'"
    )


def registry_query(nit_base: str) -> list[tuple[str, str]]:
    """Registry rows whose separator-free NIT equals the exact directory base."""
    value = _nit_base(nit_base)
    return [
        ("$select", ":id AS source_row_id,nit,codigo,fecha_creacion"),
        (
            "$where",
            f"replace(replace(replace(nit, '.', ''), '-', ''), ' ', '') = '{value}'",
        ),
        ("$order", ":id ASC"),
        ("$limit", str(REGISTRY_ROW_LIMIT + 1)),
    ]


def reverse_query(codes: tuple[str, ...] | list[str]) -> list[tuple[str, str]]:
    """Every registry row carrying a selected code, without a time or status filter."""
    selected = _codes(codes)
    return [
        ("$select", ":id AS source_row_id,nit,codigo"),
        ("$where", _in("codigo", selected)),
        ("$order", ":id ASC"),
        ("$limit", str(REVERSE_ROW_LIMIT + 1)),
    ]


def contract_groups_query(
    codes: tuple[str, ...] | list[str], year: int, *, max_year: int | None = None
) -> list[tuple[str, str]]:
    selected = _codes(codes)
    return [
        (
            "$select",
            "codigo_proveedor,count(*) AS records,count(id_contrato) AS contract_ids,"
            "count(distinct id_contrato) AS distinct_contract_ids,"
            "count(valor_del_contrato) AS value_count,sum(valor_del_contrato) AS value_sum",
        ),
        ("$where", _cohort_where(selected, year, max_year=max_year)),
        ("$group", "codigo_proveedor"),
        ("$order", "codigo_proveedor ASC"),
        ("$limit", str(MAX_PROVIDER_CODES + 1)),
    ]


def undated_groups_query(codes: tuple[str, ...] | list[str]) -> list[tuple[str, str]]:
    selected = _codes(codes)
    return [
        ("$select", "codigo_proveedor,count(*) AS records"),
        ("$where", f"{_in('codigo_proveedor', selected)} AND fecha_de_firma IS NULL"),
        ("$group", "codigo_proveedor"),
        ("$order", "codigo_proveedor ASC"),
        ("$limit", str(MAX_PROVIDER_CODES + 1)),
    ]


def contract_rows_query(
    codes: tuple[str, ...] | list[str], year: int, *, max_year: int | None = None
) -> list[tuple[str, str]]:
    selected = _codes(codes)
    fields = list(COMPANY_PROCUREMENT_SCHEMA[CONTRACTS_SOURCE])
    return [
        ("$select", ":id AS source_row_id," + ",".join(fields)),
        ("$where", _cohort_where(selected, year, max_year=max_year)),
        ("$order", "fecha_de_firma ASC,:id ASC"),
        ("$limit", str(CONTRACT_ROW_LIMIT + 1)),
    ]


def query_sha256(query: list[tuple[str, str]]) -> str:
    return canonical_json_hash([list(pair) for pair in query])


def validate_procurement_metadata(source_identity: str, payload: object) -> dict[str, Any]:
    """Pinned used-field types and the current data revision of one source."""
    expected = COMPANY_PROCUREMENT_SCHEMA.get(source_identity)
    dataset = source_identity.rsplit(":", 1)[-1]
    if expected is None or not isinstance(payload, dict) or payload.get("id") != dataset:
        raise invalid("COMPANY_PROCUREMENT_METADATA_INVALID")
    if payload.get("licenseId") != "CC_40_BY_SA":
        raise invalid("COMPANY_PROCUREMENT_LICENSE_CHANGED")
    revision = payload.get("rowsUpdatedAt")
    if type(revision) not in (str, int) or not re.fullmatch(r"[1-9][0-9]{0,19}", str(revision)):
        raise invalid("COMPANY_PROCUREMENT_REVISION_INVALID")
    columns = payload.get("columns")
    if not isinstance(columns, list):
        raise invalid("COMPANY_PROCUREMENT_SCHEMA_CHANGED")
    actual: dict[str, str] = {}
    for column in columns:
        if not isinstance(column, dict) or not isinstance(column.get("fieldName"), str):
            raise invalid("COMPANY_PROCUREMENT_SCHEMA_CHANGED")
        field = column["fieldName"]
        if field in expected:
            if field in actual or column.get("dataTypeName") != expected[field]:
                raise invalid("COMPANY_PROCUREMENT_SCHEMA_CHANGED")
            actual[field] = column["dataTypeName"]
    if actual != expected:
        raise invalid("COMPANY_PROCUREMENT_SCHEMA_CHANGED")
    return {"rows_updated_at": int(revision), "schema_sha256": canonical_json_hash(actual)}


def _rows(payload: object, limit: int, allowed: set[str]) -> list[dict[str, Any]]:
    if not isinstance(payload, list) or len(payload) > limit + 1:
        raise invalid("COMPANY_PROCUREMENT_RESPONSE_INVALID")
    rows, seen = [], set()
    for raw in payload:
        if not isinstance(raw, dict) or set(raw) - allowed:
            raise invalid("COMPANY_PROCUREMENT_RESPONSE_INVALID")
        if any(value is not None and not isinstance(value, str) for value in raw.values()):
            raise invalid("COMPANY_PROCUREMENT_RESPONSE_INVALID")
        if any(isinstance(value, str) and len(value) > 500 for value in raw.values()):
            raise invalid("COMPANY_PROCUREMENT_RESPONSE_INVALID")
        if "source_row_id" in allowed:
            row_id = raw.get("source_row_id")
            if not isinstance(row_id, str) or not _SOURCE_ROW.fullmatch(row_id):
                raise invalid("COMPANY_PROCUREMENT_SOURCE_ROW_INVALID")
            if row_id in seen:
                raise invalid("COMPANY_PROCUREMENT_DUPLICATE_ROWS")
            seen.add(row_id)
        rows.append(raw)
    return rows


def _identifier_digits(value: object) -> str | None:
    """Separator-free digits, or ``None`` when the literal is not an identifier."""
    if not isinstance(value, str):
        return None
    digits = value.strip().translate(_NIT_SEPARATORS)
    return digits if digits.isascii() and digits.isdigit() else None


def _date(value: object, code: str) -> date | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise invalid(code)
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        raise invalid(code) from None
    if parsed.utcoffset() is not None:
        # A floating calendar date in the source; an offset would change the day.
        raise invalid(code)
    return parsed.date()


def _count(value: object) -> int:
    if not isinstance(value, str) or not _COUNT.fullmatch(value):
        raise invalid("COMPANY_PROCUREMENT_COUNT_INVALID")
    return int(value)


def _amount(value: object) -> Decimal | None:
    """A finite non-negative source amount; anything else is not a usable value."""
    if not isinstance(value, str):
        return None
    try:
        number = Decimal(value.strip())
    except InvalidOperation:
        return None
    return number if number.is_finite() and number >= 0 else None


def normalize_registry_rows(payload: object, nit_base: str) -> list[dict[str, Any]]:
    """Registry rows for exactly one directory NIT; extra rows or scope fail closed."""
    base = _nit_base(nit_base)
    fields = {"source_row_id", "nit", "codigo", "fecha_creacion"}
    raw_rows = _rows(payload, REGISTRY_ROW_LIMIT, fields)
    if len(raw_rows) > REGISTRY_ROW_LIMIT:
        raise invalid("COMPANY_PROCUREMENT_REGISTRY_BOUND_EXCEEDED")
    rows = []
    for raw in raw_rows:
        if _identifier_digits(raw.get("nit")) != base:
            raise invalid("COMPANY_PROCUREMENT_SCOPE_MISMATCH")
        code = raw.get("codigo")
        code = code.strip() if isinstance(code, str) and code.strip() else None
        rows.append(
            {
                "source_row_id": raw["source_row_id"],
                "provider_code": code if supported_provider_code(code) else None,
                "code_status": "supported"
                if supported_provider_code(code)
                else "missing"
                if code is None
                else "unsupported",
                "registered_on": _date(
                    raw.get("fecha_creacion"), "COMPANY_PROCUREMENT_REGISTRY_DATE_INVALID"
                ),
            }
        )
    return rows


def normalize_reverse_rows(
    payload: object, codes: tuple[str, ...] | list[str], nit_base: str
) -> list[dict[str, Any]]:
    """Per-row code ownership as a boolean; other identifiers are never retained."""
    selected, base = set(_codes(codes)), _nit_base(nit_base)
    raw_rows = _rows(payload, REVERSE_ROW_LIMIT, {"source_row_id", "nit", "codigo"})
    if len(raw_rows) > REVERSE_ROW_LIMIT:
        raise invalid("COMPANY_PROCUREMENT_REVERSE_BOUND_EXCEEDED")
    rows = []
    for raw in raw_rows:
        code = raw.get("codigo")
        if not isinstance(code, str) or code.strip() not in selected:
            raise invalid("COMPANY_PROCUREMENT_SCOPE_MISMATCH")
        rows.append(
            {
                "provider_code": code.strip(),
                "same_identifier": _identifier_digits(raw.get("nit")) == base,
            }
        )
    return rows


def normalize_contract_groups(
    payload: object, codes: tuple[str, ...] | list[str], *, undated: bool = False
) -> list[dict[str, Any]]:
    """Source-native grouped counts; each group must be one requested code."""
    selected = set(_codes(codes))
    fields = (
        {"codigo_proveedor", "records"}
        if undated
        else {
            "codigo_proveedor",
            "records",
            "contract_ids",
            "distinct_contract_ids",
            "value_count",
            "value_sum",
        }
    )
    raw_rows = _rows(payload, MAX_PROVIDER_CODES, fields)
    groups, seen = [], set()
    for raw in raw_rows:
        code = raw.get("codigo_proveedor")
        if code not in selected or code in seen:
            raise invalid("COMPANY_PROCUREMENT_GROUP_INVALID")
        seen.add(code)
        group: dict[str, Any] = {"provider_code": code, "records": _count(raw.get("records"))}
        if not undated:
            group.update(
                contract_ids=_count(raw.get("contract_ids")),
                distinct_contract_ids=_count(raw.get("distinct_contract_ids")),
                value_count=_count(raw.get("value_count")),
            )
            value_sum = raw.get("value_sum")
            group["value_sum"] = None if value_sum is None else _amount(value_sum)
            if (
                not group["distinct_contract_ids"] <= group["contract_ids"] <= group["records"]
                or group["value_count"] > group["records"]
                or (group["value_count"] > 0) != (group["value_sum"] is not None)
            ):
                raise invalid("COMPANY_PROCUREMENT_GROUP_INVALID")
        if group["records"] < 1:
            raise invalid("COMPANY_PROCUREMENT_GROUP_INVALID")
        groups.append(group)
    return groups


def normalize_contract_rows(
    payload: object,
    codes: tuple[str, ...] | list[str],
    year: int,
    *,
    max_year: int | None = None,
) -> tuple[list[dict[str, Any]], bool]:
    """Contract rows of the requested codes and cohort; a sentinel marks truncation."""
    selected = set(_codes(codes))
    start, end = procurement_cohort(year, max_year=max_year)
    fields = {"source_row_id", *COMPANY_PROCUREMENT_SCHEMA[CONTRACTS_SOURCE]}
    raw_rows = _rows(payload, CONTRACT_ROW_LIMIT, fields)
    rows = []
    for raw in raw_rows:
        code = raw.get("codigo_proveedor")
        signed = _date(raw.get("fecha_de_firma"), "COMPANY_PROCUREMENT_SIGNATURE_DATE_INVALID")
        if code not in selected or signed is None or not start <= signed < end:
            raise invalid("COMPANY_PROCUREMENT_SCOPE_MISMATCH")
        contract_id = raw.get("id_contrato")
        buyer = raw.get("nit_entidad")
        literal_value = raw.get("valor_del_contrato")
        amount = _amount(literal_value)
        rows.append(
            {
                "source_row_id": raw["source_row_id"],
                "provider_code": code,
                "contract_id": contract_id.strip()
                if isinstance(contract_id, str) and contract_id.strip()
                else None,
                "buyer_identifier": buyer
                if isinstance(buyer, str) and _identifier_digits(buyer) == buyer
                else None,
                "buyer_name": (raw.get("nombre_entidad") or "").strip() or None,
                "signature_date": signed,
                "registered_value": amount,
                "value_status": "present"
                if amount is not None
                else "missing"
                if literal_value is None
                else "invalid",
                "source_status": (raw.get("estado_contrato") or "").strip() or None,
            }
        )
    truncated = len(rows) > CONTRACT_ROW_LIMIT
    return rows[:CONTRACT_ROW_LIMIT], truncated


__all__ = [
    "CONTRACTS_DATASET",
    "CONTRACTS_METADATA_URL",
    "CONTRACTS_SOURCE",
    "CONTRACTS_URL",
    "CONTRACT_ROW_LIMIT",
    "FIRST_PROCUREMENT_YEAR",
    "HOST",
    "LATEST_PROCUREMENT_YEAR",
    "MAX_PROVIDER_CODES",
    "PROCUREMENT_YEARS",
    "PROVIDER_REGISTRY_SOURCE",
    "REGISTRY_DATASET",
    "REGISTRY_METADATA_URL",
    "REGISTRY_ROW_LIMIT",
    "REGISTRY_URL",
    "REVERSE_ROW_LIMIT",
    "VERSION",
    "contract_groups_query",
    "contract_rows_query",
    "normalize_contract_groups",
    "normalize_contract_rows",
    "normalize_registry_rows",
    "normalize_reverse_rows",
    "procurement_cohort",
    "procurement_years",
    "query_sha256",
    "registry_query",
    "reverse_query",
    "supported_provider_code",
    "undated_groups_query",
    "validate_procurement_metadata",
]
