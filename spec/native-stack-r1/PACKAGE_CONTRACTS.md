# PACKAGE_CONTRACTS.md

## Independently Verifiable Package and Interface Contracts

| Field | Decision |
|---|---|
| Purpose | Let parallel implementation agents build isolated parts without modifying each other's internals |
| Package model | `uv` workspace with one distributable Python package per bounded responsibility |
| Shared schema owner | `P01 cpdi-contracts` |
| Shared-file owner | `P00 repository-foundation`, merged by `P25 release-integration` |
| Contract serialization | Pydantic v2 JSON Schema for API/domain payloads; PyArrow schemas for record batches |
| Compatibility | Additive changes within a major contract version; breaking changes require a new major version and integration task |
| Verification | Every package has a deterministic, offline default verification command |

Normative companions:

- `PUBLIC_INTERFACES.md` freezes callable signatures, method semantics, HTTP routes, Dagster names, process contracts, and producer-owned fakes.
- `INTERFACE_DTOS.md` freezes the exact P01 model fields referenced by those interfaces.

A package card's short public-surface list is an index, not permission to invent a different signature.

## 1. Non-negotiable collaboration rules

### 1.1 Exclusive path ownership

An implementation agent may edit only the paths listed in its package card. It may read the full repository. It may not “fix” another package while implementing its own task.

Shared paths have one owner:

| Path | Owner |
|---|---|
| `/pyproject.toml` | P00 |
| `/uv.lock` | P25 after package merge |
| `/AGENTS.md` | P00 |
| `/apps/api/src/cpdi_api/app.py` | P20 |
| `/apps/dagster/src/cpdi_orchestration/definitions.py` | P21 |
| `/ops/**` | P22 |
| `/tests/e2e/**` | P25 |
| `/packages/cpdi-contracts/**` | P01 |

A feature agent that needs a shared-file change writes a proposal under:

```text
agent_tasks/contract_changes/<package_id>/<change_id>.md
```

It does not edit the shared file.

### 1.2 Contract-first dependency

No package may import an implementation package merely to reuse a private class. Cross-package calls use interfaces defined in P01 or a documented public module exported by the dependency.

Allowed import shape:

```python
from cpdi_contracts.source import DiscoveredResource
from cpdi_object_store import ObjectStore
```

Forbidden import shape:

```python
from cpdi_object_store._pyarrow_backend import _S3UploadSession
from cpdi_api.routes.internal import _unsafe_callback
```

### 1.3 No circular dependencies

The dependency graph is a directed acyclic graph. `scripts/check_boundaries.py` reads every `package.toml` and fails on:

- undeclared workspace imports;
- cycles;
- imports from another package's private module;
- forbidden framework imports;
- edits outside the package's owned paths in package verification mode.

### 1.4 Stable public surface

Each package exposes its supported API from its top-level `__init__.py` or an explicit `public.py`. Tests and downstream packages import only that surface.

Private modules begin with `_` and may change without notice.

### 1.5 No hidden state

A package may create state only in its declared store/path. It may not write a new SQLite database, local cache, object prefix, or environment file without a contract change.

### 1.6 No hidden network calls

Only P03, P07, P19, P20, and P21 may initiate network calls, and only for their declared purposes:

- P03: Hetzner Object Storage;
- P07: approved public-source HTTP requests;
- P19: OpenAI model calls through the Agents SDK;
- P20: internal orchestration call and object streaming through declared services;
- P21: Dagster internal process communication and approved callbacks.

Source packages P09–P12 return fetch plans; they do not call the network directly.

### 1.7 Deterministic package evidence

Every package verification writes:

```text
artifacts/verification/packages/<package_id>.json
```

Required fields:

```json
{
  "package_id": "P03",
  "contract_version": "1.0",
  "git_commit": "...",
  "commands": [{"command": "...", "exit_code": 0}],
  "tests": {"passed": 0, "failed": 0, "skipped": 0},
  "schema_hashes": {},
  "fixture_hashes": {},
  "generated_at": "...",
  "status": "pass"
}
```

## 2. Repository package shape

Every Python package uses:

```text
packages/cpdi-<name>/
├── package.toml
├── pyproject.toml
├── README.md
├── src/cpdi_<name>/
│   ├── __init__.py
│   └── ...
└── tests/
    ├── unit/
    ├── contract/
    └── integration/
```

`package.toml` contract:

```toml
id = "P03"
name = "cpdi-object-store"
contract_version = "1.0"
owner_paths = ["packages/cpdi-object-store/**"]
depends_on = ["P01", "P02"]
public_modules = ["cpdi_object_store"]
forbidden_imports = ["fastapi", "dagster", "agents"]
verify = "uv run pytest packages/cpdi-object-store -m 'not live' -q"
```

## 3. Package dependency map

| ID | Package | Depends on | Can start when |
|---|---|---|---|
| P00 | Repository foundation | — | immediately |
| P01 | Shared contracts | P00 | workspace exists |
| P02 | Configuration and secrets | P00, P01 | base settings contract accepted |
| P03 | Object storage | P01, P02 | object contracts accepted |
| P04 | Catalog state | P01, P02 | catalog table contracts accepted |
| P05 | Application state | P01, P02 | application table contracts accepted |
| P06 | DuckDB/DuckLake runtime | P01, P02, P03 | object-store and lake contracts accepted |
| P07 | Ingestion runtime | P01, P02, P03, P04 | HTTP and revision contracts accepted |
| P08 | Parser runtime | P01, P03, P06 | Arrow/table contracts accepted |
| P09 | Socrata source package | P01, P07, P08 | connector protocol frozen |
| P10 | DANE ANDA/NADA source package | P01, P07, P08 | connector protocol frozen |
| P11 | ArcGIS/OGC source package | P01, P06, P07, P08 | connector and geometry contracts frozen |
| P12 | DANE web/federated source package | P01, P07, P08 | connector protocol frozen |
| P13 | Assertions and quality | P01, P04, P06 | quality contracts accepted |
| P14 | Geography | P01, P04, P06, P13 | geography table contracts accepted |
| P15 | Metrics and curated models | P01, P06, P13, P14 | gold contracts accepted |
| P16 | Lance document search | P01, P03, P04, P06 | document-chunk contract accepted |
| P17 | SQL safety and query service | P01, P06 | approved-view contract accepted |
| P18 | Deterministic reporting | P01, P03, P05, P17 | report input contract accepted |
| P19 | Agent runtime | P01, P02, P04, P05, P15, P16, P17, P18 | tool and audit-state contracts accepted |
| P20 | FastAPI application | P01, P02, P04, P05, P13, P14, P15, P16, P17, P18, P19 | service contracts accepted |
| P21 | Dagster orchestration | P01, P02, P03, P04, P05, P06–P16, P18, P20 | package descriptors, read-only pending-report service, and signed callback route contract available |
| P22 | Runtime operations | P00, P02, P20, P21 | service ports/health contracts accepted |
| P23 | Observability and release evidence | P01, P20, P21, P22 | log/health contracts accepted |
| P24 | Vercel web integration | P01, P20 | OpenAPI snapshot available |
| P25 | End-to-end integration | all | package verification evidence available |

### 3.1 Dependency graph

```mermaid
graph TD
    P00 --> P01
    P00 --> P02
    P01 --> P02
    P01 --> P03
    P02 --> P03
    P01 --> P04
    P02 --> P04
    P01 --> P05
    P02 --> P05
    P01 --> P06
    P02 --> P06
    P03 --> P06
    P01 --> P07
    P02 --> P07
    P03 --> P07
    P04 --> P07
    P01 --> P08
    P03 --> P08
    P06 --> P08
    P01 --> P09
    P07 --> P09
    P08 --> P09
    P01 --> P10
    P07 --> P10
    P08 --> P10
    P01 --> P11
    P06 --> P11
    P07 --> P11
    P08 --> P11
    P01 --> P12
    P07 --> P12
    P08 --> P12
    P01 --> P13
    P04 --> P13
    P06 --> P13
    P01 --> P14
    P04 --> P14
    P06 --> P14
    P13 --> P14
    P01 --> P15
    P06 --> P15
    P13 --> P15
    P14 --> P15
    P01 --> P16
    P03 --> P16
    P04 --> P16
    P06 --> P16
    P01 --> P17
    P06 --> P17
    P01 --> P18
    P03 --> P18
    P05 --> P18
    P17 --> P18
    P01 --> P19
    P02 --> P19
    P04 --> P19
    P05 --> P19
    P15 --> P19
    P16 --> P19
    P17 --> P19
    P18 --> P19
    P01 --> P20
    P02 --> P20
    P04 --> P20
    P05 --> P20
    P13 --> P20
    P14 --> P20
    P15 --> P20
    P16 --> P20
    P17 --> P20
    P18 --> P20
    P19 --> P20
    P01 --> P21
    P02 --> P21
    P03 --> P21
    P04 --> P21
    P05 --> P21
    P06 --> P21
    P07 --> P21
    P08 --> P21
    P09 --> P21
    P10 --> P21
    P11 --> P21
    P12 --> P21
    P13 --> P21
    P14 --> P21
    P15 --> P21
    P16 --> P21
    P18 --> P21
    P20 --> P21
    P00 --> P22
    P02 --> P22
    P20 --> P22
    P21 --> P22
    P01 --> P23
    P20 --> P23
    P21 --> P23
    P22 --> P23
    P01 --> P24
    P20 --> P24
    P00 --> P25
    P01 --> P25
    P02 --> P25
    P03 --> P25
    P04 --> P25
    P05 --> P25
    P06 --> P25
    P07 --> P25
    P08 --> P25
    P09 --> P25
    P10 --> P25
    P11 --> P25
    P12 --> P25
    P13 --> P25
    P14 --> P25
    P15 --> P25
    P16 --> P25
    P17 --> P25
    P18 --> P25
    P19 --> P25
    P20 --> P25
    P21 --> P25
    P22 --> P25
    P23 --> P25
    P24 --> P25
```

