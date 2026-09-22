# Evidence-bound product feedback

R078 provides private reports of wrong subjects, wrong meanings, missing sources,
and irrelevant results. The evidence tab of a saved case lets a case writer select
an exact retained observation, explain the problem, and describe the expected
result. A missing-source report references the existing observation whose coverage
is insufficient; it does not invent the missing source's contents.

P01 `feedback` defines the additive `product-feedback/1` contract. P05 alone stores
append-only feedback revisions, actor-bound idempotency receipts and audit events
in migration `p05_0018`. P20 exposes `/v1/feedback`, exact reads, bounded case lists,
history, triage and operation recovery. These modules extend the frozen R1 surface
without changing existing case hashes, source snapshots or published mappings.

Every submission binds case ID, historical case revision and hash, evidence ID
and hash. The server resolves those references from retained work and rejects
mismatches. Reads, lists, historical reads and replay recheck case visibility and
lifecycle restrictions. Other tenants cannot discover the feedback. Text is not
included in audit metadata or shared public retrieval caches.

Case writers can submit; principals with `quality:review` and access to the case
can move feedback between pending, in review, resolved and declined, with a reason.
An optimistic revision prevents overwriting another review. Resolved means the
feedback was attended to; the record itself performs no source correction,
canonical merge, subject approval, policy change or business decision. Any such
action uses its own separately authorized workflow.

The browser verifies tenant, complete record hash, command scope and exact
immutable readback. It stores only an actor/tenant-scoped operation key, request
digest and action in session storage. A lost response remains uncertain until
recovery; a different command cannot reuse the pending intention. Feedback text
stays in memory until sent, with an unsaved-text warning on page exit. Recovery
reconstructs the original submit or triage command from the immutable response and
checks its digest; a hash-valid receipt for a different intention is rejected.
While the panel remains mounted, an uncertain save offers an explicit retry with
the original in-memory command and idempotency key. The case workspace blocks
case/revision replacement and section changes while feedback text, an operation,
or a save is pending; finish or discard unsent text before navigating there.
Global in-app route changes also use the installed TanStack Router `useBlocker`
resolver, with an accessible dialog offering remain or explicitly discard text and
leave. Navigation waits while a request is in flight. Leaving after an uncertain
response preserves the operation marker; it does not cancel or confirm a save.
The router also enables the browser's native page-exit warning while feedback is
unsent, running or uncertain. Leaving or reloading discards the private draft body
and in-memory retry command. Afterwards, the operation marker can recover a
committed receipt, but cannot reconstruct an uncommitted private command. No
outbound support message is sent and no third party receives private case contents.

Automated checks use isolated temporary records. They cover restart, replay,
changed-intention rejection, exact evidence binding, viewer/analyst restrictions,
cross-tenant denial, lifecycle restriction, immutable history, audit integrity,
server route authorization, permission-revoked replay denial, and browser-client
interrupted-save recovery including unrelated same-actor receipt rejection.
Router guard wiring, remain/discard actions and preservation of the uncertain
operation marker have focused component regression coverage. Interactive browser
acceptance remains a separate check. These automated checks do not establish
customer usefulness or a representative relevance benchmark. Those
remain participant-based acceptance work under R078/C136.
