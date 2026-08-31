# IMPLEMENTATION_PLAN.md

## Colombian Public Data Intelligence Platform — Native-Stack First-Release Plan

| Field | Decision |
|---|---|
| Delivery model | Contract-first modular monolith implemented as independently verifiable `uv` workspace packages |
| Compute | Ubuntu LTS on one Hetzner VPS |
| Bulk storage | One private Hetzner Object Storage bucket |
| Edge | Cloudflare configuration is retained and activated after direct-origin launch validation |
| Public ingress | Nginx |
| Application/API | FastAPI |
| Orchestration | Dagster |
| Ingestion/transformation | `httpx`, selective `dlt`, Polars, PyArrow |
| Analytical compute | DuckDB |
| Structured lake | DuckLake |
| Structured files | Parquet and GeoParquet |
| Document/vector search | Lance |
| Lightweight state/catalog | SQLite |
| SQL safety | SQLGlot plus restricted DuckDB execution |
| Reasoning | OpenAI Agents SDK through typed tools |
| Reporting | Jinja2 plus WeasyPrint |
| Private administration | Tailscale |
| Process management | Docker Compose controlled by systemd |
| Launch backup posture | Litestream enabled for every mutable SQLite/Dagster store; recovery claims require isolated restore evidence |

## 1. Delivery objective

Ship a lean first release that can:

1. enumerate and classify the approved Colombian public-data surfaces;
2. preserve immutable source bytes and retrieval manifests;
3. parse selected resources deterministically with Polars/PyArrow;
4. commit structured tables through DuckLake to Parquet/GeoParquet in Hetzner Object Storage;
5. expose approved analytical views through DuckDB and a SQLGlot policy boundary;
6. build a Lance projection for document, full-text, and vector search;
7. expose catalog, profile, query, report, and constrained-agent workflows through FastAPI;
8. orchestrate scans, refreshes, quality checks, search builds, metrics, and reports through Dagster;
9. generate evidence-bound HTML/PDF reports with Jinja2 and WeasyPrint; and
10. deploy reproducibly on one Ubuntu LTS VPS without creating an unnecessary service estate.

This plan is executable only together with:

- `ARCHITECTURE.md` for topology and technical decisions;
- `PACKAGE_CONTRACTS.md` for package ownership, dependency, state/network, and verification boundaries;
- `PUBLIC_INTERFACES.md` for exact callable, HTTP, orchestration, process, and producer-owned test-adapter interfaces;
- `INTERFACE_DTOS.md` for exact P01 interface DTO fields;
- `DATA_MODEL.md` for logical and physical persistence contracts;
- `ACCEPTANCE_TESTS.md` for release gates; and
- `AGENTS.md` for parallel-agent operating rules.

## 2. Non-negotiable implementation invariants

The following rules apply from the first commit:

1. **Raw first.** No structured commit exists without an immutable raw object and manifest.
2. **One writer.** Each SQLite database, the DuckLake catalog, and the Lance current pointer has one authoritative writer.
3. **No direct engine access outside owners.** Only the owning package opens SQLite, DuckDB, DuckLake, Lance, or object-store clients.
4. **Typed boundaries.** Cross-package payloads use P01 contracts, not shared dictionaries or copied models.
5. **Framework isolation.** Source and transform packages contain no Dagster or FastAPI logic.
6. **No hidden network.** Only packages explicitly allowed by `PACKAGE_CONTRACTS.md` initiate network calls.
7. **No hidden state.** Every writable path, database, object prefix, cache, and spool directory is declared.
8. **Deterministic default tests.** Package verification runs offline from recorded or synthetic fixtures.
9. **No shared-file drive-by edits.** Shared registries and lockfiles are edited only by their designated owner/integrator.
10. **No unsupported SQL.** User- or model-originated SQL passes SQLGlot policy checks and a restricted DuckDB runtime.
11. **No autonomous publication.** Agent output cannot certify facts or release a report without deterministic evidence checks.
12. **No backup fiction.** Production must replicate every declared mutable store off-host, and documentation may claim recovery only from passing isolated restore evidence with measured RPO/RTO.

## 3. Launch profile

### 3.1 Runtime processes

The VPS runs these application processes under Docker Compose:

```text
api                 FastAPI/Uvicorn, one worker
dagster-web         private administrative UI/API
dagster-daemon      schedules, sensors, run coordination
dagster-code        package resources and asset/job definitions
litestream          continuous off-host SQLite/Dagster-state replication
```

Host-native services:

```text
nginx               public reverse proxy and direct-mode TLS
tailscaled          private administrative network
systemd             starts and supervises Docker Compose
```

No database or search engine listens on a TCP port. DuckDB, DuckLake, Lance, and SQLite are embedded in the owning process.

### 3.2 Public and private surfaces

```text
PUBLIC
  80/tcp   redirect or ACME validation as configured
  443/tcp  Nginx only

TAILSCALE ONLY
  22/tcp   SSH
  Dagster administrative route/listener
  host diagnostics

NOT EXPOSED
  SQLite files
  DuckDB/DuckLake
  Lance
  Docker daemon
  object-store credentials
```

### 3.3 Deployment modes

`EDGE_MODE=direct` is the launch mode. Nginx terminates a public certificate and forwards to FastAPI. Cloudflare records and origin-hardening configuration remain checked in but inactive.

`EDGE_MODE=cloudflare` is activated only after the direct path passes acceptance. Cloudflare then owns public DNS/CDN/WAF/TLS edge behavior; Nginx remains the origin reverse proxy. The API route contract and application code do not change.

### 3.4 Persistence locations

```text
/srv/cpdi/state/catalog.sqlite
/srv/cpdi/state/app.sqlite
/srv/cpdi/state/ducklake_catalog.sqlite
/srv/cpdi/state/dagster/
/srv/cpdi/work/extracts/
/srv/cpdi/work/parquet/
/srv/cpdi/work/reports/
/srv/cpdi/cache/duckdb/
/srv/cpdi/cache/lance/
/srv/cpdi/work/spool/
```

Bulk and immutable artifacts use Hetzner Object Storage prefixes defined in `ARCHITECTURE.md`. Container layers are never treated as persistent storage.

## 4. Repository target

```text
.
├── AGENTS.md
├── pyproject.toml
├── uv.lock
├── apps/
│   ├── api/
│   ├── dagster/
│   └── web-contract/
├── packages/
│   ├── cpdi-contracts/
│   ├── cpdi-config/
│   ├── cpdi-object-store/
│   ├── cpdi-catalog-state/
│   ├── cpdi-app-state/
│   ├── cpdi-lakehouse/
│   ├── cpdi-ingest/
│   ├── cpdi-parsers/
│   ├── cpdi-source-socrata/
│   ├── cpdi-source-nada/
│   ├── cpdi-source-arcgis/
│   ├── cpdi-source-web/
│   ├── cpdi-quality/
│   ├── cpdi-geography/
│   ├── cpdi-metrics/
│   ├── cpdi-search/
│   ├── cpdi-query/
│   ├── cpdi-reports/
│   ├── cpdi-agent/
│   └── cpdi-observability/
├── contracts/
│   ├── jsonschema/
│   └── arrow/
├── migrations/
│   ├── app/
│   ├── catalog/
│   └── ducklake/
├── fixtures/
├── ops/
├── scripts/
├── tests/
│   ├── foundation/
│   └── e2e/
├── agent_tasks/
│   ├── assigned/
│   ├── contract_changes/
│   └── handoffs/
├── artifacts/verification/packages/
└── releases/
```

## 5. Source-of-truth and freeze order

Implementation begins only after the following freeze order. A later item may not redefine an earlier item.

| Order | Artifact | Owner | Frozen content |
|---:|---|---|---|
| 1 | `ARCHITECTURE.md` | architecture owner | component roles, process topology, state ownership, trust zones |
| 2 | `DATA_MODEL.md` | data-model owner | logical entities, physical placement, keys, lineage columns |
| 3 | `PACKAGE_CONTRACTS.md` | contract owner | package graph, path ownership, dependencies, allowed state/network, verification rules |
| 4 | `PUBLIC_INTERFACES.md` | contract owner | exact Python protocols, method semantics, HTTP routes, Dagster names, process contracts, test-adapter ownership |
| 5 | `INTERFACE_DTOS.md` | P01 | exact protocol-neutral DTO fields referenced by public interfaces |
| 6 | generated schemas | P01 | JSON Schema and Arrow schema snapshots |
| 7 | migration baselines | P04/P05/P06 | SQLite and DuckLake persistence contracts |
| 8 | OpenAPI snapshot | P20 | public HTTP contract generated from the frozen route/DTO contracts |
| 9 | Dagster graph snapshot | P21 | frozen orchestration names, dependencies, partitions, pools |
| 10 | Compose/Nginx manifests | P22 | runtime topology and ports |
| 11 | release evidence manifest | P23/P25 | exact inputs and verification outputs |

An implementation agent may propose a change to a frozen layer but may not silently edit around it.

## 6. Program gates (`PG*`)