## 4. Shared domain contract rules

### 4.1 Version field

Every persisted JSON contract contains:

```json
{"contract_version": "1.0"}
```

The reader behavior is:

- same major, newer minor: ignore unknown optional fields;
- different major: reject with `CONTRACT_VERSION_UNSUPPORTED`;
- missing version: reject unless the reader is an explicit migration tool.

### 4.2 IDs

All cross-package IDs serialize as non-empty strings. The contracts package provides distinct typed aliases so source, asset, revision, run, report, and evidence IDs cannot be casually interchanged.

```python
type JsonScalar = str | int | float | bool | None
type JsonValue = JsonScalar | list[JsonValue] | dict[str, JsonValue]
type JsonObject = dict[str, JsonValue]

SourceSystemId = Annotated[NewType("SourceSystemId", str), Field(min_length=1)]
AssetId = Annotated[NewType("AssetId", str), Field(min_length=1)]
RevisionId = Annotated[NewType("RevisionId", str), Field(min_length=1)]
ScanRunId = Annotated[NewType("ScanRunId", str), Field(min_length=1)]
PipelineRunId = Annotated[NewType("PipelineRunId", str), Field(min_length=1)]
ObjectId = Annotated[NewType("ObjectId", str), Field(min_length=1)]
TableContractId = Annotated[NewType("TableContractId", str), Field(min_length=1)]
QualityResultId = Annotated[NewType("QualityResultId", str), Field(min_length=1)]
MetricVersionId = Annotated[NewType("MetricVersionId", str), Field(min_length=1)]
QueryExecutionId = Annotated[NewType("QueryExecutionId", str), Field(min_length=1)]
ReportId = Annotated[NewType("ReportId", str), Field(min_length=1)]
EvidenceId = Annotated[NewType("EvidenceId", str), Field(min_length=1)]
AgentRunId = Annotated[NewType("AgentRunId", str), Field(min_length=1)]
TraceId = Annotated[NewType("TraceId", str), Field(min_length=1)]
```

ID generation policy:

- external IDs remain literal source strings;
- platform IDs are UUID strings;
- deterministic asset candidates may use a namespace plus canonical external identity hash;
- content revisions use SHA-256 as a separate field, never as the only business ID.

### 4.3 Time

All timestamps cross package boundaries as RFC 3339 UTC strings. Source-local times retain their source timezone/precision metadata where known.

### 4.4 Hashes

```python
class HashRef(BaseModel):
    algorithm: Literal["sha256"] = "sha256"
    hex_digest: Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
```

Canonical JSON hashes use UTF-8, sorted object keys, compact separators, and no NaN/Infinity values.

### 4.5 Error envelope

```python
class ErrorDetail(BaseModel):
    code: str
    safe_message: str
    retryable: bool = False
    field: str | None = None
    details: dict[str, JsonValue] = Field(default_factory=dict)

class ErrorEnvelope(BaseModel):
    contract_version: Literal["1.0"] = "1.0"
    trace_id: TraceId
    error: ErrorDetail
```

Error codes are stable machine values. Messages may improve without a contract version change. Stack traces, SQL, local paths, response bodies, and secrets never cross the public error boundary.

### 4.6 Evidence reference

```python
class EvidenceRef(BaseModel):
    evidence_id: EvidenceId
    evidence_type: Literal[
        "source_revision",
        "source_manifest",
        "query_execution",
        "metric_observation",
        "document_chunk",
        "review_decision",
        "report_artifact",
    ]
    object_id: str
    source_revision_id: RevisionId | None = None
    label: str
    access_class: str
    as_of: datetime | None = None
    uri: str | None = None
```

A URI is optional and never contains credentials. Authorization is rechecked when a user follows an evidence link.

### 4.7 Invocation, pagination, and mutation context

```python
class ReadContext(BaseModel):
    trace_id: TraceId
    principal_id: str | None = None
    tenant_id: str | None = None
    roles: list[str] = Field(default_factory=list)
    purpose_code: str | None = None
    as_of: datetime | None = None

class MutationContext(BaseModel):
    trace_id: TraceId
    principal_id: str
    tenant_id: str | None = None
    purpose_code: str
    idempotency_key: str = Field(min_length=8, max_length=200)
    expected_version: int | None = Field(default=None, ge=0)
    reason: str | None = Field(default=None, max_length=1000)

class RunContext(BaseModel):
    trace_id: TraceId
    pipeline_run_id: PipelineRunId
    package_id: str
    idempotency_key: str = Field(min_length=8, max_length=200)
    requested_by: str
    dry_run: bool = False

class CursorPageRequest(BaseModel):
    limit: int = Field(default=50, ge=1, le=100)
    cursor: str | None = None

class CursorPage[T](BaseModel):
    items: list[T]
    next_cursor: str | None = None
```

Invocation invariants:

- tenant-scoped reads require both `principal_id` and `tenant_id`;
- every mutation has an idempotency key and an authenticated actor;
- `expected_version` is required for mutable records where lost updates are possible;
- cursors are opaque, signed or integrity-protected, and never expose raw SQL offsets;
- domain packages receive these contexts from FastAPI or Dagster and do not import either framework.

## 5. Source and ingestion contracts

### 5.1 Source descriptor

```python
class SourceDescriptor(BaseModel):
    contract_version: Literal["1.0"] = "1.0"
    source_system_id: SourceSystemId
    code: str
    display_name: str
    source_kind: str
    base_urls: list[AnyHttpUrl]
    authoritative_scope: str
    default_access_class: str
    connector_version: str
    supported_resource_kinds: list[str]
```

### 5.2 Host policy

```python
class HostPolicy(BaseModel):
    host_policy_id: str
    allowed_schemes: set[Literal["https", "http"]]
    allowed_hosts: set[str]
    allowed_redirect_hosts: set[str]
    allowed_methods: set[Literal["GET", "HEAD", "POST"]] = Field(
        default_factory=lambda: {"GET", "HEAD"}
    )
    retryable_methods: set[Literal["GET", "HEAD", "POST"]] = Field(
        default_factory=lambda: {"GET", "HEAD"}
    )
    max_concurrency: int = Field(ge=1, le=32)
    requests_per_second: float = Field(gt=0)
    burst: int = Field(ge=1)
    connect_timeout_seconds: float
    read_timeout_seconds: float
    max_response_bytes: int
    retryable_status_codes: set[int]
    max_attempts: int
    user_agent: str
```

`http` is permitted only for an explicitly approved source. The default policy requires HTTPS.

### 5.3 Discovery request and result

```python
class DiscoveryCursor(BaseModel):
    token: str
    state: dict[str, JsonValue] = Field(default_factory=dict)

class DiscoveryRequest(BaseModel):
    source_system_id: SourceSystemId
    seed: str
    cursor: DiscoveryCursor | None = None
    scan_run_id: ScanRunId
    max_items: int = Field(ge=1, le=10_000)

class DiscoveredResource(BaseModel):
    source_system_id: SourceSystemId
    external_id: str | None
    canonical_url: AnyHttpUrl
    resource_kind: str
    title: str | None
    parent_external_id: str | None
    relation_type: str | None
    source_metadata: dict[str, JsonValue]
    access_hint: str | None
    fingerprint: HashRef

class DiscoveryBatch(BaseModel):
    items: list[DiscoveredResource]
    next_cursor: DiscoveryCursor | None
    terminal: bool
    observations: dict[str, JsonValue]
```

Invariants:

- a batch cannot be `terminal=false` with no `next_cursor`;
- the fingerprint is deterministic for the same source representation;
- source metadata remains literal and is not silently normalized.

### 5.4 Asset and prior-revision context

```python
class SourceAsset(BaseModel):
    asset_id: AssetId
    source_system_id: SourceSystemId
    external_id: str | None
    canonical_url: AnyHttpUrl
    resource_kind: str
    title: str | None
    access_class: str
    materialization_tier: int = Field(ge=0, le=3)
    source_metadata: dict[str, JsonValue]
    current_revision_id: RevisionId | None = None

class SourceRevisionSummary(BaseModel):
    revision_id: RevisionId
    asset_id: AssetId
    body_hash: HashRef
    retrieved_at: datetime
    source_updated_at: datetime | None
    status: str
    schema_hash: HashRef | None = None
    source_row_count: int | None = None
    parsed_row_count: int | None = None
    checkpoint: JsonValue | None = None
```

These models are read-only context. A source package does not mutate catalog state.

### 5.5 Fetch request

```python
class FetchRequest(BaseModel):
    source_system_id: SourceSystemId
    asset_id: AssetId
    url: AnyHttpUrl
    method: Literal["GET", "HEAD", "POST"] = "GET"
    query: list[tuple[str, str]] = Field(default_factory=list)
    headers: dict[str, str] = Field(default_factory=dict)
    host_policy_id: str
    expected_content_types: list[str] = Field(default_factory=list)
    max_response_bytes: int | None = None
    idempotency_key: str
    json_body: JsonObject | None = None
    json_body_sha256: HashRef | None = None
    json_body_size_bytes: int | None = Field(default=None, ge=1, le=65_536)
```

