# Workspace productivity checkpoint — September 30, 2026

This checkpoint adds typed global search, server-side recoverable drafts, the
complete case library with stable deep links, the S45 opportunity page, the S46
side-by-side supplier comparison and a task-oriented home. It extends `4381308`
on branch `claude/product-workspace`. It does not finish the 116 requirements or
46 screens, and it is not a deployment record. The
[acceptance matrix](ACCEPTANCE_MATRIX_2026_09_22.md) is unchanged; this document
states the evidence for the rows in scope.

## Implemented behavior

- **Typed search.** `GET /v1/search` (private gateway) and `GET /v1/search/public`
  (public gateway) return a fixed, ordered set of groups: companies (existing
  bounded directory discovery), territories (DIVIPOLA departments and
  municipalities from the reference service), supported questions (a closed
  registry of product workflows plus reviewed decision recipes, which are
  capabilities and never executed by search), the tenant's authorized cases
  (private only) and source metadata (catalog). Each group has a fixed limit of
  five, one call to its reader, a per-group deadline (2–4 s) and runs in a
  dedicated bounded thread pool. A failed, late, unconfigured or unauthorized
  group is reported as `unavailable`, `not_configured` or `not_authorized` with a
  safe code and can never carry items. The public route never consults the case
  library, even when the gateway's service identity could read cases.
- **Command palette.** `⌘K`/`Ctrl+K` opens a cmdk palette with filtering
  disabled: one debounced, abortable request per settled query, late responses
  for an edited query are discarded, groups render their honest state, and
  arrow keys/Enter open typed deep links (`/screening?candidate=`,
  `/markets?department=&municipality=`, `/cases/$caseId[/opportunity|/shortlist]`,
  `/sources?asset=`, workflow routes). Visitors without a private session get
  public groups and a sign-in hint.
- **Recoverable drafts.** P05 migration `p05_0025` stores one current draft per
  tenant, actor and exact target (`new_case` workflow bound to the explicit
  source selection hash, `new_case` case note, or `case_revision` of an existing
  workflow). Drafts are bounded (48 KiB canonical payload, integers only,
  50 per actor), expire after 7 days, use optimistic versions, and are
  physically deleted on explicit discard. Only hash-only operation receipts are
  immutable; each save/discard has an idempotency receipt bound to the request
  digest and an audit event without private text. Drafts are invisible to
  other members, other tenants, restricted or quarantined cases and inactive
  tenants. Expired text is deleted opportunistically per tenant write, at
  trusted startup (≤10×100) and hourly by the stopped-by-default
  `draft_expiry_sensor` → `draft_expiry_job` through the signed
  `/internal/v1/drafts:purge` callback, which reports remaining work.
- **Draft UI.** The case editor autosaves after 1.5 s of inactivity with the
  expected version, keeps uncertain commands only as an in-memory key/digest
  marker, reconciles through `/v1/draft-operations/{key}` and reads back the
  retained hash before clearing. Private text never enters browser storage (the
  local run checked `sessionStorage`/`localStorage`). On open, refresh, a new
  session or another device, an existing draft blocks editing until the actor
  restores or discards it. A draft prepared on an older case revision is shown
  as a conflict with the differing sections and is only copied into the editor
  by an explicit action, which rebases the draft on the current revision at the
  next autosave; it is never merged. A TanStack Router blocker (the same
  mechanism as the feedback dialog) asks before leaving unsaved edits, and the
  unload warning fires only when the latest edits are not yet in a server
  draft. The analyst case-note form uses the same mechanism. `/drafts/$draftId`
  resumes a new-case draft after the originating page's selection was lost.
- **Case library.** `GET /v1/case-library` filters and orders the complete
  authorized library (workflow and plain cases) in SQL before pagination:
  subject text (title or retained subject labels), kind, owner, open-task
  assignee, decision recorder, check-review state, business disposition,
  required-evidence freshness and updated date range. Workflow rows come from
  the verified review-queue projection at a watermark; each returned item is
  re-verified against its retained revision hash. The cursor binds tenant,
  actor, filters, snapshot time and watermark and expires after 60 minutes. An
  incomplete projection index is reported as unavailable rather than partial.
  Filters are not written to the URL so private text is not shared in links.
