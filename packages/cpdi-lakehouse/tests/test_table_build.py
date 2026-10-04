"""Retained-table builds from synthetic Socrata-shaped CSV pages (no network)."""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass, replace
from decimal import Decimal
from pathlib import Path

import duckdb
import pyarrow.parquet as pq
import pytest

from cpdi_contracts import ContractViolation, IntegrityFailure
from cpdi_lakehouse import (
    ContentKey,
    DepartmentKey,
    DivipolaReference,
    EntityKey,
    FullSnapshot,
    Incremental,
    MunicipalityCodeKey,
    MunicipalityKey,
    NitKey,
    Search,
    ServingCopy,
    TableBuilder,
    TableBuildPlan,
    TableBuildRuntime,
    TableDefinition,
    TableStager,
    UnspscKey,
    YearWindows,
    build_header,
    col,
    drop,
    keep,
    window_ids,
    window_of,
)
from cpdi_lakehouse.table_build import _Compiler

DIVIPOLA = DivipolaReference(
    version="test",
    sha256="0" * 64,
    departments=(("05", "ANTIOQUIA"), ("11", "BOGOTÁ, D.C.")),
    municipalities=(("05001", "MEDELLÍN"), ("11001", "BOGOTÁ, D.C.")),
    department_aliases=(("Distrito Capital de Bogotá", "11"),),
    municipality_aliases=(("Bogotá", "11001"),),
)


@dataclass(frozen=True, slots=True)
class Source:
    dataset_id: str = "abcd-1234"

    def descriptor(self) -> dict[str, object]:
        return {"kind": "test", "dataset_id": self.dataset_id}


FIELDS = (
    col("id_proceso", "text", "process_id", "text", "Process", required=True),
    col("nit_entidad", "text", "buyer_nit", "text", "Buyer NIT", key=NitKey()),
    col("depto", "text", "department", "text", "Department", key=DepartmentKey()),
    col("ciudad", "text", "municipality", "text", "City", key=MunicipalityKey("department")),
    col("titulo", "text", "title", "text", "Title", search=True),
    col("codigo", "text", "unspsc", "text", "UNSPSC", key=UnspscKey(), missing=("UNSPECIFIED",)),
    col("fecha", "calendar_date", "published_on", "date", "Published"),
    col("valor", "number", "value", "money", "Value"),
    keep("nota", "text"),
    drop("correo", "text", "personal contact"),
)


def definition(**changes) -> TableDefinition:
    values = {
        "table_id": "test.processes",
        "title": "Test processes",
        "description": "Synthetic",
        "grain": "row",
        "source": Source(),
        "fields": FIELDS,
        "row_key": ContentKey(),
        "refresh": FullSnapshot(),
        "windows": YearWindows("fecha", 2024),
        "sort_by": ("buyer_nit", "published_on"),
        "search": Search(("title",)),
        "serving": (ServingCopy("processes_by_unspsc", ("unspsc",)),),
    }
    return TableDefinition(**{**values, **changes})


def row(identifier, process="P1", nit="899999001", depto="Antioquia", ciudad="Medellín", **values):
    return {
        ":id": f"row-{identifier}",
        "id_proceso": process,
        "nit_entidad": nit,
        "depto": depto,
        "ciudad": ciudad,
        "titulo": values.get("titulo", "Compra de café"),
        "codigo": values.get("codigo", "V1.50201706"),
        "fecha": values.get("fecha", "2025-03-01T00:00:00.000"),
        "valor": values.get("valor", "1000"),
        "nota": values.get("nota", "libre"),
        ":updated_at": values.get(":updated_at", "2026-10-01T00:00:00.000Z"),
    }


def csv_page(path: Path, header, rows) -> Path:
    def cell(value):
        return "" if value is None else '"' + str(value).replace('"', '""') + '"'

    lines = [",".join(f'"{name}"' for name in header)]
    lines += [",".join(cell(item.get(name)) for name in header) for item in rows]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def counts(table: TableDefinition, rows, year=2026) -> dict[str, int]:
    result = dict.fromkeys(window_ids(table.windows, year), 0)
    for item in rows:
        value = item.get(table.windows.field) if table.windows else None
        window = window_of(table.windows, int(value[:4]) if value else None, year)
        result[window] += 1
    return result


