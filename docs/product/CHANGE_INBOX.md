# Retained change review

R061/C129/S31 use the existing P05 watch-change owner and repeated-work command
receipts. The Changes tab in `/work` filters by open/acknowledged state, current
snapshot owner and case identifier before applying its page limit. Home asks for
the latest five open changes directly; it no longer filters the first fifty IDs.

Each inbox query fixes a high-water event sequence. Subsequent pages select the
latest retained change version at that cut, ordered by retained activity, newest
first. A concurrent acknowledgement, reassignment or recurrence cannot move or
duplicate an item across those pages. A fresh query observes new activity. Cursors
bind tenant, actor and every filter. They confer no authority: every page and
historical version requires current case visibility and permissions. Opening an
item fetches its current version for optimistic editing, independently of the list
snapshot. Old ID cursors from the earlier listing format are rejected; refresh
the inbox after deployment.

Additive migration `p05_0032` retains the known current snapshot of each legacy
change, explicitly labelled `legacy_baseline`. Its historical author and recording
time are unknown. Existing acknowledgement details remain visible as part of that
snapshot; earlier versions are not reconstructed from incomplete audit metadata.
The original tables, migration hashes and command receipts remain unchanged.

Every new detection, manual review/assignment/reopen, and automatic recurrence
appends an immutable version in the same transaction as current change state,
audit and command completion. Unique tenant/change/version and immutable SQL
triggers prevent rewrites. A reviewed recurrence clears current acknowledgement
while preserving the prior receipt in history. Same-key command replay returns
the original result without adding another event; the existing private operation
receipt supports uncertain-response recovery.

`GET /v1/changes/{id}/history` returns bounded compact entries. Each entry binds
the exact retained change hash, actor, event, version and review receipt.
`GET /v1/changes/{id}/history/{version}` returns that exact immutable snapshot.
The client checks tenant/case/change/version and both hashes before displaying
historical evidence. History is private, uncached and read-only; new API routes
are allowed only through the private gateway. Session changes unmount retained
views and late responses cannot replace another selection. No private history
is written to browser storage.

The existing bulk owner-assignment panel also discards its reviewed preview when
it hands a confirmed command to durable recovery. An explicit precommit refusal
plus authorized missing receipt therefore requires a fresh preview. Uncertain
outcomes keep the original command and key.

Isolated tests cover recurrence/acknowledgement history, restart, idempotent
replay, filtered snapshot pagination during edits, current revocation and case
restrictions, corrupt hashes, additive legacy migration and atomic rollback on
history/audit/receipt failure. These tests do not establish customer delivery,
continuous scheduling, production deployment or customer usefulness acceptance.

The isolated actual API/P05/gateway browser journey confirmed stale bulk-preview
invalidation, acknowledgement, reopening, exact historical evidence readback and
reload/reauthentication. After reusing the existing bounded JSON style, the
observed mobile viewport and document width were both 375px. No customer or
production records were used. Secret-free receipts are retained under
`artifacts/completion-20261002/change-inbox-ui/`.