| Gate | Required evidence | Blocks |
|---|---|---|
| PG0 — Specification coherent | no forbidden stack references; package DAG acyclic; all mutable stores have one writer | all code |
| PG1 — Workspace operational | P00 verification; Python/uv/Ruff/pytest baseline; boundary checker fails negative fixture | package implementation |
| PG2 — Contracts frozen | `PUBLIC_INTERFACES.md` and `INTERFACE_DTOS.md` resolved; P01 schemas generated and hashed; compatibility/signature fixtures pass | packages P02–P25 |
| PG3 — Persistence primitives ready | P02–P06 verification passes; empty and upgrade migrations pass | ingestion/domain work |
| PG4 — Raw-to-bronze slice | P07/P08 plus one recorded fixture preserve raw, parse, and commit | all source adapters |
| PG5 — Source lanes ready | P09–P12 package evidence passes; no live network needed by default | orchestration integration |
| PG6 — Query/search/report core ready | P13–P18 pass adversarial and deterministic fixtures | API/agent release |
| PG7 — Application core ready | P19/P20 contract and safety tests pass; OpenAPI snapshot frozen | deployment integration |
| PG8 — Runtime ready | P21–P24 pass graph/config/port/reboot/client checks | end-to-end release |
| PG9 — Release candidate | P25 vertical slices and all P0 acceptance tests pass | deployment |
| PG10 — Edge activation | direct-mode soak evidence and origin-hardening checks pass | Cloudflare cutover |

No gate is passed by a verbal statement. Each gate has checked-in or release-bundle evidence.

## 7. Parallel execution model

### 7.1 Worktree and branch unit

One agent receives one package task at a time. The default branch name is:

```text
agent/<package-id>/<task-id>-<slug>
```

The agent receives a dedicated worktree and may edit only its package-owned paths. The integration agent applies approved shared-file changes separately.

### 7.2 Task packet

Every task file under `agent_tasks/assigned/` contains:

```yaml
task_id: P07-T04
package_id: P07
objective: Implement immutable raw preservation transaction
base_commit: <sha>
contract_version: "1.0"
allowed_paths:
  - packages/cpdi-ingest/**
required_inputs:
  - contracts/jsonschema/raw-artifact-manifest-1.0.json
required_outputs:
  - RawPreservationService
  - tests/unit/test_raw_preservation.py
verification:
  - uv run pytest packages/cpdi-ingest -q
  - uv run python scripts/verify_package.py P07
forbidden:
  - edit uv.lock
  - edit cpdi-contracts
  - open a new state database
  - add a direct S3 client
```

An agent that cannot complete within the packet creates a handoff or contract proposal; it does not broaden scope.

### 7.3 Merge order

Within a dependency layer, packages may merge independently after their own verification. Downstream packages rebase on the merged dependency commit. The integration agent merges in topological order and updates `uv.lock` once per integration batch.

### 7.4 Conflict prevention

- No two active tasks own the same path glob.
- Generated files have one generator and are never manually edited.
- Schema changes are isolated from implementation changes.
- Migration filenames include package ID and monotonic sequence.
- API router composition is a P20 task and Dagster `Definitions` composition is a P21 task; P25 verifies both. Root workspace membership is P00-owned, while P25 alone updates the lockfile during integration.
- Each package exports a fake/in-memory adapter so downstream agents can implement before production adapters are merged.

## 8. Execution waves

### Wave 0 — Repository and contract foundation

**Packages:** P00, then P01.

**Start gate:** PG0.

**Parallelism:** P00 is first. Once the workspace skeleton and package descriptor schema exist, P01 can start. No other production package starts before the first P01 contract snapshot.

**Outputs:**

- `uv` workspace;
- root Ruff and pytest configuration;
- package boundary checker;
- package verification evidence writer;
- typed IDs, errors, evidence, source, storage, table, quality, search, query, report, agent, and API contracts;
- deterministic JSON Schema and Arrow exports.

**Exit gate:** PG1 and PG2.

### Wave 1 — Configuration and persistence primitives

**Packages:** P02, P03, P04, P05; P06 starts after P03.

**Parallelism:** P02 begins first. P03, P04, and P05 can proceed in parallel after settings contracts are stable. P06 begins when P03's object-store contract and test adapter are available.

**Outputs:**

- validated settings and redaction;
- local and Hetzner object-store adapters;
- `catalog.sqlite` repositories/migrations;
- `app.sqlite` repositories/migrations;
- DuckDB/DuckLake session, migration, Arrow registration, approved-view, spatial, and serialized-commit services.

**Exit gate:** PG3.

### Wave 2 — Generic ingestion and parsing

**Packages:** P07 and P08.

**Parallelism:** P07 and P08 proceed in parallel against P01/P03/P04/P06 fakes. Their integration task proves one raw-to-bronze fixture.

**Outputs:**

- host policies, bounded HTTP streaming, retries, redirects, content classification, immutable raw preservation, checkpoint reconciliation;
- parser dispatch, archive safety, delimited/JSON/XLSX/Parquet/XML/HTML/geospatial parsing, Arrow batch output;
- selective `dlt` adapter that emits the same contracts as the plain ingestion path.

**Exit gate:** PG4.

### Wave 3 — Source adapters

**Packages:** P09, P10, P11, P12.

**Parallelism:** four independent agents may implement the source packages simultaneously. Each uses only the P07 connector protocol and P08 parser contracts.

**Outputs:**

- Socrata inventory/view/export/checkpoint/replacement behavior;
- DANE ANDA/NADA study/DDI/package/access behavior;
- ArcGIS/OGC directory/layer/pagination/geometry behavior;
- DANE web/file/federated-link discovery behavior.

**Exit gate:** PG5.

### Wave 4 — Quality, geography, metrics, search, and safe query

**Packages:** P13, P14, P15, P16, P17.

**Parallelism:** P13, P16, and P17 can begin together. P14 follows P13; P15 follows P13 and P14.

**Outputs:**

- source assertions, anomaly detection, quarantine, review projections;
- versioned geography and geometry normalization;
- approved metrics and gold/profile views;
- canonical document chunks and atomic Lance snapshot publishing;
- SQLGlot policy engine and restricted DuckDB query executor.

**Exit gate:** PG6 prerequisites for P18.

### Wave 5 — Reports, agent, and API

**Packages:** P18, P19, P20.

**Parallelism:** P18 starts when P17 and app-state report contracts exist. P19 starts when P04/P05 catalog and audit-state services, P15 metrics, and P16–P18 search/query/report services are stable. P20 route modules can be built against fakes while P19 finishes, but the application composition task waits for all dependencies.

**Outputs:**

- deterministic report input, claim verification, HTML/PDF rendering, immutable artifacts;
- constrained Agents SDK runtime and six typed tools;
- FastAPI routes, auth, tenancy, errors, pagination, idempotency, health, OpenAPI snapshot.

**Exit gate:** PG6 and PG7.

### Wave 6 — Orchestration, operations, observability, frontend contract

**Packages:** P21, P22, P23, P24.

**Parallelism:** P21 and P24 start after P20's public contracts. P22 starts with stable process/health contracts. P23 consumes the runtime outputs and can develop logging/evidence helpers in parallel.

**Outputs:**

- Dagster assets, jobs, schedules, sensors, partitions, resources, pools, run tags, backfills;
- container images, Compose, Nginx modes, systemd, Tailscale and firewall runbooks, enabled Litestream replication and restore-drill tooling;
- structured logs, health aggregation, release evidence;
- Vercel client/OpenAPI compatibility and CORS fixtures.

**Exit gate:** PG8.

### Wave 7 — Release integration

**Package:** P25 only.

**Parallelism:** vertical-slice tests may be authored independently under non-overlapping P25 task files, but one P25 integration owner controls lock/release assembly and verifies, without editing, router/definition outputs owned by P20/P21.

**Outputs:**

- merged lock and package registrations;
- migrations from empty and prior fixture;
- Compose integration;
- five required vertical slices;
- complete acceptance-test evidence;
- checksummed release bundle.

**Exit gate:** PG9, followed by PG10 when Cloudflare is activated.

## 9. Granular package task ledger

### P00 — Repository foundation

| Task | Implementation output | Independent verification |
|---|---|---|
| P00-T01 | Create Python 3.12 `uv` workspace, root package discovery, and frozen dependency policy. | `uv run python scripts/verify_package.py P00` |
| P00-T02 | Configure Ruff format/lint rules and fail-on-warning CI commands. | `uv run python scripts/verify_package.py P00` |
| P00-T03 | Configure pytest markers, strict marker validation, warning policy, and deterministic test paths. | `uv run python scripts/verify_package.py P00` |
| P00-T04 | Define and validate `package.toml` schema. | `uv run python scripts/verify_package.py P00` |
| P00-T05 | Implement package dependency DAG and cycle detection. | `uv run python scripts/verify_package.py P00` |
| P00-T06 | Implement AST-based undeclared/private/forbidden import checks. | `uv run python scripts/verify_package.py P00` |
| P00-T07 | Implement owned-path verification against git diff. | `uv run python scripts/verify_package.py P00` |
| P00-T08 | Implement package verification runner and evidence JSON export. | `uv run python scripts/verify_package.py P00` |
| P00-T09 | Create negative fixtures proving cycle, private import, and path violations fail. | `uv run python scripts/verify_package.py P00` |
| P00-T10 | Create root developer commands and seed `AGENTS.md`. | `uv run python scripts/verify_package.py P00` |

**Package handoff:** public API list, contract/schema hashes, migration hashes if any, fixture hashes, verification JSON, known limitations, and exact downstream unblock statement.

### P01 — Shared contracts

