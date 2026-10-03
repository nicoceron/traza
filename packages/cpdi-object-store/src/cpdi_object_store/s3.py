"""Lazy PyArrow S3 implementation for private Hetzner Object Storage."""

from __future__ import annotations

import hashlib
import os
import tempfile
import threading
import time
from collections.abc import Callable, Iterable
from contextlib import suppress
from datetime import UTC, datetime
from pathlib import Path
from typing import BinaryIO
from urllib.parse import urlsplit
from uuid import uuid4

import pyarrow.fs as pafs

from cpdi_config import StorageSettings
from cpdi_contracts import (
    DependencyCheck,
    DependencyUnavailable,
    HashRef,
    IntegrityFailure,
    NotFound,
    ObjectKey,
    ObjectMetadata,
    ObjectRef,
    ObjectStat,
)
from cpdi_object_store.common import (
    CHUNK_BYTES,
    fsync_directory,
    hash_file,
    iter_chunks,
    require_purgeable,
    validate_prefix,
)


class PyArrowS3ObjectStore:
    """Hetzner S3 adapter with immutable final keys and safe error boundaries."""

    def __init__(
        self,
        settings: StorageSettings,
        *,
        production: bool = True,
        staging_prefixes: tuple[str, ...] = ("staging/",),
        purgeable_prefixes: tuple[str, ...] = (),
        clock: Callable[[], datetime] | None = None,
        filesystem: pafs.S3FileSystem | None = None,
    ) -> None:
        self._settings = settings
        self._purgeable_prefixes = tuple(validate_prefix(item) for item in purgeable_prefixes)
        self._production = production
        self._staging_prefixes = tuple(validate_prefix(item) for item in staging_prefixes)
        self._clock = clock or (lambda: datetime.now(UTC))
        self._filesystem_instance = filesystem
        self._filesystem_lock = threading.Lock()
        self._write_lock = threading.Lock()

    @property
    def purgeable_prefixes(self) -> tuple[str, ...]:
        return self._purgeable_prefixes

    @property
    def storage_identity(self) -> tuple[str, ...]:
        return ("s3", str(self._settings.endpoint), self._settings.region, self._settings.bucket)

    def _filesystem(self) -> pafs.S3FileSystem:
        with self._filesystem_lock:
            if self._filesystem_instance is None:
                try:
                    access_key = self._settings.access_key_id_file.read_text(
                        encoding="utf-8"
                    ).strip()
                    secret_key = self._settings.secret_access_key_file.read_text(
                        encoding="utf-8"
                    ).strip()
                    endpoint = urlsplit(str(self._settings.endpoint))
                    self._filesystem_instance = pafs.S3FileSystem(
                        access_key=access_key,
                        secret_key=secret_key,
                        region=self._settings.region,
                        scheme=endpoint.scheme,
                        endpoint_override=endpoint.netloc,
                        background_writes=False,
                        allow_bucket_creation=False,
                        allow_bucket_deletion=False,
                    )
                except Exception:
                    raise DependencyUnavailable(
                        "object-store client initialization failed",
                        code="OBJECT_STORE_CLIENT_INIT_FAILED",
                    ) from None
            return self._filesystem_instance

    def _path(self, key: ObjectKey) -> str:
        return f"{self._settings.bucket}/{key.root}"

    def _info(self, key: ObjectKey) -> pafs.FileInfo:
        try:
            return self._filesystem().get_file_info(self._path(key))
        except Exception:
            raise DependencyUnavailable(
                "object-store metadata request failed",
                code="OBJECT_STORE_METADATA_FAILED",
            ) from None

    def _remote_hash(self, key: ObjectKey) -> tuple[HashRef, int]:
        try:
            with self._filesystem().open_input_file(self._path(key)) as reader:
                digest = hashlib.sha256()
                size = 0
                while chunk := reader.read(CHUNK_BYTES):
                    digest.update(chunk)
                    size += len(chunk)
            return HashRef(hex_digest=digest.hexdigest()), size
        except Exception:
            raise DependencyUnavailable(
                "object-store read failed",
                code="OBJECT_STORE_READ_FAILED",
            ) from None

    def _ensure_parent(self, key: ObjectKey) -> None:
        parent = self._path(key).rsplit("/", 1)[0]
        try:
            self._filesystem().create_dir(parent, recursive=True)
        except Exception:
            raise DependencyUnavailable(
                "object-store prefix creation failed",
                code="OBJECT_STORE_PREFIX_FAILED",
            ) from None

    def _metadata(self, metadata: ObjectMetadata) -> dict[str, str]:
        result = dict(metadata.custom)
        if metadata.content_type:
            result["Content-Type"] = metadata.content_type
        if metadata.cache_control:
            result["Cache-Control"] = metadata.cache_control
        if metadata.content_disposition:
            result["Content-Disposition"] = metadata.content_disposition
        return result

    def _existing_ref(
        self, key: ObjectKey, expected_hash: HashRef, expected_size: int
    ) -> ObjectRef:
        digest, size = self._remote_hash(key)
        if digest != expected_hash or size != expected_size:
            raise IntegrityFailure(
                "immutable destination contains different bytes",
                code="IMMUTABLE_OBJECT_CONFLICT",
            )
        return ObjectRef(
            bucket=self._settings.bucket,
            key=key,
            sha256=digest,
            size_bytes=size,
        )

    def put_file(
        self,
        source: Path,
        destination: ObjectKey,
        metadata: ObjectMetadata,
    ) -> ObjectRef:
        source = Path(source)
        if not source.is_file():
            raise NotFound("source artifact was not found", code="SOURCE_ARTIFACT_NOT_FOUND")
        digest, size = hash_file(source)
        with self._write_lock:
            info = self._info(destination)
            if info.type == pafs.FileType.File:
                existing = self._existing_ref(destination, digest, size)
                return existing.model_copy(update={"content_type": metadata.content_type})
            staging = ObjectKey(f"staging/puts/{uuid4().hex}")
            try:
                self._ensure_parent(staging)
                self._ensure_parent(destination)
                with (
                    source.open("rb") as reader,
                    self._filesystem().open_output_stream(
                        self._path(staging), metadata=self._metadata(metadata)
                    ) as writer,
                ):
                    for chunk in iter_chunks(reader):
                        writer.write(chunk)
                if self._info(destination).type == pafs.FileType.File:
                    return self._existing_ref(destination, digest, size)
                self._filesystem().move(self._path(staging), self._path(destination))
                return ObjectRef(
                    bucket=self._settings.bucket,
                    key=destination,
                    sha256=digest,
                    size_bytes=size,
                    content_type=metadata.content_type,
                )
            except (IntegrityFailure, DependencyUnavailable):
                raise
            except Exception:
                raise DependencyUnavailable(
                    "object-store write failed",
                    code="OBJECT_STORE_WRITE_FAILED",
                ) from None
            finally:
                with suppress(Exception):
                    if self._info(staging).type == pafs.FileType.File:
                        self._filesystem().delete_file(self._path(staging))

    def _verify_ref(self, ref: ObjectRef) -> None:
        if ref.bucket != self._settings.bucket:
            raise IntegrityFailure(
                "object bucket does not match store", code="OBJECT_IDENTITY_MISMATCH"
            )
        info = self._info(ref.key)
        if info.type != pafs.FileType.File:
            raise NotFound("object was not found", code="OBJECT_NOT_FOUND")
        if info.size != ref.size_bytes:
            raise IntegrityFailure("object size mismatch", code="OBJECT_INTEGRITY_FAILURE")

    def open_reader(self, ref: ObjectRef) -> BinaryIO:
        self._verify_ref(ref)
        temporary = tempfile.SpooledTemporaryFile(max_size=16 * 1024 * 1024, mode="w+b")
        digest = hashlib.sha256()
        size = 0
        try:
            with self._filesystem().open_input_file(self._path(ref.key)) as reader:
                while chunk := reader.read(CHUNK_BYTES):
                    temporary.write(chunk)
                    digest.update(chunk)
                    size += len(chunk)
            if digest.hexdigest() != ref.sha256.hex_digest or size != ref.size_bytes:
                raise IntegrityFailure(
                    "object hash or size mismatch", code="OBJECT_INTEGRITY_FAILURE"
                )
            temporary.seek(0)
            return temporary
        except Exception:
            temporary.close()
            raise

    def download(self, ref: ObjectRef, destination: Path) -> Path:
        self._verify_ref(ref)
        destination = Path(destination)
        destination.parent.mkdir(parents=True, exist_ok=True)
        temporary_path: Path | None = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="wb", prefix=f".{destination.name}.cpdi-", dir=destination.parent, delete=False
            ) as writer:
                temporary_path = Path(writer.name)
                digest = hashlib.sha256()
                size = 0
                with self._filesystem().open_input_file(self._path(ref.key)) as reader:
                    while chunk := reader.read(CHUNK_BYTES):
                        writer.write(chunk)
                        digest.update(chunk)
                        size += len(chunk)
                writer.flush()
                os.fsync(writer.fileno())
            if digest.hexdigest() != ref.sha256.hex_digest or size != ref.size_bytes:
                raise IntegrityFailure(
                    "download hash or size mismatch", code="DOWNLOAD_INTEGRITY_FAILURE"
                )
            os.replace(temporary_path, destination)
            temporary_path = None
            fsync_directory(destination.parent)
            return destination
        except (IntegrityFailure, NotFound, DependencyUnavailable):
            raise
        except Exception:
            raise DependencyUnavailable(
                "object-store download failed",
                code="OBJECT_STORE_DOWNLOAD_FAILED",
            ) from None
        finally:
            if temporary_path is not None:
                temporary_path.unlink(missing_ok=True)

    def exists(self, key: ObjectKey) -> bool:
        return self._info(key).type == pafs.FileType.File

    def stat(self, key: ObjectKey) -> ObjectStat:
        info = self._info(key)
        if info.type != pafs.FileType.File:
            raise NotFound("object was not found", code="OBJECT_NOT_FOUND")
        return ObjectStat(
            bucket=self._settings.bucket,
            key=key,
            size_bytes=info.size,
            last_modified=info.mtime,
        )

    def list_prefix(self, prefix: str, *, limit: int = 1000) -> Iterable[ObjectStat]:
        prefix = validate_prefix(prefix)
        if self._production and prefix in {"", "/"}:
            raise ValueError("UNBOUNDED_ROOT_LIST_FORBIDDEN")
        if limit < 1 or limit > 10_000:
            raise ValueError("OBJECT_LIST_LIMIT_INVALID")
        selector = pafs.FileSelector(
            f"{self._settings.bucket}/{prefix.rstrip('/')}",
            recursive=True,
            allow_not_found=True,
        )
        try:
            infos = self._filesystem().get_file_info(selector)
        except Exception:
            raise DependencyUnavailable(
                "object-store listing failed",
                code="OBJECT_STORE_LIST_FAILED",
            ) from None
        prefix_length = len(self._settings.bucket) + 1
        files = sorted(
            (info for info in infos if info.type == pafs.FileType.File),
            key=lambda item: item.path,
        )[:limit]
        return [
            ObjectStat(
                bucket=self._settings.bucket,
                key=ObjectKey(info.path[prefix_length:]),
                size_bytes=info.size,
                last_modified=info.mtime,
            )
            for info in files
        ]

    def delete_staging(self, prefix: str) -> int:
        prefix = validate_prefix(prefix)
        if not any(prefix.startswith(allowed) for allowed in self._staging_prefixes):
            raise ValueError("NON_STAGING_DELETE_FORBIDDEN")
        stats = list(self.list_prefix(prefix, limit=10_000))
        try:
            for item in stats:
                self._filesystem().delete_file(self._path(item.key))
        except Exception:
            raise DependencyUnavailable(
                "staging cleanup failed",
                code="OBJECT_STORE_STAGING_DELETE_FAILED",
            ) from None
        return len(stats)

    def delete_object(self, ref: ObjectRef) -> bool:
        """Delete exactly the referenced bytes under a declared purge prefix."""
        require_purgeable(ref.key, self._purgeable_prefixes)
        if ref.bucket != self._settings.bucket:
            raise IntegrityFailure(
                "object bucket does not match store", code="OBJECT_IDENTITY_MISMATCH"
            )
        with self._write_lock:
            if self._info(ref.key).type != pafs.FileType.File:
                return False
            digest, size = self._remote_hash(ref.key)
            if digest != ref.sha256 or size != ref.size_bytes:
                raise IntegrityFailure(
                    "purge target contains different bytes", code="OBJECT_INTEGRITY_FAILURE"
                )
            try:
                self._filesystem().delete_file(self._path(ref.key))
            except Exception:
                raise DependencyUnavailable(
                    "object purge failed", code="OBJECT_STORE_PURGE_FAILED"
                ) from None
            return True

    def check(self) -> DependencyCheck:
        started = time.monotonic()
        try:
            self._filesystem().get_file_info(self._settings.bucket)
            status = "ok"
            safe_code = None
        except Exception:
            status = "unavailable"
            safe_code = "OBJECT_STORE_UNAVAILABLE"
        return DependencyCheck(
            name="object-store-s3",
            status=status,
            latency_ms=max(0, int((time.monotonic() - started) * 1000)),
            safe_code=safe_code,
            checked_at=self._clock(),
        )
