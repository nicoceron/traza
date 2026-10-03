# Retained DANE economic-profile briefs

Implemented for the retained September 4 DANE release projection, advancing
R033/R034/R035/R038/R069 and S19–S21. An analyst explicitly chooses a department
or municipality, optional second territory of the same level, projection groups,
fields, periods and dimensions; reviews exact values, units, missingness and
limits; and saves an ordinary market case whose report needs no provider access.
Source, focused application tests and browser-client tests pass on Pegasus; the
actual browser journeys, native PDF rendering, deployment and customer acceptance
were not run and are not claimed.

## Source boundary

The only source is `releases/native_stack_r1/data/dane-decision-backbone-2026-09-04.json.gz`
(427,651 bytes, SHA-256 `0586cd8f…d7faf23e`, provider `dane-decision-backbone-2026-09-04-v2`,
geography `divipola-observed-2024-12-30`). It holds thirteen projections from ten
source inputs over 33 departments and 1,122 municipalities: 31,562 row occurrences,
which count overlapping city IPC projections and are not unique records. The
original DANE workbooks are not retained. A pack proves the projection bytes, the
exact definition and the recorded URL, revision, body hash and retrieval date; it
cannot replay a workbook cell, prove the source is current or turn a retrieval date
into a publication date. That limit is shown in previews, saved cases and reports.

P01 `cpdi_contracts.profile_briefs` is the one closed registry: thirteen projection
identities, their fields, period and dimension columns, units, comparison policy,
mandatory limitations and the SHA-256 of each canonical retained definition and of
the exact `dane-aggregate:<id>` ontology source extension. A changed artifact,
definition, extension or source metadata is refused until a new registry entry is
reviewed; nothing is matched by label or URL.

## Selection, capture and comparison

`GET /v1/profile-briefs/catalog?geography_id=…[&as_of=…]` returns one territory's
reviewed descriptor: all 11 department or 7 municipality groups, their periods,
dimensions and that territory's own observation keys, bound to the artifact and the
exact geography version record. `POST /v1/profile-briefs/preview` takes a title,
question, one or two selections (each binding its descriptor hash) and 1–11 groups
with explicit fields, sorted periods and, where the projection has one, the
activity, division or product dimensions. Nothing defaults to a latest year. `as_of`
is the provider's observation-period cutoff, not a data-vintage claim.

P14 re-reads the configured file through one no-follow descriptor, requires the
reviewed digest and the digest the in-memory payload was parsed from, reconciles the
thirteen definitions, extensions and ten source bindings, and confirms the file's
identity after reading. A replaced, linked or recompressed file refuses capture. A
changed descriptor returns `PROFILE_BRIEF_DESCRIPTOR_CHANGED`; the current head is
never substituted. Only the selected rows are captured, as canonical JSON text;
national groups are captured per territory, must be byte-identical and are kept once.

The single P01 comparison owner computes **A minus B** with exact decimal parsing of
the retained numeric tokens. Each side reports `observed`, `no_selected_period`,
`not_published_for_scope` or `ambiguous_key`; a missing key and an explicit null both
stay unavailable, and a published `0.0` stays a true zero. A difference exists only
for the same projection, field, period, dimension, level, geography version and
cutoff with two observed values. Department capital IPC is named-city context and
national GEIH, IPC and SIPSA are shown once without a B side; neither is differenced.
Municipal shares of departmental value added are kept but not subtracted across
different parent departments, and CENU also requires the same denominator year and
period basis. Rates and shares differ in percentage points; Gini keeps coefficient
units. No growth, sum of activities, demand, ranking or significance is inferred.

Bounds: two territories, 2,000 selected row occurrences before national
deduplication, 384 KiB per captured territory and 768 KiB for the pack, plus the
ordinary 1 MiB workflow limit. Exceeding a bound returns
`PROFILE_BRIEF_BOUND_EXCEEDED` and saves nothing; nothing is truncated. A complete
department (874 rows across 11 groups) and a complete municipality (576 rows) each
fit; two complete departments are refused, so a pair must choose its periods.

## Save, authority and recovery

`POST /v1/profile-briefs` confirms the reviewed preview hash and the case geography
label, then creates an ordinary market WorkRevision with one complete
`dane:dane-profile-brief/1` evidence item. Same-key replay is answered before any
artifact read and still requires the original actor's current case access, so it
works after the artifact is removed or serving is withdrawn. Catalog, preview and
save recheck `geography:read` (and `case:create` for commands) with the active
`dane_profiles` decision before and after capture; the save repeats both inside the
final P05 write. Replies are `no-store, private`. Generic workflow commands cannot
supply this evidence. No table, migration, scheduler or store was added.

