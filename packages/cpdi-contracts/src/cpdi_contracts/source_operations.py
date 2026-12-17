"""Operator control of serving capabilities and versioned meaning review.

A capability binding is the code-reviewed link between a serving capability and
the customer surfaces and evidence it produces. Sources, budgets, runs and meaning
contracts are derived from the producer registries at runtime, never restated here.
Decisions are platform-scoped: they govern the shared public serving path and never
read or change a tenant's private case, report or watch.
"""

from datetime import datetime
from typing import Annotated, Literal, Self

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator

from cpdi_contracts import canonical_json_hash
from cpdi_contracts.geo_capabilities import (
    GEO_CAPABILITY_IDS,
    GEO_CAPABILITY_LABELS,
    GeoCapabilityId,
)
from cpdi_contracts.geo_refresh import GeoRefreshStatus
from cpdi_contracts.source_incidents import ActiveSchemaIncident

Identifier = Annotated[
    str, Field(min_length=1, max_length=160, pattern=r"^[A-Za-z0-9][A-Za-z0-9._:-]*$")
]
Digest = Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]
SafeCode = Annotated[str, Field(pattern=r"^[A-Z][A-Z0-9_]{1,119}$")]
Label = Annotated[str, Field(min_length=1, max_length=300)]
MappingId = Annotated[str, Field(min_length=1, max_length=300, pattern=r"^[\x21-\x7e]+$")]
Reason = Annotated[str, Field(min_length=10, max_length=2000)]
CustomerMessage = Annotated[str, Field(min_length=10, max_length=300)]

PublicCapabilityId = Literal[
    "organization_lookup",
    "organization_screening",
    "company_directory",
    "buyer_discovery",
    "decision_reads",
    "survey_reads",
    "dane_profiles",
]
CapabilityId = PublicCapabilityId | GeoCapabilityId
MAX_CAPABILITIES = 7 + len(GEO_CAPABILITY_IDS)
EvidenceKind = Literal["procurement", "directory", "screening", "survey", "market"]
GateName = Literal["schema", "semantic", "freshness", "budget"]
GateState = Literal["passed", "attention", "failed", "not_evaluated"]
CapabilityState = Literal["active", "quarantined", "withdrawn"]
ServingStateName = Literal["active", "quarantined", "withdrawn", "blocked_by_meaning_review"]
MeaningFacet = Literal["unit", "grain", "universe", "crosswalk", "partition", "time_basis"]
MEANING_SCOPE_STATEMENT = (
    "Decisión sobre el contenido exacto de este contrato. No aprueba la fuente completa, "
    "no habilita flujos de cliente y una muestra no demuestra cobertura universal."
)


class OperationsModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class CapabilityBinding(OperationsModel):
    capability_id: CapabilityId
    label: Label
    description: Label
    operations: Annotated[list[Annotated[str, Field(max_length=80)]], Field(max_length=12)]
    evidence_kinds: Annotated[list[EvidenceKind], Field(max_length=4)]
    surfaces: Annotated[list[Label], Field(max_length=8)]
    watches_depend: bool


