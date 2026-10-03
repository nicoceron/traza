from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
from cpdi_search_test_helpers import DeterministicFakeEmbeddingProvider

from cpdi_catalog_state import SQLiteCatalogState
from cpdi_contracts import DependencyUnavailable, RunContext, SearchBuildRequest
from cpdi_object_store import LocalFilesystemObjectStore, search_snapshot_prefix
from cpdi_search import (
    DocumentChunkProjector,
    InMemoryDocumentChunkSource,
    SearchIndexBuilder,
    SearchIndexPromoter,
    SearchSnapshotCache,
    SourceDocument,
    require_lance_cpu,
)

ROOT = Path(__file__).resolve().parents[3]
FIXTURES = ROOT / "fixtures" / "search"
NOW = datetime(2026, 8, 27, 12, 0, tzinfo=UTC)


class FixedClock:
    def __init__(self) -> None:
        self.value = NOW

    def now_utc(self) -> datetime:
        value = self.value
        self.value += timedelta(microseconds=1)
        return value


class SequentialIds:
    def __init__(self) -> None:
        self.value = 0

    def new_uuid(self) -> str:
        self.value += 1
        return f"{self.value:08d}"


def fixture_documents() -> tuple[SourceDocument, ...]:
    payload = json.loads((FIXTURES / "documents.json").read_text(encoding="utf-8"))
    return tuple(SourceDocument(**item) for item in payload["documents"])


def fixture_chunks():
    projector = DocumentChunkProjector(
        maximum_characters=500,
        minimum_characters=100,
        overlap_characters=40,
    )
    return tuple(projector.project_many(fixture_documents()))


def run_context(version: str, *, dry_run: bool = False) -> RunContext:
    return RunContext(
        trace_id=f"trace-{version}",
        pipeline_run_id=f"pipeline-{version}",
        package_id="P16",
        idempotency_key=f"search-build-{version}",
        requested_by="search-test",
        dry_run=dry_run,
    )


def build_environment(
    root: Path,
    *,
    mode: str = "hybrid",
    version: str = "v1",
    snapshot_id: str = "snapshot-documents-1",
    chunks=None,
    promote: bool = True,
    object_store=None,
    state: SQLiteCatalogState | None = None,
    expected_current: str | None = None,
):
    chunks = fixture_chunks() if chunks is None else tuple(chunks)
    provider = DeterministicFakeEmbeddingProvider(16)
    store = object_store or LocalFilesystemObjectStore(root / "objects")
    cache = SearchSnapshotCache(root / "cache")
    builder = SearchIndexBuilder(
        source=InMemoryDocumentChunkSource(snapshot_id, chunks),
        object_store=store,
        cache=cache,
        build_root=root / "build",
        embedding_providers={provider.provider_id: provider},
        clock=FixedClock(),
    )
    request = SearchBuildRequest(
        index_name="documents",
        index_version=version,
        source_snapshot_id=snapshot_id,
        mode=mode,
        embedding_provider_id=provider.provider_id if mode == "hybrid" else None,
        embedding_model=provider.model if mode == "hybrid" else None,
        embedding_dimensions=provider.dimensions if mode == "hybrid" else None,
        object_prefix=search_snapshot_prefix("documents", version),
    )
    context = run_context(version)
    manifest = builder.build(request, context)
    catalog = state or SQLiteCatalogState(
        root / "catalog.sqlite",
        clock=FixedClock(),
        id_factory=SequentialIds(),
        artifact_validator=lambda _manifest: True,
    )
    if state is None:
        catalog.initialize()
    if promote:
        SearchIndexPromoter(catalog, cache).promote(manifest, expected_current, context)
    return SimpleNamespace(
        root=root,
        chunks=chunks,
        provider=provider,
        store=store,
        cache=cache,
        builder=builder,
        request=request,
        context=context,
        manifest=manifest,
        state=catalog,
    )


@pytest.fixture(scope="session")
def lance_runtime() -> None:
    """Skip a test that executes Lance where cpdi_search refuses to load it.

    The published Linux x86_64 Lance wheel executes AVX2 instructions on import,
    so the runtime guard refuses it on CPUs without AVX2 (LANCE_CPU_UNSUPPORTED)
    instead of letting the process crash. Such tests are skipped there with the
    guard's code and message; everywhere else they run and must pass.
    """
    try:
        require_lance_cpu()
    except DependencyUnavailable as error:
        detail = error.to_error_detail()
        pytest.skip(f"{detail.code}: {detail.safe_message}")


@pytest.fixture(scope="module")
def hybrid_env(tmp_path_factory, lance_runtime):
    return build_environment(tmp_path_factory.mktemp("hybrid-search"))


@pytest.fixture(scope="module")
def fts_env(tmp_path_factory, lance_runtime):
    return build_environment(tmp_path_factory.mktemp("fts-search"), mode="fts")
