# INTERFACE_DTOS.md

## Exact R1 DTO schemas used by public package interfaces

This file freezes DTO fields referenced by `PUBLIC_INTERFACES.md` but not fully defined in `PACKAGE_CONTRACTS.md` sections 4–13. P01 owns every serialized cross-package model and exports deterministic JSON Schema. Explicit runtime-only DTOs/dataclasses are owned by the producing package named below and do not get a public JSON schema. Serialized models use Pydantic v2, `extra="forbid"`, UTC datetimes, canonical JSON hashing, and contract major `1`.

Runtime-only ownership:

| Types | Owner |
|---|---|
| `SpatialTransformResult`, `GeoParquetArtifact` | P06 |
| `FetchedResponse`, `IngestionServices` | P07 |
| `ParserSelection`, `ParseExecutionState` | P08 |
| `RenderedHtml`, `RenderedPdf` | P18 |
| `OrchestrationResources` | P21 |

## 1. Common dependency and operation models

```python
DependencyStatus = Literal["ok", "degraded", "unavailable", "disabled"]

class DependencyCheck(BaseModel):
    name: str
    status: DependencyStatus
    latency_ms: int | None = Field(default=None, ge=0)
    safe_code: str | None = None
    checked_at: datetime

class MigrationApplied(BaseModel):
    migration_id: str
    sha256: HashRef
    applied_at: datetime

class MigrationSummary(BaseModel):
    database: Literal["catalog", "app", "ducklake", "dagster"]
    prior_version: str | None
    current_version: str
    applied: list[MigrationApplied]
    checksum_verified: bool

class IntegrityCheckResult(BaseModel):
    store: str
    status: Literal["pass", "fail"]
    checked_at: datetime
    checks: dict[str, Literal["pass", "fail", "skipped"]]
    safe_codes: list[str] = Field(default_factory=list)

class ResourceRef(BaseModel):
    resource_type: str
    resource_id: str
    tenant_id: str | None = None

class Principal(BaseModel):
    principal_id: str
    principal_type: Literal["user", "api_client", "internal_service"]
    tenant_id: str | None
    roles: list[str]
    permissions: list[str]
    active: bool
    authenticated_at: datetime

class AuthorizationDecision(BaseModel):
    allowed: bool
    action: str
    resource: ResourceRef
    reason_code: str
    policy_version: str
```

## 2. Catalog state DTOs

### 2.1 Scan and coverage

```python
class CatalogScan(BaseModel):
    scan_run_id: ScanRunId
    source_system_id: SourceSystemId
    scanner_version: str
    status: Literal["running", "completed", "failed", "cancelled"]
    started_at: datetime
    completed_at: datetime | None = None
    discovered_count: int = Field(default=0, ge=0)
    classified_count: int = Field(default=0, ge=0)
    inaccessible_count: int = Field(default=0, ge=0)
    unresolved_count: int = Field(default=0, ge=0)
    terminal_exception_count: int = Field(default=0, ge=0)
    manifest_ref: ObjectRef | None = None
    safe_error_code: str | None = None

class ScanObservation(BaseModel):
    observation_id: str
    scan_run_id: ScanRunId
    source_system_id: SourceSystemId
    external_id: str | None
    canonical_url: AnyHttpUrl | None
    resource_kind: str | None
    status: Literal["discovered", "classified", "inaccessible", "unresolved", "terminal_exception"]
    fingerprint: HashRef | None
    safe_code: str | None
    observed_at: datetime

class CoverageQuery(BaseModel):
    source_system_ids: list[SourceSystemId] = Field(default_factory=list)
    publisher_ids: list[str] = Field(default_factory=list)
    resource_kinds: list[str] = Field(default_factory=list)
    statuses: list[str] = Field(default_factory=list)
    access_classes: list[str] = Field(default_factory=list)
    scan_run_id: ScanRunId | None = None

class CoverageBucket(BaseModel):
    dimensions: dict[str, str]
    discovered: int = Field(ge=0)
    classified: int = Field(ge=0)
    inaccessible: int = Field(ge=0)
    unresolved: int = Field(ge=0)

class CoverageResult(BaseModel):
    scan_run_ids: list[ScanRunId]
    as_of: datetime
    totals: CoverageBucket
    buckets: list[CoverageBucket]
    warnings: list[str] = Field(default_factory=list)

class CatalogAssetDetailOptions(BaseModel):
    as_of: datetime | None = None
    include_schema: bool = True
    include_quality: bool = True
    include_distributions: bool = True
```

