# ARCHITECTURE.md

## Colombian Public Data Intelligence Platform — First Release Architecture

| Field | Decision |
|---|---|
| Architecture style | Contract-first modular monolith plus isolated batch/orchestration processes |
| Compute | One Ubuntu LTS Hetzner VPS |
| Bulk storage | One private Hetzner Object Storage bucket using its S3-compatible API |
| Edge | Cloudflare configuration retained; direct-origin mode is used until Cloudflare is activated |
| Public reverse proxy | Nginx |
| Application/API | FastAPI |
| Orchestration | Dagster |
| Ingestion/transformation | `httpx`, selective `dlt`, Polars, PyArrow |
| Analytical compute | DuckDB |
| Structured lake | DuckLake |
| Structured files | Parquet and GeoParquet |
| Document/vector search | Lance, used as a rebuildable projection |
| Operational state | Separate SQLite databases with explicit write ownership |
| SQL safety | SQLGlot plus a restricted DuckDB runtime |
| Agent reasoning | OpenAI Agents SDK over typed tools only |
| Reporting | Jinja2 plus WeasyPrint |
| Private administration | Tailscale |
| Process lifecycle | Docker Compose controlled by systemd; host Nginx and Tailscale remain native services |
| Backup status | Litestream replicates every mutable SQLite store off-host; recovery claims remain gated by isolated restore evidence |

## 1. Architecture objective

Build the smallest deployable system that can discover Colombian public-data sources, preserve source evidence, transform selected resources into queryable analytical tables, expose them through a safe API, search documents, and generate reproducible reports.

The architecture must also let many implementation agents work in parallel without silently changing each other's assumptions. That requires:

1. stable package ownership;
2. typed contracts defined before implementations;
3. one authoritative writer for each mutable store;
4. no cross-package imports except declared dependencies;
5. deterministic verification commands per package; and
6. integration through versioned interfaces rather than shared implementation files.

## 2. Component roles

These roles are fixed for the first release.

| Component | Role | Explicitly does not do |
|---|---|---|
| Cloudflare | DNS, CDN, WAF, public TLS edge, rate controls, origin shielding after activation | Application logic, data access, orchestration |
| Nginx | Public reverse proxy, request limits, TLS termination in direct mode, trusted proxy headers, streaming controls | Authentication decisions, SQL validation, business logic |
| FastAPI | Application and API boundary, authorization, request validation, service composition | Batch ingestion, direct unrestricted SQL, direct connector execution |
| Dagster | Schedules, sensors, asset dependencies, retries, backfills, concurrency pools, run history | Connector business logic, parsing logic, user-facing API |
| Polars | Source parsing, tabular normalization, deterministic row/column transforms | Workflow scheduling, long-lived catalog state, ad hoc API queries |
| PyArrow | Arrow interchange, Parquet/GeoParquet I/O, S3-compatible filesystem access | Business rules, orchestration |
| DuckDB | Analytical execution, joins, aggregations, geospatial functions, read-only query serving | User/application transactions, distributed serving |
| DuckLake | Versioned structured lake catalog and table metadata | Authentication, case workflow, document search |
| Parquet/GeoParquet | Durable structured table files in object storage | Mutable operational state |
| Lance | Full-text/vector/hybrid document-search projection | Canonical facts, source evidence, workflow state |
| SQLite | Lightweight catalog, application, migration, and local orchestration state | High-volume analytical facts or concurrent multi-node writes |
| SQLGlot | SQL parsing, AST validation, normalization, allowlist enforcement | Authorization by itself, query execution |
| OpenAI Agents SDK | Reasoning loop, typed tool invocation, guardrails, tracing | Direct database, filesystem, shell, secrets, or arbitrary network access |
| Jinja2 | Deterministic report templating with strict variables | Analytical calculation, evidence selection |
| WeasyPrint | HTML-to-PDF rendering | Data retrieval, claim verification |
| Hetzner VPS | Compute and local working/state disk | Durable bulk analytical storage |
| Hetzner Object Storage | Raw bytes, manifests, lake files, search snapshots, report artifacts | Low-latency mutable transactions |
| Tailscale | Private SSH and administrative access | Public user traffic |
| systemd | Boot ordering, process lifecycle, restart policy | Pipeline orchestration |

## 3. Logical architecture

### 3.1 Public query path

```text
                       USERS
                         │
                         ▼
                    CLOUDFLARE
              DNS / CDN / WAF / TLS
                         │
                         ▼
                       NGINX
                         │
                         ▼
                      FASTAPI
                         │
                  OpenAI Agent
                         │
                    typed tools
                         │
                      SQLGlot
                SQL validation/AST
                         │
                         ▼
                      DUCKDB
                 ┌───────┴───────┐
                 │               │
              DUCKLAKE         LANCE
                 │               │
       Parquet / GeoParquet   Documents
                              Embeddings
                              FTS / vectors
                 │               │
                 └───────┬───────┘
                         │
                         ▼
              HETZNER OBJECT STORAGE
```

