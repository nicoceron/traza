"""Shared key normalisers for retained tables, as DuckDB SQL macros.

Every rule is SQL so a build applies it to millions of rows inside DuckDB's
memory bound; ``KeyNormaliser`` evaluates the same macros on small batches for
tests and request parsing, so there is exactly one implementation.

* Text: surrounding whitespace (including no-break spaces) removed; a declared
  "not published" token such as ``No Definido`` becomes NULL.
* NIT: see ``NitKey``. The check digit is the DIAN modulus-11 algorithm with
  weights 41…3 (``cpdi_source_socrata.company_directory.check_digit`` is the
  reference implementation; tests compare both).
* UNSPSC: ``V1.31162800``, ``V131162800`` and ``31162800`` become ``31162800``;
  anything that is not an 8-digit code is NULL. Lists (``V180111600, V180111700``
  or ``80111600;80161500``) become the sorted list of their readable codes.
* DIVIPOLA: exact match of the accent/case/punctuation-folded label against
  the reviewed DANE reference plus a reviewed alias list; no fuzzy matching.
* Dates: ``YYYY-MM-DD[THH:MM:SS.fff]`` floating timestamps become DATE or a
  naive TIMESTAMP holding America/Bogota wall-clock time (no DST since 1993).
"""

# Identifiers come from reviewed definitions and are validated; values are bound
# parameters or escaped literals of fixed code constants.
# ruff: noqa: S608

from __future__ import annotations

import hashlib
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any

import duckdb
import pyarrow as pa

from cpdi_contracts import ContractViolation, canonical_json_hash

# Characters stripped from both ends of every text value: space, tab, LF, CR, NBSP.
_TRIM = "chr(32) || chr(9) || chr(10) || chr(13) || chr(160)"
NIT_WEIGHTS = (41, 37, 29, 23, 19, 17, 13, 7, 3)
_NIT_SUM = " + ".join(
    f"{weight} * CAST(substr(b, {position}, 1) AS INTEGER)"
    for position, weight in enumerate(NIT_WEIGHTS, start=1)
)
# Document types and supplier kinds (folded) that identify a natural person;
# their numbers are never claimed as NITs. Observed in SECOP II on 2026-10-03.
NATURAL_PERSON_KINDS = (
    "cedula de ciudadania",
    "cedula de extranjeria",
    "tarjeta de identidad",
    "pasaporte",
    "registro civil",
    "permiso especial de permanencia",
    "permiso por proteccion temporal",
    "persona natural colombiana",
    "persona natural extranjera",
    "empresario individual",
)
_MONTHS = (
    "enero",
    "febrero",
    "marzo",
    "abril",
    "mayo",
    "junio",
    "julio",
    "agosto",
    "septiembre",
    "octubre",
    "noviembre",
    "diciembre",
)
_DATE_TEXT = r"'[0-9]{4}-[0-9]{2}-[0-9]{2}([T ][0-9]{2}:[0-9]{2}(:[0-9]{2}(\.[0-9]{1,9})?)?)?'"


def _sql_list(values: Sequence[str]) -> str:
    return "[" + ", ".join("'" + value.replace("'", "''") + "'" for value in values) + "]"