| Task | Implementation output | Independent verification |
|---|---|---|
| P01-T01 | Implement typed IDs, canonical JSON, hashes, UTC time helpers, and contract-version handling. | `uv run python scripts/verify_package.py P01` |
| P01-T02 | Implement stable error and evidence-reference envelopes. | `uv run python scripts/verify_package.py P01` |
| P01-T03 | Implement source, host-policy, discovery, fetch, HTTP, raw-object, and manifest models. | `uv run python scripts/verify_package.py P01` |
| P01-T04 | Implement parser, table, Arrow schema, parse-summary, and lake-commit models. | `uv run python scripts/verify_package.py P01` |
| P01-T05 | Implement quality, geography, metric, search, SQL-query, report, agent, and all `INTERFACE_DTOS.md` models. | `uv run python scripts/verify_package.py P01` |
| P01-T06 | Implement public API request/response models and cursor/error primitives. | `uv run python scripts/verify_package.py P01` |
| P01-T07 | Export deterministic Pydantic JSON Schemas. | `uv run python scripts/verify_package.py P01` |
| P01-T08 | Export deterministic PyArrow schemas and hashes. | `uv run python scripts/verify_package.py P01` |
| P01-T09 | Create golden serialization and compatibility fixtures. | `uv run python scripts/verify_package.py P01` |
| P01-T10 | Freeze contract version 1.0, publish dependency-consumption examples, and prove every `PUBLIC_INTERFACES.md` type resolves to one P01 definition. | `uv run python scripts/verify_package.py P01` |

**Package handoff:** public API list, contract/schema hashes, migration hashes if any, fixture hashes, verification JSON, known limitations, and exact downstream unblock statement.

### P02 — Configuration and secrets

| Task | Implementation output | Independent verification |
|---|---|---|
| P02-T01 | Define immutable common, API, Dagster, storage, query, agent, and edge settings. | `uv run python scripts/verify_package.py P02` |
| P02-T02 | Implement one settings loader per process profile; prohibit direct environment reads elsewhere. | `uv run python scripts/verify_package.py P02` |
| P02-T03 | Implement secret-file and environment-reference loading with redacted values. | `uv run python scripts/verify_package.py P02` |
| P02-T04 | Validate absolute host/container paths, URLs, ports, CORS, object prefixes, and launch mode. | `uv run python scripts/verify_package.py P02` |
| P02-T05 | Refuse production defaults, wildcard CORS, public admin listener, and missing key material. | `uv run python scripts/verify_package.py P02` |
| P02-T06 | Record `LITESTREAM_ENABLED` as an explicit launch-state field and require it in production. | `uv run python scripts/verify_package.py P02` |
| P02-T07 | Create example settings with placeholders only. | `uv run python scripts/verify_package.py P02` |
| P02-T08 | Test log/exception/snapshot redaction corpus. | `uv run python scripts/verify_package.py P02` |

**Package handoff:** public API list, contract/schema hashes, migration hashes if any, fixture hashes, verification JSON, known limitations, and exact downstream unblock statement.

### P03 — Object storage

| Task | Implementation output | Independent verification |
|---|---|---|
| P03-T01 | Implement normalized `ObjectKey`, metadata, stat, reference, and immutable-write semantics. | `uv run python scripts/verify_package.py P03` |
| P03-T02 | Implement `LocalFilesystemObjectStore` and shared adapter contract suite. | `uv run python scripts/verify_package.py P03` |
| P03-T03 | Implement production PyArrow S3-compatible adapter with configured endpoint/region/bucket. | `uv run python scripts/verify_package.py P03` |
| P03-T04 | Stream upload/download without loading full objects into memory. | `uv run python scripts/verify_package.py P03` |
| P03-T05 | Verify SHA-256 and byte size before finalizing object references. | `uv run python scripts/verify_package.py P03` |
| P03-T06 | Reject overwrite when bytes differ; make identical replay idempotent. | `uv run python scripts/verify_package.py P03` |
| P03-T07 | Implement bounded prefix listing and staging cleanup. | `uv run python scripts/verify_package.py P03` |
| P03-T08 | Add optional bounded Hetzner capability probe for put, head/stat, range read, ordered prefix list, multipart upload, identical replay, conflicting overwrite rejection, and staging delete; never default CI. | `uv run python scripts/verify_package.py P03` |

**Package handoff:** public API list, contract/schema hashes, migration hashes if any, fixture hashes, verification JSON, known limitations, and exact downstream unblock statement.

### P04 — Catalog state

| Task | Implementation output | Independent verification |
|---|---|---|
| P04-T01 | Implement catalog SQLite connection policy, pragmas, transaction scope, and migration runner. | `uv run python scripts/verify_package.py P04` |
| P04-T02 | Create registry/source/asset/distribution/scan/revision/checkpoint tables. | `uv run python scripts/verify_package.py P04` |
| P04-T03 | Create assertion, quality, materialization, search-index, and catalog-event tables. | `uv run python scripts/verify_package.py P04` |
| P04-T04 | Implement repositories without exposing connections or SQL cursors. | `uv run python scripts/verify_package.py P04` |
| P04-T05 | Require idempotency keys or optimistic versions on mutable writes. | `uv run python scripts/verify_package.py P04` |
| P04-T06 | Implement append-only events/assertions and current-state projections. | `uv run python scripts/verify_package.py P04` |
| P04-T07 | Implement read-only repository mode for FastAPI. | `uv run python scripts/verify_package.py P04` |
| P04-T08 | Test empty/upgraded migrations, rollback, integrity, and single-writer behavior. | `uv run python scripts/verify_package.py P04` |

**Package handoff:** public API list, contract/schema hashes, migration hashes if any, fixture hashes, verification JSON, known limitations, and exact downstream unblock statement.

### P05 — Application state

| Task | Implementation output | Independent verification |
|---|---|---|
| P05-T01 | Implement app SQLite connection policy and migration runner integration. | `uv run python scripts/verify_package.py P05` |
| P05-T02 | Create principal, membership, role, permission, API-client, and verifier tables. | `uv run python scripts/verify_package.py P05` |
| P05-T03 | Create case, note, watchlist, report request, agent run/tool call, and audit tables. | `uv run python scripts/verify_package.py P05` |
| P05-T04 | Implement authorization as a service independent of FastAPI. | `uv run python scripts/verify_package.py P05` |
| P05-T05 | Enforce tenant ID and principal context on every tenant-scoped method. | `uv run python scripts/verify_package.py P05` |
| P05-T06 | Implement salted/peppered verifier storage without plaintext tokens. | `uv run python scripts/verify_package.py P05` |
| P05-T07 | Implement append-only application audit chain, idempotent mutation requests, and the read-only `PendingReportRequestService` facade. | `uv run python scripts/verify_package.py P05` |
| P05-T08 | Test cross-tenant denial, role matrix, transaction rollback, and `synchronous=FULL`. | `uv run python scripts/verify_package.py P05` |

**Package handoff:** public API list, contract/schema hashes, migration hashes if any, fixture hashes, verification JSON, known limitations, and exact downstream unblock statement.

### P06 — DuckDB and DuckLake runtime

| Task | Implementation output | Independent verification |
|---|---|---|
| P06-T01 | Build pinned DuckDB image/runtime with required DuckLake and spatial extensions available offline. | `uv run python scripts/verify_package.py P06` |
| P06-T02 | Implement SQLite-catalog DuckLake attach and object-storage data-path configuration. | `uv run python scripts/verify_package.py P06` |
| P06-T03 | Implement separate reader and writer factories with explicit process ownership. | `uv run python scripts/verify_package.py P06` |
| P06-T04 | Implement global writer lock and serialized migration/commit service. | `uv run python scripts/verify_package.py P06` |
| P06-T05 | Implement Arrow registration and streaming/chunked table commit. | `uv run python scripts/verify_package.py P06` |
| P06-T06 | Implement schema compatibility and idempotent commit-key checks. | `uv run python scripts/verify_package.py P06` |
| P06-T07 | Implement approved-view registry and read-only analytical sessions. | `uv run python scripts/verify_package.py P06` |
| P06-T08 | Implement spatial normalization/GeoParquet round-trip helpers. | `uv run python scripts/verify_package.py P06` |
| P06-T09 | Test failed commits, concurrent writers, snapshot readability, extension restrictions, and an optional fresh-process DuckLake round trip against the real Hetzner data path. | `uv run python scripts/verify_package.py P06` |

**Package handoff:** public API list, contract/schema hashes, migration hashes if any, fixture hashes, verification JSON, known limitations, and exact downstream unblock statement.

### P07 — Ingestion runtime

| Task | Implementation output | Independent verification |
|---|---|---|
| P07-T01 | Implement source/host policy registry and request-plan validation. | `uv run python scripts/verify_package.py P07` |
| P07-T02 | Implement managed async HTTP client, timeouts, user agent, and per-host budgets. | `uv run python scripts/verify_package.py P07` |
| P07-T03 | Implement deterministic retry/backoff classification for transient failures and 429 responses. | `uv run python scripts/verify_package.py P07` |
| P07-T04 | Implement redirect validation on every hop. | `uv run python scripts/verify_package.py P07` |
| P07-T05 | Stream response to bounded spool while calculating hash and size. | `uv run python scripts/verify_package.py P07` |
| P07-T06 | Commit raw object, manifest, HTTP observation, and revision in the required order. | `uv run python scripts/verify_package.py P07` |
| P07-T07 | Implement checkpoint advance only after successful durable commit. | `uv run python scripts/verify_package.py P07` |
| P07-T08 | Implement orphan object/revision reconciliation. | `uv run python scripts/verify_package.py P07` |
| P07-T09 | Implement selective `dlt` adapter behind the same output contracts. | `uv run python scripts/verify_package.py P07` |
| P07-T10 | Create recorded fixtures for success, timeout, partial body, mismatch, oversize, redirect, and 429. | `uv run python scripts/verify_package.py P07` |

