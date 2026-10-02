"""Strict local durability primitives owned by the retained geographic store."""

import os
import stat
import sys
import tempfile
from pathlib import Path

from cpdi_contracts import IntegrityFailure


def safe_directory(path: Path, *, create=False):
    if not path.is_absolute() or path != path.resolve():
        raise IntegrityFailure("Geo path is not canonical.", code="GEO_REFRESH_PATH_UNSAFE")
    if create and not path.exists():
        safe_directory(path.parent, create=True)
        path.mkdir()
        sync_directory(path.parent)
    if not stat.S_ISDIR(path.lstat().st_mode):
        raise IntegrityFailure("Geo path is not a directory.", code="GEO_REFRESH_PATH_UNSAFE")
    return path


def sync_directory(path: Path):
    safe_directory(path)
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def sync_file(path: Path):
    safe_directory(path.parent)
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise IntegrityFailure("Geo file is not regular.", code="GEO_REFRESH_PATH_UNSAFE")
        os.fsync(fd)
    finally:
        os.close(fd)


def install_bytes(path: Path, data: bytes, *, replace=False):
    safe_directory(path.parent, create=True)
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
        sync_directory(path.parent)
    finally:
        failure = sys.exception()
        try:
            temporary.unlink(missing_ok=True)
            # Receipt installation uses a hardlink. Make removal of the private
            # name durable too, so it cannot reappear as an ambiguous journal file.
            sync_directory(path.parent)
        except Exception:
            if failure is None:
                raise


def read_record_bytes(path: Path, bound: int):
    safe_directory(path.parent)
    descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    with os.fdopen(descriptor, "rb") as stream:
        before = os.fstat(stream.fileno())
        if not stat.S_ISREG(before.st_mode) or before.st_size > bound:
            raise IntegrityFailure(
                "Geo receipt exceeds its bound.", code="GEO_REFRESH_RECORD_INVALID"
            )
        value = stream.read(bound + 1)
        after = os.fstat(stream.fileno())

        def stamp(item):
            return (item.st_dev, item.st_ino, item.st_size, item.st_mtime_ns, item.st_ctime_ns)

        if (
            stamp(before) != stamp(after)
            or stamp(path.lstat()) != stamp(after)
            or len(value) != before.st_size
        ):
            raise IntegrityFailure("Geo receipt changed.", code="GEO_REFRESH_RECORD_INVALID")
        safe_directory(path.parent)
        return value
