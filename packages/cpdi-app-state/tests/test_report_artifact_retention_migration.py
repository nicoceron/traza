"""Real 0037 -> 0038 preservation and schema enforcement, without artifact deletion.

Historical records use existing repository commands. Direct SQL below tests the
new database constraints, not authorization, object inventory or purge admission.
Those composed boundaries are covered by the P18 retention tests.
"""

import hashlib
import shutil
import sqlite3
from types import SimpleNamespace

import pytest
from test_app_state import MIGRATIONS, NOW, make_state, mutation, read
from test_interactive_screening_migration import retained_snapshot, schema_objects
from test_lifecycle import issued, visitor
from test_workflows import save

from cpdi_contracts import canonical_json_hash
from cpdi_contracts.lifecycle import LifecycleCommand
from cpdi_contracts.report_views import (
    CreateReportDerivative,
    RedactionPreview,
    RetainedReportBinding,
    redaction_policy_hash,
)
from cpdi_contracts.workflows import IssueWorkReport

MIGRATION = "p05_0038__report_artifact_retention.sql"


@pytest.fixture
def historical(tmp_path):
    legacy = tmp_path / "legacy-migrations"
    legacy.mkdir()
    for path in MIGRATIONS.glob("p05_*.sql"):
        if path.name.split("__", 1)[0] <= "p05_0037":
            shutil.copy2(path, legacy / path.name)
    state = make_state(tmp_path, migrations_dir=legacy)
    assert state.initialize().current_version == "p05_0037"
    state.bootstrap_tenant("tenant-a", "admin-a")
    state.bootstrap_tenant("tenant-b", "admin-b")
    state.register_internal_service("report-callback")
    work, share, _ = issued(state)
    with state.write(visitor(share)) as session:
        session.lifecycle.exchange(share.token.get_secret_value(), visitor(share))
    with state.read(read()) as session:
        parent = session.reports.get(share.share.report_id, read())
    binding = RetainedReportBinding(
        tenant_id=work.tenant_id,
        case_id=work.case_id,
        case_revision=work.revision,
        work_sha256=work.sha256,
        report_id=str(parent.report_id),
        report_version=parent.version,
        input_sha256=parent.result.input_hash.hex_digest,
        template_code=parent.template_code,
        template_version=parent.template_version,
        template_sha256="a" * 64,
        cutoff=NOW,
    )
    raw = dict(
        schema_version="report-redaction-preview/1",
        parent=binding.model_dump(mode="json"),
        fields=[
            dict(
                field_id="scope.question",
                label="Question",
                value=work.content.scope.question,
                context="Isolated retained input field",
            )
        ],
        omitted_fields=1,
        policy_sha256=redaction_policy_hash(["scope.question"]),
        mandatory_caveats=["Isolated test"],
    )
    preview = RedactionPreview(**raw, sha256=canonical_json_hash(raw))
    body = CreateReportDerivative(
        parent_version=parent.version,
        parent_input_sha256=parent.result.input_hash.hex_digest,
        field_ids=["scope.question"],
        preview_sha256=preview.sha256,
    )
    ctx = mutation(key="historical-derivative")
    with state.write(ctx) as session:
        derivative = session.report_views.create(
            work.case_id, str(parent.report_id), body, preview, ctx
        )
    content = work.content.model_copy(deep=True)
    content.note = "Later historical revision with another pending report"
    current = save(state, work, content, key="historical-new-work")
    ctx = mutation(key="historical-pending-report")
    with state.write(ctx) as session:
        pending = session.workflows.request_report(
            current.case_id, IssueWorkReport(expected_revision=current.revision), ctx
        )
    before = retained_snapshot(state)
    assert all(
        before[name]
        for name in (
            "reports_report_request",
            "work_revision",
            "work_report",
            "report_derivative",
            "lifecycle_report_share",
            "lifecycle_share_session",
            "audit_audit_event",
        )
    )
    return SimpleNamespace(
        state=state,
        path=tmp_path,
        legacy=legacy,
        before=before,
        schema=schema_objects(state),
        work=work,
        current=current,
        parent=parent,
        derivative=derivative,
        pending=pending,
    )


