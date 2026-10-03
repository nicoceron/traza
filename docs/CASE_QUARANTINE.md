# Recoverable case quarantine

P05 owns this local operator capability. It is not a web-admin feature, title
filter, deletion or edit to historical content. Migration
`migrations/app/p05_0003__case_quarantine.sql` adds an append-only event ledger and
an active-quarantine view; migrations 0001/0002 and all their triggers are unchanged.

## Normal product paths

Quarantine is keyed by **exact tenant + case ID**, never by title or UI heuristics.
After the transaction commits, normal P05 methods behave as follows:

| Path | Quarantined case behavior |
| --- | --- |
| `cases.get` | Not found (HTTP 404 through the existing API). |
| `cases.list` | Excluded in SQL **before** pagination/filtering. |
| `cases.create` with the original case idempotency key | Not found; neither replayed contents nor a replacement case is returned. The reserved key is not freed. |
| `cases.update` | Not found, before modifying any fields/version. |
| `cases.add_note`, including the original note-key replay | Not found, before the idempotency lookup or any insert. |
| `cases.add_subject` | Not found, before any insert. |

Saved-case UI uses these existing list/detail paths: no frontend hiding is needed.
If all cases in a tenant are quarantined, the normal list is empty and their
details are not found. Otherwise normal non-quarantined cases keep their existing
behavior. Tenant authorization still runs before existence/content is revealed.
Reads already in an earlier SQLite snapshot may finish with pre-quarantine state;
fresh post-commit reads are required for acceptance.

Case rows, notes, subjects, case versions, idempotency hashes and prior audit
events remain intact. In particular `cases_note_no_delete` and
`cases_note_no_update` are never dropped or bypassed. Raw database access by a
trusted operator can still inspect the originals; this is quarantine, not erasure.

## Operator-only domain method

Within a P05 write transaction use `session.case_quarantine.set(case_id, context,
expected_version=..., reason_code=..., expected_event_id=..., restore=False)`.
This extension is separate from the existing HTTP `CaseRepository` interface.

Requirements are checked against the actual stored principal, not caller-supplied
roles: active tenant-bound `platform_admin`, `case:quarantine` permission, an exact
matching session context with purpose `case_quarantine`, explicit nonnegative
expected case version, and a safe uppercase reason code. The context still needs
its normal trace ID and idempotency key. `expected_event_id=None` means there must
be no prior quarantine history; otherwise it must equal the latest ledger event.

Every transition atomically appends both a P05 hash-chained audit event and a
quarantine event with actor, tenant, case/version, reason, timestamp, preceding
event and audit reference. Audit metadata records before/after quarantine state
and correlation. A savepoint prevents a failed ledger insert from leaving a lone
audit event even if a caller catches the exception. The outer P05 transaction
controls final commit. Ledger updates/deletes are forbidden by new triggers;
insertion checks tenant/version, transition, predecessor and audit linkage.

Repeated/stale commands conflict rather than silently adding another event.
Inspect the ledger after any uncertain outcome; do not blindly retry.

Recovery uses the **same method** with `restore=True`, the exact current case
version and latest quarantine event ID, plus a separately reviewed reason. This
appends a restore event, removes the case from the active view and restores its
original normal visibility. No historical row/event is removed. Subsequent
re-quarantine must reference that restore event, preventing stale/ABA commands.
The one-off script below intentionally does not automate restoration.

## Exact two-case operational handoff

The read-only authenticity report identifies only:

- `case_b8411a4f-5b44-4254-aaf2-653aa116ff94`
- `case_a164e7bd-ab31-4f8b-8aff-f4c0cd605412`

`artifacts/live-only-20260908/quarantine.py` accepts **exactly these two IDs**, each
with an operator-supplied current version. Main must independently read them live
again, review tenant/principal/version/origin and decide whether to proceed.
The script never discovers targets by title or expands its target set.

1. Deploy the reviewed P05 runtime and additive migration through the existing
   release process. Confirm all API readers use the new code before quarantine.
   The script never initializes/migrates the target database or deploys anything.
2. Run the script locally in that trusted runtime with explicit `--dry-run`,
   `--database /srv/cpdi/state/app.sqlite`, `--tenant-id`, `--principal-id`,
   `--release-id` and two `--case CASE_ID:CURRENT_VERSION` arguments. Release must
   match `CPDI_RELEASE_ID`. Supply actual values from main's live review, not examples.
3. Retain the dry-run JSON privately and review it. It checks exact migration
   hashes, pinned safety-trigger definitions, administrator/tenant scope, versions,
   known synthetic origin, exactly one matching historical synthetic note per
   case, no subjects and no prior quarantine events. Any difference stops the run.
   Titles/bodies are compared in memory only, never emitted or hashed into receipts.
