# PUBLIC_INTERFACES.md

## Normative callable, process, and integration interfaces

This document freezes the public boundary between implementation packages. It is written for parallel implementation by many agents: an agent should be able to implement one package using only its owned paths, these interfaces, P01 schemas, and dependency fakes.

## 1. Authority map

No document silently overrides another. A mismatch is a contract defect and blocks implementation until P01/P25 resolves it.

| Concern | Normative source |
|---|---|
| Product and release behavior | `REQUIREMENTS.md` |
| Component roles, topology, trust boundaries, state ownership | `ARCHITECTURE.md` |
| Persistent entities, tables, columns, object prefixes | `DATA_MODEL.md` |
| Package ownership, dependencies, allowed network/state | `PACKAGE_CONTRACTS.md` and `PACKAGE_REGISTRY.json` |
| P01 payload models and serialization | `PACKAGE_CONTRACTS.md` sections 4–13 and generated `contracts/**` |
| Callable Python protocols and method semantics | this document |
| HTTP method/path/auth/request/response contract | this document plus generated OpenAPI |
| Dagster asset/job/schedule/sensor names | this document |
| Build order and task assignment | `IMPLEMENTATION_PLAN.md` |
| Release proof | `ACCEPTANCE_TESTS.md` |
| Agent behavior and conflict prevention | `AGENTS.md` |

## 2. Global interface rules

### 2.1 Public imports

Each package exports one public module. Consumers import only these modules.

```text
cpdi_contracts
cpdi_config
cpdi_object_store
cpdi_catalog_state
cpdi_app_state
cpdi_lakehouse
cpdi_ingest
cpdi_parsers
cpdi_source_socrata
cpdi_source_nada
cpdi_source_arcgis
cpdi_source_web
cpdi_quality
cpdi_geography
cpdi_metrics
cpdi_search
cpdi_query
cpdi_reports
cpdi_agent
cpdi_api.contracts
cpdi_orchestration.public
cpdi_observability
```

A module or symbol beginning with `_` is private. Importing another package's framework adapter, storage handle, connection, migration runner internals, or test fixture is forbidden.

### 2.2 Interface implementation rule

- P01 owns serialized DTOs, IDs, errors, and protocol-neutral enums.
- The producing package owns the protocol implementation and may own a protocol declaration when it contains no implementation detail.
- Framework adapters depend inward on domain interfaces.
- FastAPI request objects, Dagster contexts, HTTPX responses, DuckDB connections, SQLite connections, Lance tables, PyArrow filesystems, and OpenAI SDK objects never cross a package boundary.
- PyArrow `Table`/`RecordBatch` may cross only the parser-to-lakehouse in-process boundary declared here.

### 2.3 Sync and async

- Network I/O and long-lived API orchestration methods are `async`.
- Embedded database transactions and deterministic transforms are synchronous unless their implementation requires a worker thread.
- FastAPI offloads blocking DuckDB/Lance/WeasyPrint work through bounded executors; domain signatures remain synchronous where appropriate.
- A package cannot expose both sync and async variants of the same operation in R1.

### 2.4 Context

Reads accept `ReadContext`; mutations accept `MutationContext`; pipeline work accepts `RunContext`. These P01 models carry trace, actor, tenant, purpose, idempotency, and run identity without importing FastAPI or Dagster.

### 2.5 Errors

Public methods raise only documented domain exceptions exported by P01:

```text
ContractViolation
NotFound
Conflict
Unauthorized
Forbidden
PolicyRejected
DependencyUnavailable
RateLimited
ResourceLimitExceeded
UnsupportedResource
IntegrityFailure
RetryableOperationFailure
PermanentOperationFailure
```

Each exception converts to `ErrorDetail`. Private exceptions are caught at the producing package boundary. Safe messages contain no SQL text, local paths, secrets, response bodies, prompt content, or restricted rows.

### 2.6 Idempotency

Every write/commit/build/promotion method requires an idempotency key through `MutationContext`, `RunContext`, or the request DTO. Replaying the same key with the same canonical input returns the same logical result. Replaying it with a different input hash raises `Conflict(code="IDEMPOTENCY_KEY_REUSED")`.

### 2.7 Concurrency

```text
catalog.sqlite writer       P04, serialized
app.sqlite writer          P05, serialized
DuckLake writer            P06, pool limit 1 + advisory lock
Lance current promotion    P16, pool limit 1 + atomic pointer
report object finalization P18, immutable/idempotent
```

Readers may be concurrent. No consumer holds a producer's transaction or engine handle.

### 2.8 Pagination

List/search interfaces use `CursorPageRequest` and `CursorPage[T]`. A cursor is opaque and tied to query filters, sort version, tenant, and authorization scope. Offset pagination is not part of a public application interface.

### 2.9 Time and randomness

Runtime packages receive `Clock` and `IdFactory` dependencies in constructors:

```python
class Clock(Protocol):
    def now_utc(self) -> datetime: ...

class IdFactory(Protocol):
    def new_uuid(self) -> str: ...
```

Default tests use fixed implementations. Source packages never call wall-clock or random functions directly.

### 2.10 Contract fixtures

Every public interface has:

```text
contracts/jsonschema/<domain>/<model>-1.0.json
fixtures/contracts/<interface-id>/valid/*.json
fixtures/contracts/<interface-id>/invalid/*.json
tests/contract/test_<interface-id>.py
```

The producer runs the contract suite. Consumers run the same fixture suite against fakes and adapters.

## 3. Shared service-construction, logging, and health contracts

Packages expose factories; they do not create global singletons at import time.

### 3.1 Structured logging protocol

P01 declares the protocol so every package can depend on it without importing P23 or creating a dependency cycle. P23 provides the production implementation and release-wide aggregation.

```python
class StructuredLogger(Protocol):
    def bind(self, **context: JsonValue) -> StructuredLogger: ...
    def debug(self, event: str, **fields: JsonValue) -> None: ...
    def info(self, event: str, **fields: JsonValue) -> None: ...
    def warning(self, event: str, **fields: JsonValue) -> None: ...
    def error(self, event: str, **fields: JsonValue) -> None: ...
```

### 3.2 Health contribution and aggregation protocols

P01 declares the dependency-neutral protocols. P20 exposes HTTP health routes; P22 supplies runtime checks; P23 implements aggregation and release evidence.

```python
class HealthContributor(Protocol):
    name: str
    critical_for_startup: bool
    critical_for_readiness: bool
    def check(self) -> DependencyCheck: ...

class HealthService(Protocol):
    def liveness(self) -> LivenessResponse: ...
    def startup(self) -> StartupResponse: ...
    def readiness(self) -> ReadinessResponse: ...
    def details(self) -> DetailedHealthResponse: ...
```

### 3.3 Constructor dependencies

```python
@dataclass(frozen=True)
class ServiceDependencies:
    clock: Clock
    id_factory: IdFactory
    logger: StructuredLogger
```

Resource-owning packages additionally receive their own validated P02 settings. Constructors perform no network call, migration, index build, extension install, or external model call. Startup code explicitly calls `initialize()`/`check()` where defined.

## 4. P02 — Configuration and secret interfaces

### 4.1 Public surface

```python
from cpdi_config import (
    AgentSettings,
    ApiSettings,
    CommonSettings,
    DagsterSettings,
    EdgeSettings,
    QuerySettings,
    StorageSettings,
    load_agent_settings,
    load_api_settings,
    load_dagster_settings,
    load_query_settings,
    load_storage_settings,
    redact,
)
```

The exact fields are defined in `PACKAGE_CONTRACTS.md` P02. All models are frozen and use `extra="forbid"`.

### 4.2 Environment/file mapping

| Settings field | Input name | Required when | Secret |
|---|---|---|---|
| `CommonSettings.environment` | `CPDI_ENVIRONMENT` | always | no |
| `CommonSettings.release_id` | `CPDI_RELEASE_ID` | always | no |
| `CommonSettings.state_dir` | `CPDI_STATE_DIR` | always | no |
| `CommonSettings.work_dir` | `CPDI_WORK_DIR` | always | no |
| `CommonSettings.cache_dir` | `CPDI_CACHE_DIR` | always | no |
| `CommonSettings.litestream_enabled` | `LITESTREAM_ENABLED` | always; must be true in production | no |
| `EdgeSettings.mode` | `EDGE_MODE` | API/ops | no |
| `EdgeSettings.public_base_url` | `PUBLIC_BASE_URL` | API/ops | no |
| `EdgeSettings.trusted_proxy_cidrs` | `TRUSTED_PROXY_CIDRS` | cloudflare mode; optional in direct mode (proxies whose forwarding headers set the API rate-limit key) | no |
| `EdgeSettings.tunnel_connector_hosts` | `TUNNEL_CONNECTOR_HOSTS` | optional; names of the tunnel connectors whose `CF-Connecting-IP` is believed | no |
| origin certificate | `CLOUDFLARE_ORIGIN_CERT_FILE` | cloudflare mode | file path |
| origin key | `CLOUDFLARE_ORIGIN_KEY_FILE` | cloudflare mode | secret file |
| object endpoint | `HETZNER_S3_ENDPOINT` | object clients | no |
| object region | `HETZNER_S3_REGION` | object clients | no |
| object bucket | `HETZNER_S3_BUCKET` | object clients | no |
| object access key | `HETZNER_S3_ACCESS_KEY_ID_FILE` | object clients | secret file |
| object secret | `HETZNER_S3_SECRET_ACCESS_KEY_FILE` | object clients | secret file |
| API token pepper | `APP_TOKEN_PEPPER_FILE` | API | secret file |
| internal callback | `INTERNAL_CALLBACK_SECRET_FILE` | API/Dagster | secret file |
| agent API key | `OPENAI_API_KEY_FILE` | agent enabled | secret file |
| agent model | `OPENAI_MODEL` | agent enabled | no |
| CORS origins | `CORS_ALLOWED_ORIGINS` | API | no |
| Dagster cancelled-slot cleanup | `DAGSTER_FREE_SLOTS_AFTER_RUN_END_SECONDS` | Dagster; default 300 | no |

