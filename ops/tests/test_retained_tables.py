"""Socrata retained-table refreshes against an in-memory source (no network)."""

from __future__ import annotations

import asyncio
import json
import os
import signal
import subprocess
import sys
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from fake_socrata import TRUTH, FakeSocrata, bid_row, process_row
from ops.runtime import retained_tables
from ops.runtime.retained_tables import RefreshOptions, refresh_table

from cpdi_contracts import IntegrityFailure
from cpdi_geography import load_divipola_reference
from cpdi_lakehouse import RetainedTableJournal, RetainedTableStore
from cpdi_source_socrata import SECOP_BIDS, SECOP_PROCESSES

ROOT = Path(__file__).resolve().parents[2]
DIVIPOLA = load_divipola_reference(ROOT)
TICK = [datetime(2026, 10, 3, 9, 30, tzinfo=UTC)]


def ticking() -> datetime:
    """Revision ids carry the build second; every call is a later second."""

    TICK[0] += timedelta(seconds=1)
    return TICK[0]


def options(now=None, **changes) -> RefreshOptions:
    values = {
        "deadline": time.monotonic() + 600,
        "memory_mb": 256,
        "threads": 1,
        "page_rows": 2,
        "divipola": DIVIPOLA,
        "now": now or ticking,
    }
    return RefreshOptions(**{**values, **changes})


def run(root: Path, fake: FakeSocrata, **changes) -> dict:
    async def go():
        with RetainedTableJournal(root).locked() as journal:
            return await refresh_table(
                journal, fake.definition, options(http_factory=lambda _spool: fake, **changes)
            )

    return asyncio.run(go())


def fail(root: Path, fake: FakeSocrata, **changes) -> str:
    with pytest.raises(IntegrityFailure) as failure:
        run(root, fake, **changes)
    return failure.value.to_error_detail().code


@pytest.fixture
def processes(tmp_path: Path) -> FakeSocrata:
    return FakeSocrata(
        SECOP_PROCESSES,
        tmp_path / "fake",
        rows=[
            process_row(1),
            process_row(2, nit_entidad="8050264385", fecha_de_publicacion_del=None),
            process_row(
                3, departamento_entidad="Distrito Capital de Bogotá", ciudad_entidad="Bogotá"
            ),
            process_row(4, fecha_de_publicacion_del="2026-09-30T00:00:00.000"),
            process_row(5, codigo_principal_de_categoria="UNSPECIFIED"),
        ],
    )


def test_full_snapshot_publishes_reconciled_rows_without_excluded_fields(tmp_path, processes):
    root = tmp_path / "tables"
    receipt = run(root, processes)
    assert receipt["status"] == "published"
    assert (receipt["source_rows"], receipt["rows"], receipt["pages"]) == (5, 5, 3)
    manifest = RetainedTableStore(root).current("secop.processes")
    assert manifest.source.truth_last_modified == TRUTH
    assert manifest.source.licence == "CC-BY-SA-4.0"
    assert {w.window_id: w.rows for w in manifest.windows if w.rows} == {
        "2025": 3,
        "2026": 1,
        "null": 1,
    }
    assert manifest.quality.nit_forms["buyer_nit"] == {"nit": 4, "nit_dv": 1}
    assert manifest.quality.missing["unspsc"] == 1
    for select in processes.csv_selects():
        assert select.startswith(":id,entidad,nit_entidad,")
        assert "nombre_del_adjudicador" not in select.split(",")
    assert [item[0].rsplit("/", 1)[-1] for item in processes.requests[:2]] == [
        "p6dx-8zbt.json",
        "p6dx-8zbt.json",
    ]


def test_unchanged_source_is_skipped_and_a_new_revision_keeps_two(tmp_path, processes):
    root = tmp_path / "tables"
    first = run(root, processes)
    assert run(root, processes)["status"] == "unchanged"
    processes.rows_updated_at += 1
    processes.rows.append(process_row(6))
    second = run(root, processes)
    assert second["status"] == "published"
    assert second["changes"] == {
        "previous_revision_id": first["revision_id"],
        "added": 1,
        "changed": 0,
        "removed": 0,
    }
    processes.rows_updated_at += 1
    third = run(root, processes, full=True)
    store = RetainedTableStore(root)
    assert store.revisions("secop.processes") == sorted(
        [second["revision_id"], third["revision_id"]]
    )
    phases = [item.phase for item in RetainedTableJournal(root).attempts("secop.processes")]
    assert phases == ["published", "published", "unchanged", "published"]


