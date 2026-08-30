"""Deterministic snapshot archives and immutable local search cache."""

from __future__ import annotations

import os
import re
import shutil
import tarfile
import tempfile
from contextlib import suppress
from pathlib import Path, PurePosixPath
from typing import Any

import pyarrow as pa

from cpdi_contracts import (
    Conflict,
    HashRef,
    IntegrityFailure,
    ObjectKey,
    ObjectRef,
    RunContext,
    SearchIndexManifest,
)
from cpdi_search.common import (
    hash_file,
    hash_json,
    read_json,
    tree_hash,
    validate_identifier,
    write_canonical_json,
)
from cpdi_search.lance_runtime import lance
from cpdi_search.models import (
    SearchBuildPolicy,
    SearchCacheEntry,
    SearchPublication,
    SearchSnapshotMetadata,
)

ARCHIVE_NAME = "snapshot.tar.zst"
PUBLICATION_MANIFEST_NAME = "manifest.json"
CACHE_MANIFEST_NAME = ".cpdi-search-cache.json"
SNAPSHOT_METADATA_NAME = "snapshot-meta.json"
DATASET_DIRECTORY_NAME = "dataset.lance"
CONTENT_PREFIX_RE = re.compile(r"(?:^|/)sha256-([0-9a-f]{64})/$")


def lance_schema_hash(schema: pa.Schema) -> HashRef:
    return hash_json({"arrow_schema": schema.to_string(show_field_metadata=True)})


def _tar_info(name: str, *, directory: bool, size: int = 0) -> tarfile.TarInfo:
    info = tarfile.TarInfo(name=name + ("/" if directory and not name.endswith("/") else ""))
    info.type = tarfile.DIRTYPE if directory else tarfile.REGTYPE
    info.size = 0 if directory else size
    info.mode = 0o755 if directory else 0o644
    info.uid = 0
    info.gid = 0
    info.uname = ""
    info.gname = ""
    info.mtime = 0
    return info


def create_deterministic_archive(source: Path, destination: Path) -> ObjectRef:
    """Create a stable tar stream and compress it with deterministic Zstandard."""

    source = Path(source).resolve(strict=True)
    destination = Path(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    tar_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            prefix=".snapshot-", suffix=".tar", dir=destination.parent, delete=False
        ) as temporary:
            tar_path = Path(temporary.name)
        with tarfile.open(tar_path, mode="w", format=tarfile.GNU_FORMAT) as archive:
            archive.addfile(_tar_info("snapshot", directory=True))
            for path in sorted(
                source.rglob("*"), key=lambda item: item.relative_to(source).as_posix()
            ):
                if path.is_symlink():
                    raise IntegrityFailure(
                        "Search snapshot contains a symbolic link.",
                        code="SEARCH_SNAPSHOT_UNSAFE",
                    )
                relative = path.relative_to(source).as_posix()
                name = f"snapshot/{relative}"
                if path.is_dir():
                    archive.addfile(_tar_info(name, directory=True))
                elif path.is_file():
                    with path.open("rb") as reader:
                        info = _tar_info(
                            name,
                            directory=False,
                            size=path.stat().st_size,
                        )
                        archive.addfile(info, reader)
                else:
                    raise IntegrityFailure(
                        "Search snapshot contains an unsupported member.",
                        code="SEARCH_SNAPSHOT_UNSAFE",
                    )
        with (
            tar_path.open("rb") as reader,
            pa.output_stream(destination, compression="zstd") as out,
        ):
            while block := reader.read(1024 * 1024):
                out.write(block)
        digest, size = hash_file(destination)
        return ObjectRef(
            bucket="local-build",
            key=ObjectKey(ARCHIVE_NAME),
            sha256=digest,
            size_bytes=size,
            content_type="application/zstd",
        )
    finally:
        if tar_path is not None:
            tar_path.unlink(missing_ok=True)


def _safe_member_path(member: tarfile.TarInfo) -> PurePosixPath:
    path = PurePosixPath(member.name)
    if path.is_absolute() or ".." in path.parts or not path.parts or path.parts[0] != "snapshot":
        raise IntegrityFailure(
            "Search archive contains an unsafe path.", code="SEARCH_ARCHIVE_UNSAFE"
        )
    if member.issym() or member.islnk() or not (member.isdir() or member.isfile()):
        raise IntegrityFailure(
            "Search archive contains an unsupported member.", code="SEARCH_ARCHIVE_UNSAFE"
        )
    return path