NORMALISER_MACROS: tuple[str, ...] = (
    f"CREATE OR REPLACE TEMP MACRO cpdi_trim(v) AS trim(v, {_TRIM})",
    # A value is missing when NULL, blank, or one of the column's lowercase tokens.
    "CREATE OR REPLACE TEMP MACRO cpdi_clean(v, tokens) AS ("
    "CASE WHEN v IS NULL OR cpdi_trim(v) = '' THEN NULL "
    "WHEN list_contains(tokens, lower(cpdi_trim(v))) THEN NULL ELSE cpdi_trim(v) END)",
    "CREATE OR REPLACE TEMP MACRO cpdi_norm_name(v) AS "
    "nullif(trim(regexp_replace(strip_accents(lower(v)), '[^a-z0-9]+', ' ', 'g')), '')",
    "CREATE OR REPLACE TEMP MACRO cpdi_search_text(v) AS "
    "nullif(trim(regexp_replace(strip_accents(lower(v)), '\\s+', ' ', 'g')), '')",
    "CREATE OR REPLACE TEMP MACRO cpdi_digits(v) AS "
    "nullif(regexp_replace(coalesce(v, ''), '[^0-9]', '', 'g'), '')",
    # --- NIT -----------------------------------------------------------------
    # Separators removed; a 1-2 zero decimal fraction (899999068.00) dropped.
    "CREATE OR REPLACE TEMP MACRO cpdi_nit_compact(v) AS regexp_replace("
    "regexp_replace(upper(cpdi_trim(v)), '\\.0{1,2}$', ''), '[\\s.,' || chr(160) || ']', '', 'g')",
    f"CREATE OR REPLACE TEMP MACRO cpdi_nit_check_digit(b) AS (CASE WHEN "
    f"regexp_full_match(b, '[89][0-9]{{8}}') THEN "
    f"['0', '1', '9', '8', '7', '6', '5', '4', '3', '2', '1'][({_NIT_SUM}) % 11 + 1] END)",
    "CREATE OR REPLACE TEMP MACRO cpdi_natural_person(kind) AS "
    f"coalesce(list_contains({_sql_list(NATURAL_PERSON_KINDS)}, cpdi_norm_name(kind)), false)",
    "CREATE OR REPLACE TEMP MACRO cpdi_nit_form(v, kind) AS (CASE "
    "WHEN cpdi_digits(v) IS NULL THEN 'missing' "
    "WHEN cpdi_natural_person(kind) THEN 'other_id' "
    "WHEN regexp_full_match(cpdi_nit_compact(v), '[0-9]+-[0-9]') THEN (CASE "
    "  WHEN NOT regexp_full_match(cpdi_nit_compact(v), '[89][0-9]{8}-[0-9]') THEN 'other_id' "
    "  WHEN cpdi_nit_check_digit(left(cpdi_nit_compact(v), 9)) = right(cpdi_nit_compact(v), 1) "
    "  THEN 'nit_dv' ELSE 'dv_mismatch' END) "
    "WHEN regexp_full_match(cpdi_nit_compact(v), '[89][0-9]{8}-?') THEN 'nit' "
    "WHEN regexp_full_match(cpdi_nit_compact(v), '[89][0-9]{9}') THEN (CASE "
    "  WHEN cpdi_nit_check_digit(left(cpdi_nit_compact(v), 9)) = right(cpdi_nit_compact(v), 1) "
    "  THEN 'nit_dv' ELSE 'dv_mismatch' END) "
    "ELSE 'other_id' END)",
    "CREATE OR REPLACE TEMP MACRO cpdi_nit_base(v, kind) AS (CASE WHEN "
    "cpdi_nit_form(v, kind) IN ('nit', 'nit_dv') THEN left(cpdi_nit_compact(v), 9) END)",
    "CREATE OR REPLACE TEMP MACRO cpdi_nit_dv(v, kind) AS (CASE WHEN "
    "cpdi_nit_form(v, kind) IN ('nit', 'nit_dv') THEN "
    "cpdi_nit_check_digit(left(cpdi_nit_compact(v), 9)) END)",
    # --- UNSPSC --------------------------------------------------------------
    "CREATE OR REPLACE TEMP MACRO cpdi_unspsc(v) AS (CASE WHEN "
    "regexp_full_match(upper(cpdi_trim(v)), '(V1\\.?)?[1-9][0-9]{7}') "
    "THEN right(cpdi_trim(v), 8) END)",
    # Codes separated by commas or semicolons: the readable ones, once each, sorted.
    "CREATE OR REPLACE TEMP MACRO cpdi_unspsc_list(v) AS (CASE WHEN v IS NOT NULL THEN "
    "list_sort(list_distinct(list_filter(list_transform(regexp_split_to_array(v, '[,;]'), "
    "lambda x: cpdi_unspsc(x)), lambda x: x IS NOT NULL))) END)",
    # Number of list items that are not readable codes (truncated or malformed).
    "CREATE OR REPLACE TEMP MACRO cpdi_unspsc_list_unreadable(v) AS (CASE WHEN v IS NOT NULL "
    "THEN len(list_filter(regexp_split_to_array(v, '[,;]'), lambda x: cpdi_trim(x) <> '' AND "
    "cpdi_unspsc(x) IS NULL)) END)",
    # --- scalar types ----------------------------------------------------------
    "CREATE OR REPLACE TEMP MACRO cpdi_integer(v) AS (CASE WHEN "
    "regexp_full_match(cpdi_trim(v), '-?[0-9]{1,18}(\\.0+)?') THEN "
    "TRY_CAST(regexp_replace(cpdi_trim(v), '\\.0+$', '') AS BIGINT) END)",
    "CREATE OR REPLACE TEMP MACRO cpdi_number(v) AS TRY_CAST(CASE WHEN "
    "regexp_full_match(cpdi_trim(v), '-?[0-9]+(\\.[0-9]+)?([eE][-+]?[0-9]+)?') "
    "THEN cpdi_trim(v) END AS DOUBLE)",
    "CREATE OR REPLACE TEMP MACRO cpdi_money(v) AS TRY_CAST(CASE WHEN "
    "regexp_full_match(cpdi_trim(v), '-?[0-9]{1,16}(\\.[0-9]+)?') "
    "THEN cpdi_trim(v) END AS DECIMAL(18,2))",
    "CREATE OR REPLACE TEMP MACRO cpdi_boolean(v) AS (CASE cpdi_norm_name(v) "
    "WHEN 'si' THEN true WHEN 'yes' THEN true WHEN 'true' THEN true WHEN 'verdadero' THEN true "
    "WHEN 'no' THEN false WHEN 'false' THEN false WHEN 'falso' THEN false END)",
    f"CREATE OR REPLACE TEMP MACRO cpdi_date(v) AS TRY_CAST(CASE WHEN "
    f"regexp_full_match(cpdi_trim(v), {_DATE_TEXT}) THEN left(cpdi_trim(v), 10) END AS DATE)",
    f"CREATE OR REPLACE TEMP MACRO cpdi_local_timestamp(v) AS TRY_CAST(CASE WHEN "
    f"regexp_full_match(cpdi_trim(v), {_DATE_TEXT}) THEN regexp_replace(replace("
    f"cpdi_trim(v), 'T', ' '), '(\\.[0-9]{{6}})[0-9]+$', '\\1') END AS TIMESTAMP)",
    "CREATE OR REPLACE TEMP MACRO cpdi_url(v) AS (CASE WHEN length(cpdi_trim(v)) <= 2000 "
    "AND regexp_full_match(cpdi_trim(v), 'https?://[^\\s]+') THEN cpdi_trim(v) END)",
    "CREATE OR REPLACE TEMP MACRO cpdi_month_number(v) AS "
    f"nullif(list_position({_sql_list(_MONTHS)}, "
    "replace(coalesce(cpdi_norm_name(v), ''), 'setiembre', 'septiembre')), 0)",
    "CREATE OR REPLACE TEMP MACRO cpdi_month_date(v, y) AS (CASE WHEN "
    "cpdi_month_number(v) IS NOT NULL AND cpdi_integer(y) BETWEEN 1990 AND 2100 THEN "
    "make_date(CAST(cpdi_integer(y) AS INTEGER), CAST(cpdi_month_number(v) AS INTEGER), 1) END)",
    # A 5-digit municipality code at the end of a value (CO-MET-50001).
    "CREATE OR REPLACE TEMP MACRO cpdi_municipality_code(v) AS "
    "nullif(regexp_extract(cpdi_trim(v), '(^|[^0-9])([0-9]{5})$', 2), '')",
)
NORMALISERS_SHA256 = hashlib.sha256("\n".join(NORMALISER_MACROS).encode()).hexdigest()