### 4.3 Loader behavior

- Each loader reads the environment once, reads required secret files, validates, then returns an immutable model.
- Empty secret files, group/world-readable production secret files, relative paths, wildcard production CORS, and unknown enum values fail startup.
- `redact()` recursively redacts `SecretStr`, secret-file content, authorization headers, cookies, access keys, and values whose key matches the redaction registry.
- P02 never writes an `.env` file.

### 4.4 Independent verification

```text
uv run python scripts/verify_package.py P02
artifacts/verification/packages/P02.json
contracts/config/settings-v1.json
```

## 5. P03 — ObjectStore interface

### 5.1 Protocol

```python
class ObjectStore(Protocol):
    def put_file(
        self,
        source: Path,
        destination: ObjectKey,
        metadata: ObjectMetadata,
    ) -> ObjectRef: ...

    def open_reader(self, ref: ObjectRef) -> BinaryIO: ...
    def download(self, ref: ObjectRef, destination: Path) -> Path: ...
    def exists(self, key: ObjectKey) -> bool: ...
    def stat(self, key: ObjectKey) -> ObjectStat: ...
    def list_prefix(self, prefix: str, *, limit: int = 1000) -> Iterable[ObjectStat]: ...
    def delete_staging(self, prefix: str) -> int: ...
    def check(self) -> DependencyCheck: ...
```

`DependencyCheck` contains `name`, `status`, `latency_ms`, `safe_code`, and no credential or endpoint query string.

### 5.2 Implementations

```text
LocalFilesystemObjectStore  deterministic local/contract tests
PyArrowS3ObjectStore        production Hetzner Object Storage
```

### 5.3 Semantics

- `put_file` computes SHA-256 and size while streaming.
- A missing destination is created once.
- An existing destination with the same hash/size is an idempotent replay.
- An existing destination with different bytes raises `IntegrityFailure(code="IMMUTABLE_OBJECT_CONFLICT")`.
- `open_reader` verifies the requested bucket/key identity; hash verification may be eager or on close but must be tested.
- `download` writes to a sibling temporary file, verifies, `fsync`s where supported, then atomically renames.
- `list_prefix` returns lexicographically sorted keys and refuses unbounded root listing in production.
- Only staging prefixes can be deleted. No interface exists to delete immutable raw, lake, report, or release-evidence objects.

### 5.4 Prefix constructors

P03 exports pure constructors; business packages never concatenate object paths.

```python
raw_body_key(source_system_id, asset_id, sha256) -> ObjectKey
raw_http_key(source_system_id, asset_id, sha256) -> ObjectKey
source_manifest_key(source_system_id, asset_id, revision_id) -> ObjectKey
scan_manifest_key(source_system_id, scan_run_id) -> ObjectKey
lake_data_prefix(schema, table) -> str
geoparquet_key(dataset_id, revision_id, part_id) -> ObjectKey
search_snapshot_prefix(index_name, index_version) -> str
report_artifact_key(report_id, artifact_kind, sha256) -> ObjectKey
release_evidence_key(release_id, filename) -> ObjectKey
```

## 6. P04 — Catalog state interfaces

### 6.1 Session boundary

```python
class CatalogState(Protocol):
    def initialize(self) -> MigrationSummary: ...
    def read(self, context: ReadContext) -> ContextManager[CatalogReadSession]: ...
    def write(self, context: MutationContext | RunContext) -> ContextManager[CatalogWriteSession]: ...
    def integrity_check(self) -> IntegrityCheckResult: ...
```

No SQLite connection escapes either session. A session is invalid after context-manager exit.

### 6.2 Catalog query facade

```python
class CatalogQueryService(Protocol):
    def search_assets(self, request: CatalogSearchRequest, context: ReadContext) -> CatalogSearchResult: ...
    def get_asset(self, asset_id: AssetId, options: CatalogAssetDetailOptions, context: ReadContext) -> AssetDetail: ...
    def list_revisions(self, asset_id: AssetId, page: CursorPageRequest, context: ReadContext) -> CursorPage[SourceRevisionSummary]: ...
    def coverage(self, request: CoverageQuery, context: ReadContext) -> CoverageResult: ...
```

The facade composes P04 repositories only. Quality rows written by P13 are read through P04's `QualityReader`; P04 does not import P13.

### 6.3 Repository protocols

```python
class SourceSystemReader(Protocol):
    def get(self, source_system_id: SourceSystemId) -> SourceDescriptor: ...
    def list(self, page: CursorPageRequest) -> CursorPage[SourceDescriptor]: ...

class SourceSystemRepository(SourceSystemReader, Protocol):
    def upsert_descriptor(self, descriptor: SourceDescriptor) -> SourceDescriptor: ...
    def set_enabled(self, source_system_id: SourceSystemId, enabled: bool, expected_version: int) -> SourceDescriptor: ...

class AssetReader(Protocol):
    def get(self, asset_id: AssetId) -> SourceAsset: ...
    def get_by_external_identity(self, source_system_id: SourceSystemId, external_identity: str) -> SourceAsset | None: ...
    def search(self, request: CatalogSearchRequest) -> CatalogSearchResult: ...
    def list_revisions(self, asset_id: AssetId, page: CursorPageRequest) -> CursorPage[SourceRevisionSummary]: ...

class AssetRepository(AssetReader, Protocol):
    def upsert_discovered(self, resource: DiscoveredResource, scan_run_id: ScanRunId) -> SourceAsset: ...
    def set_materialization_tier(self, asset_id: AssetId, tier: int, reason: str, expected_version: int) -> SourceAsset: ...
    def mark_missing(self, asset_id: AssetId, scan_run_id: ScanRunId) -> SourceAsset: ...

class ScanReader(Protocol):
    def get_scan(self, scan_run_id: ScanRunId) -> CatalogScan: ...
    def latest_scan(self, source_system_id: SourceSystemId) -> CatalogScan | None: ...

class ScanRepository(ScanReader, Protocol):
    def begin_scan(self, source_system_id: SourceSystemId, scanner_version: str, started_at: datetime) -> CatalogScan: ...
    def record_observation(self, scan_run_id: ScanRunId, resource: DiscoveredResource) -> ScanObservation: ...
    def record_terminal_exception(self, scan_run_id: ScanRunId, code: str, safe_message: str, resource_identity: str) -> ScanObservation: ...
    def finish_scan(self, scan_run_id: ScanRunId, counts: CoverageBucket, completed_at: datetime) -> CatalogScan: ...

class RevisionReader(Protocol):
    def get(self, revision_id: RevisionId) -> SourceRevisionSummary: ...
    def get_current(self, asset_id: AssetId) -> SourceRevisionSummary | None: ...

class RevisionRepository(RevisionReader, Protocol):
    def register_raw_revision(self, manifest: RawArtifactManifest) -> SourceRevisionSummary: ...
    def mark_parse_status(self, revision_id: RevisionId, status: str, summary: ParseSummary | None, safe_error_code: str | None) -> SourceRevisionSummary: ...
    def record_source_replacement(self, asset_id: AssetId, prior_revision_id: RevisionId, new_revision_id: RevisionId, evidence: Sequence[EvidenceRef]) -> ReplacementEvent: ...

class CheckpointReader(Protocol):
    def get(self, source_system_id: SourceSystemId, asset_id: AssetId, checkpoint_kind: str) -> CheckpointRecord | None: ...

class CheckpointRepository(CheckpointReader, Protocol):
    def compare_and_set(self, source_system_id: SourceSystemId, asset_id: AssetId, checkpoint_kind: str, expected_version: int | None, candidate: CheckpointCandidate, committed_revision_id: RevisionId) -> CheckpointRecord: ...

class AssertionReader(Protocol):
    def list_for_asset(self, asset_id: AssetId, as_of: datetime | None = None) -> list[AssetAssertion]: ...

class AssertionRepository(AssertionReader, Protocol):
    def append(self, candidate: AssetAssertionCandidate, source_revision_id: RevisionId) -> AssetAssertion: ...
    def record_review(self, assertion_id: str, decision: ReviewAssertionRequest, evidence: Sequence[EvidenceRef]) -> ReviewDecision: ...

class QualityReader(Protocol):
    def list_for_target(self, target_id: str, page: CursorPageRequest) -> CursorPage[QualityResult]: ...
    def open_anomalies(self, filters: QualityAnomalyFilters, page: CursorPageRequest) -> CursorPage[QualityAnomaly]: ...

class QualityRepository(QualityReader, Protocol):
    def record_result(self, result: QualityResult) -> QualityResult: ...

class MaterializationReader(Protocol):
    def current(self, table_contract_id: TableContractId, partition_values: Mapping[str, JsonValue]) -> MaterializationRecord | None: ...

class MaterializationRepository(MaterializationReader, Protocol):
    def begin(self, request: MaterializationBeginRequest) -> MaterializationRecord: ...
    def complete(self, materialization_id: str, result: LakeCommitResult) -> MaterializationRecord: ...
    def fail(self, materialization_id: str, safe_code: str) -> MaterializationRecord: ...

class SearchIndexReaderState(Protocol):
    def current(self, index_name: str) -> SearchIndexRecord | None: ...
    def previous(self, index_name: str) -> SearchIndexRecord | None: ...

class SearchIndexRepository(SearchIndexReaderState, Protocol):
    def register_build(self, manifest: SearchIndexManifest) -> SearchIndexRecord: ...
    def promote(self, index_name: str, index_version: str, expected_current: str | None) -> SearchIndexRecord: ...

class CatalogEventReader(Protocol):
    def list_for_object(self, object_type: str, object_id: str, page: CursorPageRequest) -> CursorPage[CatalogEvent]: ...

class CatalogEventRepository(CatalogEventReader, Protocol):
    def append(self, event_type: str, object_type: str, object_id: str, payload: Mapping[str, JsonValue]) -> CatalogEvent: ...
```

