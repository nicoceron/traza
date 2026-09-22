# Review, identity and integration checkpoint — September 22, 2026

This checkpoint extends `a6b4bfb` with review work and customer integration
controls. It does not finish the 116 requirements or 46 screens. The
[acceptance matrix](ACCEPTANCE_MATRIX_2026_09_22.md) retains the outstanding
engineering, source, customer and deployment gates.

## Implemented behavior

- `/identity` records private, versioned accept/reject/dispute assertions between
  two exact retained directory observations. It exposes competing accepted
  bindings and retains every observation and review revision. These assertions
  do not merge canonical entities or establish official identity. Explicit
  directory refresh fetches only the case's selected source IDs; changed evidence
  clears obsolete screening evidence in the new revision and reopens affected
  checks, tasks and decisions. Historical revisions keep their original hashes.
- `/review-queue` filters and ranks the entire authorized queue before pagination.
  Required missing/stale evidence precedes unreviewed candidate findings and
  routine work. Owned/assigned tasks, deadlines, evidence availability and human
  review disposition remain distinct. Acknowledgement binds the actor, case
  revision and current attention state; it does not approve the relationship.
  Snapshot pagination retains a stable result boundary while current restrictions
  continue to apply.
- `/integrations` manages scoped service accounts and webhook subscriptions.
  Account issuance uses the existing credential engine, shows a secret once,
  enforces bounded expiry and exact scopes, and rejects disabled issuers,
  revocation or permission drift on subsequent authentication. Lost secrets
  require revocation and replacement. Accounts cannot administer the workspace.
- Webhooks append a thin case-revision event to P05 in the same transaction as
  the case update. P21 alone schedules deliveries through signed private API
  callbacks. Operator-configured HTTPS endpoints, public DNS address pinning,
  TLS verification, encrypted signing keys, bounded bodies/timeouts/retries,
  attempt history and audited revocation govern delivery. No private evidence
  text is included in the event. No receiver is enabled by default.
- A saved case's evidence tab accepts wrong-subject, wrong-meaning,
  missing-source and irrelevant-result feedback bound to exact case/evidence
  hashes. Reasoned triage is independently authorized and append-only. It never
  changes source facts, resolves identity or approves a business decision.
  Interrupted writes reconcile their original actor/action/request digest with
  immutable readback; unsent text and retries stay in memory.

See [identity adjudication](IDENTITY_ADJUDICATION_CONTRACT.md),
[review queue](REVIEW_QUEUE.md), [service accounts](SERVICE_ACCOUNTS.md),
[customer webhooks](CUSTOMER_WEBHOOKS.md),
[network contract](WEBHOOK_NETWORK_CONTRACT.md), and
[product feedback](PRODUCT_FEEDBACK.md) for precise bounds and runbooks.

## Persistence and deployment

P05 remains the only application-state writer. Additive migrations `0015`–`0019`
retain existing case hashes and released migration bytes. Current OpenAPI and the
consumer snapshot include the new typed routes without changing frozen R1
contracts. The existing private web gateway exposes only declared routes,
methods and filters; the public gateway cannot access these records.

Trusted startup performs at most ten queue backfill transactions of 100 cases.
If more remain, queue reads explicitly report an incomplete index until the
operator resumes the documented bounded backfill. Health checks never migrate
or backfill state. Each subsequent case write projects its queue record atomically.

Independent review found variable-precision timestamp strings could delay a
whole-second expiry during its first fractional second. Queue deadlines now use
exact UTC microsecond comparison, and the authoritative lifecycle/list/share/API
credential gates use a deterministic P05 comparison function. Historical timestamp
serialization and hashes remain unchanged.

Webhook delivery requires separate operator-provided endpoint and encryption-key
files in both API processes; the scheduler starts stopped. Customer OIDC,
authorized receiver configuration and cluster release acceptance remain separate
activation steps. Existing private evidence is not physically deleted by this
checkpoint.

## Verification record

Test fixtures are isolated and never imported into production source or customer
records. Integrated verification:

- 1,084 P01/P05 contract and state tests passed after the final expiry fixes.
- 199 API/consumer/workflow integration tests passed, one skipped; the final
  affected credential/lifecycle/scheduler/queue API subset passed 16 tests.
- 167 Dagster and report tests passed.
- TypeScript checking, 40 Node gateway/server tests and 203 Vitest tests passed.
- 42 private-listener, runtime and release-integration tests passed, with the
  separate all-package release-evidence gate deselected. No production release
  certificate is claimed.
- Ruff format/lint, package boundaries, lock validation, 46 frozen specification
  checks and diff whitespace passed. The current OpenAPI producer/consumer
  snapshots were regenerated and tested together.

The added accessible feedback leave dialog uses TanStack Router's documented
blocker. A full-suite import failure exposed missing test alias configuration;
Vitest now uses the same absolute `@` source alias as the existing build and
TypeScript configuration.

The actual local TLS service applied migrations through `0019`, rebuilt its queue
and returned ready. Ignored receipt
`artifacts/workflow-live/review-integrations-20260922.json` records:

- A temporary `case:read` service account read the existing case while credential
  administration and lifecycle access returned 403. Repeated issuance returned
  no secret. It was immediately revoked; the next case read returned 401.
- Explicit directory refresh preserved the exact selected source IDs and saved
  existing case `case_a9d60ec7-c850-446b-a50a-ba6e488fac14` from revision 7 to 8.
  The new hash is `61db41e0897e47ecedf373a82e05d61721b1fc7fda15cb6f4255a4bad80240ca`.
  Operation replay and exact readback matched, and revision 7 retained its hash.
- The queue returned revision 8 with the matching work hash. No acknowledgement,
  customer feedback or identity decision was invented to populate the UI.
- Webhook configuration remained disabled with no receiver or external delivery.
- A second restart with final code preserved the exact work hash, queue binding
  and credential revocation; readiness passed again.

Browser inspection verified the identity, integration and queue entry pages,
Spanish navigation and explicit customer-login-unavailable state. This is public
entry-point inspection, not authenticated customer workflow acceptance.

## Remaining acceptance

Customer identity-provider deployment, authenticated browser workflows, genuine
identity/feedback decisions, positive screening findings, a representative
relevance benchmark and authorized external receiver delivery remain outstanding.
There is no claim that the new code is deployed to the Kubernetes serving stack.
The complete plan also retains document/KYB, private watchlist, durable
investigation, complete source-operations, connector, redacted-export/deletion,
load/recovery and customer UAT work.
