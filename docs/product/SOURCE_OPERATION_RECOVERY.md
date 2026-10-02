# Source-operation browser recovery

Capability and meaning decisions already use immutable P05 decisions and
actor/tenant-bound `source_operation_receipt` rows in the same transaction.
The browser retains only the command key, digest, subject and action under its
existing actor-scoped marker. It must not infer a failed original write from
authentication or permission loss during a retry.

A current response can clear only the exact marker captured for that command:
actor storage scope, key, digest, subject and action must all still match. Success
requires the decision hash, actor and subject binding plus exact readback.
Explicit recovery verifies the existing authorized receipt route for the same key
and digest. No lookup returning 404, denied read, hash mismatch or lost response
clears an uncertain marker. No new P05 table or backend authority is introduced.

The first request for a freshly generated key may release its own marker after a
closed, typed validation/conflict refusal. A refusal while retrying an already
pending command always preserves it: the earlier request may have committed or
still be running. Authentication, permission, network and unknown/server failures
always preserve pending recovery. A source schema probe's explicit terminal
refusal remains correctable only for a first attempt, not an uncertain retry.

Source and meaning editors bind their lifetime to tenant, actor and credential.
Removal invalidates that lifetime during layout cleanup, before late promise
continuations can update another editor. They check it before and after hashing, request delivery, hash
verification and readback. An obsolete editor cannot start a request under a
replacement cookie or clear recovery for a newer session. An already-sent command
remains recoverable. Neither disconnect nor a source read failure proves whether
that command committed.

Acceptance exercises the actual exported clients with delayed responses, changed
markers, current access denial, a lost accepted response and authorized recovery.
It also covers an editor change during hashing and delayed exact readback. These
client checks do not replace current P05 permission and receipt binding on every
server request.

Local validation: 70 targeted client tests, TypeScript checking and production web
build passed. Delayed and denied transports are controlled test responses through
the real exported clients; this slice makes no new live or backend acceptance claim.