### 6.4 Read session

```python
class CatalogReadSession(Protocol):
    source_systems: SourceSystemReader
    assets: AssetReader
    scans: ScanReader
    revisions: RevisionReader
    checkpoints: CheckpointReader
    assertions: AssertionReader
    quality: QualityReader
    materializations: MaterializationReader
    search_indexes: SearchIndexReaderState
    events: CatalogEventReader
```

### 6.5 Write session

```python
class CatalogWriteSession(CatalogReadSession, Protocol):
    source_systems: SourceSystemRepository
    assets: AssetRepository
    scans: ScanRepository
    revisions: RevisionRepository
    checkpoints: CheckpointRepository
    assertions: AssertionRepository
    quality: QualityRepository
    materializations: MaterializationRepository
    search_indexes: SearchIndexRepository
    events: CatalogEventRepository
```

### 6.6 Source system repository

| Method | Input | Output | Mutation rule |
|---|---|---|---|
| `get` | `SourceSystemId` | `SourceDescriptor` | none |
| `list` | `CursorPageRequest` | `CursorPage[SourceDescriptor]` | none |
| `upsert_descriptor` | `SourceDescriptor` | `SourceDescriptor` | same source/code may update only versioned mutable metadata |
| `set_enabled` | source ID, boolean | `SourceDescriptor` | expected version required |

### 6.7 Asset repository

| Method | Input | Output | Rule |
|---|---|---|---|
| `get` | `AssetId` | `SourceAsset` | not-found is explicit |
| `get_by_external_identity` | source ID, external ID/canonical URL | `SourceAsset | None` | canonical matching only |
| `search` | `CatalogSearchRequest`, context | `CatalogSearchResult` | authorization/access filter in repository |
| `upsert_discovered` | `DiscoveredResource`, `ScanRunId` | `SourceAsset` | deterministic identity; never deletes history |
| `set_materialization_tier` | asset ID, tier, reason | `SourceAsset` | expected version required |
| `mark_missing` | asset ID, scan ID | `SourceAsset` | creates status event; no deletion |
| `list_revisions` | asset ID, page | `CursorPage[SourceRevisionSummary]` | newest first |

### 6.8 Scan repository

```python
begin_scan(source_system_id, scanner_version, started_at) -> CatalogScan
record_observation(scan_run_id, DiscoveredResource) -> ScanObservation
record_terminal_exception(scan_run_id, code, safe_message, resource_identity) -> ScanObservation
finish_scan(scan_run_id, counts, completed_at) -> CatalogScan
get_scan(scan_run_id) -> CatalogScan
latest_scan(source_system_id) -> CatalogScan | None
```

`finish_scan` verifies discovered = classified + unresolved terminal counts according to the coverage contract.

### 6.9 Revision repository

```python
register_raw_revision(RawArtifactManifest) -> SourceRevisionSummary
get(revision_id) -> SourceRevisionSummary
get_current(asset_id) -> SourceRevisionSummary | None
mark_parse_status(revision_id, status, ParseSummary | None, safe_error_code | None) -> SourceRevisionSummary
record_source_replacement(asset_id, prior_revision_id, new_revision_id, evidence) -> ReplacementEvent
```

A revision cannot be registered until the raw body and manifest are readable and hash-valid.

### 6.10 Checkpoint repository

```python
get(source_system_id, asset_id, checkpoint_kind) -> CheckpointRecord | None
compare_and_set(
    source_system_id,
    asset_id,
    checkpoint_kind,
    expected_version,
    candidate: CheckpointCandidate,
    committed_revision_id,
) -> CheckpointRecord
```

Only P07 through a P04 write session advances source checkpoints. Candidate values never become current before raw/catalog commit.

### 6.11 Assertion/quality/materialization/search state

```python
AssertionRepository.append(candidate, source_revision_id) -> AssetAssertion
AssertionRepository.list_for_asset(asset_id, as_of=None) -> list[AssetAssertion]
AssertionRepository.record_review(assertion_id, decision, evidence) -> ReviewDecision

QualityRepository.record_result(QualityResult) -> QualityResult
QualityRepository.list_for_target(target_id, page) -> CursorPage[QualityResult]
QualityRepository.open_anomalies(filters, page) -> CursorPage[QualityAnomaly]

MaterializationRepository.begin(request) -> MaterializationRecord
MaterializationRepository.complete(materialization_id, LakeCommitResult) -> MaterializationRecord
MaterializationRepository.fail(materialization_id, safe_code) -> MaterializationRecord
MaterializationRepository.current(table_contract_id, partition_values) -> MaterializationRecord | None

SearchIndexRepository.register_build(SearchIndexManifest) -> SearchIndexRecord
SearchIndexRepository.promote(index_name, index_version, expected_current) -> SearchIndexRecord
SearchIndexRepository.current(index_name) -> SearchIndexRecord | None
SearchIndexRepository.previous(index_name) -> SearchIndexRecord | None
```

### 6.12 Event repository

```python
append(event_type, object_type, object_id, payload, context) -> CatalogEvent
list_for_object(object_type, object_id, page) -> CursorPage[CatalogEvent]
```

Events are append-only and canonical-JSON hashed.

## 7. P05 — Application state interfaces

### 7.1 ApplicationState

```python
class ApplicationState(Protocol):
    def initialize(self) -> MigrationSummary: ...
    def read(self, context: ReadContext) -> ContextManager[ApplicationReadSession]: ...
    def write(self, context: MutationContext) -> ContextManager[ApplicationWriteSession]: ...
    def integrity_check(self) -> IntegrityCheckResult: ...

class ApplicationReadSession(Protocol):
    principals: PrincipalRepository
    authorization: AuthorizationService
    cases: CaseRepository
    reports: ReportRequestRepository
    agent_runs: AgentRunRepository
    audit: ApplicationAuditRepository

class ApplicationWriteSession(ApplicationReadSession, Protocol):
    pass
```

A read session returns repository views whose mutation methods raise `ContractViolation(code="READ_SESSION_MUTATION")`; a write session permits mutations under the enclosing transaction/context.

### 7.2 Identity and authorization

```python
class PrincipalRepository(Protocol):
    def resolve_bearer(self, bearer_token: SecretStr) -> Principal: ...
    def get_principal(self, principal_id: str) -> Principal: ...
    def create_api_client(self, request: CreateApiClientRequest, context: MutationContext) -> ApiClientSecretOnce: ...
    def revoke_api_client(self, api_client_id: str, context: MutationContext) -> ApiClientRecord: ...

class AuthorizationService(Protocol):
    def authorize(self, principal: Principal, action: str, resource: ResourceRef) -> AuthorizationDecision: ...
    def require(self, principal: Principal, action: str, resource: ResourceRef) -> None: ...
```

Authorization executes before revealing resource existence. `ApiClientSecretOnce` is returned once and never persisted in plaintext.

### 7.3 Cases

```python
class CaseRepository(Protocol):
    def create(self, request: CreateCaseRequest, context: MutationContext) -> CaseDetail: ...
    def get(self, case_id: str, context: ReadContext) -> CaseDetail: ...
    def list(self, filters: CaseFilters, page: CursorPageRequest, context: ReadContext) -> CursorPage[CaseSummary]: ...
    def update(self, case_id: str, patch: UpdateCaseRequest, context: MutationContext) -> CaseDetail: ...
    def add_note(self, case_id: str, request: AddCaseNoteRequest, context: MutationContext) -> CaseNote: ...
    def add_subject(self, case_id: str, request: AddCaseSubjectRequest, context: MutationContext) -> CaseSubject: ...
```

Case notes are append-only; corrections supersede rather than overwrite.

### 7.4 Report requests

```python
class PendingReportRequestService(Protocol):
    def list_pending(
        self,
        page: CursorPageRequest,
        context: ReadContext,
    ) -> CursorPage[ReportRequestState]: ...

class ReportRequestRepository(Protocol):
    def create(self, request: ReportRequest, context: MutationContext) -> ReportRequestState: ...
    def get(self, report_id: ReportId, context: ReadContext) -> ReportRequestState: ...
    def list_pending(self, page: CursorPageRequest, context: ReadContext) -> CursorPage[ReportRequestState]: ...
    def mark_running(self, report_id: ReportId, dagster_run_id: str, context: MutationContext) -> ReportRequestState: ...
    def complete(self, result: ReportResult, context: MutationContext) -> ReportRequestState: ...
    def fail(self, report_id: ReportId, safe_code: str, context: MutationContext) -> ReportRequestState: ...
```

P05 supplies `PendingReportRequestService` through a read-only SQLite adapter. P21 receives only that facade, never `ApplicationState` or a write session. The report sensor launches idempotently from pending rows, then reports `running`, `complete`, or `fail` through signed internal FastAPI callbacks; only P05 performs the SQLite mutation.

### 7.5 Agent runs

