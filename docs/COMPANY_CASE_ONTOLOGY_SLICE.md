# Company lookup, screening, cases and ontology: active implementation

2026-09-05. Code stays on `codex/coverage-gap-resolution`; no incidental deployment
or merge. The dataset/ontology workstream is a required part of this slice.

## Contracts and order

1. Extend the existing public organization lane with explicit bounded searches
   in the reviewed Supersociedades company publication, independently of the
   already-promoted entity index. Names select candidates; they never create a
   canonical identity or relationship. An empty source response is not proof
   that a company does not exist.
2. Use OFAC's downloadable SDN and ALT publications for organization-name
   candidates. Do not automate its interactive search. Retain organization-only
   projections and source hashes, not individual entries, addresses or remarks.
   Primary/strong-alias name agreement is review-only, not identity resolution,
   a clearance certificate or complete sanctions/ownership screening. Missing
   list access must be visible, not a negative result.
3. Connect the existing authenticated, tenant-scoped SQLite case service to the
   analyst UI. Keep the public proxy read-only. Use the existing bearer/RBAC
   boundary for private operations, without embedding a shared write token,
   inventing tenants, or storing credentials in browser persistent storage.
   Verify actual save/reopen, idempotency and cross-tenant denial.
4. Reconcile the complete current Socrata and external inventories with prior
   content profiles, field candidates and proposed joins. Produce an explicit
   review queue with source hashes and separate inspection/mapping/execution
   states. A reviewed mapping must cite source fields, logical types, grain,
   identifier scheme, transformation, limits and implementation. Historical
   sampled candidates never become approved ontology edges automatically.

## Architecture boundaries

P09/P12 own source interpretation, P07 owns managed HTTP, P05 owns application
state, P20 owns authenticated routes, P22 composes services. No new database
engine, framework, daemon, full-catalog ingestion or trained model. Source
snapshots are revisioned and reusable; scratch is removed on every exit. No
private case data enters shared source caches. No raw datasets committed.

Source and implementation documentation used:

