# Completion and cleanup — October 2, 2026

Work in progress against the entire [product plan](FINAL_PRODUCT_PLAN.md) and
[162-row acceptance matrix](ACCEPTANCE_MATRIX_2026_09_30.md). This record does
not redefine completion around the fixes below or promote fixture tests into
customer acceptance. The September 30 integration was the starting point at
`9192ed9`; the live pilot initially ran `sha-6a7335c5…`.

## Consumer evidence and assigned review follow-up

The stacked follow-up adds one bounded [ENUT care brief](ENUT_CONSUMER_BRIEF.md)
and [evidence-bound review tasks](REVIEW_ESCALATIONS.md). Both use existing P05
revision and operation ownership; neither adds a migration. Shared-route and
workflow-guard integration received an independent review with no material
finding. The current inventories contain 312 API operations, 293 protected
operations and 242 product routes; finite tenant-audit provenance is unchanged.

At source `9cd48fe` plus the generated OpenAPI patch, Pegasus passed 95 focused
Python tests and six separate producer tests. One native PDF/restart test remains
deselected pending Pango installation. The full web run passed 79 Node tests and
715 Vitest tests (one skipped), production build and both TypeScript projects.
Lint, formatting, boundaries, references and lock checks passed. The first Python
invocation mixed operation tests with same-named package tests and failed at
collection; the separate corrected commands passed. Full logs preserve both
attempts. Peak memory was 775.1 MiB for web and 443.3 MiB for the Python retry,
with no swap. Both OpenAPI exports have SHA-256
`fa71f8180b70faed719d974a06e2edd597035f4e3900d390b4a1f9fb156a5d84`.

The finite ENUT browser journey passed at `ed33617` using actual retained
SurveyReads, normal API/P05 owners and the Node BFF. It covered preview, annex
invalidation, committed 201 deliberately replaced with 503, reload and original
receipt recovery, and six typed cells surviving case reload. The exact result was
`case_00000004` revision 1, SHA-256
`daf7bb3366f5dfbe2ad491e37c3cde5a2942d9ae0c2a8641f0cc22f03354ac35`.
P05 retained one revision and no reports; three producer calls remained unchanged
after recovery. Mobile 375×812 had document width 375 and keyboard table scrolling;
signout cleared private evidence. Teardown removed temporary state, credentials,
servers and tunnel without forced termination; peak memory was 436.3 MiB. The
receipt is `artifacts/completion-20261002/enut-browser-r1/acceptance.json`.

Hosted CI now passes all seven jobs for PR9 (`37062306345`) and PR10
(`37067397074`, source `54d6cd3`). PR10 passed 3,751 offline tests, 677 operational
tests, 79 Node tests and 706 Vitest tests in the hosted source closure. The
hosted native PDF assertion normalizes layout whitespace; it does not replace
Pegasus native rendering acceptance. Escalation browser acceptance, Pegasus
native PDF/derivative restart, report-retention browser acceptance, deployment
and genuine customer acceptance remain open.

The next stacked [published consumer builder](PUBLISHED_CONSUMER_BRIEFS.md)
uses all 5,386 retained cells across nine reviewed families through one bounded
selection owner. Its application, retained-source, full web and corrective
Pegasus checks pass. The finite browser journey retained 20 exact cells across
all nine families through a deliberately lost save response and fresh sign-in.
A discovered mobile native-select overflow was fixed and the 375×812 layout and
keyboard flow rechecked. The detailed receipt preserves the IAB touch limitation.
Current source has 315 API operations, 296 protected operations and 245 product
routes; the finite tenant audit explicitly records the three new operations as
unexercised. No migration or deployment is included.

The sole superseded prerequisite stash was removed after its owner confirmed it
was unused. Its complete unique Git history, working/index patches and metadata
were verified and retained under `workspace-archive/prerequisite-stash-fc6d24e`.

## Retained department briefs — isolated follow-up

The department adapter now saves one or two exact retained recipe results in
normal market cases and reports. It uses the original P03 result/source receipt
chain, current authorization and serving gates, and the existing workflow
operation owner. The former API-only recipe validator now has one shared P01
owner, reused for private capture; no parallel persistence or migration was
added. Missing/ambiguous groups do not become zero or a fabricated delta, and
dynamic DANE context remains explicitly outside this capture.

The isolated real API/BFF journey passed filtered pair preview, deliberate lost
accepted-save reply, reload/reconnect and exact operation/revision recovery
without another recipe read. Saved source annotation, desktop 1488×982 and
mobile 375×812 with document width 375 passed. Temporary credentials, state,
servers and browser overrides were removed. The retained receipt is
`artifacts/department-brief-20261002/browser/acceptance.json`; actual HTML/PDF
generation after source pruning/withdrawal is covered by P03/P05/P18 tests.
See [the contract and limits](RETAINED_GEO_BRIEFS.md). This follow-up is not part
of the frozen R6 release and does not close genuine-customer or broader
answerability-builder acceptance.

## Scenario and unfinished-work acceptance — isolated follow-up

The actual built UI, BFF, TLS API, P05 and P18 completed a declared paint
scenario: 100 m², surface ratio 2, two coats, 10 m²/litre coverage and 10% waste
produced 44 litres; coverage sensitivity of 5 and 20 produced 88 and 22 litres.
Blanking the required area immediately invalidated the preview. A deliberately
lost successful save response recovered the exact committed case without a
second creation. After an explicit needs-information decision, report generation
produced four verified artifacts. The browser's downloaded PDF matched P03, and
restarting the API preserved the exact case revision, scenario and artifact
hashes. All records were synthetic and isolated. Retained evidence is in
`artifacts/completion-20261002/scenario-ui/acceptance.json` with the PDF and
before/after restart receipts.

At an actual 375 × 812 CSS viewport, document width was 375 and the saved
evidence disclosure worked by keyboard. This establishes DOM overflow and
disclosure behavior, not full mobile visual acceptance. The check identified
missing keyboard focus on scenario table regions and a missing explanation for
the disabled report button while a decision is pending. Those findings and
retained scenario editing/comparison are addressed by the local follow-up below.
The temporary database, credentials, certificate, duplicate browser
download, servers and test tab were removed; the verified PDF remains.

