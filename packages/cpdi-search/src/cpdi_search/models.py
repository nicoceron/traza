"""P16-owned runtime models and dependency protocols."""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from contextlib import AbstractContextManager
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any, Protocol

from cpdi_contracts import (
    DocumentChunk,
    ObjectRef,
    ReadContext,
    RunContext,
    SearchBuildRequest,
    SearchIndexManifest,
)


@dataclass(frozen=True, slots=True)
class SourceDocument:
    """Approved source text before deterministic canonical chunking."""

    document_id: str
    object_type: str
    object_id: str
    title: str
    text: str
    language: str
    source_revision_id: str
    access_class: str
    tenant_id: str | None = None
    metadata: Mapping[str, Any] = field(default_factory=dict)
    revision_approved: bool = True


@dataclass(frozen=True, slots=True)
class DocumentChunkSourceSnapshot:
    source_snapshot_id: str
    source_row_count: int
    chunks: Iterable[DocumentChunk]


class DocumentChunkSource(Protocol):
    def load(
        self, request: SearchBuildRequest, context: RunContext
    ) -> DocumentChunkSourceSnapshot: ...


class EmbeddingProvider(Protocol):
    provider_id: str
    model: str
    dimensions: int

    def embed(self, texts: Sequence[str]) -> Sequence[Sequence[float]]: ...


class SearchAccessPolicy(Protocol):
    def allowed_access_classes(self, context: ReadContext) -> Sequence[str]: ...


class SearchIndexCatalog(Protocol):
    def read(self, context: ReadContext) -> AbstractContextManager[Any]: ...
    def write(self, context: RunContext) -> AbstractContextManager[Any]: ...


@dataclass(frozen=True, slots=True)
class SearchBuildPolicy:
    embeddable_access_classes: frozenset[str] = frozenset({"public", "open"})
    embedding_batch_size: int = 64
    lance_batch_size: int = 512
    maximum_rows: int = 10_000_000
    maximum_archive_bytes: int = 20 * 1024 * 1024 * 1024

    def __post_init__(self) -> None:
        if self.embedding_batch_size < 1 or self.embedding_batch_size > 2048:
            raise ValueError("EMBEDDING_BATCH_SIZE_INVALID")
        if self.lance_batch_size < 1 or self.lance_batch_size > 100_000:
            raise ValueError("LANCE_BATCH_SIZE_INVALID")
        if self.maximum_rows < 1 or self.maximum_archive_bytes < 1024:
            raise ValueError("SEARCH_BUILD_LIMIT_INVALID")


@dataclass(frozen=True, slots=True)
class SearchSnapshotMetadata:
    index_name: str
    index_version: str
    source_table_snapshot_id: str
    source_row_count: int
    indexed_row_count: int
    source_rows_hash: str
    source_revision_ids_hash: str
    schema_hash: str
    dataset_tree_hash: str
    fts_columns: tuple[str, ...]
    vector_column: str | None
    embedding_provider_id: str | None
    embedding_model: str | None
    embedding_dimensions: int | None
    lance_version: str
    snapshot_format_version: str = "1.0"

    def to_dict(self) -> dict[str, Any]:
        return {
            "snapshot_format_version": self.snapshot_format_version,
            "index_name": self.index_name,
            "index_version": self.index_version,
            "source_table_snapshot_id": self.source_table_snapshot_id,
            "source_row_count": self.source_row_count,
            "indexed_row_count": self.indexed_row_count,
            "source_rows_hash": self.source_rows_hash,
            "source_revision_ids_hash": self.source_revision_ids_hash,
            "schema_hash": self.schema_hash,
            "dataset_tree_hash": self.dataset_tree_hash,
            "fts_columns": list(self.fts_columns),
            "vector_column": self.vector_column,
            "embedding_provider_id": self.embedding_provider_id,
            "embedding_model": self.embedding_model,
            "embedding_dimensions": self.embedding_dimensions,
            "lance_version": self.lance_version,
        }

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> SearchSnapshotMetadata:
        return cls(
            snapshot_format_version=str(value["snapshot_format_version"]),
            index_name=str(value["index_name"]),
            index_version=str(value["index_version"]),
            source_table_snapshot_id=str(value["source_table_snapshot_id"]),
            source_row_count=int(value["source_row_count"]),
            indexed_row_count=int(value["indexed_row_count"]),
            source_rows_hash=str(value["source_rows_hash"]),
            source_revision_ids_hash=str(value["source_revision_ids_hash"]),
            schema_hash=str(value["schema_hash"]),
            dataset_tree_hash=str(value["dataset_tree_hash"]),
            fts_columns=tuple(str(item) for item in value["fts_columns"]),
            vector_column=(
                None if value.get("vector_column") is None else str(value["vector_column"])
            ),
            embedding_provider_id=(
                None
                if value.get("embedding_provider_id") is None
                else str(value["embedding_provider_id"])
            ),
            embedding_model=(
                None if value.get("embedding_model") is None else str(value["embedding_model"])
            ),
            embedding_dimensions=(
                None
                if value.get("embedding_dimensions") is None
                else int(value["embedding_dimensions"])
            ),
            lance_version=str(value["lance_version"]),
        )


@dataclass(frozen=True, slots=True)
class SearchPublication:
    manifest: SearchIndexManifest
    archive_ref: ObjectRef
    snapshot_metadata_hash: str

    def signing_payload(self) -> dict[str, Any]:
        manifest = self.manifest.model_dump(mode="json")
        manifest.pop("manifest_hash", None)
        return {
            "publication_format_version": "1.0",
            "search_manifest": manifest,
            "archive_ref": self.archive_ref.model_dump(mode="json"),
            "snapshot_metadata_hash": self.snapshot_metadata_hash,
        }

    def to_dict(self) -> dict[str, Any]:
        return {
            **self.signing_payload(),
            "manifest_hash": self.manifest.manifest_hash.model_dump(mode="json"),
        }


@dataclass(frozen=True, slots=True)
class SearchProbe:
    query: str
    expected_chunk_id: str
    mode: str = "fts"


@dataclass(frozen=True, slots=True)
class StaticSearchAccessPolicy:
    anonymous_access_classes: tuple[str, ...] = ("public", "open")
    principal_access_classes: Mapping[str, tuple[str, ...]] = field(default_factory=dict)

    def allowed_access_classes(self, context: ReadContext) -> Sequence[str]:
        allowed = set(self.anonymous_access_classes)
        if context.principal_id is not None:
            allowed.update(self.principal_access_classes.get(context.principal_id, ()))
        return tuple(sorted(allowed))


@dataclass(frozen=True, slots=True)
class SearchCacheEntry:
    path: Path
    manifest: SearchIndexManifest
    archive_ref: ObjectRef
    metadata: SearchSnapshotMetadata


def metadata_document_date(metadata: Mapping[str, Any]) -> date | None:
    raw = metadata.get("document_date") or metadata.get("published_date")
    if isinstance(raw, date):
        return raw
    if isinstance(raw, str):
        try:
            return date.fromisoformat(raw[:10])
        except ValueError:
            return None
    return None


__all__ = [
    "DocumentChunkSource",
    "DocumentChunkSourceSnapshot",
    "EmbeddingProvider",
    "SearchAccessPolicy",
    "SearchBuildPolicy",
    "SearchCacheEntry",
    "SearchIndexCatalog",
    "SearchProbe",
    "SearchPublication",
    "SearchSnapshotMetadata",
    "SourceDocument",
    "StaticSearchAccessPolicy",
    "metadata_document_date",
]
