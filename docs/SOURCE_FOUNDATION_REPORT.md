# Source foundation: implemented work and remaining gaps

This is a source-layer reconciliation and evidence report, not a production
release or a declaration that every Colombian public dataset has been found.
The implementation is on `codex/coverage-gap-resolution`.

## Current deployment and terminal recovery — 2026-09-07

The reconciled source workbench is now deployed in LAN snapshot
`sha-3dac03565e6397fa65ca51749a53991e23bb5109`: 121,711 known source objects,
22,120 current registry records and 108,078 field ownerships. These are distinct
accounting denominators, not a count of universally usable datasets. Indexed
resource paging and the source-recovery UI were checked live.

After the historical recovery snapshot below, a separate terminal pass recovered
the exact total for `8kpz-m6cc` (36,634,541), leaving three exact totals unknown.
It also recovered a non-null presence count of 3,165,441 for
`gw2d-7n7y.fch_publ_tarifa_apl`, but not an actual value profile. Both previously
blocked SIEP flows now have partial bounded row evidence; their two complete
bounded queries remain unresolved. Original failures remain in their receipts.

Global `first_layer_complete=false` remains the truthful result: four scoped
executable projection contracts do not approve whole resources or all business
joins. See current live acceptance and remaining gaps (`LAN_RELEASE_2026_09_07.md`, removed; see git history).
The following sections preserve earlier local evidence, including superseded
count and deployment status; do not read those historical statements as current.

## Historical recovery snapshot — before terminal recovery and deployment

The missing-profile recovery covered its entire frozen assignment: **4,127 fields
across 612 Socrata resources, in 39 committed batches**. The main agent independently
validated exact coverage, response identities, field keys, request/body hashes,
sample bounds, presence arithmetic, checkpoint agreement and scratch removal.

| Target-field result | Fields |
| --- | ---: |
| Actual non-null values profiled | 3,140 |
| Source-native count proves zero non-null values at query time | 966 |
| Successful exact-field non-null query returned no rows | 12 |
| Original field no longer present in the live schema | 8 |
| Still absent in samples; count and filtered probes failed | 1 |
| Total | 4,127 |

All 612 resources have bounded profiles and verified response identities; there
are zero wholly failed resources in this recovery assignment. This does not mean
every count or field query succeeded. Source count/query evidence is scoped to
the recorded request time, not all revisions. The eight removed declarations
remain in the historical ownership ledger and are not guessed into new columns.
Six newly declared live fields across the changed schemas are preserved in
`live-schema-drift.jsonl.gz`; they do not silently rewrite the frozen assignment.
Four of the 612 resources still lack a fresh exact total row count. Six native
column-count failures remain recorded even where filtered probes resolved the
target fields; two other total counts recovered after the original samples.

The unresolved field is `gw2d-7n7y.fch_publ_tarifa_apl`, with
`FETCH_RETRIES_EXHAUSTED` on native presence counts and its filtered non-null
query, including the final bounded retry. Original failures are retained. Two
oversized full-row responses (`qfsj-uaze`, `27ur-vu6q`) recovered by selecting
only assigned target fields, one row per window, under the same 2 MiB cap.
Unselected columns are not classified as absent/null by that narrow projection.

The original seven profiles also received fresh response-identity checks; their
historical counts and sample offsets were not relabeled as current observations.
Post-sampling recovered counts are stored separately from the original windows.

### Separate source and mapping work

- SIEP: all 230 held dataflows mapped to their ten DSDs; 1,628 field candidates,
  14 official dictionaries and 4,104 official reference codes. These are proposed
  mappings, not automatically approved meanings.
- SIEP values: one flow per DSD queried; eight of ten yielded 24 observed rows.
  `DANE:M_DEUE_EA_GEO:1.0` and `DANE:M_DEUE_EA_TS_CIIU:1.0` returned 404 HTML,
  including the bounded `/all`/2025 fallback. They remain access failures.
- Geospatial: all 16 assigned layers yielded bounded attribute profiles. Recovery
  removed geometry from attribute requests and used object IDs where pagination
  is unsupported. Unknown CRS is still unknown, not a validated spatial join.
- Joins: all 9,107 candidates examined for binding; 9,100 bound, seven unbound,
  zero automatically approved. Official DIVIPOLA reference keys were checked;
  repeated place names demonstrate why name equality is not a safe geographic join.

### Implemented safeguards

The source summary incorporates pinned recovery and enrichment receipts. Its
builder rejects inconsistent specialized evidence even when generic file hashes
match. Reviewed semantic mappings now have an ingestion/validation path requiring
exact field sets, revision pins, evidence and passing mapping-test receipts.
Current-source use requires freshness checks; explicitly pinned historical
snapshots remain reusable without pretending they describe today's endpoint.
Managed request cancellation removes temporary spool files. Historical throttle
waits are no longer mislabeled as HTTP retry counts.