Cloudflare is the target edge. Until activation, the request path starts at Nginx using a public certificate. No application code changes between direct and Cloudflare modes.

### 3.2 Ingestion path

```text
Colombian public sources
          │
          ▼
    httpx / selective dlt
          │
          ▼
        Polars
          │
          ▼
       DuckLake
          │
          ▼
 Parquet / GeoParquet
          │
          ▼
 Hetzner Object Storage
```

The actual commit sequence is stricter than the simplified diagram:

```text
source response
  -> bounded local spool + SHA-256
  -> immutable raw object
  -> immutable manifest
  -> catalog revision record
  -> parser output as Arrow batches
  -> schema and quality validation
  -> serialized DuckLake commit
  -> downstream quality/search/metric assets
  -> bounded Splink legal-entity candidate projection (review-only)
  -> exact-ID/reviewed canonical entity projection
```

A parsed or curated table is never committed before the raw object and manifest exist.

### 3.3 Orchestration path

```text
Dagster schedule/sensor/manual request
          │
          ▼
source asset selection
          │
          ▼
discover -> fetch -> preserve -> parse -> validate -> commit
          │
          ├── quality/anomaly assets
          ├── geography/metric assets
          ├── Lance index build
          └── report build
```

Dagster owns orchestration only. Source packages expose ordinary Python interfaces and remain executable in tests without Dagster.

### 3.4 Frontend deployment path

The existing web frontend remains on Vercel for launch.

```text
browser -> Vercel web application
browser -> api.<domain> -> [Cloudflare when enabled] -> Nginx -> FastAPI
```

The frontend consumes the versioned OpenAPI contract. It does not access object storage, DuckDB, DuckLake, Lance, SQLite, or Dagster directly.

## 4. Architectural principles

### 4.1 Modular monolith, not microservices

The first release uses one repository, one Python dependency lock, one API application, and one Dagster code location. Internal modules are separate packages with enforceable import boundaries. This provides parallel implementation without creating network services for every concern.

A package may become a service later only when measured isolation, scaling, or security requirements justify it.

### 4.2 Embedded engines are libraries

DuckDB, DuckLake, Lance, and SQLite run inside controlled Python processes. They are not exposed as network services. No public or tailnet database port exists. P15 may invoke Splink's pinned private in-memory DuckDB backend for bounded, transient entity-candidate scoring; all durable lake reads and writes still pass through P06.

### 4.3 One writer per mutable store

| Store | Authoritative writer | Readers |
|---|---|---|
| `catalog.sqlite` | Dagster user-code process through `cpdi_catalog_state` | FastAPI read-only repository; verification tools |
| `app.sqlite` | FastAPI through `cpdi_app_state` | P21 only through the P05 read-only `PendingReportRequestService`; admin tools |
| `ducklake_catalog.sqlite` | Dagster through `cpdi_lakehouse`; global write concurrency `1` | FastAPI/Dagster read-only connections |
| Lance current index | Dagster through `cpdi_search` | FastAPI read-only search service |
| Dagster instance state | Dagster daemon/webserver | Dagster components only |

A batch process that needs to mutate application state calls an authenticated internal FastAPI endpoint. It does not open `app.sqlite` for writing.

### 4.4 Immutable evidence precedes derived data

Original bytes, retrieval metadata, redirect chain, selected response headers, source metadata, access classification, software version, and SHA-256 are persisted before parsing. Derived files can be rebuilt; upstream bytes cannot be recreated after replacement.

### 4.5 Contract-first changes

Shared IDs, enums, request/response models, manifests, Arrow schemas, error envelopes, and tool outputs live in the contracts package. Implementations consume a released contract version. A breaking contract change is a separate integration task, never an incidental edit inside a feature package.

### 4.6 Rebuildable projections

The following are projections and may be deleted and rebuilt:

- DuckLake bronze/silver/gold tables, provided raw evidence and manifests remain;
- Lance indexes;
- SQLite FTS projections;
- report caches;
- local DuckDB and Lance caches.

Source revisions, source manifests, human decisions, case records, audit events, and released report artifacts are not treated as disposable projections.

### 4.7 Lean defaults

The launch profile intentionally excludes distributed queues, a separate cache cluster, a network database, a cluster scheduler, and a dedicated search server. Bounded concurrency and explicit backpressure are preferred over adding infrastructure.

## 5. Deployment topology

### 5.1 Hetzner VPS

The VPS runs Ubuntu LTS with these native services:

```text
nginx.service
 tailscaled.service
 cpdi-compose.service
```

Docker Compose runs:

```text
api                 FastAPI/Uvicorn, one worker
 dagster-web         Dagster UI, private only
 dagster-daemon      schedules, sensors, queued-run coordination
 dagster-code        one code location and run execution
 litestream          continuous off-host SQLite/Dagster-state replication
```

Optional one-shot Compose profiles:

```text
migrate              SQLite and DuckLake catalog migrations
verify                smoke tests and release checks
report-render         isolated report renderer when desired
```

