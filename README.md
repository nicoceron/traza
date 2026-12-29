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

# 3. Launch the client demonstration with live SECOP reads and a local company index
.venv/bin/python scripts/run_local_demo.py --catalog full --skip-secop-fixtures \
  --with-company-directory --with-provisioner
```

The initial seed uses the network and can take several minutes. Once `TRAZA_LOCAL_DEMO_READY` appears, open the following pages.

- **Analyst console**: `http://127.0.0.1:3000/`
- **Territory & market intelligence** (all 33 departments, DANE GDP/population/GEIH/SIPSA/poverty/IPC): `http://127.0.0.1:3000/markets`
- **Public data catalog & ontology coverage** (22,120 reconciled Colombian public sources): `http://127.0.0.1:3000/sources`
- **Public buyer discovery** (SECOP II plans, processes, contracts): `http://127.0.0.1:3000/customers`
- **Geo Analytics review catalog** (121,714 cataloged identities / 40,042 geo candidates): `http://127.0.0.1:3000/geo?tab=review`

The full catalog contains metadata. Buyer search queries only the selected SECOP
fields and rows. The local supplier directory uses a separate bounded Supersociedades
publication. Omitting `--skip-secop-fixtures` also builds six recorded retained tables
for offline development. Those tables are independent of buyer search.

See [the customer guide](docs/product/CLIENT_PILOT.md) for a repeatable demonstration,
end-to-end checks, operator credentials, coverage limits and paid release gates.
Omit `--with-provisioner` unless you need to demonstrate client setup.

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
| `deploy/cloudflare` | Cloudflare Worker and Thinker origin image |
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

## Cloudflare and Thinker deployment

[`deploy/cloudflare/`](deploy/cloudflare/) packages the built React analyst console,
same-origin Node BFF gateways, FastAPI service, pre-seeded catalog (22,120 public assets),
DANE market profile activation, hash-verified 33-department IGAC/DIVIPOLA map boundaries,
and the Supersociedades `6cat-2gcs` company directory (~19,393 candidates)
into a non-root container on [Thinker](deploy/thinker/README.md).
The Cloudflare Worker serves the web assets directly and reaches the API over a
private VPC service and Cloudflare Tunnel. Deploy the matching origin image
and web assets together. Keep Thinker as the only writer.

At image build time, `container_runtime.py prewarm --skip-secop-fixtures` materializes
only secret-free public artifacts (`app.sqlite` has zero tenants or API clients). A separate build stage refreshes or verifies the public company index. On
container start, `serve` restores durable `app.sqlite`, runtime secrets, and saved
reports/documents from the private `traza-state` R2 bucket (via the Worker's authenticated
checkpoint and immutable file routes), starts FastAPI on loopback (`127.0.0.1`), mints a
least-privilege `viewer` bearer token for the BFF, verifies `/api/cpdi-public` end-to-end
readiness, and waits for R2 before confirming private saves. A background
checkpoint (10-second default, 30-second in Thinker Compose) covers other changes. Shutdown also checkpoints on `SIGTERM`.
The [recovery index](deploy/cloudflare/RECOVERY.md) and each referenced object must exist.
A Worker checks the API every minute and maintains seven daily restore points. The [operations runbook](deploy/thinker/README.md) covers independent backups, local notifications and directory refreshes.
Cloudflare serves the production SPA and hashed assets at the edge. API requests,
the OAuth callback and the readiness endpoint continue to the container.
The Worker strips client-supplied `X-Forwarded-For` headers and stamps `CF-Connecting-IP`
so per-visitor rate limits remain isolated behind the container bridge.

### Customer access and billing

[Traza subscriptions](https://traza.nicocerond.workers.dev/suscripcion) offers the
US$99 monthly organization plan. [Customer identity](docs/product/CUSTOMER_IDENTITY.md)
describes registration, administrator onboarding and payment access. Register the
exact callback `https://traza.nicocerond.workers.dev/v1/auth/callback` with the
dedicated Google project. Polar sends signed notifications to
`https://traza.nicocerond.workers.dev/api/polar/webhook` using version 2026-10.
Polar approved Traza on 13 December 2026. The site checks payment and renewal
capabilities before offering checkout. See the [production checks](docs/product/CLIENT_PILOT.md).

For first deployment or rotation, follow the [origin runbook](deploy/thinker/README.md).
Store the Google and Polar configuration on Thinker. The supervisor writes
credentials to private files for the API. The cookie signing key persists
in the R2 checkpoint. Verify the login flow and a backup before releasing.

## Deployment profiles & honest scope

The two active execution profiles are:

1. **Local standalone loopback profile** (`scripts/run_local_demo.py`) for development,
   full E2E evaluation, and offline testing.
2. **Cloudflare Worker and Thinker origin** (`deploy/cloudflare/`) over HTTPS with
   periodic Cloudflare R2 checkpoints (`traza-state`), bundled 33-department boundaries,
   indexed Supersociedades company discovery, live SECOP II buyer discovery, OFAC name comparisons and a manual UN
   reference, and zero-code-change OIDC activation.

The [production record](docs/product/reviews/2026-12-13-production.md)
covers the current release, signed-in document recovery and service limits.
Thinker runs private report generation, document quarantine, ClamAV, text
extraction and scheduled workflows. Keep customer delivery manual. Review the
[source-use decisions](docs/product/reviews/2026-12-13-data-use.md) and
[acceptance requirements](ops/runbooks/PRODUCTION_ACCEPTANCE.md) before
committing to specific coverage, data volumes or availability.