CAPABILITY_BINDINGS: dict[str, CapabilityBinding] = {
    item.capability_id: item
    for item in (
        CapabilityBinding(
            capability_id="organization_lookup",
            label="Consulta de sociedades por NIT o nombre",
            description="Observaciones del registro de sociedades de Supersociedades.",
            operations=["organizations.lookup", "organizations.candidate.lookup"],
            evidence_kinds=[],
            surfaces=["Perfil de empresa"],
            watches_depend=False,
        ),
        CapabilityBinding(
            capability_id="organization_screening",
            label="Verificación en listas OFAC y revisión manual de la ONU",
            description="Coincidencias de nombre por fuente; nunca una autorización general.",
            operations=[
                "organizations.screening",
                "workflows.screening",
                "batches.execute",
                "watches.execute",
            ],
            evidence_kinds=["screening"],
            surfaces=["Revisar relación", "Trabajo recurrente", "Informes de casos"],
            watches_depend=True,
        ),
        CapabilityBinding(
            capability_id="company_directory",
            label="Directorio de empresas (Supersociedades y RUES)",
            description="Candidatos de identidad por fuente; sin fusión canónica.",
            operations=[
                "organizations.discover",
                "organizations.candidate.lookup",
                "organizations.candidate.procurement",
                "workflows.create",
                "workflows.directory",
            ],
            evidence_kinds=["directory"],
            surfaces=["Buscar proveedores", "Revisar relación", "Informes de casos"],
            watches_depend=False,
        ),
        CapabilityBinding(
            capability_id="buyer_discovery",
            label="Compradores públicos en SECOP II",
            description="Planes, procesos y contratos publicados, consultados por separado.",
            operations=[
                "buyers.discover",
                "cases.opportunity.create",
                "organizations.candidate.procurement",
                "workflows.renewal_preview",
                "workflows.review_renewal",
            ],
            evidence_kinds=["procurement"],
            surfaces=["Encontrar clientes", "Revisar relación", "Informes de casos"],
            watches_depend=False,
        ),
        CapabilityBinding(
            capability_id="decision_reads",
            label="Recetas territoriales de decisión",
            description="Agregados acotados de EVA, RNT y SECOP II por departamento y año.",
            operations=[
                "decisions.list",
                "decisions.read",
                "territory_briefs.preview",
                "territory_briefs.save",
            ],
            evidence_kinds=["market"],
            surfaces=["Territorio y mercado", "Casos guardados", "Informes de casos"],
            watches_depend=False,
        ),
        CapabilityBinding(
            capability_id="survey_reads",
            label="Encuestas y estimaciones publicadas del DANE",
            description="Publicaciones retenidas y verificadas; sin estimación desde microdatos.",
            operations=[
                "surveys.search",
                "surveys.get",
                "surveys.indicators",
                "surveys.brief",
                "consumer_briefs.preview",
                "consumer_briefs.save",
                "published_consumer.catalog",
                "published_consumer.preview",
                "published_consumer.save",
                "workflows.create",
            ],
            evidence_kinds=["survey"],
            surfaces=["Territorio y mercado", "Informes de casos"],
            watches_depend=False,
        ),
        CapabilityBinding(
            capability_id="dane_profiles",
            label="Perfiles económicos retenidos del DANE",
            description="Trece proyecciones agregadas exactas; no verifica la fuente actual.",
            operations=[
                "geographies.profile",
                "profile_briefs.catalog",
                "profile_briefs.preview",
                "profile_briefs.save",
            ],
            evidence_kinds=["market"],
            surfaces=[
                "Territorio y mercado",
                "Contexto de recetas",
                "Casos guardados",
                "Informes de casos",
            ],
            watches_depend=False,
        ),
    )
}


CAPABILITY_BINDINGS.update(
    {
        capability: CapabilityBinding(
            capability_id=capability,
            label=GEO_CAPABILITY_LABELS[capability],
            description="Capa retenida; alcance y edición definidos por su especificación.",
            operations=[
                "geo.catalog",
                "geo.tile",
                "geo.selection",
                "geo.hexbins",
                "geo_briefs.preview",
                "geo_briefs.save",
            ],
            evidence_kinds=["market"],
            surfaces=["Geo Analytics", "Territorio y mercado", "Informes de casos"],
            watches_depend=False,
        )
        for capability in GEO_CAPABILITY_IDS
    }
)


class CapabilityGate(OperationsModel):
    gate: GateName
    state: GateState
    code: SafeCode
    detail: Label


class CapabilitySource(OperationsModel):
    source_identity: Annotated[str, Field(min_length=1, max_length=500)]
    role: Label
    version: Annotated[str, Field(max_length=300)] | None


class CapabilityBudget(OperationsModel):
    name: Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]{1,63}$")]
    value: Annotated[int, Field(ge=0)]
    unit: Literal["bytes", "rows", "seconds", "attempts_per_day", "items"]


class CapabilityRun(OperationsModel):
    run_id: Annotated[str, Field(min_length=1, max_length=200)]
    store: Annotated[str, Field(pattern=r"^[a-z][a-z0-9_-]{1,63}$")]
    started_at: AwareDatetime
    status: Literal["running", "succeeded", "failed"]
    code: SafeCode | None
    retained_bytes: Annotated[int, Field(ge=0)] | None


