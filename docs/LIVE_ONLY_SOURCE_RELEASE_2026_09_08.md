# Real-source semantics and product-data cleanup

This document records the follow-up to `SOURCE_SEMANTICS_2026_09_08.md`.
Release `sha-d433f9e4c408e51839a6b0efae4fc91f40ffe410` is deployed on the LAN
K3s cluster. All five service deployments passed independent live verification.
This is a content-addressed snapshot of the working tree, not a Git commit or
universal semantic/source approval.

## Product authenticity

- Public release acceptance now looks up the real company DISTRACOM and reads
  OFAC/UN publication evidence. It cannot create synthetic cases or notes.
- Two prior synthetic acceptance cases were identified in the private operator
  tenant. They were not publicly accessible. Their original append-only notes
  must not be deleted by disabling database protections. An additive, audited,
  recoverable quarantine was applied to those exact two cases; original history
  remains intact. Fresh authenticated details return 404 and the operator case
  list is empty, without a next page. This is not genuine-case acceptance.
- The deterministic fake embedding provider has been moved out of the shipped
  package into isolated test support. It was not selected by the inspected live
  API/Dagster composition. This is not a claim that every historical test fixture
  has been deleted.
- Home/territorial screens no longer advertise unqueried availability or fixed
  geographic counts. Missing 2026 population cannot be replaced by another year
  under a 2026 label. GDP and municipal value-added labels follow returned periods.
  Official DANE population projections remain explicitly labelled projections.

## Semantic changes

The integrated source-rule registry contains **14 records for nine exact source
identities, with 85 field mapping occurrences**. Five records validate bounded
source rules, five are blocked, two are review-only and two record rejected
connections. These are not 14 enabled customer workflows or whole-dataset approvals.

EVA source `uejq-wxrr` adds explicit rules for all 18 published fields. They retain
municipality, crop classification, disaggregation, cycle, physical state and
period; planted/harvested hectares, tonnes and reported yield stay distinct.
Reported yield is not overwritten with a recomputed value. A zero denominator
produces an undefined derived yield, not zero.

The exact source metadata identifies a 2022 change: transient-crop harvested
area, production and yield use effective harvest periods from 2022, versus
planting cohorts earlier. The executable recipe and ontology projection are
revised accordingly. `decision-reads/4` creates different cache keys from `/3`;
old cached descriptions cannot masquerade as the new recipe. The 2021–2022
percentage change is withheld conservatively, with a methodology-break status.

The worker normalized 200 actual rows across 2021/2024. All 18 fields were present
in those samples; eight reported yields differed from the computed ratio and one
row had zero harvested area. These are preserved observations, not automatically
classified source errors. Independent main-agent live checks read six additional
transient-crop rows and confirmed the period rules, six code memberships and
rejection of company-identity joins. Temporary source bodies were removed.

Municipal-code membership does not establish historical boundary equivalence,
a crop-to-CIIU crosswalk, company identity, sales or demand. Whole-source grain
uniqueness, universe, null reasons and several statistical revisions remain
unresolved. An earlier incorrectly assigned dataset ID returned 404; those
receipts remain as assignment-error history and do not enter semantic coverage.

TRM was independently rechecked against 100 actual returned intervals. All
passed the installed normalizer; the response was 11,990 bytes. This new bounded
check does not claim a fresh whole-source or atomic snapshot. The prior full
8,341-row receipt remains separately pinned.

## Recovery and coverage boundaries

Current recovery accounting remains 3,141 observed profiles, 966 native zero
non-null counts, 12 empty filtered queries and eight retired declarations, totaling
4,127 original targets. Historical evidence is preserved separately.

The inventory still accounts for 121,711 source objects and 22,120 registry
records; these are not counts of semantically approved datasets. The broad
first layer remains incomplete. This release must not turn unresolved meanings,
units, access, populations or joins into approvals merely to improve a counter.

## Verification records

Source receipts and operator artifacts are under `artifacts/live-only-20260908/`
and `artifacts/releases/live-only-20260908/`; compact, deployable source evidence
is under `releases/native_stack_r1/data/source-semantics/`.
Local tests, including isolated regression tests, are not used as proof of real
source connectivity or deployment. The actual candidate read 13 exact targeted
source records and the frozen 14-rule registry using the installed application
and retained reader, without fake dependencies or new source downloads.

The independent post-rollout check verified all five actual OCI configuration
digests, pod ownership, unchanged resources/replicas/placement, readiness and the
mounted activation hash. API and Dagster remain on Pegasus; the frontend remains
on Thinker. The activation hash is
`be852239197610086e7419e38a1131e8b4047dc1c53111e1d73cb0fa66777ef4`.