def extract_deterministic_archive(
    archive_path: Path,
    destination: Path,
    *,
    maximum_expanded_bytes: int,
) -> Path:
    destination = Path(destination)
    destination.mkdir(parents=True, exist_ok=False)
    tar_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            prefix=".snapshot-expand-", suffix=".tar", dir=destination.parent, delete=False
        ) as temporary:
            tar_path = Path(temporary.name)
            with pa.input_stream(archive_path, compression="zstd") as source:
                total = 0
                while block := source.read(1024 * 1024):
                    total += len(block)
                    if total > maximum_expanded_bytes:
                        raise IntegrityFailure(
                            "Search archive exceeds the extraction limit.",
                            code="SEARCH_ARCHIVE_TOO_LARGE",
                        )
                    temporary.write(block)
                temporary.flush()
                os.fsync(temporary.fileno())

        with tarfile.open(tar_path, mode="r:") as archive:
            members = archive.getmembers()
            expanded = sum(member.size for member in members if member.isfile())
            if expanded > maximum_expanded_bytes:
                raise IntegrityFailure(
                    "Search archive exceeds the extraction limit.",
                    code="SEARCH_ARCHIVE_TOO_LARGE",
                )
            safe_members = [(_safe_member_path(member), member) for member in members]
            for path, member in safe_members:
                target = destination.joinpath(*path.parts)
                if member.isdir():
                    target.mkdir(parents=True, exist_ok=True)
                    continue
                target.parent.mkdir(parents=True, exist_ok=True)
                reader = archive.extractfile(member)
                if reader is None:
                    raise IntegrityFailure(
                        "Search archive member is unreadable.", code="SEARCH_ARCHIVE_INVALID"
                    )
                with reader, target.open("xb") as writer:
                    shutil.copyfileobj(reader, writer, length=1024 * 1024)
        return destination / "snapshot"
    except Exception:
        with suppress(Exception):
            shutil.rmtree(destination)
        raise
    finally:
        if tar_path is not None:
            tar_path.unlink(missing_ok=True)


def content_addressed_prefix(base_prefix: str, archive_hash: HashRef) -> str:
    base = base_prefix.rstrip("/") + "/"
    return f"{base}sha256-{archive_hash.hex_digest}/"


def archive_hash_from_prefix(prefix: str) -> HashRef:
    match = CONTENT_PREFIX_RE.search(prefix)
    if match is None:
        raise IntegrityFailure(
            "Search object prefix is not content addressed.",
            code="SEARCH_OBJECT_PREFIX_INVALID",
        )
    return HashRef(hex_digest=match.group(1))


def archive_key(prefix: str) -> ObjectKey:
    return ObjectKey(prefix.rstrip("/") + f"/{ARCHIVE_NAME}")


def publication_manifest_key(prefix: str) -> ObjectKey:
    return ObjectKey(prefix.rstrip("/") + f"/{PUBLICATION_MANIFEST_NAME}")


def validate_publication(publication: SearchPublication) -> None:
    actual = hash_json(publication.signing_payload())
    if actual != publication.manifest.manifest_hash:
        raise IntegrityFailure(
            "Search publication manifest hash does not match.",
            code="SEARCH_MANIFEST_HASH_MISMATCH",
        )
    prefix_hash = archive_hash_from_prefix(publication.manifest.object_prefix)
    if prefix_hash != publication.archive_ref.sha256:
        raise IntegrityFailure(
            "Search archive path does not match its content hash.",
            code="SEARCH_ARCHIVE_IDENTITY_MISMATCH",
        )
    if publication.archive_ref.key != archive_key(publication.manifest.object_prefix):
        raise IntegrityFailure(
            "Search archive key does not match the publication prefix.",
            code="SEARCH_ARCHIVE_IDENTITY_MISMATCH",
        )


def _make_writable(root: Path) -> None:
    if not root.exists():
        return
    for path in sorted(root.rglob("*"), key=lambda item: len(item.parts), reverse=True):
        with suppress(OSError):
            path.chmod(0o755 if path.is_dir() else 0o644)
    with suppress(OSError):
        root.chmod(0o755)


def _make_read_only(root: Path) -> None:
    for path in sorted(root.rglob("*"), key=lambda item: len(item.parts), reverse=True):
        path.chmod(0o555 if path.is_dir() else 0o444)
    root.chmod(0o555)


