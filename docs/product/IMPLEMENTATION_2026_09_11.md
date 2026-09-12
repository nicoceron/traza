# Product-plan implementation and acceptance

Continuation: [September 12 durable workflows and acceptance](IMPLEMENTATION_2026_09_12.md).
This document retains the evidence and limits of the September 11 checkpoint.

Work started September 11, 2026 (Bogotá); final verification crosses September 12 UTC.
Direction: [final product plan](FINAL_PRODUCT_PLAN.md). Research: [19-product
benchmark](GLOBAL_BENCHMARK.md), [company/screening](COMPANY_SCREENING_RESEARCH.md)
and [procurement/trade](PROCUREMENT_TRADE_RESEARCH.md).

## Delivered scope versus target

This is a working incremental implementation, **not completion of the whole
116-requirement / 46-screen target**. The original 80 requirements and 40 screens
are retained; 36 commercial requirements and six screen specifications refine
the direction. Vendor documentation was researched, not licensed or executed as
an authenticated paid product. No simulated prototype records were imported.

| Area | Implemented in this change | Not established by this change |
| --- | --- | --- |
| Product entry | Customer discovery, supplier identity search, relationship review and private cases; existing markets/investigations/sources remain accessible | A new design alone does not complete the underlying review or market capabilities |
| Customer discovery | Explicit offering, public phrase, source stage, year and geography; actual bounded SECOP II reads; row selection and source detail | Private buying intent, semantic product fit, unit prices, all buyers or currently open tender status |
| Public evidence | Exact source row/record identities, source revision, date/geography basis, hashes, projection receipts and truncation | A Socrata revision is not an R1 catalog RevisionId or an independently canonical buyer |
| Private case | Atomic creation with selected observations, analyst intent, immutable evidence, audit, tenant authorization and idempotent recovery | Commercial qualification stages, task assignment, quotation comparison and full issued reports |
| Supplier handoff | Existing name/NIT directory; explicitly selected candidate passed to relationship review | Product-capability index, persistent shortlist, certifications or supplier capacity |
| Workload | Six-hour public reuse, one selected stage, 50-row service cap plus sentinel, 2 MiB per source response, bounded retries/deadline, scratch cleanup | Unlimited queries, universal source availability or fleet-scale load acceptance |
| Contracts | Additive DTOs, four API routes, BFF allowlists, current OpenAPI and P05 migration | Frozen R1 contracts were not replaced |

Implemented controls cover the scoped behavior of C103–C108, C113, C126–C128,
C130 and C133–C135. C101–C102, C109–C110, C112, C114, C125 and C131 are partial:
they either have a deliberately narrower source scope or lack the rest of the
target workflow. C111, C115–C124, C129, C132 and C136 are not newly completed.
This is a traceability statement for this change, not a retrospective verdict
on every pre-existing feature. S41–S44 have an initial implementation; S45 has
immutable evidence capture/readback but not its target commercial lifecycle;
S46 is not implemented.

## Data flow and persistence

```text
Explicit public scope
  -> GET buyer-discovery -> validated P09 projection -> bounded P07 fetch
  -> source metadata before/after + selected-row bytes -> P03 evidence
  -> shared six-hour P05 cache -> result and source inspector

Selected observation IDs + private specification/note
  -> private BFF + own bearer + operation key
  -> server resolves retained snapshot (no browser-supplied source facts)
  -> one P05 transaction: case + subjects + evidence note + audit + receipt
  -> readback verifies hashes, scope and tenant -> reopen/reconcile
```

No private specification or note enters the public source query or shared cache.
Private credentials stay in memory, never local/session storage or query strings.
An uncertain save preserves only its operation key, digest and optional case ID
in session storage. A later 404 is not proof the original POST will never commit.
Retries preserve the key and original intent; conflicting intent returns 409.
The public BFF never exposes the case routes. Private responses are `no-store`.