Real LAN acceptance passed all five aggregate recipes for Antioquia, 2023/2024:
crop supply, public contracts, procurement methods, procurement sectors and
tourism registrations. Each reused identical source evidence on repeat and
aligned three DANE context groups. Scratch was empty; retained decision storage
was 900,740 bytes at that check, before the additional 2022 query.

The additional real 2021/2022 EVA query returned 210 aggregate groups. All 107
growth comparisons were marked `methodology_break` with percentages withheld;
actual observed values remained present. The repeat reused evidence and scratch
cleanup passed. No mocked source responses were used.

Real DISTRACOM lookup returned four observations and reused its evidence. OFAC
and UN returned independent `no_name_candidate` results with `clearance=false`.
No genuine private case was supplied, so genuine case persistence/restart UAT
remains **not checked**, not replaced by another synthetic record.

Browser verification after reload confirmed actual municipality counts (11 for
Amazonas, 125 for Antioquia), period-labelled DANE indicators, the corrected
3,141 recovery counter, `eva-crop-supply/2`, and the exact EVA owner's 18 declared,
owned and profiled fields. DISTRACOM's real profile displayed its observed
2021–2024 coverage and kept unvalidated financial units and growth blocked.

Receipts: `post-rollout-verification.json`, `product-live-deployed.json`,
`decisions-live-deployed.json`, `eva-live-deployed.json`, and the private
`quarantine-d433-dry-run-r3.json.applied.json`, all under
`artifacts/live-only-20260908/`.
The separate `quarantine-postcommit.json` independently verifies two retained
cases, two retained notes, two active quarantines, valid linked audit events and
a passing audit chain against the exact deployed P05 code. Main independently
rechecked those stored counts. No historical originals were erased.

## Release errors and remaining boundaries

All three final archive vulnerability scans exited 0. There are no reported
critical or fixable-high findings; API and Dagster each still report the existing
unfixed libpng `CVE-2026-22020` finding. The renewed publisher conflict receipt
does not grant production security approval. Trivy's first web scan hit the
shared-cache lock; the exact archive passed a serial retry. Code-secret findings
were individually reviewed; compressed data was excluded from that bounded
scan, so this is not a whole-archive secret-scan claim.

The cleanup first stopped on a group-writable bootstrap token, then on inherited
directory SGID. The exact token was tightened from 0660 to 0600 without reading
or exporting it. Private directories now accept only 0700/02700 with the actual
10001 owner/group; SGID inheritance is documented by
[Linux mkdir](https://man7.org/linux/man-pages/man2/mkdir.2.html), not permission
for group access. Shared-UID processes are still the same trust boundary.

The first quarantine apply rolled back: its helper passed MutationContext's
`reason` field into the strict ReadContext. An independent non-writing probe
confirmed `extra_forbidden`; fresh SQL found zero quarantine events and the two
original cases/notes intact. The helper now constructs the supported read-context
fields explicitly. A fresh dry run/review preceded successful apply. Failed
attempts, old operator copies and private plans remain preserved.

Broad source meanings, units, universes and safe joins are still unresolved.
In particular, the access column in the source index is still backed by its own
historical access ledger: it can show "declared only" beside newer semantic
sample evidence (observed for EVA). Those newer receipts need reconciliation
into the access ledger; do not reinterpret its zero count as "never queried".
This release does not enable every catalog dataset, financial comparison, PEP,
judicial screening, SSO, or customer case UAT.

The first freeze (`sha-26e48c9617a923bc33827784be55995ff63bf609`) was rejected by
the actual runtime reader because a rebuilt coverage-index manifest had not yet
been rebound into the root evidence manifest. No image was built or deployed
from that candidate. Its `snapshot/` archive is preserved; corrected inputs use
the separate `snapshot-r2/` path. The earlier stale index rejection is also
retained in the operator transcript; hash checks were not bypassed.

For changes to an existing projection, rebuild in this order before freezing:

```sh
uv run python -m releases.native_stack_r1.build_source_semantics
uv run python -m releases.native_stack_r1.source_foundation_semantic_contracts
uv run python -m releases.native_stack_r1.build_source_foundation \
  --data releases/native_stack_r1/data --output releases/native_stack_r1/data/source-foundation
uv run python -m releases.native_stack_r1.source_foundation_coverage_matrix \
  --data releases/native_stack_r1/data \
  --output releases/native_stack_r1/data/source-foundation/coverage-matrix
uv run python -m releases.native_stack_r1.build_source_foundation \
  --data releases/native_stack_r1/data --output releases/native_stack_r1/data/source-foundation
```

The final root build binds the newly generated index/enrichment manifest hashes.
Instantiate the actual `OntologyCoverage` reader and query the revised exact
source before freezing. Do not patch hashes by hand or treat an individual
builder's successful exit as proof that all derived artifacts are coherent.