No database container is required.

### 5.2 Network exposure

| Listener | Exposure | Purpose |
|---|---|---|
| Nginx `80` | Public only for redirect/ACME challenge in direct mode | Redirect to HTTPS and certificate renewal |
| Nginx `443` | Public | `/v1`, public health endpoint, approved downloads |
| FastAPI `8000` | `127.0.0.1` or Docker internal only | Upstream for Nginx |
| Dagster UI | Tailscale address or localhost only | Administration |
| Dagster code RPC | Docker internal only | Dagster process communication |
| SSH | Tailscale only | Host administration |

Host firewall policy defaults to deny inbound. Public SSH is disabled after Tailscale access is verified.

### 5.3 Direct and Cloudflare edge modes

#### Direct launch mode

- `api.<domain>` resolves to the VPS.
- Nginx serves a publicly trusted certificate.
- Nginx applies rate, body-size, timeout, and method limits.
- Only expected hostnames are accepted.

#### Cloudflare mode

- The same API hostname becomes proxied.
- TLS mode is strict.
- Origin traffic is restricted to Cloudflare-origin traffic or authenticated origin requests.
- Nginx trusts visitor-IP headers only from verified Cloudflare source ranges.
- Cloudflare WAF and rate rules are enabled from versioned configuration.

The switch is an operations change, not an application migration.

### 5.4 Vercel integration

- `app.<domain>` is deployed on Vercel.
- Production CORS allows the production frontend origin only.
- Preview origins use an explicit pattern or an environment-specific allowlist; wildcard credentials are prohibited.
- The web application uses `/v1` API contracts and never embeds storage credentials.

### 5.5 Filesystem layout

```text
/srv/cpdi/
├── state/
│   ├── catalog.sqlite
│   ├── app.sqlite
│   ├── ducklake_catalog.sqlite
│   └── dagster/
├── work/
│   ├── spool/
│   ├── extracts/
│   ├── parquet/
│   └── reports/
├── cache/
│   ├── duckdb/
│   └── lance/
├── logs/
└── releases/

/etc/cpdi/
├── config.env
└── secrets/
    ├── object_store_access_key
    ├── object_store_secret_key
    ├── openai_api_key
    └── internal_service_token
```

State and secret directories are not inside the repository. Secret files are root-owned, mode `0600`, and mounted read-only only into containers that require them.

## 6. Storage architecture

### 6.1 Object-storage layout

One private bucket is sufficient for R1. Prefixes are contracts:

```text
raw/{source_system}/{asset_id}/{sha256}/body
raw/{source_system}/{asset_id}/{sha256}/http.json
manifests/source/{asset_id}/{revision_id}.json
manifests/scans/{source_system}/{scan_run_id}.json
lake/                         DuckLake-managed Parquet files
geoparquet/{dataset}/{version}/...
search/{index_name}/{index_version}/manifest.json
search/{index_name}/{index_version}/snapshot.tar.zst
reports/{tenant_id}/{report_id}/{report_version}/...
release-evidence/{release_id}/...
fixtures/recorded/{fixture_set}/{version}/...
```

Rules:

- keys are immutable once published;
- the content hash is part of every raw key;
- object-store listing is not treated as the primary catalog;
- a manifest is written only after its referenced raw object is readable and hash-verified;
- mutable “current” pointers live in SQLite, not by overwriting large object trees;
- temporary uploads remain under a run-scoped staging prefix and are deleted after reconciliation;
- Lance snapshots are uploaded as one deterministic compressed archive plus one manifest, not as a high-frequency tree of small mutable objects.

### 6.2 Object-store client

`cpdi_object_store` uses PyArrow's S3-compatible filesystem interface with the Hetzner endpoint override. Application packages depend on the `ObjectStore` protocol, not directly on PyArrow.

Production credentials are supplied at process start. DuckDB secrets are created in-memory for each process and are not persisted to local disk.

### 6.3 SQLite databases

#### `catalog.sqlite`

Owns:

- source systems and assets;
- discovery scans and queues;
- resource classifications;
- source revisions and manifests;
- access/materialization policy;
- connector checkpoints;
- assertions, quality results, and review state;
- DuckLake commit references;
- Lance index-version pointers;
- domain/audit events related to ingestion.

Configuration:

```text
journal_mode=WAL
foreign_keys=ON
busy_timeout=5000
synchronous=NORMAL
```

Only the catalog-state package writes it.

#### `app.sqlite`

Owns:

- tenants, principals, roles, API clients;
- cases, notes, evidence pins, watchlists;
- report requests, approvals, and artifact references;
- agent runs and tool-call audit;
- application audit events.

Configuration:

```text
journal_mode=WAL
foreign_keys=ON
busy_timeout=5000
synchronous=FULL
```

Only the application-state package writes it.

#### `ducklake_catalog.sqlite`

