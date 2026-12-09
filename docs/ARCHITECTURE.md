# Traza Architecture

**Traza** (internally packaged under the `cpdi` namespace, successor to `co/acc`) is an
evidence-first Colombian public-data intelligence platform. It turns fragmented public
procurement records, official national statistics, territorial divisions, corporate
registries, and sanctions lists into versioned, provenance-bound decision workflows.

## Design principles

1. **Evidence over inference.** Every API response and UI view preserves its upstream
   source system, revision digest, observation window, and scope limits. Missing source
   coverage is surfaced explicitly and never silently converted into a clearance or an
   extrapolated national total.
2. **Fail-closed activation.** Serving domains (`geography_profiles`, `entities`,
   `metric_execution`, `analytical_query`, `report_drafts`, `agent`) stay disabled until
   backed by a hash-verified activation manifest (`CPDI_API_ACTIVATION_FILE`) bound to the
   running release.
3. **Privacy at the source boundary.** Retained SECOP II table definitions classify every
   upstream column once as `col(...)`, `keep(...)`, or `drop(...)`. Personal contact
   details, legal-representative IDs, official names, and bank account fields are dropped
   before the Socrata `$select` query is constructed, so they are never downloaded.
4. **Zero-trust same-origin BFF gateways.** The browser bundle holds no upstream API
   credentials. Four Node HTTP gateways under `api/` enforce exact path and query
   allowlists, response byte bounds, origin/CSRF checks, and least-privilege `viewer`
   bearer injection for public reads.
5. **Resource-bounded modular monolith.** Application and catalog state live in SQLite
   with checksummed additive migrations; analytical tables live in zstd Parquet + DuckDB
   (with explicit memory limits, disk spilling, and accent-insensitive Spanish FTS);
   background pipelines are defined in Dagster. Everything runs cleanly on a single
   developer machine or modest Linux host without cloud lock-in.

## System overview

```mermaid
flowchart LR
    Browser["Analyst Browser (React 19 + Vite + TanStack + ECharts + MapLibre)"]
    BFF["Same-Origin Node BFF (apps/web/server.mjs + api/cpdi-*.js)"]
    API["FastAPI Service (apps/api + ops/runtime/api_entrypoint.py)"]
    AppDB["SQLite App State (cases, auth, workflows, audit)"]
    CatDB["SQLite Catalog State (22,120+ reconciled source records)"]
    Lake["Parquet + DuckDB / DuckLake (SECOP II tables, DANE profiles, Geo)"]
    Sources["Colombian Public Sources (SECOP II / datos.gov.co, DANE, ICDE, Supersociedades, OFAC/UN)"]

    Browser --> BFF
    BFF -->|"Allowlisted GET + viewer token"| API
    BFF -->|"Caller bearer/session + CSRF"| API
    BFF -->|"Hash-verified review catalog"| Lake
    API --> AppDB
    API --> CatDB
    API --> Lake
    API -->|"Bounded read-through"| Sources
    Lake -.->|"Retained-table & geo refresh jobs"| Sources
```

## Enforced modular workspace (`P00`–`P25`)

Repository boundaries are enforced automatically by `scripts/check_boundaries.py`, which
verifies the package DAG, forbids cross-package private imports, restricts framework
imports to designated owner packages (`duckdb` in `P06`, `fastapi` in `P20`, `dagster`
in `P21`, `lance` in `P16`, `splink` in `P15`), and verifies exclusive file ownership.

| Layer | Packages | Responsibility |
| --- | --- | --- |
| Foundation & Contracts | `P00` root, `P01` `cpdi-contracts`, `P02` `cpdi-config`, `P03` `cpdi-object-store`, `P23` `cpdi-observability` | Dependency lock, Pydantic v2 contracts, JSON schemas, immutable object storage, structured logging |
| State & Lakehouse | `P04` `cpdi-catalog-state`, `P05` `cpdi-app-state`, `P06` `cpdi-lakehouse` | Checksummed SQLite catalog/app migrations, tenant isolation, DuckLake runtime, streaming Parquet/DuckDB retained-table builder, DIAN mod-11 NIT & UNSPSC normalizers |
| Ingestion & Connectors | `P07` `cpdi-ingest`, `P08` `cpdi-parsers`, `P09` `cpdi-source-socrata`, `P10` `cpdi-source-nada`, `P11` `cpdi-source-arcgis`, `P12` `cpdi-source-web`, `P13` `cpdi-quality` | Managed HTTP with host policies & SSRF controls, streaming parsers, Socrata/SECOP II, DANE NADA, ArcGIS, OFAC/UN screening, quality gates |
| Domain Intelligence | `P14` `cpdi-geography`, `P15` `cpdi-metrics`, `P16` `cpdi-search`, `P17` `cpdi-query`, `P18` `cpdi-reports`, `P19` `cpdi-agent` | DIVIPOLA reference, DANE market profiles, city geo layers (GeoParquet + MVT + H3), metrics & entity reads, Lance search (CPU-guarded), SQLGlot query guard, WeasyPrint reports, guarded agent |
| Delivery & Operations | `P20` `apps/api`, `P21` `apps/dagster`, `P22` `ops`, `P24` `apps/web-contract`, `apps/web`, `api`, `P25` `tests/e2e` | Typed FastAPI routes, OpenAPI contract client, React analyst console, BFF gateways, retained-table & geo refresh CLIs, end-to-end integration tests |

## Colombian public-data architecture