```python
class AgentRunRepository(Protocol):
    def create(self, request: CreateAgentRunRequest, context: MutationContext) -> AgentRunState: ...
    def get(self, agent_run_id: AgentRunId, context: ReadContext) -> AgentRunState: ...
    def mark_running(self, agent_run_id: AgentRunId, model: str, prompt_version: str) -> AgentRunState: ...
    def append_tool_call(self, agent_run_id: AgentRunId, call: RecordedToolCall) -> RecordedToolCall: ...
    def complete(self, agent_run_id: AgentRunId, result: AgentRunResult) -> AgentRunState: ...
    def fail(self, agent_run_id: AgentRunId, safe_code: str) -> AgentRunState: ...
```

### 7.6 Audit

```python
class ApplicationAuditRepository(Protocol):
    def append(self, event: AuditEventInput, context: ReadContext | MutationContext) -> AuditEvent: ...
    def list_for_object(self, resource: ResourceRef, page: CursorPageRequest, context: ReadContext) -> CursorPage[AuditEvent]: ...
    def verify_chain(self, tenant_id: str, start_id: str | None = None) -> AuditChainResult: ...
```

## 8. P06 — DuckDB/DuckLake interfaces

### 8.1 Factories

```python
class LakeReaderFactory(Protocol):
    def open(self, context: ReadContext, *, purpose: Literal["query", "metric", "search", "quality", "report"]) -> ContextManager[LakeReader]: ...

class LakeWriterFactory(Protocol):
    def open(self, context: RunContext) -> ContextManager[LakeWriter]: ...
```

Reader connections are read-only, use pinned extensions, fixed memory/thread limits, and no filesystem/network access beyond the configured DuckLake/object-store attachment.

### 8.2 Reader

```python
class LakeReader(Protocol):
    def execute_arrow(self, sql: str, parameters: Sequence[object] = ()) -> pyarrow.Table: ...
    def describe_view(self, view_name: str) -> ApprovedView: ...
    def current_snapshot(self, table_name: str) -> LakeSnapshotRef: ...
```

`execute_arrow` is an internal trusted interface. P17 is the only package allowed to accept user/model-originated SQL before calling it.

### 8.3 Writer and commits

```python
class LakeWriter(Protocol):
    def commit_batches(self, request: LakeCommitRequest, batches: Iterable[ParsedBatch]) -> LakeCommitResult: ...
    def execute_migration(self, migration: LakeMigration) -> LakeMigrationResult: ...

class LakeCommitService(Protocol):
    def commit(self, request: LakeCommitRequest, batches: Iterable[ParsedBatch], context: RunContext) -> LakeCommitResult: ...

class LakeMigrationRunner(Protocol):
    def plan(self, target_version: str | None = None) -> tuple[LakeMigration, ...]: ...
    def apply(self, migrations: Sequence[LakeMigration], context: RunContext) -> tuple[LakeMigrationResult, ...]: ...
    def integrity_check(self) -> IntegrityCheckResult: ...
```

`LakeCommitService` owns lock acquisition, writer lifetime, idempotent commit replay, and materialization status updates. `LakeMigrationRunner` is called only by the one-shot migration profile. The underlying writer verifies contract ID/version/schema hash, source revision identity, partition values, batch lineage, and row counts before promotion.

### 8.4 Arrow registration

```python
class ArrowRegistration(Protocol):
    def register_table(self, reader_or_writer: LakeReader | LakeWriter, name: str, table: pyarrow.Table) -> ContextManager[None]: ...
    def register_batches(self, writer: LakeWriter, name: str, batches: Iterable[pyarrow.RecordBatch]) -> ContextManager[None]: ...
```

Registration names are generated by P06 and cannot be caller-provided SQL identifiers.

### 8.5 Spatial runtime

```python
class SpatialRuntime(Protocol):
    def inspect(self, table: pyarrow.Table, geometry_column: str, source_crs: str | None) -> SpatialInspection: ...
    def normalize_to_epsg4326(self, table: pyarrow.Table, plan: SpatialTransformPlan) -> SpatialTransformResult: ...
    def write_geoparquet(self, result: SpatialTransformResult, destination: Path) -> GeoParquetArtifact: ...
```

Every repair/transform operation records its function, parameters, source CRS, target CRS, affected count, and before/after evidence hashes.

### 8.6 Approved views

```python
class ApprovedViewRegistry(Protocol):
    def get(self, view_name: str) -> ApprovedView: ...
    def list_for_roles(self, roles: Sequence[str]) -> tuple[ApprovedView, ...]: ...
    def registry_hash(self) -> HashRef: ...
```

Only `gold` and `report` views in this registry are available to P17.

## 9. P07 — Ingestion runtime interfaces

### 9.1 Managed HTTP

```python
class ManagedHttpClient(Protocol):
    async def fetch(self, request: FetchRequest, context: RunContext) -> FetchedResponse: ...
    async def close(self) -> None: ...
```

`FetchedResponse` contains `HttpObservation`, a bounded local spool path, size, SHA-256, detected media type, and classification. It never exposes the underlying `httpx.Response`.

`ManagedHttpClient` may execute a `POST` only when the request method is present in the resolved `HostPolicy.allowed_methods`. POST requests carry the P01 canonical JSON-body fields and are sent with exactly `Content-Type: application/json`; P07 rejects mismatched body hash/size or non-JSON payloads before network I/O. Redirects are policy-checked before the next request and never send a POST body to an unapproved or POST-disallowed host. Retry replay of POST is disabled unless the originating policy explicitly includes POST in `retryable_methods`. Request bodies are excluded from URLs, safe observations, exceptions, and persisted source manifests.

### 9.2 Host policy

```python
class HostPolicyRegistry(Protocol):
    def get_for_url(self, url: AnyHttpUrl) -> HostPolicy: ...
    def require_redirect(self, original: AnyHttpUrl, target: AnyHttpUrl) -> HostPolicy: ...
```

A redirect is evaluated before the next request. DNS/host/scheme escapes are rejected.

### 9.3 Raw preservation

```python
class RawPreservationService(Protocol):
    def preserve(
        self,
        request: FetchRequest,
        fetched: FetchedResponse,
        source_metadata: bytes | None,
        context: RunContext,
    ) -> PreservedRawArtifact: ...
```

`PreservedRawArtifact` contains immutable `ObjectRef`s plus a `RawArtifactManifest`; it does not advance a checkpoint.

### 9.4 Discovery runner

```python
class DiscoveryRunner(Protocol):
    async def run(
        self,
        discoverer: Discoverer,
        request: DiscoveryRequest,
        context: RunContext,
    ) -> DiscoveryRunResult: ...
```

The runner owns network execution for planned discovery requests, writes each observation through P04, records terminal failures, and returns counts/cursor/evidence.

### 9.5 Snapshot runner

```python
class SnapshotRunner(Protocol):
    async def run(
        self,
        planner: SnapshotPlanner,
        interpreter: SourceInterpreter,
        asset: SourceAsset,
        previous: SourceRevisionSummary | None,
        context: RunContext,
    ) -> SnapshotRunResult: ...
```

Required order:

```text
plan -> fetch -> spool/hash -> immutable object -> manifest -> catalog revision
-> source interpretation -> checkpoint compare-and-set -> result
```

### 9.6 Fetch reconciliation

```python
class FetchReconciler(Protocol):
    def find_orphans(self, older_than: datetime, limit: int) -> list[OrphanRawObject]: ...
    def reconcile(self, orphan: OrphanRawObject, context: RunContext) -> ReconciliationResult: ...
```

It may finalize a missing catalog registration when all evidence verifies, or delete only an eligible staging object. It cannot delete immutable raw evidence.

### 9.7 Selective dlt adapter

```python
class DltAdapter(Protocol):
    def is_enabled_for(self, source_system_id: SourceSystemId, resource_kind: str) -> bool: ...
    def execute(self, plan: DltExtractionPlan, context: RunContext) -> Iterator[ParsedBatch]: ...
```

The adapter is optional and must emit the same P01 contracts as the native path. No downstream package knows whether dlt was used.

## 10. P08 — Parser runtime interfaces

### 10.1 Registry and selection

```python
class ParserRegistry(Protocol):
    def register(self, parser: Parser) -> None: ...
    def inspect_all(self, artifact: LocalArtifact) -> tuple[ParseInspection, ...]: ...
    def select(self, artifact: LocalArtifact, hint: str | None = None) -> ParserSelection: ...
    def get(self, parser_id: str) -> Parser: ...
```

Selection is deterministic: explicit allowed hint, then media signature, then extension; no silent fallback after a parser starts emitting rows.

### 10.2 Parse service

```python
class ParseService(Protocol):
    def prepare(self, object_ref: ObjectRef, workspace: Path) -> LocalArtifact: ...
    def plan(self, artifact: LocalArtifact, table_contract: TableContract, options: Mapping[str, JsonValue]) -> ParserPlan: ...
    def parse(self, artifact: LocalArtifact, plan: ParserPlan, context: RunContext) -> Iterator[ParsedBatch]: ...
    def summarize(self, emitted: ParseExecutionState) -> ParseSummary: ...
```

### 10.3 Safety limits

The public parse plan freezes:

```text
maximum archive members
maximum expanded bytes
maximum compression ratio
maximum nesting depth
allowed selected members
batch row target
maximum rows where applicable
encoding policy
strict/lenient row policy
```

A rejected archive member is evidence, not silently skipped.

## 11. P09–P12 — Source package interfaces

All source packages implement P01 `Discoverer`, `SnapshotPlanner`, and `SourceInterpreter`. They return plans/interpretations and never instantiate HTTP, object-store, SQLite, DuckDB, Dagster, or FastAPI clients.

### 11.1 Shared export contract

