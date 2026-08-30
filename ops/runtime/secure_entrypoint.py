"""Copy Compose-mounted secret inputs into process-private tmpfs and exec the service."""

from __future__ import annotations

import os
import stat
import sys
from pathlib import Path

SECRET_BINDINGS = (
    (
        "CPDI_INTERNAL_CALLBACK_SECRET_INPUT_FILE",
        "INTERNAL_CALLBACK_SECRET_FILE",
        "internal_callback_secret",
    ),
    (
        "CPDI_APP_TOKEN_PEPPER_INPUT_FILE",
        "APP_TOKEN_PEPPER_FILE",
        "app_token_pepper",
    ),
    (
        "CPDI_HETZNER_S3_ACCESS_KEY_ID_INPUT_FILE",
        "HETZNER_S3_ACCESS_KEY_ID_FILE",
        "hetzner_s3_access_key_id",
    ),
    (
        "CPDI_HETZNER_S3_SECRET_ACCESS_KEY_INPUT_FILE",
        "HETZNER_S3_SECRET_ACCESS_KEY_FILE",
        "hetzner_s3_secret_access_key",
    ),
    (
        "CPDI_ENTITY_IDENTIFIER_KEY_INPUT_FILE",
        "ENTITY_IDENTIFIER_KEY_FILE",
        "entity_identifier_key",
    ),
)


def _copy_secret(source: Path, destination: Path) -> None:
    source_stat = source.stat()
    if not stat.S_ISREG(source_stat.st_mode) or source.is_symlink():
        raise RuntimeError("SECRET_INPUT_NOT_REGULAR")
    payload = source.read_bytes()
    if not payload.strip() or len(payload) > 65_536:
        raise RuntimeError("SECRET_INPUT_INVALID")
    descriptor = os.open(destination, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    try:
        os.write(descriptor, payload)
        os.fsync(descriptor)
    finally:
        os.close(descriptor)
    if stat.S_IMODE(destination.stat().st_mode) != 0o600:
        raise RuntimeError("SECRET_COPY_PERMISSIONS_INVALID")


def _prepare_secret_directory(secret_dir: Path) -> None:
    created = False
    try:
        secret_dir.mkdir(mode=0o700, parents=False, exist_ok=False)
        created = True
    except FileExistsError:
        pass

    directory_stat = secret_dir.lstat()
    directory_mode = stat.S_IMODE(directory_stat.st_mode)
    if (
        not stat.S_ISDIR(directory_stat.st_mode)
        or secret_dir.is_symlink()
        or directory_stat.st_uid != os.getuid()
        or directory_stat.st_gid != os.getgid()
        or directory_mode not in {0o700, stat.S_ISGID | 0o700}
    ):
        raise RuntimeError("SECRET_DIRECTORY_INVALID")

    # Kubernetes sets the setgid bit on fsGroup-owned volume directories so
    # children inherit the volume group.  A private child created inside the
    # mounted emptyDir can inherit that bit even when mkdir requested 0700.
    # Accept only that one additional bit, then remove it and revalidate the
    # exact owner-only mode before secrets are copied or reused.
    if directory_mode != 0o700:
        secret_dir.chmod(0o700)
        directory_stat = secret_dir.lstat()
        if (
            not stat.S_ISDIR(directory_stat.st_mode)
            or secret_dir.is_symlink()
            or directory_stat.st_uid != os.getuid()
            or directory_stat.st_gid != os.getgid()
            or stat.S_IMODE(directory_stat.st_mode) != 0o700
        ):
            raise RuntimeError("SECRET_DIRECTORY_INVALID")

    if created:
        return

    allowed_names = {filename for _, _, filename in SECRET_BINDINGS}
    entries = list(secret_dir.iterdir())
    for entry in entries:
        entry_stat = entry.lstat()
        if (
            entry.name not in allowed_names
            or not stat.S_ISREG(entry_stat.st_mode)
            or entry.is_symlink()
            or entry_stat.st_uid != os.getuid()
            or entry_stat.st_gid != os.getgid()
            or entry_stat.st_nlink != 1
            or stat.S_IMODE(entry_stat.st_mode) != 0o600
        ):
            raise RuntimeError("SECRET_DIRECTORY_CONTENT_INVALID")
    for entry in entries:
        entry.unlink()


def prepare_secret_environment(secret_dir: Path) -> int:
    """Copy mounted secret inputs and replace them with private file paths."""

    _prepare_secret_directory(secret_dir)
    copied = 0
    for input_name, output_name, filename in SECRET_BINDINGS:
        raw_source = os.environ.get(input_name)
        if raw_source is None:
            continue
        destination = secret_dir / filename
        _copy_secret(Path(raw_source), destination)
        os.environ[output_name] = str(destination)
        os.environ.pop(input_name, None)
        copied += 1
    if copied == 0:
        raise RuntimeError("SECRET_INPUTS_MISSING")
    return copied


def main() -> int:
    secret_dir = Path("/tmp/cpdi-secrets")  # noqa: S108 - /tmp is a bounded container tmpfs
    prepare_secret_environment(secret_dir)
    if os.environ.get("CPDI_RUN_PRODUCTION_PREFLIGHT", "").casefold() in {
        "1",
        "true",
        "yes",
        "on",
    }:
        try:
            from ops.runtime.preflight import PreflightError, run_preflight
        except ModuleNotFoundError as error:
            if error.name != "ops":
                raise
            from preflight import PreflightError, run_preflight

        try:
            run_preflight()
        except PreflightError as error:
            raise RuntimeError(str(error)) from None
        os.environ.pop("CPDI_RUN_PRODUCTION_PREFLIGHT", None)
    command = sys.argv[1:]
    if command and command[0] == "--":
        command = command[1:]
    if not command:
        raise RuntimeError("SERVICE_COMMAND_MISSING")
    os.execvpe(command[0], command, os.environ)  # noqa: S606 - no shell; fixed Compose command
    return 1


if __name__ == "__main__":
    raise SystemExit(main())


__all__ = ["SECRET_BINDINGS", "prepare_secret_environment"]