### 1. Reconciled public-data catalog & ontology coverage
Traza separates *source discovery metadata* from *bulk data retention*:
- **Datos Abiertos Colombia (`datos.gov.co`)**: 8,390 public Socrata datasets reconciled
  with exact row counts (3.258 billion source-reported rows, 0 metadata gaps, 0 count
  gaps) in `releases/native_stack_r1/data/socrata-public-metadata-registry.jsonl.gz`.
- **External & geospatial catalogs**: 13,730 reconciled assets across ICDE GeoNetwork
  (10,003), ICDE WMS/WFS/WMTS GeoServices (3,655), and 72 reviewed institutional source
  frontiers (DANE, DIAN, Banco de la República, Colombia Compra Eficiente,
  Supersociedades, Superfinanciera, INVIMA, IDEAM, IGAC, Contraloría, Rama Judicial) in
  `releases/native_stack_r1/data/external-metadata-registry.jsonl.gz`.
- **Ontology coverage**: 22,120 dataset/resource records tracked with explicit inspection
  and workflow statuses (`ontology-coverage.jsonl.gz` + `ontology-mappings.json`),
  preventing automatic promotion of unreviewed schemas.

### 2. Territory & market intelligence (DANE + DIVIPOLA)
- **9,316 official DIVIPOLA units** (33 departments, municipalities, and populated
  centers) bound by digest in `releases/native_stack_r1/data/geography/`.
- **DANE decision backbone** (`dane-decision-backbone-2026-09-04.json.gz`): 11 verified
  department-level and national comparator metrics (GDP, GDP by activity, population,
  CENU economic census, poverty, IPC inflation, GEIH labor market, SIPSA food prices)
  backed by 10 pinned source revisions and activated via `ops/runtime/promote_dane_profile.py`.
- **Geo Analytics** ([`GEO_ANALYTICS.md`](GEO_ANALYTICS.md)): hash-verified review catalog of 121,714
  source-foundation identities (40,042 geospatial candidates) plus a city-layer pipeline
  building Hilbert-ordered GeoParquet, Mapbox Vector Tiles, and H3 hexbins.

### 3. Retained SECOP II procurement tables
Six SECOP II datasets published by Colombia Compra Eficiente under CC BY-SA 4.0 are
modeled in `packages/cpdi-source-socrata/src/cpdi_source_socrata/secop_tables.py` and
built by `packages/cpdi-lakehouse/src/cpdi_lakehouse/table_build.py`:

| Table | Dataset ID | Refresh mode | Keying & indexing |
| --- | --- | --- | --- |
| `secop.processes` | `p6dx-8zbt` | Full snapshot | Content hash, sorted copies by UNSPSC & open deadlines, Spanish FTS |
| `secop.contracts` | `jbjy-vk9h` | Full snapshot | `contract_id` (latest `updated_on` wins), sorted copies by supplier & end date, Spanish FTS |
| `secop.plans` | `9sue-ezhx` | Full (`annio >= 2022`) | Content hash, plan-month date normalization, Spanish FTS |
| `secop.contract_changes` | `u8cx-r425` | Incremental + weekly full | Content hash, modification history |
| `secop.bids` | `hgi6-6wh3` | Incremental + weekly full | Content hash, sorted copy by bidder NIT |
| `secop.suppliers` | `qmzu-gj57` | Incremental + weekly full | `supplier_code`, NIT & DIVIPOLA normalization |

Each revision directory (`raw.parquet`, `rows.parquet`, `serving.duckdb`,
`changes.parquet`, signed `manifest.json`) is built inside a bounded DuckDB memory budget
using streaming window digests, bounded Parquet row-group bytes, separated deduplication
and single-threaded external wide sorts, per-table checkpoints, and atomic `current.json`
pointer swaps. See [`RETAINED_TABLES.md`](RETAINED_TABLES.md) for the complete format.

## Request & credential flow

- **Public reads** (`/api/cpdi-public`, `/api/cpdi-geo`): the browser calls same-origin
  Node gateways with no credentials. The gateway validates the path and every query
  parameter against an explicit allowlist, injects a server-only least-privilege `viewer`
  bearer token, forwards visitor IP headers only across trusted proxies, and bounds
  response sizes and timeouts.
- **Private analyst workflows** (`/api/cpdi-private`): forwards only the caller's own
  session cookie or bearer token (never the `viewer` token), enforces same-origin and CSRF
  headers, and requires idempotency keys on every mutation (`POST`) with no blind retries.
- **External counterparty submissions** (`/api/cpdi-counterparty`): isolated capability
  cookie restricted to seven portal routes; workspace routes are unreachable.

## Execution profiles & honest boundaries

- **Local demo & development** (`scripts/run_local_demo.py`): primary standalone loopback
  profile. Initializes SQLite state, DuckLake migrations, DANE profile activation, the 6
  SECOP II fixture retained tables, the FastAPI backend, and the Node web/BFF console in a
  single command under `artifacts/local-demo/`.
- **Cloudflare Worker + Container preview** (`deploy/cloudflare/`): single non-root
  container image prewarmed with secret-free public artifacts (22,120 catalog assets,
  DANE market profile activation, and 6 SECOP II fixture tables), fronted by a Cloudflare
  Worker that stamps `CF-Connecting-IP` for per-visitor rate-limit isolation and handles
  cold-start wake-up cleanly. Ephemeral container storage (not durable customer state).
- **Separate production gates**: durable off-host hosting and backups, production
  identity/OIDC, continuous background workers and notification delivery,
  legal/source-rights sign-off for non-CC datasets, and real-customer accessibility
  acceptance remain explicit release gates rather than claims of a local or preview run.
