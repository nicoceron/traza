"""Report namespace exclusion and exact-object removal, never lifecycle authority."""

import fcntl
import hashlib
import os
import stat
from contextlib import contextmanager
from pathlib import Path

from cpdi_contracts import Conflict, DependencyUnavailable, IntegrityFailure
from cpdi_object_store.keys import report_artifact_key
from cpdi_object_store.local import LocalFilesystemObjectStore
from cpdi_object_store.s3 import PyArrowS3ObjectStore


def _directory(path):
    path = Path(path)
    if not path.is_absolute() or path != path.resolve() or not path.is_dir():
        raise DependencyUnavailable(
            "Shared report fence is unavailable.", code="REPORT_FENCE_UNAVAILABLE"
        )
    return path


class ReportPublicationFence:
    """Permanent flock files under the exact P05 database's configured shared volume.

    The caller supplies the canonical path; P03 neither imports nor opens P05.
    Every publisher/remover must use this owner. Lock files are never deleted.
    """

    def __init__(self, root: Path):
        self.root = Path(root)
        _directory(self.root.parent)
        if self.root != self.root.resolve():
            raise DependencyUnavailable(
                "Report fence path is not canonical.", code="REPORT_FENCE_UNAVAILABLE"
            )
        try:
            self.root.mkdir(mode=0o700)
            fd = os.open(self.root.parent, os.O_RDONLY | os.O_NOFOLLOW)
            try:
                os.fsync(fd)
            finally:
                os.close(fd)
        except FileExistsError:
            pass
        _directory(self.root)
        current = self.root.stat()
        self._identity = (current.st_dev, current.st_ino)

    def _check_root(self):
        current = _directory(self.root).stat()
        if (current.st_dev, current.st_ino) != self._identity:
            raise IntegrityFailure(
                "Report fence directory changed.", code="REPORT_FENCE_UNAVAILABLE"
            )

    @contextmanager
    def hold(self, report_ids):
        ids = sorted(set(report_ids))
        if not ids or len(ids) > 21 or any(not isinstance(i, str) or len(i) > 160 for i in ids):
            raise IntegrityFailure("Report fence scope is invalid.", code="REPORT_FENCE_SCOPE")
        held = []
        try:
            self._check_root()
            for report_id in ids:
                name = hashlib.sha256(report_id.encode()).hexdigest() + ".lock"
                path = self.root / name
                try:
                    fd = os.open(path, os.O_RDWR | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
                    created = True
                except FileExistsError:
                    fd = os.open(path, os.O_RDWR | os.O_NOFOLLOW)
                    created = False
                held.append((fd, path))
                descriptor = os.fstat(fd)
                if not stat.S_ISREG(descriptor.st_mode) or descriptor.st_nlink != 1:
                    raise IntegrityFailure(
                        "Report lock identity is unsafe.", code="REPORT_FENCE_UNAVAILABLE"
                    )
                if created:
                    os.fsync(fd)
                    directory = os.open(self.root, os.O_RDONLY | os.O_NOFOLLOW)
                    try:
                        os.fsync(directory)
                    finally:
                        os.close(directory)
                try:
                    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError:
                    raise Conflict(
                        "A report publication or removal is active.", code="REPORT_PUBLICATION_BUSY"
                    ) from None
                current = path.lstat()
                if (current.st_dev, current.st_ino) != (descriptor.st_dev, descriptor.st_ino):
                    raise IntegrityFailure(
                        "Report lock identity changed.", code="REPORT_FENCE_UNAVAILABLE"
                    )
            self._check_root()
            yield
        finally:
            for fd, _ in reversed(held):
                os.close(fd)


class ReportArtifactPurgeStore:
    """Bounded supported report keys only, over an explicitly purge-enabled P03 store."""

    def __init__(self, store):
        if not isinstance(store, (LocalFilesystemObjectStore, PyArrowS3ObjectStore)) or (
            store.purgeable_prefixes != ("reports/",)
        ):
            raise DependencyUnavailable(
                "Exact report purge storage is unavailable.", code="REPORT_RETENTION_UNAVAILABLE"
            )
        self.store = store

    def require_same_store(self, serving_store):
        if not isinstance(serving_store, (LocalFilesystemObjectStore, PyArrowS3ObjectStore)) or (
            self.store.storage_identity != serving_store.storage_identity
        ):
            raise DependencyUnavailable(
                "Report removal and publication stores differ.",
                code="REPORT_RETENTION_UNAVAILABLE",
            )

    @staticmethod
    def validate(report_id, artifact):
        if artifact.kind not in {"input_json", "evidence_json", "html", "pdf"} or (
            artifact.object.key
            != report_artifact_key(report_id, artifact.kind, artifact.artifact_hash)
            or artifact.object.sha256 != artifact.artifact_hash
        ):
            raise IntegrityFailure(
                "Report artifact ownership differs.", code="REPORT_PURGE_OBJECT_BINDING"
            )
        return artifact.object

    def inventory(self, report_id, artifacts):
        expected = {str(self.validate(report_id, item).key): item.object for item in artifacts}
        if len(expected) != 4 or len({item.kind for item in artifacts}) != 4:
            raise IntegrityFailure(
                "A complete report artifact set is required.", code="REPORT_PURGE_INVENTORY"
            )
        actual = list(self.store.list_prefix(f"reports/{report_id}/", limit=5))
        if {str(item.key) for item in actual} != set(expected) or len(actual) != 4:
            raise IntegrityFailure(
                "Report namespace is incomplete or has additional objects.",
                code="REPORT_PURGE_INVENTORY",
            )
        for ref in expected.values():
            with self.store.open_reader(ref) as reader:
                digest, size = hashlib.sha256(), 0
                while chunk := reader.read(1024 * 1024):
                    size += len(chunk)
                    if size > ref.size_bytes:
                        raise IntegrityFailure(
                            "Report artifact exceeds its bound.", code="REPORT_PURGE_INVENTORY"
                        )
                    digest.update(chunk)
            if size != ref.size_bytes or digest.hexdigest() != ref.sha256.hex_digest:
                raise IntegrityFailure("Report artifact differs.", code="REPORT_PURGE_INVENTORY")

    def purge(self, report_id, artifact):
        ref = self.validate(report_id, artifact)
        deleted = self.store.delete_object(ref)
        if self.store.exists(ref.key):
            raise IntegrityFailure(
                "Report object absence was not confirmed.", code="REPORT_PURGE_NOT_CONFIRMED"
            )
        return "deleted" if deleted else "already_absent"