The [unfinished-work feed](UNFINISHED_WORK.md) is now integrated locally. Its
four authorized execution owners and exact historical destinations passed
isolated browser acceptance in its workstream. Root integration preserves the
document evidence recovery guards and passed nine API/state tests, 51 client
tests and TypeScript validation. It is not included in live R6.

## Integrated follow-up checkpoint

The next source checkpoint also integrates [submitted-document retention](SUBMITTED_DOCUMENT_RETENTION.md)
and [durable geographic refresh outcomes](GEO_REFRESH_OUTCOMES.md). Exact
submitted-file removal retains the original immutable submission and operation
receipts; physical deletion and its restore-inventory checks remain separate
from admission. Geographic attempts retain their own interrupted, failed or
published outcomes alongside the independently verified accepted edition.
Neither workflow was exercised against private production records.

An isolated real P05/API/TLS-BFF browser check reproduced a revoked operator's
old private Home content remaining visible after a 401. The shared private
transport now invalidates only the matching active operator credential and
unmounts its private workspace. A late rejection cannot clear a newer session;
403, server and transport errors remain distinct, and uncertain-command markers
are preserved. The same browser journey then proved that revocation removes
the loaded case and every private Home section. Fourteen focused tests pass,
including unchanged customer CSRF behavior; independent review found no blocker.
The temporary database, keys, certificates, listeners and browser tab were
removed. Evidence is in `operator-revocation-ui/acceptance.json` under the main
completion artifacts directory.

[Retained scenario editing and comparison](RETAINED_SCENARIOS.md) now binds the
selected case revision, scenario and preview hashes, requires explicit review of
changed input provenance, and appends a new revision without changing the prior
report. The isolated browser checked 44-to-88-litre comparison, a separate
88-to-132-litre edit with a deliberately replaced 502 save response, reload and
original GET-receipt recovery. An earlier transport-level failure was transparently
retried by Chromium with the same key; that is recorded separately as idempotent
replay. Wrong-tenant selection made no case request, restricted-case denial
removed the editor, and restart preserved the original report's four artifact
hashes. Temporary state, credentials, listeners, tabs and overrides were removed.
Result tables are now named keyboard-focusable regions, and the pending-decision
report gate explains the required saved decision.

[Source-operation recovery](SOURCE_OPERATION_RECOVERY.md) also preserves the
original uncertain marker after permission loss or any refused retry. Late
responses can remove only their exact matching marker within the current editor
session. This prevents an old source or meaning decision from clearing a newer
command's recovery state. It changes no source admission or backend authority.

The release operators now include a reusable offline image runtime check derived
from frozen source inventories. Both actual R6 Python images passed P22 module
imports, generated OpenAPI equality, all 36 migration checksums and disposable
database integrity without network or host mounts. The stateful entrypoint still
requires normal pretraffic acceptance. Independent review found no material
blocker and requested an added refusal for future unclassified runtime Python
files, so a new module cannot silently escape this gate.

At `58fb5ff`, the integrated focused geographic refresh, document-retention and
restore-inventory suites pass all 30 tests. The complete web run passes 75 Node
checks and 644 Vitest tests (one skipped), with TypeScript, build, Ruff, package
boundaries, references and lock integrity. Both current OpenAPI snapshots are
regenerated together; frozen R1 remains unchanged.

The final integrated scenario/recovery checkpoint passes 29 focused server and
operator tests, 76 Node checks and 675 Vitest tests (one skipped), with TypeScript,
build, Ruff, package boundaries, references and lock integrity. Its frozen R1
specification remains unchanged. Full Python and operations regressions and a
versioned release are the next gates.

The earlier `ec113bb` full Python run passed 3,808 tests (25 skipped, four
deselected) with one failure caused by the invocation placing temporary files
outside the required `artifacts/tmp` tree. The exact failing tooling test passes
with the normal configured invocation; no product or test code was changed for
it. This records a full run plus a focused correction, not a clean full-run
result. The separate operations run passed 669 tests (nine skipped, one
deselected). Its full web baseline passed 74 Node and 621 Vitest tests (one
skipped). Subsequent changes still require their final combined source and
release checks.

A separate bounded middleware audit at `ec113bb` rejected all 825 requests to
275 protected operations using missing, invalid and normally revoked operator
credentials. It used isolated normal P05 principals and fresh applications to
stay within the unchanged request limiter. This proves those authentication
refusals; it does not establish all-route cross-tenant resource isolation or
coverage of routes added after that source checkpoint. The earlier rate-limited
attempt and corrected audit receipts both remain retained.

## Completed operational work

- Rechecked the current checkout, every registered worktree and the live cluster.
  Thinker and Pegasus are Ready; Sony remains NotReady.
- Fixed Pegasus network persistence. The old systemd drop-in used
  `K3S_NODE_IP` and `K3S_FLANNEL_IFACE`, which K3s does not support as environment
  variables. The node now loads the documented `node-ip` and `flannel-iface`
  keys from `/etc/rancher/k3s/config.yaml.d/99-cpdi-network.yaml`. The old drop-in
  is backed up in `/var/backups/cpdi/network-20261002`. After restart, the actual
  kubelet arguments advertise the Ethernet IP, the node is Ready, the API remains
  healthy, and the full cross-node DNS/network verifier passes. The LAN address
  still needs a router reservation or static network assignment to guarantee
  persistence across a changed DHCP lease; no router configuration was changed.
- Corrected the network verifier to reject unsupported environment-only pins,
  inspect YAML drop-ins, and target only Thinker/Pegasus when other nodes exist.
  Thirty-two focused tests pass, including execution of its real remote
  preflight against conflicting, quoted, appended and ambiguous configuration.
- Removed the clean, merged `integration` and `geo-mapping-service-00c2c8`
  worktrees (about 3.9 GiB before removal). Every ignored non-cache file was
  compared with the retained-data checkout. The unique lock receipt and symlink
  inventory were preserved; branch history and original retained datasets remain.
