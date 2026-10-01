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

<!-- filled after the LAN rollout -->

## Workspaces after integration

<!-- filled after reconciliation -->