- **Deep links.** `/cases/$caseId`, `/cases/$caseId/opportunity` (S45),
  `/cases/$caseId/shortlist` (S46) and `/drafts/$draftId`. Old
  `/cases?case=` bookmarks redirect with `replace`; the guard re-validates the
  raw parameter because TanStack passes unknown raw search keys to
  `beforeLoad`. The OIDC `?login=failed` outcome is preserved.
- **S45 opportunity page.** Owner and next action, stage track with explicit
  exits, private specification and the selected published records as
  unverified requirements, fit evidence and exclusions, missing evidence,
  tasks with overdue state, qualification rationale and the separate case
  decision; edits go through the versioned case editor with drafts.
- **S46 comparison.** Up to ten explicitly selected candidates as columns with
  rows for source identity, legal status evidence, operating site, offered
  product evidence, certificate scope/expiry, delivery evidence, customer
  quotation, currency/tax/quantity/unit, delivery basis/Incoterm, validity,
  comparability, unknowns and the actor/revision that last changed each
  evaluation (derived from at most ten verified retained revisions). Missing
  values read "Sin dato"/"Sin cotización", never zero. Ranking uses only the
  server readiness result, which refuses incompatible, missing or expired
  bases. Row headers are sticky with deliberate horizontal scrolling at narrow
  widths, and a per-supplier list is the equivalent linear reading order.
  The relationship-review handoff requires the `selected` state and carries only
  the selected candidate's source identity, the list scope and that
  candidate's own quotation; the new case starts with a pending decision.
- **Home.** Returning users first see their attention queue, assigned tasks,
  pending decisions (reviewers only), recoverable drafts, unacknowledged
  evidence changes and recent cases, each with its own loading, failure and
  empty state. A workspace with no cases and no drafts shows supported first
  actions only. The backend-architecture panel and `RecentWork` were removed.

## Requirement and screen status