Connectors may request safe headers such as `Accept` and conditional validators. Authentication headers are injected by P07 from secret references, never returned by source packages.

For `POST`, P01 carries a typed JSON object plus its canonical UTF-8 SHA-256 and byte size. P07 verifies the canonical serialization and size before transmission. `POST` is valid only when the resolved `HostPolicy.allowed_methods` explicitly contains `POST`; its body is never encoded into the URL. The default policy remains GET/HEAD only, so existing requests are unchanged. `retryable_methods` defaults to GET/HEAD, and a source must explicitly opt into POST retry replay.

### 5.6 Snapshot plan and source interpretation

```python
class CheckpointCandidate(BaseModel):
    kind: str
    value: JsonValue
    overlap_value: JsonValue | None = None

class PlannedFetch(BaseModel):
    part_id: str
    role: Literal["metadata", "data", "document", "dictionary", "methodology", "geometry", "other"]
    request: FetchRequest
    parser_hint: str | None = None
    expected_record_count: int | None = None
    required: bool = True

class SnapshotPlan(BaseModel):
    asset_id: AssetId
    mode: Literal["metadata_only", "full_snapshot", "incremental", "on_demand"]
    parts: list[PlannedFetch]
    checkpoint_candidate: CheckpointCandidate | None = None
    replacement_suspected: bool = False
    access_class: str
    warnings: list[str] = Field(default_factory=list)

class AssetAssertionCandidate(BaseModel):
    field_path: str
    value: JsonValue
    assertion_type: Literal["SOURCE", "DERIVED", "PROPOSED"]
    confidence: float | None = Field(default=None, ge=0, le=1)
    evidence: list[EvidenceRef] = Field(default_factory=list)

class DistributionCandidate(BaseModel):
    distribution_id: str
    url: AnyHttpUrl
    role: str
    media_type: str | None
    format: str | None
    access_class: str
    object_ref: ObjectRef | None = None

class AssetRelationCandidate(BaseModel):
    relation_type: str
    target_external_id: str | None = None
    target_url: AnyHttpUrl | None = None
    evidence: list[EvidenceRef] = Field(default_factory=list)

class DocumentCandidate(BaseModel):
    document_id: str
    title: str
    role: str
    media_type: str | None
    language: str | None
    object_ref: ObjectRef

class SourceInterpretation(BaseModel):
    asset_id: AssetId
    revision_id: RevisionId
    assertions: list[AssetAssertionCandidate] = Field(default_factory=list)
    distributions: list[DistributionCandidate] = Field(default_factory=list)
    relations: list[AssetRelationCandidate] = Field(default_factory=list)
    documents: list[DocumentCandidate] = Field(default_factory=list)
    parser_contract_ids: list[TableContractId] = Field(default_factory=list)
    warning_codes: list[str] = Field(default_factory=list)
```

A target reference is valid when either `target_external_id` or `target_url` is present. A `DistributionCandidate.object_ref` is present only after that distribution has been preserved as immutable raw evidence.

### 5.7 Object-storage key, metadata, stat, and reference

```python
class ObjectKey(RootModel[str]):
    root: Annotated[
        str,
        Field(min_length=1, max_length=1024, pattern=r"^(?!/)(?!.*(?:^|/)\.\.(?:/|$))(?!.*\\).+$"),
    ]

class ObjectMetadata(BaseModel):
    content_type: str | None = None
    cache_control: str | None = None
    content_disposition: str | None = None
    custom: dict[str, str] = Field(default_factory=dict)

class ObjectStat(BaseModel):
    bucket: str
    key: ObjectKey
    size_bytes: int = Field(ge=0)
    etag: str | None = None
    last_modified: datetime | None = None
    metadata: ObjectMetadata = Field(default_factory=ObjectMetadata)
    sha256: HashRef | None = None

class ObjectRef(BaseModel):
    bucket: str
    key: ObjectKey
    sha256: HashRef
    size_bytes: int = Field(ge=0)
    content_type: str | None = None
    etag: str | None = None
```

`ObjectKey` is a normalized POSIX-style relative key: no leading slash, backslash, empty segment, or parent traversal. The key contract is shared by local and Hetzner adapters; callers never concatenate endpoint URLs or credentials.

### 5.8 HTTP observation

```python
class RedirectHop(BaseModel):
    status_code: int
    url: AnyHttpUrl
    location: str | None

class HttpObservation(BaseModel):
    request_url: AnyHttpUrl
    final_url: AnyHttpUrl
    status_code: int
    retrieved_at: datetime
    duration_ms: int
    selected_headers: dict[str, str]
    redirect_chain: list[RedirectHop]
    content_signature: str | None
```

Selected headers use a fixed allowlist. `Set-Cookie`, authorization, and secret-bearing headers are excluded.

### 5.9 Raw artifact manifest

```python
class RawArtifactManifest(BaseModel):
    contract_version: Literal["1.0"] = "1.0"
    source_system_id: SourceSystemId
    asset_id: AssetId
    revision_id: RevisionId
    external_id: str | None
    canonical_url: AnyHttpUrl
    access_class: str
    retrieved_at: datetime
    source_updated_at: datetime | None
    http: HttpObservation
    body: ObjectRef
    source_metadata: ObjectRef | None
    software: dict[str, str]
    scan_run_id: ScanRunId | None
    pipeline_run_id: PipelineRunId
```

Commit invariant:

```text
body readable and hash-verified
AND manifest readable
AND catalog revision transaction committed
BEFORE connector checkpoint advances
```

### 5.10 Connector protocols

```python
class Discoverer(Protocol):
    descriptor: SourceDescriptor

    async def discover(
        self,
        request: DiscoveryRequest,
    ) -> AsyncIterator[DiscoveryBatch]: ...

class SnapshotPlanner(Protocol):
    def plan_snapshot(
        self,
        asset: SourceAsset,
        previous: SourceRevisionSummary | None,
    ) -> SnapshotPlan: ...

class SourceInterpreter(Protocol):
    def interpret(
        self,
        manifest: RawArtifactManifest,
    ) -> SourceInterpretation: ...
```

Source packages receive a deterministic fixture clock and never call `datetime.now()` directly in contract tests.

## 6. Parsing and table contracts

### 6.1 Local artifact and table contract

```python
class LocalArtifact(BaseModel):
    object_ref: ObjectRef
    local_path: Path
    filename: str
    media_type: str | None
    size_bytes: int = Field(ge=0)
    sha256: HashRef

class ColumnContract(BaseModel):
    name: str
    logical_type: str
    nullable: bool
    description: str
    source_field: str | None = None
    privacy_class: str = "PUBLIC"
    accepted_values: list[JsonValue] | None = None

class TableContract(BaseModel):
    contract_id: TableContractId
    contract_version: str
    zone: Literal["bronze", "silver", "quality", "gold", "report"]
    table_name: str
    owner_package_id: str
    columns: list[ColumnContract]
    key_columns: list[str]
    partition_columns: list[str]
    write_mode: Literal["append", "replace_snapshot", "replace_partition", "merge"]
    source_dependencies: list[str]
    quality_rule_ids: list[str]
```

`LocalArtifact.local_path` is an internal runtime path and never crosses the API, agent, manifest, report, or persistent contract boundary. The PyArrow schema exported for a table must hash to the schema hash recorded in its contract fixture.

### 6.2 Inspection and parse plan

```python
class ArchiveMemberInspection(BaseModel):
    member_path: str
    compressed_size: int | None
    uncompressed_size: int | None
    media_type: str | None
    safe: bool
    rejection_code: str | None = None

class ParseInspection(BaseModel):
    parser_id: str
    confidence: float = Field(ge=0, le=1)
    detected_media_type: str | None
    detected_encoding: str | None
    sheet_names: list[str] = Field(default_factory=list)
    archive_members: list[ArchiveMemberInspection] = Field(default_factory=list)
    warning_codes: list[str] = Field(default_factory=list)

class ParserPlan(BaseModel):
    table_contract: TableContract
    selected_members: list[str] = Field(default_factory=list)
    selected_sheets: list[str] = Field(default_factory=list)
    encoding: str | None = None
    format_options: dict[str, JsonValue] = Field(default_factory=dict)
    batch_rows: int = Field(default=50_000, ge=1_000, le=1_000_000)
    max_rows: int | None = Field(default=None, ge=1)
    strict: bool = True
```

The plan is deterministic and serializable. It contains no live file handle, DB connection, secret, or network client.

### 6.3 Parsed batch runtime object

```python
@dataclass(frozen=True)
class ParsedBatch:
    contract: TableContract
    batch: pyarrow.RecordBatch
    lineage: BatchLineage

class BatchLineage(BaseModel):
    source_asset_id: AssetId
    source_revision_id: RevisionId
    source_file_key: str
    source_row_start: int | None
    source_row_end: int | None
    parser_id: str
    parser_version: str
    pipeline_run_id: PipelineRunId
```

### 6.4 Parse summary

```python
class ParseSummary(BaseModel):
    parser_id: str
    parser_version: str
    source_revision_id: RevisionId
    input_hash: HashRef
    table_contract_id: TableContractId
    table_contract_version: str
    rows_seen: int
    rows_emitted: int
    rows_quarantined: int
    schema_hash: HashRef
    warning_codes: list[str]
    quarantine_objects: list[ObjectRef]
```

### 6.5 Parser protocol

