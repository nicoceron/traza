"""Bounded XML/DDI, HTML, text, and PDF-metadata parsers."""

from __future__ import annotations

import codecs
import json
from collections.abc import Iterator
from html.parser import HTMLParser
from pathlib import Path
from typing import ClassVar

import pyarrow as pa
from defusedxml import ElementTree as et
from defusedxml.common import DefusedXmlException

from cpdi_contracts import (
    LocalArtifact,
    ParsedBatch,
    ParseInspection,
    ParserPlan,
    UnsupportedResource,
)
from cpdi_parsers.base import BaseParser


def _local_name(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


class XmlDdiParser(BaseParser):
    parser_id = "xml-ddi"
    supported_media_types = frozenset({"application/xml", "text/xml", "application/ddi+xml"})
    supported_extensions = frozenset({".xml", ".ddi"})

    def inspect(self, artifact: LocalArtifact) -> ParseInspection:
        with artifact.local_path.open("rb") as stream:
            prefix = stream.read(65536).lstrip()
        confidence = 0.9 if prefix.startswith(b"<?xml") or prefix.startswith(b"<") else 0.0
        if (
            not confidence
            and Path(artifact.filename).suffix.casefold() in self.supported_extensions
        ):
            confidence = 0.4
        warnings = []
        upper = prefix.upper()
        if b"<!DOCTYPE" in upper or b"<!ENTITY" in upper:
            warnings.append("XML_DTD_OR_ENTITY_FORBIDDEN")
        return ParseInspection(
            parser_id=self.parser_id,
            confidence=confidence,
            detected_media_type=artifact.media_type or "application/xml",
            detected_encoding="utf-8",
            warning_codes=warnings,
        )

    def _batches(self, artifact: LocalArtifact, plan: ParserPlan) -> Iterator[pa.RecordBatch]:
        with artifact.local_path.open("rb") as stream:
            prefix = stream.read(65536).upper()
        if b"<!DOCTYPE" in prefix or b"<!ENTITY" in prefix:
            raise UnsupportedResource(
                "XML declarations with DTD or entities are forbidden.", code="XML_ENTITY_FORBIDDEN"
            )
        rows: list[dict[str, object]] = []
        ordinal = 0
        try:
            for _event, element in et.iterparse(
                artifact.local_path,
                events=("end",),
                forbid_dtd=True,
                forbid_entities=True,
                forbid_external=True,
            ):
                text = (element.text or "").strip()
                attributes = {str(key): str(value) for key, value in sorted(element.attrib.items())}
                if text or attributes:
                    rows.append(
                        {
                            "ordinal": ordinal,
                            "element": _local_name(element.tag),
                            "text": text[:10000] or None,
                            "attributes_json": json.dumps(
                                attributes, sort_keys=True, separators=(",", ":")
                            ),
                        }
                    )
                    ordinal += 1
                element.clear()
                if len(rows) >= plan.batch_rows:
                    yield pa.RecordBatch.from_pylist(rows)
                    rows.clear()
            if rows:
                yield pa.RecordBatch.from_pylist(rows)
        except (et.ParseError, DefusedXmlException) as error:
            raise UnsupportedResource(
                "XML source could not be parsed.", code="XML_INVALID"
            ) from error

    def parse(self, artifact: LocalArtifact, plan: ParserPlan) -> Iterator[ParsedBatch]:
        self._reset_metrics()
        yield from self._emit(artifact, plan, self._batches(artifact, plan))


class _BlockHtmlParser(HTMLParser):
    block_tags: ClassVar[set[str]] = {
        "title",
        "h1",
        "h2",
        "h3",
        "h4",
        "h5",
        "h6",
        "p",
        "li",
        "td",
        "th",
    }

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.current: str | None = None
        self.buffer: list[str] = []
        self.blocks: list[tuple[str, str]] = []

    def handle_starttag(self, tag: str, attrs) -> None:
        del attrs
        if tag.casefold() in self.block_tags:
            self.current = tag.casefold()
            self.buffer = []

    def handle_data(self, data: str) -> None:
        if self.current is not None:
            self.buffer.append(data)

    def handle_endtag(self, tag: str) -> None:
        if self.current == tag.casefold():
            value = " ".join("".join(self.buffer).split())
            if value:
                self.blocks.append((self.current, value[:10000]))
            self.current = None
            self.buffer = []


class TextDocumentParser(BaseParser):
    parser_id = "html-text"
    supported_media_types = frozenset({"text/html", "text/plain"})
    supported_extensions = frozenset({".html", ".htm", ".txt", ".md"})

    def inspect(self, artifact: LocalArtifact) -> ParseInspection:
        with artifact.local_path.open("rb") as stream:
            prefix = stream.read(8192)
        lowered = prefix.lstrip().lower()
        if lowered.startswith((b"<!doctype html", b"<html")):
            confidence = 0.95
            media_type = "text/html"
        elif b"\x00" not in prefix:
            confidence = 0.55 if artifact.media_type in self.supported_media_types else 0.35
            media_type = artifact.media_type or "text/plain"
        else:
            confidence = 0.0
            media_type = artifact.media_type
        return ParseInspection(
            parser_id=self.parser_id,
            confidence=confidence,
            detected_media_type=media_type,
            detected_encoding="utf-8",
        )

    @staticmethod
    def _html_batches(artifact: LocalArtifact, plan: ParserPlan) -> Iterator[pa.RecordBatch]:
        parser = _BlockHtmlParser()
        decoder = codecs.getincrementaldecoder(plan.encoding or "utf-8")(errors="strict")
        try:
            with artifact.local_path.open("rb") as stream:
                while chunk := stream.read(64 * 1024):
                    parser.feed(decoder.decode(chunk))
                    if len(parser.blocks) >= plan.batch_rows:
                        rows = [
                            {"ordinal": index, "kind": kind, "text": text}
                            for index, (kind, text) in enumerate(parser.blocks)
                        ]
                        yield pa.RecordBatch.from_pylist(rows)
                        parser.blocks.clear()
                parser.feed(decoder.decode(b"", final=True))
                parser.close()
        except UnicodeDecodeError as error:
            raise UnsupportedResource(
                "Text encoding is invalid.", code="TEXT_ENCODING_INVALID"
            ) from error
        if parser.blocks:
            rows = [
                {"ordinal": index, "kind": kind, "text": text}
                for index, (kind, text) in enumerate(parser.blocks)
            ]
            yield pa.RecordBatch.from_pylist(rows)

    @staticmethod
    def _text_batches(artifact: LocalArtifact, plan: ParserPlan) -> Iterator[pa.RecordBatch]:
        rows: list[dict[str, object]] = []
        try:
            with artifact.local_path.open("r", encoding=plan.encoding or "utf-8") as stream:
                for ordinal, line in enumerate(stream):
                    value = line.rstrip("\r\n")
                    if value:
                        rows.append({"ordinal": ordinal, "kind": "line", "text": value[:10000]})
                    if len(rows) >= plan.batch_rows:
                        yield pa.RecordBatch.from_pylist(rows)
                        rows.clear()
                if rows:
                    yield pa.RecordBatch.from_pylist(rows)
        except UnicodeDecodeError as error:
            raise UnsupportedResource(
                "Text encoding is invalid.", code="TEXT_ENCODING_INVALID"
            ) from error

    def parse(self, artifact: LocalArtifact, plan: ParserPlan) -> Iterator[ParsedBatch]:
        self._reset_metrics()
        with artifact.local_path.open("rb") as stream:
            prefix = stream.read(256).lstrip().lower()
        batches = (
            self._html_batches(artifact, plan)
            if prefix.startswith((b"<!doctype html", b"<html"))
            else self._text_batches(artifact, plan)
        )
        yield from self._emit(artifact, plan, batches)


class PdfMetadataParser(BaseParser):
    parser_id = "pdf-metadata-only"
    supported_media_types = frozenset({"application/pdf"})
    supported_extensions = frozenset({".pdf"})

    def inspect(self, artifact: LocalArtifact) -> ParseInspection:
        with artifact.local_path.open("rb") as stream:
            prefix = stream.read(5)
        return ParseInspection(
            parser_id=self.parser_id,
            confidence=0.99 if prefix == b"%PDF-" else 0.0,
            detected_media_type="application/pdf",
            detected_encoding=None,
            warning_codes=["PDF_TEXT_EXTRACTION_NOT_APPROVED"],
        )

    def parse(self, artifact: LocalArtifact, plan: ParserPlan) -> Iterator[ParsedBatch]:
        del artifact, plan
        raise UnsupportedResource(
            "PDF bytes remain metadata-searchable only.", code="PDF_METADATA_ONLY"
        )
        yield


__all__ = ["PdfMetadataParser", "TextDocumentParser", "XmlDdiParser"]
