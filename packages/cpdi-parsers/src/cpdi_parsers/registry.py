"""Deterministic parser inspection and selection."""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

from cpdi_contracts import (
    Conflict,
    LocalArtifact,
    NotFound,
    ParseInspection,
    Parser,
    UnsupportedResource,
)
from cpdi_parsers.models import ParserSelection


class ParserRegistry:
    def __init__(self, parsers: Sequence[Parser] = ()) -> None:
        self._parsers: dict[str, Parser] = {}
        for parser in parsers:
            self.register(parser)

    def register(self, parser: Parser) -> None:
        if parser.parser_id in self._parsers:
            raise Conflict("Parser ID is already registered.", code="PARSER_DUPLICATED")
        self._parsers[parser.parser_id] = parser

    def inspect_all(self, artifact: LocalArtifact) -> tuple[ParseInspection, ...]:
        inspections: list[ParseInspection] = []
        for parser_id, parser in sorted(self._parsers.items()):
            try:
                inspection = parser.inspect(artifact)
            except Exception:
                inspection = ParseInspection(
                    parser_id=parser_id,
                    confidence=0,
                    detected_media_type=None,
                    detected_encoding=None,
                    warning_codes=["PARSER_INSPECTION_FAILED"],
                )
            inspections.append(inspection)
        return tuple(inspections)

    def select(self, artifact: LocalArtifact, hint: str | None = None) -> ParserSelection:
        if hint is not None:
            parser = self.get(hint)
            return ParserSelection(
                parser_id=hint,
                inspection=parser.inspect(artifact),
                selection_reason="explicit_hint",
            )
        inspections = self.inspect_all(artifact)
        signature = sorted(
            (item for item in inspections if item.confidence >= 0.8),
            key=lambda item: (-item.confidence, item.parser_id),
        )
        if signature:
            selected = signature[0]
            return ParserSelection(selected.parser_id, selected, "media_signature")
        extension = Path(artifact.filename).suffix.casefold()
        extension_matches = [
            item
            for item in inspections
            if extension in self._parsers[item.parser_id].supported_extensions
            and item.confidence > 0
        ]
        if extension_matches:
            selected = sorted(
                extension_matches, key=lambda item: (-item.confidence, item.parser_id)
            )[0]
            return ParserSelection(selected.parser_id, selected, "extension")
        raise UnsupportedResource(
            "No registered parser accepted the artifact.", code="FORMAT_UNSUPPORTED"
        )

    def get(self, parser_id: str) -> Parser:
        try:
            return self._parsers[parser_id]
        except KeyError:
            raise NotFound("Parser was not found.", code="PARSER_NOT_FOUND") from None


__all__ = ["ParserRegistry"]
