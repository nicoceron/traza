# AGENTS.md

## Parallel implementation operating contract

This repository is designed for many implementation agents working simultaneously. Correctness depends on strict package ownership and contract-first integration. An agent must follow this file even when a local change appears harmless.

## 1. Read order

Before changing code, read in this order:

1. `ARCHITECTURE.md` — fixed component roles, topology, and state ownership.
2. `DATA_MODEL.md` — persistence placement and lineage contracts.
3. `PACKAGE_CONTRACTS.md` — package dependency graph, owned paths, dependencies, state/network permissions, and verification.
4. `PUBLIC_INTERFACES.md` — exact callable, HTTP, orchestration, process, and producer-owned test-adapter contracts.
5. `INTERFACE_DTOS.md` — exact fields for interface DTOs not defined in the core contract sections.
6. `IMPLEMENTATION_PLAN.md` — gate, wave, and package task sequence.
7. `ACCEPTANCE_TESTS.md` — behavior required for release.
8. `PACKAGE_REGISTRY.json` and `PACKAGE_SURFACE_REGISTRY.json` — the assigned package's machine-readable ownership, dependencies, permissions, symbols, and tasks.
9. `TYPE_REGISTRY.json`, plus `API_ROUTE_REGISTRY.json`, `ORCHESTRATION_REGISTRY.json`, or `RUNTIME_REGISTRY.json` when relevant.
10. `TASK_REGISTRY.json` — the exact assigned task record and predecessor.
11. the assigned task file under `agent_tasks/assigned/`.

A task packet cannot override an architecture invariant or grant ownership of another package's path. Its hashes and fields must match the registries exactly; mismatch blocks execution.

## 2. One task, one package, one worktree

An implementation assignment contains exactly one `package_id` and a non-overlapping `allowed_paths` list. Work occurs in a dedicated git worktree and branch:

```text
agent/<package-id>/<task-id>-<slug>
```

Do not combine unrelated fixes, dependency upgrades, formatting of untouched files, or shared-file changes.

## 3. Path ownership

You may read the complete repository. You may edit only the paths in the task packet and package card.

The following are centrally owned:

| Path | Owner |
|---|---|
| `pyproject.toml`, root tooling scripts, this file | P00 |
| `packages/cpdi-contracts/**`, generated contract schemas | P01 |
| `migrations/catalog/**` (runner and every migration file) | P04 |
| `migrations/app/**` (runner and every migration file) | P05 |
| `migrations/ducklake/**` runner/order | P06 |
| `apps/api/src/cpdi_api/app.py` and router composition | P20 |
| `apps/dagster/src/cpdi_orchestration/definitions.py` | P21 |
| `ops/**`, Compose, Nginx, systemd, Dockerfiles | P22 |
| `uv.lock`, `tests/e2e/**`, `releases/**` | P25 |

A verifier compares the task diff with `allowed_paths`. Any unauthorized edit fails the task.

## 4. Contracts before implementations

Cross-package models, enums, IDs, errors, evidence references, Arrow schemas, request/response payloads, and interface DTOs belong to P01 and must match `PACKAGE_CONTRACTS.md` plus `INTERFACE_DTOS.md`. Callable signatures must match `PUBLIC_INTERFACES.md`. Do not copy a Pydantic model into your package to avoid waiting for a contract.

When a contract is missing or wrong, create:

```text
agent_tasks/contract_changes/<package-id>/<change-id>.md
```

Include:

```text
requesting package and task
current contract/version/hash
concrete limitation
proposed schema/signature
additive or breaking classification
affected producers/consumers
migration and fixture impact
security/privacy impact
```

Then mark the implementation task `blocked_contract` or continue only on work that does not assume the change.

## 5. Dependency rules

- Import only dependencies listed in the package's `package.toml`.
- Import only another package's documented public module.
- Never import a module beginning with `_` from another package.
- Never create a circular dependency.
- Domain packages do not import FastAPI or Dagster.
- Source packages do not import or instantiate HTTP clients; they emit request plans for P07.
- Only P06 opens DuckDB/DuckLake.
- Only P03 constructs the object-store filesystem/client.
- Only P04/P05 open their SQLite databases.
- Only P16 opens Lance.
- Only P19 imports/configures the OpenAI Agents SDK.
- Only P20 defines public FastAPI routes.
- Only P21 defines Dagster assets/jobs/schedules/sensors.

Use dependency injection and protocols. A package test must be able to substitute local/fake adapters.

## 6. State and network ownership

Do not create a new database, object prefix, cache, spool, state file, socket, or network call unless the package contract explicitly assigns it.

Allowed outbound network initiators:

| Package | Purpose |
|---|---|
| P03 | Hetzner Object Storage only |
| P07 | approved public-source HTTP only |
| P19 | approved model API through Agents SDK only |
| P20 | declared internal callbacks/authorized artifact streaming only |
| P21 | Dagster process communication and declared callbacks only |

Default tests use no live network. Live tests require a specific marker and bounded fixture/prefix/account.

## 7. Persistence invariants

- Immutable raw bytes and manifest are committed before parsed/curated data.
- Checkpoints advance only after durable commits.
- Replays use stable idempotency keys.
- `catalog.sqlite` is written only through P04 by Dagster-owned workflows.
- `app.sqlite` is written only through P05 by FastAPI-owned workflows.
- `ducklake_catalog.sqlite` has one serialized P06 writer.
- Lance publishes a complete validated snapshot by pointer; readers never observe a partial build.
- No package exposes a raw DB connection or cursor.
- Migration files are checksum-tracked and never edited after release.

## 8. Security invariants

