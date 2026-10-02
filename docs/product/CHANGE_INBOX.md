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

The dedicated S31 detail address is `/w/{workspace_id}/changes/{change_id}`.
Home and the change inbox link to this address; `/work?tab=changes` returns
directly to the inbox. Only opaque identifiers enter the URL. The current session
must match the URL workspace before any change request. The page resolves current
authorized state and verifies its exact immutable version and case binding before
showing evidence. Unknown, foreign and restricted changes share the unavailable
state; authentication, permission and service/integrity failures are distinct from
a genuine empty inbox. Revocation discovered during a history read clears current
and historical content as well as the earlier success notice.

The detail page owns assignment, acknowledgement and reopening; the inbox no
longer duplicates that editor. It reuses the existing actor-bound command marker
and operation readback. A lost response survives reload without storing private
form text. An in-memory same-intent retry remains available until reload; after
reload the retained operation key supports authorized reconciliation. No new
command replaces an uncertain command. A session change cannot clear its marker
or publish a late response. The route focuses its heading region after navigation
and provides native keyboard links, controls and bounded evidence rendering.

Actual isolated API/P05/gateway acceptance covered direct URL sign-in, lost
acknowledgement response, reload and recovery, reopening, exact historical
readback, keyboard inbox/detail navigation, wrong-workspace refusal before any
change request, genuine missing state, current actor revocation, case restriction
and signout clearing. The observed mobile viewport and document width were both
375px. Receipts and screenshots are under
`artifacts/completion-20261002/change-detail-ui/`; the disposable database,
credentials, certificates, servers and browser tab were removed after acceptance.

The remaining R061/S31 delivery gap is larger than routing. The current
[webhook contract](CUSTOMER_WEBHOOKS.md) emits `case.revision.changed`, while a
meaningful watch change and its immutable review version are separate records.
A bounded next slice should bind detected/recurred change IDs, versions and
hashes to the existing P05 outbox in the same transaction, retain unchanged-data
suppression, and expose exact authorized attempt/delivery receipts in this view.
It must reuse current subscription, expiry/revocation, signing and retry owners,
without treating internal acknowledgement or an HTTP 2xx as customer processing.
Then the [scheduled-work acceptance](SCHEDULED_WORK.md) requires one genuine
scheduled source change and an authorized receiver's independently persisted
matching event. An isolated browser fixture does not establish that acceptance.
