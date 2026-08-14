"""Tests for search document-chunk, index-manifest, query, and result models."""

from __future__ import annotations

from datetime import UTC, date, datetime

import pytest
from pydantic import ValidationError

from cpdi_contracts import (
    EvidenceReference,
    HashRef,
    SearchDocumentChunk,
    SearchFilters,
    SearchHit,
    SearchIndexManifest,
    SearchQuery,
    SearchResult,
)
from cpdi_contracts.ids import RevisionId, SourceSystemId, TraceId

SHA256_EMPTY = "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"
NOW = datetime(2024, 6, 1, 12, 0, tzinfo=UTC)


def _hash() -> HashRef:
    return HashRef(hex_digest=SHA256_EMPTY)


def _evidence_ref() -> EvidenceReference:
    return EvidenceReference(
        evidence_id="ev-1",
        evidence_type="document_chunk",
        object_id="obj-1",
        label="primary",
        access_class="public",
    )


def _search_document_chunk(**overrides: object) -> SearchDocumentChunk:
    payload: dict[str, object] = {
        "document_id": "doc-1",
        "chunk_id": "chk-1",
        "object_type": "asset",
        "object_id": "asset-1",
        "tenant_id": None,
        "title": "Population Data 2024",
        "text": "The total population is...",
        "language": "es",
        "ordinal": 0,
        "source_revision_id": "rev-1",
        "access_class": "public",
        "content_hash": _hash(),
        "metadata": {"page": 1},
    }
    payload.update(overrides)
    return SearchDocumentChunk.model_validate(payload)


def _search_index_manifest(**overrides: object) -> SearchIndexManifest:
    payload: dict[str, object] = {
        "index_name": "document_index",
        "index_version": "1.0",
        "source_table_snapshot_id": "snap-1",
        "source_row_count": 1000,
        "indexed_row_count": 1000,
        "fts_columns": ["title", "text"],
        "vector_column": "embedding",
        "embedding_model": "text-embedding-3-small",
        "embedding_dimensions": 1536,
        "object_prefix": "search/v1",
        "manifest_hash": _hash(),
        "built_at": NOW,
    }
    payload.update(overrides)
    return SearchIndexManifest.model_validate(payload)


def _search_filters(**overrides: object) -> SearchFilters:
    payload: dict[str, object] = {
        "object_types": ["asset"],
        "source_system_ids": ["socrata-datos-gov-co"],
        "access_classes": ["public"],
        "date_from": date(2024, 1, 1),
        "date_to": date(2024, 12, 31),
    }
    payload.update(overrides)
    return SearchFilters.model_validate(payload)


def _search_query(**overrides: object) -> SearchQuery:
    payload: dict[str, object] = {
        "query": "population",
        "mode": "hybrid",
        "filters": _search_filters(),
        "top_k": 20,
    }
    payload.update(overrides)
    return SearchQuery.model_validate(payload)


def _search_hit(**overrides: object) -> SearchHit:
    payload: dict[str, object] = {
        "document_id": "doc-1",
        "chunk_id": "chk-1",
        "title": "Population Data 2024",
        "snippet": "...total population...",
        "score": 0.95,
        "fts_score": 0.8,
        "vector_distance": 0.1,
        "evidence": _evidence_ref(),
        "metadata": {"page": 1},
    }
    payload.update(overrides)
    return SearchHit.model_validate(payload)


def _search_result(**overrides: object) -> SearchResult:
    payload: dict[str, object] = {
        "index_version": "1.0",
        "hits": [_search_hit()],
        "warnings": [],
        "trace_id": "trace-1",
    }
    payload.update(overrides)
    return SearchResult.model_validate(payload)


FACTORIES = [
    _search_document_chunk,
    _search_index_manifest,
    _search_filters,
    _search_query,
    _search_hit,
    _search_result,
]


@pytest.mark.parametrize("factory", FACTORIES)
def test_search_models_instantiate(factory: object) -> None:
    """Each search-domain model accepts valid data."""
    assert factory() is not None  # type: ignore[operator]


@pytest.mark.parametrize("factory", FACTORIES)
def test_search_models_reject_unknown_fields(factory: object) -> None:
    """Every search model forbids unknown fields."""
    with pytest.raises(ValidationError):
        factory(unknown_field="nope")  # type: ignore[operator]


@pytest.mark.parametrize("factory", FACTORIES)
def test_search_models_are_frozen(factory: object) -> None:
    """Every search model is immutable."""
    model = factory()  # type: ignore[operator]
    field_name = next(iter(model.model_fields))
    with pytest.raises((ValidationError, TypeError)):
        setattr(model, field_name, getattr(model, field_name))


@pytest.mark.parametrize("factory", FACTORIES)
def test_search_models_json_round_trip(factory: object) -> None:
    """Search models serialize and deserialize without loss."""
    model = factory()  # type: ignore[operator]
    restored = type(model).model_validate_json(model.model_dump_json())
    assert restored == model


def test_search_document_chunk_typed_ids() -> None:
    """SearchDocumentChunk wraps typed revision ID."""
    chunk = _search_document_chunk()
    assert chunk.source_revision_id == RevisionId("rev-1")
    assert chunk.content_hash.hex_digest == SHA256_EMPTY


def test_search_index_manifest_fields() -> None:
    """SearchIndexManifest stores index and embedding metadata."""
    manifest = _search_index_manifest()
    assert manifest.index_name == "document_index"
    assert manifest.embedding_dimensions == 1536
    assert manifest.source_row_count == 1000


def test_search_query_defaults() -> None:
    """SearchQuery defaults mode to hybrid and top_k to 20."""
    query = _search_query()
    assert query.mode == "hybrid"
    assert query.top_k == 20


def test_search_result_typed_trace() -> None:
    """SearchResult wraps a typed trace ID."""
    result = _search_result()
    assert result.trace_id == TraceId("trace-1")
    assert result.hits[0].score == 0.95


def test_search_filters_typed_ids() -> None:
    """SearchFilters wraps typed source system IDs."""
    filters = _search_filters()
    assert filters.source_system_ids == [SourceSystemId("socrata-datos-gov-co")]
