"""Real SQLite/WAL recovery fault injection. No cluster or source requests."""

from __future__ import annotations

import copy
import hashlib
import json
import sqlite3
import sys
import tracemalloc
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace

import pytest
from ops.kubernetes.snapshot_release import paired_state as helper, recovery
from ops.kubernetes.snapshot_release.common import file_hash


@pytest.mark.parametrize("with_rows", [False, True])
def test_streamed_content_preserves_legacy_fingerprint(tmp_path, with_rows):
    path = tmp_path / "fingerprint.sqlite"
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("CREATE TABLE evidence(id INTEGER PRIMARY KEY, text TEXT, bytes BLOB)")
        if with_rows:
            db.executemany(
                "INSERT INTO evidence VALUES(?,?,?)",
                [(1, "Bogotá\n'quoted'", bytes(range(256))), (2, "", b""), (3, None, None)],
            )
        expected = hashlib.sha256("\n".join(db.iterdump()).encode()).hexdigest()
    assert helper.content(path, migrations=False) == {"content_sha256": expected}


def test_content_memory_does_not_scale_with_complete_dump(tmp_path):
    path = tmp_path / "large.sqlite"
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("CREATE TABLE evidence(id INTEGER PRIMARY KEY, payload BLOB)")
        db.executemany(
            "INSERT INTO evidence VALUES(?,?)",
            ((index, b"x" * (64 * 1024)) for index in range(512)),
        )
    assert path.stat().st_size > 32 * 1024 * 1024
    tracemalloc.start()
    try:
        result = helper.content(path, migrations=False)
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    # The legacy join creates a >64 MiB SQL dump and another encoded copy.
    # Streaming holds a SQL statement at a time, not all 512 retained rows.
    assert peak < 8 * 1024 * 1024
    assert len(result["content_sha256"]) == 64


@pytest.fixture
def pair(tmp_path, monkeypatch):
    root = tmp_path / "state"
    root.mkdir()
    states = {name: root / (name + ".sqlite") for name in ("app", "catalog")}
    expected = {"app": {"p05_0001": "a" * 64}, "catalog": {"p04_0001": "b" * 64}}
    connections = []
    for name, path in states.items():
        db = sqlite3.connect(path)
        db.execute("PRAGMA journal_mode=WAL")
        db.execute("PRAGMA wal_autocheckpoint=0")
        db.executescript(
            "CREATE TABLE schema_migration(migration_id TEXT, sha256 TEXT);"
            "CREATE TABLE retained(id INTEGER PRIMARY KEY, value TEXT);"
        )
        db.executemany("INSERT INTO schema_migration VALUES (?, ?)", expected[name].items())
        db.execute("INSERT INTO retained VALUES(1, 'committed in WAL')")
        db.commit()
        assert Path(str(path) + "-wal").stat().st_size > 0
        connections.append(db)
    lake = root / "ducklake_catalog.sqlite"
    with closing(sqlite3.connect(lake)) as db, db:
        db.execute("CREATE TABLE ducklake_snapshot(id INTEGER)")
        db.execute("INSERT INTO ducklake_snapshot VALUES(1)")
    runtime = tmp_path / "image"
    native = runtime / ".venv/lib/python3.12/site-packages/_duckdb.cpython-312-x86_64-linux-gnu.so"
    native.parent.mkdir(parents=True)
    native.write_bytes(b"isolated native runtime bytes")
    extensions = runtime / ".duckdb/extensions/v1.5.5/linux_amd64"
    extensions.mkdir(parents=True)
    # Physical inventory observed in the accepted API/Dagster image receipts;
    # sqlite is the INSTALL alias, not the filename.
    for name in ("ducklake", "sqlite_scanner", "spatial"):
        (extensions / (name + ".duckdb_extension")).write_bytes(name.encode())
    activation = tmp_path / "activation.json"
    activation.write_text("{}")
    backups = tmp_path / "backups"
    monkeypatch.setattr(helper, "STATES", states)
    monkeypatch.setattr(helper, "LAKE", lake)
    monkeypatch.setattr(helper, "BACKUPS", backups)
    monkeypatch.setattr(helper, "RUNTIME", runtime)
    binding = {
        "release": "sha-" + "a" * 40,
        "directory": str(backups / ("sha-" + "a" * 40) / "pair.20261002T120000Z.initial"),
        "migrations": expected,
        "activation_path": str(activation),
    }
    yield SimpleNamespace(
        states=states,
        binding=binding,
        connections=connections,
        lake=lake,
        activation=activation,
        runtime=runtime,
        native=native,
    )
    for connection in connections:
        connection.close()


