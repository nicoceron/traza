# Demand-driven decision reads

Implementation and acceptance, 2026-09-05. This closes the gap between the
catalog-only discovery UI and bounded source execution. It is not activation of
all 108 opportunity hypotheses or certification of every historical profile.

The following v2 live acceptance is historical. The next implementation slice,
`decision-reads/3`, is described in
[`COVERAGE_GAP_PROGRESS.md`](COVERAGE_GAP_PROGRESS.md): five reviewed recipe
views across the same three datasets, two-territory comparisons, closed serving
contracts and explicit context-period coverage. Its source-service checks are
not a claim that v3 has been deployed to the pilot.

## Contract

Use the existing P07 managed HTTP and immutable raw-preservation services. The
P22 composition layer supplies a closed public aggregate read service to P20;
source-owned recipes specify columns, grain, units, filters and interpretation.
No arbitrary URL, SQL, NIT, natural-person record, source credential, job launch,
case mutation or ownership write is accepted by this public surface.

An explicit read selects one released recipe, one DIVIPOLA department, and a
reference year. Retrieve two adjacent annual windows, validate the projections,
calculate within-grain changes, and retain the result and its source receipts.
Never silently sum incompatible crop states or tourism registration cohorts.
Results are descriptive evidence, not demand forecasts or compliance verdicts.

Read-through cache population is an internal effect of a public aggregate GET,
not permission to execute arbitrary investigations. Authentication and existing
geography read permission still apply. The BFF forwards only the exact released
recipe IDs and department/year parameters; credentials stay server-side.

## Bounds and retention

- One cache fill at a time; other misses return a retryable busy response.
- Two source requests per fill, at most two attempts each, 45-second overall
  deadline, 1,001 aggregate groups/request and 2 MiB/response. More than 1,000
  groups fails closed rather than reporting a truncated ranking as complete.
- Six-hour reuse, at most 48-hour explicitly stale fallback for transport
  failures. Invalid data never receives stale-success treatment.
- Persisted daily fill budget and failed-key cooldown bound repeated abuse.
- Raw **aggregate responses**, immutable receipts and derived results are kept
  in the existing local object-store format; no raw personal/company rows.
- Temporary HTTP, parsing and calculation work is scoped to a TemporaryDirectory
  and removed on success, error, timeout and cancellation. There is no full lake
  copy and no DuckDB process for calculations that fit in a small aggregate list.
- A retained-storage ceiling stops new fills; it does not delete evidence.

## Scope to validate

1. EVA crop supply: crop code + physical state + cultivation cycle; tonnes and
   harvested hectares, with weighted yield calculated from the sums.
2. RNT: distinct registrations within category/state/year-of-registration
   cohorts; not tourist demand, occupancy or a historical active-stock series.
3. SECOP II: contracts by contract type/year signed, count versus
   distinct contract IDs and nominal award values; not supplier revenue.

The existing DANE profile remains independently revision-pinned context. It follows
the `dane_profiles` operator decision: while that capability is closed the recipe
still answers and its context reports `unavailable`. Exact DANE profiles are saved
through their own [retained profile packs](product/DANE_PROFILE_BRIEFS.md). A
department selection does not establish a company's domicile. Temporal
comparisons must retain the same grain and report absent groups as absent,
never invent zeros.

## Private retained department briefs

The additive `retained_result_sha256` identifies the exact original P03 recipe
result. The private preview/save paths now retain one department or an explicit
compatible pair in the existing market case and report workflow, binding the
visible period/filter and rechecking the original source bodies, manifests,
metadata and source-owned normalization. Saving never executes an upstream
request or substitutes the current cache head. Separately loaded DANE context
is excluded; missing groups and ambiguous keys receive no invented delta.
See [exact retained geographic briefs](product/RETAINED_GEO_BRIEFS.md) for
bounds, current authorization/source gates, immutable history, lost-response
recovery and isolated validation. This implementation is separate from the
historical live acceptance below.

## Documentation consulted

- Existing `releases/native_stack_r1/SOURCE_INTEGRATION.md`, P07 HTTP/raw services,
  source-owned Socrata contracts and current public BFF policy.
