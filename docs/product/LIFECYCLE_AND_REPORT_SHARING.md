# Private lifecycle and managed report sharing

This implements an access-control and retention-planning foundation for R032 and managed, exact-version report links for R053. It does not claim physical deletion, verified recipient identity, or recall of downloaded copies. Retained comparison and server-rendered selected-field derivatives are specified in [RETAINED_REPORT_VIEWS.md](RETAINED_REPORT_VIEWS.md).

## Retention and offboarding

Authorized workspace administrators and reviewers can set a case's access to active or restricted, set an explicit retention deadline, and create or release reasoned preservation holds. Commands use an optimistic lifecycle version independent of the retained case revision, an actor-bound idempotency record, and immutable audit events. Repeating the same command returns the recorded result; conflicting reuse fails. A hold preserves evidence but never grants permission to read it.

Ordinary case/report readers and lists exclude restricted cases, elapsed retention deadlines, offboarded tenants, and existing quarantined cases. Lifecycle administrators may still read the lifecycle record and retention plan for a restricted case. Quarantine remains an independent correction/isolation mechanism; lifecycle commands do not erase quarantine or use it as a deletion mechanism.

The retention plan records case version, blockers, report object owners/keys/hashes/sizes, retained record counts, remaining work, and a canonical SHA-256. A deadline must have elapsed, case access must be restricted, and active holds must be absent before the plan is eligible for human review. At most 200 retained reports are inventoried per request; a larger set adds an explicit blocking incomplete-inventory warning. Hold responses include every active hold (maximum 50) and recent released history, up to 200 records, with an explicit truncation flag.

**The general case-evidence purge is not enabled.** Tenant document removal and
[private-list entry removal](PRIVATE_LIST_ENTRY_RETENTION.md) have separate,
bounded contracts; neither implements general case/report or backup destruction. P03 currently owns retained objects but exposes only staging deletion. Final deletion therefore still needs a P03 retained-object purge contract and receipts; an approved P05 path for immutable private evidence with minimal audit retention; and verification of derived indexes, caches, backups, and restore behavior. A retention-plan response is not a deletion receipt. No lifecycle implementation test deletes actual runtime or user evidence.

Organization offboarding requires `membership:manage`, the exact current tenant identifier, and a reason. It marks the tenant offboarded and revokes customer sessions, API clients, outstanding invitations, and report links atomically. Evidence, holds, and audit records remain. This is an explicit organization closure, not a data purge. If the response is lost, the actor's access may already be revoked; operator verification is required instead of assuming the close failed.

## Report-link authority

A share is bound to one tenant, case, retained case revision, report ID, report-state version, allowed artifact kinds, content digests, sizes, creator, audience, rationale, and expiry. Supported artifacts are retained PDF (maximum 25 MB) and HTML (maximum 2 MB). Input JSON and evidence JSON are not allowed.

The creator must explicitly acknowledge sharing the **entire selected artifact**, including all its visible private notes and evidence. The artifact can be an original or an already generated selected-field derivative; a link applies no additional redaction. The UI reads the exact retained input and report version before the acknowledgement. A derivative additionally requires its exact immutable lineage receipt hash, and the recipient view labels it as an extract with the selected-group count and provenance hashes. Historical original-share commands retain their original request hashes when the new optional review fields are absent. A link grants access to its bearer; the audience label is an authorization rationale, not proof of recipient identity. Audit events identify external access as an unidentified capability holder.

The original link expires within 1–168 hours and can be revoked at any time. Every exchange and artifact access rechecks tenant status, case restrictions/deadlines, quarantine, creator permissions and API-client revocation, the frozen report binding, and artifact metadata. Bytes are read with a strict bound, verified against the retained hash and size, and authorization is checked again before delivery. Changing report version invalidates an existing grant instead of silently changing its contents.

## Browser transport

The once-only secret appears as `/shared#share=<secret>`. Fragments are not sent to the server. The browser clears the fragment before exchanging it, then an explicit user action POSTs the secret in JSON to `/v1/shared/exchange` through the same-origin BFF. The endpoint requires the exact configured HTTPS public origin. It issues a separate Secure, HttpOnly, SameSite=Lax, host-only `__Host-cpdi-share` cookie for at most 10 minutes, bounded by the link expiry.

That cookie authorizes only `/v1/shared/session`, `/v1/shared/artifacts/{pdf|html}`, and `/v1/shared/close`. It does not authorize private cases or any customer account. The BFF strips customer/operator credentials from the shared route family and never inherits its bearer authority. The public response contains only the chosen display title, revision/version, permitted artifact metadata, expiry, and offline-copy notice. Downloads are attachments with `no-store`, `no-referrer`, `nosniff`, and an HTML sandbox policy. Only hashes of link and session secrets are persisted.

Sharing is disabled without the configured customer HTTPS public origin. This currently uses the same trusted `customer_identity` configuration as customer login. It does not invent a local identity provider, publish bootstrap credentials, or silently fall back to insecure cookies. Live provider/public-origin acceptance remains an operational prerequisite.

## Retry and recovery

The browser retains only a command key, path, and request hash in session storage, scoped to tenant and actor; private form bodies and link secrets remain in memory. It clears the pending marker only after validating the response scope and reopening the exact lifecycle/share record. An uncertain response blocks a different command.

`GET /v1/lifecycle/operations/{key}` returns only a committed result belonging to the current actor and tenant, subject to the command's current permission. It never returns a share secret. Recovery reopens the recorded command's case or exact share, even if the user is viewing a different case. A missing result leaves the pending marker in place. `GET /v1/lifecycle/shares/{share_id}` makes share readback independent of list pagination. If a create-share response is lost, recover the committed share metadata, revoke it, then issue another link; the old secret cannot be recovered.

The capability session index is migration `p05_0013`. Exchange removes at most 100 expired or revoked opaque session verifiers for its own share and permits at most 50 currently active sessions. This is disposable security-session cleanup, not evidence deletion; grant and immutable access audit records remain. Migration `p05_0012` adds only new privileges to exact existing reviewer/workspace-admin roles, preserving active/revoked flags and unrelated grants. Previously applied migration checksums are not changed.

## Validation

Isolated P05 tests cover holds, optimistic conflicts, replay, tenant boundaries, retained evidence, expiry, case restriction, offboarding, creator disabling, pinned artifact changes, hash-only secret storage, session cleanup with preserved audit, and additive role migration. API tests exercise actual middleware, origin rejection, HttpOnly scoped cookies, private-route denial, allowed artifact selection, verified downloads, revocation, and analyst denial. Browser helper tests cover fragment handling, HTTPS-only exchange, strict public schemas, digest failures, lost-response retry, invalid-success responses, exact old-share readback, and actor-bound recovery.

These tests use temporary databases and explicitly isolated report bytes. They do not prove production deployment, a real external recipient, a live identity-provider session, or evidence destruction.
