"""Publish, prune, verify, lock and crash recovery of the retained table store."""

from __future__ import annotations

import json
import os
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4

import pytest
from test_table_build import DIVIPOLA, build, definition, row

from cpdi_contracts import ContractViolation, IntegrityFailure
from cpdi_contracts.retained_tables import RetainedTableManifest
from cpdi_lakehouse import (
    RetainedTableJournal,
    RetainedTableStore,
    build_manifest,
    revision_ref,
    write_manifest,
)

TABLE = definition()
CLOCK = [datetime(2026, 10, 3, 9, 30, tzinfo=UTC)]


def tick() -> datetime:
    CLOCK[0] += timedelta(seconds=5)
    return CLOCK[0]


def source() -> dict:
    return {
        "kind": "socrata",
        "dataset_id": "abcd-1234",
        "host": "www.datos.gov.co",
        "title": "Synthetic",
        "publisher": "Test publisher",
        "licence": "CC-BY-SA-4.0",
        "licence_id": "CC_40_BY_SA",
        "landing_page": "https://www.datos.gov.co/d/abcd-1234",
        "rows_updated_at": 1790985396,
        "view_last_modified": 1779126852,
        "truth_last_modified": "Fri, 02 Oct 2026 22:32:17 GMT",
        "schema_sha256": "a" * 64,
        "unclassified_fields": [],
    }


def candidate(root: Path, rows: list[dict], previous: RetainedTableManifest | None = None):
    """Build one revision in the store's staging area and sign its manifest."""

    staging = root / ".staging" / f"run-{uuid4().hex[:12]}"
    previous_rows = None
    if previous is not None:
        previous_rows = (
            RetainedTableStore(root).revision_dir(previous.table_id, previous.revision_id)
            / "rows.parquet"
        )
    result, work = build(staging, TABLE, [rows], previous=previous_rows)
    started = tick()
    manifest = build_manifest(
        TABLE,
        result,
        source=source(),
        acquisition={
            "mode": "full",
            "scope": None,
            "updated_since": None,
            "pages": 1,
            "rows_fetched": result.fetched_rows,
            "page_receipts_sha256": "b" * 64,
            "high_water_mark": None,
            "last_full_at": started,
            "retrieved_from": started,
            "retrieved_to": started,
            "attempts": 1,
        },
        divipola=DIVIPOLA,
        previous_revision_id=None if previous is None else previous.revision_id,
        built_at=tick(),
    )
    write_manifest(manifest, work)
    return manifest, work


def publish(root: Path, rows: list[dict]) -> RetainedTableManifest:
    store = RetainedTableStore(root)
    with RetainedTableJournal(root).locked() as journal:
        admission = journal.admit(TABLE.table_id, TABLE.definition_sha256)
        manifest, work = candidate(root, rows, store.current(TABLE.table_id))
        prepared = journal.prepare(admission, manifest, work)
        store.publish(manifest, work, on_published=lambda: journal.published(prepared))
    return manifest


def test_publish_points_current_at_a_verified_revision(tmp_path):
    root = tmp_path / "tables"
    manifest = publish(root, [row("a"), row("b", process="P2")])
    store = RetainedTableStore(root)
    assert store.current(TABLE.table_id) == manifest
    directory = store.revision_dir(TABLE.table_id, manifest.revision_id)
    assert sorted(path.name for path in directory.iterdir()) == [
        "changes.parquet",
        "manifest.json",
        "raw.parquet",
        "rows.parquet",
        "serving.duckdb",
    ]
    assert set(store.identity(manifest, directory)) == set(manifest.files)
    assert (
        store.verify(manifest, directory)["rows.parquet"] == manifest.files["rows.parquet"].sha256
    )
    pointer = json.loads((root / TABLE.table_id / "current.json").read_text())
    assert pointer == {"revision_id": manifest.revision_id, "manifest_sha256": manifest.sha256}
    attempts = RetainedTableJournal(root).attempts(TABLE.table_id)
    assert [item.phase for item in attempts] == ["published"]
    assert attempts[0].candidate == revision_ref(manifest)
    assert manifest.quality.source_rows == manifest.quality.raw_rows == 2


def test_two_revisions_are_kept_and_older_ones_pruned(tmp_path):
    root = tmp_path / "tables"
    first = publish(root, [row("a")])
    second = publish(root, [row("a"), row("b", process="P2")])
    store = RetainedTableStore(root)
    assert store.revisions(TABLE.table_id) == sorted([first.revision_id, second.revision_id])
    assert second.changes.previous_revision_id == first.revision_id
    assert (second.changes.added, second.changes.removed) == (1, 0)
    third = publish(root, [row("c", process="P3")])
    assert store.revisions(TABLE.table_id) == sorted([second.revision_id, third.revision_id])
    assert store.current(TABLE.table_id) == third