- Converted the retired primary checkout to a reversible cone sparse checkout.
  It remains the shared Git administration directory. All tracked blobs and
  unique untracked evidence were preserved and hash checked; this reclaimed
  3.739 GiB. Restore its tracked working files with `git sparse-checkout disable`
  in that checkout. Removed 2,450,183,312 bytes of verified, never-deployed
  superseded build artifacts and three exact unused local image tags.
- Archived and removed two suspended September 8 RUES Jobs after verifying they
  had no active pods, using UID/resource-version deletion preconditions. Original
  and suspended restore manifests are retained; source checkpoints were unchanged.
- Removed the later fully merged screening/source-impact local branch and 43
  empty inactive test directories. Six unused local R2/R3 Docker tags were removed
  after checking that no container referenced them and hashing their retained
  image archives against verified OCI receipts. Current R4 tags, cluster images,
  frozen contexts and all recovery evidence remain; this is not an image-archive
  deletion or a global Docker prune. Exact restoration commands and results are
  in `workspace-archive/`.
- Hydrated and verified this checkout's real 379-file retained metadata closure
  against the trusted manifest (1,156,160,253 bytes).
- Measured the existing LAN release with 32 anonymous requests at concurrency 2:
  readiness p95 87 ms, geo catalog 2,693 ms, whole-city census 3,733 ms and a
  1 km facilities selection 1,292 ms. All corrected-plan thresholds passed;
  an earlier invalid-layer request remains in its separate failed receipt.
  Costs and the cross-store materialized-dataset total are explicitly unknown.
  This is a small pilot measurement, not production capacity or source-ingestion
  throughput. Receipts: `load-baseline-r2-plan.json` and `load-baseline-r2.json`.
- Consolidated the reusable snapshot build, scan, OCI verification, online
  backup, optimistic rollout and read-only acceptance programs under
  `ops/kubernetes/snapshot_release/`. Historical programs and receipts remain
  retained evidence; new releases no longer need dated copies of operator code.
- Added root onboarding documentation and corrected stale authentication,
  current-release and host-resource instructions. CI now installs the locked
  frozen-client TypeScript compiler and runs the operations suite. Its Oracle
  memory check accounts for the separate internal API process (8,448 MiB total).
- After PR #7 acceptance, fast-forwarded the clean main checkout to `3207c19`
  and removed two more fully merged local branches using ancestry-checked
  deletion. Their commits, release receipts and remote branches remain retained.

