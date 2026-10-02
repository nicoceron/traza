"""Offline cutover guards and real SQLite recovery; never contacts a cluster."""

from __future__ import annotations

import hashlib
import json
import sqlite3
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
from ops.kubernetes.snapshot_release import backup_app_state, rollout
from ops.kubernetes.snapshot_release.common import file_hash


def run_script(script, state, *args):
    script = script.replace("/srv/cpdi/state/app.sqlite", str(state))
    script = script.replace(
        "/srv/cpdi/state/.api-runtime.lock", str(state.parent / ".runtime.lock")
    )
    return subprocess.run(
        [sys.executable, "-c", script, *map(str, args)], capture_output=True, text=True, check=False
    )


def dump(path):
    with sqlite3.connect(path) as connection:
        return hashlib.sha256("\n".join(connection.iterdump()).encode()).hexdigest()


@pytest.fixture
def state(tmp_path):
    path = tmp_path / "app.sqlite"
    with sqlite3.connect(path) as connection:
        connection.executescript(
            "CREATE TABLE schema_migration (migration_id TEXT);"
            "INSERT INTO schema_migration VALUES ('p05_0001');"
            "CREATE TABLE private_work (id TEXT, version INTEGER);"
            "INSERT INTO private_work VALUES ('isolated-test', 1);"
        )
    activation = tmp_path / "prior-activation.json"
    activation.write_text('{"isolated_test":true}')
    result = run_script(
        backup_app_state.SCRIPT, path, tmp_path / "backups", "old.sqlite", activation
    )
    assert result.returncode == 0, result.stderr
    backup = json.loads(result.stdout.split(":", 1)[1])
    assert backup["integrity"] == "ok" and backup["live_unchanged_during_backup"]
    assert backup["content_sha256"] == dump(path)
    assert backup["prior_activation_sha256"] == file_hash(activation)
    return path, backup


def binding(state, tmp_path):
    _, backup = state
    helper = tmp_path / "helper.py"
    helper.write_text("# isolated helper input")
    activation = tmp_path / "next-activation.json"
    activation.write_text("{}")
    return {
        **{
            key: backup[key]
            for key in ("backup_path", "backup_sha256", "content_sha256", "migrations")
        },
        "inputs": {str(helper): file_hash(helper)},
        "activation_path": str(activation),
    }


@pytest.mark.parametrize("fault", ["live_write", "backup_tamper", "helper_tamper"])
def test_promotion_guard_refuses_changed_state_before_running_new_code(state, tmp_path, fault):
    path, backup = state
    bound = binding(state, tmp_path)
    marker = tmp_path / "new-runtime-started"
    if fault == "live_write":
        with sqlite3.connect(path) as connection:
            connection.execute("UPDATE private_work SET version=2")
    elif fault == "backup_tamper":
        Path(backup["backup_path"]).chmod(0o640)
        Path(backup["backup_path"]).write_bytes(b"changed")
    else:
        Path(next(iter(bound["inputs"]))).write_text("changed")
    command = [sys.executable, "-c", f"from pathlib import Path; Path({str(marker)!r}).touch()"]
    result = run_script(rollout.PROMOTION_GUARD, path, json.dumps(bound), json.dumps(command))
    assert result.returncode != 0
    assert not marker.exists()


def test_promotion_guard_records_new_state_after_allowed_migration(state, tmp_path):
    path, backup = state
    bound = binding(state, tmp_path)
    code = (
        "import sqlite3,sys; c=sqlite3.connect(sys.argv[1]); "
        "c.execute(\"INSERT INTO schema_migration VALUES ('p05_0002')\"); "
        'c.execute("UPDATE private_work SET version=2"); c.commit(); c.close()'
    )
    result = run_script(
        rollout.PROMOTION_GUARD,
        path,
        json.dumps(bound),
        json.dumps([sys.executable, "-c", code, str(path)]),
    )
    assert result.returncode == 0, result.stderr
    after = json.loads(result.stdout.split(":", 1)[1])
    assert after["content_sha256"] == dump(path) != backup["content_sha256"]
    assert after["migrations"] == ["p05_0001", "p05_0002"]
    assert after["backup_sha256"] == backup["backup_sha256"]
    assert after["activation_sha256"] == file_hash(Path(bound["activation_path"]))


def test_restore_preserves_failed_database_and_restores_exact_prior_content(state, tmp_path):
    path, backup = state
    with sqlite3.connect(path) as connection:
        connection.execute("UPDATE private_work SET version=2")
        connection.execute("INSERT INTO schema_migration VALUES ('p05_0002')")
    failed = dump(path)
    aside = tmp_path / "failed"
    result = run_script(
        rollout.RESTORE,
        path,
        backup["backup_path"],
        backup["backup_sha256"],
        aside,
        json.dumps(backup["migrations"]),
        backup["content_sha256"],
    )
    assert result.returncode == 0, result.stderr
    assert dump(path) == backup["content_sha256"]
    assert dump(aside / "app.sqlite") == failed
    assert json.loads(result.stdout.split(":", 1)[1])["migrations"] == ["p05_0001"]