def test_verify_rehashes_and_identity_checks_size(tmp_path):
    root = tmp_path / "tables"
    manifest = publish(root, [row("a")])
    store = RetainedTableStore(root)
    path = store.revision_dir(TABLE.table_id, manifest.revision_id) / "rows.parquet"
    body = bytearray(path.read_bytes())
    body[len(body) // 2] ^= 1
    path.write_bytes(bytes(body))
    store.identity(manifest, path.parent)  # Same size: the cheap reader check passes.
    with pytest.raises(IntegrityFailure) as failure:
        store.verify(manifest, path.parent)
    assert failure.value.to_error_detail().code == "TABLE_FILE_INTEGRITY"
    path.write_bytes(bytes(body[:-1]))
    with pytest.raises(IntegrityFailure):
        store.identity(manifest, path.parent)


def test_changed_manifest_or_pointer_is_never_served(tmp_path):
    root = tmp_path / "tables"
    manifest = publish(root, [row("a")])
    store = RetainedTableStore(root)
    path = store.revision_dir(TABLE.table_id, manifest.revision_id) / "manifest.json"
    payload = json.loads(path.read_text())
    payload["quality"]["rows"] = 0
    path.write_text(json.dumps(payload))
    with pytest.raises(IntegrityFailure) as failure:
        store.current(TABLE.table_id)
    assert failure.value.to_error_detail().code == "TABLE_MANIFEST_INVALID"


def test_killed_run_leaves_current_and_serving_revision_unchanged(tmp_path):
    root = tmp_path / "tables"
    served = publish(root, [row("a")])
    store = RetainedTableStore(root)
    before = (root / TABLE.table_id / "current.json").read_bytes()
    with RetainedTableJournal(root).locked() as journal:
        admission = journal.admit(TABLE.table_id, TABLE.definition_sha256)
        candidate(root, [row("b", process="P2")], served)
        # The process dies here: built files sit in staging, nothing was published.
    assert (root / TABLE.table_id / "current.json").read_bytes() == before
    assert store.current(TABLE.table_id) == served
    assert any((root / ".staging").iterdir())
    with RetainedTableJournal(root).locked() as journal:
        journal.clear_scratch()
        next_attempt = journal.admit(TABLE.table_id, TABLE.definition_sha256)
        settled = journal.records(TABLE.table_id, admission.run_id)[-1]
        assert (settled.phase, settled.code) == ("failed", "TABLE_REFRESH_INTERRUPTED")
        assert next_attempt.prior == revision_ref(served)
    assert not any((root / ".staging").iterdir())


def test_crash_between_pointer_and_receipt_is_reconciled_as_published(tmp_path):
    root = tmp_path / "tables"
    publish(root, [row("a")])
    store = RetainedTableStore(root)

    class Crash(Exception):
        pass

    def die():
        raise Crash

    with RetainedTableJournal(root).locked() as journal:
        admission = journal.admit(TABLE.table_id, TABLE.definition_sha256)
        manifest, work = candidate(root, [row("b", process="P2")], store.current(TABLE.table_id))
        journal.prepare(admission, manifest, work)
        with pytest.raises(Crash):
            store.publish(manifest, work, on_published=die)
    assert store.current(TABLE.table_id) == manifest
    with RetainedTableJournal(root).locked() as journal:
        journal.admit(TABLE.table_id, TABLE.definition_sha256)
        settled = journal.records(TABLE.table_id, admission.run_id)[-1]
    assert settled.phase == "published" and settled.detail == {"reconciled": "true"}


def test_failed_attempt_keeps_the_prior_revision_and_records_why(tmp_path):
    root = tmp_path / "tables"
    served = publish(root, [row("a")])
    with RetainedTableJournal(root).locked() as journal:
        admission = journal.admit(TABLE.table_id, TABLE.definition_sha256)
        failed = journal.fail(admission, "TABLE_SOURCE_SCHEMA_CHANGED", {"field": "x"})
    assert (failed.phase, failed.code, failed.detail) == (
        "failed",
        "TABLE_SOURCE_SCHEMA_CHANGED",
        {"field": "x"},
    )
    assert RetainedTableStore(root).current(TABLE.table_id) == served
    assert RetainedTableJournal(root).attempts(TABLE.table_id)[0].code == (
        "TABLE_SOURCE_SCHEMA_CHANGED"
    )


def test_refresh_lock_is_exclusive_and_required_for_writes(tmp_path):
    root = tmp_path / "tables"
    with RetainedTableJournal(root).locked():
        with pytest.raises(ContractViolation) as busy:
            with RetainedTableJournal(root).locked():
                pass
        assert busy.value.to_error_detail().code == "TABLE_REFRESH_RUNNING"
    with pytest.raises(IntegrityFailure) as unlocked:
        RetainedTableJournal(root).admit(TABLE.table_id, TABLE.definition_sha256)
    assert unlocked.value.to_error_detail().code == "TABLE_REFRESH_LOCK_REQUIRED"


def test_rollback_points_at_the_other_retained_revision(tmp_path):
    root = tmp_path / "tables"
    first = publish(root, [row("a")])
    publish(root, [row("b", process="P2")])
    store = RetainedTableStore(root)
    with RetainedTableJournal(root).locked() as journal:
        assert journal.store.rollback(TABLE.table_id, first.revision_id) == first
    assert store.current(TABLE.table_id) == first
    path = store.revision_dir(TABLE.table_id, first.revision_id) / "raw.parquet"
    os.truncate(path, 10)
    with pytest.raises(IntegrityFailure):
        store.rollback(TABLE.table_id, first.revision_id)


def test_a_revision_is_never_published_twice(tmp_path):
    root = tmp_path / "tables"
    manifest = publish(root, [row("a")])
    store = RetainedTableStore(root)
    with pytest.raises(ContractViolation) as failure:
        store.publish(manifest, root / "missing")
    assert failure.value.to_error_detail().code == "TABLE_REVISION_EXISTS"