```python
SOURCE_DESCRIPTOR: SourceDescriptor
TABLE_CONTRACTS: tuple[TableContract, ...]
HOST_POLICY_REQUIREMENTS: tuple[HostPolicyRequirement, ...]

def build_discoverer(dependencies: SourcePureDependencies) -> Discoverer: ...
def build_snapshot_planner(dependencies: SourcePureDependencies) -> SnapshotPlanner: ...
def build_interpreter(dependencies: SourcePureDependencies) -> SourceInterpreter: ...
```

`SourcePureDependencies` contains clock, ID factory, canonical URL normalizer, and source-specific pure parsers only.

### 11.2 P09 Socrata exports

```text
SOCRATA_SOURCE_DESCRIPTOR
SOCRATA_TABLE_CONTRACTS
SocrataDiscoverer
SocrataSnapshotPlanner
SocrataInterpreter
SocrataPaginationStrategy
```

External identity is domain + Socrata 4x4 ID. A view/revision replacement is explicit. Pagination plans include stable ordering/cursor proof and reconciliation requests.

### 11.3 P10 NADA exports

```text
NADA_SOURCE_DESCRIPTOR
NADA_TABLE_CONTRACTS
NadaDiscoverer
NadaSnapshotPlanner
NadaInterpreter
NadaAccessClassifier
```

An access decision is returned before any distribution request. Restricted/licensed content produces metadata/package-inventory plans only unless an authorization token reference is supplied by policy outside the source package.

### 11.4 P11 ArcGIS exports

```text
ARCGIS_SOURCE_DESCRIPTOR
ARCGIS_TABLE_CONTRACTS
ArcGisDiscoverer
ArcGisSnapshotPlanner
ArcGisInterpreter
ArcGisPaginationStrategy
```

The pagination strategy returns one of `object_id_batches`, `stable_offset`, or `unsupported`, plus completeness assertions. Geometry and CRS claims remain source assertions until P14/P13 validate them.

### 11.5 P12 web/federated exports

```text
WEB_SOURCE_DESCRIPTOR
WEB_TABLE_CONTRACTS
DaneWebDiscoverer
WebSnapshotPlanner
WebInterpreter
FederatedResourceClassifier
```

The classifier returns a canonical resource kind, authoritative-host assessment, next adapter/source family, access hint, and evidence. It does not recursively follow arbitrary external domains.

## 12. P13 — Quality interfaces

### 12.1 Assertions

```python
class AssertionService(Protocol):
    def append_source_assertions(self, interpretation: SourceInterpretation, context: RunContext) -> tuple[AssetAssertion, ...]: ...
    def propose(self, proposal: ProposedAssertion, context: MutationContext) -> AssetAssertion: ...
    def review(self, assertion_id: str, request: ReviewAssertionRequest, context: MutationContext) -> ReviewDecision: ...
```

### 12.2 Preferred assertion selection

```python
class PreferredAssertionSelector(Protocol):
    def select(self, asset_id: AssetId, field_path: str, as_of: datetime | None = None) -> PreferredAssertionResult: ...
```

The deterministic precedence is versioned and returns selected assertion, rejected candidates, rule version, and evidence. It never overwrites source assertions.

### 12.3 Quality rules and runner

```python
class QualityRule(Protocol):
    spec: QualityRuleSpec
    def evaluate(self, context: QualityEvaluationContext) -> QualityResult: ...

class QualityRuleRegistry(Protocol):
    def get(self, rule_id: str, version: int | None = None) -> QualityRule: ...
    def for_table(self, table_contract_id: TableContractId) -> tuple[QualityRule, ...]: ...

class QualityRunner(Protocol):
    def run(self, request: QualityRunRequest, context: RunContext) -> QualityRunResult: ...
```

### 12.4 Quality review service

```python
class QualityReviewService(Protocol):
    def list_anomalies(self, filters: QualityAnomalyFilters, page: CursorPageRequest, context: ReadContext) -> CursorPage[QualityAnomaly]: ...
    def review_anomaly(self, anomaly_id: str, request: ReviewAnomalyRequest, context: MutationContext) -> ReviewDecision: ...
```

### 12.5 Promotion gate

```python
class PromotionGate(Protocol):
    def evaluate(self, target: PromotionTarget, results: Sequence[QualityResult]) -> PromotionDecision: ...
```

A decision is `allow`, `allow_with_warnings`, or `block`. Blocking preserves the prior current materialization.

## 13. P14 — Geography interfaces

### 13.1 Reference registry

```python
class GeographyReferenceService(Protocol):
    def search(self, request: GeographySearchRequest, page: CursorPageRequest, context: ReadContext) -> CursorPage[GeographyUnit]: ...
    def get_unit(self, scheme: str, code: str, reference_date: date | None) -> GeographyUnit: ...
    def get_version(self, geography_version_id: str) -> GeographyVersion: ...
    def list_versions(self, filters: GeographyVersionFilters) -> tuple[GeographyVersion, ...]: ...
```

### 13.2 Resolution

```python
class GeographyResolver(Protocol):
    def resolve(self, request: GeographyResolutionRequest, context: ReadContext) -> GeographyResolution: ...
    def resolve_batch(self, requests: Sequence[GeographyResolutionRequest], context: RunContext) -> tuple[GeographyResolution, ...]: ...
```

Code + scheme + effective date is preferred. Name-only ambiguity is returned, never arbitrarily broken.

### 13.3 Crosswalk and geometry

```python
class GeographyCrosswalkService(Protocol):
    def map(self, request: CrosswalkRequest, context: ReadContext) -> CrosswalkResult: ...

class GeometryService(Protocol):
    def validate_revision(self, request: GeometryValidationRequest, context: RunContext) -> GeometryValidationResult: ...
    def build_profile(self, geography_id: str, as_of: date | None, context: ReadContext) -> GeographyProfile: ...
```

## 14. P15 — Metrics and curated model interfaces

### 14.1 Entity read service

```python
class EntityReadService(Protocol):
    def search(self, request: EntitySearchRequest, page: CursorPageRequest, context: ReadContext) -> CursorPage[EntitySummary]: ...
    def get(self, entity_id: str, context: ReadContext) -> EntityDetail: ...
    def relationships(self, entity_id: str, request: EntityRelationshipQuery, page: CursorPageRequest, context: ReadContext) -> CursorPage[EntityRelationship]: ...
```

Entity resolution and canonical-link writes occur in curated Dagster work, not in these read methods.

### 14.2 Entity match candidates

```python
class EntityResolutionObservation:
    source_system_id: str
    source_asset_id: str
    source_revision_id: str
    source_record_id: str
    evidence_id: str
    legal_name: str
    identifier_scheme: str | None
    identifier_value: str | None
    department: str | None
    city: str | None
    ciiu: str | None
    quality_status: Literal["pass", "warning"]
    access_class: Literal["PUBLIC"]

class EntityResolutionModelReceipt:
    model_id: str
    model_version: str
    model_hash: str
    splink_version: str
    calibration_status: Literal["bootstrap_unvalidated"]
    blocking_rule_ids: tuple[str, ...]

class EntityMatchCandidate:
    candidate_pair_id: str
    left_observation_ref: str
    right_observation_ref: str
    source_system_ids: tuple[str, ...]
    source_asset_ids: tuple[str, ...]
    source_revision_ids: tuple[str, ...]
    evidence_ids: tuple[str, ...]
    blocking_rule_id: str
    match_probability: float
    match_weight: float
    feature_bayes_factors: dict[str, float]
    identifier_signal: Literal["exact_agreement", "conflict", "not_comparable"]
    candidate_status: Literal["proposed", "blocked_identifier_conflict"]
    decision_constraint: Literal["probabilistic_review_only", "exact_identifier_conflict"]
    model_receipt: EntityResolutionModelReceipt
    review_status: Literal["review_required"]
    promotion_status: Literal["not_promoted"]
    auto_usable: Literal[False]

class EntityMatchCandidateBatch:
    candidates: tuple[EntityMatchCandidate, ...]
    model_receipt: EntityResolutionModelReceipt
    observation_count: int
    comparison_count: int
    minimum_match_probability: float
    result_hash: str

class EntityCandidateResolver(Protocol):
    def resolve(
        self,
        observations: Iterable[EntityResolutionObservation],
        *,
        token_key: bytes,
        minimum_match_probability: float,
        max_comparisons: int,
    ) -> EntityMatchCandidateBatch: ...
```

Splink runs only as a bounded candidate scorer. Its output retains opaque
observation references, model/version/hash, source revisions, evidence,
blocking rule, comparison evidence, and an explicit review-only constraint.
Conflicting comparable identifiers are blocked, and no probabilistic output is
auto-usable or promoted into canonical identity state.

### 14.3 Metric definitions

```python
class MetricRegistry(Protocol):
    def get_definition(self, code: str) -> MetricDefinition: ...
    def get_version(self, metric_version_id: MetricVersionId) -> MetricVersion: ...
    def list(self, filters: MetricFilters, page: CursorPageRequest) -> CursorPage[MetricDefinition]: ...
    def registry_hash(self) -> HashRef: ...
```

### 14.4 Execution

```python
class MetricService(Protocol):
    def plan(self, request: MetricRequest, context: ReadContext) -> MetricExecutionPlan: ...
    def run(self, request: MetricRequest, context: ReadContext) -> MetricResult: ...
```

The plan pins metric version, approved SQL hash, parameters, source snapshot/revisions, geography version, and query limits. Result evidence includes the query execution and source revision identities.

### 14.5 Curated models

```python
class CuratedModel(Protocol):
    model_id: str
    version: str
    output_contract: TableContract
    def build(self, context: CuratedBuildContext) -> Iterable[ParsedBatch]: ...

class CuratedModelRegistry(Protocol):
    def get(self, model_id: str, version: str | None = None) -> CuratedModel: ...
    def list(self) -> tuple[CuratedModel, ...]: ...
    def registry_hash(self) -> HashRef: ...
```

