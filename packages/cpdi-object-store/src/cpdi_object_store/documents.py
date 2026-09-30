"""Tenant-scoped storage for quarantined customer documents.

This is the only P03 surface that may purge final objects, and only under the
``tenant-documents/`` prefix, only for the exact referenced bytes and only when the
underlying store was composed with that purge prefix.
"""

from __future__ import annotations

from pathlib import Path
from typing import BinaryIO

from cpdi_contracts import (
    DependencyCheck,
    HashRef,
    IntegrityFailure,
    ObjectKey,
    ObjectMetadata,
    ObjectRef,
)
from cpdi_contracts.documents import StoredObject
from cpdi_object_store.keys import TENANT_DOCUMENT_PREFIX, tenant_document_key
from cpdi_object_store.protocol import ObjectStore


class TenantDocumentStore:
    def __init__(self, store: ObjectStore, *, bucket: str) -> None:
        if not bucket or len(bucket) > 128:
            raise ValueError("DOCUMENT_BUCKET_INVALID")
        self._store = store
        self._bucket = bucket

    def reference(
        self, tenant_id: str, document_id: str, sha256: str, size_bytes: int
    ) -> StoredObject:
        key = tenant_document_key(tenant_id, document_id, sha256)
        return StoredObject(bucket=self._bucket, key=key.root, sha256=sha256, size_bytes=size_bytes)

    def _ref(self, stored: StoredObject) -> ObjectRef:
        if stored.bucket != self._bucket or not stored.key.startswith(TENANT_DOCUMENT_PREFIX):
            raise IntegrityFailure("Document object scope is invalid.", code="DOCUMENT_SCOPE")
        return ObjectRef(
            bucket=stored.bucket,
            key=ObjectKey(stored.key),
            sha256=HashRef(hex_digest=stored.sha256),
            size_bytes=stored.size_bytes,
        )

    def put(self, source: Path, stored: StoredObject, media_type: str) -> StoredObject:
        ref = self._store.put_file(
            source,
            self._ref(stored).key,
            ObjectMetadata(
                content_type=media_type,
                cache_control="no-store, private",
                content_disposition="attachment",
            ),
        )
        if (ref.bucket, ref.sha256.hex_digest, ref.size_bytes) != (
            stored.bucket,
            stored.sha256,
            stored.size_bytes,
        ):
            raise IntegrityFailure(
                "Stored document differs from the verified upload.",
                code="DOCUMENT_STORE_INTEGRITY",
            )
        return stored

    def open(self, stored: StoredObject) -> BinaryIO:
        return self._store.open_reader(self._ref(stored))

    def purge(self, stored: StoredObject) -> bool:
        return self._store.delete_object(self._ref(stored))

    def check(self) -> DependencyCheck:
        return self._store.check()


__all__ = ["TenantDocumentStore"]