def build(
    tmp_path, table, pages, *, name="build", previous=None, merge=None, windows=None, threads=1
):
    runtime = TableBuildRuntime(tmp_path / name / "duckdb", memory_limit_mb=256, threads=threads)
    header = build_header(table, with_updated_at=isinstance(table.refresh, Incremental))
    stager = TableStager(runtime, tmp_path / name / "parts", header)
    every = []
    for index, rows in enumerate(pages):
        stager.add_csv(csv_page(tmp_path / name / f"page-{index}.csv", header, rows))
        every += rows
    plan = TableBuildPlan(
        definition=table,
        header=header,
        parts=tuple(stager.parts),
        source_windows=windows if windows is not None else counts(table, every),
        current_year=2026,
        divipola=DIVIPOLA,
        work=tmp_path / name / "revision",
        previous_rows=previous,
        merge_into=merge,
    )
    return TableBuilder(runtime, plan).build(), plan.work


def read(path: Path) -> list[dict]:
    return pq.read_table(path).to_pylist()


def test_definition_classifies_every_field_once_and_never_fetches_excluded():
    table = definition()
    assert table.fetched_sources() == (
        "id_proceso",
        "nit_entidad",
        "depto",
        "ciudad",
        "titulo",
        "codigo",
        "fecha",
        "valor",
        "nota",
    )
    assert "correo" not in build_header(table, with_updated_at=True)
    assert [column.name for column in table.columns()][:6] == [
        "process_id",
        "buyer_nit",
        "buyer_nit_dv",
        "buyer_nit_form",
        "buyer_nit_digits",
        "department",
    ]
    assert table.descriptor()["excluded"] == {"correo": "personal contact"}
    assert len(table.definition_sha256) == 64
    assert definition(title="Changed").definition_sha256 != table.definition_sha256


@pytest.mark.parametrize(
    "changes",
    [
        {"fields": (*FIELDS, keep("nota", "text"))},
        {"sort_by": ("unknown",)},
        {"row_key": EntityKey("buyer_nit")},
        {"search": None},
        {"table_id": "processes"},
        {"windows": YearWindows("missing_field", 2024)},
    ],
)
def test_inconsistent_definitions_are_rejected(changes):
    with pytest.raises(ContractViolation) as failure:
        definition(**changes)
    assert failure.value.to_error_detail().code == "TABLE_DEFINITION_INVALID"


def test_full_build_writes_typed_sorted_rows_and_accounts_for_every_row(tmp_path):
    rows = [
        row("a", nit="900123456", depto="Distrito Capital de Bogotá", ciudad="Bogotá"),
        row("b", nit="No Definido", codigo="UNSPECIFIED", valor="no es un valor", fecha=None),
        row("c", process=None),
        row("d", titulo="Adquisición de CAFÉ orgánico", fecha="2023-05-01T00:00:00.000"),
    ]
    result, work = build(tmp_path, definition(reject_tolerance=0.5), [rows[:2], rows[2:]])
    assert (result.raw_rows, result.rows, result.rejected, result.superseded) == (4, 3, 1, 0)
    assert result.rejected_by_column == {"process_id": 1}
    assert result.missing["buyer_nit"] == 1 and result.missing["unspsc"] == 1
    assert result.invalid == {"value": 1}
    assert result.nit_forms["buyer_nit"] == {"missing": 1, "nit": 3}
    assert {window.window_id: window.rows for window in result.windows} == {
        "lt2024": 1,
        "2024": 0,
        "2025": 2,
        "2026": 0,
        "ge2027": 0,
        "null": 1,
    }
    typed = read(work / "rows.parquet")
    assert [item["buyer_nit"] for item in typed] == ["899999001", "900123456", None]
    first = typed[0]
    assert first["unspsc"] == "50201706" and first["unspsc_family"] == "5020"
    assert first["department_code"] == "05" and first["municipality_code"] == "05001"
    assert first["published_on"] == dt.date(2023, 5, 1)
    assert first["value"] == Decimal("1000.00")
    assert first["search_text"] == "adquisicion de cafe organico"
    assert typed[1]["municipality_code"] == "11001" and typed[1]["department_code"] == "11"
    assert "nota" not in typed[0] and "correo" not in typed[0]
    raw = read(work / "raw.parquet")
    assert len(raw) == 4 and {"nota", "row_key", "row_hash", "window_id"} <= set(raw[0])
    assert {item["source_row_id"] for item in raw} == {"row-a", "row-b", "row-c", "row-d"}
    assert result.changes == {"added": 3, "changed": 0, "removed": 0}
    assert set(result.files) == {"raw.parquet", "rows.parquet", "serving.duckdb", "changes.parquet"}
    assert result.serving_tables == {"processes": 3, "processes_by_unspsc": 3}


def test_identical_rows_are_kept_with_numbered_keys(tmp_path):
    same = [row("a"), row("b"), row("c", process="P2")]
    result, work = build(tmp_path, definition(), [same])
    keys = sorted(item["row_key"] for item in read(work / "rows.parquet"))
    assert result.rows == 3 and len(set(keys)) == 3
    assert sum(key.endswith("-2") for key in keys) == 1