### 2.2 Checkpoints, assertions, and revision events

```python
class CheckpointRecord(BaseModel):
    source_system_id: SourceSystemId
    asset_id: AssetId
    checkpoint_kind: str
    value: JsonValue
    overlap_value: JsonValue | None
    version: int = Field(ge=0)
    committed_revision_id: RevisionId
    updated_at: datetime

class AssetAssertion(BaseModel):
    assertion_id: str
    asset_id: AssetId
    source_revision_id: RevisionId | None
    field_path: str
    value: JsonValue
    assertion_type: Literal["SOURCE", "DERIVED", "PROPOSED", "REVIEWED"]
    confidence: float | None = Field(default=None, ge=0, le=1)
    status: Literal["active", "superseded", "rejected"]
    evidence: list[EvidenceRef]
    created_at: datetime

class ReviewDecision(BaseModel):
    review_decision_id: str
    target_type: Literal["assertion", "anomaly", "policy_exception", "report"]
    target_id: str
    decision: Literal["approve", "reject", "supersede", "needs_more_evidence"]
    reason: str
    reviewer_id: str
    evidence: list[EvidenceRef]
    supersedes_decision_id: str | None = None
    created_at: datetime

class ReplacementEvent(BaseModel):
    replacement_event_id: str
    asset_id: AssetId
    prior_revision_id: RevisionId
    new_revision_id: RevisionId
    reason_code: str
    evidence: list[EvidenceRef]
    detected_at: datetime
```

### 2.3 Materialization and search-index state

```python
class MaterializationRecord(BaseModel):
    materialization_id: str
    table_contract_id: TableContractId
    table_contract_version: str
    partition_values: dict[str, JsonValue]
    status: Literal["pending", "running", "completed", "failed", "superseded"]
    idempotency_key_hash: HashRef
    pipeline_run_id: PipelineRunId
    source_revision_ids: list[RevisionId]
    lake_commit: LakeCommitResult | None = None
    safe_error_code: str | None = None
    version: int = Field(ge=0)
    created_at: datetime
    completed_at: datetime | None = None

class SearchIndexRecord(BaseModel):
    index_name: str
    index_version: str
    status: Literal["building", "built", "current", "previous", "failed"]
    manifest: SearchIndexManifest
    promoted_at: datetime | None = None
    safe_error_code: str | None = None

class CatalogEvent(BaseModel):
    event_id: str
    event_type: str
    object_type: str
    object_id: str
    payload: dict[str, JsonValue]
    payload_hash: HashRef
    actor_id: str
    trace_id: TraceId
    created_at: datetime
```

### 2.4 Quality anomaly and materialization request

```python
class QualityAnomalyFilters(BaseModel):
    statuses: list[str] = Field(default_factory=list)
    severities: list[str] = Field(default_factory=list)
    anomaly_types: list[str] = Field(default_factory=list)
    target_types: list[str] = Field(default_factory=list)
    target_id: str | None = None

class MaterializationBeginRequest(BaseModel):
    table_contract_id: TableContractId
    table_contract_version: str
    partition_values: dict[str, JsonValue]
    source_revision_ids: list[RevisionId]
    pipeline_run_id: PipelineRunId
    idempotency_key: str = Field(min_length=8, max_length=200)

class ReviewAnomalyRequest(BaseModel):
    decision: Literal["accept", "resolve", "reject", "needs_more_evidence"]
    reason: str = Field(min_length=1, max_length=5000)
    evidence: list[EvidenceRef] = Field(default_factory=list)

class QualityAnomaly(BaseModel):
    anomaly_id: str
    target_type: str
    target_id: str
    anomaly_type: str
    severity: Literal["info", "low", "medium", "high", "critical"]
    status: Literal["open", "under_review", "accepted", "resolved", "rejected"]
    summary: str
    rule_id: str
    rule_version: int
    evidence: list[EvidenceRef]
    first_seen_at: datetime
    last_seen_at: datetime
```

## 3. Application state DTOs

### 3.1 API clients

```python
class CreateApiClientRequest(BaseModel):
    tenant_id: str
    display_name: str
    roles: list[str]
    expires_at: datetime | None = None

class ApiClientRecord(BaseModel):
    api_client_id: str
    tenant_id: str
    display_name: str
    roles: list[str]
    active: bool
    created_at: datetime
    expires_at: datetime | None
    revoked_at: datetime | None

class ApiClientSecretOnce(BaseModel):
    client: ApiClientRecord
    bearer_token: SecretStr
```

