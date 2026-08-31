"""Immutable raw-body and source-manifest preservation."""

from __future__ import annotations

import hashlib
import os
import tempfile
from collections.abc import Callable, Mapping
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from pathlib import Path

from cpdi_contracts import (
    ContractViolation,
    FetchRequest,
    HashRef,
    IntegrityFailure,
    ObjectMetadata,
    PreservedRawArtifact,
    RawArtifactManifest,
    RunContext,
    SourceAsset,
    canonical_json_dumps,
    canonical_json_hash,
)
from cpdi_ingest.http import FetchedResponse
from cpdi_object_store import ObjectStore, raw_body_key, raw_http_key, source_manifest_key

type AssetLoader = Callable[[str], SourceAsset]


def _hash_file(path: Path) -> tuple[HashRef, int]:
    digest = hashlib.sha256()
    size = 0
    with path.open("rb") as stream:
        while chunk := stream.read(1024 * 1024):
            digest.update(chunk)
            size += len(chunk)
    return HashRef(hex_digest=digest.hexdigest()), size


def _remove_file(path: Path) -> None:
    """Remove one disposable file without treating a directory as a spool."""

    if path.is_file() or path.is_symlink():
        path.unlink(missing_ok=True)


def _source_updated_at(headers: Mapping[str, str]) -> datetime | None:
    value = headers.get("last-modified")
    if not value:
        return None
    try:
        parsed = parsedate_to_datetime(value)
    except (TypeError, ValueError, OverflowError):
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)


class RawPreservationService:
    """Move a verified spool file into immutable storage and write its manifest."""

    def __init__(
        self,
        object_store: ObjectStore,
        asset_loader: AssetLoader,
        workspace: Path,
        *,
        software: Mapping[str, str] | None = None,
    ) -> None:
        self._store = object_store
        self._asset_loader = asset_loader
        self._workspace = Path(workspace).resolve(strict=False)
        self._workspace.mkdir(parents=True, exist_ok=True)
        self._software = dict(software or {"cpdi-ingest": "0.1.0"})

    def _put_bytes(self, payload: bytes, destination, content_type: str):
        temporary: Path | None = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="wb", prefix=".cpdi-raw-", dir=self._workspace, delete=False
            ) as stream:
                temporary = Path(stream.name)
                stream.write(payload)
                stream.flush()
                os.fsync(stream.fileno())
            return self._store.put_file(
                temporary,
                destination,
                ObjectMetadata(content_type=content_type),
            )
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)

    def preserve(
        self,
        request: FetchRequest,
        fetched: FetchedResponse,
        source_metadata: bytes | None,
        context: RunContext,
    ) -> PreservedRawArtifact:
        if context.dry_run:
            raise ContractViolation(
                "A dry-run context cannot preserve raw data.", code="DRY_RUN_WRITE"
            )
        if fetched.request != request:
            raise ContractViolation(
                "The fetched response does not belong to this request.",
                code="FETCH_REQUEST_MISMATCH",
            )
        spool = fetched.local_spool_path
        try:
            if not spool.is_file() or spool.is_symlink():
                raise IntegrityFailure(
                    "The bounded spool artifact is unavailable.", code="SPOOL_MISSING"
                )
            digest, size = _hash_file(spool)
            if digest != fetched.sha256 or size != fetched.size_bytes:
                raise IntegrityFailure(
                    "The bounded spool artifact changed.", code="SPOOL_INTEGRITY_FAILED"
                )

            asset = self._asset_loader(str(request.asset_id))
            if (
                asset.asset_id != request.asset_id
                or asset.source_system_id != request.source_system_id
            ):
                raise ContractViolation(
                    "Asset lineage does not match fetch request.", code="ASSET_LINEAGE"
                )

            body_ref = self._store.put_file(
                spool,
                raw_body_key(request.source_system_id, request.asset_id, fetched.sha256),
                ObjectMetadata(content_type=fetched.detected_content_type),
            )
            if body_ref.sha256 != fetched.sha256 or body_ref.size_bytes != fetched.size_bytes:
                raise IntegrityFailure(
                    "Stored raw body identity changed.", code="RAW_BODY_INTEGRITY_FAILED"
                )

            metadata_ref = None
            if source_metadata is not None:
                metadata_hash = HashRef(hex_digest=hashlib.sha256(source_metadata).hexdigest())
                metadata_ref = self._put_bytes(
                    source_metadata,
                    raw_http_key(request.source_system_id, request.asset_id, metadata_hash),
                    "application/json",
                )

            revision_seed = {
                "asset_id": str(request.asset_id),
                "body": body_ref.model_dump(mode="json"),
                "http": fetched.observation.model_dump(mode="json"),
                "pipeline_run_id": str(context.pipeline_run_id),
                "source_metadata": (
                    metadata_ref.model_dump(mode="json") if metadata_ref is not None else None
                ),
                "source_system_id": str(request.source_system_id),
            }
            revision_id = f"rev-{canonical_json_hash(revision_seed)[:40]}"
            manifest = RawArtifactManifest(
                source_system_id=request.source_system_id,
                asset_id=request.asset_id,
                revision_id=revision_id,
                external_id=asset.external_id,
                canonical_url=asset.canonical_url,
                access_class=asset.access_class,
                retrieved_at=fetched.observation.retrieved_at,
                source_updated_at=_source_updated_at(fetched.observation.selected_headers),
                http=fetched.observation,
                body=body_ref,
                source_metadata=metadata_ref,
                software=self._software,
                scan_run_id=None,
                pipeline_run_id=context.pipeline_run_id,
            )
            manifest_ref = self._put_bytes(
                canonical_json_dumps(manifest).encode("utf-8"),
                source_manifest_key(request.source_system_id, request.asset_id, revision_id),
                "application/json",
            )
            return PreservedRawArtifact(
                body=body_ref,
                source_metadata=metadata_ref,
                manifest=manifest,
                manifest_ref=manifest_ref,
            )
        finally:
            _remove_file(spool)


__all__ = ["RawPreservationService"]