**Package handoff:** public API list, contract/schema hashes, migration hashes if any, fixture hashes, verification JSON, known limitations, and exact downstream unblock statement.

### P08 — Parser runtime

| Task | Implementation output | Independent verification |
|---|---|---|
| P08-T01 | Implement parser registry and content/extension/sniff-based dispatch. | `uv run python scripts/verify_package.py P08` |
| P08-T02 | Implement deterministic column-name normalization with collision mapping. | `uv run python scripts/verify_package.py P08` |
| P08-T03 | Implement delimited text and JSON/NDJSON parsers using Polars/PyArrow. | `uv run python scripts/verify_package.py P08` |
| P08-T04 | Implement spreadsheet parser with explicit sheet inventory and formula/value behavior. | `uv run python scripts/verify_package.py P08` |
| P08-T05 | Implement Parquet schema-preserving reader. | `uv run python scripts/verify_package.py P08` |
| P08-T06 | Implement safe archive inventory/extraction with traversal, bomb, depth, count, and size limits. | `uv run python scripts/verify_package.py P08` |
| P08-T07 | Implement XML/DDI and HTML/text document extraction contracts. | `uv run python scripts/verify_package.py P08` |
| P08-T08 | Implement GeoJSON/ArcGIS feature parser and spatial file handoff. | `uv run python scripts/verify_package.py P08` |
| P08-T09 | Emit bounded Arrow batches, parse summary, warnings, and rejected-record artifacts. | `uv run python scripts/verify_package.py P08` |
| P08-T10 | Create golden fixtures for encoding, malformed rows, schema drift, archives, and geometry. | `uv run python scripts/verify_package.py P08` |

**Package handoff:** public API list, contract/schema hashes, migration hashes if any, fixture hashes, verification JSON, known limitations, and exact downstream unblock statement.

### P09 — Socrata source package

| Task | Implementation output | Independent verification |
|---|---|---|
| P09-T01 | Implement national inventory discovery and view metadata normalization. | `uv run python scripts/verify_package.py P09` |
| P09-T02 | Classify native datasets, derived views, files, stories, maps, and external links. | `uv run python scripts/verify_package.py P09` |
| P09-T03 | Implement SODA 3 export/query planning and SODA 2 fallback planning. | `uv run python scripts/verify_package.py P09` |
| P09-T04 | Implement deterministic pagination/order and row identity policy. | `uv run python scripts/verify_package.py P09` |
| P09-T05 | Implement system-field handling and source schema capture. | `uv run python scripts/verify_package.py P09` |
| P09-T06 | Implement incremental checkpoint and overlap-window planning. | `uv run python scripts/verify_package.py P09` |
| P09-T07 | Detect full replacement and force a new snapshot without deleting prior revision. | `uv run python scripts/verify_package.py P09` |
| P09-T08 | Create recorded catalog, schema, pagination, rate-limit, deletion, and replacement fixtures. | `uv run python scripts/verify_package.py P09` |

**Package handoff:** public API list, contract/schema hashes, migration hashes if any, fixture hashes, verification JSON, known limitations, and exact downstream unblock statement.

### P10 — DANE ANDA/NADA source package

| Task | Implementation output | Independent verification |
|---|---|---|
| P10-T01 | Enumerate catalog collections and study records without assuming one HTML layout. | `uv run python scripts/verify_package.py P10` |
| P10-T02 | Discover JSON, DDI/XML, Dublin Core, methodology, questionnaire, dictionary, and data links. | `uv run python scripts/verify_package.py P10` |
| P10-T03 | Normalize study metadata while preserving literal source values. | `uv run python scripts/verify_package.py P10` |
| P10-T04 | Inventory package/archive contents before extracting permitted members. | `uv run python scripts/verify_package.py P10` |
| P10-T05 | Map variables, labels, universes, concepts, and missing-value definitions. | `uv run python scripts/verify_package.py P10` |
| P10-T06 | Classify public, registered, licensed, controlled, restricted, and metadata-only access. | `uv run python scripts/verify_package.py P10` |
| P10-T07 | Prevent restricted or unknown data bytes from entering open lake zones. | `uv run python scripts/verify_package.py P10` |
| P10-T08 | Create recorded study, DDI, package, contradiction, and access-condition fixtures. | `uv run python scripts/verify_package.py P10` |

**Package handoff:** public API list, contract/schema hashes, migration hashes if any, fixture hashes, verification JSON, known limitations, and exact downstream unblock statement.

### P11 — ArcGIS and OGC source package

| Task | Implementation output | Independent verification |
|---|---|---|
| P11-T01 | Recursively enumerate ArcGIS folders, services, layers, and tables. | `uv run python scripts/verify_package.py P11` |
| P11-T02 | Capture layer fields, capabilities, object-ID field, record limits, extent, and CRS. | `uv run python scripts/verify_package.py P11` |
| P11-T03 | Implement object-ID and offset pagination strategies with completeness reconciliation. | `uv run python scripts/verify_package.py P11` |
| P11-T04 | Implement adaptive batch reduction for server limits and transient failures. | `uv run python scripts/verify_package.py P11` |
| P11-T05 | Preserve raw feature payloads before geometry normalization. | `uv run python scripts/verify_package.py P11` |
| P11-T06 | Normalize geometry to approved CRS, retain source CRS, and quarantine invalid features. | `uv run python scripts/verify_package.py P11` |
| P11-T07 | Implement OGC capabilities/distribution planning where advertised. | `uv run python scripts/verify_package.py P11` |
| P11-T08 | Create fixtures for truncation, unstable order, no object ID, invalid geometry, and service errors. | `uv run python scripts/verify_package.py P11` |

**Package handoff:** public API list, contract/schema hashes, migration hashes if any, fixture hashes, verification JSON, known limitations, and exact downstream unblock statement.

### P12 — DANE web and federated source package

| Task | Implementation output | Independent verification |
|---|---|---|
| P12-T01 | Implement bounded HTML discovery for approved DANE roots. | `uv run python scripts/verify_package.py P12` |
| P12-T02 | Canonicalize links and separate page, attachment, application, dashboard, and external-resource records. | `uv run python scripts/verify_package.py P12` |
| P12-T03 | Capture page-level evidence and attachment metadata without executing browser automation by default. | `uv run python scripts/verify_package.py P12` |
| P12-T04 | Classify CSV/XLSX/ZIP/JSON/XML/PDF and other supported attachments for downstream parsing. | `uv run python scripts/verify_package.py P12` |
| P12-T05 | Resolve federated links while preserving the national-portal relationship and authoritative host. | `uv run python scripts/verify_package.py P12` |
| P12-T06 | Catalog interactive-only or unsupported applications with an explicit reason. | `uv run python scripts/verify_package.py P12` |
| P12-T07 | Implement crawl scope, depth, host, duplicate, and request-budget enforcement. | `uv run python scripts/verify_package.py P12` |
| P12-T08 | Create fixtures for redirect, duplicate URL, changed attachment, broken link, and external host. | `uv run python scripts/verify_package.py P12` |

**Package handoff:** public API list, contract/schema hashes, migration hashes if any, fixture hashes, verification JSON, known limitations, and exact downstream unblock statement.

### P13 — Assertions and quality

| Task | Implementation output | Independent verification |
|---|---|---|
| P13-T01 | Implement immutable source/derived/reviewed assertion creation. | `uv run python scripts/verify_package.py P13` |
| P13-T02 | Implement deterministic preferred-assertion selection with selected assertion ID and reason. | `uv run python scripts/verify_package.py P13` |
| P13-T03 | Implement quality rule registry, scoped execution, result, and anomaly creation. | `uv run python scripts/verify_package.py P13` |
| P13-T04 | Implement severity, quarantine, blocking, exception, and review state transitions. | `uv run python scripts/verify_package.py P13` |
| P13-T05 | Implement metadata contradiction, schema drift, row count, uniqueness, null, domain, and freshness rules. | `uv run python scripts/verify_package.py P13` |
| P13-T06 | Ensure corrections create new assertions/decisions rather than source-value updates. | `uv run python scripts/verify_package.py P13` |
| P13-T07 | Publish quality summaries and current projections through approved views. | `uv run python scripts/verify_package.py P13` |
| P13-T08 | Create golden anomaly/review/replay/idempotency fixtures. | `uv run python scripts/verify_package.py P13` |

**Package handoff:** public API list, contract/schema hashes, migration hashes if any, fixture hashes, verification JSON, known limitations, and exact downstream unblock statement.

### P14 — Geography

| Task | Implementation output | Independent verification |
|---|---|---|
| P14-T01 | Implement geography unit/version/identifier repositories over lake/catalog contracts. | `uv run python scripts/verify_package.py P14` |
| P14-T02 | Load versioned DIVIPOLA and boundary reference datasets. | `uv run python scripts/verify_package.py P14` |
| P14-T03 | Implement exact-code, date-aware crosswalk resolution before any name matching. | `uv run python scripts/verify_package.py P14` |
| P14-T04 | Implement bounded normalized-name candidate matching with confidence and review status. | `uv run python scripts/verify_package.py P14` |
| P14-T05 | Implement CRS transformation, geometry validity, repair recording, and area checks. | `uv run python scripts/verify_package.py P14` |
| P14-T06 | Publish approved GeoParquet and DuckLake geography views. | `uv run python scripts/verify_package.py P14` |
| P14-T07 | Preserve historical territorial versions and non-comparability warnings. | `uv run python scripts/verify_package.py P14` |
| P14-T08 | Create fixtures for reused codes, boundary changes, invalid geometry, and ambiguous names. | `uv run python scripts/verify_package.py P14` |

