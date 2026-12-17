# Customer identity and workspace membership

This implements the account and membership boundary in R001, R002, R008 and
R076. The customer authenticates with an explicitly configured OpenID Connect
provider. Existing API credentials remain an operator/service-account interface;
they are not required from a customer.

## Protocol and deployment

The integration uses [Authlib's Starlette OIDC client](https://docs.authlib.org/en/stable/oauth2/client/web/starlette.html)
and its authorization-code exchange, JWK signature verification, issuer/audience
and time validation. Login requires S256 PKCE and a verified nonce. Membership
acceptance also requires the ID token's `email_verified` claim to be the boolean
`true` and its email to match the invitation. No application endpoint accepts
an unverified ID token, customer-supplied identity claim, role claim or tenant
claim as authority.

Before redirecting or exchanging a code, the adapter validates the exact issuer
and the authorization, token and JWK endpoint URLs against the
[OIDC Discovery TLS requirements](https://openid.net/specs/openid-connect-discovery-1_0.html#ProviderMetadata).
Missing, insecure, credential-bearing or malformed endpoints fail closed before
the confidential exchange. The registered callback path is exactly
`/v1/auth/callback`. Invitation tokens are bounded URL-safe values before they
can enter the temporary signed OAuth cookie.

Configure these deployment inputs together:

- `CPDI_OIDC_ISSUER`: exact HTTPS issuer from the provider.
- `CPDI_OIDC_CLIENT_ID`: registered confidential client.
- `CPDI_OIDC_CLIENT_SECRET_FILE`: private absolute path to its secret.
- `CPDI_OIDC_COOKIE_SECRET_FILE`: private absolute path to a random signing
  secret of at least 32 characters; persistent across replicas/restarts.
- `CPDI_CUSTOMER_PUBLIC_ORIGIN`: exact HTTPS web origin without a trailing slash.

Register `${CPDI_CUSTOMER_PUBLIC_ORIGIN}/v1/auth/callback` at the provider.
The public origin must also be in the API's configured origin allowlist. The
same-origin web proxy forwards the callback without exposing upstream addresses.
Do not disable TLS verification or use an HTTP production callback. With no
configuration, `/v1/auth/config` returns `enabled: false`, and login is explicitly
unavailable. Partial configuration fails startup. This does not silently fall
back to an administrator account or a simulated provider.

## Self-service subscription

At `/suscripcion` the customer accepts the terms and starts a Google login.
The server chooses a new tenant and administrator on the first verified login,
or selects the workspace already owned by that issuer and subject. An invitation
and a signup request are mutually exclusive. An email or shared domain never
confers administrator privileges. Existing provisioned tenants stay managed.

The tenant has a random external customer reference, stable across sign-ins.
The billing owner is immutable through member administration. Only that owner
can start the hosted checkout or portal. The server confirms both checkout and
renewal capabilities with Polar before offering a sale. Checkout creation
validates the product, amount (9,900 USD cents), account and external reference
before returning the provider URL. An open checkout is reused on retry. An
ambiguous create is held for two minutes before allowing a new attempt.

Payment redirects are advisory. Only an active, unexpired subscription to the
configured monthly product grants write access. Customer state is read from
Polar and cached for at most 60 seconds, bounded by the subscription end.
A signed event invalidates this cache, so delayed or duplicate deliveries cannot
re-grant access. The owner can request cancellation and invoices through the
customer portal. Ending renewal preserves access through the paid period.
Without an active plan the workspace remains readable. Session termination and
member administration remain available. Workspace creation is separate from
paying for a subscription.

## Membership lifecycle

A platform operator with `organization:create` creates a workspace and its
first `workspace_admin` invitation through `POST /v1/identity/organizations`.
The Team screen exposes the same operation to an authenticated operator. Only
a platform administrator may issue the dedicated, expiring
`organization_provisioner` role. It cannot be combined with other roles.
The local demo can create a seven-day credential with `--with-provisioner`.
Outside loopback the setup form requires HTTPS and enabled customer login.
If the initial link is lost, the same operator can explicitly replace the single
outstanding first invitation for that workspace and email with
`replace_pending=true`. Revocation and reissue commit together and the operation
is unavailable once any membership exists. Recover invitations before retiring
the original operator credential.
The invitation administrator then signs in with their own provider account.
Workspace administrators manage invitations and memberships in the customer UI.
The four customer roles are workspace administrator, analyst, reviewer and
viewer. Workspace administrators have ordinary analyst capabilities plus
`membership:manage`; they do not receive `*`, source-steward permissions or
permission to create other organizations.

Invitations expire after at most seven days (the UI issues 72-hour invitations).
The token is returned once, kept only as a hash in P05, and carried in the
invitation link fragment. The UI removes that fragment on opening and transmits
the token only in the same-origin login POST. No email is sent by this adapter.
An administrator shares the generated link using their authorized channel.
Pending invitations can be revoked. Duplicate pending invitations for the same
workspace/email are rejected; if the one-time response is lost, revoke that
invitation and issue another. Accepted invitations cannot be reused.

Membership binds `(tenant, issuer, subject)`. Email alone never links a new
provider subject to an existing membership. An account with several memberships
must explicitly select an existing workspace; the provider cannot assign one.
Role changes use optimistic versions and revoke all the member's sessions.
Revocation deactivates the principal, and the last active workspace administrator
cannot be removed or demoted until another exists. Access changes append
attributable events to the existing immutable tenant audit chain.

## Browser and session boundary

Only the temporary OAuth state uses Starlette's signed cookie, with a ten-minute
expiry. The customer session is a fresh random opaque token in
`__Host-cpdi-session`: Secure, HttpOnly, SameSite=Lax, Path=/, no Domain attribute.
Only its hash is retained in P05. Sessions expire after at most eight hours and
the newest five sessions remain active. Every request resolves the current
principal and active tenant from P05. Provider access/refresh/ID tokens are not
persisted in application state or sent to the client.

All cookie-authenticated mutations require the exact configured Origin and a
session-bound `X-CSRF-Token`. The token comes from a no-store session read and is
held only in application memory. Login POST also requires the configured Origin;
the callback uses Authlib state and nonce validation. Logout revokes the server
session before clearing its cookie; a transport failure is not reported as a
successful logout. Private reads, report downloads and writes use the same
server-side tenant authorization as operator API access.

Private JSON requests, document transfers and report downloads share the browser
credential boundary. A customer-session `401` clears the in-memory credential
and removes the active private view, and the browser expires its view at the
server's session deadline. Late failures from an earlier session cannot clear
a newer session; operator credential failures and transient service errors do
not clear a customer session. Initial session-read failures are visible instead
of being silently presented as an ordinary signed-out state.

An operator request's `401` also removes the private workspace, but only when
the rejected credential still matches that workspace. A late response for an
older credential cannot clear a newer operator or customer session. Permission
denials, transient service failures and network errors do not imply credential
revocation. Pending mutation receipt markers remain available for normal
reconciliation after reauthentication; the browser never interprets session
removal as proof that a previous write did not commit.

## Verification boundary

`packages/cpdi-app-state/tests/test_identity.py` proves isolated invite expiry,
revocation, replay protection, session restart/expiry, issuer/subject isolation,
tenant isolation, role restrictions, last-administrator protection, hashed-secret
storage and audit-chain integrity.

`apps/api/tests/test_identity_routes.py` runs actual Authlib authorization and
token verification with an isolated RSA-signing provider transport. It checks
S256 challenge/verifier binding, signature/claim processing, wrong nonce,
audience, issuer, expiry, verified email and invitation email, middleware cookie
handling, same-origin CSRF protection and revocation. These tests are protocol
integration evidence; they are not a claim that a production identity provider
has been configured or that real customer onboarding has been accepted.

October 2 regression checks additionally cover insecure discovery endpoints,
oversized/malformed invitation state, stale session responses, revocation during
private reads, and concurrent session restoration. Customer/provider and real
counterparty acceptance remain deployment checks. The external KYB portal keeps
its separate request capability and cannot inherit a customer/operator session;
its HTTPS, scanner and upload-host requirements remain in the
[document runbook](../../ops/runbooks/DOCUMENT_SCANNING.md).
