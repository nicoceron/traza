"""Lance document search."""

from cpdi_search.archive import (
    SearchIndexRestorer,
    SearchSnapshotCache,
    archive_hash_from_prefix,
    archive_key,
    content_addressed_prefix,
    create_deterministic_archive,
    extract_deterministic_archive,
    publication_manifest_key,
)
from cpdi_search.builder import SearchIndexBuilder
from cpdi_search.embeddings import (
    CheckedEmbeddingProvider,
    DeterministicFakeEmbeddingProvider,
)
from cpdi_search.models import (
    DocumentChunkSource,
    DocumentChunkSourceSnapshot,
    EmbeddingProvider,
    SearchAccessPolicy,
    SearchBuildPolicy,
    SearchCacheEntry,
    SearchIndexCatalog,
    SearchPublication,
    SearchSnapshotMetadata,
    SourceDocument,
    StaticSearchAccessPolicy,
)
from cpdi_search.projection import DocumentChunkProjector, normalize_text
from cpdi_search.promotion import SearchIndexPromoter
from cpdi_search.search import DocumentSearchService, LanceSearchSnapshot, SearchIndexReader
from cpdi_search.source import InMemoryDocumentChunkSource, LakeDocumentChunkSource

__all__ = [
    "CheckedEmbeddingProvider",
    "DeterministicFakeEmbeddingProvider",
    "DocumentChunkProjector",
    "DocumentChunkSource",
    "DocumentChunkSourceSnapshot",
    "DocumentSearchService",
    "EmbeddingProvider",
    "InMemoryDocumentChunkSource",
    "LakeDocumentChunkSource",
    "LanceSearchSnapshot",
    "SearchAccessPolicy",
    "SearchBuildPolicy",
    "SearchCacheEntry",
    "SearchIndexBuilder",
    "SearchIndexCatalog",
    "SearchIndexPromoter",
    "SearchIndexReader",
    "SearchIndexRestorer",
    "SearchPublication",
    "SearchSnapshotCache",
    "SearchSnapshotMetadata",
    "SourceDocument",
    "StaticSearchAccessPolicy",
    "archive_hash_from_prefix",
    "archive_key",
    "content_addressed_prefix",
    "create_deterministic_archive",
    "extract_deterministic_archive",
    "normalize_text",
    "publication_manifest_key",
]