**The first layer is still not wholly semantically ready.** The profile assignment
is fully attempted, but one field probe, eight changed declarations, broader
source access, units, universes, observation grain and business joins remain
unresolved. No new whole-resource semantic approvals were fabricated. Existing
scoped executable projections remain separate from whole-resource acceptance.

Current machine receipts are `gap-verification/manifest.json`, the combined
`manifest.json`, and the four enrichment component manifests under
`releases/native_stack_r1/data/source-foundation/`. The sections below preserve
the prior accounting snapshot; their old 4,127 declaration-only count and test
totals must not be read as the current recovery result.

### Current local artifact verification

- Full default suite after the final combined rebuild: **2,179 passed, one skipped,
  one deselected** (`uv run pytest -q --tb=short`, 174.61 seconds). This includes
  the authenticated ontology endpoint against the actual rebuilt local bundle.
  An earlier run rejected stale pre-rebuild component hashes; that was resolved
  by rebuilding and independently validating the new bundle, not bypassing checks.
- Repository Ruff checks, all 507 Python files' formatting, and
  `git diff --check`: pass.
- Combined build and exact gap-field verifier: pass. All four enrichment
  components passed their generic artifact validators; SIEP and geospatial
  observations also passed their specialized independent checks.
- Independent source graph: 724,495 nodes, 809,525 edges, 14,219 schema definitions
  and 83,820 schema bindings; no dangling endpoints or automatic identity merges.
- Runtime ontology summary: available, accounting pass, all four enrichment
  summaries present, and `first_layer_complete=false`.
- Frozen SIEP assignment SHA remains
  `7f1277a870c94c1eac0f964bd842f2f89a320a4207483be9e04b20a0d642d0d4`.
  Catalog refresh compatibility preserved its complete flow contracts and all
  observation-profile/receipt hashes without new network requests.
- Combined manifest SHA:
  `d07d7521ae4ad41e41e0fe9347a4c76bdfe2913acebb0a4333ca0ab7a28b0f02`.
- Gap recovery has zero remaining temporary `.part` files. The local metadata,
  profile, checkpoint and provenance bundle is approximately 506 MiB; this is
  not a raw-data lake or an API memory requirement.

These are local implementation/artifact checks, not a Kubernetes deployment or
browser acceptance result. No commit, push, merge or deployment was performed.

## Prior accounting snapshot

The combined ledger includes all 22,120 current registry entries, reconciled
with the separate inventories and workbook. Its 121,711 source-layer objects
comprise 30,755 resource records, 47,984 distribution/file/member records and
42,972 locator records. **121,711 is not a dataset count.**

There are 83,820 supplemental schema-binding receipts stored against 14,219
distinct schema definitions. Their field-declaration counts include repeated
schemas and registry-workbook headers, not 1.27 million independently verified
business variables. Sheet/file ownership and six anonymous header positions
are preserved. The independent graph check validates 735,753 nodes and 809,525
edges with no dangling endpoints or automatic identity merges.

## Independently verified Socrata reconciliation

All 8,390 current Socrata resources and 108,078 declared fields are accounted
for. Four historical resources absent from the current inventory are retained
separately; they were not deleted or silently merged.

The reconciliation repairs two legacy field-key encodings. Exact UTF-8
preimages bind 85,425 historical fields. Exact JSON-string preimages bind
another 18,450. Both point to the literal current API key, with the original
historical ID/hash preserved. There is no fuzzy field-name matching.

The main agent independently re-derived all 103,875 matched field links from
the immutable inputs, rather than accepting the worker's totals. Of 44 unmatched
historical fields, 42 belong to the four historical-only resources; two remain
unmatched on current resources. Different type labels remain review evidence,
not proof of incompatible data or changed schema.

All 128,456 semantic candidates were reconciled by identity and evidence hash:
115,686 bind to current fields, 12,697 are legitimately dataset-scoped, and 73
remain unmatched field references. The dataset-scoped candidates were initially
misclassified as orphan field references; that implementation error is fixed.
Of 9,107 observed join candidates, 9,100 bind to current fields and seven remain
unmatched. None of these links approves a business meaning or a join.

## Fresh evidence and separate DANE systems

Seven previously unprofiled current Socrata datasets now have bounded live
profiles: 35 managed requests, no retries/errors, 420 sampled row occurrences,
and 76 declared fields. Metadata was stable before/after sampling. Historical
counts were reused for offsets, so these are not atomically consistent snapshots
or proven current tail windows. Samples were removed after aggregate profiling.

The combined current-field ledger therefore has 103,875 exact historical
profile links, 76 fresh bounded-profile links, and 4,127 declaration-only fields.
This last number does not mean those fields contain no useful data.

Separate DANE inventories are now processed at their actual structural levels:
ANDA studies, files and archive members; Geoportal services and child layers;
CENU descriptors; CDGE entries; Power BI tables; workbooks and sheet scopes;
SIPSA and other retained thematic/API inventories. These objects must not be
reported as a single count of distinct datasets.