### 3.2 Cases

```python
class CreateCaseRequest(BaseModel):
    title: str = Field(min_length=1, max_length=300)
    description: str | None = Field(default=None, max_length=10_000)
    purpose_code: str
    classification: Literal["standard", "sensitive"] = "standard"

class UpdateCaseRequest(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=300)
    description: str | None = Field(default=None, max_length=10_000)
    status: Literal["open", "on_hold", "closed"] | None = None

class CaseFilters(BaseModel):
    statuses: list[str] = Field(default_factory=list)
    subject_type: str | None = None
    query: str | None = None

class CaseSummary(BaseModel):
    case_id: str
    tenant_id: str
    title: str
    status: Literal["open", "on_hold", "closed"]
    classification: str
    subject_count: int = Field(ge=0)
    updated_at: datetime
    version: int = Field(ge=0)

class CaseDetail(CaseSummary):
    description: str | None
    purpose_code: str
    created_by: str
    created_at: datetime
    subjects: list[CaseSubject]
    recent_notes: list[CaseNote]

class AddCaseNoteRequest(BaseModel):
    body: str = Field(min_length=1, max_length=50_000)
    evidence: list[EvidenceRef] = Field(default_factory=list)

class CaseNote(BaseModel):
    note_id: str
    case_id: str
    tenant_id: str
    body: str
    evidence: list[EvidenceRef]
    author_id: str
    supersedes_note_id: str | None = None
    created_at: datetime

class AddCaseSubjectRequest(BaseModel):
    subject_type: Literal["entity", "asset", "geography", "free_text"]
    subject_id: str | None = None
    label: str
    reason: str | None = None

class CaseSubject(BaseModel):
    case_subject_id: str
    case_id: str
    subject_type: str
    subject_id: str | None
    label: str
    reason: str | None
    added_by: str
    added_at: datetime
```

### 3.3 Report request state

```python
class ReportRequestState(BaseModel):
    report_id: ReportId
    tenant_id: str
    requested_by: str
    template_code: str
    template_version: int
    parameters_hash: HashRef
    status: Literal["pending", "running", "draft", "ready_for_review", "released", "failed"]
    dagster_run_id: str | None = None
    result: ReportResult | None = None
    safe_error_code: str | None = None
    created_at: datetime
    updated_at: datetime
    version: int = Field(ge=0)
```

### 3.4 Agent requests, claims, and state

```python
class AgentRunRequest(BaseModel):
    question: str = Field(min_length=1, max_length=20_000)
    locale: str = "es-CO"
    case_id: str | None = None
    purpose_code: str
    requested_output: Literal["answer", "analysis", "report_draft"] = "answer"

class CreateAgentRunRequest(BaseModel):
    request: AgentRunRequest
    idempotency_key: str = Field(min_length=8, max_length=200)

class RecordedToolCall(BaseModel):
    tool_call_id: str
    agent_run_id: AgentRunId
    ordinal: int = Field(ge=1)
    tool_name: Literal[
        "catalog_search",
        "catalog_get_asset",
        "document_search",
        "metric_run",
        "analytics_query",
        "report_prepare_draft",
    ]
    input_hash: HashRef
    output_hash: HashRef | None
    ok: bool
    evidence: list[EvidenceRef]
    safe_error_code: str | None
    started_at: datetime
    completed_at: datetime

class AgentClaim(BaseModel):
    claim_id: str
    text: str
    claim_type: Literal["source_fact", "metric", "inference", "limitation"]
    evidence_ids: list[EvidenceId]

class AgentDraft(BaseModel):
    answer_markdown: str
    claims: list[AgentClaim]
    caveats: list[str]
    unresolved_questions: list[str]

class AgentRunResult(BaseModel):
    agent_run_id: AgentRunId
    status: Literal["completed", "insufficient_evidence", "blocked", "failed"]
    answer_markdown: str | None
    claims: list[AgentClaim]
    evidence: list[EvidenceRef]
    caveats: list[str]
    unresolved_questions: list[str]
    model: str
    prompt_version: str
    tool_call_count: int = Field(ge=0)
    duration_ms: int = Field(ge=0)
    estimated_cost_usd: Decimal = Field(ge=0)

class AgentRunAccepted(BaseModel):
    agent_run_id: AgentRunId
    status: Literal["pending", "running"]
    status_url: str

class AgentRunState(BaseModel):
    agent_run_id: AgentRunId
    tenant_id: str | None
    principal_id: str
    request_hash: HashRef
    status: Literal["pending", "running", "completed", "insufficient_evidence", "blocked", "failed"]
    model: str | None
    prompt_version: str | None
    result: AgentRunResult | None
    safe_error_code: str | None
    created_at: datetime
    updated_at: datetime
```

