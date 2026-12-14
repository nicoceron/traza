# Signed customer webhooks (R062)

The `/integrations` workspace manages case-scoped subscriptions, once-only signing secrets, delivery receipts, attempt history, revocation and bounded dead-letter redrive. A stored workflow revision enqueues an immutable thin event in the same P05 transaction. Rollback removes both; repeated publication of the same revision creates no duplicate subscription event. Existing revisions are not backfilled. Subscriptions do not read source systems or grant receiver access to case data.

## Runtime gate and operator configuration

Traza hosts a private receipt service at `https://traza.nicocerond.workers.dev/api/delivery/inbox`.
Production starts the Dagster delivery sensor. No case is enrolled by default.
A workspace administrator opens a saved workflow, chooses **Configurar entregas de este caso**,
names the subscription, selects saved revisions or significant watch changes, and explicitly
authorizes delivery. Revocation requires a reason and stops future attempts.
An in-flight request may finish. There is no history replay or delivery to an arbitrary URL.

The supervisor reads `TRAZA_RECEIVER_KEY` from the private host environment and derives the
vault key and per-subscription signing keys using distinct HMAC contexts. Keep the master
key identical on both hosts and the Worker. Back it up securely and migrate existing sealed
subscriptions before changing it. The API checks current workspace access, the subscription
and case scope, and checkpoints the claim before sending. The receiving Worker checks the
Standard Webhooks signature, timestamp, channel proof and elected writer. It conditionally
creates `delivery/receipts/<event-id>.json` with event ID, digest and time. Duplicate IDs
require identical bytes. An HTTP 200 confirms this receipt. It does not imply delivery to
another system. Acknowledged deliveries and attempts appear in **Integraciones y API**.

For a disposable acceptance run, issue an independent QA key as `TRAZA_RECEIVER_QA_KEY`
in the Worker and `TRAZA_RECEIVER_KEY` in the QA-only env file. Use an isolated
workspace admin and the real HTTPS browser flow in [delivery.mjs](../../scripts/e2e/delivery.mjs).
Pin the localhost certificate with `TRAZA_QA_SPKI`. Compare the event ID and payload digest
against the private `delivery/qa/` receipt. Remove the temporary Worker key after the run.
The separate QA namespace cannot acknowledge a production event.

### Additional operator-managed receivers

The generic runtime supports separately authorized destinations. Production exposes
only the Traza receiver. For other deployments, apply the following file contract.

P20 must receive both environment variables:

- `CPDI_WEBHOOK_ENDPOINTS_FILE`: absolute path to an operator-owned JSON file, at most 64 KiB, not group/other writable. It names exact HTTPS endpoints for each allowed tenant. At most 100 tenants and 100 endpoint keys per tenant are accepted.
- `CPDI_WEBHOOK_VAULT_KEY_FILE`: absolute path to a UTF-8 Fernet key file outside the checkout. P02 `read_secret_file(..., production=True)` enforces its existing private-file and symlink policy. Generate a random Fernet key with the cryptography library into this mounted secret file, never a repository file or terminal output. Preserve this key with the encrypted database backup.

Example configuration shape (illustrative, not an enabled receiver):

```json
{"version":1,"tenants":{"YOUR_TENANT_ID":{"approved_receiver":"https://YOUR_APPROVED_RECEIVER.example/events"}}}
```

Both variables absent means delivery disabled. Partial, unsafe or malformed configuration fails startup. The configuration endpoint returns only approved endpoint keys and hostnames for the authenticated tenant. Users select these keys and cannot supply arbitrary URLs or headers. Removing/changing a configured endpoint causes subsequent dispatch to fail closed. To change an endpoint or signing key, revoke and recreate the subscription. Vault-key replacement does not transparently rotate retained ciphertext; restore the original key or revoke/recreate subscriptions as part of a planned rotation. A lost once-only response can be reconciled using the actor-bound operation receipt, but cannot reveal its secret again.

Mount the same allowlist/vault in both public API and private API listener processes. P21 needs only its existing signed internal callback configuration, pointing at the private listener; it does not receive customer signing secrets. Preserve the existing single P05 writer serialization and shared database configuration. The additive network capability is declared in P20's package manifest and [WEBHOOK_NETWORK_CONTRACT.md](WEBHOOK_NETWORK_CONTRACT.md).

## Enabling and bounded operation