def test_entity_key_keeps_the_latest_version(tmp_path):
    fields = (
        *FIELDS[:-2],
        col("nota", "text", "updated_on", "date", "Updated"),
        drop("correo", "text", "personal contact"),
    )
    table = definition(fields=fields, row_key=EntityKey("process_id", latest=("updated_on",)))
    rows = [
        row("a", nota="2026-01-01T00:00:00.000", valor="1"),
        row("b", nota="2026-02-01T00:00:00.000", valor="2"),
        row("c", nota=None, valor="3"),
        row("d", process="P2"),
    ]
    result, work = build(tmp_path, table, [rows])
    assert (result.rows, result.superseded) == (2, 2)
    kept = {item["row_key"]: item for item in read(work / "rows.parquet")}
    assert kept["P1"]["value"] == Decimal("2.00")


def test_window_counts_must_match_the_source(tmp_path):
    rows = [row("a"), row("b")]
    with pytest.raises(IntegrityFailure) as failure:
        build(tmp_path, definition(), [rows], windows={**counts(definition(), rows), "2025": 3})
    assert failure.value.to_error_detail().code == "TABLE_ROWS_UNRECONCILED"


def test_too_many_rejected_rows_fail_the_build(tmp_path):
    rows = [row("a", process=None), row("b")]
    with pytest.raises(IntegrityFailure) as failure:
        build(tmp_path, definition(), [rows])
    assert failure.value.to_error_detail().code == "TABLE_REJECTED_ROWS_EXCEEDED"


def test_repeated_source_rows_fail_the_build(tmp_path):
    with pytest.raises(IntegrityFailure) as failure:
        build(tmp_path, definition(), [[row("a")], [row("a")]])
    assert failure.value.to_error_detail().code == "TABLE_SOURCE_ROWS_REPEATED"


def test_page_with_other_columns_is_rejected(tmp_path):
    runtime = TableBuildRuntime(tmp_path / "duckdb", memory_limit_mb=256, threads=1)
    header = build_header(definition(), with_updated_at=False)
    stager = TableStager(runtime, tmp_path / "parts", header)
    page = csv_page(tmp_path / "page.csv", [*header, "correo"], [row("a")])
    with pytest.raises(IntegrityFailure) as failure:
        stager.add_csv(page)
    assert failure.value.to_error_detail().code == "TABLE_SOURCE_COLUMNS_CHANGED"


def test_stager_reports_the_last_row_identifier_in_page_order(tmp_path):
    runtime = TableBuildRuntime(tmp_path / "duckdb", memory_limit_mb=256, threads=1)
    header = build_header(definition(), with_updated_at=False)
    stager = TableStager(runtime, tmp_path / "parts", header)
    rows = [row(name) for name in ("zz", "b9", "c1.x~y")]
    rows[1]["titulo"] = 'Línea con "comillas"\ny salto'
    staged = stager.add_csv(csv_page(tmp_path / "page.csv", header, rows))
    assert (staged.rows, staged.last_row_id) == (3, "row-c1.x~y")
    assert pq.read_table(stager.parts[0]).column("titulo")[1].as_py() == rows[1]["titulo"]


def test_changes_compare_with_the_previous_revision(tmp_path):
    _, before = build(tmp_path, definition(), [[row("a"), row("b", process="P2")]], name="one")
    second, after = build(
        tmp_path,
        definition(),
        [[row("a"), row("c", process="P3")]],
        name="two",
        previous=before / "rows.parquet",
    )
    assert second.changes == {"added": 1, "changed": 0, "removed": 1}
    changes = read(after / "changes.parquet")
    assert sorted(item["change"] for item in changes) == ["added", "removed"]


def test_incremental_merge_replaces_updated_rows_by_source_row_id(tmp_path):
    table = definition(refresh=Incremental())
    base = [row("a", valor="1"), row("b", process="P2"), row("c", process="P3")]
    _, first = build(tmp_path, table, [base], name="full")
    update = [row("b", process="P2", valor="99"), row("d", process="P4")]
    merged = base[:1] + update + base[2:]
    result, work = build(
        tmp_path,
        table,
        [update],
        name="merge",
        previous=first / "rows.parquet",
        merge=first / "raw.parquet",
        windows=counts(table, merged),
    )
    assert (result.fetched_rows, result.raw_rows, result.rows) == (2, 4, 4)
    assert result.changes == {"added": 2, "changed": 0, "removed": 1}
    assert result.high_water_mark == "2026-10-01T00:00:00.000Z"
    values = {item["process_id"]: item["value"] for item in read(work / "rows.parquet")}
    assert values["P2"] == Decimal("99.00")