The P03 bundle retains the exact bounded projected-row response, sanitized
used-field metadata, acquisition hashes/times/status and a normalized snapshot.
It does not retain entire metadata owner/contact documents. Selected source text
can itself contain names or other information: a field projection is not a
claim that all retained text is PII-free. A saved private case copies a bounded
snapshot and intent, so it remains readable after public cache expiry. Scratch
is disposable; retained evidence is not automatically deleted to make a new
query succeed. The 512 MiB evidence budget fails explicitly when exhausted.

## Verification performed

Commands use separate temporary roots; test fixtures are confined to isolated
test databases and do not populate the local or deployed application.

| Check | Result |
| --- | --- |
| `PYTHONPATH=. uv run pytest apps/api/tests apps/web-contract/tests --basetemp=artifacts/tmp-main-api-suite2 -q` | 124 passed, 1 skipped |
| `PYTHONPATH=. uv run python scripts/verify_package.py P01` | Passed; 830 contract tests; frozen generated R1 artifacts unchanged |
| Final focused API / route / OpenAPI regression | 25 passed |
| P09/P22 adapter/runtime tests | Worker reported 293 passed, 2 skipped |
| Actual bounded live PAA/process/contract reads | Three passed; per-stage source, revision, cache-reuse and cleanup receipts |
| P05, P09, P20 and P22 import boundaries | Passed |
| P05 final persistence suite | 67 passed |
| Independent API/P05 and BFF review | 63 API/P05 and 21 BFF checks passed; no blocking review findings |
| Web typecheck, production build and final complete web suite | Passed; 32 Node tests and 140 Vitest tests, including 25 new opportunity unit tests |
| Final combined API/P05/P09/P22 slice regression | 109 passed, 3 opt-in live tests deselected (the three live stages were run separately) |
| Actual local API + actual public/private Node BFF + P03/P05 | Real source fetch/reuse, atomic save, same-key replay, readback, operation reconciliation, conflicting retry rejection and public-case denial passed |

Test counts above overlap and must not be summed into a unique total. Browser
checks used the actual local service and retained/live public data, not intercepted
or fabricated network responses.

### Browser acceptance

- Home renders the three workflow entrances without a preset company, geography
  or invented activity count. Existing contextual routes remain in navigation.
- A real `ASEO`, contracts, 2025, national query returned 20 published rows with
  an explicit truncation warning and source date basis. A repeat reused the
  capture. Editing the phrase removed the old table/selection and displayed an
  invalidation notice rather than retaining a mismatched answer.
- The source inspector was initially rendered below a long table. Browser QA
  caught the invisible-response problem; the final implementation reuses the
  existing Radix Sheet. Its actual modal title/content, close button, Escape,
  focus return to the exact row and Shift-Tab containment were verified.
  Evidence actions no longer break the word “Inspeccionar” across lines.
- `RAPPI` returned two real candidates from the retained September 8 Supersoc
  directory. Explicitly choosing RAPPI S.A.S. preserved that candidate through
  the supplier-to-review handoff. Reload requires explicit reselection; no
  first-result or name-only automatic identity selection occurs.
- The local directory is narrower than the cluster's intended directory:
  `6cat-2gcs` is loaded; RUES is not loaded in this isolated acceptance state.
  `ENTITY_GOLD_NOT_READY` is displayed for the unbound promoted-entity artifact;
  this did not become a fake full company dossier or a failed directory match.
- Private Opportunities/Other cases tabs render one credential form at a time.
  A narrow browser layout had no document overflow. This is not formal human
  accessibility UAT. Private authenticated browser save/download was not exercised;
  actual save/reopen/retry/restart was exercised through the real private BFF,
  while export validation/serialization was checked in frontend tests.
- The evidence download contains validated UTF-8 JSON, including the deliberately
  disclosed private specification/note. It is not labelled an issued compliance
  report. No browser console errors were observed in the inspected new flows.

