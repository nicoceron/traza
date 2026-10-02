# Meaningful watch-change deliveries (R061, R062, C129, S31, S36)

An explicitly selected `watch.change.detected` subscription connects a meaningful
watch occurrence to the existing P05 webhook outbox. The default remains
`case.revision.changed`: existing subscriptions still receive future saved case
revisions, and their create-operation hashes and event IDs are unchanged. No
subscription is silently expanded and no historical event is backfilled.

The existing comparison owner decides meaning. New detected changes and automatic
recurrences of acknowledged changes enqueue; unchanged refreshes, unknown-only
absence, manual acknowledgement, reassignment and manual reopen do not. Positive
changes can still be meaningful within incomplete coverage; incomplete coverage
never proves a removal. Existing generic case-revision notifications retain their
own independent semantics.

P05 records immutable change history, usage, watch completion and the outbox within
the same transaction. `p05_0035` only adds an immutable binding from an existing
outbox delivery to the exact tenant/change/version retained by `p05_0032`. It does
not rewrite old payloads, receipts, hashes, queues, indexes or migration files.
Backpressure or failure to save the binding rolls back the whole command rather
than silently dropping an alert. The existing ten subscriptions per case and
1,000 pending/sending messages per subscription apply across event types.

The canonical signed body has `type`, the retained history `timestamp`, and `data`:

- `case_id`, `watch_id`, `change_id`, and immutable change `version`;
- `change_sha256` and `history_sha256` for the retained change and history entry;
- `reason`, either `detected` or `recurred`;
- `before_revision` and `after_revision` of the case.

There are no names, notes, source evidence, review text, secrets or receiver URLs
in that body. The event ID hashes event type, tenant, change, version and history
hash; subscriptions for that occurrence share an event ID but have independent
signing keys and delivery receipts. Retry/redrive preserves exact bytes and event
ID while the signature timestamp changes. Receivers must still deduplicate within
the subscription context before committing effects.

Before claiming and again immediately before transmission, P05 rehydrates the
exact immutable history version and compares the entire canonical body, event ID,
case revision, tenant and payload hash. It never substitutes the current change
head. Current tenant, creator, subscription and case authority checks still apply
at enqueue, claim, presend and completion. Lease fencing, retries and network
controls remain owned by the existing P05/P20/P21 path; see
[CUSTOMER_WEBHOOKS.md](CUSTOMER_WEBHOOKS.md) and
[WEBHOOK_NETWORK_CONTRACT.md](WEBHOOK_NETWORK_CONTRACT.md).

`GET /v1/webhooks/changes/{identity}/deliveries` is a bounded current-authorized
read, including an empty or later page. It requires `webhook:manage` and current
case access. Results bind each receipt to its occurrence and expose no secret.
The change detail UI distinguishes no visible receipts, missing permission,
loading and failure. Inspecting attempts verifies the exact retained version and
message hash first. HTTP acceptance means the receiver accepted that request; it
does not prove processing, reading or acknowledgement. The internal review
receipt remains a different fact.

Integration and change-detail components remount for tenant, actor, credential or
expiry changes. Pending browser markers contain only an opaque command key,
action, identifier and request digest. Late replies cannot clear a replacement
marker or publish data into another session. Permission denial retains an
uncertain command; a narrow pre-admission refusal clears only after an authorized
`WEBHOOK_OPERATION_NOT_FOUND` HTTP404 read. A generic404 can mean hidden case
access and retains the marker. Once-issued signing secrets remain memory-only.

Verification uses real SQLite/API state, preserved legacy migrations, exact
history and signature reconstruction, mock HTTP retry responses, revocation,
rollback and recovery tests. Isolated browser checks exercise the actual built
UI, gateway and API. No live receiver was configured or contacted for this slice;
no customer delivery acceptance or enabled production scheduler is claimed.
Authorized receiver provisioning and a live scheduled delivery/acknowledgement
journey remain separate acceptance work.
