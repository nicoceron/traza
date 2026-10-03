# CPDI

Colombian commercial and counterparty intelligence: find customers, compare
suppliers, review relationships, and analyze source-backed market and geographic
evidence. The application uses React/Vite, FastAPI, SQLite application state,
Parquet/DuckDB analytical data, and Dagster workers.

## Current focus

Owner decision, October 3, 2026: finish one workflow before widening anything.

- The workflow is **Encontrar clientes** (`/customers`): public-buyer discovery
  from SECOP plans, processes and contracts.
- Next gates are customer sign-in over HTTPS on the pilot (CEN-30) and use by
  real people (CEN-32). Neither is met yet.
- No new screens, routes or workflows until those gates pass.
- Mapping every source is deferred (CEN-27), not dropped. Until the gates pass,
  a source is mapped only when this workflow needs it. The catalogue, its
  builders and the source-knowledge docs stay in the repository for that later
  work.

The [product plan](docs/product/FINAL_PRODUCT_PLAN.md) still describes the whole
intended product. This section only sets the order of work.

## Start here

- [Product plan](docs/product/FINAL_PRODUCT_PLAN.md): intended workflows and acceptance criteria.
- [Full acceptance matrix](docs/product/ACCEPTANCE_MATRIX_2026_09_30.md): all 116 requirements and 46 screens; dated evidence and remaining gates.
- [Current completion work](docs/product/COMPLETION_2026_10_02.md): implementation, cleanup, verification and outstanding work.
- [Latest integrated release record](docs/product/INTEGRATION_2026_09_30.md): LAN deployment and retained-data evidence.
- [Code and retained data](docs/CODE_AND_RETAINED_DATA.md): how to provision the reviewed metadata closure without copying private state or raw downloads into Git.

## Repository layout

| Directory | Ownership |
| --- | --- |
| `apps/web` and `api` | Analyst application and its allowlisted server gateways |
| `apps/api` | Typed HTTP routes, authorization and orchestration boundaries |
| `apps/dagster` | Durable jobs and sensors |
| `packages` | Contracts, state, source adapters, analytical runtimes and reports |
| `migrations` | Additive, checksummed state migrations |
| `releases/native_stack_r1/data` | Small reviewed outputs and separately provisioned retained metadata |
| `ops` | Runtime configuration, deployment, recovery and operational acceptance |
| `docs/product` | Product contracts and dated acceptance records |
| `spec/native-stack-r1` | Frozen R1 baseline; current extensions live beside their producers |
| `artifacts` | Ignored local receipts and generated output; no production data in Git |

## Verify a checkout

For this installation, run dependency installation, full tests, image builds and
container checks on Pegasus over SSH. Keep the memory-constrained Mac for editing
and lightweight checks; do not start local Docker workloads for CPDI. Run heavy
jobs serially with resources reserved for the existing cluster services.
The [Pegasus development runbook](docs/PEGASUS_DEVELOPMENT.md) records the native
dependencies, shared lock, resource limits and noninteractive tool configuration.

Use Python 3.12, uv and Node 22. Install the frozen dependencies:

```sh
uv sync --frozen --no-group ingest-dlt
npm --prefix apps/web ci
npm --prefix apps/web-contract ci
```

Follow the retained-data document above before running data-dependent checks or
building a release. CI reports those tests as skipped in a code-only checkout;
a skip does not establish data acceptance.

```sh
uv run ruff format --check .
uv run ruff check .
uv run python scripts/check_boundaries.py
uv run python scripts/check_lock.py
uv run pytest -q
uv run pytest -q ops/tests --basetemp artifacts/tmp-ops
npm --prefix apps/web run typecheck
npm --prefix apps/web test
```

Spatial tests use the locked DuckDB version and its official `spatial` extension;
the [CI setup](.github/actions/python-env/action.yml) documents installation.
The current API snapshot has a [side-effect-free exporter](docs/web-integration/README.md).

## Operate

The current installation is a bounded LAN pilot: Thinker serves the web layer
and Pegasus owns the data plane. Use the [K3s runbook](ops/kubernetes/README.md)
and [content-snapshot release procedure](docs/CONTENT_SNAPSHOT_RELEASE.md).
Production identity, source rights, real-customer acceptance, human accessibility
review and off-host recovery are separate release gates. Tests and a healthy
LAN deployment do not establish those gates.