Contains DuckLake metadata. Table data lives under the object-storage `lake/` prefix. All mutations are serialized through one Dagster concurrency pool and one operating-system advisory lock.

#### Dagster state

Dagster uses its own local instance directory/database. Product code never queries or mutates it as a domain source of truth.

### 6.4 DuckLake zones

DuckLake schemas are native architecture, not compatibility names:

```text
bronze        source-shaped rows plus mandatory lineage
silver        normalized and validated records
quality       quality outputs and quarantine projections
gold          approved analytical entities, geography, facts, and metrics
report        report-ready pinned datasets
```

Source-specific table names include a stable prefix, for example:

```text
bronze.socrata__<asset_slug>
bronze.nada__<study_slug>
bronze.arcgis__<layer_slug>
silver.catalog_asset
silver.document_chunk
gold.geography_version
gold.metric_observation
```

DuckLake does not replace application constraints. Keys, nullability, domains, and referential rules are validated before commit and by post-commit quality assets.

### 6.5 Parquet and GeoParquet

- DuckLake manages analytical Parquet files in object storage.
- Explicit downloadable or exchange datasets may also be emitted as versioned Parquet/GeoParquet artifacts.
- Row groups target analytical scans rather than tiny writes.
- Partitioning uses low-cardinality, commonly filtered fields only.
- No partition is created solely from a unique asset, entity, or row identifier.
- Geometries preserve source CRS metadata; normalized analytical geometry uses the approved CRS contract.
- Invalid or contradictory geometries are quarantined with source evidence rather than silently repaired.

### 6.6 Lance search snapshots

Canonical document chunks live in DuckLake. Lance is built from those chunks.

Index lifecycle:

```text
build in run-scoped local directory
  -> verify row count, source hashes, FTS index, vector dimension
  -> create deterministic snapshot.tar.zst plus manifest.json
  -> upload both immutable objects to object storage
  -> download/read-back and hash-verify the archive
  -> unpack into an immutable local read-cache directory
  -> atomically update catalog.sqlite current_index_version
  -> keep previous version for rollback
```

FastAPI opens the current immutable local snapshot. It never writes Lance tables and never performs object-store reads on the public request path. Dagster performs compaction, archive publication, cache restoration, and index rebuilds.

## 7. Ingestion architecture

### 7.1 Connector boundary

A source connector may:

- describe its source system and host policy;
- discover resources and pagination cursors;
- propose bounded HTTP fetch requests;
- interpret source-specific metadata;
- emit parser plans and source relations.

A connector may not:

- write SQLite directly;
- write object storage directly;
- commit DuckLake tables directly;
- create its own `httpx.AsyncClient`;
- schedule itself;
- log secrets or unrestricted response bodies;
- make requests outside its declared host policy.

The ingestion runtime supplies networking, rate limits, retries, raw preservation, state transactions, and telemetry.

### 7.2 HTTP policy

Every host has a versioned policy:

```text
allowed schemes and hostnames
per-host concurrency
requests per second and burst
connect/read/write/pool timeouts
maximum response bytes
allowed redirect hosts
retryable status codes
user agent and contact identity
authentication mode
robots/terms decision reference
```

Defaults are conservative. `429` and transient failures use bounded exponential backoff with jitter. Permanent authorization, content, and policy failures become explicit terminal states.

### 7.3 Raw fetch algorithm

1. Validate `FetchRequest` against the host policy.
2. Acquire per-host concurrency and rate tokens.
3. Stream the response to a run-scoped `.part` file while hashing and counting bytes.
4. Abort when the declared maximum size is exceeded.
5. Record status, final URL, redirect chain, selected headers, timing, and content signature.
6. Classify the response using headers and bytes, not filename alone.
7. Upload the raw body to its content-addressed key.
8. Read back enough metadata to verify size and availability.
9. Write the immutable HTTP and source manifest.
10. In one catalog transaction, register the revision and checkpoint.
11. Rename/remove local staging only after commit.

A failed step leaves a reconcilable run record and never advances the checkpoint past uncommitted data.

### 7.4 Selective `dlt`

`dlt` is allowed only when it reduces simple cursor/pagination or normalization code without taking ownership of platform state.

Rules:

- raw preservation still occurs through the ingestion runtime first;
- Dagster remains the scheduler;
- catalog SQLite remains the canonical checkpoint store;
- `dlt` does not load directly into DuckLake in a way that bypasses table contracts;
- `_dlt_*` internal state is not treated as platform provenance;
- a plain-Python fallback path and contract tests are required.

### 7.5 Parser boundary

Parsers consume immutable local or object-backed raw artifacts and emit Arrow record batches plus a deterministic parse summary.

Required parse summary:

```text
parser_id and parser_version
input revision and SHA-256
output table contract and version
row count accepted/rejected
schema hash
warning/error codes
quarantine object references
processing start/end
```

Polars owns deterministic tabular transformation. PyArrow owns interchange and file-system integration. DuckDB spatial functions may be used for geometry parsing and validation.

## 8. Source adapters

### 8.1 Socrata