**Package handoff:** public API list, contract/schema hashes, migration hashes if any, fixture hashes, verification JSON, known limitations, and exact downstream unblock statement.

### P15 — Metrics and curated models

| Task | Implementation output | Independent verification |
|---|---|---|
| P15-T01 | Implement metric definition/version/query-artifact contracts and approval states. | `uv run python scripts/verify_package.py P15` |
| P15-T02 | Create approved silver-to-gold transformations as versioned SQL/Python assets. | `uv run python scripts/verify_package.py P15` |
| P15-T03 | Implement metric execution with pinned source revisions and deterministic parameters. | `uv run python scripts/verify_package.py P15` |
| P15-T04 | Persist metric observations with provenance, result hash, and quality status. | `uv run python scripts/verify_package.py P15` |
| P15-T05 | Create catalog, territorial, organization, and quality profile views. | `uv run python scripts/verify_package.py P15` |
| P15-T06 | Implement comparability groups, period semantics, units, and suppression rules. | `uv run python scripts/verify_package.py P15` |
| P15-T07 | Create golden metric/profile fixtures and independent recomputation tests. | `uv run python scripts/verify_package.py P15` |
| P15-T08 | Register only approved views for P17 query access. | `uv run python scripts/verify_package.py P15` |

**Package handoff:** public API list, contract/schema hashes, migration hashes if any, fixture hashes, verification JSON, known limitations, and exact downstream unblock statement.

### P16 — Lance document search

| Task | Implementation output | Independent verification |
|---|---|---|
| P16-T01 | Implement canonical document-chunk projection from approved source revisions. | `uv run python scripts/verify_package.py P16` |
| P16-T02 | Implement deterministic text normalization, chunk IDs, offsets, and evidence references. | `uv run python scripts/verify_package.py P16` |
| P16-T03 | Implement embedding provider interface and deterministic fake provider. | `uv run python scripts/verify_package.py P16` |
| P16-T04 | Build the Lance dataset in a run-scoped local version directory; never write a live remote search tree. | `uv run python scripts/verify_package.py P16` |
| P16-T05 | Build full-text/vector indexes, create deterministic `snapshot.tar.zst`, and persist `manifest.json` with archive/schema/source hashes. | `uv run python scripts/verify_package.py P16` |
| P16-T06 | Validate row counts, schema/evidence/sample queries, upload archive+manifest, then download and hash-verify before publish. | `uv run python scripts/verify_package.py P16` |
| P16-T07 | Atomically move the catalog current pointer after successful validation. | `uv run python scripts/verify_package.py P16` |
| P16-T08 | Implement read-only search service with tenant/access filters before ranking. | `uv run python scripts/verify_package.py P16` |
| P16-T09 | Implement stale-snapshot fallback, deterministic archive restore into the local cache, and complete rebuild. | `uv run python scripts/verify_package.py P16` |
| P16-T10 | Create lexical/vector/hybrid/filter/corruption fixtures. | `uv run python scripts/verify_package.py P16` |

**Package handoff:** public API list, contract/schema hashes, migration hashes if any, fixture hashes, verification JSON, known limitations, and exact downstream unblock statement.

### P17 — SQL safety and query service

| Task | Implementation output | Independent verification |
|---|---|---|
| P17-T01 | Define allowlisted dialect, statements, views, functions, columns, and parameter types. | `uv run python scripts/verify_package.py P17` |
| P17-T02 | Parse one statement with SQLGlot and reject parser ambiguity/errors. | `uv run python scripts/verify_package.py P17` |
| P17-T03 | Reject writes, DDL, attach/install/load/copy/pragma, file readers, secrets, external scans, and disallowed functions. | `uv run python scripts/verify_package.py P17` |
| P17-T04 | Resolve all referenced relations against the approved-view registry. | `uv run python scripts/verify_package.py P17` |
| P17-T05 | Normalize SQL and generate deterministic query hash. | `uv run python scripts/verify_package.py P17` |
| P17-T06 | Inject/enforce row limit and bind typed parameters separately from SQL. | `uv run python scripts/verify_package.py P17` |
| P17-T07 | Execute through restricted read-only DuckDB connection with memory/thread/temp/output limits. | `uv run python scripts/verify_package.py P17` |
| P17-T08 | Implement timeout/cancellation, row truncation, byte truncation, Arrow/JSON result serialization, and audit sink. | `uv run python scripts/verify_package.py P17` |
| P17-T09 | Create adversarial bypass corpus and defense-in-depth external-access test. | `uv run python scripts/verify_package.py P17` |

**Package handoff:** public API list, contract/schema hashes, migration hashes if any, fixture hashes, verification JSON, known limitations, and exact downstream unblock statement.

### P18 — Deterministic reporting

| Task | Implementation output | Independent verification |
|---|---|---|
| P18-T01 | Define versioned report templates and strict input schemas. | `uv run python scripts/verify_package.py P18` |
| P18-T02 | Implement report input builder using approved query/evidence services only. | `uv run python scripts/verify_package.py P18` |
| P18-T03 | Implement claim verifier for source, query, metric, and artifact evidence. | `uv run python scripts/verify_package.py P18` |
| P18-T04 | Render Jinja2 with `StrictUndefined`, autoescape, and no runtime network/data access. | `uv run python scripts/verify_package.py P18` |
| P18-T05 | Bundle pinned local CSS/fonts/images required by WeasyPrint without exposing font artifacts separately. | `uv run python scripts/verify_package.py P18` |
| P18-T06 | Render PDF in a bounded worker and capture renderer diagnostics. | `uv run python scripts/verify_package.py P18` |
| P18-T07 | Store input, canonical HTML, PDF, evidence manifest, and hashes immutably. | `uv run python scripts/verify_package.py P18` |
| P18-T08 | Implement report request/status integration through P05 services. | `uv run python scripts/verify_package.py P18` |
| P18-T09 | Create golden report, missing evidence, malicious template, and immutability fixtures. | `uv run python scripts/verify_package.py P18` |

**Package handoff:** public API list, contract/schema hashes, migration hashes if any, fixture hashes, verification JSON, known limitations, and exact downstream unblock statement.

### P19 — Agent runtime

| Task | Implementation output | Independent verification |
|---|---|---|
| P19-T01 | Define exactly six initial typed tools: `catalog_search`, `catalog_get_asset`, `document_search`, `metric_run`, `analytics_query`, and `report_prepare_draft`. | `uv run python scripts/verify_package.py P19` |
| P19-T02 | Implement tool adapters over P04/P15/P16/P17/P18 and an audit adapter over P05; no direct database/storage access. | `uv run python scripts/verify_package.py P19` |
| P19-T03 | Configure Agents SDK model, strict schemas, turn/tool/cost/time limits, trace context, and `trace_include_sensitive_data=False` on every run. | `uv run python scripts/verify_package.py P19` |
| P19-T04 | Implement input guardrails for access class, personal data, and prohibited use. | `uv run python scripts/verify_package.py P19` |
| P19-T05 | Implement output guardrails for unsupported numbers, citations, legal conclusions, and uncertainty. | `uv run python scripts/verify_package.py P19` |
| P19-T06 | Require final evidence IDs to be a subset of successful same-run tool evidence. | `uv run python scripts/verify_package.py P19` |
| P19-T07 | Persist redacted run/tool audit records through P05 protocol. | `uv run python scripts/verify_package.py P19` |
| P19-T08 | Implement deterministic fake model/tool tests and optional bounded live-model smoke. | `uv run python scripts/verify_package.py P19` |

**Package handoff:** public API list, contract/schema hashes, migration hashes if any, fixture hashes, verification JSON, known limitations, and exact downstream unblock statement.

### P20 — FastAPI application

| Task | Implementation output | Independent verification |
|---|---|---|
| P20-T01 | Create app factory, dependency container, lifespan, request ID, trace ID, and structured error middleware. | `uv run python scripts/verify_package.py P20` |
| P20-T02 | Implement authentication and authorization dependencies using P05 service. | `uv run python scripts/verify_package.py P20` |
| P20-T03 | Implement catalog, coverage, geography, entity, metric, search, query, report, case, anomaly, and agent route modules. | `uv run python scripts/verify_package.py P20` |
| P20-T04 | Implement cursor pagination, ETag, idempotency key, CORS, request-size, concurrency, and rate-limit boundaries. | `uv run python scripts/verify_package.py P20` |
| P20-T05 | Ensure route modules call services only and never open engines/stores directly. | `uv run python scripts/verify_package.py P20` |
| P20-T06 | Implement liveness/readiness with dependency-specific degraded states. | `uv run python scripts/verify_package.py P20` |
| P20-T07 | Create separate private internal callback app/listener for Dagster completion events. | `uv run python scripts/verify_package.py P20` |
| P20-T08 | Export deterministic OpenAPI snapshot and typed error examples. | `uv run python scripts/verify_package.py P20` |
| P20-T09 | Run auth/tenant/error/stream cancellation/concurrency contract suites. | `uv run python scripts/verify_package.py P20` |

**Package handoff:** public API list, contract/schema hashes, migration hashes if any, fixture hashes, verification JSON, known limitations, and exact downstream unblock statement.

### P21 — Dagster orchestration

