"""Known-current removal receipts and exact P03 absence gate a sealed restore."""

import sqlite3
from datetime import UTC, datetime
from types import SimpleNamespace
from uuid import uuid4

import pytest
from ops.kubernetes.snapshot_release.report_retention import (
    export_inventory,
    report_purges,
    verify_restore,
)

from cpdi_app_state import SQLiteApplicationState
from cpdi_contracts import MutationContext, ReadContext
from cpdi_contracts.lifecycle import LifecycleCommand
from cpdi_contracts.report_retention import RetireReportFamily
from cpdi_contracts.workflows import (
    CreateWorkRequest,
    IssueWorkReport,
    UpdateWorkRequest,
    WorkDecision,
)
from cpdi_object_store import LocalFilesystemObjectStore, ReportArtifactPurgeStore
from cpdi_reports import (
    CaseReportExecution,
    CaseReportService,
    ReportPublication,
    ReportRetentionService,
)

NOW = datetime(2026, 10, 2, 12, tzinfo=UTC)


def context(key):
    return MutationContext(
        trace_id="report-inventory",
        tenant_id="tenant",
        principal_id="admin",
        purpose_code="test",
        idempotency_key=key,
    )


def copy_database(source, target):
    with sqlite3.connect(source) as src, sqlite3.connect(target) as dest:
        src.backup(dest)


@pytest.fixture
def removal(tmp_path):
    pepper = tmp_path / "pepper"
    pepper.write_bytes(b"p" * 32)
    pepper.chmod(0o600)
    clock = SimpleNamespace(now_utc=lambda: NOW)
    state = SQLiteApplicationState(
        tmp_path / "app.sqlite",
        clock=clock,
        id_factory=SimpleNamespace(new_uuid=lambda: str(uuid4())),
        pepper_file=pepper,
    )
    state.initialize()
    state.bootstrap_tenant("tenant", "admin")
    state.register_internal_service("report-callback")
    ctx = context("create-inventory-case")
    with state.write(ctx) as session:
        work = session.workflows.create(
            CreateWorkRequest(
                kind="market",
                title="Isolated inventory",
                content={
                    "owner": "admin",
                    "scope": {
                        "question": "Isolated artifact retention",
                        "geography": "Fixture",
                        "as_of": "2026-10-02",
                    },
                },
            ),
            [],
            ctx,
        )
    content = work.content.model_copy(deep=True)
    content.decision = WorkDecision(disposition="needs_information", rationale="Isolated review")
    ctx = context("review-inventory-case")
    with state.write(ctx) as session:
        work = session.workflows.update(
            work.case_id, UpdateWorkRequest(expected_revision=1, content=content), ctx
        )
    ctx = context("issue-inventory-report")
    with state.write(ctx) as session:
        report = session.workflows.request_report(
            work.case_id, IssueWorkReport(expected_revision=work.revision), ctx
        )
    store = LocalFilesystemObjectStore(tmp_path / "objects")
    reads = ReadContext(
        trace_id="report-inventory", tenant_id="tenant", principal_id="admin", purpose_code="test"
    )
    report = CaseReportService(
        state, CaseReportExecution(state, store, tmp_path / "pdf", clock)
    ).run(str(report.report_id), reads)
    assert report.status == "ready_for_review"
    old = tmp_path / "old.sqlite"
    copy_database(tmp_path / "app.sqlite", old)
    ctx = context("restrict-inventory-case")
    with state.write(ctx) as session:
        session.lifecycle.update(
            work.case_id,
            LifecycleCommand(
                expected_version=0,
                access="restricted",
                retain_until=NOW,
                reason="Expired isolated artifacts.",
            ),
            ctx,
        )
    purge = ReportArtifactPurgeStore(
        LocalFilesystemObjectStore(tmp_path / "objects", purgeable_prefixes=("reports/",))
    )
    owner = ReportRetentionService(state, purge, ReportPublication(state), store)
    plan = owner.plan(str(report.report_id), reads)
    receipt = owner.retire(
        str(report.report_id),
        RetireReportFamily(
            plan_sha256=plan.sha256,
            confirm_report_id=str(report.report_id),
            reason="Remove isolated artifacts.",
        ),
        context("admit-inventory-removal"),
    )
    return SimpleNamespace(
        path=tmp_path / "app.sqlite",
        old=old,
        report=report,
        receipt=receipt,
        owner=owner,
        store=store,
        purge=purge,
        root=tmp_path,
    )


def test_old_candidate_cannot_forget_admission_or_success_and_restored_bytes_are_refused(removal):
    env = removal
    pending = env.root / "pending.sqlite"
    copy_database(env.path, pending)
    one = env.report.result.artifacts[0]
    with env.store.open_reader(one.object) as reader:
        original = reader.read()
    assert env.owner.resume(env.receipt.sha256, context("finish-removal")).completed
    output = env.root / "inventory.json"
    receipt = export_inventory(env.path, output)
    assert receipt["receipts"] == 1 and output.stat().st_mode & 0o777 == 0o600
    assert (
        verify_restore(env.path, output, receipt["sha256"], env.purge)["confirmed_absent_objects"]
        == 4
    )
    for candidate in [env.old, pending]:
        with pytest.raises(RuntimeError, match="FORGET_REPORT_PURGE"):
            verify_restore(candidate, output, receipt["sha256"], env.purge)
    # Restore one exact old object into the same managed namespace. This is not a purge repair.
    from cpdi_contracts import ObjectMetadata

    scratch = env.root / "restored-object"
    scratch.write_bytes(original)
    env.store.put_file(
        scratch, one.object.key, ObjectMetadata(content_type=one.object.content_type)
    )
    with pytest.raises(RuntimeError, match="RETURNED_REMOVED_REPORT_OBJECT"):
        verify_restore(env.path, output, receipt["sha256"], env.purge)


def test_inventory_is_digest_pinned_and_missing_fence_table_fails_closed(removal):
    output = removal.root / "inventory.json"
    export_inventory(removal.path, output)
    with pytest.raises(RuntimeError, match="INVENTORY_HASH"):
        verify_restore(removal.path, output, "a" * 64, removal.purge)
    with sqlite3.connect(removal.path) as db:
        db.execute("PRAGMA foreign_keys=OFF")
        db.execute("DROP TABLE report_removal_admission")
    with pytest.raises(RuntimeError, match="TABLE_MISSING"):
        report_purges(removal.path)
