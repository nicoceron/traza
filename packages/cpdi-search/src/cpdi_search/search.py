"""Read-only, prefiltered lexical/vector/hybrid search over local Lance snapshots."""

from __future__ import annotations

import json
import math
from contextlib import contextmanager
from datetime import date
from typing import Any

from cpdi_contracts import (
    ContractViolation,
    DependencyUnavailable,
    EvidenceRef,
    IntegrityFailure,
    NotFound,
    ReadContext,
    SearchHit,
    SearchRequest,
    SearchResponse,
)
from cpdi_search.archive import DATASET_DIRECTORY_NAME, SearchSnapshotCache
from cpdi_search.common import validate_embeddings
from cpdi_search.lance_runtime import lance, match_query
from cpdi_search.models import (
    EmbeddingProvider,
    SearchAccessPolicy,
    SearchCacheEntry,
    SearchIndexCatalog,
    StaticSearchAccessPolicy,
)
from cpdi_search.projection import normalize_text

RESULT_COLUMNS = [
    "document_id",
    "chunk_id",
    "object_type",
    "object_id",
    "tenant_id",
    "title",
    "text",
    "source_revision_id",
    "access_class",
    "metadata_json",
    "evidence_json",
    "source_system_codes",
    "document_date",
]
SAFE_METADATA_FIELDS = frozenset(
    {
        "alternate_titles",
        "document_date",
        "end_offset",
        "geography_ids",
        "projection_version",
        "publisher_names",
        "quality_flags",
        "source_asset_id",
        "source_system_codes",
        "start_offset",
        "tags",
        "updated_at",
    }
)


def _literal(value: object) -> str:
    return "'" + str(value).replace("'", "''") + "'"


def _in(column: str, values: list[str]) -> str:
    return f"{column} IN ({', '.join(_literal(value) for value in values)})"


def _date_literal(value: date) -> str:
    return f"DATE {_literal(value.isoformat())}"