Discovery sequence:

1. scan the national inventory asset;
2. normalize referenced domains and 4x4 identifiers;
3. fetch asset metadata independently;
4. classify native datasets, derived views, maps, stories, files, and external links;
5. preserve parent/child/replacement relations;
6. assign an explicit terminal status to every inventory row.

Snapshot sequence:

1. capture metadata and row-count observations;
2. select stable ordering columns, preferring source identifiers/system fields;
3. page with deterministic ordering and bounded page size;
4. hash pages and rows;
5. detect duplicate/missing page boundaries;
6. write source-shaped bronze rows;
7. reconcile fetched count to source observations;
8. record schema and distribution changes;
9. never treat a story/map/file as a row-addressable dataset unless verified.

Replacement behavior:

- a new source asset is created or linked as a replacement;
- previous revisions remain addressable;
- current projections change only after the new revision passes quality checks.

### 8.2 DANE ANDA/NADA

Discovery captures:

- catalog collection and study identifiers;
- study metadata representations;
- DDI/XML and Dublin Core when exposed;
- variables, labels, questionnaires, methodology, dictionaries, citations;
- files and access conditions;
- related study versions and supersession links.

Package handling:

- preserve the original archive before extraction;
- defend against traversal paths, symlinks, decompression bombs, excessive nesting, and duplicate paths;
- inventory every member with size and hash;
- parse supported statistical formats through a dispatch contract;
- keep unsupported members discoverable and explicitly classified;
- never bypass registered/licensed/controlled/restricted access rules.

### 8.3 ArcGIS and OGC

Discovery recursively enumerates folders, services, layers, tables, capabilities, object-ID fields, record limits, spatial references, and related endpoints.

Extraction selects the safest supported strategy:

```text
object-ID chunking
resultOffset/resultRecordCount pagination
server-side statistics/checks
GeoJSON or feature JSON
approved OGC endpoint
```

Each run proves completeness through object-ID/count reconciliation. Source CRS is preserved. Geometry normalization and validity checks are explicit, versioned, and reversible.

### 8.4 DANE web and federated resources

The web connector:

- crawls only approved seed surfaces and host policies;
- extracts canonical links, attachments, publication dates, topics, and relations;
- classifies HTML, documents, archives, structured files, dashboards, and interactive systems;
- follows approved external links through the federated resolver;
- records inaccessible, unstable, JavaScript-only, or unsupported resources instead of dropping them.

External resources are assigned a source-system identity distinct from the linking catalog record.

## 9. Transformation and quality architecture

### 9.1 Bronze contract

Bronze preserves source shape and adds mandatory lineage columns:

```text
_source_asset_id
_source_revision_id
_source_record_id
_source_retrieved_at
_source_updated_at
_source_row_hash
_source_file_key
_source_row_number
_pipeline_run_id
_parse_warning_codes
```

### 9.2 Silver contract

Silver applies deterministic naming, typing, null rules, category mapping, geography-resolution status, and quality state. It never overwrites the source assertion.

### 9.3 Gold contract

Gold contains approved analytical projections: geography versions, entities, relationships, facts, metric observations, and report-ready views. Every row carries sufficient provenance to locate source revisions and code/query versions.

### 9.4 Assertion model

Potentially contradictory metadata is represented as separate assertions:

```text
SOURCE      literal upstream value
DERIVED     deterministic normalization
PROPOSED    machine-generated candidate
REVIEWED    human-approved preferred interpretation
```

Preferred-value projections include the winning assertion ID and selection rule version.

### 9.5 Quality rules

Rules are versioned and produce structured results:

```text
rule_id/version
scope and target revision
status and severity
observed and expected values
sample evidence
affected row count
recommended remediation
created_at and run_id
```

Rules progress through observe, warn, and block modes. A blocking rule prevents downstream promotion but does not delete the last known good table.

## 10. Orchestration architecture

### 10.1 Dagster definitions

The orchestration package builds assets from package-exported descriptors. Source packages do not import Dagster.

Asset groups:

```text
discovery
raw_snapshot
parse
bronze
silver
quality
gold
search
reports
maintenance
```

### 10.2 Concurrency pools

The frozen pools are:

```text
http_host/<normalized-host>  configured per HostPolicy
cpu_parser                   bounded by VPS profile
catalog_writer               limit 1
ducklake_writer              limit 1
lance_writer                 limit 1
report_renderer              limit 1
openai_agent                 configured, default 2
```

Pool names are contract identifiers. P21 may tune configured limits where stated, but it cannot rename a pool or bypass the single-writer pools. `dagster.yaml` enables run monitoring and sets `free_slots_after_run_end_seconds: 300`; cancellation/failure verification must prove abandoned pool slots are reclaimed before another run is admitted.

### 10.3 Partitions and checkpoints

- source scans partition by source system and logical scan date;
- snapshots partition by asset/revision;
- backfills use explicit asset/revision selections;
- checkpoint advancement occurs only after raw manifest and catalog commit;
- partial runs are resumed from durable queue/checkpoint state rather than rediscovering blindly.

