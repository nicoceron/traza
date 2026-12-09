"""DuckDB execution of retained-table definitions.

``TableStager`` turns each source CSV page into a Parquet part holding every
fetched value as text. ``TableBuilder`` then writes one revision directory:

* ``raw.parquet``: every fetched column as source text, plus ``row_hash``
  (SHA-256 of the canonical JSON array of the fetched values, 128 bits hex),
  ``row_key`` and the count window of each row;
* ``rows.parquet``: typed and normalised mapped columns, without rejected and
  superseded rows, sorted, zstd, 100k-row groups;
* ``serving.duckdb``: the sorted table, reviewed sorted copies and an
  accent-insensitive Spanish full-text index on ``search_text``;
* ``changes.parquet``: ``row_key`` added, changed or removed against the
  previous revision.

DuckDB runs within a memory limit and spills to a temporary directory on the
data volume. Rows stream from one Parquet file to the next; only the sorts,
the change join and the full-text index spill.
Two things keep it that way on wide tables (the processes table is 9.3M rows
of about 1 KB): codes that need a lookup are resolved once per distinct label
and joined, never through a per-row correlated subquery, which DuckDB
evaluates by first buffering every column of every row; and Parquet row
groups match DuckDB's own (122,880 rows), so loading a file into
``serving.duckdb`` writes whole row groups straight to the database.
Identifiers come from a reviewed definition and are validated; the only SQL
text a definition contributes is a serving copy's reviewed predicate.
"""

# Identifiers come from reviewed definitions and are validated; values are bound
# parameters or escaped literals of fixed code constants.
# ruff: noqa: S608

from __future__ import annotations

import csv
import hashlib
import re
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import duckdb

from cpdi_contracts import (
    ContractViolation,
    DependencyUnavailable,
    IntegrityFailure,
    ResourceLimitExceeded,
)
from cpdi_lakehouse.table_definitions import (
    ContentKey,
    DepartmentKey,
    EntityKey,
    Mapped,
    MunicipalityCodeKey,
    MunicipalityKey,
    NitKey,
    TableDefinition,
    UnspscKey,
    UnspscListKey,
    build_header,
)
from cpdi_lakehouse.table_keys import (
    DivipolaReference,
    department_code_sql,
    install_divipola,
    install_normalisers,
    municipality_code_sql,
)

# Source row identifier and update time, as published by Socrata (":id", ":updated_at").
SYSTEM_COLUMNS = {":id": "source_row_id", ":updated_at": "source_updated_at"}
FILES = ("raw.parquet", "rows.parquet", "serving.duckdb", "changes.parquet")
# DuckDB's row-group size: a table loaded from these files in order takes each
# Parquet row group as one whole row group instead of merging partial ones.
ROW_GROUP_SIZE = 122_880
_IDENTIFIER = re.compile(r"^[a-z_][a-z0-9_]{0,127}$")
_ROW_ID = r"^row-[a-z0-9._~-]{1,60}$"
_DATE_FIELDS = frozenset({"calendar_date", "floating_timestamp", "fixed_timestamp"})
# A small reviewed Spanish stopword list for the full-text index: articles,
# prepositions, conjunctions and pronouns. Domain words are never stopwords.
SPANISH_STOPWORDS = tuple(
    (
        "a al algo algunas algunos ante antes como con contra cual cuando de del desde donde "
        "durante e el ella ellas ellos en entre era es esa esas ese eso esos esta estas este "
        "esto estos fue ha hasta la las le les lo los mas me mi mientras muy nada ni no nos o "
        "otra otras otro otros para pero por porque que quien se sea segun ser si sin sobre son "
        "su sus tambien tanto te todo todos tras un una uno unos y ya"
    ).split()
)


def _quote(name: str) -> str:
    if not _IDENTIFIER.fullmatch(name):
        raise ContractViolation("Column identifier is invalid.", code="TABLE_IDENTIFIER_INVALID")
    return f'"{name}"'


