# Guided decision briefs: implementation and acceptance

2026-09-05 · coverage-gap branch · not a deployed release.

The main investigation tab now starts with a supported business decision, not
catalog results. Three reviewed templates compose existing source reads:

- **Public purchasing:** procurement method + buyer sector; optional second
  department, same-year comparison and separate DANE context.
- **Agricultural supply:** crop/state/cycle production; exact-grain prior-year
  change where supported, plus territorial context. No demand forecast.
- **Tourism landscape:** category/state registration cohorts; deliberately no
  cohort growth rate, occupancy or historical active-stock conclusion.

The typed planner validates the actual released recipe catalog, distinct
departments and year before any read. Unknown templates, SQL/URL/product fields,
unreleased recipes or invalid scope fail closed. A question about software does
not silently become an answer about all procurement. Unsupported decisions are
listed in the brief. Free-form discovery stays optional and does not issue
catalog requests while its tab is inactive.

## Runtime, output and limits

`decision-mission.ts` composes the existing allowlisted API; no new API privilege,
daemon, query engine, source connector or canonical ontology mapping is added.
At most two departments and four sequential recipe reads; two adjacent source
periods per read. The existing server caching, rate/byte/group/time limits and
immutable receipts remain the execution boundary. The browser does not fan out
across all departments or retry a busy/quota-limited source.

The brief contains the executed plan, per-read result/error/not-attempted status,
five highest-volume current-year observations per result, exact-grain changes,
comparison groups, independent DANE context and full source-result receipts.
Each observation carries the source receipts used. Unavailable groups stay null,
and invalid source responses never become observations. DANE context must have
the correct geography and actual same-period values, not merely a success label.

One failed source leaves other results usable. Back-pressure stops queued calls.
Cancellation stops subsequent reads, preserves already received results with a
cancelled status and is also triggered on unmount. The server may finish an
already-started shared fill within its own 45-second deadline; the UI does not
claim that browser abort instantly erases retained server evidence.

`ready_for_review` means the selected reads/context completed, not that every
source is covered or a decision is approved. Missing/stale/quality-limited
results are partial. The browser report remains in memory unless exported as
JSON; it is **not** a saved tenant case, signed decision or server PDF report.
Server source evidence remains retained even if the temporary view is discarded.

## Verification

- Production build, strict TypeScript, 19 Node and 76 Vitest tests passed,
  including 25 mission planning/execution tests.
- The 29 selected API, runtime and OpenAPI boundary tests passed for this
  slice; package boundaries, references, Ruff and formatting passed. This is
  not a new full Python-suite or deployed acceptance claim.
- An isolated Playwright browser test replayed six validated real cached
  source responses, with all upstream API requests intercepted and external
  requests blocked. It did not call the live API, use credentials or deploy.
- The purchasing journey produced four successful read results, 20 source-cited
  observations and two territorial comparisons. The actual downloaded file's
  evidence was reconciled with the replay inputs.
- Agricultural and tourism single-department briefs, chart rendering, mobile
  page overflow, discard, a source failure, a busy source and cancellation were
  checked. Error/busy cases were explicitly synthetic injections into the
  isolated test, not claims of live provider failures.

The local artifacts are under `artifacts/decision-mission-20260905/`; aggregate
inputs, full exports, screenshots and caches are ignored, not Git payloads.
The small secret-free
[browser receipt](../releases/native_stack_r1/decision-brief-browser-verification-2026-09-05.json)
records the exact acceptance scope and eleven passing scenarios.

Reproduce after building the web app and populating the prior slice's bounded
cache. Exporting an expired/missing cached read fails; this helper refuses any
network fetch rather than fabricating a fresh result:

```sh
uv run python -m releases.native_stack_r1.export_decision_browser_replay \
  --state-dir artifacts/coverage-gap-20260905/live-state \
  --output artifacts/decision-mission-20260905/browser-input.json

node apps/web/acceptance/decision-mission-browser.mjs \
  --input artifacts/decision-mission-20260905/browser-input.json \
  --output artifacts/decision-mission-20260905/browser
```

The browser harness requires an installed Playwright/browser runtime, with an
optional `--playwright-module` path for a host-bundled runtime. It starts the
existing built web server only on an ephemeral loopback port and closes it and
the test browser afterward. It is not a replacement BFF or a production fallback.

## Documentation used and remaining work

Implementation follows the existing decision-read contract and the official
[React effect cleanup](https://react.dev/reference/react/useEffect),
[TanStack cancellation](https://tanstack.com/query/latest/docs/framework/react/guides/query-cancellation),
[AbortSignal](https://developer.mozilla.org/en-US/docs/Web/API/AbortSignal/throwIfAborted),
[Playwright mocking](https://playwright.dev/docs/mock) and
[download verification](https://playwright.dev/docs/downloads) documentation.

See `product/FINAL_PRODUCT_PLAN.md` for the full goal. This composition does not activate
sanctions/PEP/judicial/media sources, arbitrary company lookup, buyer-level
concentration or product-specific demand. Next work must close those source and
durable-workflow gaps; more dashboard decoration is not a substitute. Promote
API/Dagster and web/BFF together using the existing runbooks before claiming this
branch is available on the LAN pilot. Do not merge or alter deployed image pins
as an incidental effect of browser testing.