@dataclass(frozen=True, slots=True)
class DivipolaReference:
    """Reviewed DANE units plus reviewed label aliases, bound by file digest.

    ``departments`` are ``(code, official name)``; ``municipalities`` are
    ``(5-digit code, official name)`` with the department in the first two
    digits. Aliases are ``(label, code)`` for spellings the reference lacks
    (``Cali`` for ``SANTIAGO DE CALI``); a municipality alias is matched inside
    its code's department only.
    """

    version: str
    sha256: str
    departments: tuple[tuple[str, str], ...]
    municipalities: tuple[tuple[str, str], ...]
    department_aliases: tuple[tuple[str, str], ...] = ()
    municipality_aliases: tuple[tuple[str, str], ...] = ()

    def __post_init__(self) -> None:
        departments = {code for code, _ in self.departments}
        municipalities = {code for code, _ in self.municipalities}
        if (
            not departments
            or not all(len(code) == 2 and code.isdigit() for code in departments)
            or not all(
                len(code) == 5 and code.isdigit() and code[:2] in departments
                for code in municipalities
            )
            or not {code for _, code in self.department_aliases} <= departments
            or not {code for _, code in self.municipality_aliases} <= municipalities
        ):
            raise ContractViolation(
                "DIVIPOLA reference is inconsistent.", code="TABLE_DIVIPOLA_REFERENCE_INVALID"
            )

    def descriptor(self) -> dict[str, object]:
        return {
            "version": self.version,
            "reference_sha256": self.sha256,
            "departments": len(self.departments),
            "municipalities": len(self.municipalities),
            "aliases_sha256": canonical_json_hash(
                {
                    "departments": sorted(self.department_aliases),
                    "municipalities": sorted(self.municipality_aliases),
                }
            ),
        }


def install_normalisers(connection: duckdb.DuckDBPyConnection) -> None:
    for statement in NORMALISER_MACROS:
        connection.execute(statement)


