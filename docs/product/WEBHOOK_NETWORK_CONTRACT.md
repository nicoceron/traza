# Customer webhook delivery boundary (R062, additive)

This contract extends P20's declared network capability without changing frozen
R1 interfaces. P20 may send POST requests only through `WebhookSender` to exact
HTTPS endpoints approved by the operator for the subscription's tenant. P21
continues to contact only the signed internal API; P05 never performs networking.
P05's workflow revision transaction creates thin, immutable outbox messages.

Endpoints require DNS names, HTTPS port 443, no credentials/query/fragment and
an exact operator allowlist match. Every attempt resolves all addresses, rejects
any non-global/special address, then connects to one approved IP while preserving
Host and TLS hostname verification using HTTPX's documented `sni_hostname`.
No redirects, environment proxies, HTTP/2 connection coalescing, arbitrary headers,
provider response bodies or source evidence are accepted. Limits: 16 KiB request,
4 KiB response, 15 seconds total attempt, five automatic attempts. Dead letters
permit at most two explicit redrive cycles, with the same event ID and payload.
Only current active tenant, subscription creator and case permissions authorize
an attempt. Revocation is checked at enqueue, claim and immediately before send;
already transmitted requests cannot be recalled. Post-send checks affect the
receipt and all subsequent work, never invent non-delivery of transmitted bytes.

Signing follows Standard Webhooks HMAC-SHA256: `webhook-id`,
`webhook-timestamp`, `webhook-signature`; exact bytes signed as
`id.timestamp.body`. Each subscription receives an independent random 32-byte
`whsec_` key. The database stores only its Fernet ciphertext; the independently
mounted vault key is required to dispatch. Secrets are excluded from receipts,
audit fields, URLs, run tags and logs. Receivers must verify raw bytes, timestamp
freshness and persistently deduplicate event IDs before committing effects.

Sources read before implementation:
- https://github.com/standard-webhooks/standard-webhooks/blob/main/spec/standard-webhooks.md
- https://www.python-httpx.org/advanced/extensions/#sni_hostname
- https://www.python-httpx.org/advanced/timeouts/
- https://cryptography.io/en/latest/fernet/