- [Socrata text literals](https://dev.socrata.com/docs/datatypes/text.html)
- [Socrata bounded queries](https://dev.socrata.com/docs/queries/limit.html)
- [OFAC automated access guidance](https://ofac.treasury.gov/faqs/287)
- [OFAC SDN/ALT field and alias specification](https://ofac.treasury.gov/system/files/126/dat_spec.txt)
- [FastAPI bearer authentication](https://fastapi.tiangolo.com/reference/security/#fastapi.security.HTTPBearer)
- Existing `docs/entity-resolution.md`, P20 security, P05 case transactions,
  P22 decision-read cache and source ownership contracts.

This does not claim complete Colombian registry, PEP, judicial, sanctions,
ownership or adverse-media coverage. Backups/governance remain owner-deferred;
tests do not waive customer-release gates. Results and measured remaining gaps
are recorded below.

## Measured result

- The live Supersociedades name query returned four DISTRACOM observations. BUK
  returned an empty source response: no claim of nonexistence. Exact NIT lookup
  and restarted-cache reuse are checked separately in the service receipt.
- OFAC SDN organization-only projection: 9,929 primary entries; ALT projection:
  11,287 strong aliases. Positive primary/alias candidates, a scoped no-candidate
  check and no-clearance semantics are verified. This is one list family, not
  full Colombian compliance coverage.
- Browser -> Node private BFF -> real P20 HTTP -> real P05 SQLite saved a case
  and note, read them back, reloaded, reauthenticated and reopened the case.
  A separate API test restarts the state service and verifies idempotency,
  conflicting-key rejection and other-tenant read/write denial. Browser
  acceptance uses isolated synthetic tenants and the live-source cache; it is
  not a deployment or a real customer-account acceptance.
- All 22,120 current inventory identities are in the ontology review queue:
  8,390 Socrata, 10,003 ICDE metadata, 3,655 ICDE service and 72 priority-source
  records. These are resources, not 22,120 distinct datasets.
- 8,383 current Socrata identities match the historical semantic corpus;
  13,737 resources have no profile in that corpus. Four dataset mappings in this
  explicit layer cover company lookup and the five existing aggregate recipes;
  OFAC is an additional source extension. This count is not a count of all
  pre-existing promoted tables or all already-supported platform sources.
- Seven unmatched current Socrata IDs passed fresh count/non-null presence
  checks. They remain semantically unresolved, with no executable mapping.
  Original normalized audit files were not rewritten. Supplemental artifacts
  retain exact queries, counts, hashes, assignment and a post-run recovery
  checkpoint. Older profiler intermediate retry events were not retained;
  that limitation is explicit rather than reported as zero failed attempts.

The evidence-audit skill kept supplemental checks review-gated: accessibility,
field presence and historical candidates cannot approve ontology meaning/joins.

### Defects found and corrected

1. OFAC GET redirected to the exact official publication bucket host
   `wc2h-sls-prod-public-published.s3.us-gov-west-1.amazonaws.com`. Initial error:
   `REDIRECT_HOST_NOT_ALLOWED`. Only that host is now allowed for OFAC; no
   wildcard Amazon redirect permission was introduced.
2. The legacy CSV ends in a single DOS EOF byte (26). Initial error:
   `OFAC_FORMAT_INVALID`. Only that exact terminal marker is stripped; embedded
   markers, malformed widths, duplicate IDs and changed types still fail.
3. `GET /v1/cases` returned 422 `REQUEST_VALIDATION_FAILED` for `filters` because
   its model and scalar query declarations did not flatten together. The
   [documented FastAPI query-model pattern](https://fastapi.tiangolo.com/tutorial/query-param-models/)
   now includes pagination in one model. Frozen R1 OpenAPI is unchanged;
   current OpenAPI explicitly removes the unusable `filters` object parameter
   and exposes `query`, `statuses`, `subject_type`, `limit`, `cursor`. The two
   resulting compatibility differences are narrowly asserted by tests; other
   original operations, security and response contracts stay unchanged.

### Retention, auth and activation

Lookup: maximum 101 source rows / 100 displayed observations, 512 KB response,
six-hour cache. OFAC: at most 16 MiB per file, one-hour cache, no stale-list
fallback. One cold fill at a time, 35-second per-file deadline, 512 MiB retained
projection budget. Hitting a bound fails explicitly. Raw scratch is removed on
normal completion, failure and cancellation; crash-orphan recovery is not proven.

Private credentials remain in browser memory, not localStorage/cookies. HTTPS
or loopback is required by the UI. No shared writer token or auth-disable flag.
Pending save retries keep their key while the screen remains mounted; after
closing/reloading an uncertain operation, inspect saved cases before recreating.
Notes are analyst-submitted snapshots, not certified EvidenceRefs or reports.

New service wiring is opt-in via `CPDI_ORGANIZATION_READS_ENABLED=true` and
`CPDI_ONTOLOGY_COVERAGE_ENABLED=true`. Activation requires a coordinated API/web
release containing the mappings/receipts and an existing tenant-issued analyst
credential. No deployment, new production user, merge or infrastructure change
was performed in this slice.

## Still required, in order

1. Broaden company lookup beyond one Supersociedades publication; preserve exact
   source identities and audited NIT/provider bridges. Add reviewed ambiguity
   decisions instead of fuzzy auto-merges.
2. Add source-specific UN/EU/UK, Colombian authoritative findings and permitted
   PEP/judicial coverage with positive/negative/ambiguous/unavailable scenarios.
   Ownership, identifier confirmation, fuzzy variants and media are not done.
3. Continue bounded value inspection of the seven newly matched access receipts
   and relevant external resources, then approve field/unit/period/geography
   mappings that unlock concrete company/market decisions. The complete queue
   prevents remaining sources from disappearing; it does not resolve them.
4. Extend saved cases with reviewed relationships, server-produced report
   versions, search pagination, SSO/invitations, batch work and monitoring.
5. Promote API and web together and run acceptance with a real pilot tenant.
   Owner-deferred backup/governance and production release gates remain deferred.

Evidence: `releases/native_stack_r1/organization-source-verification-20260905.json`,
`releases/native_stack_r1/data/ontology-coverage-manifest.json`,
`releases/native_stack_r1/data/supplemental-presence-20260905/manifest.json`.
Reproducible acceptance: `verify_organization_reads.py`,
`apps/api/tests/test_company_browser_acceptance.py` and
`apps/web/acceptance/company-case-browser.mjs`. The browser test is opt-in;
normal tests skip it unless explicitly supplied a live-source cache and
Playwright module path. Screenshots/SQLite/source projections stay ignored.

Final regression: 1,990 Python tests passed, one opt-in browser test skipped in
the ordinary suite and one pre-existing deselected test. The browser acceptance
was run separately and passed. Web: 24 Node tests and 80 Vitest tests passed;
TypeScript, production build, package-boundary checks and Ruff passed. Existing
large visualization chunk warnings remain. An overlapping pytest invocation
initially invalidated another invocation's shared `artifacts/tmp` fixtures;
the complete suite was rerun serially and passed, with no auth workaround.

No production or rollout conclusion is inferred from these test results.

Packaging review additionally corrected the web image/Vercel allowlist to
include the private proxy, and the API image to install the P22 OFAC adapter
without adding a P20-to-P12 code dependency. Image builds were not executed in
this slice; static packaging assertions passed, so container acceptance still
belongs to the coordinated rollout gate.