def install_divipola(connection: duckdb.DuckDBPyConnection, reference: DivipolaReference) -> None:
    """Load the reference into temporary lookup tables; ambiguous names fail closed.

    ``cpdi_divipola_department(name_norm, code)`` and
    ``cpdi_divipola_municipality(department, name_norm, code)`` are unique per
    name. ``cpdi_divipola_national(name_norm, code)`` keeps municipality names
    that are unique in the whole country, for rows whose department is missing.
    """

    connection.register(
        "cpdi_divipola_input_department",
        pa.table(
            {
                "code": [code for code, _ in reference.departments]
                + [code for _, code in reference.department_aliases],
                "name": [name for _, name in reference.departments]
                + [name for name, _ in reference.department_aliases],
            }
        ),
    )
    connection.register(
        "cpdi_divipola_input_municipality",
        pa.table(
            {
                "code": [code for code, _ in reference.municipalities]
                + [code for _, code in reference.municipality_aliases],
                "name": [name for _, name in reference.municipalities]
                + [name for name, _ in reference.municipality_aliases],
            }
        ),
    )
    try:
        connection.execute(
            "CREATE OR REPLACE TEMP TABLE cpdi_divipola_department AS "
            "SELECT DISTINCT cpdi_norm_name(name) AS name_norm, code "
            "FROM cpdi_divipola_input_department"
        )
        connection.execute(
            "CREATE OR REPLACE TEMP TABLE cpdi_divipola_municipality AS "
            "SELECT DISTINCT left(code, 2) AS department, cpdi_norm_name(name) AS name_norm, code "
            "FROM cpdi_divipola_input_municipality"
        )
        ambiguous = connection.execute(
            "SELECT (SELECT count(*) FROM (SELECT name_norm FROM cpdi_divipola_department "
            "GROUP BY name_norm HAVING count(*) > 1)) + (SELECT count(*) FROM (SELECT 1 FROM "
            "cpdi_divipola_municipality GROUP BY department, name_norm HAVING count(*) > 1))"
        ).fetchone()[0]
        if ambiguous:
            raise ContractViolation(
                "A DIVIPOLA name or alias resolves to two codes.",
                code="TABLE_DIVIPOLA_REFERENCE_INVALID",
            )
        connection.execute(
            "CREATE OR REPLACE TEMP TABLE cpdi_divipola_national AS "
            "SELECT name_norm, any_value(code) AS code FROM cpdi_divipola_municipality "
            "GROUP BY name_norm HAVING count(DISTINCT code) = 1"
        )
        connection.execute(
            "CREATE OR REPLACE TEMP TABLE cpdi_divipola_code AS "
            "SELECT DISTINCT code FROM cpdi_divipola_input_municipality"
        )
    finally:
        connection.unregister("cpdi_divipola_input_department")
        connection.unregister("cpdi_divipola_input_municipality")


_SCALAR_MACROS = frozenset(
    {
        "cpdi_clean",
        "cpdi_norm_name",
        "cpdi_search_text",
        "cpdi_digits",
        "cpdi_nit_check_digit",
        "cpdi_nit_form",
        "cpdi_nit_base",
        "cpdi_nit_dv",
        "cpdi_unspsc",
        "cpdi_unspsc_list",
        "cpdi_unspsc_list_unreadable",
        "cpdi_natural_person",
        "cpdi_integer",
        "cpdi_number",
        "cpdi_money",
        "cpdi_boolean",
        "cpdi_date",
        "cpdi_local_timestamp",
        "cpdi_url",
        "cpdi_month_number",
        "cpdi_month_date",
        "cpdi_municipality_code",
    }
)


@dataclass(frozen=True, slots=True)
class NitValue:
    base: str | None
    dv: str | None
    form: str
    digits: str | None


@dataclass(frozen=True, slots=True)
class PlaceValue:
    department_code: str | None
    municipality_code: str | None