P15 owns SQL under `/sql/curation/**`; durable lake access goes through P06.
The sole embedded-engine exception is Splink's private in-memory DuckDB backend
for bounded, transient entity-candidate scoring. It has no listener and cannot
write canonical entity state.

## 15. P16 — Lance search interfaces

### 15.1 Embeddings

```python
class EmbeddingProvider(Protocol):
    provider_id: str
    model: str
    dimensions: int
    def embed(self, texts: Sequence[str]) -> Sequence[Sequence[float]]: ...
```

The default index must support FTS with no embedding provider. Embeddings are optional, versioned, batched, and never receive prohibited text.

### 15.2 Build and promotion

```python
class SearchIndexBuilder(Protocol):
    def build(self, request: SearchBuildRequest, context: RunContext) -> SearchIndexManifest: ...

class SearchIndexPromoter(Protocol):
    def promote(self, manifest: SearchIndexManifest, expected_current: str | None, context: RunContext) -> SearchPromotionResult: ...
    def rollback(self, index_name: str, target_version: str, context: RunContext) -> SearchPromotionResult: ...
```

Builds are immutable. P16 packages each completed local dataset as deterministic `snapshot.tar.zst` plus `manifest.json`, uploads both under the version prefix, downloads and hash-verifies the archive, restores an immutable local cache, and only then changes one atomic current pointer. Public search never reads object storage synchronously.

### 15.3 Read and search

```python
class LanceSearchSnapshot(Protocol):
    manifest: SearchIndexManifest
    def search(self, request: SearchRequest) -> SearchResponse: ...
    def close(self) -> None: ...

class SearchIndexReader(Protocol):
    def open_current(self, index_name: str, context: ReadContext) -> ContextManager[LanceSearchSnapshot]: ...

class DocumentSearchService(Protocol):
    def search(self, request: SearchRequest, context: ReadContext) -> SearchResponse: ...
```

Authorization/access-class/tenant filtering is applied before hits leave P16. Search responses return evidence references, not raw object paths.

## 16. P17 — SQL safety and query interfaces

### 16.1 SQL policy

```python
class SqlPolicy(Protocol):
    def evaluate(self, request: AnalyticalQueryRequest, allowed_views: Sequence[ApprovedView]) -> SqlPolicyDecision: ...
```

Evaluation stages are fixed:

```text
parse DuckDB dialect
-> require exactly one statement
-> require query expression
-> reject forbidden nodes/functions
-> resolve all table/view references
-> require approved view and role
-> normalize parameters
-> enforce row limit
-> produce normalized SQL/query hash
```

### 16.2 Query service

```python
class QueryService(Protocol):
    def execute(self, request: AnalyticalQueryRequest, context: ReadContext) -> AnalyticalQueryResponse: ...

class ApprovedQueryService(Protocol):
    def execute_by_id(self, approved_query_id: str, parameters: Mapping[str, JsonValue], context: ReadContext) -> AnalyticalQueryResponse: ...
```

Runtime defense remains active even after policy approval: read-only connection, no extension install/load, no attach/detach, no file readers, no secret functions, fixed memory/threads/time, cancellation, result byte cap.

### 16.3 Result hash

```python
class QueryResultHasher(Protocol):
    def hash(self, columns: Sequence[QueryColumn], rows: Iterable[Sequence[JsonValue]]) -> HashRef: ...
```

Canonical hash behavior is shared with report claim verification.

## 17. P18 — Reporting interfaces

### 17.1 Input construction

```python
class ReportInputBuilder(Protocol):
    def build(self, request: ReportRequest, context: ReadContext) -> ReportInput: ...

class ClaimVerifier(Protocol):
    def verify(self, report_input: ReportInput, context: ReadContext) -> ClaimVerificationResult: ...
```

Input construction may call only P17 approved-query/query services and P05 read services. Template execution performs no query.

### 17.2 Rendering

```python
class JinjaReportRenderer(Protocol):
    def render(self, report_input: ReportInput) -> RenderedHtml: ...

class PdfRenderer(Protocol):
    def render(self, html: RenderedHtml, workspace: Path) -> RenderedPdf: ...

class ReportDraftService(Protocol):
    def prepare(self, request: ReportDraftRequest, context: ReadContext) -> ReportDraftResult: ...

class ReportReadService(Protocol):
    def get(self, report_id: ReportId, context: ReadContext) -> ReportRequestState: ...
    def get_artifact(self, report_id: ReportId, artifact_kind: ReportArtifactKind, context: ReadContext) -> ReportArtifact: ...
    def open_artifact(self, report_id: ReportId, artifact_kind: ReportArtifactKind, context: ReadContext) -> ContextManager[BinaryIO]: ...
```

Jinja uses `StrictUndefined`, autoescape, pinned template version/hash, and local assets. WeasyPrint network fetching is disabled.

### 17.3 Artifact finalization

```python
class ReportArtifactService(Protocol):
    def finalize(self, request: ReportRequest, report_input: ReportInput, html: RenderedHtml, pdf: RenderedPdf, context: RunContext) -> ReportResult: ...
```

Four immutable artifacts are required: input JSON, evidence JSON, HTML, PDF. A released result requires zero unverified material claims and a recorded reviewer where policy requires it.

## 18. P19 — Agent interfaces

### 18.1 Frozen tool registry

Exactly these names/signatures exist in R1:

```text
catalog_search(CatalogSearchRequest) -> ToolEnvelope[CatalogSearchResult]
catalog_get_asset(GetAssetRequest) -> ToolEnvelope[AssetDetail]
document_search(SearchRequest) -> ToolEnvelope[SearchResponse]
metric_run(MetricRequest) -> ToolEnvelope[MetricResult]
analytics_query(AnalyticalQueryRequest) -> ToolEnvelope[AnalyticalQueryResponse]
report_prepare_draft(ReportDraftRequest) -> ToolEnvelope[ReportDraftResult]
```

Tool backends are fixed:

```text
catalog_search, catalog_get_asset  -> P04 CatalogQueryService
document_search                    -> P16 DocumentSearchService
metric_run                         -> P15 MetricService
analytics_query                    -> P17 QueryService
report_prepare_draft               -> P18 ReportDraftService
```

### 18.2 Tool adapter

```python
class AgentToolRegistry(Protocol):
    def names(self) -> tuple[str, ...]: ...
    def json_schemas(self) -> Mapping[str, JsonObject]: ...
    async def invoke(self, name: str, payload: JsonObject, context: AgentContext) -> ToolEnvelope[JsonValue]: ...
```

The registry validates strict input JSON against P01 before invoking a service. Tool adapters add actor/tenant/purpose from `AgentContext`; model-supplied identity fields are ignored/rejected.

### 18.3 Guardrails and citation verification

```python
class AgentGuardrails(Protocol):
    def preflight(self, request: AgentRunRequest, context: AgentContext) -> GuardrailDecision: ...
    def before_tool(self, tool_name: str, payload: JsonObject, context: AgentContext) -> GuardrailDecision: ...
    def validate_output(self, draft: AgentDraft, ledger: ToolEvidenceLedger, context: AgentContext) -> AgentRunResult: ...

class CitationVerifier(Protocol):
    def verify(self, claims: Sequence[AgentClaim], ledger: ToolEvidenceLedger) -> CitationVerificationResult: ...
```

### 18.4 Agent runner

```python
class AgentRunner(Protocol):
    async def run(self, request: AgentRunRequest, context: AgentContext) -> AgentRunResult: ...
```

The runner is bounded by turns, calls, query rows, elapsed time, and cost. Every SDK `RunConfig` sets `trace_include_sensitive_data=False`; the redacted P05-backed audit record is the authoritative trace. It has no direct SQL, HTTP, shell, filesystem, database, object-store, or report-publication tool.

### 18.5 Audit recorder

```python
class AgentAuditRecorder(Protocol):
    def start(self, request: AgentRunRequest, context: AgentContext, model: str, prompt_version: str) -> None: ...
    def record_tool(self, record: RecordedToolCall) -> None: ...
    def finish(self, result: AgentRunResult) -> None: ...
    def fail(self, safe_code: str) -> None: ...
```

Inputs/outputs are redacted and hashed. Restricted content prohibited from model egress is not persisted as prompt text. `AgentAuditRecorder` is implemented as a P19 adapter over P05 `AgentRunRepository` and `ApplicationAuditRepository`; P19 never opens `app.sqlite`.

## 19. P20 — FastAPI HTTP interface

### 19.1 Common HTTP rules

- Base path is `/v1`; health paths are unversioned.
- JSON content type is required for JSON mutations.
- Bearer authentication is resolved by P05.
- Request ID and trace ID are accepted/generated and echoed.
- Mutations require `Idempotency-Key`; missing key returns `400`.
- Optimistic updates use `If-Match` where applicable.
- List endpoints use `limit` and `cursor` only.
- Errors use `ErrorEnvelope` and never expose dependency internals.
- Public OpenAPI is deterministic and checked into `apps/web-contract/openapi-v1.json`.

### 19.2 Health routes

| Method/path | Auth | Response | Meaning |
|---|---|---|---|
| `GET /health/live` | none | `LivenessResponse` | process loop alive; no dependency checks |
| `GET /health/startup` | edge-minimal | `StartupResponse` | settings/migrations/service construction complete |
| `GET /health/ready` | edge-minimal | `ReadinessResponse` | required read dependencies available |
| `GET /internal/health/details` | internal/tailnet | `DetailedHealthResponse` | dependency-by-dependency status |

