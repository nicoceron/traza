"""Runtime-only parser DTOs pinned by the R1 interface specification."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal

from cpdi_contracts import HashRef, ObjectRef, ParseInspection


@dataclass(frozen=True)
class ParserSelection:
    parser_id: str
    inspection: ParseInspection
    selection_reason: Literal["explicit_hint", "media_signature", "extension"]


@dataclass(frozen=True)
class ParseExecutionState:
    parser_id: str
    parser_version: str
    source_revision_id: str
    input_hash: HashRef
    table_contract_id: str
    rows_seen: int
    rows_emitted: int
    rows_quarantined: int
    schema_hash: HashRef
    warning_codes: list[str]
    quarantine_objects: list[ObjectRef]


@dataclass
class ParseMetrics:
    rows_seen: int = 0
    rows_emitted: int = 0
    rows_quarantined: int = 0
    warning_codes: list[str] = field(default_factory=list)


__all__ = ["ParseExecutionState", "ParseMetrics", "ParserSelection"]
