"""Upgrade populated P05 accounting state without rewriting retained evidence.

Every database is temporary. Historical rows come from real repository commands,
and migration failures run through the production transaction runner.
"""

import hashlib
import shutil
import sqlite3
from datetime import timedelta

import pytest
from test_app_state import MIGRATIONS, make_state, mutation, read
from test_repeated_work import batch, claim, create_watch, finish, result, work
from test_usage import set_budget

from cpdi_contracts.service_accounts import CreateServiceAccount
from cpdi_contracts.usage import UsageRefusal
from cpdi_contracts.workflows import RefreshWorkRequest

MIGRATION = "p05_0028__interactive_screening_usage.sql"
USAGE_TABLES = ("usage_attempt", "usage_reservation", "usage_budget_revision", "usage_operation")


def rows(db, table):
    # Names originate in SQLite's own schema, never a request or source record.
    quoted = '"' + table.replace('"', '""') + '"'
    return sorted(tuple(row) for row in db.execute("SELECT * FROM " + quoted))  # noqa: S608


def retained_snapshot(state):
    with state._database.connection() as db:
        tables = [row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")]
        return {name: rows(db, name) for name in tables}


def schema_objects(state):
    with state._database.connection() as db:
        return [
            tuple(row)
            for row in db.execute(
                "SELECT type,name,tbl_name,sql FROM sqlite_master ORDER BY type,name"
            )
        ]


def accounting_schema(state):
    with state._database.connection() as db:
        result = {}
        for table in USAGE_TABLES:
            indexes = {}
            for row in db.execute(f"PRAGMA index_list({table})"):
                name = row[1]
                indexes[name] = {
                    "unique_origin_partial": tuple(row)[2:],
                    "columns": [
                        tuple(item) for item in db.execute(f'PRAGMA index_xinfo("{name}")')
                    ],
                }
            result[table] = {
                "columns": [tuple(row) for row in db.execute(f"PRAGMA table_info({table})")],
                "foreign_keys": [
                    tuple(row) for row in db.execute(f"PRAGMA foreign_key_list({table})")
                ],
                "indexes": indexes,
                "triggers": [
                    (row[0], " ".join(row[1].split()))
                    for row in db.execute(
                        "SELECT name,sql FROM sqlite_master WHERE type='trigger' "
                        "AND tbl_name=? ORDER BY name",
                        (table,),
                    )
                ],
            }
        return result


@pytest.fixture
def historical(tmp_path):
    legacy = tmp_path / "legacy-migrations"
    legacy.mkdir()
    for path in MIGRATIONS.glob("p05_*.sql"):
        if path.name.split("__", 1)[0] <= "p05_0027":
            shutil.copy2(path, legacy / path.name)
    state = make_state(tmp_path, migrations_dir=legacy)
    assert state.initialize().current_version == "p05_0027"
    state.bootstrap_tenant("tenant-a", "admin-a")
    state.bootstrap_tenant("tenant-b", "admin-b")

    cases = [work(state, f"migration-case-{number}") for number in range(3)]
    queued = batch(state, cases[:2])
    finish(state, claim(state, queued), result(state, cases[0]))
    claim(state, queued)  # Preserve a genuinely admitted, unfinished batch row.
    watch = create_watch(state, cases[2])
    context = mutation(key="migration-live-watch")
    with state.write(context) as session:
        assert session.repeated_work.claim_watch(watch.watch_id, context) is not None

    for workflow in ("batch_refresh", "watch_refresh"):
        for outcome in ("failed", "partial", "reused", "cancelled", "interrupted", "completed"):
            context = mutation(key=f"migration-{workflow}-{outcome}")
            binding = dict(
                workflow=workflow,
                logical_key=f"historical:{workflow}:{outcome}",
                resource_id=queued.batch_id if workflow == "batch_refresh" else watch.watch_id,
                case_id=cases[0].case_id,
                case_revision=cases[0].revision,
            )
            with state.write(context) as session:
                assert (
                    session.usage.admit(
                        context, **binding, until=state._clock.now_utc() + timedelta(minutes=5)
                    )
                    is None
                )
                session.usage.record(
                    context,
                    **binding,
                    outcome=outcome,
                    source_calls=None
                    if outcome in {"failed", "cancelled", "interrupted"}
                    else 0
                    if outcome == "reused"
                    else 1,
                    sources=["historical-source"],
                    error_code="HISTORICAL_SOURCE_UNAVAILABLE" if outcome == "failed" else None,
                )
                if outcome == "completed":
                    # A retained retry shares the logical unit and cannot bill again.
                    retried = session.usage.record(
                        context,
                        **binding,
                        outcome="completed",
                        source_calls=1,
                        sources=["historical-source"],
                    )
                    assert retried.units == 0 and retried.already_billed

    set_budget(
        state,
        "migration-workspace-budget-v1",
        scope="workspace",
        metric="billable_units",
        limit=50,
        reason="Isolated historical monthly allowance",
    )
    set_budget(
        state,
        "migration-workspace-budget-v2",
        scope="workspace",
        metric="billable_units",
        limit=100,
        expected_revision=1,
        reason="Isolated reviewed allowance increase",
    )
    context = mutation(key="migration-service-account")
    with state.write(context) as session:
        account = session.service_accounts.create(
            CreateServiceAccount(
                display_name="Isolated migration credential",
                scopes=["case:read", "case:write"],
                expires_in_days=30,
                reason="Historical metered integration credential",
            ),
            context,
        ).receipt.account.api_client_id
    set_budget(
        state,
        "migration-credential-quota",
        scope="service_account",
        credential_id=account,
        metric="run_attempts",
        limit=0,
        reason="Historical credential pause remains enforced",
    )
    context = mutation(principal=account, key="migration-refused-credential")
    with state.write(context) as session:
        refusal = session.usage.admit(
            context,
            workflow="watch_refresh",
            logical_key="historical:credential:refused",
            resource_id=watch.watch_id,
            case_id=cases[2].case_id,
            case_revision=cases[2].revision,
            until=state._clock.now_utc() + timedelta(minutes=5),
        )
        assert isinstance(refusal, UsageRefusal)

    with state.read(read()) as session:
        attempts = session.usage.attempts(read(), limit=100).items
        assert {value.outcome for value in attempts} == {
            "completed",
            "failed",
            "partial",
            "reused",
            "cancelled",
            "interrupted",
            "refused",
        }
        summary = session.usage.summary(read())
    snapshot = retained_snapshot(state)
    assert len(snapshot["usage_reservation"]) == 2
    assert (
        snapshot["repeat_usage"] and snapshot["usage_operation"] and snapshot["audit_audit_event"]
    )
    return state, tmp_path, legacy, snapshot, attempts, summary


def upgrade(historical):
    original, directory, legacy, _, _, _ = historical
    target = directory / "interactive-migrations"
    shutil.copytree(legacy, target)
    shutil.copy2(MIGRATIONS / MIGRATION, target / MIGRATION)
    # This regression owns the exact 0027 -> 0028 table rebuild, independently
    # of migrations subsequently added to the production migration directory.
    migrated = make_state(directory, migrations_dir=target)
    # Reopening the database must not restart the fixture's sequential UUIDs.
    # Production uses fresh UUIDs; retain this factory for post-migration writes.
    migrated._id_factory = original._id_factory
    result = migrated.initialize()
    assert result.prior_version == "p05_0027"
    assert result.current_version == "p05_0028"
    assert [item.migration_id for item in result.applied] == ["p05_0028"]
    return migrated


def test_upgrade_preserves_rows_payload_hashes_budget_chain_and_migration_ledger(historical):
    original, _, legacy, before, attempts, summary = historical
    structure = accounting_schema(original)
    migrated = upgrade(historical)
    after = retained_snapshot(migrated)
    for table, expected in before.items():
        if table != "schema_migration":
            assert after[table] == expected, table
    assert [row for row in after["schema_migration"] if row[0] != "p05_0028"] == before[
        "schema_migration"
    ]
    for path in legacy.glob("*.sql"):
        assert (
            hashlib.sha256(path.read_bytes()).digest()
            == hashlib.sha256((MIGRATIONS / path.name).read_bytes()).digest()
        )
    assert accounting_schema(migrated) == structure
    with migrated.read(read()) as session:
        assert session.usage.attempts(read(), limit=100).items == attempts
        assert session.usage.summary(read()).model_dump(
            exclude={"generated_at"}
        ) == summary.model_dump(exclude={"generated_at"})
        budgets = session.usage.budgets(read()).items
        workspace = next(value for value in budgets if value.scope == "workspace")
        history = session.usage.budget_history(workspace.budget_id, read()).items
        assert history[0].previous_sha256 == history[1].sha256
    assert migrated.initialize().applied == []
    assert migrated.integrity_check().status == "pass"


@pytest.mark.parametrize("workflow", ["batch_refresh", "watch_refresh", "interactive_screening"])
def test_upgraded_database_admits_and_reads_each_workflow_without_rebilling(historical, workflow):
    migrated = upgrade(historical)
    context = mutation(key="upgraded-" + workflow)
    case = historical[4][0]
    binding = dict(
        workflow=workflow,
        logical_key="after-upgrade:" + workflow,
        resource_id=case.resource_id,
        case_id=case.case_id,
        case_revision=case.case_revision,
    )
    with migrated.write(context) as session:
        assert (
            session.usage.admit(
                context, **binding, until=migrated._clock.now_utc() + timedelta(minutes=5)
            )
            is None
        )
    with migrated._database.connection() as db:
        assert (
            db.execute(
                "SELECT workflow FROM usage_reservation WHERE logical_key=?",
                (binding["logical_key"],),
            ).fetchone()[0]
            == workflow
        )
    with migrated.write(context) as session:
        first = session.usage.record(
            context,
            **binding,
            outcome="completed",
            source_calls=1,
            sources=["isolated-accepted-source"],
        )
        replay = session.usage.record(
            context,
            **binding,
            outcome="completed",
            source_calls=1,
            sources=["isolated-accepted-source"],
        )
    assert first.units == 1 and replay.units == 0 and replay.already_billed
    with migrated.read(read()) as session:
        matching = [
            item
            for item in session.usage.attempts(read(), limit=100).items
            if item.logical_key == binding["logical_key"]
        ]
        assert {item.workflow for item in matching} == {workflow} and len(matching) == 2
    with migrated._database.connection() as db:
        assert (
            db.execute(
                "SELECT 1 FROM usage_reservation WHERE logical_key=?", (binding["logical_key"],)
            ).fetchone()
            is None
        )


def insert_variant(db, table, row, **changes):
    names = [value[1] for value in db.execute(f"PRAGMA table_info({table})")]
    value = dict(zip(names, row, strict=True)) | changes
    placeholders = ",".join("?" for _ in names)
    db.execute(f"INSERT INTO {table} VALUES({placeholders})", [value[name] for name in names])


def assert_legacy_constraints(state):
    with state._database.connection() as db:
        billed = tuple(db.execute("SELECT * FROM usage_attempt WHERE units=1 LIMIT 1").fetchone())
        reservation = tuple(db.execute("SELECT * FROM usage_reservation LIMIT 1").fetchone())
        invalid = [
            {"workflow": "unregistered_workflow"},
            {"outcome": "unknown"},
            {"units": 2},
            {"units": 1, "outcome": "failed"},
            {"attempt_number": 0},
            {"logical_key": ""},
            {"logical_key": "x" * 301},
            {"period": "2026"},
            {"sha256": "short"},
            {"payload_json": "{"},
            {"payload_json": '"' + "x" * 32768 + '"'},
            {"initiator": "anonymous"},
            {"tenant_id": "missing-tenant"},
            {"principal_id": "missing-principal"},
        ]
        for changes in invalid:
            with pytest.raises(sqlite3.IntegrityError):
                insert_variant(
                    db,
                    "usage_attempt",
                    billed,
                    **(
                        {
                            "attempt_id": "invalid-attempt",
                            "logical_key": "invalid-unit",
                            "attempt_number": 99,
                        }
                        | changes
                    ),
                )
        for changes in (
            {"attempt_id": "second-billed", "attempt_number": 99},
            {"attempt_id": "duplicate-number", "units": 0},
        ):
            with pytest.raises(sqlite3.IntegrityError, match="UNIQUE"):
                insert_variant(db, "usage_attempt", billed, **changes)
        for changes in (
            {"workflow": "unregistered_workflow"},
            {"initiator": "anonymous"},
            {"principal_id": "missing-principal"},
            {"tenant_id": "missing-tenant"},
        ):
            with pytest.raises(sqlite3.IntegrityError):
                insert_variant(
                    db,
                    "usage_reservation",
                    reservation,
                    **({"logical_key": "invalid-reservation"} | changes),
                )
        with pytest.raises(sqlite3.IntegrityError, match="UNIQUE"):
            insert_variant(db, "usage_reservation", reservation)
        operation = tuple(db.execute("SELECT * FROM usage_operation LIMIT 1").fetchone())
        with pytest.raises(sqlite3.IntegrityError, match="FOREIGN KEY"):
            insert_variant(
                db, "usage_operation", operation, key_hash="unbound-operation", revision=99
            )
        for table in ("usage_attempt", "usage_budget_revision", "usage_operation"):
            with pytest.raises(sqlite3.IntegrityError, match="immutable"):
                db.execute(f"DELETE FROM {table}")  # noqa: S608 -- fixed local table tuple
            with pytest.raises(sqlite3.IntegrityError, match="immutable"):
                db.execute(f"UPDATE {table} SET tenant_id=tenant_id")  # noqa: S608
        assert db.execute("PRAGMA foreign_key_check").fetchall() == []


def test_upgrade_keeps_existing_database_checks_uniqueness_and_immutability(historical):
    assert_legacy_constraints(historical[0])
    assert_legacy_constraints(upgrade(historical))


def test_migration_failure_rolls_back_table_rebuild_and_preserves_retryability(historical):
    original, directory, legacy, before, _, _ = historical
    original_schema = schema_objects(original)
    path = legacy / MIGRATION
    path.write_text(
        (MIGRATIONS / MIGRATION).read_text()
        + "\nINSERT INTO isolated_missing_migration_target VALUES (1);\n"
    )
    with pytest.raises(sqlite3.OperationalError, match="isolated_missing_migration_target"):
        original.initialize()
    assert retained_snapshot(original) == before
    assert schema_objects(original) == original_schema
    assert_legacy_constraints(original)
    with original._database.connection() as db:
        row = tuple(db.execute("SELECT * FROM usage_reservation LIMIT 1").fetchone())
        with pytest.raises(sqlite3.IntegrityError, match="CHECK"):
            insert_variant(
                db,
                "usage_reservation",
                row,
                logical_key="premature-interactive",
                workflow="interactive_screening",
            )
    shutil.copy2(MIGRATIONS / MIGRATION, path)
    assert [item.migration_id for item in original.initialize().applied] == ["p05_0028"]
    assert original.integrity_check().status == "pass"
    reopened = make_state(directory, migrations_dir=legacy)
    assert reopened.initialize().applied == []


def test_populated_interactive_schema_upgrades_to_current_without_rewriting_receipts(historical):
    original = upgrade(historical)
    context = mutation(key="historical-interactive-cancelled")
    with original.read(read()) as session:
        case = session.workflows.get(historical[4][0].case_id, read())
    with original.write(context) as session:
        operation, token = session.screening_usage.begin(
            case, RefreshWorkRequest(expected_revision=case.revision), ["OFAC_SDN"], context
        )
    assert token is not None
    with original.write(context) as session:
        terminal = session.screening_usage.reconcile(
            context.idempotency_key, operation.request_sha256, context, cancel=True
        )
    before = retained_snapshot(original)
    structure = accounting_schema(original)
    with original.read(read()) as session:
        summary = session.usage.summary(read())

    migrated = make_state(historical[1])
    migrated._id_factory = original._id_factory
    result = migrated.initialize()
    assert result.prior_version == "p05_0028"
    assert result.current_version == "p05_0039"
    assert [item.migration_id for item in result.applied] == [
        "p05_0029",
        "p05_0030",
        "p05_0031",
        "p05_0032",
        "p05_0033",
        "p05_0034",
        "p05_0035",
        "p05_0036",
        "p05_0037",
        "p05_0038",
        "p05_0039",
    ]
    after = retained_snapshot(migrated)
    for table, expected in before.items():
        if table == "sqlite_sequence":
            assert [row for row in after[table] if row[0] != "repeat_change_revision"] == expected
            assert [row for row in after[table] if row[0] == "repeat_change_revision"] == [
                ("repeat_change_revision", 0)
            ]
            continue
        if table != "schema_migration":
            assert after[table] == expected, table
    assert [row for row in after["schema_migration"] if row[0] <= "p05_0028"] == before[
        "schema_migration"
    ]
    assert accounting_schema(migrated) == structure
    assert_legacy_constraints(migrated)
    with migrated.read(read()) as session:
        assert (
            session.screening_usage.operation(
                context.idempotency_key, operation.request_sha256, read()
            )
            == terminal
        )
        assert session.usage.summary(read()).model_dump(
            exclude={"generated_at"}
        ) == summary.model_dump(exclude={"generated_at"})
    assert migrated.initialize().applied == []
    assert migrated.integrity_check().status == "pass"


def test_new_execution_uses_retained_case_and_attempt_foreign_keys_and_terminal_binding(historical):
    state = upgrade(historical)
    context = mutation(key="migration-interactive-operation")
    with state.read(read()) as session:
        case = session.workflows.get(historical[4][0].case_id, read())
    body = RefreshWorkRequest(expected_revision=case.revision)
    with state.write(context) as session:
        operation, token = session.screening_usage.begin(case, body, ["OFAC_SDN"], context)
    assert operation.state == "running" and token is not None
    with state._database.connection() as db:
        original = tuple(db.execute("SELECT * FROM screening_execution").fetchone())
        invalid = [
            {"tenant_id": "missing-tenant"},
            {"tenant_id": "tenant-b", "principal_id": "admin-b"},
            {"principal_id": "missing-principal"},
            {"case_id": "missing-case"},
            {"expected_revision": 999},
            {"state": "failed", "attempt_id": "missing-attempt"},
        ]
        for changes in invalid:
            with pytest.raises(sqlite3.IntegrityError, match="FOREIGN KEY"):
                insert_variant(
                    db,
                    "screening_execution",
                    original,
                    **({"key_hash": "e" * 64} | changes),
                )
        for changes in (
            {"state": "unregistered"},
            {"expected_revision": 0},
            {"work_sha256": "short"},
            {"source_ids_json": "{"},
            {"state": "completed"},
            {"state": "failed"},
            {"result_revision": case.revision},
        ):
            with pytest.raises(sqlite3.IntegrityError, match="CHECK"):
                insert_variant(
                    db,
                    "screening_execution",
                    original,
                    **({"key_hash": "e" * 64} | changes),
                )
        with pytest.raises(sqlite3.IntegrityError, match="UNIQUE"):
            insert_variant(db, "screening_execution", original)
        with pytest.raises(sqlite3.IntegrityError, match="immutable"):
            db.execute("UPDATE screening_execution SET lease_token='replacement'")
        with pytest.raises(sqlite3.IntegrityError, match="immutable"):
            db.execute("DELETE FROM screening_execution")
    with state.write(context) as session:
        cancelled = session.screening_usage.reconcile(
            context.idempotency_key, operation.request_sha256, context, cancel=True
        )
    assert cancelled.state == "cancelled" and cancelled.usage.units == 0
    with state._database.connection() as db:
        assert db.execute("PRAGMA foreign_key_check").fetchall() == []
        linked = db.execute(
            "SELECT a.sha256 FROM screening_execution e JOIN usage_attempt a "
            "ON a.tenant_id=e.tenant_id AND a.attempt_id=e.attempt_id"
        ).fetchone()
        assert linked[0] == cancelled.usage.sha256
        with pytest.raises(sqlite3.IntegrityError, match="immutable"):
            db.execute("UPDATE screening_execution SET state='running',attempt_id=NULL")
    with state.read(read()) as session:
        assert (
            session.screening_usage.operation(
                context.idempotency_key, operation.request_sha256, read()
            )
            == cancelled
        )