def take(pair):
    result = helper.backup(pair.binding)
    for db in pair.connections:
        db.close()
    return result


def damaged(pair):
    for path in pair.states.values():
        with closing(sqlite3.connect(path)) as db, db:
            db.execute("UPDATE retained SET value='new failed state'")
    return {name: helper.content(path) for name, path in pair.states.items()}


def restoring(pair, backup):
    return {
        "release": pair.binding["release"],
        "backup": backup,
        "aside": str(Path(pair.binding["directory"]).parent / "failed-pair-20261002T130000Z"),
        "resume": False,
    }


def test_pair_online_backup_includes_committed_wal_and_seals_both_copies(pair):
    result = helper.backup(pair.binding)
    assert set(result["stores"]) == {"app", "catalog"}
    assert result["live_unchanged_during_backup"] is True
    for name, record in result["stores"].items():
        path = Path(record["backup_path"])
        assert record["migration_sha256"] == pair.binding["migrations"][name]
        assert path.stat().st_mode & 0o777 == 0o440
        with closing(sqlite3.connect(path)) as db, db:
            assert db.execute("SELECT value FROM retained").fetchone() == ("committed in WAL",)
            assert db.execute("PRAGMA journal_mode").fetchone() == ("delete",)
        # Source journal policy is never switched by backup.
        assert pair.connections[0 if name == "app" else 1].execute(
            "PRAGMA journal_mode"
        ).fetchone() == ("wal",)
    assert json.loads((Path(pair.binding["directory"]) / "backup-set.json").read_text()) == result
    with pytest.raises(FileExistsError):
        helper.backup(pair.binding)


@pytest.mark.parametrize("fault", ["checksum", "corruption", "missing", "symlink_parent"])
def test_backup_rejects_partial_or_wrong_store_without_accepted_pair(pair, tmp_path, fault):
    if fault == "checksum":
        pair.binding["migrations"]["catalog"]["p04_0001"] = "f" * 64
    elif fault == "corruption":
        pair.connections[1].close()
        pair.states["catalog"].write_bytes(b"invalid")
    elif fault == "missing":
        pair.connections[1].close()
        pair.states["catalog"].unlink()
    else:
        alias = tmp_path / "alias"
        alias.symlink_to(pair.states["catalog"].parent, target_is_directory=True)
        helper.STATES["catalog"] = alias / "catalog.sqlite"
    with pytest.raises((RuntimeError, sqlite3.DatabaseError)):
        helper.backup(pair.binding)
    assert not (Path(pair.binding["directory"]) / "backup-set.json").exists()


def test_backup_detects_writer_during_common_backup_interval(pair, monkeypatch):
    original = helper.live
    calls = 0

    def injected():
        nonlocal calls
        calls += 1
        if calls == 2:
            pair.connections[0].execute("UPDATE retained SET value='late write'")
            pair.connections[0].commit()
        return original()

    monkeypatch.setattr(helper, "live", injected)
    with pytest.raises(RuntimeError, match="LIVE_CHANGED"):
        helper.backup(pair.binding)
    assert not (Path(pair.binding["directory"]) / "backup-set.json").exists()


def test_observed_image_extension_inventory_uses_sqlite_scanner(pair):
    inventory = helper.runtime()
    assert ".duckdb/extensions/v1.5.5/linux_amd64/sqlite_scanner.duckdb_extension" in inventory
    assert len(inventory) == 4
    path = pair.runtime / ".duckdb/extensions/v1.5.5/linux_amd64/sqlite_scanner.duckdb_extension"
    path.rename(path.with_name("sqlite.duckdb_extension"))
    with pytest.raises(RuntimeError, match="DUCKDB_EXTENSION:sqlite_scanner"):
        helper.runtime()