4. Only after authorization, main may use `--apply` with the same arguments,
   `--reviewed-plan PATH` and the actual absolute `--pepper-file` path used by P05.
   The quarantine path does not read or export that credential file. The script
   requires the reviewed plan to match fresh database/device/inode, scope, versions,
   migrations, triggers and operator hash; it rechecks under the P05 write lock.
   Both ledger changes commit in one transaction, with normal-read exclusion and
   audit-chain checks before commit. The original case/note rows are compared
   only in memory. No note, subject, tenant or principal is created.
5. Main must freshly verify the deployed authenticated list/detail reads, exclusion
   of exactly these cases, retained originals, ledger events and audit chain.
   An operator receipt alone is not deployed UI acceptance or genuine-case UAT.

The script is trusted local administration, not a new remote authentication
mechanism: its caller already has database access and supplies the stored operator
identity. JSON contains application identifiers and must remain access-controlled.
No bearer, case contents or low-entropy private-content hash is exported. It has
no HTTP/network capability. At preparation time `--apply` had not been executed;
the reviewed deployment and application are recorded below.

Rollback warning: an older application ignores this additive ledger and would
expose quarantined cases again. Do not roll back readers to an old binary against
this database while claiming quarantine is enforced. Restore visibility, if
authorized, through a new audited restore event—not a trigger drop or ledger edit.

## Preparation validation and boundaries

2026-09-08: Python compilation and Ruff checks passed. Empty-schema SQL migration
0001 → 0002 → 0003 passed integrity/foreign-key checks and preserved every original
trigger definition. No product data was inserted for this schema check.

The existing live API pod was reachable. A **read-only SQLite backup of actual
retained state** was made into a private temporary copy inside that pod. Candidate
P05 code and migration SQL were evaluated only against that copy. The two actual
contamination cases—not newly fabricated records—were quarantined and restored:
10 blocked-path checks covered get/update/add-note/original-case-key/add-subject
for both IDs; the add-note check used the actual historical note key. Listing
excluded both; restoration returned identical original case details/list. The
four transition events had a valid audit chain; original case/note/subject rows
and all original trigger definitions remained unchanged. Copy integrity/FK checks
passed. Live original rows were read again unchanged and the temporary copy was
removed. No live quarantine or genuine-case acceptance is claimed.

There were no other normal cases in that credential's observed list, so unchanged
non-target-list comparison was empty; this does not prove populated all-tenant
behavior. No new mocked fixtures or unit-test mocks were added or run. Existing
tests were not deleted or edited. Operator dry-run/apply on the deployed new
schema and final live/UI acceptance remain with main.

## Deployed application, 2026-09-08

All five services of `sha-d433f9e4c408e51839a6b0efae4fc91f40ffe410` passed
independent rollout verification before quarantine. The operator now constructs
ReadContext explicitly; passing the write context's `reason` field was rejected
by the strict contract during the first apply and the transaction rolled back.
Fresh SQL verified zero committed quarantine events and unchanged original
case/note counts before a new dry-run/review. No uncertain write was blindly retried.

Reviewed attempt `747faad709dbc9254a05512868cdd50337690f90072d09c5da89f7bb5b0209ef`
applied the exact two-case quarantine using the existing tenant administrator.
Corrected operator SHA-256:
`32776807d5fbb3d86d5fc676fc9f5dd04b2e1d8447c6e5721808167ff1b57864`.
Both fresh authenticated detail reads returned 404; listing returned zero cases
with no next cursor. No original case or note was deleted. Private plans, old
failed attempts and the applied receipt remain access-controlled.

The transport driver accepts owner-only 0700/02700 directories with exact
UID/GID10001, allowing Linux's inherited SGID bit without group access. Token,
operator and plan file checks remain 0600. The observed bootstrap token was
tightened from0660 to0600 after exact regular-file/owner validation; bytes were
not read or exported by that permission repair. Shared-UID processes remain
inside the existing trust boundary.

See the deployed release report (`LIVE_ONLY_SOURCE_RELEASE_2026_09_08.md`, removed; see git history) and
`artifacts/live-only-20260908/quarantine-d433-dry-run-r3.json.applied.json`.
This cleanup is not a genuine-case persistence test or human customer UAT.

Independent post-commit verification passed against the exact new API config:
two originals/two notes retained, exactly two active quarantine events, valid
audit links and chain, and normal P05 reads returning NotFound/empty listing.
Receipt: `artifacts/live-only-20260908/quarantine-postcommit.json` (SHA-256
`6bfcde78d9a12e686949b1571d9509070ac35a2ab55382c6b2d1fca8ca33572b`).
