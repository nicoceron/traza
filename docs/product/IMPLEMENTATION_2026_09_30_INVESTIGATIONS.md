# Durable bounded investigations — September 30, 2026

This checkpoint replaces the tab-local investigation dossier with a durable,
bounded investigation flow: **question and explicit scope → server-compiled plan
→ immutable approval → leased per-step run → verified answer → case evidence**.
It builds on `4381308`. It does not finish the plan; the
[acceptance matrix](ACCEPTANCE_MATRIX_2026_09_22.md) is unchanged and the gaps
below remain open.

## Behavior

- **Closed planning (S25, R041, C125).** `cpdi_contracts.investigations` holds a
  code-owned registry of six capabilities (`investigation-capabilities/1`):
  retained company-directory lookup, OFAC SDN/UN name screening, one literal
  SECOP stage lookup per stage, reviewed decision recipes per department, the
  reviewed DANE digital-access/AI brief and a deterministic two-department
  comparison over retained observations. Versioned topic rules
  (`investigation-planner/1`) run over accent-folded question text and may only
  *propose* registry capabilities; parameters come exclusively from explicit,
  validated scope fields (literal subject name/NIT, DIVIPOLA department and
  comparator from the served decision catalog, year, literal SECOP phrase and
  explicitly chosen stages). The question never becomes SQL, a URL, a source, a
  join or a step. The user may add registry capabilities or exclude planned steps.
- **Unsupported parts stay visible.** Unit prices, forecasts, ownership,
  judicial/PEP/adverse media, financials, market totals and natural-person
  searches are retained as *sin capacidad aprobada* with a reason, alongside
  missing scope, capabilities not configured on this server, user exclusions and
  budget cuts. An unrecognized question yields no executable plan.
- **Visible limits before approval (R042 overlap).** Every step shows sources,
  maximum retained observations, bytes, seconds, source calls and internal cost
  units; the plan shows whole-run totals (≤ 8 steps, ≤ 400 observations, 3
  attempts per step, `no_paid_provider_authorized`). Cost units are internal
  comparison units, not a price; no billing was built.
- **Immutable approval.** `POST /v1/investigations` recomputes the preview on the
  server with current availability and requires the reviewed `preview_sha256`;
  the approved `PlanVersion` is hash-sealed and chained (`previous_sha256`) and a
  revised plan creates version *n+1* only when no run is active.
- **Durable runs (S26, R043).** Starting a run materializes one row per step in
  P05. An executor claims exactly one step under a 300-second lease (attempt
  counter, operation key, executor identity), sends heartbeats while the bounded
  reader runs outside SQLite, and completes it idempotently: a replay with the
  same operation and outcome returns the stored state; a stale or expired lease is
  rejected. Steps run sequentially; a derived step whose inputs failed is
  `skipped`. After a worker/API death the expired lease is reclaimed with the next
  attempt (at most three) without re-running completed steps. Cancel stops queued
  steps (an in-flight read may finish and is retained); resume re-queues only
  failed/cancelled/skipped steps as a new generation. User commands use a
  `control_version`, so executor progress never invalidates a cancel.
- **Execution paths.** P21: the stopped-by-default `investigation_step_sensor`
  polls signed `/internal/v1/investigations:due` and launches one
  `investigation_step_job` run per opaque ticket (≤ 3 launches, never
  concurrently); the op calls signed `/internal/v1/investigations:execute`, where
  P05 binds the ticket to the run creator's *current* authority (revoked creator →
  remaining steps cancelled with `RUN_AUTHORIZER_REVOKED`). Foreground:
  `POST /v1/investigation-runs/{id}/execute` executes at most one step in the
  user's API session under the same P05 lease, so both paths cannot duplicate a
  step. Progress is read from persisted step rows and an immutable event log.
- **Retained observations.** Each observation is immutable (no-update/no-delete
  triggers), sealed with a canonical SHA-256, carries an exact locator (source,
  revision, record/row/cell/listing identifier, read time, content and query
  hashes, allowlisted official HTTPS link only) and typed facts. Numbers are
  canonical decimal text so browsers re-verify the same hash.
- **Claims with locators (R046).** The summary is built from templates and then
  passed through `verify_claims`, which is independent of the templates: every
  quoted entity/label, ISO date, number and declared relation must appear in the
  cited observations or the claim is removed and its subquestion is shown as
  *sin respuesta*. The browser repeats the same verification before rendering.
  The conclusion is always `human_review_required`.
- **Evidence attachment (R049 reuse).** Selected observations (≤ 20) become new
  `WorkEvidence(kind="investigation")` entries in a new case revision through the
  existing workflow append (tenant visibility, lifecycle gate, `case:write`,
  audit, webhook/review-queue projection). The payload is an immutable reference
  (plan version/hash, run, step, observation id/hash) plus the sealed observation
  copy. A decided case is reopened (`INVESTIGATION_EVIDENCE_ATTACHED`); prior
  revisions keep their hashes. The browser reads the case revision back and
  checks each evidence hash.