class SearchSnapshotCache:
    """Validate, restore, and open immutable local snapshot directories."""

    def __init__(self, root: Path, *, policy: SearchBuildPolicy | None = None) -> None:
        self.root = Path(root).resolve(strict=False)
        self.root.mkdir(parents=True, exist_ok=True)
        self.policy = policy or SearchBuildPolicy()

    def version_path(self, index_name: str, index_version: str) -> Path:
        validate_identifier(index_name, field="index_name")
        validate_identifier(index_version, field="index_version")
        return self.root / index_name / index_version

    def _validate_metadata(
        self,
        path: Path,
        manifest: SearchIndexManifest,
    ) -> SearchSnapshotMetadata:
        metadata = SearchSnapshotMetadata.from_dict(read_json(path / SNAPSHOT_METADATA_NAME))
        dataset_path = path / DATASET_DIRECTORY_NAME
        if not dataset_path.is_dir() or dataset_path.is_symlink():
            raise IntegrityFailure(
                "Search dataset directory is missing.", code="SEARCH_CACHE_CORRUPT"
            )
        expected = {
            "index_name": manifest.index_name,
            "index_version": manifest.index_version,
            "source_table_snapshot_id": manifest.source_table_snapshot_id,
            "source_row_count": manifest.source_row_count,
            "indexed_row_count": manifest.indexed_row_count,
            "fts_columns": tuple(manifest.fts_columns),
            "vector_column": manifest.vector_column,
            "embedding_model": manifest.embedding_model,
            "embedding_dimensions": manifest.embedding_dimensions,
        }
        actual = {
            "index_name": metadata.index_name,
            "index_version": metadata.index_version,
            "source_table_snapshot_id": metadata.source_table_snapshot_id,
            "source_row_count": metadata.source_row_count,
            "indexed_row_count": metadata.indexed_row_count,
            "fts_columns": metadata.fts_columns,
            "vector_column": metadata.vector_column,
            "embedding_model": metadata.embedding_model,
            "embedding_dimensions": metadata.embedding_dimensions,
        }
        if actual != expected:
            raise IntegrityFailure(
                "Search snapshot metadata does not match the catalog manifest.",
                code="SEARCH_CACHE_MANIFEST_MISMATCH",
            )
        if tree_hash(dataset_path).hex_digest != metadata.dataset_tree_hash:
            raise IntegrityFailure(
                "Search dataset files do not match the immutable snapshot.",
                code="SEARCH_CACHE_CORRUPT",
            )
        dataset = lance.dataset(dataset_path)
        if dataset.count_rows() != manifest.indexed_row_count:
            raise IntegrityFailure(
                "Search dataset row count does not match the manifest.",
                code="SEARCH_CACHE_CORRUPT",
            )
        if lance_schema_hash(dataset.schema).hex_digest != metadata.schema_hash:
            raise IntegrityFailure(
                "Search dataset schema does not match the manifest.",
                code="SEARCH_CACHE_CORRUPT",
            )
        return metadata

    def validate(
        self,
        index_name: str,
        index_version: str,
        *,
        expected_manifest: SearchIndexManifest | None = None,
    ) -> SearchCacheEntry:
        path = self.version_path(index_name, index_version)
        if not path.is_dir() or path.is_symlink():
            raise IntegrityFailure("Search cache is unavailable.", code="SEARCH_CACHE_MISSING")
        marker = read_json(path / CACHE_MANIFEST_NAME)
        try:
            manifest_payload = dict(marker["search_manifest"])
            manifest_payload["manifest_hash"] = marker["manifest_hash"]
            manifest = SearchIndexManifest.model_validate(manifest_payload)
            archive_ref = ObjectRef.model_validate(marker["archive_ref"])
            snapshot_metadata_hash = str(marker["snapshot_metadata_hash"])
        except (KeyError, TypeError, ValueError):
            raise IntegrityFailure(
                "Search cache marker is invalid.", code="SEARCH_CACHE_CORRUPT"
            ) from None
        if expected_manifest is not None and manifest != expected_manifest:
            raise IntegrityFailure(
                "Search cache does not match the current catalog pointer.",
                code="SEARCH_CACHE_MANIFEST_MISMATCH",
            )
        metadata_path = path / SNAPSHOT_METADATA_NAME
        metadata_hash, _ = hash_file(metadata_path)
        if metadata_hash.hex_digest != snapshot_metadata_hash:
            raise IntegrityFailure(
                "Search snapshot metadata hash does not match.", code="SEARCH_CACHE_CORRUPT"
            )
        publication = SearchPublication(manifest, archive_ref, snapshot_metadata_hash)
        validate_publication(publication)
        metadata = self._validate_metadata(path, manifest)
        return SearchCacheEntry(path, manifest, archive_ref, metadata)

    def restore(
        self,
        archive_path: Path,
        manifest: SearchIndexManifest,
        archive_ref: ObjectRef,
    ) -> SearchCacheEntry:
        digest, size = hash_file(archive_path)
        if digest != archive_ref.sha256 or size != archive_ref.size_bytes:
            raise IntegrityFailure(
                "Downloaded search archive failed hash verification.",
                code="SEARCH_ARCHIVE_HASH_MISMATCH",
            )
        if size > self.policy.maximum_archive_bytes:
            raise IntegrityFailure(
                "Search archive exceeds the configured limit.",
                code="SEARCH_ARCHIVE_TOO_LARGE",
            )
        final_path = self.version_path(manifest.index_name, manifest.index_version)
        if final_path.exists():
            try:
                return self.validate(
                    manifest.index_name,
                    manifest.index_version,
                    expected_manifest=manifest,
                )
            except IntegrityFailure:
                _make_writable(final_path)
                quarantine = final_path.with_name(f".{final_path.name}.corrupt")
                if quarantine.exists():
                    _make_writable(quarantine)
                    shutil.rmtree(quarantine)
                os.replace(final_path, quarantine)

        final_path.parent.mkdir(parents=True, exist_ok=True)
        staging = Path(tempfile.mkdtemp(prefix=".restore-", dir=final_path.parent))
        try:
            extracted_root = extract_deterministic_archive(
                archive_path,
                staging / "expanded",
                maximum_expanded_bytes=self.policy.maximum_archive_bytes * 8,
            )
            metadata_path = extracted_root / SNAPSHOT_METADATA_NAME
            metadata_hash, _ = hash_file(metadata_path)
            provisional = SearchPublication(manifest, archive_ref, metadata_hash.hex_digest)
            validate_publication(provisional)
            write_canonical_json(extracted_root / CACHE_MANIFEST_NAME, provisional.to_dict())
            self._validate_metadata(extracted_root, manifest)
            os.replace(extracted_root, final_path)
            _make_read_only(final_path)
            return self.validate(
                manifest.index_name,
                manifest.index_version,
                expected_manifest=manifest,
            )
        finally:
            with suppress(Exception):
                shutil.rmtree(staging)

    def discard(self, index_name: str, index_version: str) -> None:
        path = self.version_path(index_name, index_version)
        if path.exists():
            _make_writable(path)
            shutil.rmtree(path)


