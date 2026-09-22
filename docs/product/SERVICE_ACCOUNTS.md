# Customer service accounts

R063/S36 now exposes scoped customer service accounts through the same `/v1` API, P05 tenant authorization, evidence readers and private workflow commands used by the UI. This is credential management for authorized customer systems. It does not implement a CRM connector, OAuth client-credentials provider, webhook delivery, private file ingestion, or per-case API grants.

## Permission and lifecycle contract

Only a current active organization manager with `service_account:manage` can manage these accounts. Workspace administrators receive that permission plus the existing engine's `api_client:create` and `api_client:revoke` checks. Migration `p05_0015` adds these three permissions only to exact existing workspace-administrator role assignments, preserves active flags and other grants, and adds metadata/operation tables. Previously released migration files are unchanged.

The selectable scopes are `catalog:read`, `entity:read`, `geography:read`, `search:read`, `case:read`, `case:create`, `case:write`, `report:read` and `report:create`. The manager must currently hold each requested scope. Case writes/creation and report access require case read; report creation also requires report read. The UI displays the effective set including these prerequisites before issuance. No account created here can manage credentials, memberships, identities, policies, review decisions, lifecycle restrictions or share links; it cannot run arbitrary queries or an agent.

Case/report scopes cover the accessible records in the current organization, not a selected case. Existing quarantine, lifecycle, retention and report authorization checks still apply. Issuance requires a name, a reason, and an expiry between one and 90 days. At most 50 active, unexpired managed accounts can exist per organization. Lists are bounded and paginated. Revocation is immediate for subsequent requests and is audited with a reason. Rotation is explicit: create a replacement, update the authorized system, verify it, then revoke the predecessor. There is no automatic rotation or secret redelivery.

## Existing authentication engine

Issuance calls the existing P05 `create_api_client` engine with an empty role list, then installs only the validated scopes in the same atomic transaction. The original token format, cryptographic token generator, peppered password verifier and bearer resolver remain authoritative. There is no second authentication protocol or duplicate plaintext token store.

Every managed bearer authentication additionally checks:

- the organization is active;
- the account and principal are active, unrevoked and within their expiry;
- its issuer remains an active manager of the same organization, with all originally granted scopes;
- an API manager's own credential remains active and unexpired;
- the account's principal remains an API client in the same tenant, its roles remain empty, and current permissions exactly equal the saved allowlisted scopes.

A scope/role mismatch fails closed and appears as `scope_drift` to administrators; revoke and reissue the account. Managed accounts cannot become credential managers even after permission drift. Customer membership changes require an existing `identity_membership` row; a service account has none and cannot be promoted through that endpoint. The issuer is not silently reassigned if they leave or lose authority; an authorized replacement administrator creates a new account and revokes the old one.

## API and browser behavior

| Method and route | Result |
| --- | --- |
| `GET /v1/service-accounts?limit=50&offset=0` | Managed accounts in the current tenant, no secrets |
| `GET /v1/service-accounts/{client_id}` | Exact current metadata and usable/blocked state |
| `POST /v1/service-accounts` | Typed receipt plus the bearer token only on the original successful issuance |
| `POST /v1/service-accounts/{client_id}/revoke` | Typed revocation receipt |
| `GET /v1/service-account-operations/{key}` | The issuing actor's committed receipt; never the secret |

Writes require an idempotency key. Replaying the identical create command returns its current account metadata with `replayed: true` and `bearer_token: null`; it never generates another token. Conflicting reuse fails. Receipts are tenant- and actor-bound. The browser retains only command key/hash/action in session storage, keeps the once-only secret in component memory, and requires validated scope plus exact metadata readback before clearing a pending command. The UI refuses credential mutations over HTTP. Customer session writes use the existing same-origin cookie and CSRF flow; the customer does not paste a bearer credential to log in.

When an issuance response is lost, recover the committed account metadata, revoke that account, and issue a replacement. Do not assume that a timeout means no credential was issued. A recovery lookup that finds no committed operation retains the pending marker; retry the original unchanged request. Recovery does not recreate form bodies or disclose lost secrets. Deterministic pre-commit validation/scope/capacity rejections allow correcting the request.

Secret-bearing and metadata responses use private `no-store` and `no-referrer` headers. Unknown or repeated query parameters are rejected. Logs and audit events contain metadata and request identifiers, never bearer secrets. The browser displays a secret only long enough for the administrator to copy it to the authorized system's secret manager; it is not written to local/session storage or used as the browser's login.

## Verification and limits

Isolated P05 tests exercise existing-engine authentication, exact scopes, one-time issuance, replay/receipt recovery, tenant and actor isolation, revocation, expiry, issuer disable/scope loss, principal disable, permission/role drift, and rejection of membership promotion. API tests exercise real middleware, bounded listings, read-only service use versus write/admin denial, revocation, invalid scopes/expiry, real Authlib-backed customer login cookies, CSRF/origin rejection, and log redaction. Browser tests exercise exact readback, secret-free pending metadata, retries without reissuing secrets, invalid-success/unknown-outcome recovery, tenant mismatches and HTTPS enforcement.

Tests use temporary state and isolated provider fixtures. They do not prove a live customer integration, identity-provider deployment, external delivery, scheduled rotation, individual credential quotas, or per-case scope isolation. No real customer credentials are printed or included in source control.
