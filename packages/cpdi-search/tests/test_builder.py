from __future__ import annotations

from pathlib import Path

import pytest
from conftest import FixedClock, build_environment, fixture_chunks, run_context
from cpdi_search_test_helpers import DeterministicFakeEmbeddingProvider

from cpdi_contracts import (
    Conflict,
    ContractViolation,
    DocumentChunk,
    HashRef,
    IntegrityFailure,
    SearchBuildRequest,
)
from cpdi_object_store import LocalFilesystemObjectStore, search_snapshot_prefix
from cpdi_search import (
    InMemoryDocumentChunkSource,
    SearchIndexBuilder,
    SearchSnapshotCache,
    archive_key,
    publication_manifest_key,
)


def code(error: ContractViolation) -> str:
    return error.to_error_detail().code


def builder_for(tmp_path: Path, chunks, snapshot_id: str = "snapshot-1"):
    provider = DeterministicFakeEmbeddingProvider(16)
    store = LocalFilesystemObjectStore(tmp_path / "objects")
    cache = SearchSnapshotCache(tmp_path / "cache")
    builder = SearchIndexBuilder(
        source=InMemoryDocumentChunkSource(snapshot_id, chunks),
        object_store=store,
        cache=cache,
        build_root=tmp_path / "build",
        embedding_providers={provider.provider_id: provider},
        clock=FixedClock(),
    )
    return builder, provider, store, cache


def hybrid_request(**updates) -> SearchBuildRequest:
    values = {
        "index_name": "documents",
        "index_version": "v1",
        "source_snapshot_id": "snapshot-1",
        "mode": "hybrid",
        "embedding_provider_id": "deterministic-fake",
        "embedding_model": "feature-hash-v1",
        "embedding_dimensions": 16,
        "object_prefix": search_snapshot_prefix("documents", "v1"),
    }
    values.update(updates)
    return SearchBuildRequest(**values)


@pytest.mark.usefixtures("lance_runtime")
def test_build_publishes_exact_archive_and_manifest_and_restores_cache(tmp_path: Path) -> None:
    env = build_environment(tmp_path)
    assert env.manifest.indexed_row_count == len(env.chunks)
    assert env.store.exists(archive_key(env.manifest.object_prefix))
    assert env.store.exists(publication_manifest_key(env.manifest.object_prefix))
    entry = env.cache.validate("documents", "v1", expected_manifest=env.manifest)
    assert entry.metadata.dataset_tree_hash
    assert entry.metadata.source_revision_ids_hash


@pytest.mark.usefixtures("lance_runtime")
def test_embedding_provider_never_receives_prohibited_chunks(tmp_path: Path) -> None:
    env = build_environment(tmp_path)
    sent = "\n".join(text for batch in env.provider.received_batches for text in batch)
    assert "petrolera privada" not in sent
    assert "contraseña ultrasecreta" not in sent
    assert "jamás debe enviarse" not in sent
    assert "demanda de vivienda" in sent.casefold()


@pytest.mark.usefixtures("lance_runtime")
def test_fts_build_needs_no_embedding_provider(tmp_path: Path) -> None:
    env = build_environment(tmp_path, mode="fts")
    assert env.manifest.vector_column is None
    assert env.manifest.embedding_model is None
    assert env.provider.received_batches == []


@pytest.mark.parametrize(
    ("updates", "expected"),
    [
        ({"embedding_dimensions": 15}, "EMBEDDING_CONTRACT_MISMATCH"),
        ({"embedding_model": "wrong"}, "EMBEDDING_CONTRACT_MISMATCH"),
        ({"embedding_provider_id": "missing"}, "EMBEDDING_PROVIDER_UNAVAILABLE"),
        ({"embedding_provider_id": None}, "EMBEDDING_CONTRACT_REQUIRED"),
    ],
)
def test_hybrid_build_rejects_embedding_contract_mismatch(
    tmp_path: Path, updates: dict, expected: str
) -> None:
    builder, _provider, _store, _cache = builder_for(tmp_path, fixture_chunks())
    with pytest.raises(ContractViolation) as raised:
        builder.build(hybrid_request(**updates), run_context("v1"))
    assert code(raised.value) == expected


def test_fts_build_rejects_embedding_fields(tmp_path: Path) -> None:
    builder, _provider, _store, _cache = builder_for(tmp_path, fixture_chunks())
    request = hybrid_request(mode="fts")
    with pytest.raises(ContractViolation) as raised:
        builder.build(request, run_context("v1"))
    assert code(raised.value) == "EMBEDDING_CONTRACT_UNEXPECTED"


def test_build_rejects_wrong_source_snapshot(tmp_path: Path) -> None:
    builder, _provider, _store, _cache = builder_for(tmp_path, fixture_chunks())
    with pytest.raises(ContractViolation) as raised:
        builder.build(
            hybrid_request(source_snapshot_id="other-snapshot"),
            run_context("v1"),
        )
    assert code(raised.value) == "SOURCE_SNAPSHOT_MISMATCH"


