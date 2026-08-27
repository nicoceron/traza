"""Atomic P04 current-pointer promotion and rollback."""

from __future__ import annotations

from cpdi_contracts import (
    IntegrityFailure,
    NotFound,
    ReadContext,
    RunContext,
    SearchIndexManifest,
    SearchPromotionResult,
)
from cpdi_search.archive import SearchIndexRestorer, SearchSnapshotCache
from cpdi_search.models import SearchIndexCatalog


class SearchIndexPromoter:
    def __init__(
        self,
        catalog: SearchIndexCatalog,
        cache: SearchSnapshotCache,
        *,
        restorer: SearchIndexRestorer | None = None,
    ) -> None:
        self._catalog = catalog
        self._cache = cache
        self._restorer = restorer

    def _ensure_cache(self, manifest: SearchIndexManifest, context: RunContext) -> None:
        try:
            self._cache.validate(
                manifest.index_name,
                manifest.index_version,
                expected_manifest=manifest,
            )
        except IntegrityFailure:
            if self._restorer is None:
                raise
            self._restorer.restore(manifest, context)

    def promote(
        self,
        manifest: SearchIndexManifest,
        expected_current: str | None,
        context: RunContext,
    ) -> SearchPromotionResult:
        self._ensure_cache(manifest, context)
        with self._catalog.write(context) as session:
            session.search_indexes.register_build(manifest)
            record = session.search_indexes.promote(
                manifest.index_name,
                manifest.index_version,
                expected_current,
            )
        if record.promoted_at is None:
            raise IntegrityFailure(
                "Catalog did not record the search promotion timestamp.",
                code="SEARCH_PROMOTION_INVALID",
            )
        return SearchPromotionResult(
            index_name=manifest.index_name,
            prior_version=expected_current,
            current_version=manifest.index_version,
            manifest_hash=manifest.manifest_hash,
            promoted_at=record.promoted_at,
        )

    def rollback(
        self, index_name: str, target_version: str, context: RunContext
    ) -> SearchPromotionResult:
        read_context = ReadContext(
            trace_id=context.trace_id,
            principal_id=context.requested_by,
            purpose_code="search_index_rollback",
        )
        with self._catalog.read(read_context) as session:
            current = session.search_indexes.current(index_name)
            previous = session.search_indexes.previous(index_name)
        if current is None:
            raise NotFound("No current search index exists.", code="SEARCH_INDEX_NOT_FOUND")
        if current.index_version == target_version:
            target = current
        elif previous is not None and previous.index_version == target_version:
            target = previous
        else:
            raise NotFound(
                "Rollback target is not the retained current or previous index.",
                code="SEARCH_ROLLBACK_TARGET_NOT_FOUND",
            )
        self._ensure_cache(target.manifest, context)
        with self._catalog.write(context) as session:
            record = session.search_indexes.promote(
                index_name,
                target_version,
                current.index_version,
            )
        if record.promoted_at is None:
            raise IntegrityFailure(
                "Catalog did not record the search rollback timestamp.",
                code="SEARCH_PROMOTION_INVALID",
            )
        return SearchPromotionResult(
            index_name=index_name,
            prior_version=current.index_version,
            current_version=target_version,
            manifest_hash=target.manifest.manifest_hash,
            promoted_at=record.promoted_at,
        )


__all__ = ["SearchIndexPromoter"]