### 3.5 Audit

```python
class AuditEventInput(BaseModel):
    event_type: str
    action: str
    resource: ResourceRef
    decision: str
    reason_code: str | None = None
    metadata: dict[str, JsonValue] = Field(default_factory=dict)

class AuditEvent(BaseModel):
    audit_event_id: str
    tenant_id: str | None
    principal_id: str
    trace_id: TraceId
    event: AuditEventInput
    prior_event_hash: HashRef | None
    event_hash: HashRef
    created_at: datetime

class AuditChainResult(BaseModel):
    tenant_id: str
    status: Literal["pass", "fail"]
    checked_count: int = Field(ge=0)
    first_failure_id: str | None
    checked_at: datetime
```

## 4. Lakehouse and spatial DTOs

```python
class LakeSnapshotRef(BaseModel):
    table_name: str
    snapshot_id: str
    schema_hash: HashRef
    row_count: int = Field(ge=0)
    committed_at: datetime

class LakeMigration(BaseModel):
    migration_id: str
    package_id: str
    sql: str
    sha256: HashRef

class LakeMigrationResult(BaseModel):
    migration_id: str
    applied: bool
    catalog_version: str
    applied_at: datetime

class SpatialInspection(BaseModel):
    geometry_column: str
    geometry_type: str | None
    source_crs: str | None
    row_count: int = Field(ge=0)
    null_geometry_count: int = Field(ge=0)
    invalid_geometry_count: int = Field(ge=0)
    bounds: tuple[float, float, float, float] | None
    warnings: list[str]

class SpatialTransformPlan(BaseModel):
    geometry_column: str
    source_crs: str
    target_crs: Literal["EPSG:4326"] = "EPSG:4326"
    repair_mode: Literal["none", "make_valid", "reject_invalid"]
    retain_source_geometry: bool = True

class SpatialTransformResult(BaseModel):
    table: Any  # runtime-only pyarrow.Table; excluded from serialization
    inspection_before: SpatialInspection
    inspection_after: SpatialInspection
    transformed_count: int = Field(ge=0)
    repaired_count: int = Field(ge=0)
    rejected_count: int = Field(ge=0)
    transformation_hash: HashRef

class GeoParquetArtifact(BaseModel):
    local_path: Path
    size_bytes: int = Field(ge=0)
    sha256: HashRef
    row_count: int = Field(ge=0)
    schema_hash: HashRef
    geometry_column: str
    crs: str
```

`SpatialTransformResult.table` and `GeoParquetArtifact.local_path` are runtime-only and never cross API/persistence boundaries.

## 5. Ingestion DTOs

```python
class FetchedResponse(BaseModel):
    request: FetchRequest
    observation: HttpObservation
    local_spool_path: Path
    sha256: HashRef
    size_bytes: int = Field(ge=0)
    detected_content_type: str | None
    classification: Literal["expected_data", "document", "empty", "maintenance_html", "error_body", "unsupported"]
    warning_codes: list[str]

class PreservedRawArtifact(BaseModel):
    body: ObjectRef
    source_metadata: ObjectRef | None
    manifest: RawArtifactManifest
    manifest_ref: ObjectRef

class DiscoveryRunResult(BaseModel):
    scan: CatalogScan
    batches: int = Field(ge=0)
    discovered_count: int = Field(ge=0)
    next_cursor: DiscoveryCursor | None
    terminal: bool
    evidence: list[EvidenceRef]
    warnings: list[str]

class SnapshotRunResult(BaseModel):
    asset_id: AssetId
    revision: SourceRevisionSummary
    interpretation: SourceInterpretation
    checkpoint: CheckpointRecord | None
    status: Literal["created", "unchanged", "metadata_only", "failed"]
    evidence: list[EvidenceRef]
    warnings: list[str]

class OrphanRawObject(BaseModel):
    object_ref: ObjectRef
    expected_manifest_key: ObjectKey | None
    source_system_id: SourceSystemId | None
    asset_id: AssetId | None
    first_observed_at: datetime
    classification: Literal["staging", "body_without_manifest", "manifest_without_catalog", "unknown"]

class ReconciliationResult(BaseModel):
    object_ref: ObjectRef
    action: Literal["catalog_registered", "staging_deleted", "retained_for_review", "no_op"]
    revision_id: RevisionId | None
    safe_code: str | None
    completed_at: datetime

class DltExtractionPlan(BaseModel):
    source_system_id: SourceSystemId
    asset_id: AssetId
    source_revision_id: RevisionId
    resource_name: str
    table_contract: TableContract
    incremental_cursor: CheckpointCandidate | None
    options: dict[str, JsonValue]
```

