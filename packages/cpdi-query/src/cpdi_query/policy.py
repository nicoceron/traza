"""SQLGlot-based closed-world policy for DuckDB analytical reads."""

from __future__ import annotations

import math
from collections.abc import Sequence
from typing import Any

import sqlglot
from sqlglot import exp
from sqlglot.errors import ParseError

from cpdi_contracts import (
    AnalyticalQueryRequest,
    ApprovedView,
    HashRef,
    SqlPolicyDecision,
    canonical_json_hash,
)
from cpdi_query.models import CompiledQuery

FORBIDDEN_NODE_KEYS = frozenset(
    {
        "alter",
        "analyze",
        "attach",
        "cache",
        "command",
        "commit",
        "copy",
        "create",
        "delete",
        "detach",
        "drop",
        "execute",
        "export",
        "grant",
        "insert",
        "install",
        "load",
        "lock",
        "merge",
        "pragma",
        "rollback",
        "set",
        "transaction",
        "truncate",
        "uncache",
        "update",
        "use",
    }
)
FORBIDDEN_FUNCTIONS = frozenset(
    {
        "create_secret",
        "current_setting",
        "delta_scan",
        "duckdb_extensions",
        "duckdb_secrets",
        "duckdb_settings",
        "getenv",
        "glob",
        "http_get",
        "iceberg_scan",
        "parquet_scan",
        "postgres_scan",
        "query",
        "query_table",
        "read_blob",
        "read_csv",
        "read_csv_auto",
        "read_json",
        "read_json_auto",
        "read_ndjson",
        "read_parquet",
        "read_text",
        "sqlite_scan",
        "sniff_csv",
    }
)
ALLOWED_FUNCTIONS = frozenset(
    {
        "abs",
        "and",
        "approx_count_distinct",
        "avg",
        "ceil",
        "ceiling",
        "coalesce",
        "concat",
        "contains",
        "count",
        "date_diff",
        "date_part",
        "date_trunc",
        "floor",
        "greatest",
        "least",
        "length",
        "lower",
        "max",
        "median",
        "min",
        "nullif",
        "or",
        "percentile_cont",
        "quantile_cont",
        "regexp_matches",
        "replace",
        "round",
        "stddev",
        "stddev_pop",
        "stddev_samp",
        "substring",
        "sum",
        "trim",
        "upper",
        "variance",
        "var_pop",
        "var_samp",
    }
)


def _relation_name(table: exp.Table) -> str | None:
    if not isinstance(table.this, exp.Identifier):
        return None
    parts = [part.name for part in table.parts]
    value = ".".join(parts).casefold()
    return value.removeprefix("lake.")


def _function_name(node: exp.Func) -> str:
    if isinstance(node, exp.Anonymous):
        return node.name.casefold()
    return node.sql_name().casefold()


def _append(codes: list[str], value: str) -> None:
    if value not in codes:
        codes.append(value)


def _parameter_safe(value: Any) -> bool:
    if value is None or isinstance(value, (bool, int, str)):
        return not isinstance(value, str) or len(value) <= 100_000
    if isinstance(value, float):
        return math.isfinite(value)
    if isinstance(value, list):
        return len(value) <= 1_000 and all(_parameter_safe(item) for item in value)
    return False


