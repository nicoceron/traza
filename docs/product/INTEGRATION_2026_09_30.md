# September 30 integration and release

This record covers bringing every September 30 workspace into one branch, the
problems found only once they ran together, the cross-cutting verification, and
the LAN deployment. Requirement status lives in the
[September 30 acceptance matrix](ACCEPTANCE_MATRIX_2026_09_30.md); each slice
keeps its own implementation record.

## What was integrated

Branch `claude/integration-2026-09-30`, merged into `main` without rewriting any
slice's history:

| Slice | Branch | Record |
| --- | --- | --- |
| Geo Analytics over retained city layers | `claude/geo-mapping-service-00c2c8` | [Geo](IMPLEMENTATION_2026_09_30_GEO.md) |
| Private lists | `claude/product-private-lists` | [Private lists](IMPLEMENTATION_2026_09_30_PRIVATE_LISTS.md) |
| Durable investigations | `claude/product-investigations` | [Investigations](IMPLEMENTATION_2026_09_30_INVESTIGATIONS.md) |
| Workspace drafts, case library, deep links | `claude/product-workspace` | [Workspace](IMPLEMENTATION_2026_09_30_WORKSPACE.md) |
| Usage, support, source operations, meaning review | `claude/product-operations` | [Operations](IMPLEMENTATION_2026_09_30_OPERATIONS.md) |
| Documents, KYB requests, counterparty portal, ownership | `claude/product-documents-kyb` | [Documents and KYB](IMPLEMENTATION_2026_09_30_DOCUMENTS_KYB.md) |
| CI gating of retained-data tests | `claude/ci-retained-gating` | this record |
| Acceptance matrix | `claude/acceptance-matrix` | [matrix](ACCEPTANCE_MATRIX_2026_09_30.md) |

The earlier preview work left uncommitted in the `col-data-engine-native-stack`
checkout was committed as `4381308` (byte-identical to the working files) and is
part of this history. App-state migrations now run `p05_0001` through
`p05_0027`; the KYB slice's `0020–0022` were numbered before the others merged,
which the runner accepts because it applies any missing migration by id.

Conflicts were registries, route trees, navigation, permissions and migration
lists that both sides extended. They were resolved by union (routes and jobs by
id, permissions and repositories by name) or by character-level three-way merge
of single lines both sides edited; OpenAPI snapshots were regenerated from the
merged schema rather than merged as text. Each merge passed the full suite before
the next one started.

## Problems found while integrating

- A one- to seven-character `Idempotency-Key` caused a 500; keys now need
  8–128 characters and short ones are a 4xx (`5ea9225`).
- Two packages each had a `test_workspace.py`; pytest refused to collect both.
- The usage migration test asserted the viewer role gained exactly one
  privilege; with the investigations migration also in the chain it gains two.
  The test now asserts what its own migration grants.
- The KYB web image never copied `api/cpdi-counterparty.js`, which `server.mjs`
  loads at startup: the release web pod would have crashed. The packaging test
  now derives the gateway list from the server's own `require()` calls.
- Document scanning had no scanner in the cluster. `ops/kubernetes/clamd.yaml`
  runs the digest-pinned ClamAV 1.5.4 image unprivileged under the namespace's
  restricted profile, reachable only from the API pods; its first version bound
  IPv4 only, which the image's `localhost` probe could never reach (`f7d8e63`).
- Geo: retired and damaged layers vanished silently; the hazard refresh Job
  would have been killed at its 3 GiB limit; census exposure repeated a full
  overlay per request. Details and measurements are in the geo record.

## Navigation

The sidebar had grown to 23 entries. It is now four groups by task —
Decisiones; Trabajo; Contexto y evidencia; Administración — each an ARIA group
labelled by its heading, scrolling inside the fixed sidebar.

## Accessibility and responsive sweep

Automated axe-core WCAG 2.2 A/AA checks plus horizontal-overflow and page-error
checks ran in headless Chrome over all 24 routes at 1440, 1024, 768 and 375 px,
signed out and as a connected operator (192 combinations), against the
integrated build and a local API harness with throwaway state.

Found and fixed:

- Off-token greys at 3.2–4.0:1 on empty states, card footers, stat labels and
  notes, table headers, topic chips and geo chart captions; they now use the
  muted token (5.2:1 or better). Section labels in the sidebar moved from 3.8:1
  to 5.5:1, and the teal accent from 4.47:1 to 4.8:1 on the page background.
- At 375 px the recurring-work tab list and a portfolio form overflowed by
  247 px (a `fieldset` keeps `min-inline-size: min-content` unless told
  otherwise); the full nine-tab case list now wraps within 375 px.
- Scrolling operations tables had no keyboard access; they are labelled,
  focusable regions.

After the fixes the sweep reports no violations, overflow or page errors in any
combination ([retained results](evidence/accessibility-sweep-2026-09-30.json)). Automated checks cover a subset of WCAG; a human task review with
assistive technology remains open.