| Task | Implementation output | Independent verification |
|---|---|---|
| P21-T01 | Define resources that instantiate package public services and fakes. | `uv run python scripts/verify_package.py P21` |
| P21-T02 | Generate source assets from source descriptors; keep connector logic outside asset bodies. | `uv run python scripts/verify_package.py P21` |
| P21-T03 | Define discover, fetch, preserve, parse, validate, commit, quality, geography, metric, search, and report assets. | `uv run python scripts/verify_package.py P21` |
| P21-T04 | Define schedules and sensors with durable cursors; make the report sensor consume only `PendingReportRequestService`, use deterministic run keys, and mutate report state only through signed callbacks. | `uv run python scripts/verify_package.py P21` |
| P21-T05 | Define source/date/asset partitions and bounded backfill selection. | `uv run python scripts/verify_package.py P21` |
| P21-T06 | Define all frozen concurrency pools plus run monitoring and 300-second cancelled-slot reclamation. | `uv run python scripts/verify_package.py P21` |
| P21-T07 | Define run tags, retry classification, cancellation behavior, canonical callback signing, replay handling, and bounded callback retries. | `uv run python scripts/verify_package.py P21` |
| P21-T08 | Export one deterministic `Definitions` object and graph snapshot. | `uv run python scripts/verify_package.py P21` |
| P21-T09 | Test representative jobs in-process with fake resources and no network/secrets. | `uv run python scripts/verify_package.py P21` |

**Package handoff:** public API list, contract/schema hashes, migration hashes if any, fixture hashes, verification JSON, known limitations, and exact downstream unblock statement.

### P22 — Runtime operations

| Task | Implementation output | Independent verification |
|---|---|---|
| P22-T01 | Build reproducible API/Dagster images with `uv sync --frozen`, non-root runtime user, and pinned system dependencies. | `uv run python scripts/verify_package.py P22` |
| P22-T02 | Create Compose services, named bind mounts, health checks, resource limits, and private networks. | `uv run python scripts/verify_package.py P22` |
| P22-T03 | Create host Nginx direct-mode configuration with TLS, proxy headers, request limits, and streaming timeouts. | `uv run python scripts/verify_package.py P22` |
| P22-T04 | Create Cloudflare-origin Nginx mode and inactive edge configuration. | `uv run python scripts/verify_package.py P22` |
| P22-T05 | Create systemd unit with boot ordering, restart behavior, and safe stop. | `uv run python scripts/verify_package.py P22` |
| P22-T06 | Create Tailscale administration, firewall, SSH, and Dagster access runbooks. | `uv run python scripts/verify_package.py P22` |
| P22-T07 | Create secret provisioning/rotation and state directory ownership procedures. | `uv run python scripts/verify_package.py P22` |
| P22-T08 | Create production Litestream replication for every mutable store plus an isolated restore/RPO-RTO drill. | `uv run python scripts/verify_package.py P22` |
| P22-T09 | Create deploy, rollback, reboot, disk-pressure, certificate, and edge-cutover runbooks. | `uv run python scripts/verify_package.py P22` |
| P22-T10 | Verify Compose, Nginx, systemd, health, and public/private port assertions. | `uv run python scripts/verify_package.py P22` |

**Package handoff:** public API list, contract/schema hashes, migration hashes if any, fixture hashes, verification JSON, known limitations, and exact downstream unblock statement.

### P23 — Observability and release evidence

| Task | Implementation output | Independent verification |
|---|---|---|
| P23-T01 | Implement structured logging context and mandatory fields. | `uv run python scripts/verify_package.py P23` |
| P23-T02 | Implement secret/personal-data redaction filters and regression corpus. | `uv run python scripts/verify_package.py P23` |
| P23-T03 | Implement health/readiness aggregator and operational status CLI. | `uv run python scripts/verify_package.py P23` |
| P23-T04 | Implement operational queries for coverage, freshness, failures, anomalies, writers, search snapshot, reports, and agent usage. | `uv run python scripts/verify_package.py P23` |
| P23-T05 | Define journald/Dagster/API failure-record and alert-routing policy. | `uv run python scripts/verify_package.py P23` |
| P23-T06 | Implement release-evidence manifest, file hashes, image digests, migration hashes, schema hashes, and configuration mode capture. | `uv run python scripts/verify_package.py P23` |
| P23-T07 | Record Cloudflare mode, Litestream state, and evidence-gated off-host recovery status in every release bundle. | `uv run python scripts/verify_package.py P23` |
| P23-T08 | Test deterministic release bundle generation and health truth table. | `uv run python scripts/verify_package.py P23` |

**Package handoff:** public API list, contract/schema hashes, migration hashes if any, fixture hashes, verification JSON, known limitations, and exact downstream unblock statement.

### P24 — Vercel web integration

| Task | Implementation output | Independent verification |
|---|---|---|
| P24-T01 | Pin the backend OpenAPI snapshot consumed by the frontend. | `uv run python scripts/verify_package.py P24` |
| P24-T02 | Define API origin variables for production and preview without storage/admin credentials. | `uv run python scripts/verify_package.py P24` |
| P24-T03 | Implement or generate a minimal typed client boundary. | `uv run python scripts/verify_package.py P24` |
| P24-T04 | Implement cursor, typed error, evidence-link, report-download, and agent-stream fixtures. | `uv run python scripts/verify_package.py P24` |
| P24-T05 | Define CORS matrix for production and preview origins. | `uv run python scripts/verify_package.py P24` |
| P24-T06 | Define browser authentication/token handling boundary. | `uv run python scripts/verify_package.py P24` |
| P24-T07 | Create compatibility check that fails on unapproved OpenAPI breaking change. | `uv run python scripts/verify_package.py P24` |
| P24-T08 | Document Cloudflare/API domain cutover without frontend code-path changes. | `uv run python scripts/verify_package.py P24` |

**Package handoff:** public API list, contract/schema hashes, migration hashes if any, fixture hashes, verification JSON, known limitations, and exact downstream unblock statement.

### P25 — End-to-end release integration

| Task | Implementation output | Independent verification |
|---|---|---|
| P25-T01 | Validate all package evidence files against the package DAG and current commit. | `uv run python scripts/verify_package.py P25` |
| P25-T02 | Verify approved shared-contract changes, P20 router composition, and P21 `Definitions`; return any defect to its owner instead of patching producer paths. | `uv run python scripts/verify_package.py P25` |
| P25-T03 | Update and freeze `uv.lock` once after integration batch. | `uv run python scripts/verify_package.py P25` |
| P25-T04 | Run all migrations from empty and previous-release fixtures. | `uv run python scripts/verify_package.py P25` |
| P25-T05 | Build images and start the complete Compose stack behind Nginx. | `uv run python scripts/verify_package.py P25` |
| P25-T06 | Run Socrata raw-to-report vertical slice. | `uv run python scripts/verify_package.py P25` |
| P25-T07 | Run NADA metadata-to-search vertical slice. | `uv run python scripts/verify_package.py P25` |
| P25-T08 | Run ArcGIS extraction-to-geography-profile vertical slice. | `uv run python scripts/verify_package.py P25` |
| P25-T09 | Run DANE web document-to-Lance-evidence vertical slice. | `uv run python scripts/verify_package.py P25` |
| P25-T10 | Run agent-to-safe-query-to-evidence answer vertical slice. | `uv run python scripts/verify_package.py P25` |
| P25-T11 | Execute all P0 acceptance gates, security corpus, and public/private port scan. | `uv run python scripts/verify_package.py P25` |
| P25-T12 | Build checksummed release bundle, deployment manifest, known-risk record, and rollback pointer. | `uv run python scripts/verify_package.py P25` |

**Package handoff:** public API list, contract/schema hashes, migration hashes if any, fixture hashes, verification JSON, known limitations, and exact downstream unblock statement.

## 10. Interface freeze matrix

The exact signatures and method semantics are in `PUBLIC_INTERFACES.md`; every named DTO must resolve once in `PACKAGE_CONTRACTS.md` or `INTERFACE_DTOS.md`. The matrix below assigns producer/consumer freeze evidence.

| Interface | Producer | Consumers | Freeze evidence | Breaking-change owner |
|---|---|---|---|---|
| IDs, errors, evidence | P01 | all packages | JSON Schema/golden fixture hashes | P01 + P25 |
| Source connector protocol | P01/P07 | P09–P12, P21 | protocol tests and fake connector | P01/P07 |
| Raw manifest/object reference | P01/P03/P07 | P04, P08, P21, P23 | schema hash and raw replay fixture | P01/P03/P07 |
| Arrow/table contract | P01/P08 | P06, P09–P15 | Arrow schema hash and batch fixture | P01/P08 |
| Lake reader/writer | P06 | P08, P13–P17, P21 | adapter contract suite | P06 |
| Catalog repositories | P04 | P07, P13, P14, P16, P20, P21 | repository protocol tests | P04 |
| App services | P05 | P18–P21 | authorization/state contract tests | P05 |
| Document search | P16 | P19, P20 | search request/result fixtures | P16 |
| Safe query | P17 | P18–P20 | adversarial corpus and result fixtures | P17 |
| Report build | P18 | P19–P21 | report schema/golden artifacts | P18 |
| Agent tools | P19 | P20 | strict tool schemas and fake-run fixtures | P19 |
| Public API | P20 | P24, users | OpenAPI snapshot | P20 + P25 |
| Signed internal report callbacks | P20 | P21 | callback DTO/signature/replay fixtures and route registry | P20 + P21 |
| Orchestration descriptor | source/domain packages | P21 | descriptor schema/graph snapshot | P21 |
| Process/health contract | P20/P21 | P22/P23 | Compose health and readiness truth table | P22/P23 |
| Release evidence | P23 | P25/operator | manifest schema and reproducibility test | P23/P25 |