### 10.4 Report run requests and state ownership

`POST /v1/reports` validates authorization and idempotency, then P05 writes one pending report request to `app.sqlite` and FastAPI returns `202`. P21 `report_request_sensor` reads pending requests only through the P05 `PendingReportRequestService` facade, derives the Dagster run key from `report_id` plus the canonical request hash, and launches at most one run.

P21 never opens or writes `app.sqlite`. After Dagster accepts or finishes the run, the P21 callback client sends signed, replay-safe `running`, `complete`, or `fail` payloads to the frozen internal FastAPI routes. P20 authenticates the callback and P05 performs the only application-state mutation. Dagster run tags include the report/request/trace identifiers and only a hash of the idempotency key.

## 11. Query architecture

### 11.1 Query classes

| Class | Source | Safety level |
|---|---|---|
| Approved metric | Versioned query artifact and parameter schema | Highest; default for reports and agents |
| Approved view query | Server-generated SQL over allowlisted views | High |
| Analyst SQL | User/agent-provided read-only SQL over allowlisted views | Restricted role, strict limits, fully audited |
| Internal transform | Version-controlled SQL executed by Dagster writer | Not exposed through API |

### 11.2 SQLGlot policy

Analyst SQL is parsed in the DuckDB dialect. The policy rejects:

- more than one statement;
- any DDL, DML, transaction, copy, attach, install, load, pragma, secret, export, or extension statement;
- table functions that read files, URLs, object storage, SQLite, or external databases;
- references outside allowlisted schemas/views;
- unbounded recursive constructs;
- disallowed functions;
- comments/directives that cannot be normalized safely;
- missing server-enforced result limits.

The validator returns normalized SQL, referenced objects, function set, query hash, and rejection reasons.

### 11.3 DuckDB execution sandbox

SQLGlot is not the only control. The execution connection also has:

```text
read-only DuckLake attachment
external access disabled for user queries
no persistent secrets
bounded memory
bounded threads
bounded execution time
bounded rows and serialized bytes
isolated temporary directory
request cancellation
```

Only the query-service package can open the analytical execution connection used by FastAPI.

### 11.4 Result contract

Every analytical result includes:

```text
query_id or normalized query hash
parameter hash
columns and logical types
row count and truncation flag
result hash
source revision IDs or evidence references
metric/query version when applicable
execution duration
warnings
```

## 12. Search architecture

### 12.1 Structured search

SQLite FTS5 supports low-volume catalog, entity-name, and exact identifier search. Structured filters remain ordinary indexed SQLite queries.

### 12.2 Document search

Lance stores a rebuildable document-chunk projection with:

```text
document_id
chunk_id
object_type/object_id
title
text
language
source_revision_id
access_class
tenant_id when applicable
content_hash
embedding model/dimension/vector
metadata fields used for filtering
```

It supports full-text, vector, and hybrid retrieval. Access filters are applied before returning results. Every hit includes source/evidence identifiers and score components.

### 12.3 Embedding policy

- only approved access classes may be sent to an external embedding provider;
- the exact model, dimensions, input hash, and generation timestamp are stored;
- a model change creates a new index version;
- embeddings are never the sole evidence for a factual claim;
- search remains functional with FTS when embeddings are disabled.

## 13. Reporting architecture

### 13.1 Report input

A report run consumes one immutable `ReportInput` JSON document containing:

- template code/version/hash;
- requested subject and period;
- approved metric/query executions;
- source revision IDs;
- evidence references;
- explicit caveats and unsupported claims;
- author/reviewer metadata;
- locale and rendering options.

### 13.2 Rendering

1. Validate the input schema.
2. Resolve only pinned internal artifact references.
3. Render Jinja2 with `StrictUndefined` and autoescaping.
4. Forbid template-time network access and analytical queries.
5. Render HTML.
6. Convert HTML to PDF with WeasyPrint using image-contained assets.
7. Hash input, HTML, PDF, and evidence appendix.
8. Upload immutable artifacts.
9. post completion to the internal FastAPI callback.

The report renderer does not decide which evidence supports a claim; that decision is complete before rendering.

## 14. Agent architecture

### 14.1 Tool boundary

The Agents SDK receives a typed runtime context and a small tool set. Tools call application services, not databases.

Initial tools:

```text
catalog_search
catalog_get_asset
document_search
metric_run
analytics_query
report_prepare_draft
```

No shell, arbitrary HTTP, filesystem, raw object-store, write SQL, database connection, or secret tool is exposed.

### 14.2 Tool result envelope

Every tool returns:

```text
ok
data
warnings
evidence[]
error {code, retryable, safe_message} when failed
trace_id
tool_contract_version
```

The final model response may cite only evidence IDs returned by successful tools in the same run.

### 14.3 Guardrails