1. Have an authorized receiver implement verification and durable deduplication, approve its exact HTTPS URL for the intended tenant, and install the runtime files above.
2. Restart the API processes with migration `p05_0016__customer_webhooks.sql` applied by the normal P05 initializer. The migration grants `webhook:manage` only to existing exact `workspace_admin` roles; reviewers receive none. Existing internal-service permissions refresh through trusted registration.
3. In `/integrations`, consult configuration, create one subscription for a case, and transfer its once-only `whsec_` secret into the receiver's secret manager. Secret creation requires HTTPS in the browser. Enable `webhook_delivery_sensor` in the existing Dagster deployment only when receiver delivery is authorized. It is stopped by default.
4. Save one new case revision. Inspect the pending delivery and then the Dagster sensor tick. A tick polls at most 10 opaque tickets and preserves its cursor. Each `webhook_delivery_job` processes one ticket through the signed private API. A single controlled run can use `ops.deliver_webhook.config` with the exact `delivery_id` and next due `attempt` from the private scheduler response; do not synthesize identities or tenant overrides.
5. Confirm the stored attempt receipt and the receiver's independently persisted matching `webhook-id`. A 2xx receipt proves HTTP acceptance only. It does not prove final processing of the receiver's business operation.
6. Stop the sensor or revoke the subscription to end the exercise. Revocation cancels pending messages. An already transmitted request cannot be recalled; a late successful response is preserved as delivered with `WEBHOOK_REVOKED_AFTER_SEND` instead of falsely reporting no send.

Per subscription: at most ten active subscriptions per case, at most 1,000 pending/sending messages. A full queue rejects the case revision transaction with `WEBHOOK_BACKPRESSURE`; no silent event loss is allowed. Ordinary delivery reads and lists exclude restricted, expired-retention and quarantined cases. Minimal subscription administration metadata remains available so authorized managers can revoke a subscription after case restriction.

A delivery uses a 60-second P05 lease and a 15-second total outbound deadline. Each cycle has five attempts with delays of 60, 300, 1,800 and 7,200 seconds; a manager can authorize at most two additional cycles with an audited reason. Maximum lifetime attempts: 15. Retries preserve exact event bytes and event ID and refresh the signature timestamp. Interrupted sends become `unknown` attempts; the final expired lease becomes a dead letter rather than an invented failure or success. The Dagster orchestration transport itself allows at most three persisted run attempts for one logical ticket; if those fail before reaching P05, inspect the private listener and deliberately rerun that same ticket after repair. This does not imply an external receiver attempt occurred.

## Receiver protocol and integrity

Payload shape:

```json
{"type":"case.revision.changed","timestamp":"2026-09-22T12:00:00Z","data":{"case_id":"case_identifier","revision":2,"sha256":"revision_digest"}}
```

The receiver must follow [Standard Webhooks](https://github.com/standard-webhooks/standard-webhooks/blob/main/spec/standard-webhooks.md): verify HMAC-SHA256 over the exact received bytes `webhook-id + "." + webhook-timestamp + "." + body`, using the base64-decoded `whsec_` secret, and compare signatures in constant time. Validate timestamp freshness (for example, five minutes) before accepting; timestamps are regenerated on retries. Persist the event ID atomically with business effects, returning success for previously committed IDs. Deduplicate independently per subscription/receiver context; two subscriptions to the same case share the revision's event ID. Do not use an in-memory-only dedupe set in a production receiver.

P20 verifies DNS addresses are all globally routable, pins the actual connection address while retaining TLS hostname validation, disables redirects/proxies and bounds body/response sizes. P05 rechecks creator activity, permissions, API-client expiry, tenant activity and case visibility at enqueue, claim, pre-send and completion. Presend validation also binds the exact payload hash and identifiers to the immutable work revision. These checks prevent queued authority from outliving revocation; they cannot recall bytes already in transit.

The audit/attempt log stores only status, safe error codes and a bounded response digest. It never stores receiver response bodies, plaintext signing secrets, source evidence or callback authorization headers. Fernet encryption follows the [cryptography documentation](https://cryptography.io/en/latest/fernet/); the separately mounted vault key is essential to confidentiality and recovery.

Subscriptions may explicitly opt into `watch.change.detected` for meaningful
watch occurrences. Existing subscriptions retain `case.revision.changed`.
See [WATCH_CHANGE_WEBHOOKS.md](WATCH_CHANGE_WEBHOOKS.md) for exact immutable
change/version/hash binding, transaction ownership and per-change delivery reads.
