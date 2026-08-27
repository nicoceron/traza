"""Immutable report definitions, rendered values, and dependency protocols."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, Protocol

from cpdi_contracts import (
    AnalyticalQueryResponse,
    EvidenceRef,
    JsonValue,
    ReadContext,
    ReportRequest,
    ReportRequestState,
    ReportResult,
)

ParameterKind = Literal["string", "integer", "number", "boolean", "date", "string_list"]


@dataclass(frozen=True, slots=True)
class ReportParameterSpec:
    name: str
    kind: ParameterKind
    required: bool = True
    min_length: int | None = None
    max_length: int | None = None


@dataclass(frozen=True, slots=True)
class ReportQuerySpec:
    approved_query_id: str
    section_key: str
    section_title: str
    claim_id: str
    claim_type: Literal["source_fact", "metric", "inference"]
    claim_label: str
    parameter_bindings: tuple[tuple[str, str], ...] = ()


@dataclass(frozen=True, slots=True)
class ReportTemplateDefinition:
    template_code: str
    template_version: int
    input_schema_version: Literal["1.0"]
    locale: str
    template_path: Path
    template_sha256: str
    stylesheet_path: Path
    stylesheet_sha256: str
    parameters: tuple[ReportParameterSpec, ...]
    queries: tuple[ReportQuerySpec, ...]


@dataclass(frozen=True, slots=True)
class LoadedReportTemplate:
    definition: ReportTemplateDefinition
    source: str
    composite_hash: str


@dataclass(frozen=True, slots=True)
class RenderedHtml:
    content: bytes
    sha256: str


@dataclass(frozen=True, slots=True)
class RenderedPdf:
    content: bytes
    sha256: str
    page_count: int
    diagnostics: tuple[str, ...] = ()


class ApprovedQueryPort(Protocol):
    def execute_by_id(
        self,
        approved_query_id: str,
        parameters: Mapping[str, JsonValue],
        context: ReadContext,
    ) -> AnalyticalQueryResponse: ...


class EvidenceResolver(Protocol):
    def resolve(self, evidence: EvidenceRef, context: ReadContext) -> bool: ...


class ReportStatePort(Protocol):
    def create(self, request: ReportRequest, context: ReadContext) -> ReportRequestState: ...

    def get(self, report_id: str, context: ReadContext) -> ReportRequestState: ...

    def mark_running(
        self, report_id: str, dagster_run_id: str, context: ReadContext
    ) -> ReportRequestState: ...

    def complete(
        self, result: ReportResult, dagster_run_id: str, context: ReadContext
    ) -> ReportRequestState: ...

    def fail(
        self, report_id: str, safe_code: str, dagster_run_id: str, context: ReadContext
    ) -> ReportRequestState: ...


class InMemoryEvidenceResolver:
    """Exact evidence allowlist used by deterministic tests and offline compositions."""

    def __init__(self, evidence: Sequence[EvidenceRef]) -> None:
        self._identities = {
            (str(item.evidence_id), item.evidence_type, item.object_id) for item in evidence
        }

    def resolve(self, evidence: EvidenceRef, context: ReadContext) -> bool:
        del context
        return (
            str(evidence.evidence_id),
            evidence.evidence_type,
            evidence.object_id,
        ) in self._identities


__all__ = [
    "ApprovedQueryPort",
    "EvidenceResolver",
    "InMemoryEvidenceResolver",
    "LoadedReportTemplate",
    "ParameterKind",
    "RenderedHtml",
    "RenderedPdf",
    "ReportParameterSpec",
    "ReportQuerySpec",
    "ReportStatePort",
    "ReportTemplateDefinition",
]
