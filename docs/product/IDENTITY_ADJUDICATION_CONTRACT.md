# Versioned private identity adjudication

R010/S06 records a human assertion about two exact directory observations. It
does not create a global canonical entity, merge registrations by NIT/name,
assert a government identity verification, or approve a business relationship.
Conflicting literal source names, rejected mappings and competing accepted
targets remain available with their own evidence and history.

## Source and subject scope

A proposal supplies two `ObservationPointer` values: `case_id`, `work_revision`,
`work_sha256`, `evidence_id` and `evidence_sha256`. The server resolves each from
an authorized retained workflow revision. Clients cannot submit an arbitrary
source payload. The subject must be the single directory observation selected
in a relationship case. Another relationship case or shortlist may retain the
other observation, within the same tenant and current lifecycle access.

The retained source must bind the candidate ID, source revision, name,
identifier namespace, source IDs and page evidence hashes. A checksum state
remains exactly its source assertion; a valid NIT check digit is not RUT
verification. Missing provenance blocks the proposal rather than producing a
guessed identity. The same observation cannot be proposed against itself.

## Decisions, versions and access

`case:write` creates an unresolved proposal or explicitly replaces its retained
observations. `identity:review` accepts, rejects or disputes it. Only the
reviewer and workspace administrator roles receive that explicit new permission;
migration `p05_0017` upgrades those roles without reactivating disabled principals.
Reads require `case:read`, current tenant membership and access to both cases.

Each mutation retains purpose/rationale, both full observation snapshots, actor,
time, previous hash and current hash. Statuses are `unresolved`, `accepted`,
`rejected` and `disputed`; accepted means a reviewed same-entity assertion within
this exact scope. Immutable SQL revisions and operation receipts prevent
in-place replacement. Review/replace commands require the expected revision
and exact prior hash. Replacing observations always returns to unresolved.

The operation key is bound to actor, tenant and normalized command digest.
Transactions include revision, operation receipt and audit event; a caught
failure rolls back the command. Replaying a completed mutation returns that
original revision and rechecks authorization/lifecycle access. Two accepted
target subjects for one source remain separate visible competing assertions;
neither is silently overwritten. Conflict listings include only authorized
visible mappings and do not claim unique identity when no row is returned.

## Explicit source refresh and staleness

`POST /v1/workflows/:case_id/directory` resolves only the IDs already selected in
the case using the existing directory reader. An absent or different candidate
fails without guessing a replacement by name or identifier. Requests are bounded
to the existing relationship/shortlist maximum of ten observations. Idempotent
replay does not repeat source lookup.

When observations change, P05 appends a new work revision and reopens review.
It removes prior screening evidence from that new revision, resets the checks
and their review receipts/validity, preserves published mandatory/NA rules, and
reopens tasks referencing removed screening evidence. Old work/report/mapping
versions retain their original evidence. A historical no-match cannot be reused
to approve the new subject observation, even by editing human review fields.

Mapping views separately report whether each observation still equals the one
currently retained in its case. If either differs, `effective_state` is `stale`;
the original immutable decision is not rewritten. This means current retained
case evidence, **not a claim that the external register is globally current**.
Accepting stale or incomplete observations is blocked. The user must explicitly
replace/review after refresh. A changed candidate identity needs a separate
mapping and an explicit selection; the system never automatically merges it.

## API and UI integration

| Method | Path | Contract |
| --- | --- | --- |
| GET | `/v1/identity-mappings` | Required subject_case_id; cursor and limit at most 20. |
| POST | `/v1/identity-mappings` | Create unresolved proposal from two exact pointers. |
| GET | `/v1/identity-mappings/:id` | Latest or exact revision with current retained-evidence flags. |
| GET | `/v1/identity-mappings/:id/history` | Immutable revisions, before cursor, limit at most 20. |
| GET | `/v1/identity-mappings/:id/conflicts` | Visible competing accepted/disputed subjects, cursor and limit at most 20. |
| POST | `/v1/identity-mappings/:id/observations` | Explicit replacement; expected revision/hash; reset review. |
| POST | `/v1/identity-mappings/:id/review` | Accept/reject/dispute; expected revision/hash and reason. |
| GET | `/v1/identity-mapping-operations/:key` | Original actor/digest reconciliation. |
| POST | `/v1/workflows/:case_id/directory` | Refresh only the already-selected directory candidate IDs. |

The API composes `register_identity_mapping_routes` and
`register_workflow_identity_routes`. The application session exposes
`identity_mappings: IdentityMappingRepository` and
`workflow_directory: WorkflowDirectoryRepository`; public routes do not call
P05 private append methods. P01 exports `cpdi_contracts.identity_mapping`.

`IdentityWorkspace({initialCaseId})` supports `/identity?case_id=...`, selecting
source observations from the authorized case library, comparing provenance,
proposing, reviewing, conflict display and immutable history. It provides a
read-only mode, generation guards against late responses, exact readback/hash
validation and actor/tenant-scoped recovery markers. Markers store only action,
key and digest; private reasons/evidence and credentials are not persisted in
browser storage. The in-memory original command can be retried with the same
key after an uncertain transport outcome. Saved server records survive restart.

## Verification boundary

Focused isolated checks cover source provenance, blank/extra input denial,
immutable history/hash chain, restart, wrong expected hashes, idempotency,
tenant and reviewer denial, lifecycle restrictions, competing accepted subjects,
incomplete/stale evidence, explicit refresh/re-review and prevention of old
screening evidence reuse. API journeys exercise the actual authenticated routes
and persistence. Frontend tests verify source/tenant/hash binding, readback,
normalized retry intent, opaque recovery markers and known conflict handling.

These tests use isolated source observations. They do not constitute a real
customer adjudication, external source-access approval, or browser acceptance.
R010/S06 remain partial until those applicable integrated journeys are recorded.