class SearchIndexRestorer:
    """Dagster-side restore service; never used by the public request path."""

    def __init__(self, object_store: Any, cache: SearchSnapshotCache) -> None:
        self._object_store = object_store
        self._cache = cache

    def restore(self, manifest: SearchIndexManifest, context: RunContext) -> SearchCacheEntry:
        if context.dry_run:
            raise Conflict(
                "Dry-run restore cannot mutate the local cache.",
                code="DRY_RUN_PUBLICATION_FORBIDDEN",
            )
        digest = archive_hash_from_prefix(manifest.object_prefix)
        key = archive_key(manifest.object_prefix)
        stat = self._object_store.stat(key)
        archive_ref = ObjectRef(
            bucket=stat.bucket,
            key=key,
            sha256=digest,
            size_bytes=stat.size_bytes,
            content_type="application/zstd",
        )
        with tempfile.TemporaryDirectory(prefix="cpdi-search-readback-") as temporary:
            destination = Path(temporary) / ARCHIVE_NAME
            self._object_store.download(archive_ref, destination)
            return self._cache.restore(destination, manifest, archive_ref)


__all__ = [
    "ARCHIVE_NAME",
    "CACHE_MANIFEST_NAME",
    "DATASET_DIRECTORY_NAME",
    "PUBLICATION_MANIFEST_NAME",
    "SNAPSHOT_METADATA_NAME",
    "SearchIndexRestorer",
    "SearchSnapshotCache",
    "archive_hash_from_prefix",
    "archive_key",
    "content_addressed_prefix",
    "create_deterministic_archive",
    "extract_deterministic_archive",
    "lance_schema_hash",
    "publication_manifest_key",
    "validate_publication",
]
