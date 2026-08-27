"""Conservative reconciliation for interrupted fetch transactions."""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime

from cpdi_contracts import (
    Clock,
    ObjectRef,
    OrphanRawObject,
    RawArtifactManifest,
    ReconciliationResult,
    RunContext,
)
from cpdi_object_store import ObjectStore

type ManifestResolver = Callable[[ObjectRef], tuple[object, RawArtifactManifest] | None]
type ManifestRegistrar = Callable[[RawArtifactManifest, RunContext], object]


class FetchReconciler:
    def __init__(
        self,
        object_store: ObjectStore,
        *,
        clock: Clock,
        manifest_resolver: ManifestResolver | None = None,
        manifest_registrar: ManifestRegistrar | None = None,
    ) -> None:
        self._store = object_store
        self._clock = clock
        self._resolve_manifest = manifest_resolver
        self._register_manifest = manifest_registrar

    @staticmethod
    def _ref(stat) -> ObjectRef:
        return ObjectRef(
            bucket=stat.bucket,
            key=stat.key,
            sha256=stat.sha256,
            size_bytes=stat.size_bytes,
            content_type=stat.metadata.content_type,
            etag=stat.etag,
        )

    @staticmethod
    def _same_object(left: ObjectRef, right: ObjectRef) -> bool:
        return (
            left.bucket == right.bucket
            and left.key == right.key
            and left.sha256 == right.sha256
            and left.size_bytes == right.size_bytes
        )

    def find_orphans(self, older_than: datetime, limit: int) -> list[OrphanRawObject]:
        found: list[OrphanRawObject] = []
        for prefix in ("staging/", "raw/"):
            for stat in self._store.list_prefix(prefix, limit=max(1, limit - len(found))):
                if len(found) >= limit:
                    return found
                if stat.last_modified is None or stat.last_modified >= older_than:
                    continue
                ref = self._ref(stat)
                if prefix == "staging/":
                    found.append(
                        OrphanRawObject(
                            object_ref=ref,
                            expected_manifest_key=None,
                            source_system_id=None,
                            asset_id=None,
                            first_observed_at=stat.last_modified,
                            classification="staging",
                        )
                    )
                    continue
                resolved = self._resolve_manifest(ref) if self._resolve_manifest else None
                if resolved is None:
                    found.append(
                        OrphanRawObject(
                            object_ref=ref,
                            expected_manifest_key=None,
                            source_system_id=None,
                            asset_id=None,
                            first_observed_at=stat.last_modified,
                            classification="unknown",
                        )
                    )
                    continue
                manifest_key, manifest = resolved
                found.append(
                    OrphanRawObject(
                        object_ref=ref,
                        expected_manifest_key=manifest_key,
                        source_system_id=manifest.source_system_id,
                        asset_id=manifest.asset_id,
                        first_observed_at=stat.last_modified,
                        classification="manifest_without_catalog",
                    )
                )
        return found

    def reconcile(self, orphan: OrphanRawObject, context: RunContext) -> ReconciliationResult:
        now = self._clock.now_utc()
        if orphan.classification == "staging":
            count = self._store.delete_staging(orphan.object_ref.key.root)
            return ReconciliationResult(
                object_ref=orphan.object_ref,
                action="staging_deleted" if count else "no_op",
                revision_id=None,
                safe_code=None if count else "STAGING_OBJECT_MISSING",
                completed_at=now,
            )
        if orphan.classification == "manifest_without_catalog" and self._resolve_manifest:
            resolved = self._resolve_manifest(orphan.object_ref)
            if resolved is not None and self._register_manifest is not None:
                _key, manifest = resolved
                if not self._same_object(manifest.body, orphan.object_ref):
                    return ReconciliationResult(
                        object_ref=orphan.object_ref,
                        action="retained_for_review",
                        revision_id=None,
                        safe_code="ORPHAN_MANIFEST_BODY_MISMATCH",
                        completed_at=now,
                    )
                self._register_manifest(manifest, context)
                return ReconciliationResult(
                    object_ref=orphan.object_ref,
                    action="catalog_registered",
                    revision_id=manifest.revision_id,
                    safe_code=None,
                    completed_at=now,
                )
        return ReconciliationResult(
            object_ref=orphan.object_ref,
            action="retained_for_review",
            revision_id=None,
            safe_code="IMMUTABLE_RAW_NOT_DELETED",
            completed_at=now,
        )


__all__ = ["FetchReconciler"]