## Continuous integration

CI on `main` had failed since September 22, hiding further problems behind the
first failing job:

- The format job flagged one file (fixed by the integration's formatting pass).
- The web job runs contract-parity suites that execute the real Python
  producers but had no Python environment. Python setup is now one composite
  action shared by every job, with the pinned DuckDB spatial extension where geo
  builds run; the survey-brief suite reads retained aggregates and skips where
  they are absent, like its sibling.
- In a clean checkout 86 Python tests failed and 93 errored, all reading
  gitignored retained datasets. They now declare
  `@pytest.mark.retained_data(...)`; a root hook skips them, naming the missing
  path, only where the dataset is absent. All 176 marked tests run and pass
  where the data is installed.
- CI exports `UV_FROZEN`, under which current uv reduces `uv lock --check` to
  an existence check (a stale lock passed). `check_lock.py` now runs the real
  check.

## Security scan

Trivy on the trial release images found one critical and five high PyJWT
findings, one high httpx2 and two high urllib3 findings, all transitive and all
fixed upstream; the lock moved to PyJWT 2.15.1, httpx2/httpcore2 2.13.1 and
urllib3 2.8.0 (`4427c1b`). The web image had no high or critical findings.

The remaining high findings are Red Hat UBI 9 base packages with no published
fix (libpng CVE-2026-22020, already recorded on September 9; pcre2, util-linux
libraries, openssl-libs, expat, libX11 and libXrender). The runtime layer is
resolved with `dnf` at build time, so it carries the newest packages Red Hat
ships. The rollout gate refuses any critical finding, any high finding with a
published fix, and any unfixed high finding outside OS packages; these are
accepted only for the bounded LAN pilot and are not a production security
approval.

## Verification before release

On the final integration commit (`7a90a26` plus this record):

| Check | Result |
| --- | --- |
| Python, retained data installed | 3,423 passed, 25 skipped |
| Python, fresh clone as CI runs it (`UV_FROZEN=1`, no retained data) | 3,247 passed, 201 skipped (176 retained-data, 25 standing), 0 failed |
| Web, retained data installed | typecheck clean; 58 Node, 256 Vitest passed (1 skipped) |
| Web, fresh clone | 58 Node, 247 Vitest passed (10 retained-data skipped) |
| Format, lint, package boundaries, lock and lock report, reference registry | pass |
| Real ClamAV 1.5.4 with the cluster configuration | probe up; EICAR detected, clean PDF clean |
| Trial release images built from a content snapshot (`linux/amd64`) | offline imports, DuckDB spatial loaded offline, a geo revision built and served in `/tmp`, both API processes ready, migration 0003 → 0027 on a copy with backup/restore, web gateways present |
| Geo on real data | see the [geo record](IMPLEMENTATION_2026_09_30_GEO.md) |

## Deployment

Two coordinated content-snapshot releases on October 1 (UTC) to the home K3s
pilot, following the [snapshot release procedure](../CONTENT_SNAPSHOT_RELEASE.md);
operator receipts live under `artifacts/releases/integration-20260930{,-r2}/` in
the retained-data checkout (not in Git).

| Release | Base commit | Images (linux/amd64 config digests) |
| --- | --- | --- |
| `sha-0dfaf9e825d79e10156a7c7d20ecc08b5fbfa21b` | `2eec1af` | api `1fc0578417…`, dagster `c128b59de6…`, web `f37736ec0d…` |
| `sha-8c6ccc6981a3a7c386fa0755282c8d28115120ed` | `7d76f08` | api `69d9cf4f62…`, dagster `79a9800a7f…`, web `b6f4b8b1ca…` |
| `sha-6a7335c59b1cba01e30ff57e9090079f938c38f4` (current) | `da97147` | see `integration-20260930-r3/snapshot/oci-runtime-identity.json` |

Each release: snapshot packaged from a checkout with real retained data; all
1,393 archived files verified; images built from the frozen archive; Trivy gate
(no critical finding, no high finding with a published fix, unfixed high
findings only in Red Hat OS packages); OCI index → manifest → config chain
verified; archives transferred and SHA-256-compared on both nodes; imported by
the bounded import Jobs; existing evidence promoted to the new activation path;
an online `app.sqlite` backup with integrity check and content fingerprint
(the rollback path for forward-only migrations); then JSON patches, each with a
`resourceVersion` test, proven equal to a server-side dry run of the repo
manifests before being sent.

The first release added the `api-internal` process and Service port 8001, the
ClamAV Deployment/Service/NetworkPolicy and five configuration keys, and ran
migrations `p05_0004`–`p05_0027` on the live database. Its verification passed
25 checks: both API processes ready on the release, migrations matching the
image checksums, activation manifest hash, Dagster callbacks reaching the
internal port, `PONG` from ClamAV 1.5.4 via the API, the NetworkPolicy refusing
web → clamd, LAN app shell, API and BFF health, geo manifest and catalog, and
the counterparty portal failing closed without a session.

CI on Linux then showed every PDF extraction failing in the API image (the
address-space cap, `7d76f08`); the deployed image confirmed it
(`EXTRACTION_PROCESS_FAILED`). The second release is that fix alone: images
plus the release id and activation path. Its verification passed the same
checks, and a PDF extracted inside the live API pod (`completed`, 2 pages).
The release tooling was generalized for steady-state releases (prior identity as
an argument, every container checked, existing clamd objects compared rather
than recreated) instead of special-casing this one.

The third release (October 2) carries one fix found by the in-cluster build of
Catastro buildings: SQLite's plain `VACUUM` staged a full copy of the ~260 MB
tile file in the Job's 64 MiB ephemeral `/tmp` ("database or disk is full");
compaction now writes `VACUUM INTO` a sibling file on the layer's own volume.
Reproduced and verified in the release API image with a 1 MiB `/tmp`. Its
images were built with a temporary Docker client configuration without a
credential store, because the workstation's Docker credential helper hung on
every registry request (all base images are public).

### Product sensors

`document_processing_sensor`, `investigation_step_sensor`,
`draft_expiry_sensor` and `scheduled_watch_sensor` are running: their
preconditions (private document store, ClamAV, the internal callback listener)
are deployed, and a preview of each tick reaches the signed internal API and
reports no due work. `webhook_delivery_sensor` stays stopped until an authorized
HTTPS receiver exists, as its runbook requires; the R1 ingestion sensors stay
stopped by policy (operator-run ingestion).

### Geo layers on Pegasus

All fifteen layers are published from the live public services with
`ops/kubernetes/run-geo-refresh.sh` Jobs (1 Gi request, 4 Gi limit, DuckDB
1.5 GiB):

| Layer | Retained / source | Job time | Exposure derivation |
| --- | ---: | ---: | --- |
| Facilities 2025 | 9,811 / 9,811 | 18 s | — |
| Census 2018 · Bogotá | 43,408 / 43,408 | 77 s | per hazard below |
| Hazard · flood | 1,662 / 1,702 | 42 s | 2,820 blocks |
| Hazard · landslide | 7,502 / 7,625 | 3 min 21 s | 43,395 blocks |
| Hazard · torrential flows | 5,947 / 6,051 | 9 min 20 s | 43,395 blocks |
| Hazard · ponding | 6,100 / 6,228 | 43 min | 31,361 blocks |
| Land use 2026 | 43,714 / 43,714 | 73 s | — |
| Land value 2026 | 41,858 / 41,858 | 65 s | — |
| Stratification | 45,051 / 45,051 | 53 s | — |
| Road crashes · SIMUR (daily) | 462,033 / 462,033 | 6 min 28 s | — |
| Census 2018 · Medellín / Cali | 14,328 / 14,328 · 15,658 / 15,658 | 47 s · 32 s | — |
| Census 2018 · Barranquilla / Bucaramanga | 8,981 / 8,984 · 5,192 / 5,201 | 27 s · 23 s | — |
| Buildings · Catastro | 2,422,166 / 2,422,176 | 14 min 25 s | — |

Counts and assignments equal the Mac runs except SIMUR, which gained 39 crashes
overnight. Headless Chrome against `http://192.168.80.178/geo` loaded every
layer's tiles and selections (HTTP 200, no page errors): whole-city Bogotá
7,136,912 persons with four exposure charts in about 1 s, buildings 2,422,166,
crashes since 2022 73,723 with hexbins, and the four other cities' census.

### Pegasus outage (October 1)

Pegasus stopped responding at 22:15:48 local time during the first ponding build
and stayed down until it was power-cycled. Its journal ends abruptly with no
shutdown, panic, out-of-memory or thermal message, and the machine reports only
an AC adapter: the laptop has no battery, so a mains interruption stops it
instantly. The rebuilt ponding Job later completed in-cluster without incident.
Two hygiene findings from the same journal: k3s logged the node IP changing
between the Ethernet and Wi-Fi addresses 783 times in that boot (the node IP is
not pinned), and the current boot shows ACPI embedded-controller query workers
stuck in uninterruptible wait, which inflates the load average without CPU use.
A UPS (or a battery) and pinning the k3s node IP to Ethernet are the operator
follow-ups; Pegasus remains the single host for the API, Dagster and all
retained data, and the third node has been NotReady since September 10.

## Workspaces after integration

- `main` = `claude/integration-2026-09-30`; CI on `main` passes every job.
- The seven merged agent worktrees (private lists, investigations, workspace,
  operations, documents/KYB, CI gating, acceptance) were removed after checking
  each was clean and merged; their branches remain.
- `col-data-engine-native-stack` (the retained-data checkout) moved from
  `codex/product-kyb-documents` with uncommitted geo preview work to `main`;
  that work was byte-identical to `4381308`, already in `main`.
- The primary checkout stays on `retired/data-audit-local`, a deliberately
  retired line, with its untracked audit outputs untouched.
