"""Readiness cannot silently apply a new application migration."""

import shutil

from test_app_state import MIGRATIONS, make_state


def test_health_reports_pending_migrations_without_applying_them(tmp_path):
    migrations = tmp_path / "migrations"
    shutil.copytree(MIGRATIONS, migrations)
    state = make_state(tmp_path, migrations_dir=migrations)
    state.initialize()
    extra = migrations / "p05_9999__isolated_health_test.sql"
    extra.write_text("CREATE TABLE isolated_health_test (id TEXT PRIMARY KEY);\n")
    result = state.integrity_check()
    assert result.status == "fail"
    assert "MIGRATION_PENDING" in result.safe_codes
    with state._database.connection() as db:
        assert (
            db.execute(
                "SELECT name FROM sqlite_master WHERE name='isolated_health_test'"
            ).fetchone()
            is None
        )
        assert (
            db.execute("SELECT * FROM schema_migration WHERE migration_id='p05_9999'").fetchone()
            is None
        )
    state.initialize()
    assert state.integrity_check().status == "pass"