Local spool paths are runtime-only and are removed/quarantined according to run outcome.

## 6. Parser and source DTOs

```python
class ParserSelection(BaseModel):
    parser_id: str
    inspection: ParseInspection
    selection_reason: Literal["explicit_hint", "media_signature", "extension"]

class ParseExecutionState(BaseModel):
    parser_id: str
    parser_version: str
    source_revision_id: RevisionId
    input_hash: HashRef
    table_contract_id: TableContractId
    rows_seen: int = Field(ge=0)
    rows_emitted: int = Field(ge=0)
    rows_quarantined: int = Field(ge=0)
    schema_hash: HashRef
    warning_codes: list[str]
    quarantine_objects: list[ObjectRef]

class HostPolicyRequirement(BaseModel):
    source_system_id: SourceSystemId
    host_pattern: str
    requires_authentication: bool = False
    required_secret_names: list[str] = Field(default_factory=list)
    max_response_bytes_hint: int | None = Field(default=None, ge=1)
```

`SourcePureDependencies` is a frozen runtime dataclass, not serialized:

```python
@dataclass(frozen=True)
class SourcePureDependencies:
    clock: Clock
    id_factory: IdFactory
    canonicalize_url: Callable[[str], str]
```

## 7. Quality DTOs

```python
class ProposedAssertion(BaseModel):
    asset_id: AssetId
    field_path: str
    value: JsonValue
    confidence: float = Field(ge=0, le=1)
    proposal_method: str
    evidence: list[EvidenceRef]

class ReviewAssertionRequest(BaseModel):
    decision: Literal["approve", "reject", "needs_more_evidence"]
    reason: str = Field(min_length=1, max_length=5000)
    evidence: list[EvidenceRef] = Field(default_factory=list)

class PreferredAssertionResult(BaseModel):
    asset_id: AssetId
    field_path: str
    selected: AssetAssertion | None
    candidates: list[AssetAssertion]
    rule_version: str
    warnings: list[str]

class QualityEvaluationContext(BaseModel):
    target_id: str
    table_contract_id: TableContractId
    source_revision_ids: list[RevisionId]
    lake_snapshot: LakeSnapshotRef
    pipeline_run_id: PipelineRunId

class QualityRunRequest(BaseModel):
    target_id: str
    table_contract_id: TableContractId
    source_revision_ids: list[RevisionId]
    rule_ids: list[str] = Field(default_factory=list)

class QualityRunResult(BaseModel):
    target_id: str
    results: list[QualityResult]
    passed: int = Field(ge=0)
    failed: int = Field(ge=0)
    errors: int = Field(ge=0)
    completed_at: datetime

class PromotionTarget(BaseModel):
    target_type: Literal["materialization", "search_index", "metric", "report"]
    target_id: str
    current_version: str | None
    candidate_version: str

class PromotionDecision(BaseModel):
    decision: Literal["allow", "allow_with_warnings", "block"]
    blocking_result_ids: list[QualityResultId]
    warning_result_ids: list[QualityResultId]
    rule_set_hash: HashRef
```

## 8. Geography DTOs

