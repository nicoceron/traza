"""Canonical `silver.document_chunk` source adapters."""

from __future__ import annotations

import json
from collections.abc import Iterable, Sequence
from typing import Any

from cpdi_contracts import (
    ContractViolation,
    DocumentChunk,
    HashRef,
    ReadContext,
    RunContext,
    SearchBuildRequest,
)
from cpdi_search.models import DocumentChunkSourceSnapshot


class InMemoryDocumentChunkSource:
    def __init__(self, source_snapshot_id: str, chunks: Sequence[DocumentChunk]) -> None:
        self.source_snapshot_id = source_snapshot_id
        self.chunks = tuple(chunks)

    def load(self, request: SearchBuildRequest, context: RunContext) -> DocumentChunkSourceSnapshot:
        del context
        if request.source_snapshot_id != self.source_snapshot_id:
            raise ContractViolation(
                "The requested document snapshot is not available.",
                code="SOURCE_SNAPSHOT_MISMATCH",
            )
        return DocumentChunkSourceSnapshot(
            source_snapshot_id=self.source_snapshot_id,
            source_row_count=len(self.chunks),
            chunks=iter(self.chunks),
        )


def _json_value(value: Any, fallback: Any) -> Any:
    if value is None:
        return fallback
    if isinstance(value, str):
        try:
            return json.loads(value)
        except json.JSONDecodeError:
            return fallback
    return value


def _row_to_chunk(row: dict[str, Any]) -> DocumentChunk:
    metadata = {
        "source_asset_id": row.get("source_asset_id"),
        "start_offset": row.get("start_offset"),
        "end_offset": row.get("end_offset"),
        "alternate_titles": row.get("alternate_titles") or [],
        "publisher_names": row.get("publisher_names") or [],
        "tags": row.get("tags") or [],
        "geography_ids": row.get("geography_ids") or [],
        "source_system_codes": row.get("source_system_codes") or [],
        "quality_flags": row.get("quality_flags") or [],
        "evidence_ref": _json_value(row.get("evidence_ref_json"), {}),
        "projection_version": row.get("projection_version"),
        "updated_at": (
            row["updated_at"].isoformat() if hasattr(row.get("updated_at"), "isoformat") else None
        ),
    }
    return DocumentChunk(
        document_id=str(row["document_id"]),
        chunk_id=str(row["chunk_id"]),
        object_type=str(row["object_type"]),
        object_id=str(row["object_id"]),
        tenant_id=None if row.get("tenant_id") is None else str(row["tenant_id"]),
        title="" if row.get("title") is None else str(row["title"]),
        text=str(row["text"]),
        language="und" if row.get("language") is None else str(row["language"]),
        ordinal=int(row["chunk_ordinal"]),
        source_revision_id=str(row["source_revision_id"]),
        access_class=str(row["access_class"]),
        content_hash=HashRef(hex_digest=str(row["text_hash"])),
        metadata=metadata,
    )


class LakeDocumentChunkSource:
    """Read one pinned canonical chunk snapshot through the P06 reader service."""

    _QUERY = """
        SELECT chunk_id, object_type, object_id, tenant_id, source_asset_id,
               source_revision_id, document_id, chunk_ordinal, start_offset, end_offset,
               title, text, alternate_titles, publisher_names, tags, geography_ids,
               source_system_codes, access_class, quality_flags, language,
               evidence_ref_json, text_hash, projection_version, updated_at
        FROM silver.document_chunk
        ORDER BY document_id, chunk_ordinal, chunk_id
    """

    def __init__(self, reader_factory: Any) -> None:
        self._reader_factory = reader_factory

    def load(self, request: SearchBuildRequest, context: RunContext) -> DocumentChunkSourceSnapshot:
        read_context = ReadContext(
            trace_id=context.trace_id,
            principal_id=context.requested_by,
            purpose_code="search_index_build",
        )
        with self._reader_factory.open(read_context, purpose="search") as reader:
            snapshot = reader.current_snapshot(request.source_table)
            if str(snapshot.snapshot_id) != request.source_snapshot_id:
                raise ContractViolation(
                    "The canonical document table moved after the build was planned.",
                    code="SOURCE_SNAPSHOT_MISMATCH",
                )
            table = reader.execute_arrow(self._QUERY)
        chunks: Iterable[DocumentChunk] = (_row_to_chunk(row) for row in table.to_pylist())
        return DocumentChunkSourceSnapshot(
            source_snapshot_id=str(snapshot.snapshot_id),
            source_row_count=int(snapshot.row_count),
            chunks=chunks,
        )


__all__ = ["InMemoryDocumentChunkSource", "LakeDocumentChunkSource"]
