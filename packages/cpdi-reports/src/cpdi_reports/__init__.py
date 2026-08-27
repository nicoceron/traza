"""Deterministic, evidence-gated HTML/PDF reporting."""

from cpdi_reports.defaults import DECISION_BRIEF_V1, default_report_registry
from cpdi_reports.models import (
    InMemoryEvidenceResolver,
    LoadedReportTemplate,
    RenderedHtml,
    RenderedPdf,
    ReportParameterSpec,
    ReportQuerySpec,
    ReportTemplateDefinition,
)
from cpdi_reports.renderer import JinjaReportRenderer, PdfRenderer
from cpdi_reports.service import (
    ClaimVerifier,
    P05ReportStateGateway,
    ReportArtifactService,
    ReportDraftService,
    ReportInputBuilder,
    ReportReadService,
)
from cpdi_reports.templates import ReportTemplateRegistry

__all__ = [
    "DECISION_BRIEF_V1",
    "ClaimVerifier",
    "InMemoryEvidenceResolver",
    "JinjaReportRenderer",
    "LoadedReportTemplate",
    "P05ReportStateGateway",
    "PdfRenderer",
    "RenderedHtml",
    "RenderedPdf",
    "ReportArtifactService",
    "ReportDraftService",
    "ReportInputBuilder",
    "ReportParameterSpec",
    "ReportQuerySpec",
    "ReportReadService",
    "ReportTemplateDefinition",
    "ReportTemplateRegistry",
    "default_report_registry",
]