class MeaningContractRef(OperationsModel):
    mapping_id: MappingId
    contract_sha256: Digest
    kind: Literal["projection_mapping", "source_extension", "source_semantic_contract"]
    status: Annotated[str, Field(min_length=1, max_length=120)]
    used: bool


class CapabilityRuntime(OperationsModel):
    """Derived at request time from the composed producers; nothing here is approval."""

    capability_id: CapabilityId
    configured: bool
    sources: Annotated[list[CapabilitySource], Field(max_length=20)]
    budgets: Annotated[list[CapabilityBudget], Field(max_length=20)]
    runs: Annotated[list[CapabilityRun], Field(max_length=20)]
    run_store_shared_with: Annotated[list[CapabilityId], Field(max_length=MAX_CAPABILITIES)]
    contracts: Annotated[list[MeaningContractRef], Field(max_length=40)]
    gates: Annotated[list[CapabilityGate], Field(max_length=4)]
    observed_at: AwareDatetime
    index_sha256: Digest
    geo_refresh: GeoRefreshStatus | None = Field(default=None, exclude_if=lambda v: v is None)

    @model_validator(mode="after")
    def geo_attempt_scope(self) -> Self:
        if self.geo_refresh is not None:
            layer = self.capability_id.removeprefix("geo:")
            references = [item.layer_id for item in self.geo_refresh.attempts]
            if self.geo_refresh.accepted is not None:
                references.append(self.geo_refresh.accepted.layer_id)
            if self.capability_id not in GEO_CAPABILITY_IDS or any(
                item != layer for item in references
            ):
                raise ValueError("GEO_REFRESH_CAPABILITY_BINDING")
        return self


class CapabilityDecisionCommand(OperationsModel):
    incident_snapshot_sha256: Digest | None = None
    expected_revision: Annotated[int, Field(ge=1)] | None = None
    action: Literal["quarantine", "withdraw", "restore"]
    reason: Reason
    customer_message: CustomerMessage


def capability_command_digest(capability_id: str, body: CapabilityDecisionCommand) -> str:
    payload = body.model_dump(mode="json")
    # Preserve the digest of commands accepted before automatic incidents existed.
    if payload["incident_snapshot_sha256"] is None:
        del payload["incident_snapshot_sha256"]
    return canonical_json_hash({"action": "capability", "subject": capability_id, "body": payload})


class CapabilityDecision(OperationsModel):
    schema_version: Literal["capability-decision/1"] = "capability-decision/1"
    capability_id: CapabilityId
    revision: Annotated[int, Field(ge=1)]
    action: Literal["quarantine", "withdraw", "restore"]
    state: CapabilityState
    reason: Reason
    customer_message: CustomerMessage
    gate_snapshot: Annotated[list[CapabilityGate], Field(max_length=4)]
    index_sha256: Digest | None
    decided_by: Identifier
    decided_by_tenant: Identifier
    decided_at: AwareDatetime
    previous_sha256: Digest | None
    sha256: Digest

    @model_validator(mode="after")
    def integrity(self) -> Self:
        expected = {"quarantine": "quarantined", "withdraw": "withdrawn", "restore": "active"}
        if self.state != expected[self.action]:
            raise ValueError("CAPABILITY_DECISION_STATE")
        if (self.revision == 1) != (self.previous_sha256 is None):
            raise ValueError("CAPABILITY_DECISION_CHAIN")
        if canonical_json_hash(self.model_dump(mode="json", exclude={"sha256"})) != self.sha256:
            raise ValueError("CAPABILITY_DECISION_HASH_MISMATCH")
        return self


class ServingState(OperationsModel):
    capability_id: CapabilityId
    state: ServingStateName
    since: AwareDatetime | None
    customer_message: CustomerMessage | None
    decision_revision: Annotated[int, Field(ge=1)] | None
    blocking_contracts: Annotated[list[MappingId], Field(max_length=40)]


class CapabilityOperations(OperationsModel):
    binding: CapabilityBinding
    serving: ServingState
    runtime: CapabilityRuntime | None
    runtime_error: SafeCode | None
    semantic_gate: CapabilityGate


class CapabilityOperationsPage(OperationsModel):
    items: Annotated[list[CapabilityOperations], Field(max_length=MAX_CAPABILITIES)]
    index_available: bool
    generated_at: AwareDatetime


