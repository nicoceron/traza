"""Deterministic, evidence-gated HTML/PDF reporting."""

from cpdi_reports.defaults import (
    APPROVED_QUERY_VIEWS,
    COMPANY_COUNTERPARTY_REVIEW_V1,
    DECISION_BRIEF_V1,
    MARKET_MONITORING_V1,
    REPORT_JOURNEYS,
    TERRITORIAL_INVESTMENT_BRIEF_V1,
    ReportJourneyDefinition,
    default_report_registry,
    report_journey_registry,
)
from cpdi_reports.integration import (
    DurableQueryAuditSink,
    DurableQueryEvidenceResolver,
    ProductionReportRuntime,
    build_production_report_runtime,
)
from cpdi_reports.models import (
    InMemoryEvidenceResolver,
    LoadedReportTemplate,
    RenderedHtml,
    RenderedPdf,
    ReportParameterSpec,
    ReportQuerySpec,
    ReportTemplateDefinition,
)
from cpdi_reports.profile_briefs import profile_brief_section
from cpdi_reports.renderer import JinjaReportRenderer, PdfRenderer
from cpdi_reports.retained import RetainedReportService
from cpdi_reports.retention import ReportPublication, ReportRetentionService
from cpdi_reports.service import (
    ClaimVerifier,
    P05ReportStateGateway,
    ReportArtifactService,
    ReportDraftService,
    ReportExecutionService,
    ReportInputBuilder,
    ReportReadService,
)
from cpdi_reports.templates import ReportTemplateRegistry
from cpdi_reports.workflows import CaseReportExecution, CaseReportService, WorkflowReportRouter

__all__ = [
    "APPROVED_QUERY_VIEWS",
    "COMPANY_COUNTERPARTY_REVIEW_V1",
    "DECISION_BRIEF_V1",
    "MARKET_MONITORING_V1",
    "REPORT_JOURNEYS",
    "TERRITORIAL_INVESTMENT_BRIEF_V1",
    "CaseReportExecution",
    "CaseReportService",
    "ClaimVerifier",
    "DurableQueryAuditSink",
    "DurableQueryEvidenceResolver",
    "InMemoryEvidenceResolver",
    "JinjaReportRenderer",
    "LoadedReportTemplate",
    "P05ReportStateGateway",
    "PdfRenderer",
    "ProductionReportRuntime",
    "RenderedHtml",
    "RenderedPdf",
    "ReportArtifactService",
    "ReportDraftService",
    "ReportExecutionService",
    "ReportInputBuilder",
    "ReportJourneyDefinition",
    "ReportParameterSpec",
    "ReportPublication",
    "ReportQuerySpec",
    "ReportReadService",
    "ReportRetentionService",
    "ReportTemplateDefinition",
    "ReportTemplateRegistry",
    "RetainedReportService",
    "WorkflowReportRouter",
    "build_production_report_runtime",
    "default_report_registry",
    "report_journey_registry",
    "profile_brief_section",
]
