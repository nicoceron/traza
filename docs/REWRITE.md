# Rust rewrite

Living plan. It records the decisions, the conventions every crate follows and the
state of each slice. Outside the Linear milestones: requested directly by the owner on
24 December 2026.

## Goal

One binary, `traza`, that is the server, the interface, the API, the background jobs and
the command line. Run it and open `http://localhost:3000`. No Python, Node, Docker,
DuckDB or Dagster at runtime.

## Fixed decisions

| Decision | Reason |
| --- | --- |
| Keep `migrations/app/p05_*.sql` byte for byte | The production database opens as it is |
| Keep every `/v1` operation in `docs/api/openapi-v1.json` | It is the customer contract and the definition of "every feature" |
| Keep the public paths (`/customers`, `/cases/:id`…) | Saved links keep working |
| Server-rendered HTML (maud) with htmx | One language, deep links and forms that work without scripts |
| SQLite for state, catalogue and loaded tables | One engine inside the binary; FTS5 covers Spanish search |
| No bulk download of government data | Owner's instruction. The mapping and the download plan are complete; the downloader stays locked |

## Crates

| Crate | Owns |
| --- | --- |
| `traza-kit` | Errors, canonical JSON, identifiers, text and number rules, NIT |
| `traza-db` | SQLite, migrations, sessions, permissions, audit chain, idempotency |
| `traza-net` | Outbound HTTP with host policy, budgets and replay |
| `traza-atlas` | Catalogue of government sources, ontology, column mapping, download plan |
| `traza-web` | Request context, extractors, design system, assets |
| `traza-access` | Sign-in, members, invitations, service accounts, billing |
| `traza-cases` | Cases, workflows, policies, review queue, drafts, home |
| `traza-market` | Buyers, companies, contracts by company, list screening |
| `traza-territory` | Geographies, indicators, surveys, briefs, scenarios |
| `traza-geo` | City layers, vector tiles, hexagons, review catalogue |
| `traza-work` | Portfolios, batches, watches, changes, webhooks, usage |
| `traza-research` | Investigations, guarded query, assistant |
| `traza-records` | Documents, extraction, counterparty requests, ownership |
| `traza-reports` | Private lists, retention, reports, shares |
| `traza-admin` | Source operations, meaning review, support, feedback |
| `traza` | Wiring, command line, scheduler, checkpoints |