- **Synchronized evidence views (R044).** Table, timeline (source-published
  dates only), MapLibre map (only exact DIVIPOLA department codes; department
  list as keyboard equivalent) and Cytoscape graph (only relation types in the
  reviewed registry: SECOP buyer → published record; edge table as equivalent)
  share one selected observation and one filter. Filtering the selection out
  clears it in every view. Screening name agreements are never graph edges.
- **UI.** `/investigations` defaults to *Investigación durable*: organization
  list, planner, plan review, run strip with live polling and reconnect/backoff,
  interrupted-lease notice, cancel/resume, verified answer, evidence views,
  inspector and attachment. `?q=` bookmarks prefill the question; `investigation`
  and `run` deep links carry only opaque identifiers; existing tabs remain and the
  browser-memory tools are labelled temporary. Only operation markers
  (key, digest, action) are kept in sessionStorage.

## Persistence, routes and permissions

- Migration `p05_0024__durable_investigations.sql` (additive): `investigation`,
  `investigation_plan_revision`, `investigation_run`, `investigation_step`,
  `investigation_observation`, `investigation_event`, `investigation_attachment`,
  `investigation_operation`; immutability triggers; grants
  `investigation:read` (analyst, workspace_admin, reviewer, viewer) and
  `investigation:run` (analyst, workspace_admin). `internal_service` gains
  `internal:investigation_executor` through trusted-startup role refresh.
  Service accounts are not granted investigation scopes.
- Public private routes (registered in `product-route-registry.json`, OpenAPI
  current snapshot, private BFF exact method/query allowlist with purpose
  `private_investigation`): `GET /v1/investigation-capabilities`,
  `POST /v1/investigations/preview`, `GET|POST /v1/investigations`,
  `GET /v1/investigations/{id}`, `POST /v1/investigations/{id}/plans`,
  `POST /v1/investigations/{id}/runs`, `GET /v1/investigation-runs/{id}`,
  `GET …/observations|summary|attachments`, `POST …/cancel|resume|execute|attachments`,
  `GET /v1/investigation-operations/{key}`. Internal (signed, absent from
  OpenAPI): `POST /internal/v1/investigations:due|execute`.
- `WorkEvidence.kind` gains the additive value `investigation`. Frozen R1 is
  unchanged.

## Requirement and screen status

| ID | Status | Evidence | Remaining and why |
| --- | --- | --- | --- |
| R041 | Verified (bounded) | `plan_investigation`; `test_question_text_never_becomes_a_parameter_source_or_step`, `test_supported_and_unsupported_subquestions_are_retained_with_reasons`, `test_unconfigured_capability_and_exclusion_stay_explicit`, `test_literal_scope_rejects_urls_wildcards_and_invalid_comparators`; live preview receipts below | Topic rules are keyword rules over Spanish text: they can miss phrasings (they fail closed to "sin tema"). Broader intent coverage needs reviewed rule additions, not a model. |
| R042 | Partial | Per-step and whole-run limits in `PlanReview`; P05 rejects over-budget outcomes (`STEP_BUDGET_EXCEEDED`, `RUN_OBSERVATION_BUDGET_EXCEEDED`); `test_budget_excess_fails_closed_and_cancel_resume_keep_completed_steps` | Cost units are internal, not measured provider/model costs; no pause-on-budget workflow or billing (out of scope by brief). |
| R043 | Verified (local) / External gate (cluster) | `test_leased_steps_restart_without_redoing_completed_work`, `test_signed_scheduler_executes_as_run_creator_and_stays_private`, `test_sensor_launches_each_ticket_at_most_three_times_and_never_concurrently`; local kill/restart receipt below | Dagster daemon/sensor enablement and cluster deployment are operator steps; the sensor ships stopped. |
| R044 | Partial | `InvestigationEvidence` shared selection; `keeps one selection identity and clears it when filtered out of every view` (Vitest); browser check below | Only one reviewed edge type exists; P15 entity-relationship edges are not wired (entity gold readiness gate). Human keyboard/screen-reader acceptance not performed. |
| R045 | Partial | Question text is never a tool input; locator links are host-allowlisted; source text is rendered as text | No adversarial document/metadata injection suite for investigations; no LLM is used. |
| R046 | Verified (bounded) | `verify_claims` + browser `verifyClaims`; `test_claims_keep_only_exact_numbers_entities_dates_and_relations`, `removes unsupported numbers, entities, dates and relations exactly like the server`, `re-verifies Python-sealed plans, observations and summaries byte for byte`; live summaries had 0 removed claims | Claims are templated; verification proves exact support, not semantic truth of the source. |
| R049 | Verified (bounded) | `test_attach_is_tenant_scoped_immutable_and_replayable`, API journey attach + readback, live browser attach below | Report templates show investigation evidence through the generic retained-observation section only. |
| R005 | Partial | Opaque `investigation`/`run` deep links restore the selected work after reconnect; progress survives reload | Credentials stay in memory by design; the evidence selection itself is not placed in the URL. |
| C125 | Verified (bounded) | Planner loads only applicable capabilities; unavailable readers are explicit (`test_unconfigured_readers_are_explicit_and_cross_tenant_reads_denied`) | Only six capabilities exist; other packs need their own reviewed adapters. |
| C130 | Partial | Per-run source-call/cost-unit/row/byte counters; bounded attempts; no paid provider | Measured costs and budgets per workspace are not implemented. |
| S25 | Verified (local) | Planner and plan review at 1024 px and 375 px (no horizontal overflow) | Customer-authenticated browser acceptance outstanding. |
| S26 | Verified (local) | Run strip, verified answer, table/timeline/map/graph, cancel/resume, attach, deep link after reload | Same as above; Dagster-driven progress shown via signed local calls, not a running daemon. |