## Operator control

`dane_profiles` is a separate source-operations capability. It gates this adapter,
the public territory profile (`geographies.profile`) and the DANE context of guided
recipes, whose recipe still answers with `territory_context: unavailable`. Its
runtime evidence lists the ten sources and thirteen used extensions; the schema gate
passes only on a positive local verification (`DANE_RETAINED_PROFILE_VERIFIED`),
freshness stays `attention` and there are no refresh runs. Restoration requires that
same fresh verification inside the decision fence. Release activation of
`geography_profiles` remains a separate requirement.

## Saved evidence and reports

The saved case renders the typed pack after client verification of tenant, actor,
request, descriptor, definition, extension, supplement and row hashes, the exact
selected observation keys and every displayed difference; it reads no provider. The
current source-impact annotation recognizes only verified packs of the tenant. P18
adds one appendix section per pack (question, territories, choices, values, units,
A-minus-B, states, scope notes, sources, hashes and limits) from the pinned revision;
complete rows appear once in the ordinary retained evidence, and a selected-field
derivative keeps the entire pack as one evidence group.

## Validation

All execution ran on Pegasus under the serial 3 GiB / 2 CPU fence; nothing ran on
the Mac. The release-integration tests use the real artifact, the reviewed ontology
extensions and the DIVIPOLA reference with the real P14 geometry owner, P20 routes,
SQLite P05 and P18 renderer; no provider data is mocked.

- Reconciliation: the artifact digest and size, thirteen definitions and extensions
  by exact hash, ten source bindings, 33/1,122 geography codes and 31,562 row
  occurrences; poverty and capital-IPC gaps, the 24 published city IPC series,
  absent first-year growth, null 2046–2050 population components, 2024-only
  municipal composition and all twelve SIPSA signals with their method. Replaced,
  symlinked, recompressed or partially reviewed inputs refuse capture.
- Pair matrix with exact decimals (for example Bogotá minus Antioquia 2025 GDP at
  current prices, 194126.737), a true published zero, unavailable values, unpublished
  scope, capital and national context, parent-share and CENU-basis refusals,
  ambiguous duplicate keys, mixed levels and cutoffs, and the bounds above.
- API/P05: department and municipality pairs save, replay the original revision
  with no further capture after the artifact is removed, and refuse a forged preview,
  a changed descriptor, a mislabeled case, an oversized pair and a changed artifact.
  Final-writer withdrawal and revocation, revocation after capture, cross-tenant
  reads, generic evidence injection, exact affected work, quarantine of the catalog,
  public profile and recipe context, and restore requiring fresh verification pass.
- P18: the HTML appendix and the complete selected-field evidence group render from
  the saved pack; a changed pack is refused. The full report journey reaches native
  PDF rendering and fails there with `REPORT_PDF_RENDER_FAILED` because Pegasus lacks
  the native PDF libraries; it is deselected and remains a pending gate.
- Browser client and BFF: registry/label parity with P01, binding and arithmetic
  refusals of rehashed packs, late-reply and session fences, uncertain-save retention
  and exact reconciliation, and closed private routes with `no-store` forwarding.

Runs `dane-r1`–`dane-r3` record the iterations. Run `dane-r4` on the documented
source passed formatting (no change), the paired OpenAPI export (no change), Ruff,
boundary, lock and reference checks, the 51 focused DANE tests, both TypeScript
checks, 83 Node tests and 787 Vitest tests. Its full pytest run passed 4,013 tests;
its 35 failures and 58 errors are host conditions outside this feature (missing
native PDF libraries in every report-rendering test, Lance requiring AVX2, retained
source-foundation inputs not provisioned in that checkout, the runner's `basetemp`
name and a group-writable test file under the service umask). Logs are under
`cpdi-local-build/runs` on Pegasus. The paired OpenAPI snapshots contain 305
protected operations; the tenant-isolation inventory lists the three new operations
as not exercised by that audit.

The client and report fixture `fixtures/geography/dane-profile-brief-pair.json` is
the exact real Bogotá/Arauca capture; the reconciliation test regenerates it and
fails on any drift. Not established: actual browser journeys (desktop and 375 px),
native PDF rendering on Pegasus, deployment, operator quarantine/restore on the
cluster, and genuine customer usefulness. Remaining market questions, original
workbook replay and source refresh are separate work.
