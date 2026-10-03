from __future__ import annotations

import os
from pathlib import Path

import pytest
from conftest import build_environment, fixture_chunks, run_context

from cpdi_contracts import (
    Conflict,
    ContractViolation,
    DependencyUnavailable,
    IntegrityFailure,
    ReadContext,
    SearchFilters,
    SearchRequest,
)
from cpdi_search import (
    DocumentSearchService,
    SearchIndexPromoter,
    SearchIndexReader,
    StaticSearchAccessPolicy,
)


def code(error: ContractViolation) -> str:
    return error.to_error_detail().code


def read_context(*, principal: str | None = "anonymous", tenant: str | None = None) -> ReadContext:
    return ReadContext(
        trace_id="trace-search",
        principal_id=principal,
        tenant_id=tenant,
        purpose_code="decision_support",
    )


def service(env, *, policy=None) -> DocumentSearchService:
    return DocumentSearchService(
        SearchIndexReader(
            env.state,
            env.cache,
            access_policy=policy,
            embedding_providers={env.provider.provider_id: env.provider},
        )
    )


def request(query: str, *, mode: str = "fts", filters=None, top_k: int = 20):
    return SearchRequest(
        query=query,
        mode=mode,
        filters=filters or SearchFilters(),
        top_k=top_k,
    )


def privileged_policy() -> StaticSearchAccessPolicy:
    return StaticSearchAccessPolicy(
        principal_access_classes={"analyst": ("restricted", "confidential")}
    )


def test_lexical_search_returns_relevant_public_hit(hybrid_env) -> None:
    response = service(hybrid_env).search(request("demanda vivienda"), read_context())
    assert response.hits[0].title == "Demanda de vivienda en Bogotá"
    assert response.hits[0].fts_score is not None
    assert response.hits[0].vector_distance is None


def test_vector_search_returns_distance(hybrid_env) -> None:
    response = service(hybrid_env).search(
        request("demanda vivienda", mode="vector"), read_context()
    )
    assert response.hits
    assert response.hits[0].vector_distance is not None
    assert response.hits[0].fts_score is None


def test_hybrid_search_exposes_both_score_components(hybrid_env) -> None:
    response = service(hybrid_env).search(
        request("demanda vivienda", mode="hybrid"), read_context()
    )
    housing = next(hit for hit in response.hits if hit.title == "Demanda de vivienda en Bogotá")
    assert housing.fts_score is not None
    assert housing.vector_distance is not None


def test_default_hybrid_request_falls_back_on_fts_only_snapshot(fts_env) -> None:
    response = service(fts_env).search(request("demanda vivienda", mode="hybrid"), read_context())
    assert response.hits
    assert response.warnings == ["VECTOR_UNAVAILABLE_FTS_FALLBACK"]


def test_vector_mode_rejects_fts_only_snapshot(fts_env) -> None:
    with pytest.raises(ContractViolation) as raised:
        service(fts_env).search(request("demanda", mode="vector"), read_context())
    assert code(raised.value) == "VECTOR_INDEX_UNAVAILABLE"


def test_anonymous_search_never_returns_restricted_or_confidential_text(hybrid_env) -> None:
    response = service(hybrid_env).search(request("demanda petrolera"), read_context())
    assert all(hit.evidence.access_class in {"public", "open"} for hit in response.hits)
    assert all("petrolero interno" not in hit.title.casefold() for hit in response.hits)
    confidential = service(hybrid_env).search(request("proveedor embeddings"), read_context())
    assert confidential.hits == []


def test_tenant_and_access_class_must_both_match(hybrid_env) -> None:
    secured = service(hybrid_env, policy=privileged_policy())
    allowed = secured.search(
        request("petrolera privada"),
        read_context(principal="analyst", tenant="tenant-a"),
    )
    assert [hit.title for hit in allowed.hits] == ["Mercado petrolero interno"]
    wrong_tenant = secured.search(
        request("petrolera privada"),
        read_context(principal="analyst", tenant="tenant-b"),
    )
    assert wrong_tenant.hits == []


def test_request_filter_cannot_elevate_access(hybrid_env) -> None:
    response = service(hybrid_env).search(
        request("petrolera", filters=SearchFilters(access_classes=["restricted"])),
        read_context(tenant="tenant-a"),
    )
    assert response.hits == []
    assert response.warnings == ["NO_AUTHORIZED_ACCESS_CLASS"]