def test_incremental_merge_that_misses_a_deletion_does_not_reconcile(tmp_path):
    table = definition(refresh=Incremental())
    base = [row("a"), row("b", process="P2")]
    _, first = build(tmp_path, table, [base], name="full")
    with pytest.raises(IntegrityFailure) as failure:
        build(
            tmp_path,
            table,
            [[]],
            name="merge",
            merge=first / "raw.parquet",
            windows=counts(table, base[:1]),
        )
    assert failure.value.to_error_detail().code == "TABLE_ROWS_UNRECONCILED"


def test_serving_database_has_sorted_copies_and_accent_insensitive_search(tmp_path):
    rows = [
        row("a", titulo="Suministro de café para oficinas", codigo="V1.50201706"),
        row("b", process="P2", titulo="Compra de CAFE en grano", codigo="V1.50201700"),
        row("c", process="P3", titulo="Servicio de aseo", codigo="V1.76111500"),
    ]
    result, work = build(tmp_path, definition(), [rows])
    assert result.full_text is True
    with duckdb.connect(str(work / "serving.duckdb"), read_only=True) as connection:
        connection.execute("LOAD fts")
        for query in ("café", "cafe", "CAFÉS"):
            found = connection.execute(
                "SELECT process_id FROM (SELECT *, fts_main_processes.match_bm25(row_key, ?) "
                "AS score FROM processes) WHERE score IS NOT NULL ORDER BY process_id",
                [query.lower()],
            ).fetchall()
            assert found == [("P1",), ("P2",)]
        ordered = connection.execute("SELECT unspsc FROM processes_by_unspsc").fetchall()
        assert ordered == sorted(ordered)


def test_parallel_build_keeps_the_sorted_order_and_leaves_no_scratch(tmp_path):
    # Two pages and two threads: intermediate files are written in any order,
    # the outputs only through an explicit ORDER BY.
    pages = [
        [
            row(
                f"{page}-{index:06d}",
                process=f"P{index % 5000}",
                nit=str(899999001 + (index * 7919) % 997),
                fecha=f"202{4 + index % 2}-0{1 + index % 9}-1{index % 9}T00:00:00.000",
                valor=str(index),
            )
            for index in range(65_000)
        ]
        for page in range(2)
    ]
    result, work = build(tmp_path, definition(), pages, threads=2)
    assert result.rows == 130_000
    rows = pq.read_table(work / "rows.parquet", columns=["row_key", "buyer_nit", "published_on"])
    keys = list(zip(*(rows.column(name).to_pylist() for name in rows.column_names), strict=True))
    assert keys == sorted(keys, key=lambda item: (item[1], item[2], item[0]))
    groups = pq.ParquetFile(work / "rows.parquet").metadata
    sizes = [groups.row_group(index).num_rows for index in range(groups.num_row_groups)]
    assert max(sizes) == 122_880 and sum(sizes) == 130_000
    with duckdb.connect(str(work / "serving.duckdb"), read_only=True) as connection:
        served = [key for (key,) in connection.execute("SELECT row_key FROM processes").fetchall()]
    assert served == [key for key, _, _ in keys]
    leftovers = {path.name for path in (tmp_path / "build" / "duckdb").iterdir()}
    assert not leftovers & {"typed.parquet", "scratch.duckdb", "scratch.duckdb.wal"}


def test_per_row_expressions_never_hold_a_subquery():
    # DuckDB evaluates a per-row correlated subquery by first buffering every
    # column of every row; place codes come from lookups over distinct labels.
    city_code = col(
        "cod_ciudad", "text", "city_code", "text", "City code", key=MunicipalityCodeKey()
    )
    table = definition(fields=(*FIELDS[:-1], city_code, FIELDS[-1]))
    outputs, checks, _, lookups = _Compiler(table).compile()
    assert len(lookups) == 2
    assert not any("select" in item.sql.lower() for item in (*outputs, *checks))
    assert {item.name for item in outputs} >= {"department_code", "municipality_code", "city_code"}


def test_runtime_bounds_are_reviewed():
    with pytest.raises(ContractViolation):
        TableBuildRuntime(Path("/tmp/x"), memory_limit_mb=64)  # noqa: S108 - never created


def test_header_must_match_the_definition(tmp_path):
    runtime = TableBuildRuntime(tmp_path / "duckdb", memory_limit_mb=256, threads=1)
    plan = TableBuildPlan(
        definition=definition(),
        header=(":id", "nit_entidad"),
        parts=(),
        source_windows={},
        current_year=2026,
        divipola=DIVIPOLA,
        work=tmp_path / "work",
    )
    with pytest.raises(ContractViolation):
        TableBuilder(runtime, replace(plan))