The held SIEP catalog's 230 dataflows are connected to its 10 shared DSDs.
Explicit dimension/time/measure/attribute roles, positions, concept-scheme URNs
and codelist references are retained. These declarations do not by themselves
resolve indicator units, universes or comparison rules. The new bounded
SDMX-ML 2.1 Structure inspector is a separate XML metadata capability, not a
universal SDMX observation parser.

The canonical registry workbook is independently cross-checked against the
JSON inventories. It is immutable input; workbook rows and documentation
locators must not be mistaken for underlying dataset columns or observations.
All 2,554 selected metadata entries across its nine source/evidence sheets are
included. Source Systems, Discovery Backlog and Coverage Gaps contained locator
claims absent from the earlier JSON reconciliation. Supporting manifests and
reports are now correctly labeled supporting-only rather than missing inputs.

Main review also fixed the importer rewriting its generated workbook input:
the input remains byte-identical, its manifest/disposition hashes agree, and
sanitized metadata is written to a separate artifact. Regression tests cover
that lineage rule, metadata redaction, and encoded email locators.

## ICDE access results

The complete current ICDE inventory is accounted for: 10,003 GeoNetwork records
and 3,655 geoservice records. The 72 priority seeds remain separately classified.
Discovery retains 32,972 sanitized locator claims; this does not mean 32,972
working data endpoints.

The bounded live capability run covered 20 unique endpoints. Timestamp repair
revalidated the 19 previously successful endpoints: 18 timed capability receipts
and one timed failure, with the original untimed failure also preserved. Exact
intermediate HTTP attempt counts are unknown because managed-client retries
were internal; the refresh made 19 managed fetch calls. Re-running the completed
refresh selects zero endpoints. Capability metadata is not full data access.

Both remaining geospatial errors are recorded as `FETCH_RETRIES_EXHAUSTED`:

- `icde-geonetwork:bba22d4d-17b1-401b-9bab-85501c853db5`
- `icde-geoservices:icde-geoservice:d1a79e59ec829b9f264ee6b3a29c2271`

The managed HTTP client now honors numeric and HTTP-date Retry-After values.
Long delays become persisted deferrals, not shortened waits or early retries.

## What the software can now use

The versioned bundle is under `releases/native_stack_r1/data/source-foundation/`:

- `resources.jsonl.gz`: exact ownership, provenance, evidence and unresolved work.
- `field-ownership.jsonl.gz`: literal current Socrata API field bindings.
- `source-schemas.jsonl.gz` and `resource-schema-bindings.jsonl.gz`: shared
  supplemental schema definitions, with separate owner/sheet/file scopes.
- `source-provenance-graph.jsonl.gz`: source/field/schema/locator provenance;
  never an automatically approved company-relationship graph.
- `independent-field-links.json`, `validation.json`, component receipts and
  `manifest.json`: hashes, exact coverage and independently checked links.
- `independent-graph-check.json`: shared-schema content hashes, exact binding
  owners, duplicate detection and graph endpoint verification.
- `next-batches.jsonl.gz`: bounded follow-up assignments. These are a plan, not
  a claim that those follow-up batches already ran.

Sharing schema storage does not merge datasets. Aggregate sample evidence stays
in the component bundle; source rows, low-entropy value hashes and credentials
are not added to the combined graph. The API exposes the hash-verified summary
through the existing ontology summary and does not load the field graph into
memory. New component revisions invalidate stale combined summaries.

The complete local metadata/evidence bundle is approximately 303 MiB, including
the optional compressed source graph. The final measured combined build,
including independent graph verification, took 94.62 seconds and used
approximately 1.35 GiB peak local memory. This is an offline build measurement,
not server sizing or an API memory measurement.
No raw datasets were downloaded wholesale or pushed to Git.

## Prior verification snapshot

- Full default test suite: **2,094 passed, one skipped, one deselected**
  (`uv run pytest -q --tb=short`, 127.94 seconds). Live/release-only checks are
  not silently counted as passing offline tests.
- Repository Ruff checks, formatter, package boundaries and `git diff --check`:
  passed.
- Combined artifact build and independent field/candidate/join/schema/graph
  checks: passed. Workbook generated-input hashes match the immutable input.
- Local ontology-summary integration: available, with accounting passed and
  `first_layer_complete=false`; this is not a deployed-browser acceptance test.

Rebuild locally from completed component bundles, without network requests:

```sh
uv run python -m releases.native_stack_r1.build_source_foundation \
  --data releases/native_stack_r1/data \
  --output releases/native_stack_r1/data/source-foundation
```

## Acceptance boundary

The first layer is **not yet semantically complete**. Accounting and exact
structural links are implemented; many source meanings, current revisions,
access paths, units, statistical universes and join contracts still need
evidence-backed resolution. Missing access remains missing, not a negative
compliance finding. Existing scoped executable projections are preserved;
zero new whole-resource approvals does not mean every existing workflow is
unusable.

Further customer-feature work remains behind this source-first priority.
No production deployment, new infrastructure, commit, push, merge, full-catalog
data ingestion or destructive cleanup was performed for this work.