Actual-service acceptance uses loopback-only ports 18080 (web/BFF) and 18443
(TLS API), actual repository runtime services and retained public inventory.
Its private database is isolated from the cluster. TLS validation is enabled:
only the Node child trusts the local acceptance certificate; system/browser
trust is unchanged. No authentication or TLS bypass was added to the product.

The actual source case used a published SECOP II contracts query for `ASEO`,
2025, national, limit 3. Its retained snapshot is
`bd-10911df478a73500f1a76e89b4248b2a64a4916ac87a8357285da94a4c8a8ccd`.
The result is truncated; three rows are not three unique buyers or a national
total. The isolated case's evidence digest is
`30c50561ee1d7220b0c3a94ea03bbbdfd40a572f2642a0e7ce0552e32d8b1a1f`.
Secret-free receipts live under ignored `artifacts/product-final-20260911/`;
credentials, raw projections, test databases and full source data are not Git
deliverables. The acceptance case asserts no commercial qualification or
compliance decision.

## Encountered errors and limitations

- First local startup omitted the repository on `PYTHONPATH`; fixed the launch
  environment. No application code workaround was required.
- First broad test collection similarly lacked `PYTHONPATH=.`; three collection
  errors were corrected by the documented invocation before tests were reported.
- Initial real source fill returned `BUYER_SOURCE_UNAVAILABLE` because a typed
  ObjectKey was compared using its representation instead of `.root`. Fixed and
  verified with actual source acquisition. The original failed cache attempt is
  preserved; it was not rewritten as a success. Its HTTP receipts were 200.
- P05 boundary review found imports from a private canonical module. They now
  use the existing public package export; no boundary exemption was added.
- Review corrected use of a raw Socrata revision as an R1 RevisionId. Case
  evidence refers to the actual retained snapshot; source epoch remains literal
  provenance, not a fabricated globally registered catalog revision.
- Production build retains a non-blocking large-chunk warning for existing
  ECharts/MapLibre bundles. This was not hidden by raising the warning threshold;
  the new customer screen is a separate approximately 10.5 kB minified chunk.
- Euromonitor direct page opens returned 403; the research explicitly labels
  use of readable official indexed text. No access restrictions were bypassed.
- Paid vendor products, private source rights, all ontology mappings and broader
  live customer scenarios remain unverified. No claim of universal coverage.

## Deployment boundary

**Not deployed in this change.** Read-only cluster checks found Thinker Ready,
Pegasus NotReady and Sony NotReady. Pegasus reports `NodeStatusUnknown` /
`Kubelet stopped posting node status`; CPDI API and Dagster were not ready.
Bounded SSH attempts to current Pegasus Ethernet `.129`, its known Wi-Fi `.142`
and previous Ethernet `.130` timed out. No taints were removed, no storage moved
to Thinker and no unrelated network hosts were scanned. This is a node/network
availability blocker, not a successful application release.

The new Kubernetes config flag is a code change only. Release images, migration
on the retained Pegasus volume, rollout, live UI/API verification and resource
measurements still require the node to return. Do not run storage migrations
against an unreachable volume or call a local build the cluster deployment.

## Next dependency-ordered implementation

1. Recover Pegasus connectivity, verify storage/node state, deploy this exact
   version, then repeat actual source and private save/restart/browser checks.
2. Extend private cases with commercial owner, qualification state, reason and
   next action; add persistent supplier shortlists before quotation comparison.
3. Finish an issued, versioned needs-information report with retained artifact
   and authorization. An evidence JSON packet is not that report.
4. Compose the reviewed DANE question packs into market workflows, then add
   independently validated scenario formulas and denominator-safe comparison.
5. Add portfolios, itemized batch outcomes and source-change monitoring with
   review reopening. Validate each additional source pack separately.
6. Customer-facing authentication/tenant onboarding, formal source/privacy
   rights, recovery, support and load/cost acceptance remain release gates.

No paid resources, vendor accounts, automatic outreach, governance waivers or
backup services were created. Raw datasets and credentials stay out of Git.