K3s references: [agent options](https://docs.k3s.io/cli/agent),
[configuration files](https://docs.k3s.io/installation/configuration).
Operational receipts are under `artifacts/completion-20261002/`.

## First implementation wave deployed to the LAN pilot

| Work | Boundary |
| --- | --- |
| Exact-revision workflow readiness and recovery | Case checks/rankings must match the displayed revision; uncertain writes retain their key until hash-verified readback; recovery is scoped to tenant and actor. |
| Customer session lifecycle | Existing OIDC flow, bounded invitation state, HTTPS provider endpoints, expiry/revocation and stale-response handling. A deployed customer provider remains unconfigured. |
| Geo consistency | One retained revision for map/analytics, immediate invalidation after selection edits, point filters, declared tile zoom, bounded cache/timeout behavior. The refreshed crash revision passed API, tile and browser filter acceptance. |
| Batch intake | Safe bounded file parsing, explicit case-ID mapping, row errors and duplicate correspondence; preview-bound execution and server usage admission. |
| Commercial scope | Offering, buyer industry and buyer channel are separate; unsupported channels cannot execute a procurement query as demand evidence. |
| Repeatable releases | Versioned operators fence traffic, drain launches and stop writers before backup and promotion. Independent safety review, frozen image/scan/OCI checks, a live backup, promotion and pre/post-traffic acceptance passed for the first wave. |
| Coverage counters | Latest scan per source, traceable scanner/version/status/dates, incomplete warnings and explicit unsupported filters. This remains distinct from unique-resource inventory. |
| Measured pilot load | Explicit anonymous LAN measurement mode; publish actual bounds, unknown costs and failures separately from production acceptance. |

The first-wave product changes passed the full Python suite: 3,492 passed, 25 skipped
and four deselected. The web suite passes 61 Node checks and 282 Vitest tests
(one skipped), with TypeScript validation. The frozen operator suite passed 485 tests (nine skipped, one deselected).
Live cutover exposed three operator assumptions: empty EndpointSlice lists can
be null; network-policy rejection may return ECONNREFUSED; deployment placement
may use affinity. Corrections preserve the closed-traffic guards, require a
positive API-to-scanner check and bind reopening to verified pod node identities.
Their 82 focused safety tests, independent review and full operations suite
(505 passed, nine skipped, one deselected) passed. These operator-only
changes are separately committed and recorded; they do not rewrite frozen images.

The deployed first-wave release is
`sha-9c3a59a462656c1359bd084001f0a62308f101c9`, built from frozen content based on
`01e16725bc8df1c2329e23e79b1b356d947d3847`. All three image archives and their OCI
chains passed verification; image scanning passed the documented LAN policy,
including recorded accepted unfixed OS findings. All app writers were stopped
before the prior-image SQLite backup. Integrity, content fingerprints and all 27
migration IDs passed; promotion and configuration changes occurred while traffic
was closed. Pre-traffic acceptance passed at 09:45 UTC and post-traffic acceptance
at 09:46 UTC on October 2. All five app deployments became ready with the verified
images. No synthetic product records were created. The Bogotá crash refresh completed with 462,077 retained rows from 232 source
pages, matching the source count with no exclusions. Revision
`20261002T095425Z-7f28c269330e` is selectable. A 1 km circle returned 8,344 crashes;
filtering years 2022–2026, hours 6–9 and class CHOQUE returned 186. Selection,
hexbins and the browser agree (0 with deaths, 132 with injuries, 54 damage-only).
The decoded tile contained all four filter properties on all 15,094 features,
and the old retired revision correctly refused analytics. The browser recorded
no console errors and visibly blocked the unsupported private-buyer channel.
The full goal remains open.

The post-release load run made 32 anonymous requests at concurrency 2 with zero
errors: readiness p95 157 ms, geo catalog 2,874 ms, whole-city census 4,205 ms,
and 1 km facilities selection 2,178 ms. All declared thresholds passed. These
results do not show a performance improvement over the baseline. The first
post-load attempt ran requests but failed to save its evidence because the
output path was relative; its log remains separate from the successful retry.

CI's new operations step exposed missing retained-data declarations in the
survey reader and brief tests. Those tests now use the repository's existing
`retained_data("survey-discovery")` convention: they run against installed real
evidence and report a named skip on code-only checkouts. Isolated survey tests
remain enabled everywhere. This does not turn absent data into acceptance.
Release receipts: `artifacts/releases/completion-20261002-r2/snapshot/plan/`.

An isolated browser journey exercised the actual HTTP API, Node gateway and P05
SQLite state with disposable source fixtures. It rejected a formula in an
ignored CSV column, required explicit case-ID mapping, retained three original
rows as two independent cases, showed quota admission before confirmation,
created exactly one batch, verified readback and reopened it after reload and
reauthentication. No source execution or production writes occurred. The browser
reported a 582 px CSS viewport despite requesting 390 px; only the observed
582 px no-overflow result is established. Secret-free receipts and screenshots
are under `artifacts/completion-20261002/browser/`; fixture servers, credentials
and the temporary database were removed.

## Second implementation wave deployed; acceptance follow-ups remain

The first release was merged as PR#3 (`4d34e44`); the clean native-stack checkout
fast-forwarded to it. The temporary CI repair worktree was archived recoverably.
Seventeen merged local branch references were removed after ancestry verification;
names, hashes and restore instructions remain in the cleanup receipt. No remote,
archive, active or unique-history branch was removed. After PR #6 merged, two more
unattached ancestor branch references were removed with exact restoration hashes
retained; the active implementation worktrees and their unique receipts remain.
The second wave initially deployed as `sha-023d8fda291dadaffdc604732d61fa513a3d07a7`.
Its population refresh exposed a packaging omission; the corrected forward
release and successful publication are recorded below. Acceptance boundaries remain explicit:

- Interactive screening now has durable quota admission, atomic usage/work receipts,
  lease recovery and same-key browser reconciliation. Source-impact flags bind the
  exact retained work revision and leave original reports/cutoffs unchanged.
- Repeated watch/batch refresh executes the policy's selected private and public
  checks under the current actor/owner authority. One transaction finishes work,
  usage, projection, change and audit records; unknown completeness cannot remove
  earlier findings or advance an incompatible baseline.
- Company relationship table, graph, dated timeline and evidence inspector share
  selection and filter ownership. Browser checks exercised graph membership,
  refreshed receipts, keyboard selection and scope clearing.
- Dedicated workspace search reuses the palette's typed request/results and current
  session boundary. Isolated browser checks passed. The live public groups, source results and
  keyboard navigation subsequently passed at an actual 375 × 812 CSS viewport,
  with document width 375 and no console errors.
- Automatic SECOP required-schema drift quarantine has immutable incidents and
  guarded restore proof. This does not implement semantic drift or every producer.
- Retained report comparison reads two exact original artifact snapshots. Explicit
  selected-field extracts have independent artifacts, immutable lineage and bound
  sharing; omission canaries, access revocation and recovery tests are included.
- Finite bulk owner assignment binds explicit case IDs/revisions/hashes, current
  target membership, preview and all-or-nothing update receipts.
- SDP2026 urban population locally joins112UPZ zones and7,902,685 residents, with
  exact spreadsheet edition, source/boundary links and cached-formula warning.
  Strict joins and all15legacy layer hashes pass. No household/within-circle
  allocation or municipality-wide total is inferred. The live normal refresh and
  API totals now pass; mobile overflow and catalog timing remained open until
  the third wave below.

The final integrated Python suite passed 3,623 tests (25 skipped, four deselected),
operations passed 523 (nine skipped, one deselected), and the web suite passed
65 Node checks and 392 Vitest tests (one skipped). TypeScript, Ruff, boundaries,
locked dependencies and reference checks passed. All seven hosted CI checks
passed at `e589abe` and the packaging follow-up `62e261f`; the code-only runner recorded 3,447 Python and 466 operations
passes, with named retained-data skips. These differ from the full local run
because hosted CI does not contain the retained datasets.

Isolated browser acceptance used the real API, BFF and SQLite/object-store paths
for retained report comparison, selected-field generation, lost-response recovery,
verified PDF download, bulk assignment and stale-revision refusal. No customer
records were created in the LAN pilot. Test servers, databases and credentials
were removed. Receipts remain under `report-ui/`, `bulk-ui/` and `browser/` in the
October 2 artifacts. Bulk refusal left its old preview visible; a subsequent
isolated branch fixes that UI limitation.

The second release used a fresh quiesced backup at 11:35 UTC, promoted migrations
0028–0031 behind closed traffic, and passed pretraffic at 11:40 and posttraffic
at 11:41 UTC. All three image chains and the documented LAN scan policy passed.
The original 15 geography layers remain available. The first population Job
failed before fetching or publishing: its API image lacked `cpdi-parsers`.
The failed Job/logs are retained. Commit `62e261f` adds the locked P22 parser
closure and image-build import checks. Its built API image, with networking
disabled, successfully parsed the exact official ODS: 3,472 validated rows,
112 selected UPZ and 7,902,685 projected residents. The forward image's runtime
comparison adds only `cpdi-parsers` and `fastexcel`; DuckDB native and extension
binaries, all migration inventories and startup implementation are unchanged.
The corrected release `sha-ef6b7667b0c362199e529b325712c5ee38293808` took a new
quiesced backup at 12:12 UTC (SHA-256
`d41b6904d50f66892f58affd07762dd60f6e287c64c7529f115d7dec4995f207`),
passed pretraffic verification at 12:16 and posttraffic at 12:17 UTC, and reopened
with exact running-image identities. The data import Job expired before its
completion could be captured; installed provenance hashes, node image presence
and the mandatory running-image checks provide separate evidence. Its absence
was not treated as proof of successful import.

The population refresh then published 112/112 UPZ, zero geometry exclusions,
159 tiles and 7,902,685 projected residents. Sex/age totals reconcile. The live
catalog now has 16 layers (12 for Bogotá). Browser checks verify the exact source
edition/links, revision and whole-zone method. They also found two mobile
overflow causes: an unwrapped legend and the expanded SHA-256. A scoped CSS
correction is committed and passes a 375px preview with the exact edited stylesheet;
compiled live acceptance is still pending. The first 40-request load run
failed catalog/census timing bounds despite zero HTTP errors. The exact-plan
repeat with the browser closed again failed catalog p95 (5,917 ms versus 3,000),
while readiness, census, facilities and population passed. Both failures remain
recorded, and catalog performance is under investigation.

PR#4 merged at `ccdd5a5`; the clean main checkout fast-forwarded to it. Subsequent
history, source lifecycle, paired recovery and acceptance fixes are isolated on
the next integration branch. The full product goal remains open.

Detailed scope/receipts: [relationship selection](COMPANY_RELATIONSHIP_SELECTION.md),
[search](DEDICATED_WORKSPACE_SEARCH.md), [source quarantine](AUTOMATIC_SOURCE_QUARANTINE.md),
[retained reports](RETAINED_REPORT_VIEWS.md), and
[SDP population](../geo/SDP_UPZ_POPULATION_2026.md).

## Third implementation wave deployed to the LAN pilot

[PR#5](https://github.com/nicoceron/col-data-engine/pull/5) adds the
[directory generation lifecycle](SOURCE_GENERATION_LIFECYCLE.md), immutable
[change history and private detail links](CHANGE_INBOX.md), and
[paired app/catalog recovery](../../ops/kubernetes/snapshot_release/PAIRED_RECOVERY.md).
Staging retries bind their original generation, retained readers reject SQLite
sidecars, and recovery verifies the final four-table generation schema. The
retained screening migration check reaches `p05_0033` without rewriting its
receipts. These are integrated engineering changes, not a live source adoption.

The independent security review of the bounded
[bearer verification proof cache](BEARER_VERIFICATION_CACHE.md) found no material
blocker. Current credential, service-account and route authorization still run
for every request. No CPU resource limit or load threshold changed. Geo catalog
reads resolve each manifest once and bind cached file proofs to its exact hash.
The same live load plan must pass after deployment before claiming improvement.

The unused Dagster `RepeatedWorkExecution`, gateway and producer prototypes were
removed with their two isolated synthetic tests. Repository, exported API and
entrypoint review confirmed that the signed P20 job owns real execution; its
job/sensor and authorized route tests remain. The canonical package graph is
unchanged. Paired recovery passes 50 checks; the integrated operations suite
passes 604 checks with nine optional/retained-data skips and one deselection.
The final web build/typecheck passes with 67 Node checks and 447 Vitest tests
(one optional skip). The full Python regression passed 3,677 tests with 25
declared skips and four deselections; the subsequent prototype removal is
covered by 30 passing final route/contract/migration checks. All seven hosted CI
checks passed at the frozen source base `e1bb45f` and at the subsequent streaming
backup repair `b807c19`; the later credential operator is separately validated.

Home now lists bounded [persisted investigations and their latest runs](HOME_INVESTIGATIONS.md),
including current-session isolation and denied-access clearing. Independent review
and isolated authenticated browser acceptance cover resume, reload, revocation,
tenant changes and a true 375 px layout. Actual-process SIGKILL acceptance and
locked abandoned-spool cleanup are described in [batch recovery](BATCH_PROCESS_RECOVERY.md);
55 final integrated process/source checks pass. These do not prove continuous
Dagster scheduling or a configured customer session.

The mobile drawer failure was reproduced on the current live image: its overlay
had z-index 70 while navigation content remained at 50, so pointer input reached
the overlay. The shared sheet-content layer now uses 80, matching dialogs and
removing duplicate inspector overrides. Compiled 375 px pointer and keyboard
navigation pass; receipts and the exact-size screenshot are retained under
`artifacts/completion-20261002/browser/drawer-compiled-*`. The browser input tool's
coordinate scaling was independently measured and calibrated; actual received
pointer coordinates match the link center. This frontend-only preview had no
API backend and does not count as live verification. The deployed acceptance
below subsequently verified both input paths.

Release `sha-72b56e9f23e01984643e9eee62d99138317c3fdc` uses frozen content based
on `e1bb45f27ac67445bcbfe1473a54ce9e44855e96`. All three OCI chains, transferred
hashes, completed import Jobs and running image identities passed. The LAN scan
policy passed with retained unfixed OS findings; it is not production security
approval. The quiesced paired backup preserved app.sqlite (1,318,912 bytes,
31 migrations) and catalog.sqlite (430,776,320 bytes, two migrations). Promotion
reached 33 app and three catalog migrations with unchanged lake metadata and
native/extension bytes. Pretraffic acceptance passed at 14:18:33 UTC and
posttraffic at 14:19:48 UTC on October 2. All five runtimes are Ready. The
`public-writes-open.json` marker permanently prohibits restoring this backup
over subsequent writes.

The initial paired backup exhausted its 2 GiB memory limit while joining the
entire SQL dump. The separately reviewed operator repair streams the exact same
UTF-8/newline fingerprint one statement at a time. Unicode/BLOB parity and a
32 MiB regression fixture passed; the explicit `retry1` backup then completed
under the unchanged limit with integrity and before/after consistency checks.
The failed Job, source diff and operator hashes remain evidence. No frozen image
was relabeled. Startup acceptance initially ran before API readiness; that
failed receipt also remains intact.

The existing 30-day public viewer expired at 13:48 UTC during maintenance.
Pretraffic correctly refused its 401 response. The new
[trusted-host rotation operator](../../ops/runtime/PUBLIC_READER_ROTATION.md)
used the existing P05 administrator and credential engine to issue exactly the
same viewer role for 30 days, with an atomic audit record. It created no new
authority and did not extend the old row. Kubernetes' inherited directory
setgid bit caused a first refusal before any application mutation; an explicit,
reconciled retry normalized only its newly created private directory. The exact
Secret update used UID/resource-version and old-value tests, followed by one
owned web-pod replacement without changing the Deployment spec. The replacement
returned 200 and the predecessor 401. Both temporary bearer files were removed;
secret-free receipts remain. The final operations suite passed 619 tests with
nine declared skips and one deselection, including 12 rotation tests.

The identical 40-request mixed LAN plan, concurrency two and browser closed,
passed all original thresholds with zero errors: readiness p95 79 ms, catalog
754 ms, census 4,702 ms, facilities 4,289 ms and population 495 ms. Catalog p95
was 5,917 ms in the preceding unchanged-plan run. The other timings do not show
a universal speedup, and this bounded sample is not production capacity proof.
Receipts are `load-post-r5-plan.json` and `load-post-r5.json`.

Live browser acceptance passed at an actual 375 × 812 viewport and document
width 375. Drawer pointer/keyboard navigation, wrapped map legend and expanded
SHA-256 provenance passed with no console errors. Whole urban population remains
7,902,685; the default 1 km circle selects one whole UPZ with 37,836 residents.
Under an explicit temporary 1 s test network delay, changing scope immediately
removed the old total and disabled export until the bound result arrived. All
browser overrides were removed and the test tab closed. Receipts/screenshots
are `browser/drawer-live-r5-*` and `browser/population-live-r5-*`.

Manual directory schema probes, meaningful-change webhook delivery binding,
scheduler interruption recovery and further workflow acceptance are later,
separate implementation checkpoints. They are not included in this image or
covered by its live acceptance. The full product goal remains open.

## Fourth implementation wave: combined source checkpoint

This checkpoint combines four independently reviewed changes. It is not included
in the live R5 images above:

- The fixed Supersociedades directory metadata probe has bounded admission,
  actor-bound recovery, immutable terminal outcomes and incident-bound restore
  evidence. A healthy probe does not publish or reopen a generation. See
  [automatic source quarantine](AUTOMATIC_SOURCE_QUARANTINE.md).
- Meaningful watch changes can enqueue an opted-in webhook bound to the exact
  occurrence, work revision and history hash. Ordinary edits, unchanged runs and
  unknown-only observations do not emit it. Delivery uses the existing secured
  outbox, current authority and exact authorized readback; the isolated acceptance
  used a mock transport, not an external receiver. See
  [watch change webhooks](WATCH_CHANGE_WEBHOOKS.md).
- Actual Dagster worker loss and cancellation are exercised through the real
  daemon and launcher. The normal monitoring deadline terminates an orphaned
  run, the next sensor attempt reuses its exact dispatch, and cancellation does
  not become a retry. See [process recovery](SCHEDULED_WORK_PROCESS_RECOVERY.md).
- Workflow clients preserve uncertain-write markers through permission changes
  and only clear correctable refusals after authorized, exact-key absence. A
  session change during digest or readback cannot post under the old session or
  erase the replacement session's pending operation. Snapshot helper observation
  also stops on failed Jobs and retains UID-bound diagnostics without automatic
  retry; a failure condition alone does not establish writer quiescence.

The combined checkpoint passes type checking, 69 Node gateway/server checks,
502 web tests (one optional test skipped), 650 operational tests (nine skipped,
one deselected), Ruff, package boundaries, reference checks and lock integrity.
The full Python run passed 3,715 tests (25 skipped, four deselected) and exposed
two stale current-migration assertions, which still expected 0033 after 0034 and
0035 were integrated. Updating those explicit inventories preserved the historical
upgrade fixtures; their complete two-file rerun passed 33 tests (one skipped,
one deselected), including both original failures. Both current OpenAPI
snapshots regenerate without a diff; the frozen R1 contract remains unchanged.
Territory briefs, typed commercial assessments and manual geo controls are
separate work in progress and are not asserted by these results.

PR #6 passed all seven hosted checks at `7db21d1` (the tests job took
24m24s) and merged on October 2 at 15:29 UTC as `f40360a`. This source merge
does not change the live R5 image.

## Private-list entry retention checkpoint

[Bounded entry removal](PRIVATE_LIST_ENTRY_RETENTION.md) adds a closed plan and
manager-confirmed purge for retired lists after inclusive expiry, refuses active
historical case holds, and atomically removes all entry payloads and match keys
with minimal immutable receipts. Governance and old case/report evidence remain.
It includes exact-key lost-response recovery, stale confirmation invalidation and
read-only restore inventory checks. Isolated real API/BFF/browser acceptance passed
with one accepted POST, reload/recovery, keyboard access and actual 375 px layout.
No production record was deleted, and backup/WAL/media destruction is not claimed.

## Fifth implementation wave: exact evidence and source controls

This combined source checkpoint also includes [retained city briefs](RETAINED_GEO_BRIEFS.md),
[manual per-layer controls](GEO_SOURCE_CONTROLS.md) and
[citation-bound commercial assessments](COMMERCIAL_ASSESSMENTS.md). City captures
bind explicit primary/related revisions, filters, methods and compatible comparison
bases to an ordinary market-case revision and fetch-free report. Geographic
quarantine/withdrawal/restoration covers all 16 declared layers with current and
transactional write gates; a denied hazard remains unavailable rather than zero
risk. Browser tile cache bypasses were removed; retained P14 file/query proof
caches remain. Commercial fit and certificate scope bind exact retained fields
or clean document pages, distinguish issuer accreditation from supplier
certification, and reopen qualification after an explicit reassessment.

The combined browser suite passes 71 Node checks and 575 Vitest tests (one
optional skip), with type checking, build, Ruff, boundaries, references and lock
integrity. Current API/consumer OpenAPI snapshots are regenerated together;
frozen R1 is unchanged. The complete operations rerun passes 655 tests (nine
skipped, one deselected). Its initial run exposed nine failures in one directory
fixture that assumed its contract was first; selecting the exact mapping ID fixes
the fixture without changing product ordering or weakening binding. The full
Python regression completed with 3,764 passes (25 skipped, four deselected)
and one stale expected-migration assertion in the opportunity upgrade test.
Adding 0036 to that current inventory preserved its old-digest/case checks; the
complete affected-file rerun passed all 55 tests. Hosted CI runs the final head.
Independent actual local API/BFF browser journeys for city and commercial
cases include accepted-save response loss, reload and exact-receipt recovery;
private-list removal has the separate evidence above. This checkpoint is now
included in the accepted R6 release described below. Automatic geographic
integrity incidents and department briefs are separate follow-up work.

The first frozen candidate for this checkpoint built and scanned, but an extra
offline import check exposed a host-only removal-inventory helper placed under
`ops/runtime` while importing excluded Kubernetes operator dependencies. The
helper now belongs to `ops/kubernetes/snapshot_release`; its 56 paired-recovery
and inventory tests pass at the new import path. A later transport regression
also corrected the private client's geographic capability path allowlist,
exercising detail/history/decision transport for all 22 declared capabilities.
The rejected candidate's source inventory and failure log remain recorded.
This was a packaging/ownership failure, not a demonstrated live serving outage.

A replacement candidate, `sha-cce39fa1925dbe90b34f6637df71403c2465974d`, freezes
`242e74e` as its Git baseline with full content hash
`cce39fa1925dbe90b34f6637df71403c2465974d9ad8c4508fa1999adde4f4d3`. All three
linux/amd64 images built from that archive and passed complete OCI-chain checks.
API and worker passed offline import closure, all 36 application migrations and
isolated database integrity checks. The bounded LAN scan gate passed with 20
unfixed OS high findings in each Python image and none in web; this is not
production security approval.

PR #7 merged as `3207c1919f5cb47d850bd301fc24d8fe26887d48` after all seven
hosted checks passed on exact head `242e74e`. Hosted Python checks passed 3,589
tests (201 skipped, four deselected), and operations passed 598 (66 skipped,
one deselected). Those skips reflect the hosted environment and do not claim
coverage of the local retained-data checks.

R6 image transfers were hash-verified before UID-bound import acceptance on
Pegasus and Thinker. With traffic closed and all five writers stopped, the fresh
paired backup `pair.20261002T164856Z.initial` captured the current application and
catalog stores before promotion. Promotion, compare-and-swap image/configuration
patches, application migration 0036, all four serving deployment rollouts and
pretraffic verification passed. Traffic reopened at approximately 17:02 UTC;
posttraffic verification passed at 17:03 UTC. The permanent public-write fence
now forbids restoring that pre-cutover backup over newer state. Source PVC
CronJobs remain suspended pending their separately governed refresh admission.

The bounded 40-request LAN check at concurrency two passed with no HTTP errors
in 8.50 seconds. Scenario p95 values were readiness 70 ms, catalog 1,110 ms,
census 1,428 ms, nearby facilities 410 ms and population 283 ms. This is not a
production capacity claim. Actual read-only browser acceptance verified the
home/private-access notice, 12 Bogotá layers, the 112-UPZ projection total of
7,902,685 and city census totals of 43,408 blocks and 7,136,912 people. At a
measured 375 × 812 viewport the document width remained 375 pixels, navigation
opened and closed by keyboard with focus returning, and changing layers cleared
old totals and disabled export during calculation. No browser console errors
were observed. Customer identity remains unconfigured; no private live records
were created or changed by these checks.

Retained evidence is under `artifacts/releases/completion-20261002-r6-retry1/`
and `artifacts/completion-20261002/`: the pretraffic/posttraffic receipts,
`load-post-r6.json`, and `r6-browser/acceptance.json` with desktop/mobile captures.

The next local branch contains exact retained department briefs, immutable
extraction correction history with lost-response recovery, and migration 0037
for stable-hash-proven geographic corruption incidents. Their focused and
isolated browser checks remain separate from R6 live acceptance. The combined
next-wave contract export, regression checks and release have not yet completed.

## Additional local archive cleanup

Twenty compressed archives from five superseded releases were verified against
their original context/OCI receipts and byte-identical copies already on Pegasus
(15 files) and Thinker (five web archives). Only those redundant local copies
were removed, reclaiming 12,250,949,852 bytes (about 11.4 GiB). R4/R5 archives,
all source/scan/acceptance receipts and the remote archive copies remain. Each
affected snapshot has exact restore commands and hashes; the full stat/hash
proof and per-file deletion journal are in `workspace-archive/`. This is archive
deduplication, not private-state backup acceptance or removal of the final copy.

After R6 acceptance, the eight R4/R5 compressed archives were likewise verified
against their exact retained copies on Pegasus and Thinker. Removing only the
redundant local copies reclaimed a further 4,908,439,977 bytes (about 4.6 GiB).
At that cleanup checkpoint the live R6 local archives remained. Its two Python
archives were subsequently removed after fresh full-hash verification against
the retained Pegasus copies, reclaiming 1,899,600,665 bytes. The R6 source context,
web archive and all recovery identities remain locally; the snapshot's
`REMOTE_PYTHON_ARCHIVES.md` contains exact recovery commands. Per-snapshot restore instructions, original
source/OCI/scan/acceptance records, remote full-hash proof and the per-file removal
journal are retained. No private application state or cluster image was deleted.

The rejected, never-deployed R6 candidate's four exact local context/image
archives (2,454,482,037 bytes) and three unused local image tags were also removed
after hash, current cluster-reference and local-container checks. Build/scan
reports, source inventory, failure logs and the retained source commit remain;
its original archive bytes are deliberately no longer retained. The directory
is marked discarded and cannot be used as a release/recovery target. The R5
live release, older recovery material and replacement candidate are unaffected.

## Pegasus execution requirement

The owner clarified that the Mac is memory-constrained and CPDI builds and heavy
test runs must execute on Pegasus. Local image builds were a workflow mistake.
All 19 remaining CPDI image tags were removed from Docker Desktop after exact
image identity and unused-container checks. A subsequent inventory found zero
CPDI-tagged or CPDI-labeled images, containers, networks or volumes. Other
projects' Docker resources and the live K3s deployment were unchanged.

The documented CPDI-description cache filter reclaimed zero bytes. Docker's
shared cache inventory still fails on an existing missing snapshot, so complete
CPDI cache removal is not established; no global prune, reset or unrelated
resource deletion was performed. The exact image deletion journal is retained
under `artifacts/completion-20261002/workspace-archive/local-docker-removal-results.jsonl`.

Ten rebuildable Mac dependency directories were subsequently removed: `.venv`
and `apps/web/node_modules` from the integration checkout, all three agent
checkouts and the primary native-stack checkout. Each root was an owned,
non-symlink, ignored directory containing no tracked files; agents and executable
process checks confirmed they were unused. Exact device/inode checks were repeated
before removal. Source, lockfiles, retained data and acceptance artifacts remain.
The per-directory journal is `workspace-archive/mac-dependency-removal-results.jsonl`.
APFS sharing prevents treating the pre-removal size estimate as physical space
reclaimed. Dependencies are now provisioned for validation on Pegasus.

Pegasus has SSH access and K3s but initially lacked the Dockerfile build tooling.
User-owned tool setup is separate from the one-time administrator prerequisite
for distro `uidmap`, `rootlesskit` and `slirp4netns`. Do not substitute the live
containerd socket, weaken AppArmor or resume Mac builds when that prerequisite
is unavailable. No R7 candidate has been deployed at this checkpoint.

## Combined retention, upstream observations and tenant checks

The next source checkpoint combines [report-family artifact retention](REPORT_ARTIFACT_RETENTION.md),
[typed geographic upstream observations](GEO_UPSTREAM_OBSERVATIONS.md), and
[real-tenant isolation scenarios](TENANT_ISOLATION_ACCEPTANCE.md). Migration 0038
adds permanent report-removal membership and immutable receipts. Shared P03
publication locks prevent an old renderer from recreating removed artifacts;
the normal API, worker and restore paths honor those markers. This remains a
bounded artifact-removal feature, not general private-state erasure. No live
purge has run.

Both current OpenAPI snapshots were exported together on Pegasus and have SHA-256
`40778e236ee1f67847fc8325ff4a0cd60b9fdaae62c2a760cba2fdd2eaaa778c`.
The current private-route inventory contains 289 operations, with 157 explicitly
outside the new isolation scenarios. The frozen R1 files remain unchanged.
The report-retention client and panel were expanded into readable source without
changing their emitted runtime AST.

At source `ac50642`, Pegasus passed both TypeScript checks, the production web
build, 77 Node gateway/server checks and 698 Vitest checks (one optional skip).
The web job used one worker, peaked at 804.3 MiB and used no swap. The affected
geographic/runtime group passed all 83 tests after installing the official
extension for locked DuckDB 1.5.5 and the verified Docker/Compose clients.
That job peaked at 281.2 MiB and used no swap. Jobs shared the exclusive lock
and 3 GiB / two-core resource limits in the
[Pegasus runbook](../PEGASUS_DEVELOPMENT.md).
The four real migration-preservation tests and three P03 publication-fence tests
also passed there, including cross-process lock exclusion and the permanent
removal marker after lifecycle reopening.

The earlier complete operations run had 703 passes, four failures and 27 errors.
Those failures identified missing host prerequisites: spatial, the Compose
client and native PDF libraries. The spatial/Compose failures now pass in the
affected-file rerun; a complete green operations run is still outstanding.
The strengthened tenant suite passed eight tests, while two report-backed
fixtures failed with `REPORT_PDF_RENDER_FAILED`. An isolated import probe
confirmed missing `libpango-1.0-0`. The administrator package step, complete
report/backend reruns and report-retention browser acceptance remain pending;
those errors were not converted into skips or acceptance.

PR #8 merged as `8381338` after all seven hosted checks passed. The primary
checkout is clean at that merged revision and its old merged working branch was
removed. This newer source checkpoint has not been deployed. R6 remains the
accepted live release; the never-deployed R7 image tags remain removed from the
Mac. The Docker client on Pegasus is ready for configuration checks, but a
rootless daemon and image-build readiness are not yet established.

## Private relationship assertion validation

[Private relationship assertions](PRIVATE_RELATIONSHIP_ASSERTIONS.md) now have bounded
Pegasus evidence: R1 passed 95 Python checks, 113 focused client checks, 31 BFF checks,
both TypeScript checks, build and repository static gates, while retaining four fixture
failures. The corrected `f63c852` R2 passed all 18 affected P05/API checks plus Ruff,
format and paired schema pins; successful private reads and command/replay responses
now explicitly prohibit caching. Normal authority and immutable evidence rules were
not relaxed. Both runs were serialized under 3 GiB/two-core limits with no swap.
The actual-browser document/independent-review/recovery/375 px journey remains planned,
not executed. Native report, live customer/source and deployment acceptance remain open.

## Remaining scope

Every unclosed condition in the full acceptance matrix remains in scope. Engineering
work still includes source onboarding/promotion and more drift producers, unified
runs, deletion beyond documents, integrated recurring/worker/crash acceptance and
all remaining per-workflow journeys. Delivery and CRM/ERP connectors require their
reviewed provider contracts as well as working product code. New follow-up changes still need integrated checks, a versioned release and
live acceptance; completed second-wave checks above do not close those gaps.

External acceptance still includes customer identity/TLS configuration,
authorized delivery endpoints and email service, genuine customer input and
usefulness studies, rights/privacy decisions, human accessibility review,
off-host recovery and operational ownership. No hardware purchase, paid service,
legal approval or customer acceptance has been fabricated. The goal remains open.