def test_foreign_key_violation_refuses_backup_even_when_integrity_check_passes(pair):
    connection = pair.connections[1]
    connection.executescript(
        "CREATE TABLE parent(id INTEGER PRIMARY KEY);"
        "CREATE TABLE child(parent_id INTEGER REFERENCES parent(id));"
        "INSERT INTO child VALUES(999);"
    )
    assert connection.execute("PRAGMA integrity_check").fetchall() == [("ok",)]
    with pytest.raises(RuntimeError, match="FOREIGN_KEY_INTEGRITY"):
        helper.backup(pair.binding)
    assert not (Path(pair.binding["directory"]) / "backup-set.json").exists()


def register_generations(pair, monkeypatch):
    root = pair.states["catalog"].parent / "company-directory/generations"
    root.mkdir(parents=True)
    monkeypatch.setattr(helper, "GENERATIONS", root)
    db = pair.connections[1]
    db.executescript(
        "CREATE TABLE source_generation(generation_id TEXT PRIMARY KEY,projection TEXT,sha256 TEXT,"
        "artifact_sha256 TEXT,artifact_bytes INTEGER,staged_at TEXT,payload_json TEXT);"
        "CREATE TABLE source_generation_head("
        "current_generation_id TEXT REFERENCES source_generation,"
        "previous_generation_id TEXT REFERENCES source_generation);"
        "CREATE TABLE source_generation_promotion(generation_id TEXT REFERENCES source_generation);"
        "CREATE TABLE source_generation_stage(generation_id TEXT REFERENCES source_generation);"
    )
    paths, ids = [], []
    # Current, previous and an unaccepted retained candidate all belong to closure.
    for index in range(3):
        scratch = root / f"candidate-{index}.sqlite"
        with closing(sqlite3.connect(scratch)) as candidate, candidate:
            candidate.execute("CREATE TABLE candidate(name TEXT)")
            candidate.execute("INSERT INTO candidate VALUES(?)", (f"fixture-{index}",))
        digest = file_hash(scratch)
        path = root / (digest + ".sqlite")
        scratch.rename(path)
        body = {
            "schema_version": "source-generation/1",
            "contract": {"projection": "supersoc-company-directory/1"},
            "artifact_sha256": digest,
            "artifact_bytes": path.stat().st_size,
            "source_revision": str(index),
        }
        generation_id = "generation-" + helper.canonical_hash(body)
        body.update(generation_id=generation_id, staged_at="2026-10-02T00:00:00Z", staged_by="test")
        payload = {**body, "sha256": helper.canonical_hash(body)}
        db.execute(
            "INSERT INTO source_generation VALUES(?,?,?,?,?,?,?)",
            (
                generation_id,
                body["contract"]["projection"],
                payload["sha256"],
                digest,
                path.stat().st_size,
                body["staged_at"],
                json.dumps(payload),
            ),
        )
        paths.append(path)
        ids.append(generation_id)
    db.execute("INSERT INTO source_generation_head VALUES(?,?)", ids[:2])
    db.execute("INSERT INTO source_generation_promotion VALUES(?)", (ids[1],))
    db.execute("INSERT INTO source_generation_stage VALUES(?)", (ids[2],))
    db.commit()
    return paths


def test_pair_binds_current_previous_and_candidate_file_closure_through_restore(pair, monkeypatch):
    paths = register_generations(pair, monkeypatch)
    backup = take(pair)
    assert len(backup["generation_files"]) == 3
    assert {v["artifact_sha256"] for v in backup["generation_files"].values()} == {
        path.stem for path in paths
    }
    damaged(pair)
    result = helper.restore(restoring(pair, backup))
    assert result["generation_files"] == backup["generation_files"]
    assert all(path.exists() for path in paths)


@pytest.mark.parametrize("fault", ["missing", "modified", "symlink", "sidecar"])
def test_missing_or_changed_generation_refuses_restore_before_either_db_moves(
    pair, monkeypatch, fault
):
    paths = register_generations(pair, monkeypatch)
    backup = take(pair)
    failed = damaged(pair)
    path = paths[1]  # Previous generation is required as well as the accepted one.
    if fault == "missing":
        path.unlink()
    elif fault == "modified":
        path.write_bytes(b"x" * path.stat().st_size)
    elif fault == "symlink":
        other = path.with_suffix(".elsewhere")
        path.rename(other)
        path.symlink_to(other)
    else:
        Path(str(path) + "-wal").write_bytes(b"unexpected mutable WAL")
    with pytest.raises(RuntimeError):
        helper.restore(restoring(pair, backup))
    assert helper.live() == failed
    assert not Path(restoring(pair, backup)["aside"]).exists()