def _literal(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def _path(value: Path) -> str:
    return _literal(str(Path(value).resolve(strict=False)))


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def raw_name(field_name: str) -> str:
    """Column name of a fetched field in staged parts and ``raw.parquet``."""

    return SYSTEM_COLUMNS.get(field_name, field_name)


# --- windows -----------------------------------------------------------------------


def window_sql(definition: TableDefinition, current_year: int) -> str:
    """SQL equivalent of ``window_of`` over the raw text of the window field."""

    windows = definition.windows
    if windows is None:
        return "'all'"
    column = _quote(windows.field)
    if definition.source_schema()[windows.field] in _DATE_FIELDS:
        year = (
            f"(CASE WHEN regexp_matches({column}, '^[0-9]{{4}}-') "
            f"THEN CAST(substr({column}, 1, 4) AS DOUBLE) END)"
        )
    else:
        year = f"TRY_CAST(cpdi_trim({column}) AS DOUBLE)"
    return (
        f"(CASE WHEN {column} IS NULL OR cpdi_trim({column}) = '' THEN 'null' "
        f"WHEN {year} IS NULL THEN 'unreadable' "
        f"WHEN {year} < {windows.first_year} THEN 'lt{windows.first_year}' "
        f"WHEN {year} >= {current_year + 1} THEN 'ge{current_year + 1}' "
        f"ELSE CAST(CAST(floor({year}) AS BIGINT) AS VARCHAR) END)"
    )


# --- runtime -----------------------------------------------------------------------


class TableBuildRuntime:
    """Bounded DuckDB connections for staging and building retained tables."""

    def __init__(
        self, temporary_directory: Path, *, memory_limit_mb: int = 1_536, threads: int = 2
    ) -> None:
        if not 128 <= memory_limit_mb <= 8_192 or not 1 <= threads <= 8:
            raise ContractViolation("Table runtime limits invalid.", code="TABLE_RUNTIME_INVALID")
        self.temporary_directory = Path(temporary_directory)
        self.memory_limit_mb = memory_limit_mb
        self.threads = threads

    @property
    def row_group_bytes_mb(self) -> int:
        """Uncompressed row-group byte cap for wide Parquet writes."""

        return max(64, min(96, self.memory_limit_mb // 12))

    @contextmanager
    def connection(
        self,
        database: Path | None = None,
        *,
        ordered: bool = True,
        normalisers: bool = True,
        threads: int | None = None,
    ) -> Iterator[duckdb.DuckDBPyConnection]:
        """A bounded connection; ``ordered=False`` lets statements without an
        ``ORDER BY`` run in parallel and in any order."""

        self.temporary_directory.mkdir(parents=True, exist_ok=True)
        connection = duckdb.connect(
            str(database) if database is not None else ":memory:",
            config={
                "memory_limit": f"{self.memory_limit_mb}MB",
                "threads": self.threads if threads is None else threads,
                "temp_directory": str(self.temporary_directory / "spill"),
                "preserve_insertion_order": ordered,
                "autoinstall_known_extensions": False,
                "autoload_known_extensions": False,
            },
        )
        try:
            if normalisers:
                install_normalisers(connection)
            yield connection
        except duckdb.OutOfMemoryException as error:
            raise ResourceLimitExceeded(
                "The table build exceeded its memory budget.",
                code="TABLE_BUILD_RESOURCE_LIMIT",
                details={"duckdb": str(error)[:200]},
            ) from None
        finally:
            connection.close()


@dataclass(frozen=True, slots=True)
class StagedPage:
    rows: int
    last_row_id: str | None


class TableStager:
    """Turn source CSV pages into Parquet parts with every value kept as text.

    A page's header must be exactly ``header`` (the explicit ``$select``) and
    every row must carry a well-formed source row identifier.
    """

    def __init__(self, runtime: TableBuildRuntime, directory: Path, header: Sequence[str]) -> None:
        self._runtime = runtime
        self.directory = Path(directory)
        self.header = list(header)
        self.columns = [raw_name(name) for name in self.header]
        for name in self.columns:
            _quote(name)
        if self.columns[0] != "source_row_id" or len(set(self.columns)) != len(self.columns):
            raise ContractViolation("Staging header is invalid.", code="TABLE_STAGING_INVALID")
        self.parts: list[Path] = []
        self.rows = 0
        self.directory.mkdir(parents=True, exist_ok=True)

    def _check_header(self, path: Path) -> None:
        with path.open(newline="", encoding="utf-8") as stream:
            first = next(csv.reader(stream), None)
        if first != self.header:
            raise IntegrityFailure(
                "Source page columns differ from the requested fields.",
                code="TABLE_SOURCE_COLUMNS_CHANGED",
            )

    def add_csv(self, path: Path) -> StagedPage:
        self._check_header(path)
        part = self.directory / f"part-{len(self.parts):05d}.parquet"
        columns = "{" + ", ".join(f"{_literal(name)}: 'VARCHAR'" for name in self.columns) + "}"
        try:
            with self._runtime.connection(normalisers=False) as connection:
                connection.execute(
                    f"COPY (SELECT * FROM read_csv({_path(path)}, header = true, delim = ',', "
                    f"quote = '\"', escape = '\"', auto_detect = false, columns = {columns}, "
                    # The default 2 MB line bound; its read buffer is 16 lines.
                    "strict_mode = true, null_padding = false, parallel = false)) "
                    f"TO {_path(part)} (FORMAT parquet, COMPRESSION zstd, ROW_GROUP_SIZE 32768)"
                )
                rows, invalid, last = connection.execute(
                    "SELECT count(*), count(*) FILTER (source_row_id IS NULL OR NOT "
                    f"regexp_matches(source_row_id, '{_ROW_ID}')), "
                    "arg_max(source_row_id, file_row_number) "
                    f"FROM read_parquet({_path(part)}, file_row_number = true)"
                ).fetchone()
        except duckdb.Error:
            part.unlink(missing_ok=True)
            raise IntegrityFailure(
                "Source page is not well-formed CSV.", code="TABLE_SOURCE_PAGE_INVALID"
            ) from None
        if invalid:
            part.unlink(missing_ok=True)
            raise IntegrityFailure(
                "Source page rows lack row identifiers.", code="TABLE_SOURCE_ROW_ID_INVALID"
            )
        if rows == 0:
            part.unlink(missing_ok=True)
            return StagedPage(0, None)
        self.parts.append(part)
        self.rows += rows
        return StagedPage(rows, last)

    def discard(self) -> None:
        for part in self.parts:
            part.unlink(missing_ok=True)
        self.parts.clear()
        self.rows = 0


# --- plans and results -------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class TableBuildPlan:
    """Everything one build reads; paths are absolute and on the data volume.

    ``parts`` are the staged pages of this fetch with columns ``header``. With
    ``merge_into`` set they are the rows changed since that previous
    ``raw.parquet`` and replace its rows with the same source row identifier.
    ``source_windows`` are the source's row counts per window; the built raw
    rows must match them exactly, window by window.
    """

    definition: TableDefinition
    header: tuple[str, ...]
    parts: tuple[Path, ...]
    source_windows: Mapping[str, int]
    current_year: int
    divipola: DivipolaReference
    work: Path
    previous_rows: Path | None = None
    merge_into: Path | None = None


@dataclass(frozen=True, slots=True)
class BuiltFile:
    bytes: int
    sha256: str
    rows: int | None = None


@dataclass(frozen=True, slots=True)
class BuiltWindow:
    window_id: str
    source_rows: int
    rows: int
    sha256: str


@dataclass(frozen=True, slots=True)
class TableBuildResult:
    fetched_rows: int
    raw_rows: int
    rows: int
    superseded: int
    rejected: int
    rejected_by_column: dict[str, int]
    missing: dict[str, int]
    invalid: dict[str, int]
    nit_forms: dict[str, dict[str, int]]
    divipola_unmatched: dict[str, int]
    windows: tuple[BuiltWindow, ...]
    files: dict[str, BuiltFile]
    changes: dict[str, int]
    serving_tables: dict[str, int]
    full_text: bool
    high_water_mark: str | None


# --- SQL generation ----------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class _Output:
    name: str
    sql: str


@dataclass(frozen=True, slots=True)
class _Check:
    """One quality measure of a mapped column: missing, invalid, unmatched or form."""

    kind: str
    column: str
    sql: str


@dataclass(frozen=True, slots=True)
class _Lookup:
    """Codes resolved once per distinct combination of source labels, then joined.

    A DIVIPOLA code is a scalar subquery over the reference tables. Evaluated
    per row, DuckDB decorrelates it into a delim join that first buffers every
    column of every row: 55 GB spilled in 17 minutes on the processes table
    before the build was stopped. Over the few thousand distinct labels it is
    cheap, and the rows then take the codes through a hash join on the labels.
    """

    table: str
    keys: tuple[tuple[str, str], ...]
    values: tuple[tuple[str, str], ...]


def _typed_function(use: Mapped) -> str | None:
    return {
        "integer": "cpdi_integer",
        "number": "cpdi_number",
        "money": "cpdi_money",
        "boolean": "cpdi_boolean",
        "date": "cpdi_date",
        "local_timestamp": "cpdi_local_timestamp",
        "url": "cpdi_url",
    }.get(use.type)


class _Compiler:
    """Expressions for every output column of a definition, over raw source text."""

    def __init__(self, definition: TableDefinition) -> None:
        self.definition = definition
        self.by_output = {item.use.name: item for item in definition.mapped()}
        self.by_source = {item.source: item.use for item in definition.mapped()}
        self._base = [token.lower() for token in definition.missing_tokens]

    def cleaned(self, source: str) -> str:
        use = self.by_source.get(source)
        extra = [token.lower() for token in use.missing] if use is not None else []
        tokens = list(dict.fromkeys(self._base + extra))
        listed = "[" + ", ".join(_literal(token) for token in tokens) + "]::VARCHAR[]"
        return f"cpdi_clean({_quote(source)}, {listed})"

    def _of_output(self, name: str) -> str:
        return self.cleaned(self.by_output[name].source)

    def compile(self) -> tuple[list[_Output], list[_Check], list[str], list[_Lookup]]:
        outputs: list[_Output] = []
        checks: list[_Check] = []
        required: list[str] = []
        lookups: dict[tuple[str, tuple[str, ...]], _Lookup] = {}
        municipality_of = {
            item.use.key.department: name
            for name, item in self.by_output.items()
            if isinstance(item.use.key, MunicipalityKey)
        }

        def lookup(
            kind: str, labels: tuple[str, ...], values: Callable[[list[str]], list[str]]
        ) -> list[str]:
            """Code columns of the lookup resolving ``labels``; ``values`` gives their SQL."""

            if (kind, labels) not in lookups:
                prefix = f"place_{len(lookups)}"
                keys = tuple((f"{prefix}_label_{index}", sql) for index, sql in enumerate(labels))
                expressions = values([_quote(name) for name, _ in keys])
                lookups[kind, labels] = _Lookup(
                    f"cpdi_{prefix}",
                    keys,
                    tuple((f"{prefix}_code_{index}", sql) for index, sql in enumerate(expressions)),
                )
            return [_quote(name) for name, _ in lookups[kind, labels].values]

        def place(department: str, municipality: str | None) -> list[str]:
            """Department code, then municipality code when there is one, for a label pair."""

            if municipality is None:
                return lookup(
                    "place",
                    (self._of_output(department),),
                    lambda labels: [department_code_sql(labels[0], None)],
                )
            return lookup(
                "place",
                (self._of_output(department), self._of_output(municipality)),
                lambda labels: [
                    department_code_sql(labels[0], labels[1]),
                    municipality_code_sql(labels[0], labels[1]),
                ],
            )

        for name, item in self.by_output.items():
            use, value, key = item.use, self.cleaned(item.source), item.use.key
            checks.append(_Check("missing", name, f"{value} IS NULL"))
            if isinstance(key, NitKey):
                kind = self.cleaned(key.kind_field) if key.kind_field else "NULL::VARCHAR"
                outputs += [
                    _Output(name, f"cpdi_nit_base({value}, {kind})"),
                    _Output(f"{name}_dv", f"cpdi_nit_dv({value}, {kind})"),
                    _Output(f"{name}_form", f"cpdi_nit_form({value}, {kind})"),
                    _Output(f"{name}_digits", f"cpdi_digits({value})"),
                ]
                if key.kind_field:
                    outputs.append(_Output(f"{name}_kind", kind))
                checks.append(_Check("form", name, f"cpdi_nit_form({value}, {kind})"))
            elif isinstance(key, UnspscKey):
                code = f"cpdi_unspsc({value})"
                outputs += [
                    _Output(name, code),
                    _Output(f"{name}_segment", f"left({code}, 2)"),
                    _Output(f"{name}_family", f"left({code}, 4)"),
                    _Output(f"{name}_class", f"left({code}, 6)"),
                ]
                checks.append(_Check("invalid", name, f"{value} IS NOT NULL AND {code} IS NULL"))
            elif isinstance(key, UnspscListKey):
                outputs.append(_Output(name, f"cpdi_unspsc_list({value})"))
                checks.append(
                    _Check(
                        "invalid", name, f"coalesce(cpdi_unspsc_list_unreadable({value}), 0) > 0"
                    )
                )
            elif isinstance(key, DepartmentKey | MunicipalityKey):
                if isinstance(key, DepartmentKey):
                    code = place(name, municipality_of.get(name))[0]
                else:
                    code = place(key.department, name)[1]
                outputs += [_Output(name, value), _Output(f"{name}_code", code)]
                checks.append(
                    _Check("unmatched", name, f"{value} IS NOT NULL AND ({code}) IS NULL")
                )
            elif isinstance(key, MunicipalityCodeKey):
                code = lookup(
                    "code",
                    (value,),
                    lambda labels: [
                        "(SELECT code FROM cpdi_divipola_code "
                        f"WHERE code = cpdi_municipality_code({labels[0]}))"
                    ],
                )[0]
                outputs.append(_Output(name, code))
                checks.append(
                    _Check("unmatched", name, f"{value} IS NOT NULL AND ({code}) IS NULL")
                )
            elif use.type == "month_date":
                typed = f"cpdi_month_date({value}, {self.cleaned(use.year_field or '')})"
                outputs.append(_Output(name, typed))
                checks.append(_Check("invalid", name, f"{value} IS NOT NULL AND {typed} IS NULL"))
            elif (function := _typed_function(use)) is not None:
                typed = f"{function}({value})"
                outputs.append(_Output(name, typed))
                checks.append(_Check("invalid", name, f"{value} IS NOT NULL AND {typed} IS NULL"))
            else:
                outputs.append(_Output(name, value))
            if use.required:
                required.append(name)
        if self.definition.search is not None:
            text = ", ".join(self._of_output(name) for name in self.definition.search.columns)
            outputs.append(_Output("search_text", f"cpdi_search_text(concat_ws(' ', {text}))"))
        return outputs, checks, required, list(lookups.values())


def row_hash_sql(definition: TableDefinition) -> str:
    """SHA-256 (first 128 bits, hex) of the canonical JSON array of every fetched value."""

    values = ", ".join(_quote(name) for name in definition.fetched_sources())
    return f"substr(sha256(to_json([{values}]::VARCHAR[])), 1, 32)"


# --- build -------------------------------------------------------------------------


class TableBuilder:
    """Build one revision into ``plan.work``; scratch tables live in the runtime directory."""

    def __init__(self, runtime: TableBuildRuntime, plan: TableBuildPlan) -> None:
        self.runtime = runtime
        self.plan = plan
        self.definition = plan.definition
        self.work = Path(plan.work)
        self.scratch = runtime.temporary_directory / "scratch.duckdb"
        self.typed = runtime.temporary_directory / "typed.parquet"
        self.kept = runtime.temporary_directory / "kept.parquet"
        incremental = ":updated_at" in plan.header
        if tuple(plan.header) != build_header(self.definition, with_updated_at=incremental):
            raise ContractViolation("Build header is invalid.", code="TABLE_STAGING_INVALID")
        self.columns = [raw_name(name) for name in plan.header]
        self.outputs: list[str] = []

    def _parquet_options(self) -> str:
        return (
            f"FORMAT parquet, COMPRESSION zstd, ROW_GROUP_SIZE {ROW_GROUP_SIZE}, "
            f"ROW_GROUP_SIZE_BYTES '{self.runtime.row_group_bytes_mb}MB'"
        )

    def build(self) -> TableBuildResult:
        self.work.mkdir(parents=True, exist_ok=True)
        self.scratch.unlink(missing_ok=True)
        phase = "source"
        try:
            # Every ordered output below has an explicit ORDER BY.
            with self.runtime.connection(self.scratch, ordered=False) as connection:
                install_divipola(connection, self.plan.divipola)
                fetched = self._source(connection)
                phase = "raw"
                raw_rows, windows, high_water = self._raw(connection)
                phase = "typed"
                quality = self._typed(connection)
                phase = "rows"
                rows = self._rows(connection)
                phase = "changes"
                changes = self._changes(connection)
            phase = "serving"
            serving, full_text = self._serving()
        except ResourceLimitExceeded as error:
            # Name the step that ran out of memory; the receipt and journal keep it.
            detail = error.to_error_detail()
            raise ResourceLimitExceeded(
                "The table build exceeded its memory budget.",
                code=detail.code,
                details={**detail.details, "phase": phase},
            ) from None
        finally:
            self.scratch.unlink(missing_ok=True)
            Path(f"{self.scratch}.wal").unlink(missing_ok=True)
            self.typed.unlink(missing_ok=True)
            self.kept.unlink(missing_ok=True)
        files = {
            name: BuiltFile(
                bytes=(self.work / name).stat().st_size,
                sha256=file_sha256(self.work / name),
                rows={"raw.parquet": raw_rows, "rows.parquet": rows}.get(name),
            )
            for name in FILES
        }
        return TableBuildResult(
            fetched_rows=fetched,
            raw_rows=raw_rows,
            rows=rows,
            superseded=quality["superseded"],
            rejected=quality["rejected"],
            rejected_by_column=quality["rejected_by_column"],
            missing=quality["missing"],
            invalid=quality["invalid"],
            nit_forms=quality["nit_forms"],
            divipola_unmatched=quality["unmatched"],
            windows=windows,
            files=files,
            changes=changes,
            serving_tables=serving,
            full_text=full_text,
            high_water_mark=high_water,
        )

    # -- source and raw --

    def _source(self, connection: duckdb.DuckDBPyConnection) -> int:
        columns = ", ".join(_quote(name) for name in self.columns)
        if self.plan.parts:
            paths = "[" + ", ".join(_path(part) for part in self.plan.parts) + "]"
            connection.execute(
                f"CREATE TEMP VIEW fetched AS SELECT {columns} FROM read_parquet({paths})"
            )
        else:
            empty = ", ".join(f"NULL::VARCHAR AS {_quote(name)}" for name in self.columns)
            connection.execute(f"CREATE TEMP VIEW fetched AS SELECT {empty} WHERE false")
        fetched, repeated = connection.execute(
            "SELECT count(*), count(*) - count(DISTINCT source_row_id) FROM fetched"
        ).fetchone()
        if repeated:
            raise IntegrityFailure(
                "Source pages repeated a row.", code="TABLE_SOURCE_ROWS_REPEATED"
            )
        if self.plan.merge_into is not None:
            connection.execute(
                f"CREATE TEMP VIEW source AS SELECT {columns} FROM read_parquet("
                f"{_path(self.plan.merge_into)}) WHERE source_row_id NOT IN "
                "(SELECT source_row_id FROM fetched) UNION ALL SELECT * FROM fetched"
            )
        else:
            connection.execute("CREATE TEMP VIEW source AS SELECT * FROM fetched")
        return fetched

    def _raw(self, connection: duckdb.DuckDBPyConnection):
        definition = self.definition
        row_hash = row_hash_sql(definition)
        if isinstance(definition.row_key, ContentKey):
            # Identical rows are legitimate repeats in these sources: the first
            # keeps the bare hash, later ones get -2, -3… (ordered by row id).
            connection.execute(
                f"CREATE TABLE hashes AS SELECT source_row_id, {row_hash} AS row_hash FROM source"
            )
            connection.execute(
                "CREATE TABLE repeats AS SELECT source_row_id, row_hash || '-' || CAST(n AS "
                "VARCHAR) AS row_key FROM (SELECT source_row_id, row_hash, row_number() OVER "
                "(PARTITION BY row_hash ORDER BY source_row_id) AS n FROM hashes WHERE row_hash "
                "IN (SELECT row_hash FROM hashes GROUP BY row_hash HAVING count(*) > 1)) "
                "WHERE n > 1"
            )
            connection.execute("DROP TABLE hashes")
            key = f"coalesce(repeats.row_key, {row_hash})"
            join = "LEFT JOIN repeats USING (source_row_id)"
        else:
            assert isinstance(definition.row_key, EntityKey)  # noqa: S101 - narrowed by type
            entity = definition.row_key.column
            key = _Compiler(definition).cleaned(
                next(item.source for item in definition.mapped() if item.use.name == entity)
            )
            join = ""
        raw = self.work / "raw.parquet"
        columns = ", ".join(f"source.{_quote(name)}" for name in self.columns)
        window = window_sql(definition, self.plan.current_year)
        connection.execute(
            f"COPY (SELECT {columns}, {row_hash} AS row_hash, {key} AS row_key, "
            f"{window} AS window_id FROM source {join}) TO {_path(raw)} ({self._parquet_options()})"
        )
        connection.execute("DROP TABLE IF EXISTS repeats")
        connection.execute("CHECKPOINT")
        counts = {
            window_id: int(row_count)
            for window_id, row_count in connection.execute(
                f"SELECT window_id, count(*) FROM read_parquet({_path(raw)}) GROUP BY window_id"
            ).fetchall()
        }
        expected = {window_id: int(rows) for window_id, rows in self.plan.source_windows.items()}
        mismatched = sorted(
            window_id
            for window_id in set(counts) | set(expected)
            if counts.get(window_id, 0) != expected.get(window_id, 0)
        )
        if mismatched:
            raise IntegrityFailure(
                "Built rows differ from the source count in at least one window.",
                code="TABLE_ROWS_UNRECONCILED",
                details={"windows": ",".join(mismatched[:20])},
            )
        empty = hashlib.sha256(b"").hexdigest()
        digests: dict[str, str] = {}
        for window_id, row_count in counts.items():
            if row_count == 0:
                digests[window_id] = empty
                continue
            digest = hashlib.sha256()
            cursor = connection.execute(
                f"SELECT row_hash FROM read_parquet({_path(raw)}) "
                "WHERE window_id = ? ORDER BY row_hash",
                [window_id],
            )
            first = True
            while batch := cursor.fetchmany(50_000):
                for (value,) in batch:
                    if not first:
                        digest.update(b",")
                    digest.update(value.encode("ascii"))
                    first = False
            digests[window_id] = digest.hexdigest()
        windows = tuple(
            BuiltWindow(
                window_id,
                rows,
                counts.get(window_id, 0),
                digests.get(window_id, empty),
            )
            for window_id, rows in expected.items()
        )
        high_water = None
        if "source_updated_at" in self.columns:
            high_water = connection.execute(
                f"SELECT max(source_updated_at) FROM read_parquet({_path(raw)})"
            ).fetchone()[0]
        return sum(counts.values()), windows, high_water

    # -- typed rows --

    def _typed(self, connection: duckdb.DuckDBPyConnection) -> dict[str, Any]:
        outputs, checks, required, lookups = _Compiler(self.definition).compile()
        self.outputs = [output.name for output in outputs]
        raw = self.work / "raw.parquet"
        joins = ""
        for lookup in lookups:
            labels = ", ".join(f"{sql} AS {_quote(name)}" for name, sql in lookup.keys)
            names = ", ".join(_quote(name) for name, _ in lookup.keys)
            values = ", ".join(f"{sql} AS {_quote(name)}" for name, sql in lookup.values)
            connection.execute(
                f"CREATE TEMP TABLE {_quote(lookup.table)} AS SELECT {names}, {values} "
                f"FROM (SELECT DISTINCT {labels} FROM read_parquet({_path(raw)}))"
            )
            on = " AND ".join(
                f"{_quote(name)} IS NOT DISTINCT FROM {sql}" for name, sql in lookup.keys
            )
            joins += f" LEFT JOIN {_quote(lookup.table)} ON {on}"
        inner = [
            "source_row_id",
            "row_key",
            "row_hash",
            *(f"{output.sql} AS {_quote(output.name)}" for output in outputs),
            *(f"{check.sql} AS {_quote(f'q_{index}')}" for index, check in enumerate(checks)),
        ]
        rejected = " OR ".join(f"{_quote(name)} IS NULL" for name in required) or "false"
        connection.execute(
            f"COPY (SELECT *, ({rejected}) AS rejected FROM "
            f"(SELECT {', '.join(inner)} FROM read_parquet({_path(raw)}){joins})) "
            f"TO {_path(self.typed)} ({self._parquet_options()})"
        )
        for lookup in lookups:
            connection.execute(f"DROP TABLE {_quote(lookup.table)}")
        connection.execute(
            f"CREATE TEMP VIEW typed AS SELECT * FROM read_parquet({_path(self.typed)})"
        )
        aggregates = ["count(*)", "count(*) FILTER (rejected)"]
        aggregates += [f"count(*) FILTER ({_quote(name)} IS NULL)" for name in required]
        aggregates += [
            f"histogram(q_{index})" if check.kind == "form" else f"count(*) FILTER (q_{index})"
            for index, check in enumerate(checks)
        ]
        values = connection.execute(f"SELECT {', '.join(aggregates)} FROM typed").fetchone()
        total, rejected_rows = values[0], values[1]
        rejected_by_column = {
            name: int(values[2 + index]) for index, name in enumerate(required) if values[2 + index]
        }
        measures: dict[str, dict[str, Any]] = {
            "missing": {},
            "invalid": {},
            "unmatched": {},
            "form": {},
        }
        offset = 2 + len(required)
        for index, check in enumerate(checks):
            value = values[offset + index]
            if check.kind == "form":
                measures["form"][check.column] = {
                    str(form): int(count) for form, count in sorted((value or {}).items())
                }
            elif value:
                measures[check.kind][check.column] = int(value)
        if total and rejected_rows / total > self.definition.reject_tolerance:
            raise IntegrityFailure(
                "Too many rows lack a required value.",
                code="TABLE_REJECTED_ROWS_EXCEEDED",
                details={"rejected": int(rejected_rows), "rows": int(total)},
            )
        key = self.definition.row_key
        if isinstance(key, EntityKey):
            latest = "".join(f"{_quote(name)} DESC NULLS LAST, " for name in key.latest)
            connection.execute(
                "CREATE TABLE winners AS SELECT source_row_id FROM (SELECT source_row_id, "
                f"row_number() OVER (PARTITION BY row_key ORDER BY {latest}row_hash DESC, "
                "source_row_id DESC) AS n FROM typed WHERE NOT rejected) WHERE n = 1"
            )
            kept = connection.execute("SELECT count(*) FROM winners").fetchone()[0]
            connection.execute("CHECKPOINT")
        else:
            kept = total - rejected_rows
        return {
            "rejected": int(rejected_rows),
            "rejected_by_column": rejected_by_column,
            "superseded": int(total - rejected_rows - kept),
            "missing": measures["missing"],
            "invalid": measures["invalid"],
            "unmatched": measures["unmatched"],
            "nit_forms": measures["form"],
        }

    def _rows(self, connection: duckdb.DuckDBPyConnection) -> int:
        columns = ", ".join(_quote(name) for name in ["row_key", "row_hash", *self.outputs])
        order = ", ".join(
            f"{_quote(name)} NULLS LAST" for name in (*self.definition.sort_by, "row_key")
        )
        rows = self.work / "rows.parquet"
        if isinstance(self.definition.row_key, EntityKey):
            # Filter winners before sorting so the semi-join hash table never shares
            # the memory budget with the wide external ORDER BY sort.
            connection.execute(
                f"COPY (SELECT {columns} FROM typed SEMI JOIN winners USING (source_row_id)) "
                f"TO {_path(self.kept)} ({self._parquet_options()})"
            )
            connection.execute("DROP VIEW typed")
            connection.execute("DROP TABLE IF EXISTS winners")
            connection.execute("CHECKPOINT")
            self.typed.unlink(missing_ok=True)
            sort_source = f"read_parquet({_path(self.kept)})"
        else:
            sort_source = "typed WHERE NOT rejected"
        # Wide external ORDER BY + Parquet writes double per-thread working buffers;
        # run the final sort single-threaded so it spills cleanly inside tight budgets.
        if self.runtime.threads > 1:
            connection.execute("SET threads = 1")
        try:
            connection.execute(
                f"COPY (SELECT {columns} FROM {sort_source} ORDER BY {order}) "
                f"TO {_path(rows)} ({self._parquet_options()})"
            )
        finally:
            if self.runtime.threads > 1:
                connection.execute(f"SET threads = {self.runtime.threads}")
        if isinstance(self.definition.row_key, EntityKey):
            self.kept.unlink(missing_ok=True)
        else:
            connection.execute("DROP VIEW typed")
            self.typed.unlink(missing_ok=True)
        count, repeated = connection.execute(
            f"SELECT count(*), count(*) - count(DISTINCT row_key) FROM read_parquet({_path(rows)})"
        ).fetchone()
        if repeated:
            raise IntegrityFailure("Row keys repeat.", code="TABLE_ROW_KEY_REPEATED")
        return int(count)

    def _changes(self, connection: duckdb.DuckDBPyConnection) -> dict[str, int]:
        current = (
            f"(SELECT row_key, row_hash FROM read_parquet({_path(self.work / 'rows.parquet')}))"
        )
        previous = (
            f"(SELECT row_key, row_hash FROM read_parquet({_path(self.plan.previous_rows)}))"
            if self.plan.previous_rows is not None
            else "(SELECT NULL::VARCHAR AS row_key, NULL::VARCHAR AS row_hash WHERE false)"
        )
        changes = self.work / "changes.parquet"
        connection.execute(
            "COPY (SELECT coalesce(c.row_key, p.row_key) AS row_key, CASE WHEN p.row_key IS NULL "
            "THEN 'added' WHEN c.row_key IS NULL THEN 'removed' ELSE 'changed' END AS change, "
            "c.row_hash AS row_hash, p.row_hash AS previous_row_hash "
            f"FROM {current} c FULL OUTER JOIN {previous} p ON c.row_key = p.row_key "
            "WHERE c.row_key IS NULL OR p.row_key IS NULL OR c.row_hash <> p.row_hash "
            f"ORDER BY 1) TO {_path(changes)} (FORMAT parquet, COMPRESSION zstd)"
        )
        counts = dict(
            connection.execute(
                f"SELECT change, count(*) FROM read_parquet({_path(changes)}) GROUP BY change"
            ).fetchall()
        )
        return {name: int(counts.get(name, 0)) for name in ("added", "changed", "removed")}

    # -- serving --

    def _serving(self) -> tuple[dict[str, int], bool]:
        definition = self.definition
        serving = self.work / "serving.duckdb"
        serving.unlink(missing_ok=True)
        main = definition.table_id.split(".", 1)[1]
        rows = _path(self.work / "rows.parquet")
        tables: dict[str, int] = {}
        # Load the main table preserving rows.parquet order, then flush so later
        # sorted copies and FTS index builds each start with a clean buffer pool.
        with self.runtime.connection(serving, ordered=True, normalisers=False) as connection:
            connection.execute(f"CREATE TABLE {_quote(main)} AS SELECT * FROM read_parquet({rows})")
            tables[main] = int(
                connection.execute(f"SELECT count(*) FROM {_quote(main)}").fetchone()[0]
            )
            connection.execute("CHECKPOINT")
        for copy in definition.serving:
            order = ", ".join(f"{_quote(name)} NULLS LAST" for name in (*copy.sort_by, "row_key"))
            where = f" WHERE {copy.where}" if copy.where else ""
            with self.runtime.connection(
                serving, ordered=False, normalisers=False, threads=1
            ) as connection:
                connection.execute(
                    f"CREATE TABLE {_quote(copy.name)} AS SELECT * FROM read_parquet({rows})"
                    f"{where} ORDER BY {order}"
                )
                tables[copy.name] = int(
                    connection.execute(f"SELECT count(*) FROM {_quote(copy.name)}").fetchone()[0]
                )
                connection.execute("CHECKPOINT")
        full_text = definition.search is not None
        if full_text:
            with self.runtime.connection(serving, ordered=False, normalisers=False) as connection:
                try:
                    connection.execute("LOAD fts")
                except duckdb.Error:
                    raise DependencyUnavailable(
                        "The DuckDB full-text extension is unavailable.",
                        code="FTS_EXTENSION_UNAVAILABLE",
                    ) from None
                connection.execute(
                    "CREATE TABLE fts_stopwords AS SELECT unnest(?::VARCHAR[]) AS sw",
                    [list(SPANISH_STOPWORDS)],
                )
                connection.execute(
                    f"PRAGMA create_fts_index({_literal(main)}, 'row_key', 'search_text', "
                    "stemmer = 'spanish', stopwords = 'fts_stopwords', "
                    "ignore = '(\\.|[^a-z0-9])+', strip_accents = 1, lower = 1, overwrite = 1)"
                )
                connection.execute("CHECKPOINT")
        return tables, full_text