- [Socrata GROUP BY](https://dev.socrata.com/docs/queries/group.html): aggregate
  at the source; named fields in SELECT must agree with the grouping.
- [Socrata SODA 2 endpoint](https://dev.socrata.com/docs/endpoints.html): use
  existing `/resource/{id}.json` support, verified against these actual sources.
  SODA 3 is not silently substituted; it has different authentication semantics.

Catalog corrections preserve original receipts. A reachable URL does not prove
Colombian relevance. Canonical CDGE identity deduplication preserves occurrences
and conflicts; absent historical Socrata IDs are not deletion instructions.

The API extension is separately enumerated in `apps/api/decision-route-registry.json`;
the frozen R1 registry is preserved. Its request/context contract and package/state
ownership are documented in `agent_tasks/contract_changes/P20/decision-reads-v2.md`.
This is deliberately not an assertion that the old frozen R1 OpenAPI describes
every added decision endpoint. The additive routes are included in the separate
producer/consumer `openapi-current.json` snapshots; exact export, unchanged R1
operations and extension allowlisting are checked before publication.

## Verification observed before deployment

All 340 relevant Python tests passed, including API contracts, source adapters,
application state, new cache/cleanup tests and external metadata validation.
The frontend passed 19 Node tests, 36 Vitest tests and TypeScript. The additional
22 Kubernetes/image-preflight tests passed: 417 relevant tests in total, not a
claim that every historical release gate or production scenario was exercised.

The final source projections returned 207 EVA groups (43,292 bytes), 36 RNT
groups (4,580 bytes), and 37 SECOP II contract-type groups (4,218 bytes) across
2023–2024 for Antioquia. These are aggregate response bytes, not remote scan cost
or the complete retained directory size. Repeat reads returned the same run ID
without new HTTP requests; scratch directories were empty. Raw aggregate bodies,
query parameters, versioned manifests and normalized results remained hash-checked.

Seven unmatched catalog IDs received bounded live non-null-count profiles.
All seven returned successfully; none was promoted to semantically resolved.
The current alignment remains 8,223 historical complete profiles, 150 partial,
10 blocked and 7 newly presence-profiled datasets; 6,036 current IDs still have
unknown semantic domains. This is the remaining semantic review queue, not 6,036
useless datasets. Four historical IDs absent from the current catalog remain
historical evidence. CDGE's 397 occurrences reconcile to 355 item identities;
occurrences and content conflicts are preserved. The external registry correction
excludes two misleading candidates under priority seed 2 without erasing receipts.

Run the source-presence and reconciliation tools with explicit paths to the audit
workspace. Full machine-readable audit outputs stay ignored under `artifacts/`.

## Live pilot acceptance

API/Dagster release `d94311a28b4b41e02bbce4231f1170c7a2b4360f` runs on Pegasus.
The independently versioned web/BFF release is
`3dba204fd10fab6815e5f20ccb4af3489120a6b1`, on Thinker. No new always-on service,
blanket ingestion, backup system, paid resource or external write endpoint was
introduced. The public reader still uses the existing server-side bearer and
permissions; the browser never receives that bearer.

The live run for Antioquia, 2023–2024, verified all three recipes: 280 aggregate
groups, six source receipts, and exactly three successful cache fills. Repeat
reads reused the same run IDs and evidence; the entire new decisions directory
was 194,430 bytes (about 190 KiB), with zero scratch entries. That is the retained
disk size for these three tests, not a RAM estimate or a universal query cost.
GDP, population and poverty context matched the exact department and periods.
The JSON export was downloaded and its actual file contents/hash verified; the
in-app browser's automation download event timed out despite the successful file.

All three workflows were exercised in the in-app browser, including charts,
filtering, evidence expansion, DANE context and discarding a temporary view.
Regular Chrome automation encountered `ERR_BLOCKED_BY_CLIENT` for localhost;
no browser/network security setting was bypassed. Responsive/mobile acceptance
and every department/year combination are not claimed.

One fresh bounded Company 360 run was independently reconciled: two source
receipts and ten atomic Gold commits. Official promotion rebuilt the Company 360
and DANE activation for the new backend release. Existing company/entity reads,
paginated relationships and the 11-group Antioquia DANE profile remained usable.
The completed request Secret/ConfigMap were removed; retained evidence was not.
The BFF relationship date parameter now matches the API's documented `as_of`;
the previously unsupported `valid_on` name is rejected, not silently ignored.

The former web runtime's 9 critical/92 high scan findings triggered a replacement
using the official docker-node multi-stage pattern, pinned Alpine/Node bases and
signed Alpine security updates. npm/Yarn are absent from the deployed runtime.
The replacement reports zero high/critical findings. API and Dagster each still
report one unfixed high `CVE-2026-22020` in libpng, no critical or fixable high
findings. These are scanner findings, not a claim of absolute security or
production approval. The first scan timed out downloading its Java database;
the completed rescans, not that failed attempt, support these counts.

See the secret-free
[`decision-reads-k3s-verification-2026-09-05.json`](../releases/native_stack_r1/decision-reads-k3s-verification-2026-09-05.json).
The current `ops/kubernetes/verify_decision_reads.py` checks the v3 contract;
use the verifier at this historical release for a v2 replay. Raw audit
inputs, aggregate evidence bodies and image archives remain outside Git.

## Still not delivered

- An unrestricted question-to-query planner or all 108 individual opportunities
  and 20 composite proposals. This v2 release published three reviewed recipes;
  the v3 branch adds two views of the same procurement source. The broader
  catalog is not automatically activated.
- Semantic review of the 6,036 unknown-domain IDs, resolution of the 150 partial
  and 10 blocked historical profiles, or full-row validation of every dataset.
- Universal ownership/compliance conclusions, tenant-isolated batch screening,
  or automatic promotion of inferred identity/relationship matches.
- Generic agent, document search, metric execution and report-draft services:
  health continues to list these as degraded, not silently successful.
- Production security disposition for the remaining libpng finding and the
  previously deferred user acceptance, governance and recovery gates.
