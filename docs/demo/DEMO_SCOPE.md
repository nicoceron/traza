# CPDI demo scope

Status: superseded; the active runtime is the home K3s LAN pilot

This document is retained only as a historical record of the earlier disposable
demo boundary. It is not the active delivery target. The active source and
runtime requirements are recorded in
`releases/native_stack_r1/SOURCE_INTEGRATION.md`,
`releases/native_stack_r1/data/priority-source-portfolio.json`, and
`docs/PILOT_OPERATING_PROFILE.md`. Current live evidence is in
`ops/kubernetes/LIVE_RECEIPT.md`.

This profile described a Colombian Public Data Intelligence Platform demonstration
without a production-readiness claim. The production acceptance record remains
unchanged until replacement evidence is generated; the deferrals below are no
longer treated as accepted scope reductions.

## Historical runtime described by this file

- The earlier profile expected the API and Dagster services in local Docker
  Compose.
- It expected a separately hosted browser interface.
- Only bounded public-source requests are permitted during the demo.
- The agent remains disabled unless a separately approved demo enables it.

That topology is no longer current. The accepted pilot now runs the web/BFF on
Thinker and the API, Dagster, and retained data on Pegasus. It is available over
LAN HTTP at `http://192.168.80.178/`; Cloudflare is stopped and Vercel is not
the active runtime target.

## Demo gate disposition

| Production gate | Demo disposition | Demo evidence required |
|---|---|---|
| G7: human UAT and accessibility | Reduced demo gate | Deploy the Vercel interface, run automated accessibility checks, complete keyboard/high-zoom checks, and record one guided analyst/steward walkthrough. This is not representative production UAT. |
| G8: production load, cost, and live-source testing | Reduced demo gate | Run a bounded Docker load profile and bounded live smoke requests against selected Socrata, DANE/NADA/SIPSA, ArcGIS, and DANE web endpoints. Do not claim production SLOs or cost capacity. |
| G9: off-host restore and RPO/RTO | Deferred to production backlog | The demo may run without off-host backup. It must remain disposable and must not contain irreplaceable human decisions or production state. |
| G10: legal, privacy, source terms, and release approval | Deferred to production backlog | The demo is not a production, regulated, certified, or unrestricted public-data release. Existing safety controls remain in force: no secret exposure, no unrestricted personal-data handling, no legal conclusions, and no redistribution that conflicts with known source restrictions. |

## Data acquisition policy

The demo is metadata-first, API-first, and selectively materialized. It does not
download every discovered dataset.

### Tier 0: catalog only

Retain metadata, schema, access endpoints, retrieval time, provenance, access
classification, and observed errors for the broad catalog. No row download is
required.

### Tier 1: bounded live preview

Use an upstream API for a small deterministic sample, count, freshness check, or
filtered preview when the source supports it. Apply host rate limits, byte/row caps,
timeouts, retries, and explicit error receipts.

### Tier 2: selective local materialization

Materialize only datasets selected for a concrete demo journey. Store immutable raw
evidence and a manifest first, then convert the selected revision to Parquet or
GeoParquet for repeatable local joins and fast analysis.

Materialization is justified when at least one of these conditions applies:

- the same dataset is queried repeatedly;
- the demo needs cross-source joins, profiling, maps, metrics, or forecasting;
- the upstream API is slow, unstable, rate-limited, paginated awkwardly, or lacks
  required server-side filtering;
- an exact source revision must be reproduced later;
- replacement or schema drift must be detected;
- upstream terms permit preservation but availability cannot be assumed.

### Tier 3: approved analytical projection

Create a silver/gold table, search index, metric, or report input only for a named
demo use case with explicit lineage and quality checks. Source metadata and field
names alone never justify joins or semantic claims.

## Request-path rule

The public request path must not depend exclusively on a government API being live.
Direct API calls are suitable for discovery and bounded previews. Demonstration
claims, cross-source joins, and repeatable metrics should use a pinned selected
revision or cached projection with source evidence.

## Current corpus disposition

The existing 213 hash-verified Socrata materializations may be reused. They do not
need to be downloaded again. They remain external bronze, review-required, and not
automatically queryable. The demo should promote only the small subset required by
its selected journeys.