```python
class GeographyResolutionRequest(BaseModel):
    value: str
    scheme: str | None = None
    code: str | None = None
    reference_date: date | None = None
    parent_code: str | None = None

class GeographyUnit(BaseModel):
    geography_id: str
    scheme: str
    code: str
    name: str
    level: str
    parent_geography_id: str | None
    valid_from: date | None
    valid_to: date | None
    geography_version_id: str

class GeographyVersion(BaseModel):
    geography_version_id: str
    scheme: str
    label: str
    valid_from: date | None
    valid_to: date | None
    source_revision_id: RevisionId
    boundary_object: ObjectRef | None
    status: Literal["draft", "current", "superseded"]

class GeographyVersionFilters(BaseModel):
    schemes: list[str] = Field(default_factory=list)
    statuses: list[str] = Field(default_factory=list)
    reference_date: date | None = None

class CrosswalkRequest(BaseModel):
    source_geography_id: str
    target_version_id: str
    reference_date: date | None = None

class CrosswalkCandidate(BaseModel):
    target_geography_id: str
    weight: float | None = Field(default=None, ge=0)
    relation: Literal["same", "split", "merge", "overlap", "unknown"]
    evidence: list[EvidenceRef]

class CrosswalkResult(BaseModel):
    source_geography_id: str
    target_version_id: str
    status: Literal["resolved", "ambiguous", "unresolved"]
    candidates: list[CrosswalkCandidate]

class GeometryValidationRequest(BaseModel):
    geometry_revision_id: str
    source_revision_id: RevisionId
    source_crs: str | None
    repair_mode: Literal["none", "make_valid", "reject_invalid"]

class GeometryValidationResult(BaseModel):
    geometry_revision_id: str
    status: Literal["valid", "valid_with_repairs", "invalid", "failed"]
    inspection: SpatialInspection
    normalized_artifact: ObjectRef | None
    rejected_artifact: ObjectRef | None
    evidence: list[EvidenceRef]

class GeographyProfile(BaseModel):
    geography: GeographyUnit
    as_of: date | None
    metrics: list[MetricResult]
    source_revision_ids: list[RevisionId]
    boundary_version: GeographyVersion | None
    caveats: list[str]
```

### 8.1 Geography search

```python
class GeographySearchRequest(BaseModel):
    query: str | None = None
    schemes: list[str] = Field(default_factory=list)
    levels: list[str] = Field(default_factory=list)
    parent_geography_id: str | None = None
    reference_date: date | None = None
```

## 9. Entity, metric, and curated-model DTOs

### 9.1 Entity reads

```python
class EntityIdentifierSummary(BaseModel):
    scheme: str
    value_masked: str
    verified: bool
    evidence: list[EvidenceRef]

class EntitySummary(BaseModel):
    entity_id: str
    entity_type: str
    preferred_name: str
    status: Literal["active", "inactive", "merged", "under_review"]
    identifiers: list[EntityIdentifierSummary]
    evidence: list[EvidenceRef]
    updated_at: datetime

class EntityFact(BaseModel):
    fact_id: str
    fact_type: str
    value: JsonValue
    valid_from: date | None
    valid_to: date | None
    assertion_type: Literal["SOURCE", "DERIVED", "PROPOSED", "REVIEWED"]
    evidence: list[EvidenceRef]

class EntityDetail(EntitySummary):
    names: list[str]
    facts: list[EntityFact]
    source_asset_ids: list[AssetId]
    warnings: list[str]

class EntityRelationship(BaseModel):
    relationship_id: str
    relationship_type: str
    source_entity_id: str
    target_entity_id: str
    source_entity_name: str | None = None
    target_entity_name: str | None = None
    valid_from: date | None
    valid_to: date | None
    confidence: float | None = Field(default=None, ge=0, le=1)
    review_status: str
    evidence: list[EvidenceRef]

class EntitySearchRequest(BaseModel):
    query: str
    entity_types: list[str] = Field(default_factory=list)
    identifier_scheme: str | None = None
    statuses: list[str] = Field(default_factory=list)

class EntityRelationshipQuery(BaseModel):
    relationship_types: list[str] = Field(default_factory=list)
    direction: Literal["outgoing", "incoming", "both"] = "both"
    as_of: date | None = None
```

### 9.2 Metrics

```python
class MetricDefinition(BaseModel):
    metric_code: str
    display_name: str
    description: str
    unit: str
    dimensions: list[str]
    current_version_id: MetricVersionId
    methodology_document_ids: list[str]

class MetricVersion(BaseModel):
    metric_version_id: MetricVersionId
    metric_code: str
    version: int = Field(ge=1)
    approved_query_id: str
    query_hash: HashRef
    parameter_schema: dict[str, JsonValue]
    source_dependencies: list[str]
    geography_scheme: str | None
    valid_from: date
    valid_to: date | None

class MetricFilters(BaseModel):
    query: str | None = None
    dimensions: list[str] = Field(default_factory=list)
    current_only: bool = True

class MetricExecutionPlan(BaseModel):
    request: MetricRequest
    metric_version: MetricVersion
    approved_query_id: str
    query_hash: HashRef
    parameters_hash: HashRef
    source_snapshots: list[LakeSnapshotRef]
    source_revision_ids: list[RevisionId]
    geography_version_id: str | None
    limits: QueryLimits

class CuratedBuildContext(BaseModel):
    model_id: str
    model_version: str
    source_snapshots: list[LakeSnapshotRef]
    source_revision_ids: list[RevisionId]
    target_contract: TableContract
    pipeline_run_id: PipelineRunId
```