```python
class Parser(Protocol):
    parser_id: str
    supported_media_types: frozenset[str]
    supported_extensions: frozenset[str]

    def inspect(self, artifact: LocalArtifact) -> ParseInspection: ...

    def parse(
        self,
        artifact: LocalArtifact,
        plan: ParserPlan,
    ) -> Iterator[ParsedBatch]: ...
```

A parser must not mutate catalog state or write DuckLake directly.

## 7. Lakehouse contracts

### 7.1 Session protocols

`LakeReader` and `LakeWriter` are P06 protocols. Their single normative callable definitions are in `PUBLIC_INTERFACES.md` section 8. Only P06 implements them; the request/result DTOs below remain P01 contracts.

### 7.2 Commit request/result

```python
class LakeCommitRequest(BaseModel):
    idempotency_key: str
    table_contract_id: TableContractId
    table_contract_version: str
    target_table: str
    write_mode: Literal["append", "replace_snapshot", "replace_partition", "merge"]
    source_revision_ids: list[RevisionId]
    partition_values: dict[str, JsonValue]
    expected_schema_hash: HashRef
    pipeline_run_id: PipelineRunId

class LakeCommitResult(BaseModel):
    commit_id: str
    target_table: str
    snapshot_id: str | None
    rows_written: int
    files_written: int
    schema_hash: HashRef
    source_revision_ids: list[RevisionId]
    committed_at: datetime
```

Invariants:

- an idempotency key maps to at most one successful logical commit;
- schema mismatch fails before promotion;
- one writer lock covers metadata and data commit;
- failed commits do not update the current-materialization pointer.

### 7.3 Read-only analytical view registry

```python
class ApprovedView(BaseModel):
    view_name: str
    owner_package_id: str
    contract_version: str
    allowed_roles: list[str]
    columns: list[ColumnContract]
    max_default_rows: int
    evidence_columns: list[str]
```

P17 consumes this registry. An API/agent query cannot reference a DuckLake table absent from it.

## 8. Quality, geography, and metrics contracts

### 8.1 Quality rule/result

```python
class QualityRuleSpec(BaseModel):
    rule_id: str
    version: int
    owner_package_id: str
    target_contract_id: TableContractId
    mode: Literal["observe", "warn", "block"]
    severity: Literal["info", "low", "medium", "high", "critical"]
    description: str
    parameters: dict[str, JsonValue]

class QualityResult(BaseModel):
    quality_result_id: QualityResultId
    rule_id: str
    rule_version: int
    target_id: str
    source_revision_ids: list[RevisionId]
    status: Literal["pass", "fail", "error", "skipped"]
    severity: str
    affected_rows: int | None
    observed: JsonValue | None
    expected: JsonValue | None
    sample_evidence: list[EvidenceRef]
    pipeline_run_id: PipelineRunId
```

### 8.2 Geography resolution

```python
class GeographyCandidate(BaseModel):
    geography_version_id: str
    scheme: str
    code: str | None
    name: str
    score: float
    evidence: list[EvidenceRef]

class GeographyResolution(BaseModel):
    input_value: str
    reference_date: date | None
    status: Literal["resolved", "ambiguous", "unresolved", "invalid"]
    selected: GeographyCandidate | None
    candidates: list[GeographyCandidate]
    rule_version: str
```

A name-only match never auto-resolves when more than one code/version candidate is valid.

### 8.3 Metric query

```python
class MetricRequest(BaseModel):
    metric_version_id: MetricVersionId
    parameters: dict[str, JsonValue]
    as_of: datetime | None = None

class MetricResult(BaseModel):
    metric_version_id: MetricVersionId
    query_execution_id: QueryExecutionId
    columns: list[ColumnContract]
    rows: list[dict[str, JsonValue]]
    result_hash: HashRef
    evidence: list[EvidenceRef]
    warnings: list[str]
```

## 9. Search contracts

### 9.1 Canonical document chunk

```python
class DocumentChunk(BaseModel):
    document_id: str
    chunk_id: str
    object_type: str
    object_id: str
    tenant_id: str | None
    title: str
    text: str
    language: str
    ordinal: int
    source_revision_id: RevisionId
    access_class: str
    content_hash: HashRef
    metadata: dict[str, JsonValue]
```

Canonical chunks are stored in DuckLake `silver.document_chunk`. Lance receives the same identifiers and content hash.

### 9.2 Search index manifest

```python
class SearchIndexManifest(BaseModel):
    index_name: str
    index_version: str
    source_table_snapshot_id: str
    source_row_count: int
    indexed_row_count: int
    fts_columns: list[str]
    vector_column: str | None
    embedding_model: str | None
    embedding_dimensions: int | None
    object_prefix: str
    manifest_hash: HashRef
    built_at: datetime
```

### 9.3 Search query/result

```python
class SearchFilters(BaseModel):
    object_types: list[str] = Field(default_factory=list)
    source_system_ids: list[SourceSystemId] = Field(default_factory=list)
    access_classes: list[str] = Field(default_factory=list)
    date_from: date | None = None
    date_to: date | None = None

class SearchRequest(BaseModel):
    query: str
    mode: Literal["fts", "vector", "hybrid"] = "hybrid"
    filters: SearchFilters
    top_k: int = Field(default=20, ge=1, le=100)

class SearchHit(BaseModel):
    document_id: str
    chunk_id: str
    title: str
    snippet: str
    score: float
    fts_score: float | None
    vector_distance: float | None
    evidence: EvidenceRef
    metadata: dict[str, JsonValue]

class SearchResponse(BaseModel):
    index_version: str
    hits: list[SearchHit]
    warnings: list[str]
    trace_id: TraceId
```

## 10. SQL safety and query contracts

### 10.1 SQL policy result

```python
class SqlPolicyDecision(BaseModel):
    allowed: bool
    normalized_sql: str | None
    query_hash: HashRef | None
    referenced_objects: list[str]
    referenced_functions: list[str]
    rejection_codes: list[str]
    enforced_limit: int | None
```

### 10.2 Query request

```python
class QueryLimits(BaseModel):
    max_rows: int = Field(default=1000, ge=1, le=10000)
    max_result_bytes: int = Field(default=5_000_000, ge=1024)
    timeout_seconds: int = Field(default=15, ge=1, le=60)
    max_threads: int = Field(default=2, ge=1, le=4)
    memory_limit_mb: int = Field(default=1024, ge=128)

class AnalyticalQueryRequest(BaseModel):
    sql: str = Field(min_length=1, max_length=100_000)
    parameters: dict[str, JsonValue] = Field(default_factory=dict)
    limits: QueryLimits
```

### 10.3 Query response

```python
class QueryColumn(BaseModel):
    name: str
    logical_type: str

class AnalyticalQueryResponse(BaseModel):
    query_execution_id: QueryExecutionId
    query_hash: HashRef
    columns: list[QueryColumn]
    rows: list[list[JsonValue]]
    row_count: int
    truncated: bool
    result_hash: HashRef
    evidence: list[EvidenceRef]
    duration_ms: int
    warnings: list[str]
```

## 11. Report contracts

### 11.1 Report request

```python
class ReportRequest(BaseModel):
    report_id: ReportId
    template_code: str
    template_version: int
    tenant_id: str
    requested_by: str
    locale: str = "es-CO"
    parameters: dict[str, JsonValue]
    idempotency_key: str
```

### 11.2 Report claim and input

```python
class ReportClaim(BaseModel):
    claim_id: str
    claim_type: Literal["source_fact", "metric", "inference", "limitation"]
    text: str
    evidence: list[EvidenceRef]
    query_execution_id: QueryExecutionId | None
    verified: bool
    verification_codes: list[str]

class ReportInput(BaseModel):
    contract_version: Literal["1.0"] = "1.0"
    report_id: ReportId
    template_code: str
    template_version: int
    template_hash: HashRef
    generated_for: dict[str, JsonValue]
    claims: list[ReportClaim]
    sections: list[dict[str, JsonValue]]
    caveats: list[str]
    source_revision_ids: list[RevisionId]
    author: str
    reviewer: str | None
    generated_at: datetime
```

A material claim without evidence or a verified query execution prevents release rendering.

### 11.3 Report result

```python
class ReportArtifact(BaseModel):
    kind: Literal["input_json", "html", "pdf", "evidence_json"]
    object: ObjectRef
    artifact_hash: HashRef

class ReportResult(BaseModel):
    report_id: ReportId
    status: Literal["draft", "failed", "ready_for_review", "released"]
    input_hash: HashRef
    artifacts: list[ReportArtifact]
    warnings: list[str]
    completed_at: datetime
```

## 12. Agent tool contracts

### 12.1 Runtime context

```python
class AgentContext(BaseModel):
    agent_run_id: AgentRunId
    principal_id: str
    tenant_id: str | None
    roles: list[str]
    purpose_code: str
    locale: str
    max_tool_calls: int
    max_query_rows: int
```

### 12.2 Catalog and report-draft payloads

