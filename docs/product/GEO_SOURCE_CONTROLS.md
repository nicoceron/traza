# Geographic source controls

This extension implements manual per-layer quarantine, withdrawal and reviewed
restoration for the 16 retained city layers (R066/R070/R071, C128, S34/S40). It
reuses P05 source-operation decisions, receipts, permissions and meaning reviews.
It does not introduce another registry, mutate retained artifacts, or infer
automatic schema/meaning drift from transport errors, age or row counts.

The closed P01 `geo:<layer_id>` bindings correspond one-to-one to the P14 reviewed
specifications. P22 derives source, scope, vintage, budgets and retained proof
from those existing owners. A restore needs a positively verified current
manifest, matching specification and artifact integrity, plus the normal
privileged decision and current meaning-review checks. Operational availability
does not approve rights, legal use, freshness or universal coverage.

P20 gates the primary layer before and after every read. A blocked layer remains
visible as unavailable in the catalog; unaffected layers remain usable. Ordinary
census analysis explicitly marks blocked hazard exposures unavailable while
preserving census totals and other hazards. A retained brief instead requires
every explicitly selected primary and related revision: no dependency is silently
omitted. Its final P05 write checks those same bindings inside the existing write
transaction. Retained case/report bytes remain readable under their normal
permissions, with separately requested exact-revision impact annotations.

Only validated `city-brief/1` market evidence contributes geographic impact. The
primary and related layer IDs come from its exact retained snapshots, never the
current layer head or every market evidence item. Existing tenant/case permission,
revision and content-hash checks remain required.

Managed tiles and analytics use `Cache-Control: no-store`; the BFF cannot serve a
tile from an authority-bypassing LRU. New client URLs use a versioned delivery
parameter so previously year-cached URLs are not reused. P14 retains its bounded
artifact-verification and query caches, which do not cache serving permission.
Already downloaded bytes, exports and an offline map cannot be recalled. These
controls apply to subsequent managed reads and captures, not real-time deletion
from another browser.

Acceptance covers closed binding coverage, permissions, CAS/replay, restoration
without positive proof, corruption, quarantine during reads and final capture,
unaffected layers, explicit hazard unavailability, exact historic case/report
impact, and cache behavior. All 16 specification hashes must remain unchanged.
Automatic geographic drift producers and live operator/customer acceptance remain
separate work; isolated test decisions do not authorize live source changes.

## Local validation, 2026-10-02

The combined P01/P05/P14/P20/P22 regression run passed 103 tests; seven focused
follow-up tests passed after the strict capture gate and operation-ID checks.
The P14 prerequisite merge separately passed 30 tests, including existing R5
manifest/file-change and catalog cache regressions. All 16 reviewed specification
hashes remain unchanged. The client passed 46 focused tests, TypeScript checking,
and a production build; the geographic/operations BFF passed 11 tests. Ruff,
package boundaries and whitespace checks passed. Independent backend and client
review also checked concurrent withdrawal and cached-result invalidation. A
later hexagon denial hides earlier totals, charts, export and capture inputs;
retry revalidates both analytical reads.

The source-bound local receipt at
`artifacts/geo-controls-local-tile-profile.json` records 80 synthetic retained-tile
TestClient reads at concurrency two: all HTTP 200, `no-store`, p95 19.58 ms. The
normal P14 integrity cache and current P05 bearer/layer checks remain enabled.
This measures local test overhead; it does not establish deployed network latency,
browser acceptance, continuous monitoring or customer acceptance. No live source
decision, artifact refresh, migration or deployment was performed for this slice.

A subsequent actual `operationsRequest` client test exposed a missing path rule:
Geo capability detail and decision URLs were refused before reaching the BFF.
The original checks above covered API/BFF and client result invalidation, not an
operator browser journey. The correction derives the request allowlist from the
closed capability registry and tests detail, history and decision transport for
all 22 declared capabilities, plus refusal of unknown IDs and invalid query keys.
Actual isolated browser acceptance remains separate from these transport tests.

The later [integrity quarantine acceptance](GEO_INTEGRITY_QUARANTINE.md) exercised
this corrected client in an actual isolated browser, including manual primary
and hazard decisions, late-result invalidation and exact retained restoration.
Its disposable fixture and credential teardown are recorded separately.