## Verification record

Tests below are isolated fixtures; no fixture enters product persistence.

- P01: `packages/cpdi-contracts/tests/test_investigation_contract.py` (7 tests).
- P05: `packages/cpdi-app-state/tests/test_investigations.py` (7 tests, including
  `test_scheduler_recovers_expired_leases_and_fails_exhausted_steps_visibly`),
  plus extensions of the migration lists in `test_app_state.py`,
  `test_opportunities.py`, `tests/e2e/test_release_integration.py` and of the
  exact permission-upgrade expectations in `test_lifecycle.py`.
- P20: `apps/api/tests/test_investigation_routes.py` (4 journeys through the real
  routes, BFF-equivalent auth, signed internal listener).
- P21: `apps/dagster/tests/test_investigation_orchestration.py` (3 tests).
- Web: `apps/web/tests/investigations.test.ts` (5, including a fixture sealed by
  the Python contracts) and a BFF policy test in `private-proxy-function.test.mjs`.
- Gates on the final commit: `ruff check`, boundaries and `git diff --check`
  pass; the full P01/P05/API/e2e run passed 2,017 tests with 5 skipped and the 3
  pre-existing failures listed below; `apps/dagster` 119 passed; web typecheck,
  49 Node tests and 216 Vitest tests passed (1 skipped); the regenerated current
  OpenAPI snapshot is byte-identical in producer and consumer.

Local acceptance used a throwaway P05 database, a copy of the retained company
directory generation (6cat, 2026-09-08) and the **real** bounded readers against
live official sources (datos.gov.co SECOP/EVA/RNT recipes and buyer discovery,
OFAC SDN/ALT, UN consolidated list, retained DANE annex cells):

- Plan "contracts of software in Antioquia vs Atlántico + sanctions" (6 steps):
  1 directory candidate (ECOPETROL S.A.), OFAC and UN without name candidates,
  50 SECOP contracts (truncated, partial), 12/14 procurement-method groups,
  11 comparison rows; 92 observations, 10 source calls, 17 verified claims,
  0 removed. Sectors steps excluded by the reviewer appeared as *sin respuesta*.
- The same flow executed only through signed `due/execute` calls (P21 path):
  every step recorded `executor=p21_dagster`, attempts = 1; a duplicated ticket
  returned the same receipt without a second execution.
- Crash: the API process was killed with `SIGKILL` while the second step's RNT
  read was in flight. After restart the completed first step kept its 13
  observations and attempt 1; the interrupted step stayed `running` until its
  lease expired (`lease_expired=true`), the event log recorded
  `step_lease_expired → queued`, and the next execution claimed it as attempt 2
  and completed it. The first step was not re-executed.
- Browser (built web app + BFF against the local TLS API): plan preview,
  approval, run start, foreground execution with live progress, verified answer,
  map/table selection sync and clearing by filter, reviewed-edge graph, and
  attachment of two observations to a case with readback (case revision 2),
  approval of a revised plan as version 2 without altering version 1. At
  375 px the page had no horizontal overflow after moving the approver out of a
  badge. A real RNT read returned no 2024 groups for Antioquia/Atlántico; it is
  shown as `NO_GROUPS_IN_PERIOD` (partial), and the comparison as
  `NO_COMPARABLE_GROUPS`, never as zero.

## Known limits and gates

- The Dagster sensor/job are defined, loadable and tested but stopped by
  default; enabling them requires the operator steps in
  [scheduled work](SCHEDULED_WORK.md) plus the new internal routes.
- The survey brief replays retained official evidence; its locator time is the
  read time of that retained artifact, stated as such.
- A `partial` step is not re-run by resume (its evidence is retained); a fresh
  read requires a new run.
- P15 entity-relationship edges, document/agent injection acceptance, customer
  OIDC deployment, measured cost accounting and cluster deployment remain open.
- Pre-existing, unchanged failures at `4381308` in this worktree: three tests in
  `tests/e2e/test_source_foundation_semantic_contracts.py` fail because the
  retained source-foundation data is a symlink outside the worktree
  (`Path.relative_to`), and `ruff format --check` reports
  `apps/web-contract/tests/test_openapi_compatibility.py` (unmodified here).
