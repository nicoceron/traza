"""Canonical document projection and deterministic text chunking."""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable

from cpdi_contracts import ContractViolation, DocumentChunk
from cpdi_search.common import hash_json, hash_text
from cpdi_search.models import SourceDocument

WHITESPACE_RE = re.compile(r"[\t\f\v ]+")
BLANK_LINES_RE = re.compile(r"\n[\t ]*\n(?:[\t ]*\n)+")
BOUNDARIES = ("\n\n", "\n", ". ", "? ", "! ", "; ", ", ", " ")


def normalize_text(value: str) -> str:
    """Normalize text without changing semantically meaningful paragraph breaks."""

    text = unicodedata.normalize("NFKC", value).replace("\r\n", "\n").replace("\r", "\n")
    lines = [WHITESPACE_RE.sub(" ", line).strip() for line in text.split("\n")]
    text = "\n".join(lines).strip()
    return BLANK_LINES_RE.sub("\n\n", text)


def _chunk_end(text: str, start: int, maximum: int, minimum: int) -> int:
    hard_end = min(len(text), start + maximum)
    if hard_end == len(text):
        return hard_end
    floor = min(hard_end, start + minimum)
    window = text[floor:hard_end]
    for boundary in BOUNDARIES:
        offset = window.rfind(boundary)
        if offset >= 0:
            return floor + offset + len(boundary.rstrip())
    return hard_end


class DocumentChunkProjector:
    """Turn approved source documents into stable canonical chunks."""

    projection_version = "document-chunk-v1"

    def __init__(
        self,
        *,
        maximum_characters: int = 1_200,
        overlap_characters: int = 120,
        minimum_characters: int = 300,
    ) -> None:
        if maximum_characters < 64:
            raise ValueError("CHUNK_MAXIMUM_INVALID")
        if overlap_characters < 0 or overlap_characters >= maximum_characters:
            raise ValueError("CHUNK_OVERLAP_INVALID")
        if minimum_characters < 1 or minimum_characters > maximum_characters:
            raise ValueError("CHUNK_MINIMUM_INVALID")
        self.maximum_characters = maximum_characters
        self.overlap_characters = overlap_characters
        self.minimum_characters = minimum_characters

    def project(self, document: SourceDocument) -> tuple[DocumentChunk, ...]:
        if not document.revision_approved:
            raise ContractViolation(
                "Only approved source revisions may be projected.",
                code="SOURCE_REVISION_NOT_APPROVED",
            )
        text = normalize_text(document.text)
        title = normalize_text(document.title)
        if not text:
            raise ContractViolation("Document text is empty.", code="DOCUMENT_TEXT_EMPTY")
        if not document.document_id or not document.source_revision_id:
            raise ContractViolation(
                "Document and source revision identifiers are required.",
                code="DOCUMENT_IDENTITY_INVALID",
            )

        chunks: list[DocumentChunk] = []
        start = 0
        ordinal = 0
        while start < len(text):
            while start < len(text) and text[start].isspace():
                start += 1
            if start >= len(text):
                break
            end = _chunk_end(
                text,
                start,
                self.maximum_characters,
                self.minimum_characters,
            )
            while end > start and text[end - 1].isspace():
                end -= 1
            chunk_text = text[start:end]
            content_hash = hash_text(chunk_text)
            identity = {
                "document_id": document.document_id,
                "source_revision_id": document.source_revision_id,
                "ordinal": ordinal,
                "start_offset": start,
                "end_offset": end,
                "content_hash": content_hash.hex_digest,
                "projection_version": self.projection_version,
            }
            chunk_id = f"chunk_{hash_json(identity).hex_digest}"
            metadata = {
                **dict(document.metadata),
                "start_offset": start,
                "end_offset": end,
                "projection_version": self.projection_version,
            }
            chunks.append(
                DocumentChunk(
                    document_id=document.document_id,
                    chunk_id=chunk_id,
                    object_type=document.object_type,
                    object_id=document.object_id,
                    tenant_id=document.tenant_id,
                    title=title,
                    text=chunk_text,
                    language=document.language or "und",
                    ordinal=ordinal,
                    source_revision_id=document.source_revision_id,
                    access_class=document.access_class,
                    content_hash=content_hash,
                    metadata=metadata,
                )
            )
            ordinal += 1
            if end >= len(text):
                break
            next_start = max(start + 1, end - self.overlap_characters)
            start = next_start
        return tuple(chunks)

    def project_many(self, documents: Iterable[SourceDocument]) -> Iterable[DocumentChunk]:
        for document in documents:
            yield from self.project(document)


__all__ = ["DocumentChunkProjector", "normalize_text"]
