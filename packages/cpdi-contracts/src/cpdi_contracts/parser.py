"""Compatibility import path for the R1 table and parser contracts."""

from cpdi_contracts.tables import (
    ArchiveMemberInspection,
    BatchLineage,
    ColumnContract,
    LakeCommitRequest,
    LakeCommitResult,
    LocalArtifact,
    ParsedBatch,
    ParseInspection,
    Parser,
    ParserPlan,
    ParseSummary,
    TableContract,
)

__all__ = [
    "ArchiveMemberInspection",
    "BatchLineage",
    "ColumnContract",
    "LakeCommitRequest",
    "LakeCommitResult",
    "LocalArtifact",
    "ParseInspection",
    "ParseSummary",
    "ParsedBatch",
    "Parser",
    "ParserPlan",
    "TableContract",
]