def test_generation_payload_row_binding_is_checked_before_backup(pair, monkeypatch):
    register_generations(pair, monkeypatch)
    pair.connections[1].execute("UPDATE source_generation SET artifact_sha256=?", ("f" * 64,))
    pair.connections[1].commit()
    with pytest.raises(RuntimeError, match="GENERATION_ROW_BINDING"):
        helper.backup(pair.binding)


def test_partial_or_unknown_generation_schema_requires_separate_review(pair):
    pair.connections[1].execute("CREATE TABLE source_generation_future(id TEXT)")
    pair.connections[1].commit()
    with pytest.raises(RuntimeError, match="GENERATION_SCHEMA_UNREVIEWED"):
        helper.backup(pair.binding)


def test_pair_accepts_complete_p04_0003_schema_with_stage_receipts(pair):
    migration = Path(__file__).resolve().parents[2] / (
        "migrations/catalog/p04_0003__source_generations.sql"
    )
    db = pair.connections[1]
    db.executescript(migration.read_text())
    checksum = file_hash(migration)
    db.execute("INSERT INTO schema_migration VALUES(?,?)", ("p04_0003", checksum))
    db.commit()
    pair.binding["migrations"]["catalog"]["p04_0003"] = checksum
    backup = take(pair)
    assert backup["generation_files"] == {}
    assert backup["stores"]["catalog"]["migration_sha256"]["p04_0003"] == checksum


def test_missing_stage_receipt_schema_refuses_backup(pair, monkeypatch):
    register_generations(pair, monkeypatch)
    pair.connections[1].execute("DROP TABLE source_generation_stage")
    pair.connections[1].commit()
    with pytest.raises(RuntimeError, match="GENERATION_SCHEMA_UNREVIEWED"):
        helper.backup(pair.binding)


def test_restore_both_stores_retains_failed_content(pair):
    backup = take(pair)
    failed = damaged(pair)
    binding = restoring(pair, backup)
    result = helper.restore(binding)
    assert result["status"] == "restored"
    for name, path in pair.states.items():
        assert helper.content(path)["content_sha256"] == backup["stores"][name]["content_sha256"]
        assert helper.content(Path(binding["aside"]) / path.name) == failed[name]
    assert (Path(binding["aside"]) / "restored.json").is_file()


@pytest.mark.parametrize(
    "index,after", [(i, after) for i in range(1, 5) for after in (False, True)]
)
def test_every_main_move_or_install_crash_resumes_same_pair(pair, monkeypatch, index, after):
    backup = take(pair)
    damaged(pair)
    binding = restoring(pair, backup)
    original, count = helper.os.replace, 0

    def interrupted(source, target):
        nonlocal count
        count += 1
        if count == index and not after:
            raise OSError("injected process interruption")
        original(source, target)
        if count == index and after:
            raise OSError("injected process interruption")

    monkeypatch.setattr(helper.os, "replace", interrupted)
    with pytest.raises(OSError, match="interruption"):
        helper.restore(binding)
    assert not (Path(binding["aside"]) / "restored.json").exists()
    monkeypatch.setattr(helper.os, "replace", original)
    with pytest.raises(RuntimeError, match="EXPLICIT_RESUME"):
        helper.restore(binding)
    result = helper.restore({**binding, "resume": True})
    assert result["status"] == "restored"
    assert helper.restore({**binding, "resume": True}) == result


