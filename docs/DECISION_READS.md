# Demand-driven decision reads

Implementation and acceptance, 2026-09-05. This closes the gap between the
catalog-only discovery UI and bounded source execution. It is not activation of
all 108 opportunity hypotheses or certification of every historical profile.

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

The existing DANE profile remains independently revision-pinned context. A
department selection does not establish a company's domicile. Temporal
comparisons must retain the same grain and report absent groups as absent,
never invent zeros.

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
every added decision endpoint.

## Verification observed before deployment

All 340 relevant Python tests passed, including API contracts, source adapters,
application state, new cache/cleanup tests and external metadata validation.
The frontend passed 18 Node tests, 36 Vitest tests and TypeScript. A further
allowlist regression was added after that run and must pass the final suite.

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