A consumer may build against a fake adapter after the freeze evidence exists. It must not depend on a producer's private implementation or test helper.

## 11. Persistence implementation sequence

### 11.1 Object storage

1. Provision one private bucket.
2. Create one application access key with only required bucket permissions.
3. Reserve immutable and mutable-prefix responsibilities:
   - immutable: raw objects, manifests, release report artifacts;
   - versioned/rebuildable: DuckLake data, GeoParquet exports, Lance snapshots;
   - temporary: staging uploads with lifecycle/cleanup procedure.
4. Configure endpoint, region, bucket, and key through P02.
5. Prove local adapter contract.
6. Prove bounded live put/stat/read/delete under a test prefix.
7. Prove immutable overwrite rejection.
8. Record endpoint/bucket identifiers without credentials in release evidence.

### 11.2 SQLite state

For each database:

1. create the directory with least-privilege owner and mode;
2. create migration table and checksum policy;
3. apply migrations in one transaction where supported;
4. enable foreign keys;
5. configure busy timeout and journal/synchronous policy per owner;
6. prohibit raw connection escape;
7. run integrity check after migration;
8. record schema version and migration hashes;
9. prove read-only process behavior;
10. document failure and manual recovery behavior.

`catalog.sqlite`, `app.sqlite`, and `ducklake_catalog.sqlite` remain separate because their write owners and durability semantics differ.

### 11.3 DuckLake and Parquet/GeoParquet

1. Initialize the DuckLake catalog through P06 only.
2. Configure the data path to the private object bucket.
3. Apply DuckLake schema migrations serially.
4. Create bronze/silver/gold/quality/report schemas and technical columns.
5. Register table contracts and approved view registry.
6. Commit one local Arrow fixture and verify snapshot readback.
7. Commit one object-backed fixture and verify from a new reader process.
8. Prove failed commit leaves prior snapshot readable.
9. Prove writer lock serializes two concurrent commit attempts.
10. Prove geometry survives DuckLake and GeoParquet round trip with CRS metadata.

### 11.4 Lance

1. Generate canonical document chunks from a pinned source revision.
2. Build a complete index in a versioned staging location.
3. Generate and persist schema, model, source-revision, row-count, and checksum manifest.
4. Run lexical, vector, hybrid, access-filter, and evidence-resolution probes.
5. Publish by updating one catalog pointer transaction.
6. Open new readers from the published pointer.
7. Keep the prior good pointer for rollback.
8. Delete old snapshots only under an explicit retention task.

## 12. End-to-end ingestion commit protocol

Every source lane uses this protocol:

```text
01 discover asset/distribution
02 validate source and host policy
03 plan request(s)
04 reserve pipeline run and idempotency key
05 perform bounded HTTP request
06 stream response to local spool while hashing
07 classify HTTP/content result
08 upload immutable raw bytes
09 upload immutable retrieval manifest
10 commit HTTP observation and source revision
11 dispatch parser from immutable raw reference
12 emit bounded Arrow batches plus parse summary
13 validate schema and quality gates
14 serialize DuckLake table commit
15 persist table revision/materialization state
16 advance source checkpoint
17 trigger downstream quality/geography/metric/search assets
18 reconcile counts, hashes, and current pointers
```

Failure before step 8 leaves only disposable local spool. Failure after raw upload but before catalog commit creates an orphan eligible for reconciliation. Failure during a structured commit never advances the checkpoint or current projection. A retry uses the same idempotency key and raw hash.

## 13. Source onboarding protocol

A new source is not implemented by adding arbitrary code to Dagster. It must provide:

1. a source descriptor;
2. host policies and approved roots;
3. discovery contract implementation;
4. fetch-plan implementation;
5. parser mapping;
6. access/materialization classification rules;
7. recorded fixtures;
8. completeness reconciliation logic;
9. checkpoint semantics;
10. quality rules;
11. orchestration descriptor; and
12. package verification evidence.

### 13.1 Socrata first vertical slice

Use one small, stable, open dataset fixture plus recorded inventory metadata. Prove discovery, schema capture, deterministic pagination, raw preservation, bronze/silver commit, safe query, API detail, and report output before expanding the Tier 1 list.

### 13.2 NADA first vertical slice

Use one public study with DDI and documentation. Prove study metadata, access classification, package inventory, variables, methodology chunking, catalog detail, and document search. Do not require restricted microdata.

### 13.3 ArcGIS first vertical slice

Use one small feature layer with known count and CRS. Prove recursive metadata, complete feature extraction, raw preservation, geometry validation, GeoParquet output, geography resolution, and profile query.

### 13.4 Web/federated first vertical slice

Use one DANE page with a downloadable document and one external federated resource. Prove scoped discovery, relationship preservation, raw document storage, chunking, Lance search, and evidence retrieval.

## 14. Query safety implementation sequence

1. Define approved DuckLake views and columns.
2. Define the accepted DuckDB SQLGlot dialect.
3. Parse exactly one statement.
4. Reject any non-query statement or forbidden AST node.
5. Resolve every table/view/function against explicit allowlists.
6. Reject file readers, URLs, paths, attachments, extension operations, secrets, and external access.
7. Normalize SQL and compute the query hash.
8. Bind typed parameters outside SQL text.
9. add or reduce a server-controlled row limit;
10. execute on a restricted read-only DuckDB connection;
11. enforce memory, thread, temporary-disk, time, row, and serialized-byte limits;
12. cancel/terminate safely when limits are exceeded;
13. return a typed result with truncation and evidence metadata;
14. audit normalized SQL hash, parameters hash, approved views, result hash, timing, and status.

The SQL validator is not the only defense. The execution connection must remain unable to read arbitrary local/object/network data even if a validator defect appears.

## 15. Agent tool surface

The first agent exposes only these typed tools:

| Tool | Backing package | Output requirement |
|---|---|---|
| `catalog_search` | P04/P20 service | asset IDs, titles, source, type, status, evidence refs |
| `catalog_get_asset` | P04/P20 service | revision, distributions, schema, quality, access, evidence refs |
| `document_search` | P16 | chunks, scores, document/revision IDs, evidence refs |
| `metric_run` | P15/P17 | approved metric result, provenance, result hash, evidence refs |
| `analytics_query` | P17 | normalized query hash, columns, bounded rows, result hash, evidence refs |
| `report_prepare_draft` | P18/P20 | verified draft/report request and artifact/evidence references |

The model receives no database connection, object client, filesystem path, shell, raw HTTP client, Dagster client, or secret. Tool outputs are strict schemas. Final citations must be drawn from successful same-run tool evidence.

## 16. FastAPI build order

1. app factory and settings;
2. middleware and error envelope;
3. liveness/readiness;
4. principal/authentication;
5. authorization and tenant context;
6. catalog read routes;
7. search routes;
8. query route;
9. metric/profile routes;
10. report routes;
11. case/anomaly mutations with idempotency;
12. agent route/streaming boundary;
13. immutable evidence/report downloads;
14. private internal callback listener;
15. OpenAPI export and compatibility check.

A route is accepted only if it has a fake-service contract test, auth test, tenant test where applicable, typed error test, and OpenAPI snapshot coverage.

## 17. Dagster build order

1. resources and fake resources;
2. source descriptor loader;
3. discovery assets;
4. snapshot/raw-preservation assets;
5. parse/bronze assets;
6. quality/silver assets;
7. geography/metric/gold assets;
8. Lance build/publish assets;
9. report assets;
10. schedules and sensors;
11. partitions/backfills;
12. concurrency pools;
13. retry/cancellation policy;
14. run tags and callbacks;
15. deterministic graph snapshot.

Dagster asset bodies call package services. They do not contain HTTP, parsing, SQL transformation, or report-rendering implementation logic.

## 18. Deployment sequence

### 18.1 VPS bootstrap

1. create non-root operator and service accounts;
2. install security updates, Docker Engine/Compose plugin, Nginx, Tailscale, and required host utilities;
3. configure SSH through Tailscale and disable password authentication;
4. configure firewall so only Nginx public ports are exposed;
5. create `/srv/cpdi` directories with explicit owners/modes;
6. provision secrets outside the repository;
7. authenticate object storage through mounted secret material;
8. install systemd unit and Nginx direct configuration;
9. pull/build pinned images;
10. apply migrations through one controlled release command;
11. start Compose and wait for health;
12. validate public API and private Dagster paths;
13. reboot and prove automatic recovery;
14. produce bootstrap evidence.

### 18.2 Release deploy

1. verify release bundle and checksums;
2. verify disk headroom and object-store access;
3. stop new Dagster schedules/backfills;
4. drain or cancel according to runbook;
5. verify current Litestream replica freshness and preserve a local pre-deploy state copy as an additional rollback aid;
6. apply forward-compatible migrations;
7. deploy immutable image digests;
8. start services and run readiness;
9. execute smoke vertical slice;
10. resume schedules;
11. record release status and known risks.

### 18.3 Rollback

Application rollback uses the prior image digests and prior Lance current pointer. Data migrations must be forward-compatible or have an explicit tested rollback. A DuckLake or SQLite schema rollback is never improvised during an incident.

## 19. Cloudflare activation sequence

1. pass direct-mode release gates;
2. verify origin certificate strategy and Nginx Cloudflare mode;
3. configure DNS records without exposing alternate origin hostnames;
4. enable strict origin validation;
5. configure approved proxy headers and trusted source-address handling;
6. configure WAF/rate rules conservatively;
7. restrict origin ingress to the intended edge path while retaining a documented Tailscale recovery route;
8. test cache bypass for authenticated/API mutation routes;
9. test streaming, downloads, CORS, and client IP/request ID propagation;
10. record `EDGE_MODE=cloudflare` in release evidence;
11. retain tested rollback to direct mode.