def target(historical, *, suffix="upgrade", trailing_sql=""):
    directory = historical.path / suffix
    shutil.copytree(historical.legacy, directory)
    source = MIGRATIONS / MIGRATION
    (directory / MIGRATION).write_bytes(source.read_bytes() + trailing_sql.encode())
    result = make_state(historical.path, migrations_dir=directory)
    result._id_factory = historical.state._id_factory
    result._clock = historical.state._clock
    return result


def test_additive_upgrade_preserves_every_old_row_hash_index_trigger_and_foreign_key(historical):
    old = historical.state
    with old._database.connection() as db:
        tables = [row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")]
        foreign_keys = {
            name: [tuple(r) for r in db.execute(f'PRAGMA foreign_key_list("{name}")')]
            for name in tables
        }
    upgraded = target(historical)
    result = upgraded.initialize()
    assert result.prior_version == "p05_0037" and result.current_version == "p05_0038"
    assert [m.migration_id for m in result.applied] == ["p05_0038"]
    after = retained_snapshot(upgraded)
    for name, rows in historical.before.items():
        assert (after[name][:-1] if name == "schema_migration" else after[name]) == rows, name
    assert all(row in schema_objects(upgraded) for row in historical.schema)
    with upgraded._database.connection() as db:
        assert foreign_keys == {
            name: [tuple(r) for r in db.execute(f'PRAGMA foreign_key_list("{name}")')]
            for name in tables
        }
        assert db.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert not db.execute("PRAGMA foreign_key_check").fetchall()
        with pytest.raises(sqlite3.IntegrityError, match="UNIQUE"):
            db.execute("INSERT INTO work_revision SELECT * FROM work_revision LIMIT 1")
        with pytest.raises(sqlite3.IntegrityError, match="FOREIGN KEY"):
            db.execute(
                "INSERT INTO work_report VALUES(?,?,?,?,?)",
                ("tenant-a", historical.work.case_id, 9999, "missing-report", NOW.isoformat()),
            )
        with pytest.raises(sqlite3.IntegrityError, match="lineage is immutable"):
            db.execute("UPDATE report_derivative SET payload_sha256=payload_sha256")
        for name in (
            "report_removal_admission",
            "report_removal_member",
            "report_removal_outcome",
            "report_removal_lease",
        ):
            assert after[name] == []
    with upgraded.read(read()) as session:
        assert (
            session.workflows.get(historical.work.case_id, read(), historical.work.revision)
            == historical.work
        )
        assert (
            session.report_views.get(historical.derivative.report_id, read())
            == historical.derivative
        )
        assert session.reports.get(historical.parent.report_id, read()) == historical.parent
    assert not upgraded.initialize().applied
    for path in historical.legacy.glob("*.sql"):
        assert (
            hashlib.sha256(path.read_bytes()).digest()
            == hashlib.sha256((MIGRATIONS / path.name).read_bytes()).digest()
        )


def admission(db, env, report_id, number):
    digest, key = f"{number:064x}", f"{number + 100:064x}"
    # A schema-only receipt body; deliberately not claimed as a validated purge plan.
    db.execute(
        "INSERT INTO report_removal_admission VALUES(?,?,?,?,?,?,?,?)",
        (
            digest,
            "tenant-a",
            env.work.case_id,
            report_id,
            "admin-a",
            key,
            "c" * 64,
            '{"scope":"isolated-schema-constraint-test"}',
        ),
    )
    db.execute("INSERT INTO report_removal_member VALUES(?,?)", (report_id, digest))
    return digest


def outcome(db, report_id, admitted, number, status="failed", kind="pdf"):
    db.execute(
        "INSERT INTO report_removal_outcome"
        "(admission_sha256,report_id,artifact_kind,outcome,sha256,payload_json) "
        "VALUES(?,?,?,?,?,?)",
        (
            admitted,
            report_id,
            kind,
            status,
            f"{number:064x}",
            '{"scope":"isolated-schema-constraint-test"}',
        ),
    )


def test_new_constraints_preserve_family_binding_and_append_only_success_receipts(historical):
    state = target(historical)
    state.initialize()
    with state._database.connection() as db:
        first = admission(db, historical, str(historical.parent.report_id), 1)
        second = admission(db, historical, historical.derivative.report_id, 2)
        with pytest.raises(sqlite3.IntegrityError, match="FOREIGN KEY"):
            outcome(db, historical.derivative.report_id, first, 200)
        with pytest.raises(sqlite3.IntegrityError, match="FOREIGN KEY"):
            db.execute(
                "INSERT INTO report_removal_member VALUES(?,?)",
                (str(historical.pending.report_id), "f" * 64),
            )
        with pytest.raises(sqlite3.IntegrityError, match="UNIQUE"):
            db.execute(
                "INSERT INTO report_removal_admission "
                "SELECT ?,tenant_id,case_id,selected_report_id,principal_id,"
                "key_sha256,request_sha256,payload_json "
                "FROM report_removal_admission WHERE sha256=?",
                ("d" * 64, first),
            )
        outcome(db, str(historical.parent.report_id), first, 201)
        outcome(db, str(historical.parent.report_id), first, 202)
        outcome(db, str(historical.parent.report_id), first, 203, "already_absent")
        with pytest.raises(sqlite3.IntegrityError, match="UNIQUE"):
            outcome(db, str(historical.parent.report_id), first, 204, "deleted")
        with pytest.raises(sqlite3.IntegrityError, match="CHECK"):
            outcome(db, historical.derivative.report_id, second, 205, "rejected")
        with pytest.raises(sqlite3.IntegrityError, match="CHECK"):
            outcome(db, historical.derivative.report_id, second, 206, kind="extra-file")
        for statement in (
            "DELETE FROM report_removal_admission",
            "DELETE FROM report_removal_member",
            "DELETE FROM report_removal_outcome",
            "UPDATE report_removal_admission SET sha256=sha256",
            "UPDATE report_removal_member SET report_id=report_id",
            "UPDATE report_removal_outcome SET sha256=sha256",
        ):
            with pytest.raises(sqlite3.IntegrityError, match="immutable"):
                db.execute(statement)
        db.execute(
            "INSERT INTO report_removal_lease VALUES(?,?,?)",
            (first, "lease-one", "2026-10-02T12:00:00Z"),
        )
        db.execute(
            "UPDATE report_removal_lease SET token='lease-two' WHERE admission_sha256=?", (first,)
        )
        db.execute("DELETE FROM report_removal_lease WHERE admission_sha256=?", (first,))
        assert not db.execute("PRAGMA foreign_key_check").fetchall()


def test_member_permanently_fences_report_updates_even_after_lifecycle_reopens(historical):
    state = target(historical)
    state.initialize()
    with state._database.connection() as db:
        admission(db, historical, str(historical.parent.report_id), 1)
        # An unrelated queued report is unaffected by the new trigger.
        db.execute(
            "UPDATE reports_report_request SET status=status WHERE report_id=?",
            (str(historical.pending.report_id),),
        )
    for access, version in (("restricted", 0), ("active", 1)):
        ctx = mutation(key=f"migration-lifecycle-{access}")
        with state.write(ctx) as session:
            session.lifecycle.update(
                historical.work.case_id,
                LifecycleCommand(
                    expected_version=version,
                    access=access,
                    retain_until=None,
                    reason="Isolated lifecycle after permanent report removal.",
                ),
                ctx,
            )
        with state._database.connection() as db:
            with pytest.raises(sqlite3.IntegrityError, match="Removed report history"):
                db.execute(
                    "UPDATE reports_report_request SET status='pending' WHERE report_id=?",
                    (str(historical.parent.report_id),),
                )
    after = retained_snapshot(state)
    for table in ("reports_report_request", "work_revision", "work_report", "report_derivative"):
        assert after[table] == historical.before[table]


def test_failed_final_statement_rolls_back_tables_indexes_trigger_and_ledger(historical):
    broken = target(
        historical,
        suffix="broken",
        trailing_sql=(
            "\nINSERT INTO report_removal_member VALUES('missing-report','missing-admission');\n"
        ),
    )
    with pytest.raises(sqlite3.IntegrityError, match="FOREIGN KEY"):
        broken.initialize()
    assert retained_snapshot(broken) == historical.before
    assert schema_objects(broken) == historical.schema
    # The failed filename was never recorded; exact reviewed SQL can now apply.
    shutil.copy2(MIGRATIONS / MIGRATION, broken._database.migrations_dir / MIGRATION)
    assert broken.initialize().current_version == "p05_0038"
    assert not broken.initialize().applied