class CapabilityDecisionPage(OperationsModel):
    items: Annotated[list[CapabilityDecision], Field(max_length=50)]
    next_cursor: str | None


class AffectedWork(OperationsModel):
    """A tenant's own work produced by a capability that is no longer serving."""

    kind: Literal["case", "report", "watch"]
    item_id: Identifier
    case_id: Identifier
    case_revision: Annotated[int, Field(ge=1)] | None
    capability_id: CapabilityId
    serving_state: ServingStateName
    report_status: Annotated[str, Field(max_length=40)] | None
    since: AwareDatetime | None


class AffectedWorkPage(OperationsModel):
    items: Annotated[list[AffectedWork], Field(max_length=50)]
    next_cursor: str | None


class WorkflowCapabilityImpact(OperationsModel):
    """Current operational state, not source freshness or evidence supersession."""

    capability_id: CapabilityId
    label: Label
    evidence_ids: Annotated[list[Identifier], Field(min_length=1, max_length=40)]
    serving_state: ServingStateName
    since: AwareDatetime | None
    customer_message: CustomerMessage | None
    decision_revision: Annotated[int, Field(ge=1)] | None


class WorkflowSourceImpact(OperationsModel):
    schema_version: Literal["workflow-source-impact/1"] = "workflow-source-impact/1"
    tenant_id: Identifier
    case_id: Identifier
    revision: Annotated[int, Field(ge=1)]
    work_sha256: Digest
    checked_at: AwareDatetime
    capabilities: Annotated[list[WorkflowCapabilityImpact], Field(max_length=MAX_CAPABILITIES)]
    unassessed_evidence_ids: Annotated[list[Identifier], Field(max_length=40)]

    @model_validator(mode="after")
    def distinct_scope(self) -> Self:
        ids = [item.capability_id for item in self.capabilities]
        if len(set(ids)) != len(ids):
            raise ValueError("SOURCE_IMPACT_CAPABILITY_DUPLICATE")
        unassessed = set(self.unassessed_evidence_ids)
        if len(unassessed) != len(self.unassessed_evidence_ids):
            raise ValueError("SOURCE_IMPACT_EVIDENCE_DUPLICATE")
        for item in self.capabilities:
            if len(set(item.evidence_ids)) != len(item.evidence_ids):
                raise ValueError("SOURCE_IMPACT_EVIDENCE_DUPLICATE")
            if unassessed.intersection(item.evidence_ids):
                raise ValueError("SOURCE_IMPACT_EVIDENCE_SCOPE")
            if item.serving_state != "active" and not item.customer_message:
                raise ValueError("SOURCE_IMPACT_MESSAGE_REQUIRED")
        return self


class CapabilityImpact(OperationsModel):
    capability_id: CapabilityId
    surfaces: Annotated[list[Label], Field(max_length=8)]
    evidence_kinds: Annotated[list[EvidenceKind], Field(max_length=4)]
    watches_depend: bool
    unaffected_capabilities: Annotated[list[CapabilityId], Field(max_length=MAX_CAPABILITIES)]
    tenant_work: Literal["visible", "requires_case_read"]
    tenant_cases: Annotated[int, Field(ge=0)] | None
    tenant_reports: Annotated[int, Field(ge=0)] | None
    tenant_watches: Annotated[int, Field(ge=0)] | None
    tenant_counts_capped: bool
    tenant_sample: Annotated[list[AffectedWork], Field(max_length=20)]


class CapabilityDetail(CapabilityOperations):
    schema_incidents: Annotated[list[ActiveSchemaIncident], Field(max_length=20)] = Field(
        default_factory=list
    )
    schema_incident_snapshot_sha256: Digest | None = None
    decisions: Annotated[list[CapabilityDecision], Field(max_length=10)]
    impact: CapabilityImpact


class MeaningUnit(OperationsModel):
    field: Annotated[str, Field(min_length=1, max_length=300)]
    target: Annotated[str, Field(max_length=300)]
    unit: Annotated[str, Field(max_length=300)] | None


class MeaningEvidence(OperationsModel):
    label: Annotated[str, Field(min_length=1, max_length=300)]
    url: Annotated[str, Field(max_length=1000)] | None
    sha256: Digest | None


