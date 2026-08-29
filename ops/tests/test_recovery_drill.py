"""Offline tests for the isolated restore and credential boundary."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from types import SimpleNamespace

from ops.runtime.recovery_drill import prepare_recovery_sentinel, run_recovery_drill


def _sqlite(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(path)
    connection.execute("CREATE TABLE sample (value TEXT)")
    connection.execute("INSERT INTO sample VALUES ('fixture')")
    connection.commit()
    connection.close()


def test_restore_isolated_and_does_not_log_secret_or_touch_live_state(tmp_path: Path) -> None:
    state = tmp_path / "state"
    for name in ("catalog.sqlite", "app.sqlite", "ducklake_catalog.sqlite"):
        _sqlite(state / name)
    _sqlite(state / "dagster" / "runs.db")
    config = tmp_path / "litestream.yml"
    config.write_text("dbs: []\n", encoding="utf-8")
    sentinel = tmp_path / "sentinel.json"
    prepared = prepare_recovery_sentinel(
        {
            "CPDI_STATE_DIR": str(state),
            "CPDI_RECOVERY_SENTINEL_MANIFEST_FILE": str(sentinel),
        },
        sentinel_id="drill-001",
    )
    assert prepared["status"] == "prepared"
    access = tmp_path / "access"
    secret = tmp_path / "secret"
    access.write_text("access-key-" + "a" * 20, encoding="utf-8")
    secret.write_text("secret-key-" + "s" * 20, encoding="utf-8")
    access.chmod(0o600)
    secret.chmod(0o600)
    destination = tmp_path / "restore"
    calls: list[tuple[object, ...]] = []
    observed_environments: list[dict[str, str]] = []

    def fake_runner(*args: object, **kwargs: object) -> SimpleNamespace:
        calls.append(args)
        container_output = Path(str(args[args.index("-o") + 1]))
        relative = container_output.relative_to(Path("/srv/cpdi/work/recovery"))
        output = destination / relative
        source = state / relative
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_bytes(source.read_bytes())
        process_env = kwargs["env"]
        assert isinstance(process_env, dict)
        observed_environments.append(process_env)
        assert "LITESTREAM_ACCESS_KEY_ID" not in process_env
        assert "LITESTREAM_SECRET_ACCESS_KEY" not in process_env
        return SimpleNamespace(
            returncode=0,
            stdout=json.dumps(
                {
                    "db_path": str(container_output),
                    "replica": "s3",
                    "txid": "0000000000000001",
                    "integrity_check": "full",
                }
            ),
        )

    environment = {
        "CPDI_STATE_DIR": str(state),
        "LITESTREAM_ENABLED": "true",
        "CPDI_LITESTREAM_REQUIRED": "true",
        "CPDI_LITESTREAM_CONFIG_PATH": str(config),
        "CPDI_LITESTREAM_IMAGE": "cpdi-litestream:r1@sha256:" + "a" * 64,
        "CPDI_RECOVERY_REPLICA_URI": "s3://bucket/cpdi/r1/mutable-state",
        "HETZNER_S3_ENDPOINT": "https://fsn1.objects.test",
        "HETZNER_S3_REGION": "fsn1",
        "HETZNER_S3_ACCESS_KEY_ID_FILE": str(access),
        "HETZNER_S3_SECRET_ACCESS_KEY_FILE": str(secret),
        "CPDI_RECOVERY_RPO_SECONDS": "300",
        "CPDI_RECOVERY_RTO_SECONDS": "300",
        "CPDI_RECOVERY_SENTINEL_MANIFEST_FILE": str(sentinel),
        "CPDI_RECOVERY_SYNC_WAIT_SECONDS": "0",
        "CPDI_RECOVERY_DESTINATION_DIR": str(destination),
    }
    report = run_recovery_drill(environment, runner=fake_runner)
    assert report["status"] == "pass"
    assert report["off_host_restore_passed"] is True
    assert len(calls) == 4
    assert calls[0][-1] == (
        "s3://bucket/cpdi/r1/mutable-state/catalog.sqlite?endpoint=fsn1.objects.test&region=fsn1"
    )
    assert calls[-1][-1] == (
        "s3://bucket/cpdi/r1/mutable-state/dagster/runs.db?endpoint=fsn1.objects.test&region=fsn1"
    )
    assert (state / "catalog.sqlite").is_file()
    assert (destination / "dagster" / "runs.db").is_file()
    assert report["rpo_measurement_basis"] == "restore_completed_at_minus_sentinel_committed_at"
    assert report["remote_evidence"] is True
    assert all(item["sentinel_probe_present"] for item in report["databases"])
    assert calls[0][0:4] == ("docker", "compose", "--project-name", "cpdi")
    assert "--volume" in calls[0]
    assert calls[0][calls[0].index("--pull") + 1] == "never"
    assert calls[0][calls[0].index("--user") + 1] == "0:0"
    assert "-config" in calls[0]
    assert all(
        environment["CPDI_LITESTREAM_IMAGE"].endswith("a" * 64)
        for environment in observed_environments
    )


def test_restore_rejects_stale_or_wrong_sentinel_content(tmp_path: Path) -> None:
    state = tmp_path / "state"
    for name in ("catalog.sqlite", "app.sqlite", "ducklake_catalog.sqlite"):
        _sqlite(state / name)
    config = tmp_path / "litestream.yml"
    config.write_text("dbs: []\n", encoding="utf-8")
    sentinel = tmp_path / "sentinel.json"
    prepared = prepare_recovery_sentinel(
        {
            "CPDI_STATE_DIR": str(state),
            "CPDI_RECOVERY_SENTINEL_MANIFEST_FILE": str(sentinel),
        },
        sentinel_id="drill-wrong-content",
    )
    assert prepared["status"] == "prepared"
    connection = sqlite3.connect(state / "app.sqlite")
    connection.execute(
        "DELETE FROM cpdi_recovery_sentinel WHERE sentinel_id = ?",
        ("drill-wrong-content",),
    )
    connection.commit()
    connection.close()
    access = tmp_path / "access"
    secret = tmp_path / "secret"
    access.write_text("a" * 32, encoding="utf-8")
    secret.write_text("s" * 32, encoding="utf-8")
    access.chmod(0o600)
    secret.chmod(0o600)
    report = run_recovery_drill(
        {
            "CPDI_STATE_DIR": str(state),
            "LITESTREAM_ENABLED": "true",
            "CPDI_LITESTREAM_REQUIRED": "true",
            "CPDI_LITESTREAM_CONFIG_PATH": str(config),
            "CPDI_RECOVERY_REPLICA_URI": "s3://bucket/prefix",
            "HETZNER_S3_ENDPOINT": "https://fsn1.objects.test",
            "HETZNER_S3_REGION": "fsn1",
            "HETZNER_S3_ACCESS_KEY_ID_FILE": str(access),
            "HETZNER_S3_SECRET_ACCESS_KEY_FILE": str(secret),
            "CPDI_RECOVERY_RPO_SECONDS": "60",
            "CPDI_RECOVERY_RTO_SECONDS": "60",
            "CPDI_RECOVERY_SENTINEL_MANIFEST_FILE": str(sentinel),
            "CPDI_RECOVERY_SYNC_WAIT_SECONDS": "0",
            "CPDI_LITESTREAM_IMAGE": "cpdi-litestream:r1@sha256:" + "a" * 64,
            "CPDI_RECOVERY_DESTINATION_DIR": str(tmp_path / "restore"),
        }
    )
    assert report["status"] == "failed"
    assert report["off_host_restore_passed"] is False
    assert report["safe_error_code"] == "RECOVERY_SENTINEL_LIVE_PROBE_MISSING"


def test_restore_rejects_live_state_destination(tmp_path: Path) -> None:
    state = tmp_path / "state"
    for name in ("catalog.sqlite", "app.sqlite", "ducklake_catalog.sqlite"):
        _sqlite(state / name)
    config = tmp_path / "litestream.yml"
    config.write_text("dbs: []\n", encoding="utf-8")
    sentinel = tmp_path / "sentinel.json"
    prepared = prepare_recovery_sentinel(
        {
            "CPDI_STATE_DIR": str(state),
            "CPDI_RECOVERY_SENTINEL_MANIFEST_FILE": str(sentinel),
        },
        sentinel_id="drill-live-destination",
    )
    assert prepared["status"] == "prepared"
    access = tmp_path / "access"
    secret = tmp_path / "secret"
    access.write_text("a" * 32, encoding="utf-8")
    secret.write_text("s" * 32, encoding="utf-8")
    access.chmod(0o600)
    secret.chmod(0o600)
    report = run_recovery_drill(
        {
            "CPDI_STATE_DIR": str(state),
            "LITESTREAM_ENABLED": "true",
            "CPDI_LITESTREAM_REQUIRED": "true",
            "CPDI_LITESTREAM_CONFIG_PATH": str(config),
            "CPDI_RECOVERY_REPLICA_URI": "s3://bucket/prefix",
            "HETZNER_S3_ENDPOINT": "https://fsn1.objects.test",
            "HETZNER_S3_REGION": "fsn1",
            "HETZNER_S3_ACCESS_KEY_ID_FILE": str(access),
            "HETZNER_S3_SECRET_ACCESS_KEY_FILE": str(secret),
            "CPDI_RECOVERY_RPO_SECONDS": "60",
            "CPDI_RECOVERY_RTO_SECONDS": "60",
            "CPDI_RECOVERY_SENTINEL_MANIFEST_FILE": str(sentinel),
            "CPDI_RECOVERY_SYNC_WAIT_SECONDS": "0",
            "CPDI_LITESTREAM_IMAGE": "cpdi-litestream:r1@sha256:" + "a" * 64,
            "CPDI_RECOVERY_DESTINATION_DIR": str(state),
        }
    )
    assert report["status"] == "blocked"
    assert report["blocked_reasons"] == ["RECOVERY_DESTINATION_MUST_BE_ISOLATED"]


def test_real_restore_requires_a_digest_qualified_litestream_image(tmp_path: Path) -> None:
    state = tmp_path / "state"
    for name in ("catalog.sqlite", "app.sqlite", "ducklake_catalog.sqlite"):
        _sqlite(state / name)
    sentinel = tmp_path / "sentinel.json"
    assert (
        prepare_recovery_sentinel(
            {
                "CPDI_STATE_DIR": str(state),
                "CPDI_RECOVERY_SENTINEL_MANIFEST_FILE": str(sentinel),
            },
            sentinel_id="drill-image-pin",
        )["status"]
        == "prepared"
    )
    config = tmp_path / "litestream.yml"
    config.write_text("dbs: []\n", encoding="utf-8")
    access = tmp_path / "hetzner_s3_access_key_id"
    secret = tmp_path / "hetzner_s3_secret_access_key"
    access.write_text("a" * 32, encoding="utf-8")
    secret.write_text("s" * 32, encoding="utf-8")
    access.chmod(0o600)
    secret.chmod(0o600)
    report = run_recovery_drill(
        {
            "CPDI_STATE_DIR": str(state),
            "LITESTREAM_ENABLED": "true",
            "CPDI_LITESTREAM_REQUIRED": "true",
            "CPDI_LITESTREAM_CONFIG_PATH": str(config),
            "CPDI_RECOVERY_REPLICA_URI": "s3://bucket/prefix",
            "HETZNER_S3_ENDPOINT": "https://fsn1.objects.test",
            "HETZNER_S3_REGION": "fsn1",
            "HETZNER_S3_ACCESS_KEY_ID_FILE": str(access),
            "HETZNER_S3_SECRET_ACCESS_KEY_FILE": str(secret),
            "CPDI_RECOVERY_RPO_SECONDS": "60",
            "CPDI_RECOVERY_RTO_SECONDS": "60",
            "CPDI_RECOVERY_SENTINEL_MANIFEST_FILE": str(sentinel),
            "CPDI_RECOVERY_SYNC_WAIT_SECONDS": "0",
            "CPDI_RECOVERY_DESTINATION_DIR": str(tmp_path / "restore"),
        }
    )
    assert report["status"] == "blocked"
    assert report["blocked_reasons"] == ["RECOVERY_LITESTREAM_IMAGE_DIGEST_REQUIRED"]