def test_source_change_during_snapshot_is_retried_once(tmp_path, processes):
    root = tmp_path / "tables"
    # The third request (the first page) sees a new revision; the retry is stable.
    processes.truth = lambda n: TRUTH if n != 3 else "Sat, 03 Oct 2026 07:16:57 GMT"
    receipt = run(root, processes)
    manifest = RetainedTableStore(root).current("secop.processes")
    assert receipt["status"] == "published" and manifest.acquisition.attempts == 2


def test_source_that_keeps_changing_keeps_the_previous_revision(tmp_path, processes):
    root = tmp_path / "tables"
    served = run(root, processes)
    processes.rows_updated_at += 1
    processes.truth = lambda n: f"changing-{n}"
    assert fail(root, processes) == "TABLE_SOURCE_CHANGED_DURING_SNAPSHOT"
    store = RetainedTableStore(root)
    assert store.current("secop.processes").revision_id == served["revision_id"]
    latest = RetainedTableJournal(root).attempts("secop.processes")[0]
    assert (latest.phase, latest.code) == ("failed", "TABLE_SOURCE_CHANGED_DURING_SNAPSHOT")


@pytest.mark.parametrize(
    "change",
    [
        {"precio_base": "text"},  # a mapped column changed type
        {"nit_entidad": None},  # a mapped key column disappeared
        {"ppi": None},  # a passthrough column disappeared
    ],
)
def test_schema_change_on_a_fetched_column_fails_closed(tmp_path, processes, change):
    root = tmp_path / "tables"
    served = run(root, processes)
    schema = dict(SECOP_PROCESSES.source_schema())
    for name, kind in change.items():
        if kind is None:
            del schema[name]
        else:
            schema[name] = kind
    processes.schema = schema
    processes.rows_updated_at += 1
    before = len(processes.requests)
    assert fail(root, processes) == "TABLE_SOURCE_SCHEMA_CHANGED"
    assert not any(url.endswith(".csv") for url, _ in processes.requests[before:])
    assert RetainedTableStore(root).current("secop.processes").revision_id == served["revision_id"]


def test_new_unclassified_source_field_is_never_requested(tmp_path, processes):
    root = tmp_path / "tables"
    processes.schema = {**SECOP_PROCESSES.source_schema(), "correo_contacto": "text"}
    run(root, processes)
    manifest = RetainedTableStore(root).current("secop.processes")
    assert manifest.source.unclassified_fields == ["correo_contacto"]
    assert all("correo_contacto" not in select for select in processes.csv_selects())


def test_licence_change_fails_closed(tmp_path, processes):
    processes.licence_id = "OTHER"
    assert fail(tmp_path / "tables", processes) == "TABLE_SOURCE_TERMS_CHANGED"


def test_count_mismatch_keeps_the_previous_revision(tmp_path, processes):
    root = tmp_path / "tables"
    served = run(root, processes)
    processes.rows_updated_at += 1
    processes.count_offset = 1
    assert fail(root, processes) == "TABLE_ROWS_UNRECONCILED"
    assert RetainedTableStore(root).current("secop.processes").revision_id == served["revision_id"]


def test_incremental_table_merges_changes_and_reconciles_deletions(tmp_path):
    root = tmp_path / "tables"
    clock = [datetime(2026, 10, 2, 9, 30, tzinfo=UTC)]
    fake = FakeSocrata(
        SECOP_BIDS,
        tmp_path / "fake",
        rows=[bid_row(n, updated="2026-08-01T00:00:00.000Z") for n in range(1, 5)]
        + [bid_row(5, updated="2026-09-03T05:17:15.486Z")],
    )
    first = run(root, fake, now=lambda: clock[0])
    assert first["mode"] == "full" and first["rows"] == 5
    clock[0] += timedelta(days=1)
    fake.rows_updated_at += 1
    fake.rows[1] = bid_row(2, updated="2026-10-03T06:28:04.963Z", proveedor="Renombrado")
    fake.rows.append(bid_row(6, updated="2026-10-03T06:28:04.963Z"))
    second = run(root, fake, now=lambda: clock[0])
    assert (second["mode"], second["rows"]) == ("incremental", 6)
    since = [query.get("$where") for url, query in fake.requests if url.endswith(".csv")][-1]
    # The previous high-water mark minus the reviewed one-hour overlap.
    assert ":updated_at >= '2026-09-03T04:17:15.486'" in since
    manifest = RetainedTableStore(root).current("secop.bids")
    assert manifest.acquisition.rows_fetched == 3
    assert (manifest.changes.added, manifest.changes.removed) == (2, 1)
    clock[0] += timedelta(days=1)
    fake.rows_updated_at += 1
    del fake.rows[0]
    third = run(root, fake, now=lambda: clock[0])
    manifest = RetainedTableStore(root).current("secop.bids")
    assert (third["mode"], third["rows"], manifest.acquisition.attempts) == ("full", 5, 2)
    clock[0] += timedelta(days=8)
    fake.rows_updated_at += 1
    assert run(root, fake, now=lambda: clock[0])["mode"] == "full"


