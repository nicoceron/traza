# Native-stack R1 known risks

- The corpus registry covers 213 hash-verified Socrata datasets and 32,305,529 rows, but it deliberately does not claim that these are all Colombian or DANE public datasets.
- All 213 datasets remain `external_bronze_only`, `review_required=true`, `auto_queryable=false`, and `public_api_exposed=false`. Metadata names are not treated as proof of content or fitness.
- Field-name inspection found privacy/sensitivity signals in 128 datasets. This is a triage signal, not a legal classification; row-level release review is still mandatory.
- Six API domains are degraded with typed 503 responses because no reviewed gold view, metric registry, document index, geography profile, released report pipeline, or enabled agent policy is promoted yet. Catalog discovery and core state are ready.
- The agent is disabled at launch. The implementation proves deterministic guardrails and a safe-query vertical slice, not production model quality.
- `LITESTREAM_ENABLED=false`. There is no automatic off-host RPO/RTO for mutable SQLite or Dagster state. Production-grade recovery is blocked until off-host replication and an isolated restore drill pass.
- The release bundle cannot replace current legal, source-terms, privacy, representative-user UAT, Hetzner object-store capability, TLS, DNS, or operational sign-off at the deployment date.
- Supply-chain evidence is point-in-time. The digest-pinned UBI 9 Micro API and Dagster runtimes currently scan at zero critical and zero high findings and retain SPDX SBOMs, but they still require continuous rescanning and a controlled base refresh when Red Hat publishes security updates.
- The generated golden report artifact proves deterministic rendering on the acceptance fixture; it does not make every future source claim true. Every material report claim still requires evidence verification.
- No TimesFM or other foundation model was trained. Forecasting should be introduced only for versioned, quality-approved time series with backtesting and decision-specific error tolerances.