def test_restore_rejects_wrong_prior_migrations_before_moving_live_database(state, tmp_path):
    path, backup = state
    before = path.read_bytes()
    aside = tmp_path / "failed"
    result = run_script(
        rollout.RESTORE,
        path,
        backup["backup_path"],
        backup["backup_sha256"],
        aside,
        json.dumps(["p05_9999"]),
        backup["content_sha256"],
    )
    assert result.returncode != 0
    assert path.read_bytes() == before and not aside.exists()


@pytest.fixture
def receipt(tmp_path):
    base = tmp_path / "plan"
    base.mkdir()
    for name in ("maintenance.json", "rollout-plan.json"):
        (base / name).write_text("{}")
    new, prior = "sha-" + "a" * 40, "sha-" + "b" * 40
    value = {
        "status": "backed_up",
        "new_release": new,
        "prior_release": prior,
        "prior_api_config_digest": "sha256:" + "c" * 64,
        "integrity": "ok",
        "live_unchanged_during_backup": True,
        "migrations": ["p05_0001"],
        "taken_at": datetime.now(UTC).isoformat(),
        "maintenance_receipt_sha256": file_hash(base / "maintenance.json"),
        "rollout_plan_sha256": file_hash(base / "rollout-plan.json"),
        "backup_sha256": "d" * 64,
        "content_sha256": "e" * 64,
        "prior_activation_sha256": "f" * 64,
        "backup_path": (
            f"/srv/cpdi/work/release-backups/{new}/app.sqlite.pre-{new}.20261002T123000Z"
        ),
    }
    release = SimpleNamespace(
        release=new,
        prior=prior,
        prior_configs={"api": value["prior_api_config_digest"]},
        prior_migrations=["p05_0001"],
        read=lambda name: value,
    )
    return release, base, value


@pytest.mark.parametrize(
    "key,value",
    [
        ("prior_release", "sha-" + "a" * 40),
        ("migrations", ["p05_0002"]),
        ("maintenance_receipt_sha256", "0" * 64),
        ("rollout_plan_sha256", "0" * 64),
        ("prior_api_config_digest", "sha256:" + "0" * 64),
        ("backup_path", "/unbound.sqlite"),
    ],
)
def test_backup_receipt_requires_exact_prior_and_maintenance_binding(receipt, key, value):
    release, base, data = receipt
    assert rollout.backup_receipt(release, base) is data
    data[key] = value
    with pytest.raises(SystemExit, match="BACKUP_RECEIPT"):
        rollout.backup_receipt(release, base)


def test_backup_receipt_rejects_future_and_expired_backup(receipt):
    release, base, data = receipt
    data["taken_at"] = (datetime.now(UTC) + timedelta(minutes=1)).isoformat()
    with pytest.raises(SystemExit, match="BACKUP_FUTURE"):
        rollout.backup_receipt(release, base, max_age=30)
    data["taken_at"] = (datetime.now(UTC) - timedelta(minutes=31)).isoformat()
    with pytest.raises(SystemExit, match="BACKUP_TOO_OLD"):
        rollout.backup_receipt(release, base, max_age=30)
    assert rollout.backup_receipt(release, base) is data  # restore does not expire retained backup


@pytest.mark.parametrize("store", ["catalog", "ducklake"])
@pytest.mark.parametrize("fault", ["missing_current", "missing_prior", "changed", "added"])
def test_app_only_backup_refuses_non_app_migration_changes(store, fault):
    files = {
        "migrations/catalog/p04_0001__schema.sql": "a" * 64,
        "migrations/ducklake/p06_0001__bootstrap.sql": "b" * 64,
        "migrations/app/p05_0001__schema.sql": "c" * 64,
    }
    source, prior = {"files": dict(files)}, {"files": dict(files)}
    rollout.unchanged_non_app_migrations(source, prior)
    # App-state migration changes remain recoverable through the app backup.
    source["files"]["migrations/app/p05_0002__next.sql"] = "d" * 64
    rollout.unchanged_non_app_migrations(source, prior)
    path = next(path for path in files if path.startswith(f"migrations/{store}/"))
    if fault == "missing_current":
        del source["files"][path]
    elif fault == "missing_prior":
        del prior["files"][path]
    elif fault == "changed":
        source["files"][path] = "e" * 64
    else:
        source["files"][f"migrations/{store}/extra.sql"] = "f" * 64
    with pytest.raises(SystemExit, match="NON_APP_MIGRATIONS_"):
        rollout.unchanged_non_app_migrations(source, prior)