```python
class CatalogSearchRequest(BaseModel):
    query: str
    resource_kinds: list[str] = Field(default_factory=list)
    source_system_ids: list[SourceSystemId] = Field(default_factory=list)
    access_classes: list[str] = Field(default_factory=list)
    statuses: list[str] = Field(default_factory=list)
    limit: int = Field(default=20, ge=1, le=100)
    cursor: str | None = None

class CatalogSearchItem(BaseModel):
    asset_id: AssetId
    title: str
    resource_kind: str
    source_system_id: SourceSystemId
    publisher_name: str | None
    status: str
    access_class: str
    current_revision_id: RevisionId | None
    evidence: list[EvidenceRef]

class CatalogSearchResult(BaseModel):
    items: list[CatalogSearchItem]
    next_cursor: str | None
    total_estimate: int | None

class GetAssetRequest(BaseModel):
    asset_id: AssetId
    as_of: datetime | None = None
    include_schema: bool = True
    include_quality: bool = True
    include_distributions: bool = True

class AssetDetail(BaseModel):
    asset: SourceAsset
    current_revision: SourceRevisionSummary | None
    distributions: list[DistributionCandidate]
    assertions: list[AssetAssertionCandidate]
    schema: list[ColumnContract]
    quality_results: list[QualityResult]
    evidence: list[EvidenceRef]
    warnings: list[str]

class ReportDraftRequest(BaseModel):
    template_code: str
    template_version: int
    locale: str = "es-CO"
    parameters: dict[str, JsonValue]
    idempotency_key: str

class ReportDraftResult(BaseModel):
    report_id: ReportId
    status: Literal["draft", "failed", "ready_for_review"]
    claim_count: int
    unverified_material_claim_count: int
    evidence: list[EvidenceRef]
    warnings: list[str]
```

The runtime context supplies principal/tenant/purpose. Tool inputs do not allow the model to impersonate another principal or tenant.

### 12.3 Tool envelope

```python
class ToolEnvelope[T](BaseModel):
    contract_version: Literal["1.0"] = "1.0"
    trace_id: TraceId
    ok: bool
    data: T | None = None
    evidence: list[EvidenceRef] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    error: ErrorDetail | None = None
```

Envelope invariants:

- `ok=true` requires `data` and prohibits `error`;
- `ok=false` requires `error` and prohibits a successful-looking `data` payload;
- evidence IDs are unique within an envelope;
- a safe error never contains SQL, paths, secrets, raw response bodies, or restricted row data.

### 12.4 Frozen tool registry

```text
catalog_search(CatalogSearchRequest) -> ToolEnvelope[CatalogSearchResult]
catalog_get_asset(GetAssetRequest) -> ToolEnvelope[AssetDetail]
document_search(SearchRequest) -> ToolEnvelope[SearchResponse]
metric_run(MetricRequest) -> ToolEnvelope[MetricResult]
analytics_query(AnalyticalQueryRequest) -> ToolEnvelope[AnalyticalQueryResponse]
report_prepare_draft(ReportDraftRequest) -> ToolEnvelope[ReportDraftResult]
```

Tools are strict-schema functions. Tool code may not return free-form strings when a typed object exists. Adding, renaming, or broadening a tool is a contract change reviewed by P01, P19, P20, and P25.

## 13. API contracts

### 13.1 Route groups

```text
GET  /v1/catalog/assets
GET  /v1/catalog/assets/{asset_id}
GET  /v1/catalog/assets/{asset_id}/revisions
GET  /v1/catalog/coverage
GET  /v1/search/documents
GET  /v1/geographies
GET  /v1/geographies/{geography_id}/profile
GET  /v1/entities
GET  /v1/entities/{entity_id}
GET  /v1/entities/{entity_id}/relationships
GET  /v1/metrics
POST /v1/metrics/{metric_version_id}:run
POST /v1/query
POST /v1/reports
GET  /v1/reports/{report_id}
GET  /v1/reports/{report_id}/artifacts/{artifact_kind}
GET  /v1/cases
POST /v1/cases
GET  /v1/cases/{case_id}
POST /v1/cases/{case_id}/notes
GET  /v1/anomalies
POST /v1/anomalies/{anomaly_id}:review
POST /v1/agent/runs
GET  /v1/agent/runs/{agent_run_id}
```

Private/admin route groups bind only to the private Nginx/Tailscale listener or require an internal service credential.

### 13.2 API rules

- all request/response bodies use P01 models;
- list endpoints use cursor pagination;
- immutable resources expose ETags derived from content/result hash;
- mutations accept an idempotency key;
- errors use `ErrorEnvelope`;
- public OpenAPI is exported and diffed in CI;
- no route returns a local filesystem path or object-store secret;
- download authorization is rechecked at request time.

## 14. State-store migration contract

### 14.1 Migration filename

```text
<package_id_lower>_<four_digit_sequence>__<description>.sql
```

Examples:

```text
p04_0001__registry_core.sql
p13_0001__quality_tables.sql
p05_0001__identity_and_cases.sql
```

### 14.2 Migration header

```sql
-- database: catalog
-- package: P04
-- migration: p04_0001
-- depends-on: none
-- reversible: no
```

### 14.3 Rules

- a package creates and alters only its owned tables/indexes/triggers;
- cross-owner foreign-key proposals require a contract change;
- migrations run in a transaction when SQLite permits;
- applied migration ID and SHA-256 are stored;
- a changed checksum after application is a hard failure;
- destructive migrations require an explicit data-copy plan and P25 integration test.

## 15. Test contract

Markers:

```text
unit               no filesystem/network unless temporary fixture
contract           verifies public interface and golden schema
integration        real local SQLite/DuckDB/DuckLake/Lance behavior
live               bounded external source request; opt-in
requires_hetzner   real object-store credentials; opt-in
requires_openai    real model request; opt-in
slow               intentionally long
end_to_end         full stack
```

Default package verification excludes `live`, `requires_hetzner`, and `requires_openai`.

Every package must include:

- a public-import smoke test;
- a package-boundary test;
- deterministic golden fixtures for serialized contracts;
- error-path tests;
- idempotency tests for mutation/commit behavior;
- no-secret/log-redaction tests when applicable.

## 16. Work package cards

## P00 — Repository foundation

**Objective:** create the `uv` workspace and enforcement machinery all agents use.

**Owns**

```text
/pyproject.toml
/.python-version
/.gitignore
/.editorconfig
/AGENTS.md
/scripts/check_boundaries.py
/scripts/verify_package.py
/scripts/export_verification.py
```

**Does not own:** domain models, application code, source connectors, deployment configuration.

**Dependencies:** none.

**Public outputs**

- workspace member convention;
- root Ruff and pytest settings;
- `package.toml` schema;
- package verification CLI;
- import-boundary checker.

**Implementation tasks**

1. Pin Python 3.12 for R1.
2. Configure `uv` workspace discovery.
3. Configure Ruff lint and format rules.
4. Register pytest markers.
5. Implement boundary DAG/import checks using standard-library AST and TOML parsing.
6. Implement verification-evidence JSON writer.
7. Add root commands documented in `AGENTS.md`.

**Verification**

```text
uv lock --check
uv run ruff check scripts
uv run pytest tests/foundation -q
uv run python scripts/check_boundaries.py
```

**Done when:** a synthetic two-package fixture passes and a synthetic forbidden import/cycle fails with actionable output.

## P01 — Shared contracts

**Objective:** publish all cross-package typed contracts and generated JSON/Arrow schemas.

**Owns**

```text
/packages/cpdi-contracts/**
/contracts/jsonschema/**
/contracts/arrow/**
```

**Dependencies:** P00.

**Framework restrictions:** may depend on Pydantic and PyArrow; may not import FastAPI, Dagster, DuckDB, Lance, SQLGlot, or source implementations.

**Public modules**

```text
cpdi_contracts.ids
cpdi_contracts.errors
cpdi_contracts.evidence
cpdi_contracts.source
cpdi_contracts.storage
cpdi_contracts.tables
cpdi_contracts.quality
cpdi_contracts.search
cpdi_contracts.query
cpdi_contracts.reports
cpdi_contracts.agent
cpdi_contracts.api
```

**Implementation tasks**

1. Implement the contracts in sections 4–13 and every model in `INTERFACE_DTOS.md`.
2. Reject unknown fields for security-sensitive request models.
3. Export JSON Schema deterministically.
4. Export Arrow schemas and stable hashes.
5. Add backward-compatibility fixture tests.
6. Add canonical JSON/hash utilities.
7. Export a type-resolution index proving every signature in `PUBLIC_INTERFACES.md` resolves to exactly one P01 DTO/protocol or declared runtime-only type.

**Verification**

```text
uv run pytest packages/cpdi-contracts -q
uv run python -m cpdi_contracts.export --check
```

**Done when:** every serialized golden fixture round-trips, schemas are deterministic, a breaking fixture is rejected, and no public-interface type is undefined or multiply defined.

## P02 — Configuration and secrets

**Objective:** provide validated process settings without leaking or persisting secrets.

**Owns**

```text
/packages/cpdi-config/**
/config/example.env
```

**Dependencies:** P00, P01.

**Public API**