## 10. Search DTOs

```python
class SearchBuildRequest(BaseModel):
    index_name: str
    index_version: str
    source_table: Literal["silver.document_chunk"] = "silver.document_chunk"
    source_snapshot_id: str
    mode: Literal["fts", "hybrid"]
    embedding_provider_id: str | None = None
    embedding_model: str | None = None
    embedding_dimensions: int | None = Field(default=None, ge=1)
    object_prefix: str

class SearchPromotionResult(BaseModel):
    index_name: str
    prior_version: str | None
    current_version: str
    manifest_hash: HashRef
    promoted_at: datetime
```

## 11. Reporting DTOs

```python
ReportArtifactKind = Literal["input_json", "evidence_json", "html", "pdf"]

class ClaimVerificationFailure(BaseModel):
    claim_id: str
    code: str
    safe_message: str

class ClaimVerificationResult(BaseModel):
    report_id: ReportId
    passed: bool
    verified_claim_ids: list[str]
    failures: list[ClaimVerificationFailure]
    evidence_hash: HashRef

class RenderedHtml(BaseModel):
    report_id: ReportId
    template_code: str
    template_version: int
    canonical_html: str
    sha256: HashRef

class RenderedPdf(BaseModel):
    report_id: ReportId
    local_path: Path
    size_bytes: int = Field(ge=0)
    sha256: HashRef
```

`RenderedPdf.local_path` is runtime-only. The final public result contains an immutable `ObjectRef`.

## 12. Agent guardrail DTOs

```python
class GuardrailDecision(BaseModel):
    allowed: bool
    code: str
    safe_message: str
    redacted_payload: JsonObject | None = None

class ToolEvidenceLedgerEntry(BaseModel):
    tool_call_id: str
    tool_name: str
    ok: bool
    evidence: list[EvidenceRef]
    input_hash: HashRef
    output_hash: HashRef | None

class ToolEvidenceLedger(BaseModel):
    agent_run_id: AgentRunId
    entries: list[ToolEvidenceLedgerEntry]

class CitationVerificationResult(BaseModel):
    valid: bool
    verified_claim_ids: list[str]
    unsupported_claim_ids: list[str]
    unknown_evidence_ids: list[EvidenceId]
```

## 13. API request, callback, health, and composition DTOs

External API bodies exclude server-owned principal, tenant, generated ID, and idempotency fields. P20 constructs the internal P01 request using authenticated context and headers.

```python
class MetricRunBody(BaseModel):
    parameters: dict[str, JsonValue] = Field(default_factory=dict)
    as_of: datetime | None = None

class CreateReportRequest(BaseModel):
    template_code: str
    template_version: int = Field(ge=1)
    locale: str = "es-CO"
    parameters: dict[str, JsonValue] = Field(default_factory=dict)

class ReportRunningCallback(BaseModel):
    report_id: ReportId
    dagster_run_id: str
    idempotency_key: str
    occurred_at: datetime

class ReportCompleteCallback(BaseModel):
    result: ReportResult
    dagster_run_id: str
    idempotency_key: str

class ReportFailCallback(BaseModel):
    report_id: ReportId
    dagster_run_id: str
    safe_error_code: str
    idempotency_key: str
    occurred_at: datetime

class AgentCompleteCallback(BaseModel):
    result: AgentRunResult
    idempotency_key: str

class LivenessResponse(BaseModel):
    status: Literal["ok"]
    release_id: str
    timestamp: datetime

class StartupResponse(BaseModel):
    status: Literal["starting", "ready", "failed"]
    release_id: str
    checks: list[DependencyCheck]

class ReadinessResponse(BaseModel):
    ready: bool
    release_id: str
    degraded_features: list[str]
    safe_codes: list[str]

class DetailedHealthResponse(BaseModel):
    live: LivenessResponse
    startup: StartupResponse
    readiness: ReadinessResponse
    dependencies: list[DependencyCheck]
```

`ApiServices` is a frozen runtime dataclass, not serialized. It contains only public service interfaces and no SQLite/DuckDB/Lance/object-store handles.