def test_source_system_filter_is_applied_before_search(hybrid_env) -> None:
    dane = service(hybrid_env).search(
        request(
            "producción agrícola",
            filters=SearchFilters(source_system_ids=["source-dane"]),
        ),
        read_context(),
    )
    assert dane.hits == []
    sipsa = service(hybrid_env).search(
        request(
            "producción agrícola",
            filters=SearchFilters(source_system_ids=["sipsa"]),
        ),
        read_context(),
    )
    assert [hit.title for hit in sipsa.hits] == ["Producción agrícola en Antioquia"]


def test_object_type_and_date_filters_are_applied(hybrid_env) -> None:
    response = service(hybrid_env).search(
        request(
            "producción agrícola",
            filters=SearchFilters(
                object_types=["statistical_bulletin"],
                date_from="2024-01-01",
                date_to="2024-12-31",
            ),
        ),
        read_context(),
    )
    assert [hit.title for hit in response.hits] == ["Producción agrícola en Antioquia"]
    excluded = service(hybrid_env).search(
        request(
            "producción agrícola",
            filters=SearchFilters(date_from="2025-01-01"),
        ),
        read_context(),
    )
    assert excluded.hits == []


def test_evidence_is_returned_and_unsafe_metadata_is_redacted(hybrid_env) -> None:
    hit = service(hybrid_env).search(request("demanda vivienda"), read_context()).hits[0]
    assert hit.evidence.evidence_type == "document_chunk"
    assert hit.evidence.source_revision_id == "revision-dane-housing-2025"
    assert hit.metadata["publisher_names"] == ["DANE"]
    assert "raw_object_path" not in hit.metadata
    assert "secret_field" not in hit.metadata


def test_search_rejects_empty_or_oversized_query(hybrid_env) -> None:
    with pytest.raises(ContractViolation) as empty:
        service(hybrid_env).search(request("  \r\n "), read_context())
    assert code(empty.value) == "SEARCH_QUERY_EMPTY"
    with pytest.raises(ContractViolation) as long:
        service(hybrid_env).search(request("x" * 4097), read_context())
    assert code(long.value) == "SEARCH_QUERY_TOO_LONG"


def test_closed_snapshot_rejects_search(hybrid_env) -> None:
    reader = SearchIndexReader(
        hybrid_env.state,
        hybrid_env.cache,
        embedding_providers={hybrid_env.provider.provider_id: hybrid_env.provider},
    )
    with reader.open_current("documents", read_context()) as snapshot:
        assert snapshot.search(request("vivienda")).hits
    with pytest.raises(ContractViolation) as raised:
        snapshot.search(request("vivienda"))
    assert code(raised.value) == "SESSION_CLOSED"


class ProviderWithWrongModel:
    provider_id = "deterministic-fake"
    model = "wrong-model"
    dimensions = 16

    def embed(self, texts):
        return [[0.0] * self.dimensions for _ in texts]


def test_vector_search_rejects_runtime_model_mismatch(hybrid_env) -> None:
    reader = SearchIndexReader(
        hybrid_env.state,
        hybrid_env.cache,
        embedding_providers={"deterministic-fake": ProviderWithWrongModel()},
    )
    with pytest.raises(IntegrityFailure) as raised:
        DocumentSearchService(reader).search(request("vivienda", mode="vector"), read_context())
    assert code(raised.value) == "SEARCH_EMBEDDING_CONTRACT_MISMATCH"


def test_public_request_path_does_not_touch_object_store(hybrid_env) -> None:
    class ExplodingStore:
        def __getattr__(self, name):
            raise AssertionError(f"object store accessed: {name}")

    reader = SearchIndexReader(
        hybrid_env.state,
        hybrid_env.cache,
        embedding_providers={hybrid_env.provider.provider_id: hybrid_env.provider},
    )
    reader.object_store = ExplodingStore()
    assert DocumentSearchService(reader).search(request("vivienda"), read_context()).hits


def _corrupt_dataset(cache, version: str) -> None:
    dataset_root = cache.version_path("documents", version) / "dataset.lance"
    target = next(path for path in sorted(dataset_root.rglob("*")) if path.is_file())
    target.chmod(0o644)
    with target.open("ab") as writer:
        writer.write(b"corruption")


