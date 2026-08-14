"""Search document-chunk, index-manifest, query, and result models.

All models use Pydantic v2 with ``extra="forbid"`` and ``frozen=True``.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from cpdi_contracts.evidence import EvidenceReference
from cpdi_contracts.ids import HashRef, RevisionId, SourceSystemId, TraceId

# ---------------------------------------------------------------------------
# Search document chunk
# ---------------------------------------------------------------------------


class SearchDocumentChunk(BaseModel):
    """A canonical document chunk stored in DuckLake and indexed by Lance.

    Corresponds to ``DocumentChunk`` in the spec.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    document_id: str
    chunk_id: str
    object_type: str
    object_id: str
    tenant_id: str | None
    title: str
    text: str
    language: str
    ordinal: int = Field(ge=0)
    source_revision_id: RevisionId
    access_class: str
    content_hash: HashRef
    metadata: dict[str, Any]


# ---------------------------------------------------------------------------
# Search index manifest
# ---------------------------------------------------------------------------


class SearchIndexManifest(BaseModel):
    """A manifest for a built search index version."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    index_name: str
    index_version: str
    source_table_snapshot_id: str
    source_row_count: int = Field(ge=0)
    indexed_row_count: int = Field(ge=0)
    fts_columns: list[str]
    vector_column: str | None
    embedding_model: str | None
    embedding_dimensions: int | None = Field(default=None, ge=1)
    object_prefix: str
    manifest_hash: HashRef
    built_at: datetime


# ---------------------------------------------------------------------------
# Search query and result
# ---------------------------------------------------------------------------


class SearchFilters(BaseModel):
    """Filters applied to a search query."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    object_types: list[str] = Field(default_factory=list)
    source_system_ids: list[SourceSystemId] = Field(default_factory=list)
    access_classes: list[str] = Field(default_factory=list)
    date_from: date | None = None
    date_to: date | None = None


class SearchQuery(BaseModel):
    """A search request against a document index.

    Corresponds to ``SearchRequest`` in the spec.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    query: str
    mode: Literal["fts", "vector", "hybrid"] = "hybrid"
    filters: SearchFilters
    top_k: int = Field(default=20, ge=1, le=100)


class SearchHit(BaseModel):
    """A single search hit with snippet and score."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    document_id: str
    chunk_id: str
    title: str
    snippet: str
    score: float
    fts_score: float | None
    vector_distance: float | None
    evidence: EvidenceReference
    metadata: dict[str, Any]


class SearchResult(BaseModel):
    """A search response containing ranked hits.

    Corresponds to ``SearchResponse`` in the spec.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    index_version: str
    hits: list[SearchHit]
    warnings: list[str]
    trace_id: TraceId