class KeyNormaliser:
    """Apply the shared macros to small in-memory batches (tests, request parsing)."""

    MAX_ROWS = 100_000

    def __init__(self, divipola: DivipolaReference | None = None) -> None:
        self._divipola = divipola

    @contextmanager
    def _connection(self) -> Iterator[duckdb.DuckDBPyConnection]:
        # In-memory only; the SQL is fixed and the macro name is whitelisted.
        connection = duckdb.connect(config={"memory_limit": "256MB", "threads": 1})
        try:
            install_normalisers(connection)
            if self._divipola is not None:
                install_divipola(connection, self._divipola)
            yield connection
        finally:
            connection.close()

    def apply(self, macro: str, *columns: Sequence[Any]) -> list[Any]:
        """``macro(column0[i], column1[i], …)`` for every row; text arguments only."""

        if macro not in _SCALAR_MACROS or not columns:
            raise ContractViolation("Unknown key normaliser.", code="TABLE_NORMALISER_UNKNOWN")
        size = len(columns[0])
        if size > self.MAX_ROWS or any(len(column) != size for column in columns):
            raise ContractViolation(
                "Normaliser batch is invalid.", code="TABLE_NORMALISER_BATCH_INVALID"
            )
        names = [f"a{index}" for index in range(len(columns))]
        table = pa.table(
            {
                "i": pa.array(range(size), pa.int64()),
                **{
                    name: pa.array(column, pa.list_(pa.string()))
                    if column and isinstance(column[0], list | tuple)
                    else pa.array(column, pa.string())
                    for name, column in zip(names, columns, strict=True)
                },
            }
        )
        with self._connection() as connection:
            connection.register("cpdi_input", table)
            rows = connection.execute(
                f"SELECT {macro}({', '.join(names)}) FROM cpdi_input ORDER BY i"
            ).fetchall()
        return [row[0] for row in rows]

    def nit(self, values: Sequence[str | None], kinds: Sequence[str | None] | None = None):
        kinds = list(kinds) if kinds is not None else [None] * len(values)
        values = list(values)
        size = len(values)
        if size > self.MAX_ROWS or len(kinds) != size:
            raise ContractViolation(
                "Normaliser batch is invalid.", code="TABLE_NORMALISER_BATCH_INVALID"
            )
        table = pa.table(
            {
                "i": pa.array(range(size), pa.int64()),
                "v": pa.array(values, pa.string()),
                "k": pa.array(kinds, pa.string()),
            }
        )
        with self._connection() as connection:
            connection.register("cpdi_input", table)
            rows = connection.execute(
                "SELECT cpdi_nit_base(v, k), cpdi_nit_dv(v, k), "
                "cpdi_nit_form(v, k), cpdi_digits(v) FROM cpdi_input ORDER BY i"
            ).fetchall()
        return [NitValue(*row) for row in rows]

    def places(
        self,
        departments: Sequence[str | None],
        municipalities: Sequence[str | None],
        *,
        missing: Sequence[str] = ("No Definido",),
    ) -> list[PlaceValue]:
        """Resolve label pairs exactly as a build does (department, then municipality)."""

        if self._divipola is None or len(departments) != len(municipalities):
            raise ContractViolation(
                "No DIVIPOLA reference loaded.", code="TABLE_DIVIPOLA_REFERENCE_INVALID"
            )
        tokens = _sql_list([token.lower() for token in missing])
        table = pa.table(
            {
                "i": pa.array(range(len(departments)), pa.int64()),
                "d": pa.array(list(departments), pa.string()),
                "m": pa.array(list(municipalities), pa.string()),
            }
        )
        with self._connection() as connection:
            connection.register("cpdi_input", table)
            rows = connection.execute(
                f"SELECT {department_code_sql('d', 'm')}, {municipality_code_sql('d', 'm')} "
                f"FROM (SELECT i, cpdi_clean(d, {tokens}) AS d, cpdi_clean(m, {tokens}) AS m "
                "FROM cpdi_input) ORDER BY i"
            ).fetchall()
        return [PlaceValue(*row) for row in rows]


# --- DIVIPOLA lookups as scalar subqueries (shared by builds and KeyNormaliser) ---


def _department_lookup(label: str) -> str:
    return f"(SELECT code FROM cpdi_divipola_department WHERE name_norm = cpdi_norm_name({label}))"


def municipality_code_sql(department_label: str, municipality_label: str) -> str:
    """Municipality code from labels: inside the resolved department, else nationally unique.

    The national fallback applies only when the department label is missing,
    never when it is present but unresolved (for example a foreign region).
    """

    department = _department_lookup(department_label)
    return (
        "coalesce("
        "(SELECT code FROM cpdi_divipola_municipality WHERE department = "
        f"{department} AND name_norm = cpdi_norm_name({municipality_label})), "
        f"(SELECT code FROM cpdi_divipola_national WHERE {department_label} IS NULL "
        f"AND name_norm = cpdi_norm_name({municipality_label})))"
    )


def department_code_sql(department_label: str, municipality_label: str | None) -> str:
    """Department code from its label, else from a nationally resolved municipality."""

    lookup = _department_lookup(department_label)
    if municipality_label is None:
        return lookup
    municipality = municipality_code_sql(department_label, municipality_label)
    return f"coalesce({lookup}, left({municipality}, 2))"
