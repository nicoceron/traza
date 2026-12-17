"""Runtime-only API composition contracts.

The API process may not discover producer implementations by importing paths or
accepting an open-ended service dictionary.  P22 supplies this closed bundle
after it has constructed the producer-owned resources; P20 then builds only the
serving facades that are explicitly represented here.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from contextlib import AbstractContextManager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

from cpdi_contracts import ApprovedView, ReadContext
from cpdi_geography import GeographyReferenceService
from cpdi_metrics import (
    EntityReadService,
    MetricInputResolver,
    MetricObservationSink,
    MetricQueryExecutor,
    MetricRegistry,
)
from cpdi_query import ProductionApprovedQueryRegistry, QueryAuditSink
from cpdi_reports import ReportTemplateRegistry
from cpdi_search import SearchIndexReader


class LakeReader(Protocol):
    """The read-only portion of the P06 reader used by P17."""

    def execute_arrow_bounded(
        self,
        sql: str,
        parameters: Sequence[object],
        *,
        timeout_seconds: float,
    ) -> Any: ...


class LakeReaderFactory(Protocol):
    """P06-compatible reader factory; handles never cross into the API."""

    def open(self, context: ReadContext, *, purpose: str) -> AbstractContextManager[LakeReader]: ...


class ArtifactObjectStore(Protocol):
    """Object-store capability needed for report reads and immutable writes."""

    def put_file(self, path: Path, key: str, metadata: Any) -> Any: ...

    def open_reader(self, reference: Any) -> Any: ...


class GeographyProfileService(Protocol):
    """P14 profile facade backed by the same source-pinned geography version."""

    def build_profile(self, geography_id: str, as_of: Any, context: ReadContext) -> Any: ...


class AgentService(Protocol):
    """P19 runner facade; P20 never constructs the model runtime."""

    async def run(self, request: Any, context: Any) -> Any: ...


class DecisionReadService(Protocol):
    """Closed P22 aggregate reader; no arbitrary query or source capability."""

    def catalog(self) -> dict[str, Any]: ...

    async def read(self, recipe_id: str, department: str, year: int) -> dict[str, Any]: ...

    def retained_snapshot(self, selector: Any) -> Any: ...


class OpportunityReadService(Protocol):
    """Bounded public-buyer reads and immutable retained snapshot resolution."""

    async def close(self) -> None: ...

    def preview(self, scope: Any) -> dict[str, Any]: ...

    async def read(self, scope: Any) -> dict[str, Any]: ...

    def resolve(self, snapshot_id: str) -> dict[str, Any]: ...

    async def revalidate_contract(self, identity: Any) -> dict[str, Any]: ...

    def resolve_contract(self, proof_id: str) -> dict[str, Any]: ...


class CompanyDirectoryService(Protocol):
    def discover(self, query: str, limit: int) -> dict[str, Any]: ...

    def lookup_candidate(self, candidate_id: str) -> dict[str, Any]: ...


class SurveyReadService(Protocol):
    def consumer_snapshot(self, request: Any) -> Any: ...

    def published_catalog(self, query: Any) -> Any: ...

    def published_snapshot(self, request: Any) -> Any: ...

    def search(self, query: str, family: str, offset: int, limit: int) -> dict[str, Any]: ...

    def get(self, study_id: str, query: str, offset: int, limit: int) -> dict[str, Any]: ...

    def indicators(
        self, study_id: str, offset: int, limit: int, query: str = ""
    ) -> dict[str, Any]: ...


class SurveyBriefService(Protocol):
    def build(self, query: str, family: str, limit: int) -> dict[str, Any]: ...


class ReportEvidenceResolver(Protocol):
    """P18 evidence resolver for report claims."""

    def resolve(self, evidence: Any, context: ReadContext) -> bool: ...


class OrganizationReadService(Protocol):
    async def lookup(self, kind: str, value: str) -> dict[str, Any]: ...

    async def screening(self, name: str) -> dict[str, Any]: ...

    async def screening_sources(self, name: str, source_ids: list[str]) -> list[dict[str, Any]]: ...

    async def procurement(self, candidate: dict[str, Any], year: int) -> dict[str, Any]: ...


class OntologyCoverageService(Protocol):
    def summary(self) -> dict[str, Any]: ...

    def datasets(self, query: str, status: str, offset: int, limit: int) -> dict[str, Any]: ...

    def resources(
        self, query: str, kind: str, access_status: str, offset: int, limit: int
    ) -> dict[str, Any]: ...


@dataclass(frozen=True, slots=True)
class ServingDependencies:
    """Closed P22-to-P20 serving contract.

    ``None`` means that the corresponding producer has not supplied a
    validated serving capability.  The runtime treats incomplete groups as
    unavailable; it never fills them with a fake or exposes raw/bronze data.
    The activation manifest still decides whether a complete group is public.
    """

    lake_reader_factory: LakeReaderFactory | None = None
    approved_views: tuple[ApprovedView, ...] = ()
    approved_query_registry: ProductionApprovedQueryRegistry | None = None
    query_audit_sink: QueryAuditSink | None = None
    query_role_resolver: Callable[[ReadContext], Sequence[str]] | None = None
    geography_reference: GeographyReferenceService | None = None
    geography_profiles: GeographyProfileService | None = None
    metric_registry: MetricRegistry | None = None
    metric_input_resolver: MetricInputResolver | None = None
    metric_query_executor: MetricQueryExecutor | None = None
    metric_observation_sink: MetricObservationSink | None = None
    entities: EntityReadService | None = None
    search_reader: SearchIndexReader | None = None
    search_index_name: str = "documents"
    report_object_store: ArtifactObjectStore | None = None
    report_evidence: ReportEvidenceResolver | None = None
    report_templates: ReportTemplateRegistry | None = None
    report_workspace: Path | None = None
    agent: AgentService | None = None
    # P03 TenantDocumentStore composed by P22 with the tenant-document purge prefix.
    document_object_store: Any = None
    report_purge_store: Any = None

    def __post_init__(self) -> None:
        if not isinstance(self.approved_views, tuple):
            raise TypeError("SERVING_APPROVED_VIEWS_MUST_BE_TUPLE")
        if not self.search_index_name or len(self.search_index_name) > 128:
            raise ValueError("SERVING_SEARCH_INDEX_NAME_INVALID")
        if self.report_workspace is not None and not isinstance(self.report_workspace, Path):
            raise TypeError("SERVING_REPORT_WORKSPACE_MUST_BE_PATH")


@dataclass(frozen=True, slots=True)
class ApiServices:
    """The exact service-only dependency container frozen for R1."""

    catalog: Any
    application_state: Any
    quality: Any
    geographies: Any
    geometry: Any
    entities: Any
    metric_registry: Any
    metrics: Any
    documents: Any
    queries: Any
    report_drafts: Any
    reports: Any
    agents: Any
    health: Any
    logger: Any
    decision_reads: DecisionReadService | None = None
    organization_reads: OrganizationReadService | None = None
    ontology_coverage: OntologyCoverageService | None = None
    company_directory: CompanyDirectoryService | None = None
    survey_reads: SurveyReadService | None = None
    survey_briefs: SurveyBriefService | None = None
    opportunity_reads: OpportunityReadService | None = None
    case_reports: Any = None
    report_views: Any = None
    customer_identity: Any = None
    repeated_work: Any = None
    webhooks: Any = None
    city_geo: Any = None
    # Source operations: runtime evidence index and the serving capability gate.
    source_operations: Any = None
    source_generations: Any = None
    capability_gate: Any = None
    tenant_documents: Any = None
    report_retention: Any = None


__all__ = [
    "AgentService",
    "ApiServices",
    "ArtifactObjectStore",
    "DecisionReadService",
    "GeographyProfileService",
    "LakeReader",
    "LakeReaderFactory",
    "OpportunityReadService",
    "ReportEvidenceResolver",
    "ServingDependencies",
]
