"""Strict local durability and integrity primitives for retained revision stores.

Shared by the retained geographic layers and the retained tables: canonical
directories, fsync of files and directories, receipt installation by hardlink
or atomic replace, bounded stable reads, and stable streaming SHA-256 of
regular files. Each caller binds its own public error codes through
``DurableCodes``, so a failure keeps the code its domain documents.
"""

from __future__ import annotations

import hashlib
import os
import stat
import sys
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path

from cpdi_contracts import IntegrityFailure

FileIdentity = tuple[int, int, int, int, int]


@dataclass(frozen=True, slots=True)
class DurableCodes:
    path_unsafe: str = "RETAINED_PATH_UNSAFE"
    record_invalid: str = "RETAINED_RECORD_INVALID"
    file_integrity: str = "RETAINED_FILE_INTEGRITY"


DEFAULT_CODES = DurableCodes()


def safe_directory(
    path: Path, *, create: bool = False, codes: DurableCodes = DEFAULT_CODES
) -> Path:
    if not path.is_absolute() or path != path.resolve():
        raise IntegrityFailure("Retained path is not canonical.", code=codes.path_unsafe)
    if create and not path.exists():
        safe_directory(path.parent, create=True, codes=codes)
        path.mkdir()
        sync_directory(path.parent, codes=codes)
    if not stat.S_ISDIR(path.lstat().st_mode):
        raise IntegrityFailure("Retained path is not a directory.", code=codes.path_unsafe)
    return path


def sync_directory(path: Path, *, codes: DurableCodes = DEFAULT_CODES) -> None:
    safe_directory(path, codes=codes)
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def sync_file(path: Path, *, codes: DurableCodes = DEFAULT_CODES) -> None:
    safe_directory(path.parent, codes=codes)
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise IntegrityFailure("Retained file is not regular.", code=codes.path_unsafe)
        os.fsync(fd)
    finally:
        os.close(fd)


def install_bytes(
    path: Path, data: bytes, *, replace: bool = False, codes: DurableCodes = DEFAULT_CODES
) -> None:
    """Write a complete file durably: exclusive hardlink, or atomic replace."""

    safe_directory(path.parent, create=True, codes=codes)
    descriptor, name = tempfile.mkstemp(prefix=".refresh-write-", dir=path.parent)
    temporary = Path(name)
    try:
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        if replace:
            os.replace(temporary, path)
        else:
            os.link(temporary, path, follow_symlinks=False)
        sync_directory(path.parent, codes=codes)
    finally:
        failure = sys.exception()
        try:
            temporary.unlink(missing_ok=True)
            # Receipt installation uses a hardlink. Make removal of the private
            # name durable too, so it cannot reappear as an ambiguous journal file.
            sync_directory(path.parent, codes=codes)
        except Exception:
            if failure is None:
                raise


def read_record_bytes(path: Path, bound: int, *, codes: DurableCodes = DEFAULT_CODES) -> bytes:
    """Read a small regular file that must not change while it is read."""

    safe_directory(path.parent, codes=codes)
    descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    with os.fdopen(descriptor, "rb") as stream:
        before = os.fstat(stream.fileno())
        if not stat.S_ISREG(before.st_mode) or before.st_size > bound:
            raise IntegrityFailure("Retained record exceeds its bound.", code=codes.record_invalid)
        value = stream.read(bound + 1)
        after = os.fstat(stream.fileno())

        def stamp(item: os.stat_result) -> FileIdentity:
            return (item.st_dev, item.st_ino, item.st_size, item.st_mtime_ns, item.st_ctime_ns)

        if (
            stamp(before) != stamp(after)
            or stamp(path.lstat()) != stamp(after)
            or len(value) != before.st_size
        ):
            raise IntegrityFailure("Retained record changed.", code=codes.record_invalid)
        safe_directory(path.parent, codes=codes)
        return value


def file_identity(path: Path, *, codes: DurableCodes = DEFAULT_CODES) -> FileIdentity:
    """Device, inode, size and timestamps of a regular file at its canonical path."""

    try:
        # A no-follow leaf open alone still follows linked parent directories.
        if path.absolute() != path.resolve(strict=True):
            raise OSError("noncanonical retained path")
        value = path.lstat()
        if not stat.S_ISREG(value.st_mode):
            raise OSError("not regular")
        return (value.st_dev, value.st_ino, value.st_size, value.st_mtime_ns, value.st_ctime_ns)
    except OSError:
        raise IntegrityFailure("Retained file is unavailable.", code=codes.file_integrity) from None


def verified_digest(
    path: Path,
    expected_bytes: int,
    deadline: float | None = None,
    *,
    codes: DurableCodes = DEFAULT_CODES,
) -> tuple[str, FileIdentity]:
    """Stream SHA-256 of a file that keeps one identity before, during and after reading."""

    before = file_identity(path, codes=codes)
    if before[2] != expected_bytes:
        raise IntegrityFailure("Retained file size differs.", code=codes.file_integrity)
    digest = hashlib.sha256()
    try:
        descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
        with os.fdopen(descriptor, "rb") as stream:
            opened = os.fstat(stream.fileno())
            if (
                opened.st_dev,
                opened.st_ino,
                opened.st_size,
                opened.st_mtime_ns,
                opened.st_ctime_ns,
            ) != before:
                raise OSError("changed before read")
            for chunk in iter(lambda: stream.read(1 << 20), b""):
                if deadline is not None and time.monotonic() >= deadline:
                    raise TimeoutError("RETAINED_INTEGRITY_PROOF_DEADLINE")
                digest.update(chunk)
            after = os.fstat(stream.fileno())
            if (
                after.st_dev,
                after.st_ino,
                after.st_size,
                after.st_mtime_ns,
                after.st_ctime_ns,
            ) != before:
                raise OSError("changed during read")
    except TimeoutError:
        raise
    except OSError:
        raise IntegrityFailure("Retained file read failed.", code=codes.file_integrity) from None
    if file_identity(path, codes=codes) != before:
        raise IntegrityFailure("Retained file changed.", code=codes.file_integrity)
    return digest.hexdigest(), before
