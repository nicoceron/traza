# Durable workflow extension

Implements the dependency-ordered case work in FINAL_PRODUCT_PLAN.md on P05,
P18 and the existing private API. Frozen R1 contracts and public source reads
remain compatible. This is an additive contract, not a new persistence system.

* A workflow belongs to an existing private case. Each accepted command writes
  a complete immutable revision, an actor-bound operation receipt and audit in
  one P05 transaction. Updates require the expected workflow revision. Replays
  return the original revision; another payload with the same key is rejected.
* Source evidence is resolved by the API from existing producer services. The
  browser submits candidate identifiers or retained buyer-case identifiers,
  never authoritative source facts. Private scope, tasks, quotations and analyst
  conclusions never enter the shared source cache.
* Commercial states, shortlist readiness, source outcomes, review and business
  disposition remain separate. Closing needs a reason; a claimed win needs a
  customer evidence receipt. Missing required checks prevent approval. Scope or
  evidence changes reopen review and retain previous conclusions.
* At most ten shortlist candidates are explicit selections. Prices compare only
  with equal currency, quantity, unit, tax and delivery bases and valid dates.
  Capability and certificate records are declarations with exact scope, never
  inferred from directory membership or issuer accreditation.
* Reports pin a workflow revision and use P18's fetch-free rendering and P03
  artifact verification. P05's existing report lifecycle remains authoritative.
  Render failure is a failed report; downloads require current tenant/case access.
* Changes compare exact accepted source identities/revisions. Truncated or
  incomplete responses cannot establish removal. Duplicate changes produce one
  task; acknowledgements and reopened decisions remain in revision history.
* All collection reads are bounded and cursor-scoped. No synthetic examples,
  production data or credentials are checked into Git. Source licensing,
  customer identity-provider setup, recovery and customer acceptance are
  independently verified release dependencies.
* Accountable review escalation uses the existing work task/revision, queue and
  operation owner. Its exact policy/evidence binding and dedicated resolve,
  reassign, cancel and rebase rules are documented in
  [REVIEW_ESCALATIONS.md](REVIEW_ESCALATIONS.md). This source slice awaits
  coordinated isolated validation; it does not introduce a supervisor role.
* Browser readiness must match the exact displayed workflow revision. A newer
  head cannot supply rankings or approval gaps for an older case view; historical
  views retain their evidence and require opening the current revision to check
  current readiness. Both comparison and case editing use the same validator.
* Uncertain browser commands retain only an operation key and digest, scoped to
  tenant and actor. Recovery verifies the operation receipt and exact retained
  revision hash before clearing the key. Legacy unscoped keys are not discarded
  or silently attributed: they require successful authorized reconciliation.
* A rejected retry is not proof that the original command failed. Authentication,
  permission, rate-limit, transport and server failures retain the pending key.
  Only the closed set of correctable validation/conflict responses, followed by
  an authorized `WORK_OPERATION_NOT_FOUND` HTTP 404 for the same key and digest,
  permits correction. A hidden case, a denied read, a mismatched actor, an existing
  receipt or an unsuccessful lookup cannot release it. A standalone recovery
  lookup returning 404 also retains the key: the original command could still be
  running. Successful recovery verifies the exact accepted revision and hash.
* Workflow and scenario editors remount when the credential, cookie-session
  expiry, tenant, actor or known permissions change. In-flight commands check the
  captured editor lifetime before and after hashing and each awaited recovery or
  readback. An obsolete editor cannot initiate a save under a replacement cookie
  or consume its result; already sent commands remain recoverable by the same
  actor. Clearing always compares the exact retained marker, so a late response
  cannot erase a newer command. Policy application uses the same guard.

Isolated regression `test_workflow_operation_recovery.py` commits a real P05
workflow update, discards the API response, downgrades the member through the
ordinary identity command, verifies old-session revocation and retry refusal,
then recovers the unchanged actor-bound receipt under current case-read access.
It confirms no duplicate revision or operation. Browser client tests cover digest
and response races, exact absence versus hidden/unauthorized recovery, and editor
session remounts. These are isolated API/client checks; they do not establish
external identity-provider or deployed customer acceptance.

## Current source impact on retained revisions