class MeaningFacets(OperationsModel):
    grain: Annotated[str, Field(max_length=2000)] | None
    units: Annotated[list[MeaningUnit], Field(max_length=60)]
    universe: Annotated[list[Label], Field(max_length=20)]
    crosswalk: Annotated[list[Label], Field(max_length=20)]
    partition: Annotated[list[Label], Field(max_length=20)]
    time_basis: Annotated[list[Label], Field(max_length=20)]
    evidence: Annotated[list[MeaningEvidence], Field(max_length=20)]
    warnings: Annotated[list[Annotated[str, Field(max_length=2000)]], Field(max_length=40)]


class MeaningContract(OperationsModel):
    mapping_id: MappingId
    kind: Literal["projection_mapping", "source_extension", "source_semantic_contract"]
    source_identity: Annotated[str, Field(min_length=1, max_length=500)]
    status: Annotated[str, Field(min_length=1, max_length=120)]
    contract_sha256: Digest
    facets: MeaningFacets
    used_by: Annotated[list[CapabilityId], Field(max_length=MAX_CAPABILITIES)]


class MeaningDecisionCommand(OperationsModel):
    mapping_id: MappingId
    contract_sha256: Digest
    expected_revision: Annotated[int, Field(ge=1)] | None = None
    decision: Literal["approve", "reject"]
    rationale: Reason
    evidence_checked: Annotated[list[MeaningFacet], Field(min_length=1, max_length=6)]

    @model_validator(mode="after")
    def distinct(self) -> Self:
        if len(set(self.evidence_checked)) != len(self.evidence_checked):
            raise ValueError("MEANING_FACET_DUPLICATE")
        self.evidence_checked = sorted(self.evidence_checked)
        return self


class MeaningDecision(OperationsModel):
    schema_version: Literal["meaning-decision/1"] = "meaning-decision/1"
    mapping_id: MappingId
    revision: Annotated[int, Field(ge=1)]
    decision: Literal["approve", "reject"]
    contract_sha256: Digest
    rationale: Reason
    evidence_checked: Annotated[list[MeaningFacet], Field(min_length=1, max_length=6)]
    affected_capabilities: Annotated[list[CapabilityId], Field(max_length=MAX_CAPABILITIES)]
    scope_statement: Literal[MEANING_SCOPE_STATEMENT] = MEANING_SCOPE_STATEMENT
    decided_by: Identifier
    decided_by_tenant: Identifier
    decided_at: AwareDatetime
    previous_sha256: Digest | None
    sha256: Digest

    @model_validator(mode="after")
    def integrity(self) -> Self:
        if (self.revision == 1) != (self.previous_sha256 is None):
            raise ValueError("MEANING_DECISION_CHAIN")
        if canonical_json_hash(self.model_dump(mode="json", exclude={"sha256"})) != self.sha256:
            raise ValueError("MEANING_DECISION_HASH_MISMATCH")
        return self


class MeaningReview(OperationsModel):
    contract: MeaningContract
    decision: MeaningDecision | None
    decision_state: Literal["undecided", "approved", "rejected", "stale"]


class MeaningReviewPage(OperationsModel):
    items: Annotated[list[MeaningReview], Field(max_length=250)]
    ontology_version: Digest
    generated_at: datetime


class MeaningImpact(OperationsModel):
    mapping_id: MappingId
    used_by: Annotated[list[CapabilityId], Field(max_length=MAX_CAPABILITIES)]
    reject_blocks: Annotated[list[CapabilityId], Field(max_length=MAX_CAPABILITIES)]
    serving: Annotated[list[ServingState], Field(max_length=MAX_CAPABILITIES)]
    tenant_work: Literal["visible", "requires_case_read"]
    tenant_cases: Annotated[int, Field(ge=0)] | None
    tenant_reports: Annotated[int, Field(ge=0)] | None
    tenant_watches: Annotated[int, Field(ge=0)] | None
    tenant_counts_capped: bool


class MeaningDetail(MeaningReview):
    raw_contract: dict
    history: Annotated[list[MeaningDecision], Field(max_length=20)]
    impact: MeaningImpact


class MeaningDecisionPage(OperationsModel):
    items: Annotated[list[MeaningDecision], Field(max_length=50)]
    next_cursor: str | None
