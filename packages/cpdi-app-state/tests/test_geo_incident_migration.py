"""Upgrade populated SECOP and directory receipts into the closed Geo incident scope."""

import shutil
import sqlite3

import pytest
from test_app_state import MIGRATIONS, make_state, read
from test_interactive_screening_migration import retained_snapshot, schema_objects
from test_source_schema_incidents import active, observation, proof, record, restore

from cpdi_contracts import canonical_json_hash
from cpdi_contracts.geo_integrity import GeoArtifactEvidence
from cpdi_contracts.opportunities import SOURCES
from cpdi_contracts.source_incidents import DirectorySchemaFailure, GeoIntegrityFailure

MIGRATION = "p05_0037__geo_integrity_incidents.sql"
TABLES = ("source_schema_incident", "source_schema_observation", "source_schema_resolution")


def relationships(state):
    with state._database.connection() as db:
        return {
            table: {
                "columns": [tuple(row) for row in db.execute(f"PRAGMA table_info({table})")],
                "foreign_keys": [
                    tuple(row) for row in db.execute(f"PRAGMA foreign_key_list({table})")
                ],
                "objects": [
                    tuple(row)
                    for row in db.execute(
                        "SELECT type,name,sql FROM sqlite_master WHERE tbl_name=? "
                        "AND type IN ('index','trigger') ORDER BY type,name",
                        (table,),
                    )
                ],
            }
            for table in TABLES
        }


@pytest.fixture
def historical(tmp_path):
    legacy = tmp_path / "legacy-migrations"
    legacy.mkdir()
    for path in MIGRATIONS.glob("p05_*.sql"):
        if path.name.split("__", 1)[0] <= "p05_0036":
            shutil.copy2(path, legacy / path.name)
    state = make_state(tmp_path, migrations_dir=legacy)
    assert state.initialize().current_version == "p05_0036"
    state.bootstrap_tenant("tenant-a", "admin-a")
    state.bootstrap_tenant("tenant-b", "admin-b")
    state.register_internal_service("source-monitor")
    first = record(state, observation("historical:before"))
    record(state, observation("historical:after"))
    resolved = restore(state, proof(state))
    recurrence = record(state, observation("historical:recurrence"))
    second_source = record(
        state,
        observation("historical:second-source").model_copy(
            update={"source_id": SOURCES["processes"]}
        ),
    )
    assert first.incident_id != recurrence.incident_id != second_source.incident_id
    record(
        state,
        DirectorySchemaFailure(
            expected_schema_sha256="a" * 64,
            observed_schema_sha256="b" * 64,
            response_sha256="c" * 64,
            observation_id="historical:directory",
            observed_at=state._clock.now_utc(),
        ),
    )
    # SQLite can retain a larger allocated high-water mark than MAX(sequence).
    # Preserve that metadata too, without deleting any immutable observation.
    with state._database.connection() as db:
        db.execute("UPDATE sqlite_sequence SET seq=70 WHERE name='source_schema_observation'")
    return state, legacy, retained_snapshot(state), relationships(state), active(state), resolved


def upgrade(historical):
    state, legacy, *_ = historical
    shutil.copy2(MIGRATIONS / MIGRATION, legacy / MIGRATION)
    result = state.initialize()
    assert [item.migration_id for item in result.applied] == ["p05_0037"]
    return state


def test_populated_upgrade_preserves_all_rows_relationships_and_historical_hashes(historical):
    state, _, before, schema, incidents, resolved = historical
    upgrade(historical)
    after = retained_snapshot(state)
    for table, rows in before.items():
        if table == "schema_migration":
            assert all(row in after[table] for row in rows)
        else:
            assert after[table] == rows, table
    assert relationships(state) == schema
    assert active(state) == incidents
    with state.read(read()) as session:
        assert session.source_operations.decisions("buyer_discovery", read()).items == [resolved]
    assert state.initialize().applied == []
    assert state.integrity_check().status == "pass"


