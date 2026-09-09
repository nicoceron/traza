from __future__ import annotations

from dataclasses import replace

import pytest
from cpdi_search_test_helpers import DeterministicFakeEmbeddingProvider

from cpdi_contracts import ContractViolation
from cpdi_search import (
    CheckedEmbeddingProvider,
    DocumentChunkProjector,
    SourceDocument,
    normalize_text,
)


def document(**updates) -> SourceDocument:
    values = {
        "document_id": "doc-1",
        "object_type": "report",
        "object_id": "object-1",
        "title": "  Título\tcon   espacios ",
        "text": "Primer párrafo con texto.\r\n\r\nSegundo\t párrafo con más texto.",
        "language": "es",
        "source_revision_id": "revision-1",
        "access_class": "public",
        "metadata": {"source_system_codes": ["dane"]},
    }
    values.update(updates)
    return SourceDocument(**values)


def error_code(error: ContractViolation) -> str:
    return error.to_error_detail().code


def test_text_normalization_is_unicode_and_line_ending_stable() -> None:
    assert normalize_text("\uff21\t  B\r\n\r\n\r\n C ") == "A B\n\nC"


def test_projection_has_exact_offsets_hashes_and_ordinals() -> None:
    source = document(
        text=(
            "Primer párrafo con suficiente texto para formar una unidad estable. "
            "Segundo párrafo con más contenido para obligar un corte determinista. "
            "Tercer párrafo final."
        )
    )
    projector = DocumentChunkProjector(
        maximum_characters=70,
        minimum_characters=15,
        overlap_characters=5,
    )
    chunks = projector.project(source)
    normalized = normalize_text(source.text)
    assert len(chunks) >= 2
    assert [chunk.ordinal for chunk in chunks] == list(range(len(chunks)))
    for chunk in chunks:
        start = chunk.metadata["start_offset"]
        end = chunk.metadata["end_offset"]
        assert normalized[start:end] == chunk.text
        assert len(chunk.content_hash.hex_digest) == 64


def test_projection_ids_are_stable_and_revision_sensitive() -> None:
    projector = DocumentChunkProjector(
        maximum_characters=100,
        minimum_characters=10,
        overlap_characters=10,
    )
    first = projector.project(document())
    replay = projector.project(document())
    changed = projector.project(document(source_revision_id="revision-2"))
    assert [item.chunk_id for item in first] == [item.chunk_id for item in replay]
    assert [item.chunk_id for item in first] != [item.chunk_id for item in changed]


def test_projection_rejects_unapproved_revision() -> None:
    with pytest.raises(ContractViolation) as raised:
        DocumentChunkProjector().project(document(revision_approved=False))
    assert error_code(raised.value) == "SOURCE_REVISION_NOT_APPROVED"


def test_projection_rejects_empty_text() -> None:
    with pytest.raises(ContractViolation) as raised:
        DocumentChunkProjector().project(document(text=" \r\n "))
    assert error_code(raised.value) == "DOCUMENT_TEXT_EMPTY"


def test_fake_embeddings_are_deterministic_and_lexically_sensitive() -> None:
    provider = DeterministicFakeEmbeddingProvider(32)
    first = provider.embed(["demanda de vivienda", "producción agrícola"])
    replay = provider.embed(["demanda de vivienda", "producción agrícola"])
    assert first == replay
    assert first[0] != first[1]
    assert len(first[0]) == 32


def test_checked_provider_rejects_wrong_dimension() -> None:
    provider = DeterministicFakeEmbeddingProvider(8)
    checked = CheckedEmbeddingProvider(provider)
    provider.dimensions = 9
    with pytest.raises(ContractViolation) as raised:
        checked.embed(["texto"])
    assert error_code(raised.value) == "EMBEDDING_DIMENSION_MISMATCH"


def test_document_dataclass_is_immutable() -> None:
    original = document()
    changed = replace(original, title="Otro")
    assert original.title != changed.title