| ID | Status | Evidence | Remaining and why |
| --- | --- | --- | --- |
| R003 | Partial | `apps/web/src/components/HomeWork.tsx`, `screens/HomeScreen.tsx`; local run with a real retained Supersoc directory case showed attention/recent sections at 375 px. | Authenticated customer (OIDC) returning-user and first-run browser acceptance; runs are not yet a unified queue (no durable investigation runs exist). Changes list reads the first 50 changes by identifier and sorts them, disclosed in the UI. |
| R004 | Partial | `apps/api/src/cpdi_api/workspace_search.py`, `workspace_routes.py`; `apps/api/tests/test_workspace_routes.py::test_typed_groups_are_bounded_permissioned_and_honest_about_failure`, `::test_reviewed_recipes_are_capabilities_not_answers`; `apps/web/tests/workspace-search.test.ts`, `workspace-proxy.test.mjs`; local run against the real DIVIPOLA reference and retained directory. | Source group verified only with isolated catalog readers and the honest unavailable state (no promoted catalog locally); customer-session browser acceptance. |
| R005 | Partial | `migrations/app/p05_0025__workspace_drafts.sql`, `packages/cpdi-app-state/src/cpdi_app_state/workspace.py`; `packages/cpdi-app-state/tests/test_workspace_drafts.py` (versions, replay, restart, discard, hash-only receipts, actor/tenant/lifecycle scope, expiry, purge, limits); API draft tests; `apps/web/tests/drafts.test.ts`, `draft-navigation.test.ts` (leave-guard wiring); Dagster `test_draft_expiry_orchestration.py`; local browser run: autosave, leave dialog, refresh + re-login restore prompt, newer-revision conflict, explicit discard, no private text in browser storage. | Real customer session-expiry/renewal and network-reconnect browser acceptance; selected-subject preservation outside case editors (e.g. discovery screens) remains page state. |
| R055 | Partial | `CaseLibraryRepository`, `GET /v1/case-library`; `test_library_filters_complete_set_and_subject_text`, `test_library_paging_is_snapshot_stable_and_scope_bound`, `test_library_reports_incomplete_index_instead_of_partial_results`; `apps/web/tests/case-links.test.ts` (legacy redirect in a real in-memory router). | Plain cases (no workflow) changed during paging leave the snapshot; bulk assignment from the library is not implemented (assignment stays in the case editor). Large-library performance not measured. |
| S03 | Partial | As R003. | Same as R003. |
| S04 | Partial | As R004; palette `apps/web/src/components/WorkspaceCommand.tsx` verified with keyboard navigation at 1440 px and 375 px. | A dedicated `/search` page is not added; the palette is the only surface. |
| S27 | Partial | `apps/web/src/components/CaseLibrary.tsx`, `screens/CasesScreen.tsx`; local run listed the retained case and the actor's draft. | As R055; customer-role browser acceptance. |
| S45 | Partial | `apps/web/src/screens/OpportunityScreen.tsx`. | Not exercised in a local browser run: buyer discovery (live SECOP) was not configured in the isolated harness, so no genuine opportunity case existed. |
| S46 | Partial | `apps/web/src/shortlist-comparison.ts`, `screens/ShortlistScreen.tsx`; `apps/web/tests/shortlist-comparison.test.ts` (no zero price, basis equality, server-only ranking, attribution, handoff without other candidates' quotations); local run with three real retained directory candidates, 375 px sticky headers without page overflow, and an actual handoff that created a relationship case containing only the selected candidate. | No genuine customer quotations were entered, so compatible/incompatible rendering is proven only by unit fixtures; customer-role acceptance. |

## Persistence, routes and permissions

- Migration: `p05_0025__workspace_drafts.sql` (`workspace_draft`, immutable
  `workspace_draft_operation`). No role migration is needed: drafts use
  `case:read`/`case:write`, the library `case:read`, search `search:read` with
  per-group `entity:read`, `geography:read`, `case:read` and `catalog:read`.
  The code-owned internal service role gains `internal:draft_purge`, applied by
  the existing trusted-startup upgrade.
- Public API routes: `workspace.search`, `workspace.search_public`,
  `workspace.case_library`, `drafts.list`, `drafts.get`, `drafts.save`,
  `drafts.discard`, `drafts.operation`. Internal: `callbacks.drafts.purge`.
  Registries, the private/public gateway allowlists and both current OpenAPI
  snapshots were updated; frozen R1 is unchanged.
- Dagster: `draft_expiry_job` and `draft_expiry_sensor` (hourly, stopped by
  default) in the product orchestration registry.

## Verification record

Fixtures are isolated to tests. The local acceptance used a scratch P05
database, the committed DIVIPOLA reference, a copy of the retained Supersoc
directory snapshot and deliberately disabled catalog/decision readers; the
case, selection and handoff it created were labelled as local test work and
the scratch state was deleted afterwards. No customer quotations, companies,
alerts or activity were invented.

- `uv run pytest packages/cpdi-contracts packages/cpdi-app-state apps/api tests/e2e -q`:
  2,013 passed, 5 skipped, 3 failed. The three failures are
  `tests/e2e/test_source_foundation_semantic_contracts.py` tests that fail
  identically on `4381308` in this worktree because the retained
  `source-foundation` data is a symlink outside the worktree (`relative_to`).
- `uv run pytest apps/dagster -q`: 119 passed.
- Focused: `packages/cpdi-app-state/tests/test_workspace_drafts.py` (7),
  `apps/api/tests/test_workspace_routes.py` (7 including parametrized startup
  bounds), `apps/dagster/tests/test_draft_expiry_orchestration.py` (3).
- `npm run typecheck`; `npm test`: 50 Node gateway/server tests and 229 Vitest
  tests passed (1 skipped), including `drafts`, `draft-navigation`,
  `workspace-search`, `case-links`, `shortlist-comparison` and
  `workspace-proxy`.
- Ruff format/lint, package boundaries and `git diff --check` passed; both
  current OpenAPI snapshots were regenerated byte-identically.
- `apps/web-contract/tests/test_openapi_compatibility.py` needed a pure
  formatter change to satisfy the `ruff format --check` gate (pre-existing
  drift at `4381308`).
- Local browser run (1440 px and 375 px): public and private palette groups
  with keyboard selection and deep links, legacy bookmark redirect, library,
  autosave, leave dialog, refresh + re-login restore, newer-revision conflict,
  explicit discard, S46 sticky comparison without page overflow, relationship
  handoff and returning-user home.

## Remaining limits

Customer OIDC sessions, authenticated customer-role browser journeys, a
genuine opportunity (S45) and genuine quotations (S46) remain outstanding.
Search does not rank across groups and does not search document text; the
library does not provide bulk reassignment. Drafts are per actor by design and
are not shared with reviewers.
