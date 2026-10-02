# Automatic source quarantine

This bounded C128/R071 implementation covers the SECOP buyer-discovery adapter's
required metadata schema. It does not claim general drift detection for every
source or infer changed meaning from dates, row counts or source availability.

## Detection and ownership

The existing P22 buyer producer validates the declared columns of its three
code-reviewed SECOP projections before and after acquisition. Only its typed
`BUYER_SCHEMA_CHANGED` result, obtained from verified HTTP 200 JSON metadata for
the expected dataset, produces an incident. Transport failures, access pages,
invalid customer inputs, changing publication revisions, row limits and generic
validation errors do not trigger this transition. P09 remains the schema owner.

P22 binds each observation to the exact dataset, adapter version, expected schema,
observed schema and response digest. The capability is code-owned
`buyer_discovery`; publisher content cannot nominate another capability. No
query text, names, tenant context, metadata body or source row is recorded in the
incident. P05 persists immutable, hash-verified incidents and observations in the
application database under the registered local `source-monitor` service.
Customer routes cannot record incidents. Each serving check verifies resolution
content and its linked privileged restore decision before excluding any incident;
a malformed resolution cannot silently reopen service. Repeated observations of an unresolved
failure share one incident; replay of a producer observation is idempotent.

The serving gate combines unresolved incidents with existing operator decisions
and meaning reviews. A failure closes only buyer discovery. Existing case and
report artifacts remain readable and unchanged. Reads check this gate at entry
and again before accepting a successful result, so an incident detected by a
concurrent request cannot be hidden by an earlier cache hit. Failure to persist
the incident still fails the detecting request; it never turns drift into a
successful or stale response.

## Explicit restoration

The existing `source:operate` restore action remains the only way to reopen the
capability. The server snapshots unresolved incident identities, revalidates
their exact source schemas through bounded P07 metadata requests, then commits
the decision and resolutions atomically. The commit checks that the same incident
set remains current and that each proof matches its dataset, adapter version and
expected schema. A concurrent incident, stale proof, continuing schema mismatch,
transport failure or rejected meaning contract prevents restoration. Revalidation
never serves data, alters an accepted index, or automatically restores service.
Existing manual withdrawal remains effective until an explicit allowed restore.

A restore probe has a 45-second deadline, at most three declared dataset metadata
reads and a two-MiB response bound per source, under the normal host retry policy.
It uses the buyer cache's normal daily-attempt, cooldown and storage-reservation
admission; metadata probes are not presented as successful data refreshes. The
proof expires after five minutes and must retain the deployed adapter version and
expected schema. An adapter version or reviewed schema change needs a separately
reviewed recovery path rather than accepting an old incident against new meaning.

Resolution records retain the privileged actor, human rationale, decision hash
and probe evidence. Old incidents and evidence are never deleted. A later
recurrence after restoration creates a new incident rather than reopening an old
immutable record or being hidden by historical deduplication. Verification is
bounded to 20 active incidents and 1,000 historical resolutions. Exceeding those
bounds fails closed and requires an explicit reviewed archival/checkpoint design;
this release never silently discards old incidents or skips their verification.

## Acceptance boundary

Tests must cover real producer detection using isolated transport fixtures,
correct dataset binding, transport/schema distinction, duplicate and replay
observations, concurrent incidents during restore, restart persistence, denied
customer mutation, explicit privileged restore, tampered rows/proofs, an
in-flight result blocked at return, unaffected capabilities and immutable old
case/report bytes. No live source operation is authorized by these tests.

Other producers, geo layers and field-meaning changes retain their existing
fail-closed read checks and manual operations. Extending automatic detection
requires a separately reviewed typed trigger and corresponding source proof.