@pytest.mark.usefixtures("lance_runtime")
def test_corrupt_current_snapshot_falls_back_to_previous_local_version(tmp_path: Path) -> None:
    first = build_environment(tmp_path, version="v1", snapshot_id="snapshot-v1")
    second = build_environment(
        tmp_path,
        version="v2",
        snapshot_id="snapshot-v2",
        state=first.state,
        expected_current="v1",
    )
    _corrupt_dataset(second.cache, "v2")
    response = service(second).search(request("vivienda"), read_context())
    assert response.index_version == "v1"
    assert response.warnings == ["STALE_INDEX_FALLBACK:v1"]


@pytest.mark.usefixtures("lance_runtime")
def test_no_verified_current_or_previous_cache_fails_closed(tmp_path: Path) -> None:
    first = build_environment(tmp_path, version="v1", snapshot_id="snapshot-v1")
    second = build_environment(
        tmp_path,
        version="v2",
        snapshot_id="snapshot-v2",
        state=first.state,
        expected_current="v1",
    )
    _corrupt_dataset(second.cache, "v1")
    _corrupt_dataset(second.cache, "v2")
    with pytest.raises(DependencyUnavailable) as raised:
        service(second).search(request("vivienda"), read_context())
    assert code(raised.value) == "SEARCH_CACHE_UNAVAILABLE"


@pytest.mark.usefixtures("lance_runtime")
def test_rollback_atomically_restores_previous_pointer(tmp_path: Path) -> None:
    first = build_environment(tmp_path, version="v1", snapshot_id="snapshot-v1")
    second = build_environment(
        tmp_path,
        version="v2",
        snapshot_id="snapshot-v2",
        state=first.state,
        expected_current="v1",
    )
    result = SearchIndexPromoter(second.state, second.cache).rollback(
        "documents", "v1", run_context("rollback-v1")
    )
    assert result.prior_version == "v2"
    assert result.current_version == "v1"
    assert service(second).search(request("vivienda"), read_context()).index_version == "v1"


@pytest.mark.usefixtures("lance_runtime")
def test_promotion_compare_and_swap_rejects_stale_expected_current(tmp_path: Path) -> None:
    env = build_environment(tmp_path, promote=False)
    promoter = SearchIndexPromoter(env.state, env.cache)
    with pytest.raises(Conflict) as raised:
        promoter.promote(env.manifest, "unexpected", env.context)
    assert code(raised.value) == "VERSION_CONFLICT"


@pytest.mark.usefixtures("lance_runtime")
def test_local_cache_corruption_is_detected_directly(tmp_path: Path) -> None:
    env = build_environment(tmp_path)
    _corrupt_dataset(env.cache, "v1")
    with pytest.raises(IntegrityFailure) as raised:
        env.cache.validate("documents", "v1", expected_manifest=env.manifest)
    assert code(raised.value) == "SEARCH_CACHE_CORRUPT"


def test_search_result_limit_is_honored(hybrid_env) -> None:
    response = service(hybrid_env).search(request("la", top_k=1), read_context())
    assert len(response.hits) <= 1


def test_missing_embedding_provider_fails_vector_mode(hybrid_env) -> None:
    reader = SearchIndexReader(hybrid_env.state, hybrid_env.cache)
    with pytest.raises(DependencyUnavailable) as raised:
        DocumentSearchService(reader).search(request("vivienda", mode="vector"), read_context())
    assert code(raised.value) == "SEARCH_EMBEDDING_PROVIDER_UNAVAILABLE"


def test_cache_file_permissions_are_read_only(hybrid_env) -> None:
    entry = hybrid_env.cache.validate("documents", "v1")
    marker = entry.path / ".cpdi-search-cache.json"
    assert not (os.stat(marker).st_mode & 0o222)


def test_confidential_query_is_only_visible_to_matching_tenant_and_principal(hybrid_env) -> None:
    secured = service(hybrid_env, policy=privileged_policy())
    allowed = secured.search(
        request("proveedor embeddings"),
        read_context(principal="analyst", tenant="tenant-a"),
    )
    assert [hit.title for hit in allowed.hits] == ["Texto prohibido para proveedor externo"]
    denied = secured.search(
        request("proveedor embeddings"),
        read_context(principal="analyst", tenant="tenant-b"),
    )
    assert denied.hits == []


def test_fixture_chunks_cover_all_access_classes() -> None:
    assert {chunk.access_class for chunk in fixture_chunks()} == {
        "public",
        "restricted",
        "confidential",
    }