@pytest.mark.parametrize("fault", ["catalog_backup", "lake", "runtime", "catalog_migrations"])
def test_restore_refuses_invalid_pair_before_moving_either_live_store(pair, fault):
    backup = take(pair)
    failed = damaged(pair)
    if fault == "catalog_backup":
        path = Path(backup["stores"]["catalog"]["backup_path"])
        path.chmod(0o640)
        path.write_bytes(b"corrupt retained backup")
    elif fault == "lake":
        with closing(sqlite3.connect(pair.lake)) as db, db:
            db.execute("INSERT INTO ducklake_snapshot VALUES(2)")
    elif fault == "runtime":
        pair.native.write_bytes(b"different engine")
    else:
        backup["stores"]["catalog"]["migration_sha256"] = {"p04_9999": "a" * 64}
    binding = restoring(pair, backup)
    with pytest.raises(RuntimeError):
        helper.restore(binding)
    assert helper.live() == failed
    assert not Path(binding["aside"]).exists()


def test_promotion_checks_both_stores_and_engine_before_new_code(pair, tmp_path):
    backup = take(pair)
    marker = tmp_path / "new-code-ran"
    binding = {
        **backup,
        "inputs": {},
        "activation_path": str(pair.activation),
        "expected_migrations": pair.binding["migrations"],
    }
    command = [sys.executable, "-c", f"from pathlib import Path; Path({str(marker)!r}).touch()"]
    with closing(sqlite3.connect(pair.states["catalog"])) as db, db:
        db.execute("UPDATE retained SET value='unreviewed change'")
    with pytest.raises(RuntimeError, match="PRE_PROMOTION_CHANGED"):
        helper.promote(binding, command)
    assert not marker.exists()


def test_promotion_records_additive_catalog_migration_and_checks_both_live_stores(pair):
    backup = take(pair)
    migrations = copy.deepcopy(pair.binding["migrations"])
    migrations["catalog"]["p04_0002"] = "f" * 64
    binding = {
        **backup,
        "inputs": {},
        "activation_path": str(pair.activation),
        "expected_migrations": migrations,
    }
    code = (
        "import sqlite3,sys; c=sqlite3.connect(sys.argv[1]); "
        "c.execute('INSERT INTO schema_migration VALUES (?, ?)', ('p04_0002', 'f'*64)); "
        "c.execute(\"UPDATE retained SET value='new catalog'\"); c.commit(); c.close()"
    )
    result = helper.promote(binding, [sys.executable, "-c", code, str(pair.states["catalog"])])
    assert result["stores"]["catalog"]["migration_sha256"] == migrations["catalog"]
    assert result == helper.fingerprint(binding)
    assert result["lake"] == backup["lake"]


def test_new_engine_mismatch_refuses_before_promotion_command(pair, tmp_path):
    backup = take(pair)
    marker = tmp_path / "new-code"
    pair.native.write_bytes(b"different newly built runtime")
    with pytest.raises(RuntimeError, match="DUCKLAKE_RUNTIME_CHANGED"):
        helper.promote(backup, [sys.executable, "-c", f"open({str(marker)!r}, 'w').close()"])
    assert not marker.exists()


def test_restore_retains_wal_shm_and_journal_files_byte_for_byte(pair):
    backup = take(pair)
    damaged(pair)
    originals = {}
    for path in pair.states.values():
        for suffix in ("-wal", "-shm", "-journal"):
            sidecar = Path(str(path) + suffix)
            sidecar.write_bytes((path.name + suffix).encode())
            originals[sidecar.name] = file_hash(sidecar)
    binding = restoring(pair, backup)
    helper.restore(binding)
    for name, digest in originals.items():
        assert file_hash(Path(binding["aside"]) / name) == digest
        assert not (pair.states["app"].parent / name).exists()


@pytest.mark.parametrize("fault", ["live_write", "retained_changed", "different_pair"])
def test_partial_restore_refuses_unrelated_changes_on_resume(pair, monkeypatch, fault):
    backup = take(pair)
    damaged(pair)
    binding = restoring(pair, backup)
    replace = helper.os.replace

    def fail_second_store(source, target):
        if Path(source) == pair.states["catalog"]:
            raise OSError("interrupted after first install")
        return replace(source, target)

    monkeypatch.setattr(helper.os, "replace", fail_second_store)
    with pytest.raises(OSError):
        helper.restore(binding)
    monkeypatch.setattr(helper.os, "replace", replace)
    if fault == "live_write":
        with closing(sqlite3.connect(pair.states["app"])) as db, db:
            db.execute("UPDATE retained SET value='unexpected resumed traffic'")
    elif fault == "retained_changed":
        (Path(binding["aside"]) / "app.sqlite").write_bytes(b"tampered")
    else:
        binding["backup"] = copy.deepcopy(backup)
        binding["backup"]["prior_activation_sha256"] = "c" * 64
    with pytest.raises(RuntimeError):
        helper.restore({**binding, "resume": True})
    assert not (Path(binding["aside"]) / "restored.json").exists()


