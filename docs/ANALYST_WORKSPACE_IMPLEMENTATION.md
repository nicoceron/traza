# Analyst workspace implementation · 2026-09-04

## Delivered scope

The public analyst workspace remains a read-only client of the existing connected
backend. This release changes the working interface and adds bounded analytical
flows; it does not represent new source ingestion or complete compliance coverage.

- React/Vite and TanStack Router/Query/Table retained. Official shadcn Sheet,
  Dialog, Command, Tabs and Button source installed through its CLI. Tailwind v4
  utilities added without replacing the application's existing reset. Light
  analytical surfaces, dark navigation, Spanish coverage/financial labels and
  Colombian numeric formatting. No commercial template code or demo records copied.
- Workspace command search routes to company or catalog searches. Query updates
  synchronize with the forms. Company tabs have Radix keyboard semantics.
- A shared evidence sheet exposes exact receipt/revision IDs, reference dates,
  access classification and HTTPS producer links. Missing links remain explicit.
  Financial cells, procurement rows and graph counterparts open their receipts.
- Procurement is filtered and ordered over the retrieved window before pagination
  (20 counterparts per page). All retrieved counterparties are reachable; the old
  150-counterparty display truncation is removed. Graph rendering remains capped
  at the 80 most frequent counterparts with an equivalent keyboard-accessible list.
- Territory comparisons fetch only the second selected department. Six curated
  DANE indicators require the same metric version, DIVIPOLA level/version, unique
  period observations and finite numeric values. National GEIH/IPC are not used as
  local comparison estimates. Missing values are not coerced to zero. Differences
  in percentages are percentage points; arithmetic precedes display rounding.
- Guided investigations execute real public reads for one explicitly selected
  company, at most five 100-row relationship pages, and optionally one department.
  The UI stages follow completed requests, with actual AbortSignal cancellation
  and a 60-second overall deadline. Repeated cursors, oversized pages, unrelated
  relationships and mismatched subjects fail closed. A capped result is marked
  incomplete, never presented as the company's entire history.
- A temporary dossier retains the fetched public evidence in component memory.
  It can be exported to JSON with its limits, source receipts and unqueried
  families, or discarded. No localStorage, new database, shared case, worker or
  scheduled monitoring has been introduced. Navigation/unmount aborts the run and
  drops its temporary result. Other public-profile query cache entries expire
  through the existing TanStack Query garbage-collection policy.

## Important product boundary

Guided consultation is **not** arbitrary natural-language analytical execution.
The discovery tab still returns a rule-based plan and catalog candidates, not an
answer inferred from metadata. Territory chosen for a company is analyst-selected
context, not an asserted domicile or identity join. Financial changes and relation
frequencies are descriptive, not compliance or investment verdicts.

Shared cases, user accounts/roles, server-side report ownership, approval writes,
background monitoring, and arbitrary persisted investigation jobs require the
authenticated product surface. The existing public BFF GET allowlist and server
credential boundary are unchanged. No bearer is delivered to the browser and no
public write route was added to simulate these features. Sanctions, PEP, judicial
and adverse-media screening remain explicitly outside connected coverage.

## Resource and release policy

Web remains on Thinker (256 MiB / 250m container limits); API, existing data and
Dagster remain on Pegasus. No new service, data copy, hosted LLM, paid dependency,
backup bucket or bulk download is required. Charts, graph and map libraries remain
lazy chunks; Vite's >500 KB warning applies to these separate visualization chunks.

Git contains code, lockfiles, small synthetic tests, license notices, this document
and redacted acceptance records only. Do not commit dist, node_modules, registry
credentials, source rows, exported dossiers, Parquet, XLSX or container image blobs.

## Verification

Run `npm --prefix apps/web run typecheck` and `npm --prefix apps/web test`.
The suite includes real SVG bar rendering, emitted MapLibre worker checks, public
proxy denial tests, strict comparison tests and bounded/cancelled investigation
tests. Live acceptance additionally checks comparison, graph/table receipts,
company navigation, temporary dossier disposal, responsive layout and deployed
image identity. This is technical acceptance, not a completed human UAT gate.

## Documentation used

- [shadcn Vite integration](https://ui.shadcn.com/docs/installation/vite)
- [shadcn manual installation](https://ui.shadcn.com/docs/installation/manual)
- [shadcn Sheet](https://ui.shadcn.com/docs/components/radix/sheet)
- [shadcn Command](https://ui.shadcn.com/docs/components/radix/command)
- [Radix Dialog](https://www.radix-ui.com/primitives/docs/components/dialog)
- [Radix Tabs](https://www.radix-ui.com/primitives/docs/components/tabs)

The UI component license is retained next to the installed source. The existing
`INTELLIGENCE_WORKSPACE_DESIGN.md` remains the wider product roadmap; this document
is the exact implementation boundary for this release.
