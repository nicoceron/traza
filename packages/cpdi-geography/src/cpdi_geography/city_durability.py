"""Durable local-file primitives bound to the retained geographic store's error codes.

The implementation is shared with the retained tables in ``cpdi_object_store.durable``.
"""

from pathlib import Path

from cpdi_object_store import DurableCodes, durable

CODES = DurableCodes(
    path_unsafe="GEO_REFRESH_PATH_UNSAFE",
    record_invalid="GEO_REFRESH_RECORD_INVALID",
    file_integrity="GEO_LAYER_INTEGRITY",
)


def safe_directory(path: Path, *, create=False):
    return durable.safe_directory(path, create=create, codes=CODES)


def sync_directory(path: Path):
    durable.sync_directory(path, codes=CODES)


def sync_file(path: Path):
    durable.sync_file(path, codes=CODES)


def install_bytes(path: Path, data: bytes, *, replace=False):
    durable.install_bytes(path, data, replace=replace, codes=CODES)


def read_record_bytes(path: Path, bound: int):
    return durable.read_record_bytes(path, bound, codes=CODES)