def test_resume_can_start_if_original_helper_never_ran(pair):
    backup = take(pair)
    damaged(pair)
    result = helper.restore({**restoring(pair, backup), "resume": True})
    assert result["status"] == "restored"


def test_pretraffic_probes_both_schemas_and_lake_but_posttraffic_allows_new_lake_writes(pair):
    backup = take(pair)
    binding = {**backup, "migrations": pair.binding["migrations"]}
    assert helper.probe(binding)["lake_unchanged_required"] is True
    with closing(sqlite3.connect(pair.lake)) as db, db:
        db.execute("INSERT INTO ducklake_snapshot VALUES(2)")
    with pytest.raises(RuntimeError, match="DUCKLAKE_CHANGED"):
        helper.probe(binding)
    assert helper.probe({**binding, "require_unchanged_lake": False})["lake"] is None
    with closing(sqlite3.connect(pair.states["catalog"])) as db, db:
        db.execute("UPDATE schema_migration SET sha256=?", ("a" * 64,))
    with pytest.raises(RuntimeError, match="RUNTIME_MIGRATIONS"):
        helper.probe({**binding, "require_unchanged_lake": False})


def source():
    return {
        "files": {
            "migrations/app/p05_0001__initial.sql": "a" * 64,
            "migrations/catalog/p04_0001__initial.sql": "b" * 64,
            "migrations/ducklake/p06_0001__initial.sql": "c" * 64,
            "packages/cpdi-lakehouse/src/cpdi_lakehouse/runtime.py": "d" * 64,
            "uv.lock": "e" * 64,
        }
    }


def test_paired_scope_allows_additive_catalog_but_not_ducklake_or_old_migration_changes():
    prior, new = source(), source()
    new["files"]["migrations/catalog/p04_0002__generations.sql"] = "f" * 64
    recovery.paired_compatibility(new, prior)
    for path in prior["files"]:
        changed = copy.deepcopy(new)
        changed["files"][path] = "0" * 64
        with pytest.raises(ValueError):
            recovery.paired_compatibility(changed, prior)
    new["files"]["migrations/ducklake/p06_0002__next.sql"] = "f" * 64
    with pytest.raises(ValueError, match="DUCKLAKE_MIGRATIONS_CHANGED"):
        recovery.paired_compatibility(new, prior)


def test_incomplete_restore_blocks_start_and_reopen_even_in_another_plan(tmp_path):
    base = tmp_path / "plan"
    base.mkdir()
    intent = base / "paired-restore-intent.json"
    stores = {
        "app": {"content_sha256": "a", "migration_sha256": {}},
        "catalog": {"content_sha256": "b", "migration_sha256": {}},
    }
    hashes = {
        key: "c" * 64
        for key in ("backup_receipt_sha256", "rollout_plan_sha256", "maintenance_receipt_sha256")
    }
    intent.write_text(
        json.dumps({"backup": {"stores": stores, "lake": {}, "generation_files": {}}, **hashes})
    )
    with pytest.raises(ValueError, match="REQUIRES_ROLLBACK"):
        recovery.assert_restore_complete(tmp_path, base)
    with pytest.raises(ValueError, match="INPUT_FILE_UNSAFE"):
        recovery.assert_restore_complete(tmp_path, base, rollback=True)
    with pytest.raises(ValueError, match="REQUIRES_ROLLBACK"):
        recovery.assert_restore_complete(tmp_path, tmp_path / "plan-retry1", rollback=True)
    receipt = {
        "status": "restored",
        "recovery_mode": "app-catalog",
        "paired_restore_intent_sha256": file_hash(intent),
        "restored_pair": {
            "status": "restored",
            "stores": stores,
            "lake": {},
            "generation_files": {},
        },
        **hashes,
    }
    (base / "rollback-restored.json").write_text(json.dumps(receipt))
    recovery.assert_restore_complete(tmp_path, base, rollback=True)
    intent.write_text('{"changed":true}')
    with pytest.raises(ValueError, match="INCOMPLETE"):
        recovery.assert_restore_complete(tmp_path, base, rollback=True)


