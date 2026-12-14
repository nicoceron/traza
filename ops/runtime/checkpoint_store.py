"""Immutable report and document namespaces backed by private R2 objects."""

from __future__ import annotations

import fcntl
import os
import shutil
from pathlib import Path

from cpdi_contracts import DependencyUnavailable
from cpdi_object_store import (
    TENANT_DOCUMENT_PREFIX,
    LocalFilesystemObjectStore,
    ReportArtifactPurgeStore,
    TenantDocumentStore,
)


class CheckpointStore(LocalFilesystemObjectStore):
    """P03 atomic immutable writes with a shared capacity fence for the two API listeners."""

    def __init__(self, root: Path, bucket: str, prefix: str, *, purge: bool = False):
        if root.is_symlink() or root.resolve() != root or root.stat().st_mode & 0o077:
            raise RuntimeError("TRAZA_PRIVATE_STORAGE_REQUIRED")
        super().__init__(
            root, bucket=bucket, production=True, purgeable_prefixes=(prefix,) if purge else ()
        )
        self.prefix = prefix

    def put_file(self, source, destination, metadata):
        if not destination.root.startswith(self.prefix):
            raise DependencyUnavailable("Wrong storage namespace.", code="OBJECT_SCOPE_INVALID")
        work = self._root.parent
        with (work / ".storage.lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            if not self._path(destination).exists():
                # Protect the host and its other services, regardless of tenant count.
                if shutil.disk_usage(work).free - Path(source).stat().st_size < 2 * 1024**3:
                    raise DependencyUnavailable(
                        "Private storage needs operator attention.", code="PRIVATE_STORAGE_FULL"
                    )
            return super().put_file(source, destination, metadata)


def stores(work: Path):
    if os.environ.get("TRAZA_MANAGED_CHECKPOINT") != "1":
        raise RuntimeError("TRAZA_DURABLE_STORAGE_REQUIRED")
    if work != Path(os.environ["TRAZA_RUNTIME_ROOT"]) / "work":
        raise RuntimeError("TRAZA_CHECKPOINT_ROOT_INVALID")
    reports = work / "object-store"
    return (
        CheckpointStore(reports, "traza-reports", "reports/"),
        ReportArtifactPurgeStore(CheckpointStore(reports, "traza-reports", "reports/", purge=True)),
        TenantDocumentStore(
            CheckpointStore(
                work / "tenant-documents", "traza-private", TENANT_DOCUMENT_PREFIX, purge=True
            ),
            bucket="traza-private",
        ),
    )