`GET /v1/workflows/{case_id}/source-impact?revision=N` requires an explicit
positive revision and the ordinary current case-read authorization. P05 loads
that exact immutable workflow through `WorkflowRepository.get`; missing or
inaccessible revisions never fall back to the current head. The response binds
tenant, case, revision, workflow SHA-256 and check time. At most the six existing
`CAPABILITY_BINDINGS` are checked through `source_operations.serving_state`,
only when their evidence kinds occur in that revision. Each check identifies
its retained evidence IDs. Evidence without an existing binding is explicitly
unassessed; no new capability or upstream request is inferred.

Case and evidence views show current quarantine, withdrawal and meaning-review
blocks beside the retained revision. Report rows may check their exact historical
workflow after verifying its hash. These current operational annotations do not
modify an issued report, its cutoff, evidence or conclusion. Age and a newer case
head cannot establish source supersession without accepted source lineage.
An active capability means no current operational block in the checked scope;
it does not establish source freshness, complete coverage or clearance. Pending,
failed or mismatched responses never display an unaffected result. The browser
verifies tenant/case/revision/hash and evidence IDs before displaying annotations
and discards responses for a different displayed scope.

## Batch preparation and admission

Manual case IDs and UTF-8 CSV files use the same retained batch workflow. CSV
intake accepts at most 128 KiB, 100 nonempty data rows, 20 columns and 1,000
characters per cell. The shared delimited-text parser also serves private-list
imports under their existing larger bounds. Encoding/control failures reject
the whole file; inconsistent column counts, formulas (including ignored
columns), cell line breaks and invalid IDs are visible row errors. Quoted
separators remain literal text. No name or NIT is inferred into a case identity.

`POST /v1/batches/import/preview` proposes a case-ID column only when its header
is unambiguous. The user must explicitly confirm the column. Original record
numbers and duplicate correspondence survive; duplicates share the first row's
execution. All row errors must be corrected. File text stays in memory during
preparation and is not retained in the batch or browser storage.

The ordinary source preview binds the exact file, delimiter, header choice,
mapping, rows, case revisions and policy into `preview_sha256`. Confirming a
batch reparses the file and verifies that mapped rows are identical; changing
even an ignored cell invalidates the preview. Manual requests omit the optional
file field from serialization, preserving their existing operation hashes.

The browser consults `/v1/usage/admission` for independent rows, verifies the
applicable budget records, and displays consumed/reserved/remaining units before
confirmation. It separately shows the source-call upper bound and the absence
of a monetary price. This preview is not a reservation: execution still admits
each row atomically. A stored batch also requires a current admission preview
before its next bounded run. The browser submits the displayed batch version
and an explicit maximum of 1–10 items; the server rejects an already changed
batch and enforces that maximum. Atomic command admission binds its idempotency
key to the batch, version and maximum, fixes the exact row set, and advances the
batch version. Each subsequent claim and completion compares the retained
version, so a cancel/resume or another command stops the old run before it can
claim another row. An interrupted run retains and returns the actual current
batch state; it does not report every admitted row as completed. The operation
receipt advances with each committed result.
Retrying the same command returns its retained batch receipt without starting
more rows; changing its version or maximum conflicts. A crashed or interrupted
run is reconciled to the current batch, and remaining or expired work needs a
new explicit command. Existing callers using an empty execution body retain
the original ten-item upper bound with the same durable command semantics.
Refresh accounting and watch comparisons include only the selected sources of
the exact refreshed revision. Historical observations retained after narrowing
a policy are not counted again; a replay uses its retained policy even when the
current case has since changed.

Policy-selected private lists now participate in both batch and watch refreshes,
including policies with no public screening check. The exact claimed case and
policy select the public sources and list IDs. Public fetches and the accepted
directory lookup run outside SQLite; P05 then rechecks the persisted lease,
reserved actor, exact case revision, owner and scheduled creator permissions.
Within that same transaction it matches the current authorized private-list
heads, appends one combined workflow revision, records the existing repeat
usage attempt and completes the row or watch comparison. A failed final step
rolls back that entire change. A cancelled, expired or superseded lease cannot
append partial evidence. Historical public refresh receipts retain their
original scope; recovery never silently adds a private-list check.

Private matching uses the existing P05 list owner and retains only its masked
subject and version/manifest-bound evidence. Retirement, retention expiry,
disabled or expired list ownership and expired matching entries prevent a
complete comparison. Removal is inferred only between complete, accepted
observations with the same subject, list, purpose and normalization scope;
an incomplete observation preserves the last complete baseline. A fresh
complete private match costs one existing batch/watch unit, even when selected
public checks were cached. It does not create an interactive-screening charge.
The `source_calls` counter remains the number of selected public checks marked
`fetched` (0–2), excluding local list matching and the directory lookup; it is
not a count of HTTP attempts or a monetary price.