Cloudflare configuration is not required for package tests and is not embedded in FastAPI business logic.

## 20. Backup and recovery posture

### 20.1 Launch truth

At launch:

- raw source objects, manifests, structured lake files, search snapshots, and released report artifacts reside in object storage;
- mutable SQLite and Dagster state reside on the VPS;
- Litestream continuously replicates every declared mutable SQLite/Dagster database to private off-host object storage;
- release evidence asserts off-host recovery only after the isolated restore drill passes and records measured RPO/RTO.

The release record must list the impact of losing each local database and reference the exact restore receipt. Rebuildable data may also be reconstructed from raw evidence and code; human-authored application state, review decisions, audit records, run history, and current checkpoints depend on the verified replicas.

### 20.2 Minimum launch safeguards

Production requires:

1. separate persistent state from containers;
2. use full SQLite durability settings where specified;
3. verify database integrity at deploy/startup and on an operator schedule;
4. prevent disk exhaustion through spool/cache quotas and alerts;
5. keep migrations and schema hashes in the release bundle;
6. export non-secret diagnostic/release metadata;
7. maintain rebuild scripts for derived lake/search projections;
8. fail readiness when Litestream is required but its configuration, replica destination, or credentials are absent;
9. run an isolated restore of every declared store and retain integrity, sentinel, RPO, and RTO receipts.

### 20.3 Recovery claim gate

A recovery claim requires active replication for each mutable database, retained copies off the VPS, a successful isolated restore, full SQLite integrity and application sentinel checks, and measured RPO/RTO. Configuration presence alone does not pass the gate.

## 21. Test strategy

### 21.1 Test layers

| Layer | Purpose | Default network |
|---|---|---|
| unit | pure logic and local adapters | none |
| contract | producer/consumer schema and protocol compatibility | none |
| component integration | real embedded engine with local filesystem fixtures | none |
| recorded-source | connector/parser behavior against captured responses | none |
| live bounded | current source/object/model smoke checks | explicitly marked |
| end-to-end | complete Compose vertical slices | local services plus selected test dependencies |
| acceptance | release requirements and operator/UAT gates | as specified |

### 21.2 Required failure tests

Every relevant package tests:

- retryable and terminal errors;
- partial writes and rollback;
- duplicate/idempotent replay;
- stale version/checkpoint;
- malformed/oversized input;
- timeout/cancellation;
- unauthorized/cross-tenant request;
- secret/log redaction;
- schema/contract mismatch;
- dependency unavailable/degraded;
- disk/object-store failure where applicable.

### 21.3 Package verification contract

A package's default verification must:

1. run from the repository root;
2. require no unrecorded network access;
3. modify only a temporary directory and its verification artifact;
4. return non-zero on warning promoted to failure;
5. emit exact command/test/schema/fixture evidence;
6. prove owned-path compliance;
7. be reproducible from the same commit and lockfile.

## 22. Continuous integration order

```text
01 validate task metadata and owned paths
02 uv lock --check
03 Ruff format check
04 Ruff lint
05 package boundary/import DAG check
06 P01 generated schema check
07 migration checksum and from-empty tests
08 changed-package unit/contract/integration tests
09 all offline tests
10 container image build
11 docker compose config and health smoke
12 Nginx/systemd static verification
13 end-to-end vertical slices
14 OpenAPI and Dagster graph compatibility checks
15 release evidence reproducibility
16 optional bounded live suites by explicit workflow
```

A pull request cannot pass by skipping the package verifier. Live-source instability never blocks deterministic package correctness; it produces a separate source-health result.

## 23. Agent dispatch protocol

### 23.1 Dispatcher responsibilities

The dispatcher:

1. runs `python build_spec_registries.py --check` and rejects any drift or failed invariant;
2. reads `PACKAGE_REGISTRY.json`, `PACKAGE_SURFACE_REGISTRY.json`, `TASK_REGISTRY.json`, and current verification evidence;
3. selects only the next sequential task for a package whose direct package dependencies are merged and passing;
4. permits at most one active task per package and allocates a dedicated non-overlapping worktree;
5. copies the task record's exact allowed paths, predecessor task, package dependencies, contract hashes, verification command, and handoff target without modification;
6. identifies required producer-owned fakes and fixtures from the interface registry;
7. rejects tasks that combine package owners, omit required hashes, or disagree with any registry;
8. tracks task status as `assigned`, `blocked_contract`, `handoff`, `ready_for_review`, `merged`, or `rejected`.

### 23.2 Agent responsibilities

The implementation agent:

1. validates its base commit and task packet;
2. reads architecture, contracts, package card, and relevant acceptance tests;
3. writes tests within owned paths before or with implementation;
4. uses public interfaces only;
5. runs the exact verification commands;
6. creates a contract proposal instead of editing a dependency contract;
7. creates a handoff with evidence and known limitations;
8. stops after the owned objective; it does not perform opportunistic refactors.

### 23.3 Reviewer responsibilities

The reviewer checks behavior, boundary compliance, security, failure handling, test quality, public-surface minimality, and handoff accuracy. It does not ask the implementation agent to repair unrelated packages in the same branch.

### 23.4 Integrator responsibilities

The integrator owns topological merge order, release-time generated registries, the lockfile, migration-order verification, end-to-end fixtures, vertical slices, and release evidence. P20 owns router composition and P21 owns the `Definitions` composition; the integrator verifies those producer outputs against frozen registries and returns defects instead of editing them. Integration changes remain narrow and separately reviewable.

## 24. Change-control rules

### Additive contract change

An optional field or new endpoint/tool may be additive only when existing serialized fixtures and consumers continue to pass. P01 updates the schema; consumers opt in independently.

### Breaking contract change

A renamed/removed field, changed meaning/type/nullability, altered key, changed error semantics, or changed persistence invariant requires:

1. a proposal;
2. affected-package list;
3. new major contract version or coordinated migration;
4. compatibility/migration fixtures;
5. topological rebase tasks;
6. updated OpenAPI/data-model/acceptance evidence where applicable.

### Emergency defect

An emergency change may bypass normal release batching but not path ownership, verification, audit, or contract compatibility. The integrator still creates a minimal task record and release evidence.

## 25. First-release cut line

The release ships with:

- complete discovery/classification for approved source roots;
- a deliberately small Tier 1 materialization list;
- one production API process and one Dagster code location;
- one object bucket;
- embedded SQLite/DuckDB/DuckLake/Lance;
- deterministic reports;
- constrained typed agent tools;
- direct Nginx mode with Cloudflare-ready configuration;
- Vercel frontend integration;
- explicit operational limitations.

The release does not wait for:

- broad document fact extraction;
- arbitrary web crawling;
- multi-node compute;
- a distributed queue;
- a separate vector/search service;
- automatic entity merging;
- unrestricted user SQL;
- automatic report certification;
- multi-region or multi-node failover beyond the verified single-host/off-host-replica recovery design.

## 26. Release candidate checklist

### Contracts and packages

- [ ] Every P00–P25 package card has a passing verification artifact.
- [ ] Package DAG is acyclic and imports match declared dependencies.
- [ ] No branch changed files outside its owned paths.
- [ ] JSON Schema, Arrow schema, OpenAPI, Dagster graph, and migration hashes are frozen.
- [ ] No duplicate cross-package model exists outside P01.

### Data and evidence

- [ ] Raw bytes and manifests precede every structured commit.
- [ ] Source/normalized/reviewed values remain distinguishable.
- [ ] DuckLake commits are serialized and idempotent.
- [ ] GeoParquet contains valid CRS/provenance metadata.
- [ ] Lance current pointer references a fully validated snapshot.
- [ ] Every material claim resolves to accessible evidence.

### Safety

- [ ] SQLGlot adversarial corpus passes.
- [ ] Restricted DuckDB runtime cannot read arbitrary files, objects, URLs, secrets, or extensions.
- [ ] Agent has no direct database, storage, filesystem, shell, or network tool.
- [ ] Access classification prevents restricted/unknown data egress.
- [ ] Cross-tenant authorization tests pass.
- [ ] Secret/redaction corpus passes.

### Runtime

- [ ] Compose, Nginx, systemd, firewall, and Tailscale checks pass.
- [ ] Only intended public ports are reachable.
- [ ] Reboot restores healthy direct-mode service.
- [ ] Dagster administration is private.
- [ ] Object-store live smoke is bounded and passing.
- [ ] Litestream replication is enabled for every declared mutable store and isolated restore evidence passes with measured RPO/RTO.

### Product

- [ ] Required source vertical slices pass.
- [ ] Catalog/search/query/profile/report APIs pass OpenAPI contract tests.
- [ ] Vercel client compatibility check passes.
- [ ] Agent answer uses only successful same-run evidence.
- [ ] All P0 tests in `ACCEPTANCE_TESTS.md` pass.
- [ ] Release bundle, image digests, migrations, schemas, fixtures, and checksums are complete.

## 27. Implementation complete definition

The project is ready to ship when PG9 passes and the release candidate can be recreated from a clean VPS using the pinned repository commit, lockfile, images, migrations, configuration references, and object-store identifiers; all packages remain independently verifiable; the five vertical slices pass; the direct public path and private administrative path behave as specified; and the release evidence states the exact edge and backup modes without overstating durability.
