# Operations checkpoint: usage, support, source operations and meaning review — September 30, 2026

Later local implementation, October2: exact-revision case/evidence/report
[source-impact annotations](WORKFLOW_CONTRACT.md#current-source-impact-on-retained-revisions)
and [automatic SECOP schema quarantine](AUTOMATIC_SOURCE_QUARANTINE.md) now cover
those bounded integration gaps. The checkpoint below remains the September30
scope. Other-source automatic drift, general meaning-change detection and live
acceptance of the new detector remain separate work; no deployment is implied.

This branch (`claude/product-operations`, based on `4381308`) adds metered usage
with budgets and credential quotas, a customer-safe support and status screen,
the steward-only source operations studio, and versioned meaning review. It
does not finish the 116 requirements or 46 screens, and it is not a production
release certificate. The
[September 22 acceptance matrix](ACCEPTANCE_MATRIX_2026_09_22.md) still records
the other gates. Isolated tests prove only what they test.

## What was built

### Usage and budgets (`/usage`, "Uso y presupuesto")

- **Immutable attempt ledger (P05 `usage_attempt`).** Every repeated-work run
  attempt writes one receipt: batch items and manual or scheduled watch runs.
  Each receipt records the outcome, the logical unit, the attempt number, known
  source calls, the sources, who started it (member, service account or
  scheduler) and the trace ID.
- **Exactly-once billing.** A partial unique index (`units=1` per tenant and
  logical key) enforces that a logical unit is billed at most once, whatever
  code path writes the receipt.
- **Retries, reuse and incomplete work.**
  - A transport retry that later succeeds is still one unit. Resuming a
    partial or failed item is the same logical unit.
  - Shared reuse, partial, failed, interrupted, cancelled and refused attempts
    all count zero units.
  - Failed, abandoned and cancelled attempts keep their source calls *unknown*
    (null), never zero.
- **Cancelled and expired leases.**
  - Cancelling a batch closes the attempts that were in flight as
    `cancelled`.
  - If a lease expires without a report, the attempt is recorded as
    `interrupted` the next time the unit is claimed. It is never dropped.
  - Updating a watch while it runs closes that attempt too.
- **Budgets checked before a run starts.**
  - Budgets can apply to the whole workspace or to one service account (the
    per-credential quota). Each budget is either `billable_units` or
    `run_attempts` per Bogotá calendar month.
  - They are checked atomically in the same P05 transaction that claims a
    batch item or watch, counting live reservations of other in-flight
    attempts.
  - A refusal is stored as a `refused` attempt with its reason: budget, limit,
    consumed and reserved. The item stays pending, with no source call.
  - The API answers `422 USAGE_BUDGET_EXHAUSTED` with those details and
    `attempts_in_this_run`.
  - A limit of `0` stops every new run; a `null` limit retires the budget.
  - Budget revisions are immutable, hash-chained and idempotent, with
    receipts, audit events and optimistic `expected_revision`.
- **Period rollups** by workflow, source and initiator/credential, with
  retries, the outcome breakdown and known vs. unknown calls. The per-source
  rollup leaves call totals null, because calls are recorded per attempt and
  are not attributed to a single source.
- **Admission preview.** `GET /v1/usage/admission?units=N` tells the caller's
  own credential whether N units would be admitted now.
- **No prices.** `pricing.configured` is always `false` and consumption is
  reported in units. No price or currency amount is invented.
- **Screen.**
  - Period selector (last 12 Bogotá months).
  - Totals, breakdown tables and the immutable attempt ledger (with trace IDs
    and filters).
  - Budget table and history.
  - An administrator-only form to set or retire limits, with pending-marker
    reconciliation and exact readback.
  - The admission preview.

### Support and service health (`/support`, "Soporte y estado")

- **Customer-safe status (`GET /v1/support/status`).**
  - Derived from `services.health.details()`. Known contributors are mapped
    to Spanish component names. Unknown contributors are only counted; their
    names are never disclosed.
  - The six serving capabilities report "not configured" or their operator
    decision state with the operator-written customer message.
  - No hostnames, paths, versions, internal safe codes or stack traces are
    returned. The contract is `extra="forbid"`.
- **Failed operations with trace IDs.** Two retained sources are merged in
  stable (time, source, id) order with cursor paging:
  1. `support_request_failure` receipts. An ASGI middleware writes one for
     each 429/5xx answer to an authenticated tenant member. It keeps only the
     method, route template, status and safe code. There is one receipt per
     trace, capped at 200 per tenant per rolling day. A receipt failure never
     changes the response.
  2. Unsuccessful usage attempts.

  Members see their own; operators (`support:triage`) see the whole tenant.
- **Support requests (P05 `support_request_revision`).**
  - Immutable, append-only threads. Each request must name a trace ID and/or
    a case, and may name an evidence-bound feedback ID from the same case.
  - The trace is checked server-side against the tenant's usage attempts,
    failure receipts and audit events (a new `audit_trace_idx` expression
    index). It is shown as "coincide con un registro" or "registrada como la
    informaste". A reported trace is never rejected, because failed requests
    that rolled back leave no record.
  - The case binding keeps the current workflow revision and sha256.
  - An operator response (`support:triage`, platform administrators) and
    requester follow-up are separate revisions. Neither changes a case,
    evidence, feedback or source.
  - Tenant isolation, idempotent receipts bound to the request digest, audit
    and `expected_revision` apply throughout.
- **Affected work (R071 flags).**
  - `GET /v1/support/affected-work` lists the tenant's own cases, issued
    reports and active watches that depend on a capability that is no longer
    serving, within case visibility.
  - Reports are flagged "affected"; they keep their original evidence and
    stay available.

### Source operations studio (`/source-operations`, "Operación de fuentes")

- **Capability bindings.** P01 `CAPABILITY_BINDINGS` is the code-reviewed link
  from six serving capabilities to their customer surfaces, evidence kinds and
  watch dependency. The capabilities are:
  - organization lookup
  - OFAC/UN screening
  - company directory
  - SECOP buyer discovery
  - decision recipes
  - DANE survey reads
- **Runtime index derived from the producers.**
  `ops/runtime/source_operations.py` derives everything else from the
  composed producers:
  - **Sources and versions:** from producer constants.
  - **Bounds:** from the runtime modules (small refactor exposes the inline
    lookup and screening TTL/byte constants).
  - **Meaning contracts:** from the hash-verified ontology registry, matched
    by producer version, so the blocked 6cat finance contract appears as
    related but not used by the lookup.
  - **Run history:** from the `PublicReadCache` attempt receipts (new
    read-only `operations_snapshot`) and the directory refresh status files.
  - **Gates:** schema (last finished run, drift codes fail), freshness
    (retention vs. last accepted run) and budget (daily attempt ceiling and
    storage).
  - The semantic gate is computed in the API from the contracts in use and the
    stewards' P05 decisions.
- **Operator decisions (P05 `source_capability_decision`).**
  - The actions are quarantine, withdraw and restore. Each needs a mandatory
    reason and a customer message.
  - Decisions are immutable, hash-chained, idempotent and audited. They store
    a snapshot of the gates and index hash, re-derived server-side at
    decision time.
  - They are platform-scoped: they govern the shared public serving path and
    record the deciding operator and organization.
  - Restoring is refused while a used contract is rejected, when no current
    index evidence exists, or when a schema or semantic gate fails.
- **Fail-closed serving (C128).**
  - `apply_capability_gates` wraps every shared public reader before any
    route can use it, in both the public and the internal callback apps. The
    readers are organization reads, directory, buyer discovery, decisions,
    surveys and briefs, plus the screening refresh used by batches and
    watches.
  - Each call reads the P05 state. A quarantine, withdrawal, meaning
    rejection or unreadable state answers `503 CAPABILITY_*`; there is no
    stale fallback.
  - Repeated work refuses before any unit is admitted. A refresh that is
    stopped mid-flight records its `CAPABILITY_*` code as the failure.
  - Retained cases, reports and every other capability stay available.
- **Downstream impact (R071).**
  - Surfaces, evidence kinds, watch dependency and the capabilities that stay
    available.
  - The steward's own tenant's dependent cases, reports and watches, only if
    the steward can read cases. Data stewards cannot, by role boundary.
  - Other organizations' private work is never read. Each tenant sees its
    own affected work in `/support`.
- **Screen.**
  - Capability table with serving state, four gate badges and last run.
  - Detail: sources, bounds in business units, runs (shared run history is
    labelled), used and related contracts linked to meaning review, index
    hash, impact and decision history.
  - A decision form that offers only valid transitions, with reconciliation
    and exact readback.

### Meaning review (`/meaning-review`, "Revisión de significado")

- **Contracts under review.** Every entry of the ontology registry's
  `mappings`, `source_extensions` and `source_semantic_contracts` (33 today)
  is shown as reviewable facets. These are extracted only from what the
  contract states; nothing is inferred:
  - grain
  - field/unit table
  - universe
  - crosswalk and joins
  - partition
  - time basis
  - cited evidence (HTTPS links only, with hashes)
  - warnings
  - the raw contract as inert text
- **Versioned decisions.** Approve or reject decisions are bound to the exact
  contract content hash and state which facets were checked. They reuse the
  registry that `ops/runtime/source_semantics.py` validates rather than
  duplicating it.
  - They are immutable, idempotent receipts (P05 `source_meaning_decision`).
  - A changed contract shows as `stale` and needs a new decision.
  - A current rejection blocks every capability that uses the contract, until
    the current content is approved.
  - Approving never unblocks a quarantined or withdrawn capability, never
    approves a whole source and never enables a customer workflow.
- **Impact preview before deciding:** which capabilities a rejection would
  block, their current serving state, and the steward tenant's dependent work
  when case read is permitted.

### Permissions (additive; granted to existing exact roles by the migrations)

| Permission | Roles | Purpose |
| --- | --- | --- |
| `usage:read` | analyst, reviewer, workspace_admin | Usage summary, attempts, budgets |
| `usage:manage` | workspace_admin | Set or retire budgets and quotas |
| `support:write` | analyst, reviewer, viewer, workspace_admin, data_steward | Status, own failures, own requests |
| `support:triage` | platform_admin (`*`) only | Operator responses, tenant-wide requests and failures |
| `source:operate` | data_steward | Studio and capability decisions |
| `semantics:review` | data_steward | Meaning review decisions |

`data_steward` and `platform_admin` cannot be assigned through customer
membership (`MemberRole`) or service accounts (explicit scopes only), so
platform decisions remain operator powers. A workspace administrator is
explicitly *not* a source steward.

### Routes (all private; registered in `product-route-registry.json` and the private BFF)

- **Usage.**
  - `GET /v1/usage/summary`
  - `GET /v1/usage/attempts`
  - `GET /v1/usage/admission`
  - `GET|POST /v1/usage/budgets`
  - `GET /v1/usage/budgets/{budget_id}/history`
  - `GET /v1/usage-operations/{key}`
- **Support.**
  - `GET /v1/support/status`
  - `GET /v1/support/failures`
  - `GET /v1/support/affected-work`
  - `GET|POST /v1/support/requests`
  - `GET /v1/support/requests/{request_id}`
  - `GET /v1/support/requests/{request_id}/history`
  - `POST /v1/support/requests/{request_id}/respond|inform`
  - `GET /v1/support-operations/{key}`
- **Source operations.**
  - `GET /v1/source-operations/capabilities`
  - `GET /v1/source-operations/capabilities/{capability_id}`
  - `GET|POST /v1/source-operations/capabilities/{capability_id}/decisions`
  - `GET /v1/source-operations/meaning`
  - `GET /v1/source-operations/meaning/contract?mapping_id=`
  - `POST /v1/source-operations/meaning/decisions`
  - `GET /v1/source-operation-receipts/{key}`

The existing `/v1/usage` list is unchanged. The frozen R1 contract is
unchanged. The current OpenAPI snapshot was regenerated and copied
byte-identically to `apps/web-contract`.

### Persistence

- **`p05_0026__usage_budgets_and_support.sql`** adds:
  - `usage_attempt`, which is immutable, with the billed-once index;
  - `usage_reservation`;
  - `usage_budget_revision` and `usage_operation`, which are immutable;
  - `support_request_revision` and `support_operation`, which are immutable;
  - `support_request_failure` (no-update);
  - `audit_trace_idx`;
  - the grants.
- **`p05_0027__source_operations_and_meaning_review.sql`** adds
  `source_capability_decision`, `source_meaning_decision` and
  `source_operation_receipt`, all immutable, plus the steward grants.

Both files are additive. They do not depend on the concurrently allocated
`p05_0020`–`p05_0025`. Released migration bytes are unchanged.

## Requirement and screen status

| ID | Status | Evidence (code · tests) | What remains and why |
| --- | --- | --- | --- |
| R042 | Partial | P05 admission in `claim_item`/`claim_watch` (`usage.py` `admit`), explicit `422 USAGE_BUDGET_EXHAUSTED`, `GET /v1/usage/admission`, source bounds shown in the studio · `test_usage.py::test_budget_refuses_before_run_and_counts_live_reservations`, `::test_attempt_budget_bounds_retries_and_zero_blocks_every_run`, `test_operations_routes.py::test_budget_refusal_is_explicit_before_any_source_call` | The batch screen (another area) does not yet call the admission preview; model/byte/time budgets remain per-source runtime bounds; there is no measured provider or model cost. **Unfinished engineering + external cost measurement.** |
| R063 (per-credential quotas) | Partial | `service_account` budgets bind to an existing workspace service account and apply to its runs, including scheduled runs it owns · `test_usage.py::test_credential_quota_applies_only_to_that_service_account` | Customer-system acceptance with a real integration, as for the rest of R063. **External gate.** |
| R066 | Partial | Studio shows access (configured), structure (schema gate from run receipts), meaning (contracts and steward decisions) and serving state per capability; nothing auto-promotes · `test_source_operations_index.py`, `test_operations_routes.py` | No UI to onboard or promote a *new* source (adapters are code); a live new-source promotion or withdrawal is still to be done. **Unfinished engineering + live acceptance.** |
| R070 | Partial | Budget gate (daily attempt ceiling and storage) and freshness gate from retained receipts; capability gate never falls back to stale reads after a meaning or operator block · `test_source_operations_index.py::test_runs_and_gates_come_from_retained_receipts` | Source-by-source live refresh/backoff/rights failure matrix and scheduled execution evidence against real sources. **External gate.** |
| R071 | Partial | Rejection or quarantine blocks exactly the dependent capability; dependent cases, reports and watches listed per tenant with an affected flag; old evidence preserved · `test_source_operations.py::test_impact_lists_only_the_tenants_visible_dependent_work`, `test_operations_routes.py::test_quarantine_fails_closed_only_for_that_capability_and_restores` | Affected flags are not yet rendered inside the case and report screens (other areas), and no notification is sent. **Unfinished engineering (integration).** |
| R075 | Partial | Exactly-once billing, retry, cancel, partial, interrupted, reused and refused accounting with immutable receipts; period rollups; UI · `test_usage.py` (10 tests), `apps/web/tests/usage.test.ts` | Interactive single-case screening refresh (`workflows.screening`) is not yet metered; there is no measured customer run or price policy. **Unfinished engineering + commercial decision.** |
| C128 | Partial | Fail-closed gate on all six shared readers and on repeated work; meaning rejection blocks the capabilities that use the contract · `test_operations_routes.py::test_meaning_rejection_blocks_and_stale_content_requires_new_review` | Automatic quarantine from a *detected* schema drift is not wired: drift fails the individual read and turns the schema gate red, but a steward must quarantine. Territory profiles (R1 geometry service) are not gated. **Unfinished engineering.** |
| C130 | Partial | Bounded attempt budgets bound retries and fanout; paid providers stay disabled; unknown calls are never zero · `test_usage.py` | Actual resource and cost measurements and a pricing policy. **External/commercial.** |
| S34 | Partial | `/source-operations` (browser-checked locally at 1440/375 px) | See R066/R071; rollback of a data generation is not exposed here. |
| S35 | Partial | `/meaning-review` with facets, versioned decisions and impact preview (browser-checked locally) | Join-proof partitions are shown as stated by the contract; there is no runtime partition re-validation from the UI. |
| S39 | Partial | `/usage` (browser-checked locally: budget saved, read back and previewed) | Measured customer runs; provider cost display (none configured). |
| S40 | Partial | `/support` (browser-checked locally: a genuine 503 produced a receipt that was bound to a submitted request) | Incident communication, off-host support process and customer acceptance. **Operational gate.** |

## Verification

The Python and web test counts are from the final integrated run on this
branch.

- **Gate totals.**
  - `pytest packages/cpdi-contracts packages/cpdi-app-state apps/api tests/e2e`:
    2,021 passed, 5 skipped, 3 failed. The 3 failures are in
    `tests/e2e/test_source_foundation_semantic_contracts.py`. They fail
    identically on `4381308`, because a relative-path check rejects the
    symlinked retained data.
  - `ops/tests`: 358 passed, 9 skipped, 1 failed
    (`test_oracle_pilot_stays_within_memory_budget_and_single_run_concurrency`),
    which also fails identically on `4381308`.
  - Web: typecheck passed; 49 Node tests and 222 Vitest tests passed (1
    skipped).
  - Ruff check, package boundaries and `git diff --check` pass.
  - `ruff format --check` reports only
    `apps/web-contract/tests/test_openapi_compatibility.py`, which is
    unchanged from `4381308`.

- **P05 state** (`packages/cpdi-app-state/tests/`):
  - `test_usage.py` has 10 tests: exactly-once billing, retries, cancel,
    interrupted, budgets, quotas, commands, tamper and migration grants.
  - `test_support.py` has 4 tests: bindings, isolation, closed/stale and
    failure receipts.
  - `test_source_operations.py` has 4 tests: transitions, steward-only,
    meaning blocking and tenant impact.
  - Existing enumerations were extended, not loosened: migration lists and
    the lifecycle permission-upgrade expectations.
- **API** (`apps/api/tests/test_operations_routes.py`) has 4 tests over
  isolated fixtures: budget refusal before any source call, quarantine and
  restore fail-closed scope, meaning rejection and stale content, and failure
  receipts bound to a support request.
- **Runtime index** (`ops/tests/test_source_operations_index.py`) has 3 tests
  against the real retained ontology registry and isolated receipts.
- **Web:**
  - `apps/web/tests/usage.test.ts`, `support.test.ts` and
    `source-operations.test.ts` have 11 tests covering markers without
    private text, the same key on retry, digest-bound reconciliation, hash
    verification and definite versus uncertain failures.
  - `operations-proxy.test.mjs` has the gateway policy tests.
- **Local browser acceptance** used an isolated local TLS API and an empty
  P05 state in the session scratch area. No product records were created.
  - Every screen was driven through the real private gateway.
  - As a workspace administrator: a budget saved and read back; the admission
    preview; a genuine 503 (directory not configured) appeared as a failure
    receipt and was bound to a support request ("coincide con un registro").
    The studio was correctly denied to this role.
  - As a data steward: a quarantine decision recorded; a meaning approval
    recorded after the client verified the raw contract hash.
  - At 375 px, all four screens had no page-level horizontal overflow; tables
    scroll inside their containers. The operators' navigation became
    scrollable on short viewports.
  - This is local UI acceptance, not authenticated customer acceptance or a
    deployment.

## Remaining and explicit limits

- Budgets meter repeated work only. Interactive single-case screening is not
  yet metered.
- There is no operator price configuration; consumption is reported in units
  only.
- Capability decisions are platform-wide. A steward sees only their own
  organization's dependent work; there is no cross-tenant aggregate by design.
- Schema drift turns the gate red but does not auto-quarantine. The gate
  covers the six shared readers, not R1 geometry/territory profiles.
- Failure receipts are capped at 200 per tenant per day. There is not yet a
  retention job to prune older receipts.
- Scheduled watch runs refused by an operator gate fail their dispatch
  (bounded to three attempts). The watch then shows as overdue.
