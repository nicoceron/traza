"""Recorded 50-row live samples of the six SECOP datasets through every normaliser.

The fixtures were recorded with ``record-fixture`` through the definitions'
own ``$select``, so excluded personal fields were never downloaded. Each one is
staged and built exactly like a refresh, with the reviewed DIVIPOLA reference.
"""

from __future__ import annotations

import csv
import json
from pathlib import Path

import pyarrow.parquet as pq
import pytest

from cpdi_geography import load_divipola_reference
from cpdi_lakehouse import (
    TableBuilder,
    TableBuildPlan,
    TableBuildRuntime,
    TableStager,
    window_ids,
    window_of,
)
from cpdi_source_socrata import SECOP_TABLES, table_header

ROOT = Path(__file__).resolve().parents[2]
FIXTURES = ROOT / "fixtures/sources/socrata/secop"
DIVIPOLA = load_divipola_reference(ROOT)
YEAR = 2026


def source_windows(definition, path: Path) -> dict[str, int]:
    counts = dict.fromkeys(window_ids(definition.windows, YEAR), 0)
    with path.open(newline="", encoding="utf-8") as stream:
        for row in csv.DictReader(stream):
            value = row[definition.windows.field] or None
            year = None if value is None else float(value[:4] if "-" in value else value)
            counts[window_of(definition.windows, year, YEAR)] += 1
    return counts


@pytest.fixture(scope="module", params=SECOP_TABLES, ids=lambda item: item.table_id)
def built(request, tmp_path_factory):
    definition = request.param
    fixture = FIXTURES / definition.table_id
    work = tmp_path_factory.mktemp(definition.table_id.replace(".", "-"))
    runtime = TableBuildRuntime(work / "duckdb", memory_limit_mb=512, threads=1)
    header = table_header(definition)
    stager = TableStager(runtime, work / "parts", header)
    staged = stager.add_csv(fixture / "rows.csv")
    plan = TableBuildPlan(
        definition=definition,
        header=header,
        parts=tuple(stager.parts),
        source_windows=source_windows(definition, fixture / "rows.csv"),
        current_year=YEAR,
        divipola=DIVIPOLA,
        work=work / "revision",
    )
    result = TableBuilder(runtime, plan).build()
    rows = pq.read_table(plan.work / "rows.parquet").to_pylist()
    return definition, staged, result, rows


def test_fixture_was_recorded_through_the_reviewed_select(built):
    definition, staged, _, _ = built
    fixture = FIXTURES / definition.table_id
    with (fixture / "rows.csv").open(newline="", encoding="utf-8") as stream:
        header = next(csv.reader(stream))
    assert header == list(table_header(definition))
    assert not {item.source for item in definition.excluded()} & set(header)
    metadata = json.loads((fixture / "metadata.json").read_text(encoding="utf-8"))
    assert metadata["id"] == definition.source.dataset_id
    assert staged.rows == 50


def test_every_recorded_row_is_accounted_for(built):
    _, _, result, rows = built
    assert result.raw_rows == 50
    assert result.rows + result.superseded + result.rejected == 50
    assert result.rejected == 0
    assert len(rows) == result.rows
    assert all(window.rows == window.source_rows for window in result.windows)


def test_key_normalisers_read_the_live_spellings(built):
    definition, _, result, rows = built
    for column in definition.columns():
        values = [row[column.name] for row in rows]
        if column.role == "nit":
            forms = result.nit_forms[column.name]
            assert sum(forms.values()) == 50
            claimed = [value for value in values if value is not None]
            assert all(len(value) == 9 and value[0] in "89" for value in claimed)
        elif column.role == "unspsc":
            assert all(value is None or (len(value) == 8 and value.isdigit()) for value in values)
        elif column.role in {"divipola_department", "divipola_municipality"}:
            assert all(value is None or value.isdigit() for value in values)
    if definition.table_id in {"secop.processes", "secop.contracts", "secop.plans"}:
        assert any(row["buyer_nit"] for row in rows)
    if definition.table_id in {"secop.processes", "secop.contracts"}:
        assert any(row["unspsc"] for row in rows)
    if definition.table_id == "secop.plans":
        assert all(row["unspsc_codes"] for row in rows)
    if definition.table_id in {"secop.processes", "secop.contracts"}:
        located = [row for row in rows if row["buyer_department"] is not None]
        assert located and all(row["buyer_department_code"] for row in located)
    if definition.search is not None:
        assert all(row["search_text"] == (row["search_text"] or "").lower() for row in rows)
