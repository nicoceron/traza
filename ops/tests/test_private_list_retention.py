"""Restoration candidates must preserve known private-list removal receipts."""

import hashlib
import json
import sqlite3
import uuid
from contextlib import closing
from datetime import UTC, datetime, timedelta

import pytest
from ops.kubernetes.snapshot_release.paired_state import private_list_purges
from ops.kubernetes.snapshot_release.private_list_retention import (
    export_inventory,
    verify_restore,
)

from cpdi_app_state import SQLiteApplicationState
from cpdi_contracts import MutationContext, ReadContext
from cpdi_contracts.private_list_retention import PurgePrivateList
from cpdi_contracts.private_lists import ChangePrivateList, CreatePrivateList, EditEntry, EntryDraft


class Clock:
    value = datetime(2026, 10, 1, 12, tzinfo=UTC)

    def now_utc(self):
        return self.value


class Ids:
    def new_uuid(self):
        return str(uuid.uuid4())


@pytest.fixture
def fixture(tmp_path):
    pepper = tmp_path / "pepper"
    pepper.write_bytes(b"p" * 32)
    pepper.chmod(0o600)
    path, prior = tmp_path / "app.sqlite", tmp_path / "prior.sqlite"
    clock = Clock()
    state = SQLiteApplicationState(path, pepper_file=pepper, clock=clock, id_factory=Ids())
    state.initialize()
    state.bootstrap_tenant("tenant-a", "admin-a")

    def context(key):
        return MutationContext(
            trace_id="retention-test",
            tenant_id="tenant-a",
            principal_id="admin-a",
            purpose_code="test",
            idempotency_key="retention-test-" + key,
        )

    with state.write(context("create")) as session:
        head = session.private_lists.create(
            CreatePrivateList(
                metadata={
                    "name": "Lista aislada",
                    "purpose_code": "supplier_exclusion",
                    "legal_basis": "Registro aislado de prueba",
                    "owner_id": "admin-a",
                    "review_cadence_days": 7,
                    "retain_until": "2026-10-01",
                },
                reason="Prueba aislada",
            ),
            context("create"),
        ).list
    with state.write(context("entry")) as session:
        head = session.private_lists.edit(
            head.list_id,
            EditEntry(
                expected_version=0,
                action="upsert",
                entry=EntryDraft(
                    primary_name="Empresa aislada eliminable",
                    category="Prueba",
                ),
                reason="Prueba aislada",
            ),
            context("entry"),
        ).list
    with state.write(context("retire")) as session:
        session.private_lists.change(
            head.list_id,
            ChangePrivateList(
                expected_revision=head.revision, action="retire", reason="Fin de prueba"
            ),
            context("retire"),
        )
    with state._database.connection() as source, closing(sqlite3.connect(prior)) as target:
        source.backup(target)
    clock.value += timedelta(days=1)
    read = ReadContext(
        trace_id="test", tenant_id="tenant-a", principal_id="admin-a", purpose_code="test"
    )
    with state.read(read) as session:
        plan = session.private_list_retention.plan(head.list_id, read)
    with state.write(context("purge")) as session:
        receipt = session.private_list_retention.purge(
            head.list_id,
            PurgePrivateList(
                expected_revision=plan.list_revision,
                confirm_list_id=head.list_id,
                plan_sha256=plan.sha256,
                entry_content_only_acknowledged=True,
            ),
            context("purge"),
        )
    return state, path, prior, receipt


def test_inventory_rejects_older_backup_and_passes_retained_removal(fixture, tmp_path):
    _, path, prior, receipt = fixture
    output = tmp_path / "inventory.json"
    exported = export_inventory(path, output)
    assert exported["receipts"] == 1 and output.stat().st_mode & 0o777 == 0o600
    assert json.loads(output.read_text())["receipts"] == {
        f"tenant-a/{receipt.list_id}": receipt.sha256
    }
    assert "Empresa" not in output.read_text()
    assert verify_restore(path, output, exported["sha256"])["status"] == "pass"
    before = hashlib.sha256(prior.read_bytes()).hexdigest()
    with pytest.raises(RuntimeError, match="WOULD_FORGET"):
        verify_restore(prior, output, exported["sha256"])
    assert hashlib.sha256(prior.read_bytes()).hexdigest() == before
    with pytest.raises(RuntimeError, match="INVENTORY_HASH"):
        verify_restore(path, output, "0" * 64)
    with pytest.raises(FileExistsError):
        export_inventory(path, output)


def test_restored_receipt_cannot_hide_reintroduced_entry_content(fixture, tmp_path):
    state, path, _, _ = fixture
    output = tmp_path / "inventory.json"
    exported = export_inventory(path, output)
    with state._database.connection() as db:
        db.execute("DROP TRIGGER private_list_entry_no_update")
        db.execute("UPDATE private_list_entry_revision SET payload_json='{}'")
    with pytest.raises(RuntimeError, match="PURGED_CONTENT_RETURNED"):
        verify_restore(path, output, exported["sha256"])


def test_inventory_refuses_missing_receipt_table_and_changed_hash(fixture):
    state, path, _, _ = fixture
    with state._database.connection() as db:
        db.execute("DROP TRIGGER private_list_purge_no_update")
        db.execute("UPDATE private_list_purge SET sha256=?", ("f" * 64,))
    with pytest.raises(RuntimeError, match="RECEIPT_HASH"):
        private_list_purges(path)
    with state._database.connection() as db:
        db.execute("DROP TABLE private_list_purge")
    with pytest.raises(RuntimeError, match="PURGE_TABLE_MISSING"):
        private_list_purges(path)