class SqlPolicy:
    """Parse and compile one closed-world query without interpolating values."""

    def evaluate(
        self,
        request: AnalyticalQueryRequest,
        allowed_views: Sequence[ApprovedView],
    ) -> SqlPolicyDecision:
        return self.compile(request, allowed_views).decision

    def compile(
        self,
        request: AnalyticalQueryRequest,
        allowed_views: Sequence[ApprovedView],
    ) -> CompiledQuery:
        rejection_codes: list[str] = []
        try:
            statements = sqlglot.parse(request.sql, read="duckdb", error_level="raise")
        except (ParseError, ValueError):
            return self._denied("SQL_PARSE_ERROR")
        if len(statements) != 1:
            return self._denied("SQL_STATEMENT_COUNT_INVALID")
        statement = statements[0]
        if statement is None or not isinstance(statement, exp.Query):
            return self._denied("READ_QUERY_REQUIRED")

        for node in statement.walk():
            if node.key.casefold() in FORBIDDEN_NODE_KEYS:
                _append(rejection_codes, "FORBIDDEN_STATEMENT")

        cte_names = {
            cte.alias_or_name.casefold() for cte in statement.find_all(exp.CTE) if cte.alias_or_name
        }
        approved = {view.view_name.casefold(): view for view in allowed_views}
        referenced: list[str] = []
        table_views: dict[str, ApprovedView] = {}
        for table in statement.find_all(exp.Table):
            name = _relation_name(table)
            if name is None:
                _append(rejection_codes, "TABLE_FUNCTION_FORBIDDEN")
                continue
            if name in cte_names and not table.db and not table.catalog:
                continue
            view = approved.get(name)
            if view is None:
                _append(rejection_codes, "VIEW_NOT_APPROVED")
                continue
            referenced.append(name)
            table_views[(table.alias_or_name or table.name).casefold()] = view

        functions: list[str] = []
        for function in statement.find_all(exp.Func):
            name = _function_name(function)
            if name in FORBIDDEN_FUNCTIONS:
                _append(rejection_codes, "FUNCTION_FORBIDDEN")
            elif name not in ALLOWED_FUNCTIONS:
                _append(rejection_codes, "FUNCTION_NOT_APPROVED")
            functions.append(name)

        for star in statement.find_all(exp.Star):
            if not isinstance(star.parent, exp.Count):
                _append(rejection_codes, "WILDCARD_FORBIDDEN")

        union_columns = {
            column.name.casefold() for view in table_views.values() for column in view.columns
        }
        projection_aliases = {
            projection.alias.casefold()
            for select in statement.find_all(exp.Select)
            for projection in select.expressions
            if projection.alias
        }
        for column in statement.find_all(exp.Column):
            name = column.name.casefold()
            qualifier = column.table.casefold()
            if qualifier:
                if qualifier in cte_names:
                    continue
                view = table_views.get(qualifier)
                if view is None or name not in {item.name.casefold() for item in view.columns}:
                    _append(rejection_codes, "COLUMN_NOT_APPROVED")
            elif table_views and name not in union_columns and name not in projection_aliases:
                _append(rejection_codes, "COLUMN_NOT_APPROVED")

        placeholders = list(statement.find_all(exp.Placeholder))
        parameter_names: list[str] = []
        for placeholder in placeholders:
            if placeholder.this is None:
                _append(rejection_codes, "POSITIONAL_PARAMETER_FORBIDDEN")
            else:
                parameter_names.append(placeholder.name)
        expected = set(parameter_names)
        actual = set(request.parameters)
        if expected != actual:
            _append(rejection_codes, "PARAMETER_SET_MISMATCH")
        if not all(_parameter_safe(value) for value in request.parameters.values()):
            _append(rejection_codes, "PARAMETER_TYPE_FORBIDDEN")

        if rejection_codes:
            return CompiledQuery(
                decision=SqlPolicyDecision(
                    allowed=False,
                    normalized_sql=None,
                    query_hash=None,
                    referenced_objects=sorted(set(referenced)),
                    referenced_functions=sorted(set(functions)),
                    rejection_codes=rejection_codes,
                    enforced_limit=None,
                ),
                sql="",
                bound_parameters=(),
            )

        bound_names: list[str] = []

        def anonymize(node: exp.Expression) -> exp.Expression:
            if isinstance(node, exp.Placeholder):
                bound_names.append(node.name)
                return exp.Placeholder()
            return node

        anonymous = statement.copy().transform(anonymize)
        normalized_inner = anonymous.sql(
            dialect="duckdb", pretty=False, normalize=True, comments=False
        )
        execution_limit = request.limits.max_rows + 1
        bounded_sql = f"SELECT * FROM ({normalized_inner}) AS cpdi_bounded LIMIT {execution_limit}"  # noqa: S608
        normalized_for_hash = statement.sql(
            dialect="duckdb", pretty=False, normalize=True, comments=False
        )
        query_hash = HashRef(
            hex_digest=canonical_json_hash(
                {
                    "dialect": "duckdb",
                    "sql": normalized_for_hash,
                    "parameters": request.parameters,
                    "max_rows": request.limits.max_rows,
                }
            )
        )
        decision = SqlPolicyDecision(
            allowed=True,
            normalized_sql=bounded_sql,
            query_hash=query_hash,
            referenced_objects=sorted(set(referenced)),
            referenced_functions=sorted(set(functions)),
            rejection_codes=[],
            enforced_limit=request.limits.max_rows,
        )
        return CompiledQuery(
            decision=decision,
            sql=bounded_sql,
            bound_parameters=tuple(request.parameters[name] for name in bound_names),
        )

    @staticmethod
    def _denied(code: str) -> CompiledQuery:
        return CompiledQuery(
            decision=SqlPolicyDecision(
                allowed=False,
                normalized_sql=None,
                query_hash=None,
                referenced_objects=[],
                referenced_functions=[],
                rejection_codes=[code],
                enforced_limit=None,
            ),
            sql="",
            bound_parameters=(),
        )


def assert_runtime_safe(sql: str) -> None:
    """Independent execution-layer guard in case the primary policy regresses."""

    try:
        statements = sqlglot.parse(sql, read="duckdb", error_level="raise")
    except (ParseError, ValueError):
        raise ValueError("RUNTIME_SQL_INVALID") from None
    if len(statements) != 1 or not isinstance(statements[0], exp.Query):
        raise ValueError("RUNTIME_READ_QUERY_REQUIRED")
    for function in statements[0].find_all(exp.Func):
        if _function_name(function) in FORBIDDEN_FUNCTIONS:
            raise ValueError("RUNTIME_FORBIDDEN_FUNCTION")
    for node in statements[0].walk():
        if node.key.casefold() in FORBIDDEN_NODE_KEYS:
            raise ValueError("RUNTIME_FORBIDDEN_STATEMENT")
        if isinstance(node, exp.Table) and not isinstance(node.this, exp.Identifier):
            raise ValueError("RUNTIME_TABLE_FUNCTION_FORBIDDEN")


__all__ = ["SqlPolicy", "assert_runtime_safe"]