```python
AbsolutePath = Annotated[Path, Field(description="normalized absolute filesystem path")]

class CommonSettings(BaseModel):
    environment: Literal["development", "test", "production"]
    release_id: str
    service_name: str
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"
    timezone: Literal["America/Bogota"] = "America/Bogota"
    state_dir: AbsolutePath
    work_dir: AbsolutePath
    cache_dir: AbsolutePath
    litestream_enabled: bool = False

class EdgeSettings(BaseModel):
    mode: Literal["direct", "cloudflare"] = "direct"
    public_base_url: AnyHttpUrl
    trusted_proxy_cidrs: list[str] = Field(default_factory=list)
    cloudflare_origin_cert_file: AbsolutePath | None = None
    cloudflare_origin_key_file: AbsolutePath | None = None

class ApiSettings(BaseModel):
    common: CommonSettings
    edge: EdgeSettings
    bind_host: str = "0.0.0.0"
    bind_port: int = Field(default=8000, ge=1024, le=65535)
    cors_allowed_origins: list[AnyHttpUrl]
    max_request_bytes: int = Field(default=10_000_000, ge=1024)
    max_concurrent_requests: int = Field(default=64, ge=1, le=512)
    catalog_db_path: AbsolutePath
    app_db_path: AbsolutePath
    internal_callback_secret_file: AbsolutePath
    app_token_pepper_file: AbsolutePath
    agent_enabled: bool = False

class DagsterSettings(BaseModel):
    common: CommonSettings
    dagster_home: AbsolutePath
    catalog_db_path: AbsolutePath
    ducklake_catalog_path: AbsolutePath
    internal_callback_url: AnyHttpUrl
    internal_callback_secret_file: AbsolutePath
    max_concurrent_runs: int = Field(default=2, ge=1, le=16)
    free_slots_after_run_end_seconds: int = Field(default=300, ge=30, le=3600)
    catalog_writer_limit: Literal[1] = 1
    ducklake_writer_limit: Literal[1] = 1
    lance_writer_limit: Literal[1] = 1

class StorageSettings(BaseModel):
    endpoint: AnyHttpUrl
    region: str
    bucket: str
    access_key_id_file: AbsolutePath
    secret_access_key_file: AbsolutePath
    raw_prefix: str = "raw/"
    manifest_prefix: str = "manifests/"
    lake_prefix: str = "lake/"
    geoparquet_prefix: str = "geoparquet/"
    search_prefix: str = "search/"
    reports_prefix: str = "reports/"
    release_evidence_prefix: str = "release-evidence/"
    local_spool_dir: AbsolutePath

class QuerySettings(BaseModel):
    ducklake_catalog_path: AbsolutePath
    approved_schemas: tuple[Literal["gold", "report"], ...] = ("gold", "report")
    default_max_rows: int = Field(default=1000, ge=1, le=10000)
    hard_max_rows: int = Field(default=10000, ge=1, le=100000)
    max_result_bytes: int = Field(default=5_000_000, ge=1024)
    timeout_seconds: int = Field(default=15, ge=1, le=60)
    max_threads: int = Field(default=2, ge=1, le=4)
    memory_limit_mb: int = Field(default=1024, ge=128)
    temporary_directory: AbsolutePath

class AgentSettings(BaseModel):
    enabled: bool = False
    api_key_file: AbsolutePath | None = None
    model: str | None = None
    max_turns: int = Field(default=8, ge=1, le=20)
    max_tool_calls: int = Field(default=12, ge=1, le=30)
    max_query_rows: int = Field(default=1000, ge=1, le=10000)
    request_timeout_seconds: int = Field(default=90, ge=1, le=300)
    trace_include_sensitive_data: Literal[False] = False
    max_run_cost_usd: Decimal = Field(default=Decimal("1.00"), ge=0)

load_api_settings() -> ApiSettings
load_dagster_settings() -> DagsterSettings
load_storage_settings() -> StorageSettings
load_query_settings() -> QuerySettings
load_agent_settings() -> AgentSettings
redact(value: object) -> object
```

The exact environment-variable/file mapping is exported as `contracts/config/settings-v1.json`; field names above are the public Python contract. Settings models are frozen, reject unknown fields, and validate cross-field constraints such as Cloudflare key material only in `cloudflare` mode and OpenAI key/model only when the agent is enabled.

**Rules**

- settings are immutable after load;
- secret values use a secret type and redact in `repr`/logs;
- production refuses default secrets;
- filesystem paths are absolute and validated;
- no package reads environment variables directly outside P02.

**Verification**

- valid direct/cloudflare configurations load;
- missing required secret fails safely;
- secret values never appear in snapshots, logs, or validation errors;
- launch profile records `LITESTREAM_ENABLED=true` and fails production preflight when disabled.

## P03 — Object storage

**Objective:** implement the private Hetzner Object Storage boundary using PyArrow S3 filesystem support.

**Owns**

```text
/packages/cpdi-object-store/**
```

**Dependencies:** P01, P02.

**Public API**

`ObjectStore` and its exact method signatures are defined once in `PUBLIC_INTERFACES.md` section 5. P03 exports that protocol plus the two implementations below.

Implementations:

```text
PyArrowS3ObjectStore      production
LocalFilesystemObjectStore tests/local
```

**Invariants**

- production writes immutable final keys;
- hash and size are verified;
- final keys cannot be overwritten with different bytes;
- list order is normalized in tests;
- credentials never appear in exceptions;
- no business package constructs `pyarrow.fs.S3FileSystem` directly.

**Verification**

```text
unit: local adapter contract suite
integration: local filesystem atomicity/hash suite
requires_hetzner: bounded put/stat/read/delete under test prefix
```

## P04 — Catalog state

**Objective:** own catalog/control SQLite schema and transactional repositories.

**Owns**

```text
/packages/cpdi-catalog-state/**
/migrations/catalog/**
```

P04 exclusively owns the catalog migration runner and every catalog migration file. Domain packages submit a contract-change proposal describing required state; the P04 owner implements and verifies the migration so two agents never edit the same schema path.

**Dependencies:** P01, P02.

**Public services and repositories**

```text
CatalogQueryService
SourceSystemRepository
AssetRepository
ScanRepository
RevisionRepository
CheckpointRepository
AssertionRepository
QualityRepository
MaterializationRepository
SearchIndexRepository
CatalogEventRepository
```

**Transaction rules**

- explicit transaction scopes;
- no connection object leaves the package;
- writes require an idempotency key or expected version;
- optimistic version field protects mutable workflow rows;
- append-only event/assertion rows are never updated in place except documented status projections.

**Verification**

- migrations from empty DB;
- migration checksum drift failure;
- foreign keys enabled;
- concurrent read/single-write behavior;
- rollback leaves no partial revision/checkpoint;
- integrity check passes.

## P05 — Application state

**Objective:** own application SQLite state and authorization/audit repositories.

**Owns**

```text
/packages/cpdi-app-state/**
/migrations/app/**
```

P05 exclusively owns the application migration runner and every application-state migration file. P18/P19 request schema changes through the contract-change process and consume P05 repositories; they do not edit migration files.

**Dependencies:** P01, P02.

**Public services/repositories**

```text
PrincipalRepository
AuthorizationService
CaseRepository
PendingReportRequestService
ReportRequestRepository
AgentRunRepository
ApplicationAuditRepository
```

**Rules**

- tenant-scoped methods require tenant ID and principal context;
- tokens/API keys are stored only as salted/peppered verifier values;
- authorization is tested independently of FastAPI;
- audit records are append-only;
- Dagster has read-only access and uses internal callbacks for mutations.

**Verification**

- cross-tenant reads/writes fail;
- role matrix fixtures pass;
- idempotent report requests return the same logical request;
- audit chain/hash tests pass;
- SQLite `synchronous=FULL` is asserted in production settings.

## P06 — DuckDB and DuckLake runtime

**Objective:** be the only package that opens DuckDB/DuckLake analytical sessions or commits lake tables.

**Owns**

```text
/packages/cpdi-lakehouse/**
/migrations/ducklake/**
/sql/bootstrap/**
```

**Dependencies:** P01, P02, P03.

**Public API**

```text
LakeReaderFactory
LakeWriterFactory
LakeMigrationRunner
LakeCommitService
LakeCommitService.commit_many
ArrowRegistration
SpatialRuntime
ApprovedViewRegistry
```

**Technical decisions**

- SQLite-backed DuckLake catalog;
- object-storage data path;
- one global writer lock;
- multi-partition replacements commit atomically or roll back as one unit;
- production extensions installed/pinned during image build;
- read-only connections cannot install/load/attach arbitrary extensions;
- Arrow is the in-process handoff from Polars/PyArrow.

**Verification**

- create/attach local DuckLake with local object adapter fixture;
- commit Arrow batches and read them back;
- idempotent commit replay;
- schema mismatch rejection;
- failed commit leaves previous snapshot readable;
- geometry round-trip and validity fixture;
- two concurrent writers result in serialization, not corruption.

## P07 — Ingestion runtime

**Objective:** centralize HTTP, rate limiting, raw preservation, fetch reconciliation, and connector execution.

**Owns**

```text
/packages/cpdi-ingest/**
```

**Dependencies:** P01, P02, P03, P04.

**Public API**

```text
ManagedHttpClient
HostPolicyRegistry
DiscoveryRunner
SnapshotRunner
RawPreservationService
FetchReconciler
DltAdapter
```

**Rules**

- one managed `httpx.AsyncClient` per process;
- connectors receive a request-planning context, not the client;
- response body streams to bounded local spool;
- redirect host policy enforced at every hop;
- checkpoint advances only after raw and catalog commit;
- one reconciliation-count part plus one JSON data part is accepted only when P07 parses a strict non-negative source count, incrementally counts the top-level data array, preserves both raw bodies, and proves equality before interpretation or checkpoint advancement;
- a plan with multiple data parts or a count assertion outside that one-page contract fails before any fetch until a typed logical-snapshot contract carries every part;
- dlt path must emit the same contracts as plain Python.

**Verification**

- recorded HTTP fixture for success, redirect, 429, timeout, partial body, content-type mismatch, and oversize response;
- retry count and backoff are deterministic under fake clock;
- secret headers redacted;
- orphan object/revision reconciliation tests;
- no checkpoint advance on failure.

## P08 — Parser runtime