Isolated `test_repeat_refresh_atomic.py` and `test_repeated_private_lists.py`
exercise private-only and mixed policies, legacy replay, atomic rollback,
actor and tenant isolation, cancellation, lease expiry, current list versions,
list ownership/retention, scheduled creator revocation and removal comparison.

October 2 local regression evidence: `test_batch_intake.py`,
`test_repeated_work.py::test_csv_confirmation_binds_raw_file_and_mapping_to_the_source_preview`,
`test_repeated_work_routes.py::test_csv_preview_requires_auth_and_revalidates_the_explicit_mapping`,
`test_batch_execution_bounds.py`, `test_batch_execution_concurrency.py`,
`test_repeated_work_source_scope.py`, and browser client `batch-intake.test.ts`.
These isolated fixtures establish rejection, correspondence and bound behavior;
they do not establish customer-file acceptance, measured provider prices or
deployed batch usefulness.


## Interactive screening admission and accounting

Only `POST /v1/workflows/{case_id}/screening` admits an interactive screening unit.
The shared screening implementation used by batches/watches remains unmetered;
the existing repeated-work ledger continues to own those runs. Accepted legacy
workflow operation keys replay before admission and never gain a retroactive
charge. New commands pin the exact case/workflow revision, actor, request digest,
subject and selected policy sources before source execution.

Admission writes the actor-bound execution lease and one unit/attempt reservation
in a single P05 transaction. Source work runs outside SQLite. Capturing the exact
workflow result, immutable usage attempt and terminal execution receipt then
commits in one transaction under the same unexpired lease. Complete accepted
work bills one unit only when its selected evidence was fetched; wholly shared
cache reuse, partial, failed, interrupted, cancelled and refused outcomes bill
zero. Expiry/cancellation fences late results from changing the workflow or
charging a unit. Concurrent requests cannot reserve the same remaining unit.

The existing `source_calls` field counts **selected source checks** whose parser
reports `cache_status=fetched`, bounded to zero through two. It does not count
actual HTTP requests or retries: one OFAC check can fetch more than one file.
Failed/interrupted/cancelled attempts retain an unknown count. No provider price
or monetary cost is inferred from this counter; paid sources remain disabled.

`GET /v1/screening-operations/{key}?request_sha256=...` returns an authorized,
actor-bound receipt for running, refused and unsuccessful commands as well as
accepted results. Accepted receipts pin the exact workflow revision/hash and
usage attempt/hash. `POST /v1/screening-operations/{key}/reconcile` takes the
original request digest and action `reconcile` or `cancel`; it closes expired
leases as interrupted or live cancelled work at zero units. A terminal key never
starts another fetch; retrying it returns its retained outcome, and any new run
needs a new explicit command. An unknown/unauthorized result is not proof that
an earlier request never committed.

The individual verification UI first shows the pinned policy's selected sources
and the server's applicable unit/attempt budgets, including consumption and live
reservations. Its admission preview is bound to the actor, case, revision and
content hash and expires after one minute; it does not reserve quota. Pending
verification locks competing case edits. The browser retains only an
actor/case-scoped operation key and request digest, and clears them after an
authorized terminal receipt and, for an accepted result, an identical immutable
workflow readback. Recovery and cancellation never start another source fetch;
resending uses the original key. Narrow synchronous validation errors may clear
only when an authorized operation lookup also returns its defined HTTP 404.
Authentication, permission, rate-limit, transport and server failures do not
prove absence. Session/actor changes and late responses cannot clear another
operation or display its result. A new verification requires an explicit action
after the prior terminal result.

P05 migration `p05_0028` additively widens the usage workflow CHECKs and adds the
interactive execution table. Earlier migration bytes, existing attempts and
payload hashes, reservation rows, unique billing index, immutable triggers and
foreign keys remain preserved. This is isolated regression evidence, not deployed
billing or customer pricing approval.

### Finite case-library owner assignment (R055 / S27)

The library supports an explicit selection of at most 50 workflow cases on its
current page. Changing pages or filters clears the editable selection. It never
expands the selection to all matching search results. Plain cases without a
workflow are disclosed as unsupported and cannot be selected for this action.

