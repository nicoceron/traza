# Traza

**Evidence-first Colombian public-data intelligence** (internally packaged under `cpdi`,
successor to `co/acc`).

Traza turns Colombia's fragmented public procurement records, official statistics,
territorial divisions, corporate registries, and compliance lists into auditable,
source-backed decision workflows: **find public buyers**, **compare suppliers**,
**review counterparty relationships**, and **analyze territorial markets**. Every view
preserves its exact upstream source, revision digest, scope, and coverage gaps—missing
data is never turned into a clearance or an invented national total.

Built as a resource-bounded modular monolith with React 19 / Vite, TanStack, ECharts,
MapLibre GL, same-origin Node BFF gateways, FastAPI, SQLite (checksummed additive
migrations), zstd Parquet + DuckDB/DuckLake (with accent-insensitive Spanish full-text
search), and Dagster workers.

## Quickstart (local demo)

Requirements: **Python 3.12**, **[uv](https://docs.astral.sh/uv/)**, and **Node.js 22**.
No Docker, Kubernetes cluster, or external credentials are needed.

```sh
# 1. Install locked Python and web dependencies
uv sync --frozen --no-group ingest-dlt
npm --prefix apps/web ci
npm --prefix apps/web-contract ci

# 2. Install the DuckDB spatial extension matching the locked DuckDB version
uv run python -c "import duckdb; c = duckdb.connect(); c.execute('INSTALL spatial FROM core'); c.close()"

# 3. Launch the full local demo (API + analyst web console + real Colombian public data)
uv run python scripts/run_local_demo.py
```

Once `TRAZA_LOCAL_DEMO_READY` appears (~10 seconds on first run), open:

- **Analyst console**: `http://127.0.0.1:3000/`
- **Territory & market intelligence** (all 33 departments, DANE GDP/population/GEIH/SIPSA/poverty/IPC): `http://127.0.0.1:3000/markets`
- **Public data catalog & ontology coverage** (22,120 reconciled Colombian public sources): `http://127.0.0.1:3000/sources`
- **Public buyer discovery** (SECOP II plans, processes, contracts): `http://127.0.0.1:3000/customers`
- **Geo Analytics review catalog** (121,714 cataloged identities / 40,042 geo candidates): `http://127.0.0.1:3000/geo?tab=review`

Pass `--catalog full` to also seed all 8,390 Datos Abiertos (`datos.gov.co`) and 13,730
ICDE/external metadata records into the local SQLite catalog (persisted under
`artifacts/local-demo/`, ~40 seconds on first seed and instant on restart). The launcher
also materializes all 6 SECOP II retained-table pipelines from their checked-in recorded
fixtures under `artifacts/local-demo/work/tables/`, verified with signed manifests and
Spanish full-text search indexes.

## Colombian public-data coverage

All counts below come directly from hash-verified manifests checked into this repository
under `releases/native_stack_r1/data/` and `fixtures/sources/socrata/secop/`:

| Domain | Verified scope in repository | Primary sources |
| --- | --- | --- |
| Public-data catalog | **8,390** Socrata datasets (**3.258B** source-reported rows, 0 count gaps) + **13,730** external/geospatial records (**22,120** ontology-tracked resources) | Datos Abiertos Colombia (`datos.gov.co`), ICDE GeoNetwork, ICDE WMS/WFS/WMTS, 72 institutional source frontiers (DANE, DIAN, BanRep, SECOP, Supersociedades, INVIMA, IDEAM, IGAC, Contraloría, Rama Judicial) |
| Territory & market profiles | **9,316** DIVIPOLA units (33 departments, municipalities, populated centers) + **11** department & national DANE metrics pinned to **10** source revisions | DANE DIVIPOLA, National Accounts GDP, Population Projections, CENU, Monetary Poverty, IPC, GEIH, SIPSA |
| Public procurement (SECOP II) | **6** retained-table definitions (`secop.processes`, `secop.contracts`, `secop.plans`, `secop.contract_changes`, `secop.bids`, `secop.suppliers`) with DIAN mod-11 NIT validation, UNSPSC normalization, DIVIPOLA lookups, PII exclusion at `$select`, and Spanish FTS | Agencia Nacional de Contratación Pública – Colombia Compra Eficiente (CC BY-SA 4.0) |
| Geospatial analytics | **121,714** cataloged source-foundation identities (**40,042** geospatial candidates) + city-layer builder (Hilbert GeoParquet, Mapbox Vector Tiles, H3 hexbins) | DANE MGN/Census, Catastro Bogotá, SIMUR, IDIGER, SDP Open Data |
| Counterparty & compliance | Bounded read-through lookups, Supersociedades / RUES directory pipeline, OFAC SDN & UN Consolidated screening, versioned cases & KYB portal | Supersociedades, RUES, OFAC, UN Security Council |

## Architecture & documentation

- **[Architecture overview](docs/ARCHITECTURE.md)**: system diagram, design principles,
  the `P00`–`P25` enforced package graph, credential boundaries, and data pipelines.
- **[Retained tables (SECOP II)](docs/RETAINED_TABLES.md)**: streaming Parquet/DuckDB
  table builds, key normalizers, atomic revisions, and schema-drift controls.
- **[Geo Analytics](docs/GEO_ANALYTICS.md)**: city-layer pipelines, MVT tiles, H3
  hexbins, and the geospatial review catalog.
- **[Product plan](docs/product/FINAL_PRODUCT_PLAN.md)** & **[Analyst UI](docs/ANALYST_PRODUCT_UI.md)**:
  decision workflows, scope invalidation, and acceptance criteria.
- **[Code versus retained data](docs/CODE_AND_RETAINED_DATA.md)**: how optional large
  derived metadata indexes (`source-foundation`, `survey-discovery`) and runtime state
  stay out of Git while remaining hash-verifiable.

## Repository layout

| Directory | Ownership |
| --- | --- |
| `apps/web` and `api` | React/Vite analyst console and four allowlisted same-origin Node BFF gateways |
| `apps/api` and `apps/web-contract` | Typed FastAPI routes, OpenAPI schema snapshots, and generated TypeScript client |
| `apps/dagster` | Durable background jobs and sensors |
| `packages` | 20 domain packages (`cpdi-contracts`, `cpdi-lakehouse`, `cpdi-geography`, `cpdi-source-*`, etc.) |
| `migrations` | Checksummed additive SQLite & DuckLake migrations |
| `releases/native_stack_r1/data` | Hash-verified public catalogs, DIVIPOLA, DANE profiles, ontology mappings, and geo review catalog |
| `fixtures` | Recorded 50-row SECOP II fixtures, contract vectors, and SQL guard fixtures |
| `deploy/cloudflare` | Cloudflare Worker + Container deployment (`Dockerfile`, `container_runtime.py`, `wrangler.jsonc`) |
| `scripts` | Local demo launcher (`run_local_demo.py`), boundary/lock/reference verifiers, and E2E scripts |
| `ops` | Runtime entrypoints, retained-table & geo CLIs, and operational contract tests |
| `spec/native-stack-r1` | Frozen R1 architectural baseline contracts |
| `tests` | End-to-end integration and foundation verification suites |
| `artifacts` | Git-ignored local demo state, temp directories, and build receipts |

## Verify a checkout

Run the full local quality, contract, web, and offline test suites:

```sh
uv run ruff format --check .
uv run ruff check .
uv run python scripts/check_boundaries.py
uv run python scripts/check_lock.py
uv run python scripts/check_references.py --all
uv run python scripts/export_lock_report.py --check
uv run pytest -q
uv run pytest -q ops/tests --basetemp=artifacts/tmp-ops
npm --prefix apps/web-contract run typecheck
npm --prefix apps/web run typecheck
npm --prefix apps/web test
npm --prefix deploy/cloudflare run typecheck
```

Tests marked `@pytest.mark.retained_data(...)` require optional git-ignored derived
indexes documented in [docs/CODE_AND_RETAINED_DATA.md](docs/CODE_AND_RETAINED_DATA.md)
and are reported as skipped in a code-only checkout.

## Cloudflare live preview deployment

[`deploy/cloudflare/`](deploy/cloudflare/) packages the built React analyst console,
same-origin Node BFF gateways, FastAPI service, pre-seeded catalog (22,120 public assets),
DANE market profile activation, hash-verified 33-department IGAC/DIVIPOLA map boundaries,
the Supersociedades `6cat-2gcs` company directory (~19,393 Colombian companies), and all 6
SECOP II fixture tables into a single non-root Cloudflare Container fronted by a Cloudflare
Worker (`TrazaContainer`) with durable Cloudflare R2 state persistence (`traza-state`).

```sh
npm --prefix deploy/cloudflare ci
npm --prefix deploy/cloudflare run typecheck
npm --prefix deploy/cloudflare run deploy
```

At image build time, `container_runtime.py prewarm --with-company-directory` materializes
only secret-free public artifacts (`app.sqlite` has zero tenants or API clients). On
container start, `serve` restores durable `app.sqlite`, runtime secrets, and saved
reports/documents from the private `traza-state` R2 bucket (via the Worker's allowlisted
`ContainerProxy` outbound bridge), starts FastAPI on loopback (`127.0.0.1`), mints a
least-privilege `viewer` bearer token for the BFF, verifies `/api/cpdi-public` end-to-end
readiness, and syncs state back to R2 periodically and on `SIGTERM` before container sleep.
The Worker strips client-supplied `X-Forwarded-For` headers and stamps `CF-Connecting-IP`
so per-visitor rate limits remain isolated behind the container bridge.

### Enabling OIDC login on Cloudflare

OIDC login (Google OAuth 2.0, Auth0, Clerk, Microsoft Entra, etc.) is pre-wired and stays
fail-closed until configured. Register `https://<your-origin>/v1/auth/callback` at your
OIDC provider, then set the issuer/client ID in `deploy/cloudflare/wrangler.jsonc` (or as
Wrangler secrets) and push the client secret:

```sh
npx --prefix deploy/cloudflare wrangler secret put CPDI_OIDC_ISSUER
npx --prefix deploy/cloudflare wrangler secret put CPDI_OIDC_CLIENT_ID
npx --prefix deploy/cloudflare wrangler secret put CPDI_OIDC_CLIENT_SECRET
npm --prefix deploy/cloudflare run deploy
```

The cookie signing secret (`oidc-cookie-secret`) is generated automatically and persisted
in the private `traza-state` R2 bucket across restarts (or may be overridden via
`wrangler secret put CPDI_OIDC_COOKIE_SECRET`).

## Deployment profiles & honest scope

The two active execution profiles are:

1. **Local standalone loopback profile** (`scripts/run_local_demo.py`) for development,
   full E2E evaluation, and offline testing.
2. **Cloudflare Worker + Container deployment** (`deploy/cloudflare/`) over HTTPS with
   durable Cloudflare R2 persistence (`traza-state`), bundled 33-department boundaries,
   live Supersociedades company discovery, live SECOP II buyer discovery, live OFAC/UN
   screening, and zero-code-change OIDC activation.

Production off-host backup/restore drills, continuous background workers (Dagster daemon),
outbound email/webhook delivery, ClamAV scanning, source-terms review for non-CC datasets,
and real-customer accessibility review remain explicit release gates before any paid
production launch.