def test_missing_truth_header_fails(tmp_path, processes):
    processes.truth = lambda _n: ""
    assert fail(tmp_path / "tables", processes) == "TABLE_SOURCE_TRUTH_MISSING"


def test_rate_limit_retry_after_is_respected(tmp_path, processes):
    from cpdi_contracts import RateLimited

    original = processes.fetch
    calls = []
    slept = []

    async def limited(request, context):
        calls.append(1)
        if len(calls) == 2:
            raise RateLimited(
                "slow down", code="HTTP_RETRY_DEFERRED", details={"retry_after_seconds": 90}
            )
        return await original(request, context)

    async def sleep(seconds):
        slept.append(seconds)

    processes.fetch = limited
    acquirer = retained_tables.SocrataTableAcquirer(
        SECOP_PROCESSES,
        processes,
        "tables-secop.processes-0123456789ab",
        time.monotonic() + 600,
        sleep=sleep,
    )
    asyncio.run(acquirer.metadata())
    asyncio.run(acquirer.metadata())
    assert slept == [90.0]


def test_killed_refresh_never_touches_the_published_revision(tmp_path, processes):
    root = tmp_path / "tables"
    served = run(root, processes)
    pointer = (root / "secop.processes" / "current.json").read_bytes()
    marker = tmp_path / "reached-page-2"
    child = subprocess.Popen(
        [
            sys.executable,
            str(Path(__file__).with_name("retained_tables_child.py")),
            str(root),
            str(marker),
        ],
        env={**os.environ, "PYTHONPATH": os.pathsep.join(sys.path)},
    )
    try:
        deadline = time.monotonic() + 120
        while not marker.exists():
            assert child.poll() is None and time.monotonic() < deadline
            time.sleep(0.1)
        os.kill(child.pid, signal.SIGKILL)
        child.wait(timeout=30)
    finally:
        if child.poll() is None:
            child.kill()
    assert (root / "secop.processes" / "current.json").read_bytes() == pointer
    store = RetainedTableStore(root)
    assert store.current("secop.processes").revision_id == served["revision_id"]
    store.verify(
        store.current("secop.processes"),
        store.revision_dir("secop.processes", served["revision_id"]),
    )
    assert any((root / ".staging").iterdir())
    processes.rows_updated_at += 1
    assert run(root, processes)["status"] == "published"
    attempts = RetainedTableJournal(root).attempts("secop.processes")
    assert [(item.phase, item.code) for item in attempts[:2]] == [
        ("published", None),
        ("failed", "TABLE_REFRESH_INTERRUPTED"),
    ]
    assert not any((root / ".staging").iterdir())


def test_status_reports_current_revision_and_stale_reason(tmp_path, processes, monkeypatch):
    root = tmp_path / "tables"
    run(root, processes)
    processes.rows_updated_at += 1
    processes.count_offset = 1
    fail(root, processes)
    report = retained_tables.status(root, verify=True)["tables"]["secop.processes"]
    assert report["current"]["servable"] is True and report["current"]["verified"] is True
    assert report["last_attempt"]["phase"] == "failed"
    assert report["stale_reason"] == "TABLE_ROWS_UNRECONCILED"
    assert report["stale_since"] == report["last_attempt"]["started_at"]
    assert retained_tables.status(root)["tables"]["secop.bids"] == {
        "current": None,
        "revisions": [],
    }


def test_cli_rejects_relative_roots_and_unknown_tables(capsys):
    with pytest.raises(SystemExit):
        retained_tables.main(["refresh", "--root", "relative", "--all"])
    with pytest.raises(SystemExit):
        retained_tables.main(["refresh", "--root", "/srv/x", "--table", "secop.unknown"])
    assert retained_tables.main(["tables"]) == 0
    assert json.loads(capsys.readouterr().out.splitlines()[-1])[:2] == [
        "secop.bids",
        "secop.suppliers",
    ]