- input guardrail checks principal, tenant, purpose, access class, and request size;
- tool guardrails enforce role and cost/query limits;
- output guardrail checks unsupported numbers, unknown evidence IDs, prohibited legal conclusions, and accidental sensitive-data disclosure;
- tool failures remain failures; the model may not invent a replacement result;
- report publication always requires deterministic verification and configured human approval.

### 14.4 Agent audit

Store model/provider ID, prompt/template version, tool names and normalized inputs, output hashes, token/cost metadata, evidence IDs, guardrail decisions, errors, and final response hash. Every Agents SDK run sets `trace_include_sensitive_data=False`; the application-owned redacted audit record is authoritative. Do not store prohibited raw personal or restricted content merely because it appeared in a prompt.

## 15. Security architecture

### 15.1 Trust zones

```text
public edge      Cloudflare/Nginx
application      FastAPI
batch            Dagster code/run processes
analytical       DuckDB/DuckLake local process access
state            local SQLite files
bulk storage     private Hetzner Object Storage
administration   Tailscale
external model   explicitly approved OpenAI requests
```

### 15.2 Outbound controls

Connector requests are limited by host policy. Agent tools have no generic network client. Report rendering has no network. Object-store credentials are scoped by process role where Hetzner credential capabilities allow; otherwise application code enforces prefix access and secrets are separated by service.

### 15.3 Request controls

- Nginx rejects unknown hosts, oversized bodies, unsupported methods, and abusive rates.
- FastAPI validates all external payloads with strict typed models.
- Mutations require authorization, idempotency keys where repeatable, and audit records.
- Internal callbacks use a separate secret and are not exposed through the public route set.
- CORS is allowlist-based.
- Error responses never include SQL, credentials, local paths, or unredacted upstream bodies.

### 15.4 Supply chain

- Python dependencies are pinned in `uv.lock`.
- container bases and system packages are pinned by release manifest.
- `uv sync --frozen`, Ruff, pytest, secret scanning, dependency review, container scanning, and SBOM generation are release gates.
- DuckDB extensions are installed during image build or from an approved pinned source; production runtime does not fetch arbitrary extensions.

## 16. Observability and operations

### 16.1 Structured logs

Every service emits JSON lines with:

```text
timestamp
level
service
component
trace_id
request_id/run_id
package_id
operation
status
duration_ms
safe error code
```

Source credentials, authorization headers, cookies, raw restricted records, prompts containing prohibited data, and full SQL parameters are redacted.

### 16.2 Health endpoints

```text
/health/live     process is alive
/health/ready    required local state and read-only analytical/search dependencies open
/health/startup  migrations/config completed
```

The public edge exposes only the minimum health signal. Detailed health is tailnet-only.

### 16.3 Required operational views

- source scan coverage and terminal exceptions;
- queue age and retries;
- raw object/manifest reconciliation;
- DuckLake last successful commit by asset;
- quality failures and blocked promotions;
- Lance current/previous index versions;
- API latency/error/limit rejection;
- query duration, rows, bytes, and cancellations;
- report success/failure;
- agent tool and guardrail outcomes;
- disk, memory, CPU, work-directory, and SQLite integrity state.

### 16.4 Failure behavior

| Failure | Required behavior |
|---|---|
| Upstream unavailable | keep last good revision; retry according to policy; expose stale status |
| Partial download | preserve run failure record; delete/quarantine partial file; do not advance checkpoint |
| Object upload succeeds but catalog commit fails | reconciliation finds orphan object; retry catalog commit or age out staging object |
| Catalog commit succeeds but parse fails | revision remains valid raw evidence; parser status fails explicitly |
| DuckLake commit fails | previous snapshot remains current; no downstream promotion |
| Lance build fails | previous index remains current |
| Report render fails | report request remains failed/draft with no released artifact |
| Agent tool fails | model receives structured failure and cannot claim success |
| VPS restart | systemd starts Compose after mounts/network; migrations are checked; health gates block traffic until ready |

### 16.5 Backup status

Litestream runs as a production Compose sidecar and launch sets:

```text
LITESTREAM_ENABLED=true
```

Every declared mutable SQLite and Dagster database is continuously replicated to private off-host object storage. Configuration presence or successful replication alone does not create an RPO/RTO claim: release evidence may assert off-host recovery only after an isolated restore of every declared store passes full SQLite integrity and application sentinel checks with measured RPO/RTO. Bulk raw/lake/report artifacts remain in object storage and rebuild manifests continue to protect reproducibility.

## 17. Repository architecture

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
│   └── cpdi-agent/
├── migrations/
│   ├── catalog/
│   ├── app/
│   └── ducklake/
├── sql/
│   ├── quality/
│   ├── geography/
│   ├── metrics/
│   └── reports/
├── templates/reports/
├── fixtures/
├── tests/e2e/
├── agent_tasks/
├── scripts/
└── ops/
    ├── compose/
    ├── nginx/
    ├── systemd/
    ├── tailscale/
    ├── cloudflare/
    ├── litestream/
    └── runbooks/