`POST /v1/case-assignments/preview` accepts a target member and sorted unique
`{case_id, revision, sha256}` selections. The private preview contains each exact
current revision, title and owner, a target membership/permission fingerprint,
and a canonical preview hash. `POST /v1/case-assignments` confirms that hash with
the same finite selection and an idempotency key. The target must remain active,
within the tenant, and authorized to read and write every selected case; expired
or revoked API credentials cannot become owners. The current actor needs
`case:write` and ordinary current access to every case.

P05 owns one transaction covering all workflow revisions, projections, audit
entries, existing workflow notifications, and the immutable bulk receipt in
migration `p05_0031`. It invokes the ordinary owner update with a command/case
bound internal receipt key and the original guard context. Only the case owner
changes: task owners, evidence and recorded decisions follow the existing
owner-only update semantics. A changed case, membership, permission, or failed
append/audit rejects the complete assignment. There are no partial successes.

Same-key replay precedes stale revision or target membership checks, but always
requires the original actor's current access and verifies the retained result
and previous revision hashes. `GET /v1/case-assignment-operations/{key}` requires
`request_sha256` and returns only that actor's matching committed receipt.
Replaying after a later case edit returns the original immutable receipt.

The browser retains only command IDs, target ID, selected revision/hash tuples,
key and digests in session storage, under a tenant/actor/token/session hash. It
stores no case titles, subject text, or credentials. It preserves uncertain
commands across page/filter changes and offers receipt lookup or an identical
same-key retry. Even a successful POST is followed by authorized receipt lookup
and exact revision readback before success is displayed or recovery is cleared.
Only a narrow definitive precommit validation/conflict response together with
an authorized `ASSIGNMENT_OPERATION_NOT_FOUND` HTTP 404 releases an uncommitted
command. Authentication errors, permission errors, timeouts, rate limits,
server errors, corrupt receipts and mismatched revision hashes retain recovery.

## Change review history

The existing repeat-work change commands append an immutable P05 version for
each detection, review/assignment, reopen and recurrence. Inbox pagination holds
an actor/filter-bound event cut while checking current case access on every
page. Historical acknowledgements never accept a later recurrence. Legacy rows
are explicitly labelled known-current baselines, with no invented earlier
history. See [change inbox](CHANGE_INBOX.md) for API, migration and browser bounds.

Change review has one stable workspace-bound address,
`/w/{workspace_id}/changes/{change_id}`. The session must match the URL workspace
before any read. Current state is checked against its exact retained version;
case authorization is rechecked by the existing APIs on every read and command.
The detail page owns review editing and existing uncertain-command recovery;
Home and the filtered inbox link to it. A review receipt records an
internal action and does not establish external notification delivery.


## Citation-bound commercial assessment

Opportunity fit and supplier certificate scope use the ordinary immutable work
revision, audit and command-recovery owner. A dedicated command binds the human
conclusion to exact selected source spans or retained document/extraction
versions. Current interpretation separately checks source serving, document
availability, case scope and certificate dates; old notes are not reinterpreted
as cited evidence. Changing a qualified/pursuing opportunity's scope reopens
qualification to needs-information. See
[commercial assessments](COMMERCIAL_ASSESSMENTS.md) for supported citations,
legacy hash preservation, explicit limits and review behavior.

## Decision lifecycle

Decisions record bounded structured alternatives (retained free text stays
readable and unchanged), owner and assignee changes are audited with before/after
values and shown in case history, and dated approvals that lapse are recorded as
expired with an owned follow-up task by the stopped-by-default
`decision_expiry_sensor` through this writer. Details, the sensor runbook and the
policy-selected queue priority are in [DECISION_LIFECYCLE.md](DECISION_LIFECYCLE.md).

## Private relationship assertions

Relationship and shortlist cases have a bounded, dedicated human assertion workflow
for company-to-company/site/project/brand relationships. Exact same-case directory or
document references, independent review, immutable versions, current-support withholding,
and the complete optional report group are specified in
[PRIVATE_RELATIONSHIP_ASSERTIONS.md](PRIVATE_RELATIONSHIP_ASSERTIONS.md).
The field is absent for legacy work; generic workflow edits cannot manufacture an
assertion. This source checkpoint awaits coordinated Pegasus and synthetic browser
acceptance; it does not promote declarations into public or verified relationships.
