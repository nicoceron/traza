# SPEC_INDEX.md

## Native-stack first-release specification

Start here. This package contains one coherent implementation baseline; there is no alternate architecture path inside the specification.

## Reading and authority order

1. `REQUIREMENTS.md` — product, safety, reliability, and release requirements.
2. `ARCHITECTURE.md` — fixed component roles, topology, data flow, stores, trust boundaries, and technical decisions.
3. `DATA_MODEL.md` — logical model, physical placement, row contracts, and persistence rules.
4. `PACKAGE_CONTRACTS.md` — P00–P25 ownership, dependency graph, allowed paths/state/network, and package verification.
5. `PUBLIC_INTERFACES.md` — exact callable protocols, repository methods, HTTP routes, Dagster names, runtime/process contracts, and producer-owned test-adapter matrix.
6. `INTERFACE_DTOS.md` — exact P01 DTO fields used by the callable interfaces.
7. `IMPLEMENTATION_PLAN.md` — gates, waves, granular task ledger, deployment, testing, and release sequence.
8. `ACCEPTANCE_TESTS.md` — non-waivable package/product/security/reliability/UAT release gates.
9. `AGENTS.md` — mandatory operating rules for parallel implementation agents.

Machine-readable dispatch and verification artifacts:

- `PACKAGE_REGISTRY.json` — package DAG, exclusive paths, state/network permissions, verification command.
- `INTERFACE_REGISTRY.json` — producer/consumer contract graph.
- `TYPE_REGISTRY.json` — every public symbol, owner, source, kind, and definition hash.
- `API_ROUTE_REGISTRY.json` — exact HTTP routes, auth, permissions, DTOs, idempotency, service calls, and OpenAPI exposure.
- `ORCHESTRATION_REGISTRY.json` — exact Dagster assets, upstreams, jobs, schedules, sensors, run tags, and concurrency pools.
- `RUNTIME_REGISTRY.json` — exact processes, listeners, state paths, object prefixes, edge modes, and one-writer rules.
- `TASK_REGISTRY.json` — one bounded, sequentially verifiable task record for every implementation task.
- `PACKAGE_SURFACE_REGISTRY.json` — per-package symbols, produced/consumed interfaces, tasks, permissions, and handoff targets.
- `SPEC_VALIDATION.json` — deterministic cross-document validation result.
- `AGENT_TASK_TEMPLATE.yaml`, `HANDOFF_TEMPLATE.md`, `CONTRACT_CHANGE_TEMPLATE.md` — dispatcher and handoff schemas.

`build_spec_registries.py --check` must pass before a task packet is issued or a release bundle is accepted. Generated registries are never hand-edited.

## Fixed component ownership

```text
Cloudflare              edge
Nginx                   reverse proxy
FastAPI                 application/API
Dagster                 orchestration
Polars/PyArrow          ingestion and deterministic transforms
DuckDB                  analytical compute
DuckLake                structured lake catalog/versioning
Parquet/GeoParquet      structured object-storage files
Lance                   document/full-text/vector projection
SQLite                  lightweight catalog/application/orchestration state
SQLGlot                 SQL AST policy
OpenAI Agents SDK       constrained reasoning over typed tools
Jinja2/WeasyPrint       deterministic HTML/PDF reporting
Hetzner                 VPS compute and object storage
Tailscale               private administration
Docker Compose/systemd  application process lifecycle
```

## Implementation start rule

No production package starts until P00 passes and P01 contract version 1.0 schemas are generated. A dispatcher then allocates tasks only when their dependencies are merged and passing. Every task receives one package, one worktree, exclusive paths, fixed contract hashes, required fixtures, exact verification commands, and a handoff destination.

## Integration rule

P25 alone updates `uv.lock`, release registries, end-to-end tests, and release bundles. P20 exclusively owns API composition; P21 exclusively owns Dagster `Definitions`. P25 verifies those compositions and returns defects to the owner instead of editing producer paths.

## Launch posture

The target is a lean single-VPS production stack with private bulk storage, direct Nginx ingress first, Cloudflare-ready edge configuration, Vercel frontend integration, one writer per mutable store, and Litestream replication of every mutable local database with evidence-gated off-host recovery claims.