```

Every package has its own `pyproject.toml`, `package.toml`, `src/`, `tests/`, public API module, and verification command. Root lock/config files have a single integration owner.

## 18. Architecture decisions

### ADR-001 — One Hetzner VPS and one private object bucket

**Decision:** launch on one Ubuntu LTS VPS and one private Hetzner Object Storage bucket.

**Reason:** minimum cost and operational surface while retaining durable bulk storage.

**Consequence:** compute and local-state availability are single-node. Horizontal scaling is deferred.

### ADR-002 — Host Nginx and Tailscale; Compose for application processes

**Decision:** run Nginx and Tailscale as native host services; run FastAPI and Dagster in Compose controlled by systemd.

**Reason:** simpler TLS/network administration and private host access, while keeping application builds reproducible.

### ADR-003 — Cloudflare is an edge mode, not an application dependency

**Decision:** keep versioned Cloudflare configuration, launch direct to Nginx, activate proxy/WAF without changing application contracts.

**Consequence:** direct mode requires its own trusted origin certificate and stricter Nginx rate controls.

### ADR-004 — Embedded engines, no database servers

**Decision:** DuckDB, DuckLake, Lance, and SQLite are embedded libraries/files.

**Reason:** removes service administration and cost.

**Consequence:** strict writer serialization and bounded API concurrency are mandatory.

### ADR-005 — Dedicated SQLite files by ownership

**Decision:** separate catalog, application, DuckLake catalog, and Dagster state.

**Reason:** reduce lock contention and make write authority explicit.

### ADR-006 — SQLite-backed DuckLake catalog with object-backed data

**Decision:** keep DuckLake metadata in a dedicated local SQLite catalog and table files in Hetzner Object Storage.

**Consequence:** one serialized writer; the catalog is included in continuous off-host replication and the evidence-gated restore drill.

### ADR-007 — Raw first, content addressed

**Decision:** preserve and hash original bytes before parsing or checkpoint advancement.

**Reason:** provenance, replacement detection, reproducibility, and safe parser retries.

### ADR-008 — Polars for source transforms; DuckDB for analytical SQL

**Decision:** parsing and deterministic source normalization are Polars/PyArrow responsibilities; joins, aggregations, spatial analytics, and serving queries are DuckDB responsibilities.

**Reason:** avoids two competing implementations of the same transformation layer.

### ADR-009 — Dagster contains orchestration, not business logic

**Decision:** assets invoke package services through adapters. Connectors/parsers are independently testable.

### ADR-010 — `dlt` is opt-in and subordinate

**Decision:** use `dlt` only for simple source/resource/cursor assistance when it passes the connector contract.

### ADR-011 — Lance is a rebuildable projection

**Decision:** document chunks are canonical in DuckLake; Lance holds search-optimized copies and embeddings.

**Reason:** search indexing can be rebuilt or replaced without losing evidence.

### ADR-012 — SQLGlot plus restricted execution

**Decision:** validate SQL structurally and execute only on a locked-down read-only DuckDB connection.

**Reason:** parsing alone is not a sufficient security boundary.

### ADR-013 — Agents use typed tools only

**Decision:** the model has no direct SQL connection, storage access, generic HTTP, shell, or filesystem.

### ADR-014 — Reports are deterministic build artifacts

**Decision:** Jinja2 receives frozen report input; WeasyPrint renders without network or data access.

### ADR-015 — Plain SQL migrations

**Decision:** use checksum-tracked SQL migration files owned by state/lake packages; do not introduce another migration framework for R1.

### ADR-016 — Package ownership prevents agent conflicts

**Decision:** each work package has exclusive paths, public contracts, forbidden dependencies, and a package verification command. Shared files are edited only by the integration owner.

### ADR-017 — Litestream enabled with evidence-gated recovery claims

**Decision:** run Litestream in production for every declared mutable SQLite/Dagster database using the private object store.

**Consequence:** deployment requires off-host storage credentials, and release recovery claims remain false until the isolated restore drill records passing integrity, sentinel, RPO, and RTO evidence.

## 19. Architecture definition of done

The architecture is implemented when:

- the direct request path Vercel/browser -> Nginx -> FastAPI works over HTTPS;
- the Cloudflare configuration can be activated without code changes;
- public ports expose only Nginx and all administration works through Tailscale;
- systemd reliably starts and stops the Compose project;
- each mutable store has exactly one enforced writer;
- a source can pass through raw preservation, parsing, DuckLake commit, API query, evidence display, and report rendering;
- DuckLake data files and raw evidence are stored in Hetzner Object Storage;
- Lance can be deleted and rebuilt from canonical document chunks;
- SQLGlot and the DuckDB sandbox reject destructive/external SQL;
- the agent can use only approved typed tools and cannot cite unknown evidence;
- every package passes its standalone verification command;
- cross-package contract and end-to-end tests pass from a clean checkout; and
- launch metadata records Litestream as enabled and includes passing off-host restore evidence before asserting any recovery guarantee.