def _snippet(text: str, query: str, *, maximum: int = 280) -> str:
    if len(text) <= maximum:
        return text
    folded = text.casefold()
    tokens = [token for token in normalize_text(query).casefold().split() if token]
    positions = [folded.find(token) for token in tokens]
    positions = [position for position in positions if position >= 0]
    anchor = min(positions) if positions else 0
    start = max(0, anchor - maximum // 3)
    end = min(len(text), start + maximum)
    start = max(0, end - maximum)
    prefix = "…" if start else ""
    suffix = "…" if end < len(text) else ""
    return prefix + text[start:end].strip() + suffix


class LanceSearchSnapshot:
    """One immutable Lance handle bound to one authorization context."""

    def __init__(
        self,
        entry: SearchCacheEntry,
        context: ReadContext,
        access_policy: SearchAccessPolicy,
        embedding_provider: EmbeddingProvider | None,
        *,
        warnings: tuple[str, ...] = (),
    ) -> None:
        self.manifest = entry.manifest
        self._metadata = entry.metadata
        self._context = context
        self._access_policy = access_policy
        self._provider = embedding_provider
        self._warnings = warnings
        self._dataset = lance.dataset(entry.path / DATASET_DIRECTORY_NAME)
        self._active = True

    def _check(self) -> None:
        if not self._active:
            raise ContractViolation("Search snapshot is closed.", code="SESSION_CLOSED")

    def _allowed_classes(self, request: SearchRequest) -> list[str]:
        policy_allowed = set(self._access_policy.allowed_access_classes(self._context))
        if request.filters.access_classes:
            policy_allowed.intersection_update(request.filters.access_classes)
        return sorted(policy_allowed)

    def _predicate(self, request: SearchRequest, allowed: list[str]) -> str | None:
        if not allowed:
            return None
        clauses = [_in("access_class", allowed)]
        if self._context.tenant_id is None:
            clauses.append("tenant_id IS NULL")
        else:
            clauses.append(
                f"(tenant_id IS NULL OR tenant_id = {_literal(self._context.tenant_id)})"
            )
        if request.filters.object_types:
            clauses.append(_in("object_type", sorted(set(request.filters.object_types))))
        if request.filters.source_system_ids:
            values = sorted({str(value) for value in request.filters.source_system_ids})
            clauses.append(
                "array_has_any(source_system_codes, "
                f"[{', '.join(_literal(value) for value in values)}])"
            )
        if request.filters.date_from is not None:
            clauses.append(f"document_date >= {_date_literal(request.filters.date_from)}")
        if request.filters.date_to is not None:
            clauses.append(f"document_date <= {_date_literal(request.filters.date_to)}")
        return " AND ".join(clauses)

    def _fts(self, query: str, predicate: str, limit: int) -> list[dict[str, Any]]:
        table = self._dataset.scanner(
            columns=[*RESULT_COLUMNS, "_score"],
            filter=predicate,
            full_text_query=match_query(query, "search_text"),
            prefilter=True,
            limit=limit,
            disable_scoring_autoprojection=True,
        ).to_table()
        return table.to_pylist()

    def _query_vector(self, query: str) -> list[float]:
        if self._provider is None:
            raise DependencyUnavailable(
                "The current search embedding provider is unavailable.",
                code="SEARCH_EMBEDDING_PROVIDER_UNAVAILABLE",
            )
        if (
            self._provider.model != self.manifest.embedding_model
            or self._provider.dimensions != self.manifest.embedding_dimensions
            or self._provider.provider_id != self._metadata.embedding_provider_id
        ):
            raise IntegrityFailure(
                "Search embedding provider does not match the current index.",
                code="SEARCH_EMBEDDING_CONTRACT_MISMATCH",
            )
        return validate_embeddings(self._provider.embed([query]), 1, self._provider.dimensions)[0]

    def _vector(self, query: str, predicate: str, limit: int) -> list[dict[str, Any]]:
        if self.manifest.vector_column is None:
            raise ContractViolation(
                "The current search snapshot has no vector index.",
                code="VECTOR_INDEX_UNAVAILABLE",
            )
        vector = self._query_vector(query)
        table = self._dataset.scanner(
            columns=[*RESULT_COLUMNS, "_distance"],
            filter=predicate,
            nearest={
                "column": self.manifest.vector_column,
                "q": vector,
                "k": limit,
                "metric": "cosine",
                "use_index": True,
            },
            prefilter=True,
            limit=limit,
            disable_scoring_autoprojection=True,
        ).to_table()
        return table.to_pylist()

    def _authorized(self, row: dict[str, Any], allowed: set[str]) -> bool:
        if row["access_class"] not in allowed:
            return False
        tenant = row.get("tenant_id")
        return tenant is None or (
            self._context.tenant_id is not None and tenant == self._context.tenant_id
        )

    @staticmethod
    def _metadata_for_release(row: dict[str, Any]) -> dict[str, Any]:
        try:
            raw = json.loads(row["metadata_json"])
        except (TypeError, json.JSONDecodeError):
            raise IntegrityFailure(
                "Indexed search metadata is invalid.", code="SEARCH_INDEX_CORRUPT"
            ) from None
        if not isinstance(raw, dict):
            raise IntegrityFailure(
                "Indexed search metadata is invalid.", code="SEARCH_INDEX_CORRUPT"
            )
        return {key: raw[key] for key in sorted(raw) if key in SAFE_METADATA_FIELDS}

    def _hit(
        self,
        row: dict[str, Any],
        query: str,
        *,
        score: float,
        fts_score: float | None,
        vector_distance: float | None,
    ) -> SearchHit:
        if not math.isfinite(score):
            raise IntegrityFailure("Search score is invalid.", code="SEARCH_INDEX_CORRUPT")
        try:
            evidence = EvidenceRef.model_validate(json.loads(row["evidence_json"]))
        except (TypeError, ValueError, json.JSONDecodeError):
            raise IntegrityFailure(
                "Indexed search evidence is invalid.", code="SEARCH_EVIDENCE_INVALID"
            ) from None
        return SearchHit(
            document_id=row["document_id"],
            chunk_id=row["chunk_id"],
            title=row["title"],
            snippet=_snippet(row["text"], query),
            score=score,
            fts_score=fts_score,
            vector_distance=vector_distance,
            evidence=evidence,
            metadata=self._metadata_for_release(row),
        )

    def search(self, request: SearchRequest) -> SearchResponse:
        self._check()
        query = normalize_text(request.query)
        if not query:
            raise ContractViolation("Search query is empty.", code="SEARCH_QUERY_EMPTY")
        if len(query) > 4096:
            raise ContractViolation("Search query is too long.", code="SEARCH_QUERY_TOO_LONG")
        allowed = self._allowed_classes(request)
        predicate = self._predicate(request, allowed)
        warnings = list(self._warnings)
        if predicate is None:
            return SearchResponse(
                index_version=self.manifest.index_version,
                hits=[],
                warnings=[*warnings, "NO_AUTHORIZED_ACCESS_CLASS"],
                trace_id=self._context.trace_id,
            )
        allowed_set = set(allowed)
        candidate_limit = min(500, max(request.top_k * 5, request.top_k))
        mode = request.mode
        if mode == "hybrid" and self.manifest.vector_column is None:
            mode = "fts"
            warnings.append("VECTOR_UNAVAILABLE_FTS_FALLBACK")

        hits: list[SearchHit] = []
        if mode == "fts":
            for row in self._fts(query, predicate, request.top_k):
                if not self._authorized(row, allowed_set):
                    raise IntegrityFailure(
                        "Lance returned a row outside the authorization filter.",
                        code="SEARCH_AUTHORIZATION_FILTER_FAILURE",
                    )
                raw_score = float(row["_score"])
                hits.append(
                    self._hit(
                        row,
                        query,
                        score=raw_score,
                        fts_score=raw_score,
                        vector_distance=None,
                    )
                )
        elif mode == "vector":
            for row in self._vector(query, predicate, request.top_k):
                if not self._authorized(row, allowed_set):
                    raise IntegrityFailure(
                        "Lance returned a row outside the authorization filter.",
                        code="SEARCH_AUTHORIZATION_FILTER_FAILURE",
                    )
                distance = float(row["_distance"])
                hits.append(
                    self._hit(
                        row,
                        query,
                        score=1.0 / (1.0 + max(0.0, distance)),
                        fts_score=None,
                        vector_distance=distance,
                    )
                )
        else:
            lexical = self._fts(query, predicate, candidate_limit)
            vector = self._vector(query, predicate, candidate_limit)
            fused: dict[str, dict[str, Any]] = {}
            for rank, row in enumerate(lexical, start=1):
                if not self._authorized(row, allowed_set):
                    raise IntegrityFailure(
                        "Lance returned a row outside the authorization filter.",
                        code="SEARCH_AUTHORIZATION_FILTER_FAILURE",
                    )
                fused[row["chunk_id"]] = {
                    "row": row,
                    "score": 1.0 / (60 + rank),
                    "fts_score": float(row["_score"]),
                    "vector_distance": None,
                }
            for rank, row in enumerate(vector, start=1):
                if not self._authorized(row, allowed_set):
                    raise IntegrityFailure(
                        "Lance returned a row outside the authorization filter.",
                        code="SEARCH_AUTHORIZATION_FILTER_FAILURE",
                    )
                candidate = fused.setdefault(
                    row["chunk_id"],
                    {
                        "row": row,
                        "score": 0.0,
                        "fts_score": None,
                        "vector_distance": None,
                    },
                )
                candidate["score"] += 1.0 / (60 + rank)
                candidate["vector_distance"] = float(row["_distance"])
            ordered = sorted(
                fused.values(),
                key=lambda item: (-float(item["score"]), item["row"]["chunk_id"]),
            )[: request.top_k]
            hits = [
                self._hit(
                    item["row"],
                    query,
                    score=float(item["score"]),
                    fts_score=item["fts_score"],
                    vector_distance=item["vector_distance"],
                )
                for item in ordered
            ]
        return SearchResponse(
            index_version=self.manifest.index_version,
            hits=hits,
            warnings=warnings,
            trace_id=self._context.trace_id,
        )

    def close(self) -> None:
        self._active = False
        self._dataset = None  # type: ignore[assignment]


class SearchIndexReader:
    """Resolve P04 pointers to local cache only, with last-good local fallback."""

    def __init__(
        self,
        catalog: SearchIndexCatalog,
        cache: SearchSnapshotCache,
        *,
        access_policy: SearchAccessPolicy | None = None,
        embedding_providers: dict[str, EmbeddingProvider] | None = None,
    ) -> None:
        self._catalog = catalog
        self._cache = cache
        self._access_policy = access_policy or StaticSearchAccessPolicy()
        self._providers = dict(embedding_providers or {})

    @contextmanager
    def open_current(self, index_name: str, context: ReadContext):
        with self._catalog.read(context) as session:
            current = session.search_indexes.current(index_name)
            previous = session.search_indexes.previous(index_name)
        if current is None:
            raise NotFound("No current search index is published.", code="SEARCH_INDEX_NOT_FOUND")
        warning: tuple[str, ...] = ()
        try:
            entry = self._cache.validate(
                current.index_name,
                current.index_version,
                expected_manifest=current.manifest,
            )
        except IntegrityFailure as current_error:
            if previous is None:
                raise DependencyUnavailable(
                    "The current local search snapshot is unavailable.",
                    code="SEARCH_CACHE_UNAVAILABLE",
                ) from current_error
            try:
                entry = self._cache.validate(
                    previous.index_name,
                    previous.index_version,
                    expected_manifest=previous.manifest,
                )
            except IntegrityFailure as previous_error:
                raise DependencyUnavailable(
                    "No verified local search snapshot is available.",
                    code="SEARCH_CACHE_UNAVAILABLE",
                ) from previous_error
            warning = (f"STALE_INDEX_FALLBACK:{previous.index_version}",)
        provider = None
        if entry.metadata.embedding_provider_id is not None:
            provider = self._providers.get(entry.metadata.embedding_provider_id)
        snapshot = LanceSearchSnapshot(
            entry,
            context,
            self._access_policy,
            provider,
            warnings=warning,
        )
        try:
            yield snapshot
        finally:
            snapshot.close()


class DocumentSearchService:
    def __init__(self, reader: SearchIndexReader, *, index_name: str = "documents") -> None:
        self._reader = reader
        self._index_name = index_name

    def search(self, request: SearchRequest, context: ReadContext) -> SearchResponse:
        with self._reader.open_current(self._index_name, context) as snapshot:
            return snapshot.search(request)


__all__ = ["DocumentSearchService", "LanceSearchSnapshot", "SearchIndexReader"]