### 19.3 Catalog routes

| Method/path | Required permission | Request | Success response | Service call |
|---|---|---|---|---|
| `GET /v1/catalog/assets` | `catalog:read` | `CatalogSearchRequest` from query params | `CatalogSearchResult` | P04 asset search |
| `GET /v1/catalog/assets/{asset_id}` | `catalog:read` | path + `CatalogAssetDetailOptions` | `AssetDetail` | P04 `CatalogQueryService` |
| `GET /v1/catalog/assets/{asset_id}/revisions` | `catalog:read` | page params | `CursorPage[SourceRevisionSummary]` | P04 |
| `GET /v1/catalog/coverage` | `catalog:read` | `CoverageQuery` | `CoverageResult` | P04 coverage facade |

### 19.4 Search routes

| Method/path | Permission | Request | Response | Service |
|---|---|---|---|---|
| `GET /v1/search/documents` | `search:read` | `SearchRequest` query representation | `SearchResponse` | P16 |

A POST alias is not included in R1. Query text length and filter count are bounded.

### 19.5 Geography and entity routes

| Method/path | Permission | Response owner |
|---|---|---|
| `GET /v1/geographies` | `geography:read` | `GeographySearchRequest` + page -> `CursorPage[GeographyUnit]` via P14 |
| `GET /v1/geographies/{geography_id}/profile` | `geography:read` | path + `as_of` -> `GeographyProfile` via P14 |
| `GET /v1/entities` | `entity:read` | `EntitySearchRequest` + page -> `CursorPage[EntitySummary]` via P15 |
| `GET /v1/entities/{entity_id}` | `entity:read` | path -> `EntityDetail` via P15 |
| `GET /v1/entities/{entity_id}/relationships` | `entity:read` | `EntityRelationshipQuery` + page -> `CursorPage[EntityRelationship]` via P15 |

No entity route performs on-request entity resolution or writes canonical links.

### 19.6 Metrics and query routes

| Method/path | Permission | Request | Response | Idempotency |
|---|---|---|---|---|
| `GET /v1/metrics` | `metric:read` | `MetricFilters` + page | `CursorPage[MetricDefinition]` | no |
| `POST /v1/metrics/{metric_version_id}:run` | `metric:execute` | path + `MetricRunBody`; P20 builds `MetricRequest` | `MetricResult` | required |
| `POST /v1/query` | `query:execute` | `AnalyticalQueryRequest`; actor/tenant/purpose come only from `ReadContext` | `AnalyticalQueryResponse` | optional request replay key; query/result hashes always returned |

P20 injects principal/tenant/purpose and clamps requested limits to P02 policy.

### 19.7 Reports

| Method/path | Permission | Request/response | Notes |
|---|---|---|---|
| `POST /v1/reports` | `report:create` | `CreateReportRequest`; P20 builds `ReportRequest` -> `ReportRequestState` | required idempotency; P05 pending row is consumed by the Dagster sensor |
| `GET /v1/reports/{report_id}` | `report:read` | `ReportRequestState` | tenant scoped |
| `GET /v1/reports/{report_id}/artifacts/{artifact_kind}` | `report:read` | authorized stream | no raw object URL; ETag from artifact hash |

### 19.8 Cases and anomalies

| Method/path | Permission | Request/response |
|---|---|---|
| `GET /v1/cases` | `case:read` | `CaseFilters` + page -> `CursorPage[CaseSummary]` |
| `POST /v1/cases` | `case:create` | `CreateCaseRequest` -> `CaseDetail` |
| `GET /v1/cases/{case_id}` | `case:read` | path -> `CaseDetail` |
| `POST /v1/cases/{case_id}/notes` | `case:write` | `AddCaseNoteRequest` -> `CaseNote` |
| `GET /v1/anomalies` | `quality:review` | `QualityAnomalyFilters` + page -> `CursorPage[QualityAnomaly]` |
| `POST /v1/anomalies/{anomaly_id}:review` | `quality:review` | `ReviewAnomalyRequest` -> `ReviewDecision` |

### 19.9 Agent routes

| Method/path | Permission | Request/response | Execution |
|---|---|---|---|
| `POST /v1/agent/runs` | `agent:run` | `AgentRunRequest` -> `AgentRunAccepted | AgentRunResult` | bounded sync for small run or accepted async state |
| `GET /v1/agent/runs/{agent_run_id}` | `agent:read` | `AgentRunState` | tenant scoped |

The API does not expose a generic tool invocation route.

### 19.10 Internal callback routes

```text
POST /internal/v1/reports/{report_id}:running   ReportRunningCallback
POST /internal/v1/reports/{report_id}:complete  ReportCompleteCallback
POST /internal/v1/reports/{report_id}:fail      ReportFailCallback
POST /internal/v1/agent-runs/{agent_run_id}:complete  AgentCompleteCallback
```

These routes bind to the private listener or Unix/private network, require an internal secret plus run identity, accept idempotent signed payloads, and are absent from public OpenAPI.

### 19.11 Dependency composition

`create_app(settings: ApiSettings, services: ApiServices) -> FastAPI` is the only app factory. The exact frozen fields of `ApiServices` are defined in `INTERFACE_DTOS.md`; routes never instantiate services or receive engine/storage handles.

## 20. P21 — Dagster interface

### 20.1 Public module

```python
from cpdi_contracts.orchestration import SourceOrchestrationDescriptor
from cpdi_orchestration.public import ORCHESTRATION_CONTRACT_VERSION, build_definitions

build_definitions(resources: OrchestrationResources) -> dagster.Definitions
```

The Dagster type appears only at this outermost integration boundary.

### 20.2 Source descriptor

The exact P01 `SourceOrchestrationDescriptor` fields are frozen in `INTERFACE_DTOS.md`. P09–P12 export descriptor instances; P21 consumes them without importing a source implementation or adding source-specific branching.

### 20.3 Frozen asset keys

```text
catalog/source_scan
catalog/source_assets
raw/source_revisions
lake/bronze_tables
lake/silver_tables
quality/results
geography/resolutions
metrics/materializations
search/document_chunks
search/lance_index
reports/artifacts
release/evidence
```

Dynamic partitions may add source/asset/date keys but cannot rename the base asset keys within contract major 1.

### 20.4 Frozen jobs

```text
scan_source_job
refresh_asset_job
parse_revision_job
quality_revision_job
materialize_metrics_job
rebuild_search_job
render_report_job
full_release_validation_job
```

### 20.5 Frozen schedules and sensors

```text
daily_source_scan_schedule
priority_asset_refresh_schedule
nightly_quality_schedule
daily_search_refresh_schedule
weekly_maintenance_schedule

report_request_sensor
stale_asset_sensor
reconciliation_sensor
```

Schedules are off by default until their source/config is explicitly enabled. Sensors persist durable cursors in Dagster state. `report_request_sensor` reads through P05 `PendingReportRequestService`, derives a deterministic run key from `report_id` plus request hash, launches at most once, and advances its cursor only after Dagster accepts the run. It never opens or writes `app.sqlite`; report state changes use the signed callback client below.

```python
class ReportStateCallbackClient(Protocol):
    async def mark_running(self, payload: ReportRunningCallback, context: RunContext) -> None: ...
    async def complete(self, payload: ReportCompleteCallback, context: RunContext) -> None: ...
    async def fail(self, payload: ReportFailCallback, context: RunContext) -> None: ...
```

The client signs canonical payload bytes, includes timestamp/nonce/run identity, verifies bounded retry policy, and treats an idempotent replay response as success. It calls only the frozen P20 internal callback routes.

### 20.6 Concurrency pools

```text
http_host/<normalized-host>  configured per HostPolicy
cpu_parser                   bounded by VPS profile
catalog_writer               1
ducklake_writer              1
lance_writer                 1
report_renderer              1
openai_agent                 configured, default 2
```

Dagster run monitoring is enabled with `free_slots_after_run_end_seconds=300`. A cancelled or failed run cannot hold a concurrency slot indefinitely.

### 20.7 Run tags

Every run/step emits:

```text
cpdi/release_id
cpdi/package_id
cpdi/trace_id
cpdi/request_id
cpdi/source_system_id        when applicable
cpdi/asset_id                when applicable
cpdi/revision_id             when applicable
cpdi/report_id               when applicable
cpdi/idempotency_key_hash
```

Secrets and raw idempotency values are not tags.

### 20.8 Resource interface

`OrchestrationResources` contains only public package services/factories. Definitions load with local/fake resources and without network or production secret files.

## 21. P22 — Runtime operations interface

### 21.1 Compose project

Project name: `cpdi`.

Frozen service names:

```text
api
dagster-web
dagster-daemon
dagster-code
litestream
```

No separate database, cache, broker, vector server, or analytical server service is introduced in R1.

### 21.2 Container ports

```text
api             8000/tcp, bound only to compose network/loopback origin path
dagster-web     3000/tcp, exposed only through Tailscale/private Nginx
dagster-code    internal gRPC port, compose network only
dagster-daemon  no public listener
litestream      no public listener
```

Host public ports are only Nginx 80/443. SSH and detailed administration are tailnet-only.

### 21.3 Volumes and ownership

| Host path | Writable owner | Mounted into |
|---|---|---|
| `/srv/cpdi/state/catalog.sqlite` | Dagster/P04 write; API read | API, Dagster |
| `/srv/cpdi/state/app.sqlite` | API/P05 | API; Dagster read-only only if required |
| `/srv/cpdi/state/ducklake_catalog.sqlite` | Dagster/P06 writer | Dagster; API read-only path through P06 |
| `/srv/cpdi/state/dagster/` | Dagster services | Dagster services |
| `/srv/cpdi/work/spool/` | ingestion | Dagster code/run process |
| `/srv/cpdi/work/extracts/` | parsers | Dagster code/run process |
| `/srv/cpdi/work/parquet/` | P06 | Dagster code/run process |
| `/srv/cpdi/work/reports/` | P18 | API/Dagster as required |
| `/srv/cpdi/cache/duckdb/` | P06 | API/Dagster |
| `/srv/cpdi/cache/lance/` | P16 | API/Dagster |

