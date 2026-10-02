"""Immutable local-filesystem implementation of the ObjectStore contract."""

from __future__ import annotations

import os
import tempfile
import time
from collections.abc import Callable, Iterable
from datetime import UTC, datetime
from pathlib import Path
from typing import BinaryIO

from cpdi_contracts import (
    DependencyCheck,
    HashRef,
    IntegrityFailure,
    NotFound,
    ObjectKey,
    ObjectMetadata,
    ObjectRef,
    ObjectStat,
)
from cpdi_object_store.common import (
    fsync_directory,
    hash_file,
    iter_chunks,
    require_purgeable,
    safe_local_path,
    validate_prefix,
)


class LocalFilesystemObjectStore:
    """Filesystem-backed immutable store used in local and contract tests."""

    def __init__(
        self,
        root: Path,
        *,
        bucket: str = "local",
        production: bool = False,
        staging_prefixes: tuple[str, ...] = ("staging/",),
        purgeable_prefixes: tuple[str, ...] = (),
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._root = Path(root).resolve(strict=False)
        self._purgeable_prefixes = tuple(validate_prefix(item) for item in purgeable_prefixes)
        self._bucket = bucket
        self._production = production
        self._staging_prefixes = tuple(validate_prefix(item) for item in staging_prefixes)
        self._clock = clock or (lambda: datetime.now(UTC))
        self._bucket_root = self._root / bucket
        self._bucket_root.mkdir(parents=True, exist_ok=True)
        self._bucket_root = self._bucket_root.resolve(strict=True)

    @property
    def purgeable_prefixes(self) -> tuple[str, ...]:
        return self._purgeable_prefixes

    @property
    def storage_identity(self) -> tuple[str, ...]:
        return ("local", str(self._bucket_root))

    def _path(self, key: ObjectKey) -> Path:
        return safe_local_path(self._bucket_root, key)

    def _ref(
        self,
        key: ObjectKey,
        digest: HashRef,
        size: int,
        metadata: ObjectMetadata | None = None,
    ) -> ObjectRef:
        return ObjectRef(
            bucket=self._bucket,
            key=key,
            sha256=digest,
            size_bytes=size,
            content_type=metadata.content_type if metadata else None,
        )

    def _verify_existing(
        self, key: ObjectKey, expected_hash: HashRef, expected_size: int
    ) -> ObjectRef:
        target = self._path(key)
        if not target.is_file() or target.is_symlink():
            raise IntegrityFailure(
                "immutable destination is not a regular object",
                code="IMMUTABLE_OBJECT_CONFLICT",
            )
        digest, size = hash_file(target)
        if digest != expected_hash or size != expected_size:
            raise IntegrityFailure(
                "immutable destination contains different bytes",
                code="IMMUTABLE_OBJECT_CONFLICT",
            )
        return self._ref(key, digest, size)

    def put_file(
        self,
        source: Path,
        destination: ObjectKey,
        metadata: ObjectMetadata,
    ) -> ObjectRef:
        source = Path(source)
        if not source.is_file():
            raise NotFound("source artifact was not found", code="SOURCE_ARTIFACT_NOT_FOUND")
        target = self._path(destination)
        target.parent.mkdir(parents=True, exist_ok=True)
        target = self._path(destination)
        if target.exists() or target.is_symlink():
            digest, size = hash_file(source)
            existing = self._verify_existing(destination, digest, size)
            return existing.model_copy(update={"content_type": metadata.content_type})

        temporary_path: Path | None = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="wb", prefix=".cpdi-staging-", dir=target.parent, delete=False
            ) as writer:
                temporary_path = Path(writer.name)
                with source.open("rb") as reader:
                    for chunk in iter_chunks(reader):
                        writer.write(chunk)
                writer.flush()
                os.fsync(writer.fileno())
            digest, size = hash_file(temporary_path)
            try:
                os.link(temporary_path, target)
                fsync_directory(target.parent)
            except FileExistsError:
                existing = self._verify_existing(destination, digest, size)
                return existing.model_copy(update={"content_type": metadata.content_type})
            return self._ref(destination, digest, size, metadata)
        finally:
            if temporary_path is not None:
                temporary_path.unlink(missing_ok=True)

    def _verify_ref(self, ref: ObjectRef) -> Path:
        if ref.bucket != self._bucket:
            raise IntegrityFailure(
                "object bucket does not match store", code="OBJECT_IDENTITY_MISMATCH"
            )
        target = self._path(ref.key)
        if not target.is_file() or target.is_symlink():
            raise NotFound("object was not found", code="OBJECT_NOT_FOUND")
        digest, size = hash_file(target)
        if digest != ref.sha256 or size != ref.size_bytes:
            raise IntegrityFailure("object hash or size mismatch", code="OBJECT_INTEGRITY_FAILURE")
        return target

    def open_reader(self, ref: ObjectRef) -> BinaryIO:
        return self._verify_ref(ref).open("rb")

    def download(self, ref: ObjectRef, destination: Path) -> Path:
        source = self._verify_ref(ref)
        destination = Path(destination)
        destination.parent.mkdir(parents=True, exist_ok=True)
        temporary_path: Path | None = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="wb", prefix=f".{destination.name}.cpdi-", dir=destination.parent, delete=False
            ) as writer:
                temporary_path = Path(writer.name)
                with source.open("rb") as reader:
                    for chunk in iter_chunks(reader):
                        writer.write(chunk)
                writer.flush()
                os.fsync(writer.fileno())
            digest, size = hash_file(temporary_path)
            if digest != ref.sha256 or size != ref.size_bytes:
                raise IntegrityFailure(
                    "download hash or size mismatch", code="DOWNLOAD_INTEGRITY_FAILURE"
                )
            os.replace(temporary_path, destination)
            temporary_path = None
            fsync_directory(destination.parent)
            return destination
        finally:
            if temporary_path is not None:
                temporary_path.unlink(missing_ok=True)

    def exists(self, key: ObjectKey) -> bool:
        target = self._path(key)
        return target.is_file() and not target.is_symlink()

    def stat(self, key: ObjectKey) -> ObjectStat:
        target = self._path(key)
        if not target.is_file() or target.is_symlink():
            raise NotFound("object was not found", code="OBJECT_NOT_FOUND")
        file_stat = target.stat()
        digest, size = hash_file(target)
        return ObjectStat(
            bucket=self._bucket,
            key=key,
            size_bytes=size,
            last_modified=datetime.fromtimestamp(file_stat.st_mtime, UTC),
            sha256=digest,
        )

    def list_prefix(self, prefix: str, *, limit: int = 1000) -> Iterable[ObjectStat]:
        prefix = validate_prefix(prefix)
        if self._production and prefix in {"", "/"}:
            raise ValueError("UNBOUNDED_ROOT_LIST_FORBIDDEN")
        if limit < 1 or limit > 10_000:
            raise ValueError("OBJECT_LIST_LIMIT_INVALID")
        base = self._path(ObjectKey(prefix.rstrip("/") or prefix))
        if base.is_file():
            candidates = [base]
        elif base.is_dir():
            candidates = [path for path in base.rglob("*") if path.is_file()]
        else:
            return []
        results: list[ObjectStat] = []
        for path in sorted(
            candidates, key=lambda item: item.relative_to(self._bucket_root).as_posix()
        ):
            if path.name.startswith(".cpdi-staging-") or path.is_symlink():
                continue
            key = ObjectKey(path.relative_to(self._bucket_root).as_posix())
            results.append(self.stat(key))
            if len(results) >= limit:
                break
        return results

    def delete_staging(self, prefix: str) -> int:
        prefix = validate_prefix(prefix)
        if not any(prefix.startswith(allowed) for allowed in self._staging_prefixes):
            raise ValueError("NON_STAGING_DELETE_FORBIDDEN")
        base = self._path(ObjectKey(prefix.rstrip("/") or prefix))
        if not base.exists():
            return 0
        candidates = (
            [base] if base.is_file() else [path for path in base.rglob("*") if path.is_file()]
        )
        deleted = 0
        for path in candidates:
            if path.is_symlink():
                raise IntegrityFailure(
                    "staging path contains a symlink", code="STAGING_PATH_UNSAFE"
                )
            path.unlink()
            deleted += 1
        if base.is_dir():
            for directory in sorted(
                (path for path in base.rglob("*") if path.is_dir()),
                key=lambda item: len(item.parts),
                reverse=True,
            ):
                directory.rmdir()
            base.rmdir()
        fsync_directory(base.parent)
        return deleted

    def delete_object(self, ref: ObjectRef) -> bool:
        """Delete exactly the referenced bytes under a declared purge prefix.

        Returns False when the object is already absent. Different bytes at the key
        are an integrity failure and are never deleted.
        """
        require_purgeable(ref.key, self._purgeable_prefixes)
        if ref.bucket != self._bucket:
            raise IntegrityFailure(
                "object bucket does not match store", code="OBJECT_IDENTITY_MISMATCH"
            )
        target = self._path(ref.key)
        if target.is_symlink():
            raise IntegrityFailure("purge target is not a regular object", code="PURGE_UNSAFE")
        if not target.exists():
            return False
        digest, size = hash_file(target)
        if digest != ref.sha256 or size != ref.size_bytes:
            raise IntegrityFailure(
                "purge target contains different bytes", code="OBJECT_INTEGRITY_FAILURE"
            )
        target.unlink()
        fsync_directory(target.parent)
        return True

    def check(self) -> DependencyCheck:
        started = time.monotonic()
        try:
            healthy = self._bucket_root.is_dir() and os.access(self._bucket_root, os.R_OK | os.W_OK)
            status = "ok" if healthy else "unavailable"
            safe_code = None if healthy else "OBJECT_STORE_UNAVAILABLE"
        except OSError:
            status = "unavailable"
            safe_code = "OBJECT_STORE_UNAVAILABLE"
        return DependencyCheck(
            name="object-store-local",
            status=status,
            latency_ms=max(0, int((time.monotonic() - started) * 1000)),
            safe_code=safe_code,
            checked_at=self._clock(),
        )