def test_upgrade_accepts_only_closed_geo_variant_and_keeps_legacy_authority(historical):
    state = upgrade(historical)
    capability = "geo:bogota-census-2018"
    revision = "20261002T120000Z-0123456789ab"
    observation = GeoIntegrityFailure(
        capability_id=capability,
        source_id=f"{capability}:{revision}",
        expected_schema_sha256="a" * 64,
        revision_id=revision,
        manifest_sha256="b" * 64,
        observation_id="geo:migration",
        observed_at=state._clock.now_utc(),
        evidence=GeoArtifactEvidence(
            layer_id="bogota-census-2018",
            revision_id=revision,
            spec_sha256="a" * 64,
            manifest_sha256="b" * 64,
            artifact="features.parquet",
            expected_sha256="c" * 64,
            observed_sha256="d" * 64,
            bytes=100,
        ),
    )
    saved = record(state, observation)
    assert record(state, observation) == saved
    with state.read(read()) as session:
        assert session.source_incidents.active(capability)[0].incident == saved
        for bound in (capability, "company_directory", "buyer_discovery"):
            assert session.source_operations.serving_state(bound).state == "quarantined"
        assert session.source_operations.serving_state("geo:bogota-buildings").state == "active"
    with state._database.connection() as db:
        assert (
            db.execute(
                "SELECT sequence FROM source_schema_observation WHERE observation_id=?",
                (observation.observation_id,),
            ).fetchone()[0]
            == 71
        )
        assert db.execute("PRAGMA foreign_key_check").fetchall() == []


def constraints(state):
    with state._database.connection() as db:
        db.execute("BEGIN")
        incident = tuple(db.execute("SELECT * FROM source_schema_incident LIMIT 1").fetchone())
        observation_row = tuple(
            db.execute("SELECT * FROM source_schema_observation LIMIT 1").fetchone()
        )
        resolution = tuple(db.execute("SELECT * FROM source_schema_resolution LIMIT 1").fetchone())
        with pytest.raises(sqlite3.IntegrityError, match="CHECK"):
            db.execute(
                "INSERT INTO source_schema_incident VALUES (?,?,?,?,?)",
                ("invalid", incident[1], "arbitrary_capability", incident[3], incident[4]),
            )
        with pytest.raises(sqlite3.IntegrityError, match="UNIQUE"):
            db.execute(
                "INSERT INTO source_schema_observation VALUES (?,?,?,?,?)",
                (99, *observation_row[1:]),
            )
        with pytest.raises(sqlite3.IntegrityError, match="FOREIGN KEY"):
            db.execute(
                "INSERT INTO source_schema_observation VALUES (?,?,?,?,?)",
                (99, "unbound-observation", "missing-incident", *observation_row[3:]),
            )
        unbound = ("unbound-resolution", incident[1], incident[2], incident[3], incident[4])
        db.execute("INSERT INTO source_schema_incident VALUES (?,?,?,?,?)", unbound)
        with pytest.raises(sqlite3.IntegrityError, match="FOREIGN KEY"):
            db.execute(
                "INSERT INTO source_schema_resolution VALUES (?,?,?,?,?)",
                (unbound[0], resolution[1], 99, *resolution[3:]),
            )
        for table in TABLES:
            with pytest.raises(sqlite3.IntegrityError, match="immutable"):
                db.execute(f"DELETE FROM {table}")  # noqa: S608 -- fixed table tuple
            with pytest.raises(sqlite3.IntegrityError, match="immutable"):
                db.execute(f"UPDATE {table} SET sha256=sha256")  # noqa: S608
        db.rollback()


def test_upgrade_preserves_checks_uniqueness_foreign_keys_and_immutable_triggers(historical):
    constraints(historical[0])
    constraints(upgrade(historical))


def test_failed_rebuild_rolls_back_every_original_row_schema_and_sequence(historical):
    state, legacy, before, _, incidents, _ = historical
    old_schema = schema_objects(state)
    old_hash = canonical_json_hash(before)
    path = legacy / MIGRATION
    path.write_text(
        (MIGRATIONS / MIGRATION).read_text()
        + "\nINSERT INTO isolated_geo_migration_failure VALUES (1);\n"
    )
    with pytest.raises(sqlite3.OperationalError, match="isolated_geo_migration_failure"):
        state.initialize()
    assert canonical_json_hash(retained_snapshot(state)) == old_hash
    assert schema_objects(state) == old_schema
    assert active(state) == incidents
    constraints(state)
    upgrade(historical)
    assert state.integrity_check().status == "pass"