@pytest.fixture
def paired_receipt():
    release = SimpleNamespace(
        recovery_mode="app-catalog", release="sha-" + "a" * 40, prior_source=source()
    )
    data = {
        "recovery_mode": "app-catalog",
        "stores": {
            name: {
                "migration_sha256": recovery.migration_map(source(), name),
                "backup_sha256": "b" * 64,
                "content_sha256": "c" * 64,
                "backup_bytes": 8192,
                "backup_path": f"/srv/cpdi/work/release-backups/{release.release}"
                f"/pair.20261002T120000Z.initial/{name}.sqlite",
            }
            for name in ("app", "catalog")
        },
        "lake": {"content_sha256": "d" * 64},
        "lake_runtime_sha256": {str(index): "e" * 64 for index in range(4)},
        "generation_files": {},
    }
    return release, data


@pytest.mark.parametrize("fault", ["mode", "partial", "mixed", "checksum", "path", "size", "lake"])
def test_pair_receipt_cannot_mix_attempts_omit_store_or_downgrade_mode(paired_receipt, fault):
    release, data = paired_receipt
    recovery.validate_pair(release, data)
    if fault == "mode":
        data["recovery_mode"] = "app-only"
    elif fault == "partial":
        del data["stores"]["catalog"]
    elif fault == "mixed":
        data["stores"]["catalog"]["backup_path"] = data["stores"]["catalog"]["backup_path"].replace(
            ".initial/", ".retry1/"
        )
    elif fault == "checksum":
        data["stores"]["catalog"]["migration_sha256"]["p04_0001"] = "f" * 64
    elif fault == "path":
        data["stores"]["catalog"]["backup_path"] = "/elsewhere/catalog.sqlite"
    elif fault == "size":
        data["stores"]["catalog"]["backup_bytes"] = 0
    else:
        data["lake"]["content_sha256"] = "invalid"
    with pytest.raises(ValueError):
        recovery.validate_pair(release, data)


def test_explicit_recovery_mode_must_match_saved_plan_and_fixed_store_paths(tmp_path):
    plan = {"recovery_mode": "app-catalog", "configmap_before": {"data": recovery.STATE_CONFIG}}
    (tmp_path / "rollout-plan.json").write_text(json.dumps(plan))
    release = SimpleNamespace(recovery_mode="app-catalog")
    recovery.check_plan(release, tmp_path)
    with pytest.raises(ValueError, match="MODE_MISMATCH"):
        recovery.check_plan(SimpleNamespace(), tmp_path)
    plan["configmap_before"]["data"] = {**recovery.STATE_CONFIG, "CATALOG_DB_PATH": "/other.sqlite"}
    (tmp_path / "rollout-plan.json").write_text(json.dumps(plan))
    with pytest.raises(ValueError, match="CONFIG_PATHS"):
        recovery.check_plan(release, tmp_path)


def test_host_restore_intent_binds_receipt_stamp_and_plan_before_any_job(tmp_path):
    base = tmp_path / "plan"
    base.mkdir()
    release = SimpleNamespace(dir=tmp_path)
    binding = {"resume": False, "aside": "/exact-stamp", "backup_receipt_sha256": "a" * 64}
    recovery.begin_restore(release, base, binding)
    with pytest.raises(ValueError, match="INTENT_CHANGED"):
        recovery.begin_restore(release, base, binding)
    recovery.begin_restore(release, base, {**binding, "resume": True})
    for key in ("aside", "backup_receipt_sha256"):
        with pytest.raises(ValueError, match="INTENT_CHANGED"):
            recovery.begin_restore(release, base, {**binding, "resume": True, key: "other"})
    other = tmp_path / "plan-retry1"
    other.mkdir()
    with pytest.raises(ValueError, match="ANOTHER_PLAN"):
        recovery.begin_restore(release, other, binding)