**Objective:** dispatch file/content formats to deterministic Polars/PyArrow parsers.

**Owns**

```text
/packages/cpdi-parsers/**
/fixtures/parsers/**
```

**Dependencies:** P01, P03, P06.

**Initial parser families**

```text
CSV/TSV and delimited text
JSON/NDJSON
XLSX/ODS where supported by pinned parser dependency
Parquet
ZIP/TAR package inventory and safe extraction
XML/DDI metadata
HTML/text document extraction
ArcGIS/GeoJSON feature payloads
Shapefile/GeoPackage through DuckDB spatial runtime
```

**Rules**

- archive safety before extraction;
- no full-memory requirement for large tabular resources when streaming/lazy path exists;
- source columns preserved in bronze;
- normalized names are deterministic and collision-aware;
- unsupported format produces explicit status, not empty success;
- PDF bytes remain searchable by metadata until an approved text extractor is implemented.

**Verification**

- golden file per parser;
- malformed/encoding/bomb/path traversal fixtures;
- stable schema and row hashes;
- rejected rows reconcile;
- Arrow batch sizes remain bounded.

## P09 — Socrata source package

**Objective:** implement national catalog discovery and native Socrata asset snapshot planning.

**Owns**

```text
/packages/cpdi-source-socrata/**
/fixtures/sources/socrata/**
```

**Dependencies:** P01, P07, P08.

**Exports**

```text
SocrataDiscoverer
SocrataSnapshotPlanner
SocrataInterpreter
SOCRATA_TABLE_CONTRACTS
SOCRATA_SOURCE_DESCRIPTOR
```

**Must handle**

- inventory traversal;
- 4x4 identity;
- SODA versions/capabilities;
- deterministic pagination;
- metadata vs row data;
- derived views/maps/stories/files/external links;
- replacements and parent relations;
- schema drift and count reconciliation.

**Verification**

- recorded catalog and dataset fixtures;
- pagination duplicate/gap adversarial fixtures;
- asset-type classification matrix;
- full replacement fixture;
- no network in default tests.

## P10 — DANE ANDA/NADA source package

**Objective:** discover studies and plan safe metadata/package ingestion.

**Owns**

```text
/packages/cpdi-source-nada/**
/fixtures/sources/nada/**
```

**Dependencies:** P01, P07, P08.

**Exports**

```text
NadaDiscoverer
NadaSnapshotPlanner
NadaInterpreter
NADA_TABLE_CONTRACTS
NADA_SOURCE_DESCRIPTOR
```

**Must handle**

- catalog collections and pagination;
- study metadata representations;
- DDI/Dublin Core;
- variables, labels, methodology, questionnaires, dictionaries;
- access conditions;
- related versions and supersession;
- package inventory without unauthorized download.

**Verification**

- public, registered, licensed, restricted, broken-link fixtures;
- contradictory metadata fixtures;
- archive member inventory and hash fixture;
- no restricted file fetch plan without authorization decision.

## P11 — ArcGIS and OGC source package

**Objective:** recursively discover geospatial services and extract complete layer snapshots.

**Owns**

```text
/packages/cpdi-source-arcgis/**
/fixtures/sources/arcgis/**
```

**Dependencies:** P01, P06, P07, P08.

**Exports**

```text
ArcGisDiscoverer
ArcGisSnapshotPlanner
ArcGisInterpreter
ArcGisPaginationStrategy
ARCGIS_TABLE_CONTRACTS
```

**Must handle**

- folder/service/layer/table recursion and cycle protection;
- object-ID chunking;
- offset pagination when safe;
- record-limit detection;
- count/object-ID completeness reconciliation;
- CRS and geometry metadata;
- OGC endpoint relations;
- invalid/empty/contradictory geometry states.

**Verification**

- recursive service tree fixture;
- max-record-count fixture;
- duplicate/omitted object-ID fixture;
- CRS contradiction fixture;
- geometry round-trip via P06.

## P12 — DANE web and federated source package

**Objective:** discover approved DANE web publications and resolve external resource links.

**Owns**

```text
/packages/cpdi-source-web/**
/fixtures/sources/web/**
```

**Dependencies:** P01, P07, P08.

**Exports**

```text
DaneWebDiscoverer
FederatedResourceClassifier
WebSnapshotPlanner
WEB_TABLE_CONTRACTS
```

**Must handle**

- approved seed traversal;
- canonical/alternate links;
- attachment discovery;
- historical annex relations;
- external-domain handoff;
- HTML/document/structured-file/dashboard classification;
- explicit JavaScript-only/interactive-only status.

**Verification**

- relative/canonical/redirect link fixtures;
- duplicate attachment fixture;
- federated external-source identity fixture;
- crawl scope escape rejection.

## P13 — Assertions and quality

**Objective:** preserve source/derived/proposed/reviewed assertions and execute versioned quality rules.

**Owns**

```text
/packages/cpdi-quality/**
/sql/quality/**
/fixtures/quality/**
```

**Dependencies:** P01, P04, P06.

**Exports**

```text
AssertionService
PreferredAssertionSelector
QualityRuleRegistry
QualityRunner
QualityReviewService
PromotionGate
```

**Initial rule groups**

- required metadata;
- type/domain/null checks;
- row-count reconciliation;
- schema drift;
- date/period plausibility;
- contradictory titles/publishers/licenses;
- duplicate keys/rows;
- geometry validity;
- provenance completeness.

**Verification**

- known contradictory source fixtures remain side-by-side;
- deterministic preferred assertion selection;
- observe/warn/block behavior;
- failed blocking rule leaves previous gold projection current;
- review decision is append-only and reversible through supersession.

## P14 — Geography

**Objective:** build versioned Colombian geography resolution and spatial contracts.

**Owns**

```text
/packages/cpdi-geography/**
/sql/geography/**
/fixtures/geography/**
```

**Dependencies:** P01, P04, P06, P13.

**Exports**

```text
GeographyReferenceService
GeographyResolver
GeographyCrosswalkService
GeometryService
GEOGRAPHY_TABLE_CONTRACTS
GEOGRAPHY_APPROVED_VIEWS
```

**Rules**

- code and reference date outrank name;
- historical versions remain queryable;
- boundary changes are explicit;
- ambiguous results return candidates;
- source CRS retained, normalized geometry versioned;
- no silent spatial match without method/evidence.

**Verification**

- duplicate municipality-name fixture;
- code change and boundary split/merge fixture;
- reference-date resolution;
- invalid geometry quarantine;
- GeoParquet export contract.

## P15 — Metrics and curated models

**Objective:** implement approved analytical tables, metric versions, and reproducible query artifacts.

**Owns**

```text
/packages/cpdi-metrics/**
/sql/metrics/**
/sql/curation/**
/fixtures/metrics/**
```

**Dependencies:** P01, P06, P13, P14.

**Exports**

```text
EntityReadService
MetricRegistry
MetricService
CuratedModelRegistry
METRIC_TABLE_CONTRACTS
METRIC_APPROVED_VIEWS
P15_APPROVED_VIEWS
```

**Rules**

- metric definition/version/query are separate immutable records;
- parameters are typed and bound, not string-interpolated;
- result hash includes normalized rows and types;
- source revisions are pinned;
- certification requires quality gates;
- temporal/geographic comparability warnings are explicit.

**Verification**

- deterministic recomputation fixture;
- numerator/denominator edge cases;
- geography-version mismatch warning;
- source revision replacement does not mutate prior metric result;
- query hash changes when semantics change.

## P16 — Lance document search

**Objective:** build, promote, open, and query immutable Lance search snapshots.

**Owns**

```text
/packages/cpdi-search/**
/fixtures/search/**
```

**Dependencies:** P01, P03, P04, P06.

**Exports**

```text
SearchIndexBuilder
SearchIndexPromoter
SearchIndexReader
DocumentSearchService
EmbeddingProvider protocol
```

**Rules**

- input is canonical `DocumentChunk` rows from DuckLake;
- FTS is always available for indexed text;
- vector mode is optional and versioned;
- access/tenant filters apply before result return;
- build is immutable and pointer promotion is atomic;
- object storage receives deterministic `snapshot.tar.zst` plus `manifest.json`; the public request path uses only the immutable local cache;
- previous index and its archive remain available for rollback;
- no package other than P16 imports Lance.

**Verification**

- deterministic small index fixture;
- FTS, vector, hybrid, and filter results;
- dimension/model mismatch rejection;
- interrupted build leaves current pointer unchanged;
- archive creation is deterministic and archive hash/read-back verification is mandatory;
- delete local index and restore from the versioned object archive;
- unauthorized chunk never appears in results.

## P17 — SQL safety and query service

**Objective:** validate and execute bounded read-only analytical queries.

**Owns**

```text
/packages/cpdi-query/**
/fixtures/sql/**
```

**Dependencies:** P01, P06.

**Exports**

```text
SqlPolicy
QueryService
ApprovedQueryService
QueryResultHasher
```

**Rules**

- SQLGlot parses DuckDB dialect;
- exactly one read query;
- allowlisted views/functions only;
- external access, attachment, file readers, secrets, pragma, copy, extension operations rejected;
- server adds/enforces limit;
- runtime connection is read-only and resource-bounded;
- query and result are fully audited through caller-provided audit sink.

**Verification**

- adversarial SQL corpus;
- Unicode/comment/nested CTE/alias bypass attempts;
- allowed view query fixtures;
- timeout/cancellation and row/byte truncation;
- same query/params produce same query hash;
- no external file/network read even if validator regresses.

