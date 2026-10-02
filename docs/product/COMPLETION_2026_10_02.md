# Completion and cleanup — October 2, 2026

Work in progress against the entire [product plan](FINAL_PRODUCT_PLAN.md) and
[162-row acceptance matrix](ACCEPTANCE_MATRIX_2026_09_30.md). This record does
not redefine completion around the fixes below or promote fixture tests into
customer acceptance. The September 30 integration was the starting point at
`9192ed9`; the live pilot initially ran `sha-6a7335c5…`.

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

The current product changes pass the full Python suite: 3,492 passed, 25 skipped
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

## Next implementation wave — local verification in progress

The first release was merged as PR#3 (`4d34e44`); the clean native-stack checkout
fast-forwarded to it. The temporary CI repair worktree was archived recoverably.
Seventeen merged local branch references were removed after ancestry verification;
names, hashes and restore instructions remain in the cleanup receipt. No remote,
archive, active or unique-history branch was removed.
The current working branch retains the next wave, without claiming it is deployed:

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
  session boundary. Isolated browser checks passed; the browser's observed560px
  viewport does not establish375px acceptance.
- Automatic SECOP required-schema drift quarantine has immutable incidents and
  guarded restore proof. An explicit Supersociedades metadata probe now retains immutable admission/terminal receipts and quarantines only verified directory schema drift. The secretless refresh worker is unchanged; automatic directory incident production and semantic drift remain open.
- Retained report comparison reads two exact original artifact snapshots. Explicit
  selected-field extracts have independent artifacts, immutable lineage and bound
  sharing; omission canaries, access revocation and recovery tests are included.
- Finite bulk owner assignment binds explicit case IDs/revisions/hashes, current
  target membership, preview and all-or-nothing update receipts.
- SDP2026 urban population locally joins112UPZ zones and7,902,685 residents, with
  exact spreadsheet edition, source/boundary links and cached-formula warning.
  Strict joins and all15legacy layer hashes pass. No household/within-circle
  allocation or municipality-wide total is inferred. Live deployment is pending.

Detailed scope/receipts: [relationship selection](COMPANY_RELATIONSHIP_SELECTION.md),
[search](DEDICATED_WORKSPACE_SEARCH.md), [source quarantine](AUTOMATIC_SOURCE_QUARANTINE.md),
[retained reports](RETAINED_REPORT_VIEWS.md), and
[SDP population](../geo/SDP_UPZ_POPULATION_2026.md).

## Remaining scope

Every unclosed condition in the full acceptance matrix remains in scope. Engineering
work still includes source onboarding/promotion and more drift producers, unified
runs, deletion beyond documents, integrated recurring/worker/crash acceptance and
all remaining per-workflow journeys. Delivery and CRM/ERP connectors require their
reviewed provider contracts as well as working product code. Current local features
still need the normal integrated checks, versioned release and live acceptance.

External acceptance still includes customer identity/TLS configuration,
authorized delivery endpoints and email service, genuine customer input and
usefulness studies, rights/privacy decisions, human accessibility review,
off-host recovery and operational ownership. No hardware purchase, paid service,
legal approval or customer acceptance has been fabricated. The goal remains open.
