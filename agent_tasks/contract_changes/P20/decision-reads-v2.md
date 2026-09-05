# Additive decision-read extension

Requested by the user's 2026-09-05 implementation instruction. This is main-agent
integration work, not a legacy parallel package task packet.

Base: main 5f28a58; frozen R1 public routes remain unmodified. The extension is
explicitly enumerated in `apps/api/decision-route-registry.json`. Consumers must
not assume that the frozen R1 OpenAPI file documents this extension. The current
producer and consumer `openapi-current.json` snapshots include both extension
routes. Exact-export and backward-compatibility tests preserve the original
27-route snapshot unchanged. Release bundles hash the current schema.

Concrete limitation: discovery and prepared profile reads cannot execute the
load/validate/analyze/reuse/clean workflow. Three fixed aggregate recipes address
agriculture, tourism registrations and procurement. Producers: P09 planning and
normalization, P07 HTTP/raw evidence, P03 immutable objects, P05 public cache
index, P15 period/context alignment, P22 composition. Consumer: P20 read-only
routes and the analyst web/BFF. No new daemon or storage engine.

GET `/v1/decisions` lists released recipes; GET `/v1/decisions/{recipe_id}`
accepts only a two-digit reviewed department and integer year 2022–2025.
The response contains recipe/version, typed normalized aggregate rows,
within-grain comparisons, source receipts, cache status, cleanup receipt and
independent period-aligned DANE context. Exact units and caveats travel with rows.

Permission is `geography:read`; no general `query:execute` or case/agent write is
granted by the BFF. Query/URL/NIT inputs, unexpected source columns, missing
required counts, oversized groups and mismatched context fail closed. No result
is a compliance clearance or forecast. Public aggregate caches are intentionally
shared and contain no private tenant inputs. Cache mutation is incidental to a
read; durable source evidence is immutable and retained under a storage ceiling.

Migration: separate disposable public cache index version 1; no canonical app,
catalog or DuckLake migration is modified. Retained objects are content-addressed
using P03, not stored in the index. Deployment is opt-in through
`CPDI_DECISION_READS_ENABLED=true`; missing activation remains unavailable.

Fixtures cover schema, privacy projection, count completeness, duplicates,
injection bounds, cache/restart, HTTP failure/staleness, corruption, lock/cooldown,
cancellation/cleanup, public-route allowlisting and geography/year alignment.