## P18 — Deterministic reporting

**Objective:** compile verified report inputs to HTML/PDF/evidence artifacts.

**Owns**

```text
/packages/cpdi-reports/**
/templates/reports/**
/fixtures/reports/**
```

**Dependencies:** P01, P03, P05, P17.

**Exports**

```text
ReportInputBuilder
ClaimVerifier
JinjaReportRenderer
PdfRenderer
ReportDraftService
ReportReadService
ReportArtifactService
```

**Rules**

- Jinja2 `StrictUndefined` and autoescape;
- templates have explicit input schema version;
- no query/network in templates;
- WeasyPrint uses local pinned assets only;
- material unsupported claim blocks release;
- artifacts are immutable and hash-addressed;
- renderer never mutates app SQLite directly outside P05 service.

**Verification**

- golden report input/HTML text structure;
- missing variable/evidence fails;
- network URL in template/assets rejected;
- PDF produced and contains expected headings/claim IDs;
- same input yields same canonical HTML and evidence hashes;
- prior report remains immutable after correction.

## P19 — Agent runtime

**Objective:** implement the constrained analyst agent over typed service adapters.

**Owns**

```text
/packages/cpdi-agent/**
/fixtures/agent/**
```

**Dependencies:** P01, P02, P04, P05, P15, P16, P17, P18.

**Exports**

```text
AgentRunner
AgentToolRegistry
AgentGuardrails
CitationVerifier
AgentAuditRecorder protocol
```

**Rules**

- only six approved tools initially;
- strict tool schemas;
- no direct DB/storage/http/shell/filesystem;
- maximum turns/tool calls/cost configured;
- every Agents SDK run disables sensitive trace payload export with `trace_include_sensitive_data=False`;
- final citations are a subset of same-run successful tool evidence;
- unsupported numbers and definitive legal conclusions trigger output failure/rewrite;
- model errors never become successful domain results.

**Verification**

- fake model/tool runner for offline tests;
- attempts to call unknown/write tools fail;
- unknown evidence citation fails;
- tool timeout/error is honestly represented;
- restricted-data request is denied before model egress;
- optional bounded real-model smoke test under `requires_openai`.

## P20 — FastAPI application

**Objective:** expose versioned API routes and compose authorization, query, search, reporting, and agent services.

**Owns**

```text
/apps/api/**
```

**Dependencies:** P01, P02, P04, P05, P13, P14, P15, P16, P17, P18, P19.

**Public contract:** exported OpenAPI document and `/v1` routes in section 13.

**Rules**

- one Uvicorn worker in R1;
- no route opens SQLite/DuckDB/Lance/object store directly; dependencies inject services;
- authorization before object existence details;
- cursor pagination and typed errors;
- idempotency on mutations;
- internal callback router is not mounted on the public listener;
- CORS allowlist from P02;
- request/trace IDs propagated.

**Verification**

- OpenAPI snapshot;
- route contract tests with fake services;
- auth/tenant matrix;
- error/redaction tests;
- concurrency limit behavior;
- health readiness degradation when dependencies unavailable;
- streaming download cancellation.

## P21 — Dagster orchestration

**Objective:** compose package services into schedules, sensors, jobs, assets, and backfills.

**Owns**

```text
/apps/dagster/**
```

**Dependencies:** P01, P02, P03, P04, P05, P06–P16, P18, P20.

**Exports**

```text
one Dagster Definitions object
asset/job/schedule names
run-tag contract
concurrency-pool configuration
```

**Rules**

- no connector/parser logic inside asset functions;
- resources instantiate package public services;
- source assets generated from descriptors;
- writer pools enforce single writers;
- report sensor reads only through P05 `PendingReportRequestService`;
- P21 never opens or writes `app.sqlite`;
- report `running`/`complete`/`fail` transitions use signed, idempotent FastAPI callbacks;
- run tags contain request/source/asset/revision/package IDs;
- retries are limited and classify retryable errors;
- cancellation leaves checkpoints consistent and run monitoring releases abandoned concurrency slots after 300 seconds.

**Verification**

- definitions load without network/secrets;
- asset graph snapshot;
- unit execute representative jobs with fake resources;
- retry/idempotency/cancellation tests;
- backfill selection cannot cross access policy;
- concurrency pool configuration and cancelled-slot reclamation asserted.

## P22 — Runtime operations

**Objective:** deploy and operate the stack on Ubuntu LTS/Hetzner.

**Owns**

```text
/ops/**
/Dockerfile*
/compose*.yaml
```

**Dependencies:** P00, P02, P20, P21.

**Deliverables**

- API and Dagster images built with `uv sync --frozen`;
- host Nginx direct/cloudflare modes;
- Docker Compose services and health checks;
- `cpdi-compose.service` systemd unit;
- Tailscale setup/ACL documentation;
- host firewall rules;
- Cloudflare config retained but not applied by default;
- Litestream sidecar/configuration for every mutable SQLite/Dagster database plus isolated restore tooling;
- runbooks for deploy, rollback, restart, disk pressure, secret rotation, direct-to-Cloudflare cutover.

**Verification**

```text
docker compose config
nginx -t
systemd-analyze verify ops/systemd/cpdi-compose.service
container health smoke
public/private port scan assertions
```

**Done when:** clean VPS bootstrap can reach API through Nginx, Dagster only through Tailscale, and reboot restores healthy service.

## P23 — Observability and release evidence

**Objective:** define logs, health checks, operational queries, and immutable release evidence.

**Owns**

```text
/packages/cpdi-observability/**
/scripts/release_evidence.py
```

**Dependencies:** P01, P20, P21, P22.

**Outputs**

- structured logger/context helpers;
- redaction filter;
- health/readiness aggregation;
- operational status CLI;
- release-evidence manifest and hashes;
- alert/failure-record policy using journald/Dagster/application state.

**Verification**

- required log fields;
- redaction corpus;
- release bundle reproducible from fixtures;
- health endpoint truth table;
- launch bundle records Cloudflare mode, Litestream state, and evidence-gated off-host recovery status.

## P24 — Vercel web integration

**Objective:** integrate the existing frontend with the API contract without coupling it to backend internals.

**Owns**

```text
/apps/web-contract/**
/docs/web-integration/**
```

The actual frontend repository/path may be connected separately; this package owns generated client/schema fixtures and integration documentation.

**Dependencies:** P01, P20.

**Outputs**

- pinned OpenAPI snapshot;
- generated or hand-written minimal client boundary;
- error/evidence rendering contract;
- production/preview API origin configuration;
- CORS test matrix;
- evidence-link and report-download flows.

**Verification**

- client compiles against current OpenAPI;
- contract fixtures for pagination/errors/evidence;
- no storage or admin URL in frontend environment;
- preview origin does not receive production mutation credentials.

## P25 — End-to-end release integration

**Objective:** integrate immutable package outputs without editing producer-owned code, update the lock/release registries, and prove vertical slices.

**Owns**

```text
/uv.lock
/tests/e2e/**
/releases/**
```

**Dependencies:** all packages.

**Responsibilities**

1. Verify every package evidence file is present and passing.
2. Verify approved contract changes were implemented by their owning packages in dependency order.
3. Update `uv.lock` and release registries once after package merges.
4. Verify P20's router composition and P21's Dagster descriptor composition against frozen registries; integration defects return to the owning package as bounded tasks.
5. Run migrations from empty and previous-release fixtures.
6. Build containers and run the Compose stack.
7. Execute vertical slices.
8. Produce release evidence and checksums only after the explicitly supplied runtime receipt commit/image digests and registry-bound supply-chain manifest agree exactly; stale, tag-only, local-only, or hash-mismatched evidence fails closed.

**Required vertical slices**

```text
Socrata asset -> raw object -> manifest -> bronze/silver -> query -> API -> report
NADA study -> metadata/package inventory -> catalog detail -> document search
ArcGIS layer -> complete extraction -> geography resolution -> GeoParquet/profile
DANE web document -> raw preservation -> chunk -> Lance search -> evidence response
Agent question -> typed tools -> SQLGlot/DuckDB -> evidence-bound answer
```

**Verification**

```text
uv sync --frozen
uv run ruff format --check .
uv run ruff check .
uv run pytest -m 'not live and not requires_hetzner and not requires_openai'
docker compose config
docker compose up -d --wait
uv run pytest tests/e2e -m end_to_end
uv run python scripts/release_evidence.py --check
```

## 17. Contract change protocol

A package agent that discovers a missing or wrong interface creates a change proposal containing:

```text
change ID
requesting package
current contract and limitation
proposed model/signature/schema
compatibility classification: additive or breaking
packages affected
fixture changes
migration requirement
security implications
```

Processing:

1. P01 reviews domain contract changes.
2. P04/P05/P06 review storage changes.
3. P20 reviews public API changes.
4. P21 reviews orchestration descriptor changes.
5. P25 assigns a contract-version integration task.
6. Dependent agents rebase only after the new contract is merged.

No agent creates an unofficial duplicate model to avoid this process.

## 18. Package completion definition

A package is independently complete only when:

- owned code and documentation exist;
- public imports are stable and documented;
- package dependency/boundary check passes;
- unit, contract, integration, failure, idempotency, and redaction tests pass as applicable;
- generated schemas/fixtures are checked in and deterministic;
- no live network is required for default verification;
- migrations are checksum-tracked and start from an empty fixture;
- verification evidence JSON is generated;
- no file outside owned paths changed; and
- downstream packages can use only the documented public interface.
