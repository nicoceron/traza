"""Safe Litestream restore drill for CPDI mutable state.

The drill restores every configured database into a new, isolated directory. It
never writes the live state volume and it never prints credential material or
the remote command output.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import secrets
import sqlite3
import stat
import subprocess
import time
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlencode, urlsplit

_PLACEHOLDER_MARKERS = ("change-me", "changeme", "example", "replace-with", "your-")
_REQUIRED_DATABASES = ("catalog.sqlite", "app.sqlite", "ducklake_catalog.sqlite")
_MAX_SENTINEL_BYTES = 1_048_576
_MAX_SYNC_WAIT_SECONDS = 300
_SENTINEL_TABLE = "cpdi_recovery_sentinel"
_DEFAULT_LITESTREAM_IMAGE = "cpdi-litestream:r1"
_LITESTREAM_IMAGE_PATTERN = re.compile(r"^cpdi-litestream:r1(?:@sha256:[0-9a-f]{64})?$")
_LITESTREAM_CONFIG_CONTAINER_PATH = "/etc/cpdi/litestream/litestream.yml"
_LITESTREAM_STATE_CONTAINER_PATH = "/srv/cpdi/state"
_LITESTREAM_WORK_CONTAINER_PATH = "/srv/cpdi/work/recovery"


def _file_status_value(raw_path: str) -> str:
    raw_path = raw_path.strip()
    if not raw_path:
        return "missing"
    path = Path(raw_path)
    if not path.is_absolute():
        return "not_absolute"
    try:
        file_stat = path.stat()
        content = path.read_text(encoding="utf-8").strip()
    except (OSError, UnicodeError):
        return "unreadable"
    if path.is_symlink() or not stat.S_ISREG(file_stat.st_mode) or not content:
        return "invalid"
    if len(content) < 16:
        return "invalid"
    if file_stat.st_mode & 0o077:
        return "permissions"
    if any(marker in content.casefold() for marker in _PLACEHOLDER_MARKERS):
        return "placeholder"
    return "present"


def _file_status(environment: dict[str, str], name: str) -> str:
    return _file_status_value(environment.get(name, ""))


def _endpoint_status(value: str) -> str:
    if not value:
        return "missing"
    try:
        parsed = urlsplit(value)
    except ValueError:
        return "invalid"
    return (
        "present"
        if parsed.scheme == "https"
        and parsed.hostname
        and not parsed.username
        and not parsed.password
        and not parsed.query
        and not parsed.fragment
        else "invalid"
    )


def _duration_status(value: str) -> str:
    try:
        return "present" if int(value) > 0 else "invalid"
    except (TypeError, ValueError):
        return "missing"


def _sync_wait_status(value: str) -> str:
    try:
        seconds = int(value)
    except (TypeError, ValueError):
        return "missing"
    return "present" if 0 <= seconds <= _MAX_SYNC_WAIT_SECONDS else "invalid"


def _sentinel_file_status(value: str) -> str:
    if not value:
        return "missing"
    path = Path(value)
    if not path.is_absolute():
        return "not_absolute"
    try:
        file_stat = path.stat()
    except OSError:
        return "unreadable"
    if path.is_symlink() or not stat.S_ISREG(file_stat.st_mode):
        return "invalid"
    if file_stat.st_size > _MAX_SENTINEL_BYTES:
        return "too_large"
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, TypeError, ValueError):
        return "invalid"
    if not isinstance(document, dict) or not document.get("sentinel_id"):
        return "invalid"
    if not isinstance(document.get("databases"), dict) or not document["databases"]:
        return "invalid"
    return "present"


def _replica_status(value: str) -> str:
    if not value or not value.startswith("s3://"):
        return "missing" if not value else "invalid"
    parsed = urlsplit(value)
    if not parsed.netloc or not parsed.path.strip("/") or parsed.username or parsed.password:
        return "invalid"
    if parsed.query or parsed.fragment:
        return "invalid"
    if any(marker in value.casefold() for marker in _PLACEHOLDER_MARKERS):
        return "placeholder"
    return "present"


def _config_status(value: str) -> str:
    if not value:
        return "missing"
    path = Path(value)
    if not path.is_absolute():
        return "not_absolute"
    try:
        file_stat = path.stat()
    except OSError:
        return "unreadable"
    if path.is_symlink() or not stat.S_ISREG(file_stat.st_mode):
        return "invalid"
    return "present"


def recovery_report(environment: dict[str, str] | None = None) -> dict[str, object]:
    """Return a secret-free readiness report without network access."""

    env = dict(os.environ if environment is None else environment)
    access_path = _credential_path(
        env,
        "HETZNER_S3_ACCESS_KEY_ID_FILE",
        "CPDI_RECOVERY_ACCESS_KEY_ID_FILE",
        "hetzner_s3_access_key_id",
    )
    secret_path = _credential_path(
        env,
        "HETZNER_S3_SECRET_ACCESS_KEY_FILE",
        "CPDI_RECOVERY_SECRET_ACCESS_KEY_FILE",
        "hetzner_s3_secret_access_key",
    )
    endpoint = env.get("HETZNER_S3_ENDPOINT", "") or env.get("CPDI_RECOVERY_DESTINATION_URI", "")
    config_path = env.get("CPDI_LITESTREAM_CONFIG_HOST_PATH", "").strip() or env.get(
        "CPDI_LITESTREAM_CONFIG_PATH", ""
    )
    checks = {
        "litestream_contract": (
            "required"
            if env.get("CPDI_LITESTREAM_REQUIRED", "").casefold() == "true"
            else "not_required"
        ),
        "litestream_enabled": (
            "enabled" if env.get("LITESTREAM_ENABLED", "").casefold() == "true" else "disabled"
        ),
        "config_file": _config_status(config_path),
        "replica_uri": _replica_status(env.get("CPDI_RECOVERY_REPLICA_URI", "")),
        "destination_endpoint": _endpoint_status(endpoint),
        "access_key_file": _file_status_value(access_path),
        "secret_credential_file": _file_status_value(secret_path),
        "rpo_seconds": _duration_status(env.get("CPDI_RECOVERY_RPO_SECONDS", "")),
        "rto_seconds": _duration_status(env.get("CPDI_RECOVERY_RTO_SECONDS", "")),
        "sentinel_manifest": _sentinel_file_status(
            env.get("CPDI_RECOVERY_SENTINEL_MANIFEST_FILE", "")
        ),
        "sync_wait_seconds": _sync_wait_status(env.get("CPDI_RECOVERY_SYNC_WAIT_SECONDS", "")),
    }
    blocked_reasons: list[str] = []
    if checks["litestream_enabled"] != "enabled" or checks["litestream_contract"] != "required":
        blocked_reasons.append("RECOVERY_LITESTREAM_REQUIRED")
    if checks["config_file"] != "present":
        blocked_reasons.append("RECOVERY_LITESTREAM_CONFIG_REQUIRED")
    if checks["replica_uri"] != "present":
        blocked_reasons.append("RECOVERY_REPLICA_REQUIRED")
    if checks["destination_endpoint"] != "present":
        blocked_reasons.append("RECOVERY_DESTINATION_REQUIRED")
    if checks["access_key_file"] != "present" or checks["secret_credential_file"] != "present":  # noqa: S105
        blocked_reasons.append("RECOVERY_DESTINATION_CREDENTIALS_REQUIRED")
    if checks["rpo_seconds"] != "present" or checks["rto_seconds"] != "present":
        blocked_reasons.append("RECOVERY_RPO_RTO_REQUIRED")
    if checks["sentinel_manifest"] != "present":
        blocked_reasons.append("RECOVERY_SENTINEL_MANIFEST_REQUIRED")
    if checks["sync_wait_seconds"] != "present":
        blocked_reasons.append("RECOVERY_SYNC_WAIT_INVALID")
    return {
        "status": "ready" if not blocked_reasons else "blocked",
        "off_host_restore_passed": False,
        "network_access_performed": False,
        "checks": checks,
        "blocked_reasons": blocked_reasons,
        "mutable_state": [*_REQUIRED_DATABASES, "dagster/**/*.db"],
    }


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _sqlite_integrity(path: Path) -> str:
    connection = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        row = connection.execute("PRAGMA integrity_check").fetchone()
        return str(row[0]) if row else "missing"
    finally:
        connection.close()


def _source_files(state_dir: Path) -> tuple[Path, ...]:
    required = tuple(state_dir / name for name in _REQUIRED_DATABASES)
    dagster = tuple(
        sorted(path for path in (state_dir / "dagster").rglob("*.db") if path.is_file())
    )
    return (*required, *dagster)


def _load_sentinel_manifest(path: Path) -> tuple[str, datetime, tuple[str, ...]]:
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
        sentinel_id = document["sentinel_id"]
        committed_at = datetime.fromisoformat(document["sentinel_committed_at"])
        databases = document["databases"]
    except (OSError, UnicodeError, TypeError, ValueError, KeyError, json.JSONDecodeError):
        raise ValueError("RECOVERY_SENTINEL_MANIFEST_INVALID") from None
    if (
        not isinstance(sentinel_id, str)
        or not sentinel_id
        or len(sentinel_id) > 256
        or not isinstance(databases, dict)
        or not databases
    ):
        raise ValueError("RECOVERY_SENTINEL_MANIFEST_INVALID")
    if committed_at.tzinfo is None:
        raise ValueError("RECOVERY_SENTINEL_TIMESTAMP_INVALID")
    committed_at = committed_at.astimezone(UTC)
    expected: list[str] = []
    for relative, value in databases.items():
        if not isinstance(relative, str) or not relative or Path(relative).is_absolute():
            raise ValueError("RECOVERY_SENTINEL_DATABASES_INVALID")
        if not isinstance(value, dict) or value.get("sentinel_id") != sentinel_id:
            raise ValueError("RECOVERY_SENTINEL_PROBE_INVALID")
        expected.append(relative)
    return sentinel_id, committed_at, tuple(sorted(expected))


def _sentinel_present(path: Path, sentinel_id: str) -> bool:
    try:
        connection = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
        try:
            row = connection.execute(
                f"SELECT 1 FROM {_SENTINEL_TABLE} WHERE sentinel_id = ? LIMIT 1",  # noqa: S608 - fixed internal table name
                (sentinel_id,),
            ).fetchone()
            return row is not None
        finally:
            connection.close()
    except sqlite3.Error:
        return False


def prepare_recovery_sentinel(
    environment: dict[str, str] | None = None,
    *,
    sentinel_id: str | None = None,
) -> dict[str, object]:
    """Commit a non-sensitive probe to every live SQLite database.

    The probe is intentionally semantic rather than a whole-file hash: active
    SQLite databases can have equivalent committed content split differently
    between the database and WAL files. A restore proves freshness only when
    the newly committed probe is present in every isolated restored database.
    """

    env = dict(os.environ if environment is None else environment)
    manifest_raw = env.get("CPDI_RECOVERY_SENTINEL_MANIFEST_FILE", "").strip()
    if not manifest_raw:
        return {"status": "blocked", "blocked_reasons": ["RECOVERY_SENTINEL_MANIFEST_REQUIRED"]}
    manifest_path = Path(manifest_raw)
    if not manifest_path.is_absolute() or manifest_path.is_symlink():
        return {"status": "blocked", "blocked_reasons": ["RECOVERY_SENTINEL_MANIFEST_INVALID"]}
    try:
        state_dir = Path(env.get("CPDI_STATE_DIR", "/srv/cpdi/state")).resolve(strict=True)
    except OSError:
        return {"status": "blocked", "blocked_reasons": ["LIVE_STATE_DIR_MISSING"]}
    sources = _source_files(state_dir)
    missing = [str(path.relative_to(state_dir)) for path in sources if not path.is_file()]
    if missing or not sources:
        return {
            "status": "blocked",
            "blocked_reasons": ["LIVE_DATABASES_MISSING"],
            "missing": missing,
        }
    committed_at = datetime.now(UTC)
    chosen_id = sentinel_id or (
        f"recovery-{committed_at.strftime('%Y%m%dT%H%M%SZ')}-{secrets.token_hex(8)}"
    )
    if not chosen_id or len(chosen_id) > 256:
        return {"status": "blocked", "blocked_reasons": ["RECOVERY_SENTINEL_ID_INVALID"]}
    relative_sources = tuple(path.relative_to(state_dir).as_posix() for path in sources)
    try:
        for source in sources:
            connection = sqlite3.connect(source, timeout=30)
            try:
                connection.execute(
                    f"CREATE TABLE IF NOT EXISTS {_SENTINEL_TABLE} ("
                    "sentinel_id TEXT PRIMARY KEY, committed_at TEXT NOT NULL)"
                )
                connection.execute(
                    f"INSERT OR REPLACE INTO {_SENTINEL_TABLE} "  # noqa: S608 - fixed internal table name
                    "(sentinel_id, committed_at) VALUES (?, ?)",
                    (chosen_id, committed_at.isoformat()),
                )
                connection.commit()
            finally:
                connection.close()
        manifest_path.parent.mkdir(parents=True, exist_ok=True)
        document = {
            "schema_version": "1.0",
            "sentinel_id": chosen_id,
            "sentinel_committed_at": committed_at.isoformat(),
            "databases": {relative: {"sentinel_id": chosen_id} for relative in relative_sources},
        }
        temporary = manifest_path.with_name(f".{manifest_path.name}.{secrets.token_hex(6)}.tmp")
        descriptor = os.open(temporary, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        try:
            os.write(
                descriptor,
                (json.dumps(document, indent=2, sort_keys=True) + "\n").encode("utf-8"),
            )
            os.fsync(descriptor)
        finally:
            os.close(descriptor)
        os.replace(temporary, manifest_path)
    except (OSError, sqlite3.Error):
        return {"status": "failed", "safe_error_code": "RECOVERY_SENTINEL_PREPARE_FAILED"}
    return {
        "status": "prepared",
        "sentinel_id": chosen_id,
        "sentinel_committed_at": committed_at.isoformat(),
        "database_count": len(relative_sources),
        "network_access_performed": False,
        "off_host_restore_passed": False,
    }


def _safe_destination(state_dir: Path, destination: Path) -> Path:
    if destination.is_symlink():
        raise ValueError("RECOVERY_DESTINATION_SYMLINK_FORBIDDEN")
    state = state_dir.resolve(strict=False)
    target = destination.resolve(strict=False)
    if target == state or state.is_relative_to(target) or target.is_relative_to(state):
        raise ValueError("RECOVERY_DESTINATION_MUST_BE_ISOLATED")
    if target.exists() and any(target.iterdir()):
        raise ValueError("RECOVERY_DESTINATION_MUST_BE_EMPTY")
    target.mkdir(parents=True, exist_ok=True, mode=0o700)
    return target


def _credential_path(
    environment: dict[str, str],
    primary_name: str,
    fallback_name: str,
    filename: str,
) -> str:
    for name in (primary_name, fallback_name):
        value = environment.get(name, "").strip()
        if value:
            return value
    secrets_dir = environment.get("CPDI_SECRETS_DIR", "").strip()
    return str(Path(secrets_dir) / filename) if secrets_dir else ""


def _litestream_image(environment: dict[str, str], *, require_digest: bool) -> str:
    image = environment.get("CPDI_LITESTREAM_IMAGE", _DEFAULT_LITESTREAM_IMAGE).strip()
    if not _LITESTREAM_IMAGE_PATTERN.fullmatch(image):
        raise ValueError("RECOVERY_LITESTREAM_IMAGE_INVALID")
    if require_digest and "@sha256:" not in image:
        raise ValueError("RECOVERY_LITESTREAM_IMAGE_DIGEST_REQUIRED")
    return image


def _compose_project_dir(environment: dict[str, str]) -> Path:
    raw = (
        environment.get("CPDI_COMPOSE_PROJECT_DIR", "").strip()
        or environment.get("CPDI_RELEASE_ROOT", "").strip()
        or str(Path.cwd())
    )
    project_dir = Path(raw)
    if not project_dir.is_absolute() or not project_dir.is_dir():
        raise ValueError("RECOVERY_COMPOSE_PROJECT_DIR_INVALID")
    for filename in ("compose.yaml", "compose.production.yaml"):
        path = project_dir / filename
        if path.is_symlink() or not path.is_file():
            raise ValueError("RECOVERY_COMPOSE_FILES_REQUIRED")
    config = project_dir / "ops/litestream/litestream.yml"
    if config.is_symlink() or not config.is_file():
        raise ValueError("RECOVERY_LITESTREAM_CONFIG_INVALID")
    return project_dir


def _restore_command(
    environment: dict[str, str],
    *,
    project_dir: Path,
    state_dir: Path,
    destination: Path,
    relative: str,
    replica: str,
    endpoint_host: str,
    region: str,
) -> tuple[list[str], Path]:
    remote = f"{replica}/{relative}"
    if endpoint_host:
        remote = f"{remote}?{urlencode({'endpoint': endpoint_host, 'region': region})}"
    container_output = Path(_LITESTREAM_WORK_CONTAINER_PATH) / relative
    command = [
        "docker",
        "compose",
        "--project-name",
        environment.get("COMPOSE_PROJECT_NAME", "cpdi"),
        "--file",
        str(project_dir / "compose.yaml"),
        "--file",
        str(project_dir / "compose.production.yaml"),
        "run",
        "--rm",
        "--no-deps",
        "--pull",
        "never",
        "--user",
        "0:0",
        "--volume",
        f"{state_dir}:{_LITESTREAM_STATE_CONTAINER_PATH}:ro",
        "--volume",
        f"{destination}:{_LITESTREAM_WORK_CONTAINER_PATH}:rw",
        "litestream",
        "restore",
        "-config",
        _LITESTREAM_CONFIG_CONTAINER_PATH,
        "-json",
        "-integrity-check",
        "full",
        "-o",
        str(container_output),
        remote,
    ]
    return command, container_output


def run_recovery_drill(
    environment: dict[str, str] | None = None,
    *,
    runner: Callable[..., Any] | None = None,
) -> dict[str, object]:
    """Run isolated restores through the release-managed Litestream container."""

    env = dict(os.environ if environment is None else environment)
    execute_runner = subprocess.run if runner is None else runner
    using_real_container = runner is None
    readiness = recovery_report(env)
    if readiness["status"] != "ready":
        return readiness
    try:
        state_dir = Path(env.get("CPDI_STATE_DIR", "/srv/cpdi/state")).resolve(strict=True)
    except (OSError, RuntimeError):
        return {
            **readiness,
            "status": "blocked",
            "blocked_reasons": ["LIVE_STATE_DIR_MISSING"],
        }
    destination_raw = env.get("CPDI_RECOVERY_DESTINATION_DIR", "").strip()
    if not destination_raw:
        return {
            **readiness,
            "status": "blocked",
            "blocked_reasons": ["RECOVERY_DESTINATION_DIR_REQUIRED"],
        }
    try:
        destination = _safe_destination(state_dir, Path(destination_raw))
    except (OSError, ValueError) as error:
        return {**readiness, "status": "blocked", "blocked_reasons": [str(error)]}
    try:
        image = _litestream_image(env, require_digest=using_real_container)
        project_dir = _compose_project_dir(env) if using_real_container else Path.cwd()
        if using_real_container and env.get("CPDI_LITESTREAM_CONFIG_HOST_PATH"):
            host_config = Path(env["CPDI_LITESTREAM_CONFIG_HOST_PATH"])
            expected_config = project_dir / "ops/litestream/litestream.yml"
            if (
                not host_config.is_absolute()
                or host_config.is_symlink()
                or not host_config.is_file()
                or host_config.resolve() != expected_config.resolve()
            ):
                raise ValueError("RECOVERY_LITESTREAM_CONFIG_HOST_INVALID")
    except ValueError as error:
        return {**readiness, "status": "blocked", "blocked_reasons": [str(error)]}
    sources = _source_files(state_dir)
    if any(not path.is_file() for path in sources):
        missing = [str(path.relative_to(state_dir)) for path in sources if not path.is_file()]
        return {
            **readiness,
            "status": "blocked",
            "blocked_reasons": ["LIVE_DATABASES_MISSING"],
            "missing": missing,
        }

    try:
        sentinel_id, sentinel_committed_at, expected_databases = _load_sentinel_manifest(
            Path(env["CPDI_RECOVERY_SENTINEL_MANIFEST_FILE"])
        )
    except (KeyError, OSError, ValueError) as error:
        return {
            **readiness,
            "status": "blocked",
            "blocked_reasons": [str(error)],
        }
    relative_sources = tuple(path.relative_to(state_dir).as_posix() for path in sources)
    if set(expected_databases) != set(relative_sources):
        return {
            **readiness,
            "status": "blocked",
            "blocked_reasons": ["RECOVERY_SENTINEL_DATABASES_INVALID"],
            "sentinel_id": sentinel_id,
        }
    if sentinel_committed_at > datetime.now(UTC):
        return {
            **readiness,
            "status": "blocked",
            "blocked_reasons": ["RECOVERY_SENTINEL_MUST_PRECEDE_DRILL"],
            "sentinel_id": sentinel_id,
        }
    for source, relative in zip(sources, relative_sources, strict=True):
        if not _sentinel_present(source, sentinel_id):
            return {
                **readiness,
                "status": "failed",
                "network_access_performed": False,
                "safe_error_code": "RECOVERY_SENTINEL_LIVE_PROBE_MISSING",
                "failed_database": relative,
                "sentinel_id": sentinel_id,
            }

    replica = env["CPDI_RECOVERY_REPLICA_URI"].rstrip("/")
    endpoint = env.get("HETZNER_S3_ENDPOINT", "") or env["CPDI_RECOVERY_DESTINATION_URI"]
    endpoint_host = urlsplit(endpoint).netloc
    region = env.get("HETZNER_S3_REGION", "").strip()
    access_file = _credential_path(
        env,
        "HETZNER_S3_ACCESS_KEY_ID_FILE",
        "CPDI_RECOVERY_ACCESS_KEY_ID_FILE",
        "hetzner_s3_access_key_id",
    )
    secret_file = _credential_path(
        env,
        "HETZNER_S3_SECRET_ACCESS_KEY_FILE",
        "CPDI_RECOVERY_SECRET_ACCESS_KEY_FILE",
        "hetzner_s3_secret_access_key",
    )
    if using_real_container:
        access_path = Path(access_file)
        secret_path = Path(secret_file)
        if (
            access_path.name != "hetzner_s3_access_key_id"
            or secret_path.name != "hetzner_s3_secret_access_key"
            or access_path.parent != secret_path.parent
            or (
                not env.get("CPDI_LITESTREAM_CONFIG_HOST_PATH")
                and env.get("CPDI_LITESTREAM_CONFIG_PATH")
                not in ("", _LITESTREAM_CONFIG_CONTAINER_PATH)
            )
        ):
            return {
                **readiness,
                "status": "blocked",
                "blocked_reasons": ["RECOVERY_CONTAINER_MOUNT_LAYOUT_INVALID"],
            }
    process_env = dict(env)
    for secret_name in (
        "LITESTREAM_ACCESS_KEY_ID",
        "LITESTREAM_SECRET_ACCESS_KEY",
        "AWS_ACCESS_KEY_ID",
        "AWS_SECRET_ACCESS_KEY",
        "HETZNER_S3_ACCESS_KEY_ID",
        "HETZNER_S3_SECRET_ACCESS_KEY",
    ):
        process_env.pop(secret_name, None)
    process_env["CPDI_LITESTREAM_IMAGE"] = image
    if using_real_container:
        process_env["CPDI_SECRETS_DIR"] = str(Path(access_file).parent)
        process_env["CPDI_STATE_HOST_DIR"] = str(state_dir)
    sync_wait_seconds = int(env["CPDI_RECOVERY_SYNC_WAIT_SECONDS"])
    if sync_wait_seconds:
        time.sleep(sync_wait_seconds)
    started = time.monotonic()
    results: list[dict[str, object]] = []
    remote_evidence = True
    try:
        for _source, relative in zip(sources, relative_sources, strict=True):
            output = destination / relative
            output.parent.mkdir(parents=True, exist_ok=True)
            command, container_output = _restore_command(
                process_env,
                project_dir=project_dir,
                state_dir=state_dir,
                destination=destination,
                relative=relative,
                replica=replica,
                endpoint_host=endpoint_host,
                region=region,
            )
            completed = execute_runner(
                *command,
                env=process_env,
                capture_output=True,
                text=True,
                check=False,
                timeout=int(env.get("CPDI_RECOVERY_COMMAND_TIMEOUT_SECONDS", "120")),
                cwd=str(project_dir),
            )
            try:
                restore_receipt = json.loads(str(getattr(completed, "stdout", "")))
            except (TypeError, ValueError, json.JSONDecodeError):
                restore_receipt = {}
            completion_evidence = (
                isinstance(restore_receipt, dict)
                and restore_receipt.get("db_path") == str(container_output)
                and restore_receipt.get("replica") == "s3"
                and bool(restore_receipt.get("txid"))
                and restore_receipt.get("integrity_check") == "full"
            )
            remote_evidence = remote_evidence and bool(completion_evidence)
            if int(getattr(completed, "returncode", 1)) != 0:
                return {
                    **readiness,
                    "status": "failed",
                    "network_access_performed": True,
                    "failed_database": relative,
                    "safe_error_code": "LITESTREAM_RESTORE_FAILED",
                }
            if not output.is_file() or output.is_symlink():
                return {
                    **readiness,
                    "status": "failed",
                    "network_access_performed": True,
                    "failed_database": relative,
                    "safe_error_code": "RECOVERY_OUTPUT_INVALID",
                }
            integrity = _sqlite_integrity(output)
            if integrity != "ok":
                return {
                    **readiness,
                    "status": "failed",
                    "network_access_performed": True,
                    "failed_database": relative,
                    "safe_error_code": "RECOVERY_SQLITE_INTEGRITY_FAILED",
                }
            if not _sentinel_present(output, sentinel_id):
                return {
                    **readiness,
                    "status": "failed",
                    "network_access_performed": True,
                    "failed_database": relative,
                    "safe_error_code": "RECOVERY_SENTINEL_RESTORE_PROBE_MISSING",
                    "sentinel_id": sentinel_id,
                }
            results.append(
                {
                    "database": relative,
                    "sha256": _sha256(output),
                    "sentinel_probe_present": True,
                    "integrity": integrity,
                    "bytes": output.stat().st_size,
                }
            )
    except (OSError, subprocess.SubprocessError, ValueError):
        return {
            **readiness,
            "status": "failed",
            "network_access_performed": True,
            "safe_error_code": "RECOVERY_DRILL_FAILED",
        }
    finally:
        for secret_name in (
            "LITESTREAM_ACCESS_KEY_ID",
            "LITESTREAM_SECRET_ACCESS_KEY",
            "AWS_ACCESS_KEY_ID",
            "AWS_SECRET_ACCESS_KEY",
            "HETZNER_S3_ACCESS_KEY_ID",
            "HETZNER_S3_SECRET_ACCESS_KEY",
        ):
            process_env.pop(secret_name, None)

    rto_limit = float(env["CPDI_RECOVERY_RTO_SECONDS"])
    rpo_limit = float(env["CPDI_RECOVERY_RPO_SECONDS"])
    rto_observed = time.monotonic() - started
    rpo_observed = max(0.0, time.time() - sentinel_committed_at.timestamp())
    passed = remote_evidence and rto_observed <= rto_limit and rpo_observed <= rpo_limit
    return {
        **readiness,
        "status": "pass" if passed else "failed",
        "off_host_restore_passed": passed,
        "network_access_performed": True,
        "remote_evidence": remote_evidence,
        "safe_error_code": None if remote_evidence else "RECOVERY_REMOTE_EVIDENCE_REQUIRED",
        "destination_dir": str(destination),
        "databases": results,
        "sentinel_id": sentinel_id,
        "sentinel_committed_at": sentinel_committed_at.isoformat(),
        "rpo_seconds": rpo_observed,
        "rpo_measurement_basis": "restore_completed_at_minus_sentinel_committed_at",
        "rpo_limit_seconds": rpo_limit,
        "rto_seconds": rto_observed,
        "rto_limit_seconds": rto_limit,
        "rpo_within_limit": rpo_observed <= rpo_limit,
        "rto_within_limit": rto_observed <= rto_limit,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--prepare-sentinel", action="store_true")
    mode.add_argument("--execute", action="store_true", help="run litestream restore")
    parser.add_argument("--sentinel-id")
    parser.add_argument("--evidence-path", type=Path)
    parser.add_argument("--destination-dir", type=Path)
    args = parser.parse_args()
    environment = dict(os.environ)
    if args.destination_dir is not None:
        environment["CPDI_RECOVERY_DESTINATION_DIR"] = str(args.destination_dir)
    if args.prepare_sentinel:
        report = prepare_recovery_sentinel(environment, sentinel_id=args.sentinel_id)
    else:
        report = run_recovery_drill(environment) if args.execute else recovery_report(environment)
    payload = json.dumps(report, indent=2, sort_keys=True) + "\n"
    if args.evidence_path is not None:
        args.evidence_path.parent.mkdir(parents=True, exist_ok=True)
        args.evidence_path.write_text(payload, encoding="utf-8")
    print(payload, end="")
    return (
        0
        if report["status"] in {"pass", "prepared"}
        else (2 if report["status"] == "failed" else 3)
    )


if __name__ == "__main__":
    raise SystemExit(main())


__all__ = ["prepare_recovery_sentinel", "recovery_report", "run_recovery_drill"]