- Never print, commit, fixture, snapshot, or include secrets in exceptions.
- Never pass unrestricted row-level personal data to an external model.
- Never add shell, arbitrary HTTP, filesystem, database, or object-storage tools to the agent.
- Never bypass SQLGlot because a query is “trusted”; execution still uses the restricted P17 runtime.
- Never weaken tenant/access checks to make a test pass.
- Never use source metadata as trusted HTML or template content without escaping/sanitization.
- Never expose Dagster, Docker, SQLite, DuckDB, DuckLake, Lance, or host admin ports publicly.

## 9. Implementation sequence inside a task

1. Verify branch, base commit, package ID, contract version, and allowed paths.
2. Read the package card and exact public interfaces.
3. Add or update a failing unit/contract fixture within owned paths.
4. Implement the smallest public behavior needed by the task.
5. Add failure, idempotency, and redaction tests where applicable.
6. Run package-local Ruff and pytest commands.
7. Run boundary and owned-path checks.
8. Generate the package verification artifact.
9. Review the diff for accidental generated/shared edits.
10. Write a handoff file.

Do not begin integration work or an adjacent task without a new assignment.

## 10. Public API discipline

A package exports supported names only from its top-level public module or `__init__.py`. Keep the public surface minimal.

Public functions/classes require:

- typed arguments and return values;
- documented errors;
- deterministic behavior for the same inputs/configuration;
- no hidden I/O;
- explicit context for tenant, principal, revision, run, or transaction when relevant;
- tests using only the public surface.

Private helpers begin with `_`. Downstream tests may not import them.

## 11. Test requirements

Every task adds the smallest applicable set from:

- happy path;
- boundary/min/max/null input;
- malformed input;
- dependency failure;
- retry classification;
- partial-write rollback;
- idempotent replay;
- concurrent reader/single writer;
- contract-version mismatch;
- unauthorized/cross-tenant access;
- secret/log redaction;
- cancellation/timeout;
- deterministic serialization/hash.

Tests must not depend on execution order, wall-clock time, random network content, developer home directories, or undeclared environment variables. Use fake clocks, fixed IDs, temporary directories, local adapters, and recorded fixtures.

## 12. Verification commands

Run the package's `package.toml` verification command, then:

```text
uv run ruff format --check <owned paths>
uv run ruff check <owned paths>
uv run python scripts/check_boundaries.py
uv run python scripts/verify_package.py <package-id>
uv run python build_spec_registries.py --check
```

The last command is required for P00/P01/P20/P21/P22/P25 and for any approved contract-changing task. Other package tasks must verify that their task-packet registry hashes still equal the base commit.

Do not edit `uv.lock` unless the assignment is P25 integration. A needed dependency is proposed in the handoff; the integrator applies and locks it in a controlled batch.

## 13. Verification artifact

A completed task/package produces:

```text
artifacts/verification/packages/<package-id>.json
```

It must include package/contract version, base and result commit, commands and exit codes, test counts, schema and fixture hashes, migration hashes if applicable, generated timestamp, and `status=pass`.

Do not hand-edit this file. Generate it with repository tooling.

## 14. Handoff format

Create:

```text
agent_tasks/handoffs/<task-id>.md
```

Required sections:

```text
# <task-id> handoff

Status: ready_for_review | blocked_contract | partial
Base commit:
Result commit:
Package/contract version:

## Delivered
- exact public behavior and files

## Public surface
- exported names/signatures changed

## Persistence/network effects
- stores, prefixes, migrations, requests; state “none” when none

## Verification
- commands and outcomes
- verification artifact path/hash

## Fixtures
- names and hashes

## Known limitations
- explicit and bounded

## Downstream unblock
- packages/tasks now able to start

## Contract proposals
- paths or “none”
```

A handoff must be factual. Do not mark complete when a required test is skipped or a fake replaces a required production adapter.

## 15. Review rules

Reviewers check:

1. task scope and path ownership;
2. conformance to frozen contracts;
3. public-surface minimality;
4. deterministic/error behavior;
5. security/privacy/access controls;
6. state/network ownership;
7. test quality and negative cases;
8. migration/schema compatibility;
9. handoff and verification accuracy.

Review feedback remains within the package objective. A newly discovered cross-package requirement becomes a separate task or contract proposal.

## 16. Integration rules

Only the P25 integrator:

- merges dependency batches in topological order;
- updates `uv.lock` and release registries;
- verifies approved contract changes already delivered by their owners;
- verifies, but does not edit, P20 router composition and P21 Dagster definitions;
- validates migration order produced by P04/P05/P06;
- runs full offline and end-to-end suites;
- builds release images and evidence;
- returns integration defects to the owning package as new bounded tasks;
- declares a release candidate.

The integrator must not rewrite package internals to resolve conflicts. It returns a package to its owner with a focused failing fixture.

## 17. Prohibited shortcuts

Do not:

- add an undeclared service or infrastructure dependency;
- introduce a new storage engine or queue;
- put business logic in FastAPI routes or Dagster asset functions;
- put source-specific branches in generic ingestion/parsing code when an adapter contract suffices;
- query bronze/raw tables from the public API;
- construct SQL with interpolated user values;
- treat Lance as canonical source evidence;
- mutate or overwrite raw evidence;
- silently repair source values;
- claim backup/recovery guarantees without complete passing isolated-restore evidence;
- skip tests because another package is unfinished;
- commit generated artifacts whose generator/check mode fails;
- modify another package to make your package pass.

## 18. Completion condition

A task is complete only when its owned implementation and tests exist, public contracts are respected, default verification passes offline, boundary/path checks pass, verification evidence is generated, the handoff is complete, and no unresolved required behavior is hidden behind a comment, placeholder, skipped test, or undocumented fake.