Containers run non-root. Host directories are pre-created with explicit UID/GID and restrictive permissions.

### 21.4 systemd

Unit: `cpdi-compose.service`.

```text
After=network-online.target tailscaled.service docker.service
Requires=docker.service
Wants=network-online.target tailscaled.service
ExecStartPre=docker compose ... config --quiet
ExecStart=docker compose ... up --remove-orphans
ExecStop=docker compose ... down --timeout 30
Restart=on-failure
```

Startup does not automatically apply destructive migrations. Deployment runs migration checks before service replacement.

### 21.5 Nginx

- Direct mode: public TLS termination, rate/body limits, security headers, proxy to API.
- Cloudflare mode: Cloudflare edge TLS/WAF/CDN; Nginx verifies origin TLS/config and trusts only configured Cloudflare proxy ranges for forwarded client identity.
- Dagster/admin server blocks are private/tailnet only.
- Nginx never serves `/srv/cpdi/state`, caches, work files, or object credentials.

### 21.6 Cloudflare activation contract

Activating Cloudflare changes DNS/edge configuration and Nginx trust/origin certificate settings only. It does not change API routes, FastAPI code, Compose services, object layout, or frontend client schemas.

### 21.7 Litestream posture

Production requires `LITESTREAM_ENABLED=true` and a Compose Litestream sidecar that replicates every declared mutable SQLite/Dagster database to private off-host object storage. Release evidence asserts off-host recovery only when an isolated restore receipt covers every declared store, passes full SQLite integrity plus application sentinel checks, and records measured RPO/RTO; otherwise the recovery claim remains false.

## 22. P23 — Observability interface

### 22.1 Structured logger implementation

P23 implements the P01 `StructuredLogger` protocol. Required fields after binding:

```text
timestamp, level, service, component, package_id, operation, status,
trace_id, request_id or run_id, duration_ms where completed, safe_error_code
```

Logs are canonical structured records written to stdout/stderr for container collection. P23 does not become a dependency of domain packages; packages receive the P01 protocol through `ServiceDependencies`.

### 22.2 Health aggregation implementation

P23 implements the P01 `HealthService` protocol over injected P01 `HealthContributor` instances. Contributor ordering is deterministic, each check has a timeout, safe codes are stable, and readiness truth is derived from `critical_for_readiness` rather than package-specific branching.

A degraded optional agent provider does not make catalog/query readiness false when the agent feature is disabled.

### 22.3 Release evidence

```python
class ReleaseEvidenceBuilder(Protocol):
    def build(self, release_id: str, inputs: ReleaseEvidenceInputs) -> ReleaseEvidenceManifest: ...
```

Manifest includes:

```text
release/build/commit identifiers
spec and contract hashes
package verification artifacts P00–P25
migration hashes and applied state
OpenAPI and Dagster graph hashes
container image digests
Compose/Nginx/systemd validation
acceptance result summary
active EDGE_MODE
LITESTREAM_ENABLED=true
off-host recovery claim plus isolated restore evidence reference, or an explicit false claim when evidence is absent
object prefixes and state paths
known limitations and rollback target
```

## 23. P24 — Vercel frontend boundary

### 23.1 Generated client contract

The frontend consumes only `apps/web-contract/openapi-v1.json` and generated/hand-written client types under P24 ownership.

```python
class PublicApiClient(Protocol):
    catalog_search(...)
    catalog_get_asset(...)
    document_search(...)
    geography_list(...)
    geography_profile(...)
    entity_search(...)
    entity_get(...)
    metric_list(...)
    metric_run(...)
    query_execute(...)
    report_create(...)
    report_get(...)
    case_list(...)
    case_create(...)
    case_add_note(...)
    anomaly_list(...)
    anomaly_review(...)
    agent_run(...)
    agent_get(...)
```

### 23.2 Frontend environment

```text
NEXT_PUBLIC_CPDI_API_BASE_URL
NEXT_PUBLIC_CPDI_RELEASE_ID
```

No object-store endpoint, admin URL, internal callback secret, OpenAI key, or backend credential is exposed to the browser.

### 23.3 Origin/CORS matrix

P24 owns fixtures for:

```text
production Vercel origin -> production API allowed
approved preview origin -> preview/non-production API allowed
unapproved origin -> rejected
credentials behavior -> explicit and minimal
preflight methods/headers -> exact route needs only
```

## 24. P25 — Integration and release interface

### 24.1 Package verification evidence

Every package emits `artifacts/verification/packages/<package-id>.json`:

```json
{
  "schema_version": "1.0",
  "package_id": "P00",
  "task_id": "P00-T01",
  "commit": "<git-sha>",
  "contract_hashes": {},
  "fixture_hashes": {},
  "migration_hashes": {},
  "commands": [],
  "results": [],
  "network_used": false,
  "state_paths_written": [],
  "known_limitations": [],
  "completed_at": "<rfc3339>"
}
```

P25 rejects evidence when the commit does not match the merged package content, when verification used undeclared live network/state, or when a dependency contract hash differs.

### 24.2 Integration-owned files and verification-only boundaries

P25 may update only its owned integration outputs:

```text
uv.lock
tests/e2e/**
releases/**
release-time generated registry/checksum bundle
```

P20 exclusively owns `apps/api/src/cpdi_api/app.py` and router composition. P21 exclusively owns `apps/dagster/src/cpdi_orchestration/definitions.py`. P25 compares both producer outputs with `API_ROUTE_REGISTRY.json`, `ORCHESTRATION_REGISTRY.json`, contract hashes, and generated snapshots; any defect becomes a bounded task returned to P20 or P21. P25 never patches those producer-owned paths.

### 24.3 Required vertical slice interface assertions

Each vertical slice verifies, in order:

```text
source plan contract
HTTP policy and raw preservation
manifest/catalog atomicity
parser/table contract
DuckLake commit and lineage
quality/promotion decision
approved query/search behavior
API/OpenAPI behavior
evidence-bound report or agent response
release evidence hashes
```

## 25. Interface dependency and producer-owned test-adapter matrix

| Interface ID | Producer | Direct consumers | Required fake owned by |
|---|---|---|---|
| `configuration` | P02 | P03–P23 as declared | P02 |
| `object_store` | P03 | P06, P07, P08, P16, P18, P21 | P03 |
| `catalog_state` | P04 | P07, P13, P14, P16, P20, P21 | P04 |
| `application_state` | P05 | P18, P19, P20, P21 | P05 |
| `lakehouse` | P06 | P08, P11, P13–P17, P21 | P06 |
| `ingestion_runtime` | P07 | P09–P12, P21 | P07 |
| `parser_runtime` | P08 | P09–P12, P21 | P08 |
| `socrata_source` | P09 | P21 | P09 |
| `nada_source` | P10 | P21 | P10 |
| `arcgis_source` | P11 | P21 | P11 |
| `web_source` | P12 | P21 | P12 |
| `quality` | P13 | P14, P15, P20, P21 | P13 |
| `geography` | P14 | P15, P20, P21 | P14 |
| `metrics` | P15 | P19, P20, P21 | P15 |
| `search` | P16 | P19, P20, P21 | P16 |
| `query` | P17 | P18, P19, P20 | P17 |
| `reports` | P18 | P19, P20, P21 | P18 |
| `agent` | P19 | P20 | P19 |
| `api_openapi` | P20 | P24, P25 | P20 |
| `internal_callback_api` | P20 | P21 | P20 |
| `orchestration` | P21 | P22, P23, P25 | P21 |
| `runtime_ops` | P22 | P23, P25 | P22 |
| `observability` | P23 | P20–P22, P25 | P23 |
| `web_client` | P24 | frontend/P25 | P24 |
| `release_integration` | P25 | release | P25 |

A fake implements the same protocol and contract fixture suite. A consumer may not create its own ad hoc fake that weakens validation or omits error/idempotency behavior.

## 26. Contract change protocol

A signature, route, model field, enum value, object prefix, table contract, Dagster name, Compose service name, state path, tool name, or authorization action cannot change inside a feature task.

The requesting agent creates `agent_tasks/contract_changes/<package-id>/<change-id>.md` with:

```text
current interface ID/version/hash
exact old and proposed signature/schema
reason and failing use case
additive vs breaking classification
producer and every consumer
security/privacy/state/network effect
migration/backfill effect
fixture/OpenAPI/Dagster/client effect
rollout and rollback plan
```

Approval/merge order:

```text
P01 payload contract when applicable
-> producing package interface and fake
-> direct consumers
-> P20/P21 composition when applicable
-> P24 client when HTTP changes
-> P25 integration and evidence
```

No temporary duplicate route, copied DTO, alternate tool name, shadow object prefix, or temporary adapter is allowed to bypass this process.

## 27. Independent completion rule

A package is independently complete only when all are true:

1. owned-path diff passes;
2. declared dependencies are merged at the pinned contract hashes;
3. public import surface matches this file;
4. producer contract tests pass against the real implementation;
5. consumer tests pass against the producer-owned fake;
6. no hidden network/state/engine/framework import exists;
7. idempotency/error/concurrency/redaction tests pass;
8. verification JSON is emitted;
9. handoff lists exact downstream packages unblocked; and
10. no open contract defect affects the package's public surface.