```python
@dataclass(frozen=True)
class ApiServices:
    catalog: CatalogQueryService
    application_state: ApplicationState
    quality: QualityReviewService
    geographies: GeographyReferenceService
    geometry: GeometryService
    entities: EntityReadService
    metric_registry: MetricRegistry
    metrics: MetricService
    documents: DocumentSearchService
    queries: QueryService
    report_drafts: ReportDraftService
    reports: ReportReadService
    agents: AgentRunner
    health: HealthService
    logger: StructuredLogger
```

Every field is constructed by the P20-owned application composition root from declared package factories. P20 route modules receive only the field they require through dependency functions, making accidental cross-domain calls visible in tests and static import checks. P25 verifies the resulting composition against frozen registries but never edits P20-owned code.

## 14. Orchestration DTOs and runtime resources

```python
class SourceOrchestrationDescriptor(BaseModel):
    source_system_id: SourceSystemId
    package_id: str
    discoverer_factory: str
    planner_factory: str
    interpreter_factory: str
    table_contract_ids: list[TableContractId]
    default_scan_schedule: str | None
    default_refresh_schedule: str | None
    partitions: Literal["none", "source", "asset", "date", "geography"]
    host_concurrency_key: str
```

Factory paths use `<distribution-module>:<exported-name>` and are validated against the package registry; arbitrary import paths from configuration are rejected.

```python
@dataclass(frozen=True)
class OrchestrationResources:
    object_store: ObjectStore
    catalog_state: CatalogState
    pending_reports: PendingReportRequestService
    report_callbacks: ReportStateCallbackClient
    lake_reader_factory: LakeReaderFactory
    lake_commit: LakeCommitService
    lake_migrations: LakeMigrationRunner
    ingestion: IngestionServices
    parsers: ParseService
    quality: QualityRunner
    geography: GeographyResolver
    metrics: MetricService
    search_builder: SearchIndexBuilder
    reports: ReportArtifactService
    logger: StructuredLogger
```

```python
@dataclass(frozen=True)
class IngestionServices:
    http: ManagedHttpClient
    host_policies: HostPolicyRegistry
    raw_preservation: RawPreservationService
    discovery: DiscoveryRunner
    snapshots: SnapshotRunner
    reconciler: FetchReconciler
    dlt: DltAdapter
```

`OrchestrationResources` and `IngestionServices` are frozen dataclasses. P21 may provide Dagster resource wrappers around them, but package logic receives only the public interfaces.

## 15. Release evidence DTOs

```python
class PackageVerificationRef(BaseModel):
    package_id: str
    commit: str
    object_ref: ObjectRef
    sha256: HashRef
    passed: bool

class ReleaseEvidenceInputs(BaseModel):
    release_id: str
    git_commit: str
    build_id: str
    spec_hashes: dict[str, HashRef]
    contract_hashes: dict[str, HashRef]
    package_verifications: list[PackageVerificationRef]
    migration_hashes: dict[str, HashRef]
    openapi_hash: HashRef
    dagster_graph_hash: HashRef
    image_digests: dict[str, str]
    edge_mode: Literal["direct", "cloudflare"]
    litestream_enabled: bool = False
    off_host_mutable_state_recovery: bool = False
    recovery_evidence: ObjectRef | None = None
    known_limitations: list[str]
    rollback_release_id: str | None

class ReleaseEvidenceManifest(BaseModel):
    contract_version: Literal["1.0"] = "1.0"
    release_id: str
    git_commit: str
    build_id: str
    generated_at: datetime
    inputs_hash: HashRef
    package_verifications: list[PackageVerificationRef]
    acceptance_summary: dict[str, int]
    artifacts: list[ObjectRef]
    edge_mode: Literal["direct", "cloudflare"]
    litestream_enabled: bool = False
    off_host_mutable_state_recovery: bool = False
    recovery_evidence: ObjectRef | None = None
    known_limitations: list[str]
    rollback_release_id: str | None
    manifest_hash: HashRef
```

## 16. Runtime-only type rule

The following values may exist in process memory but are never serialized or exposed through API, agent, report, audit, manifest, or release evidence:

```text
SQLite connections/cursors
DuckDB connections/relations
DuckLake catalog handles
Lance dataset/table handles
PyArrow filesystem handles
httpx clients/responses
FastAPI Request/Response/Depends objects
Dagster contexts/resources/events
OpenAI Agents SDK model/session objects
file descriptors and unrestricted local paths
secret plaintext
```

When a runtime-only type appears above, its containing DTO is an internal non-JSON model and must have a separate serialized result type at the next boundary.