def test_build_rejects_noncanonical_content_hash(tmp_path: Path) -> None:
    chunks = list(fixture_chunks())
    chunks[0] = chunks[0].model_copy(update={"content_hash": HashRef(hex_digest="f" * 64)})
    builder, _provider, _store, _cache = builder_for(tmp_path, chunks)
    with pytest.raises(IntegrityFailure) as raised:
        builder.build(hybrid_request(), run_context("v1"))
    assert code(raised.value) == "DOCUMENT_CONTENT_HASH_MISMATCH"


def test_build_rejects_nondeterministic_order(tmp_path: Path) -> None:
    chunks = list(fixture_chunks())
    chunks[0], chunks[1] = chunks[1], chunks[0]
    builder, _provider, _store, _cache = builder_for(tmp_path, chunks)
    with pytest.raises(ContractViolation) as raised:
        builder.build(hybrid_request(), run_context("v1"))
    assert code(raised.value) == "DOCUMENT_CHUNK_ORDER_INVALID"


def test_build_rejects_duplicate_chunk_id(tmp_path: Path) -> None:
    chunks = list(fixture_chunks())
    duplicate = chunks[0].model_copy(update={"ordinal": chunks[0].ordinal + 1})
    chunks.insert(1, duplicate)
    builder, _provider, _store, _cache = builder_for(tmp_path, chunks)
    with pytest.raises(Conflict) as raised:
        builder.build(hybrid_request(), run_context("v1"))
    assert code(raised.value) == "CHUNK_ID_DUPLICATE"


def test_build_rejects_non_normalized_text(tmp_path: Path) -> None:
    chunks = list(fixture_chunks())
    chunks[0] = chunks[0].model_copy(update={"title": "Título   no normalizado"})
    builder, _provider, _store, _cache = builder_for(tmp_path, chunks)
    with pytest.raises(ContractViolation) as raised:
        builder.build(hybrid_request(), run_context("v1"))
    assert code(raised.value) == "DOCUMENT_CHUNK_NOT_NORMALIZED"


def test_build_rejects_object_prefix_outside_version_namespace(tmp_path: Path) -> None:
    builder, _provider, _store, _cache = builder_for(tmp_path, fixture_chunks())
    with pytest.raises(ContractViolation) as raised:
        builder.build(hybrid_request(object_prefix="search/other/v1/"), run_context("v1"))
    assert code(raised.value) == "SEARCH_OBJECT_PREFIX_INVALID"


def test_build_rejects_dry_run_publication(tmp_path: Path) -> None:
    builder, _provider, store, _cache = builder_for(tmp_path, fixture_chunks())
    with pytest.raises(Conflict) as raised:
        builder.build(hybrid_request(), run_context("v1", dry_run=True))
    assert code(raised.value) == "DRY_RUN_PUBLICATION_FORBIDDEN"
    assert list(store.list_prefix("search/")) == []


class WrongCountSource:
    def load(self, request, context):
        del request, context
        from cpdi_search import DocumentChunkSourceSnapshot

        chunks = fixture_chunks()
        return DocumentChunkSourceSnapshot("snapshot-1", len(chunks) + 1, iter(chunks))


@pytest.mark.usefixtures("lance_runtime")
def test_build_rejects_source_count_drift(tmp_path: Path) -> None:
    provider = DeterministicFakeEmbeddingProvider(16)
    builder = SearchIndexBuilder(
        source=WrongCountSource(),
        object_store=LocalFilesystemObjectStore(tmp_path / "objects"),
        cache=SearchSnapshotCache(tmp_path / "cache"),
        build_root=tmp_path / "build",
        embedding_providers={provider.provider_id: provider},
        clock=FixedClock(),
    )
    with pytest.raises(IntegrityFailure) as raised:
        builder.build(hybrid_request(), run_context("v1"))
    assert code(raised.value) == "SOURCE_ROW_COUNT_MISMATCH"


@pytest.mark.usefixtures("lance_runtime")
def test_build_rejects_hybrid_when_every_chunk_is_prohibited(tmp_path: Path) -> None:
    chunks = [
        chunk.model_copy(update={"access_class": "confidential"}) for chunk in fixture_chunks()
    ]
    builder, provider, _store, _cache = builder_for(tmp_path, chunks)
    with pytest.raises(ContractViolation) as raised:
        builder.build(hybrid_request(), run_context("v1"))
    assert code(raised.value) == "NO_EMBEDDABLE_CONTENT"
    assert provider.received_batches == []


@pytest.mark.usefixtures("lance_runtime")
def test_build_version_directory_is_immutable_per_run(tmp_path: Path) -> None:
    builder, _provider, _store, _cache = builder_for(tmp_path, fixture_chunks())
    builder.build(hybrid_request(), run_context("v1"))
    with pytest.raises(Conflict) as raised:
        builder.build(hybrid_request(), run_context("v1"))
    assert code(raised.value) == "SEARCH_BUILD_ALREADY_EXISTS"


def test_builder_rejects_empty_chunk_id_even_if_base_dto_accepts_it(tmp_path: Path) -> None:
    chunks = list(fixture_chunks())
    chunks[0] = DocumentChunk(**{**chunks[0].model_dump(), "chunk_id": ""})
    builder, _provider, _store, _cache = builder_for(tmp_path, chunks)
    with pytest.raises(ContractViolation) as raised:
        builder.build(hybrid_request(), run_context("v1"))
    assert code(raised.value) == "DOCUMENT_CHUNK_INVALID"
