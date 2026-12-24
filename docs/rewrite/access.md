# access

`crates/access`, port 3920, migrations `p05_0042`–`0044`, `messages/access.tsv`,
`e2e/tests/access.spec.ts`. Requirements R001, R002, R008, R076.

People come here to open the application (on their own computer there is no login at all), invite
someone, change what a person can do, take access away, give another system a key that does only
what it needs, and pay for the hosted service.

## Operations (25)

`identity.` callback configuration invite invite_revoke invites login logout me member_update
members organization session. `service_accounts.` operation list create get revoke. `billing.`
plan checkout portal status webhook. `health.` live ready startup.

## Pages

- `/entrar`, `/salir`: sign in with Google (hosted), or a one-time link (below).
- `/team`: who is in the workspace, what each can do in plain words, invitations with their link
  to copy, expiry, revocation. In local mode the same page adds people who share the computer and
  switches between them (`local.rs`, cookie `traza-persona`).
- `/integrations`: service accounts. The key is shown once with a copy button. Tabs of this page:
  "Claves de acceso" here and "Avisos automáticos" at `/integrations/avisos`, which `work` builds.
- `/suscripcion`, and the public `/terminos` and `/privacidad` (keep the legal text of
  `apps/web/src/screens/LegalScreen.tsx`, only correct what no longer describes the application).
- First entry of a hosted person without a workspace: name it and continue.

## How people get in

`traza_web::Gate` decides. `LocalGate` exists. Write:

- `HostedGate`: browser session cookie, `Authorization: Bearer` for service accounts and API
  clients, OIDC with PKCE and nonce, CSRF token for JSON clients, at most five sessions, 8 hours.
  Read `app_state/identity.py`, `service_accounts.py`, `bearer_proofs.py`, `security.py`,
  `middleware.py`, `identity_routes.py`, `activation.py`, `visitor.py`. The issuer address is
  configuration, so the spec can run a small OIDC server of its own.
- `LinkGate`: a local installation opened to the network (`bind` is not loopback). It asks for a
  single-use link created on the command line, `link::issue(&Db, person) -> String`, then keeps a
  session like the hosted one.
- `pub fn settings(...)`: one typed struct with everything this crate reads from the environment
  (`TRAZA_OIDC_*`, `TRAZA_POLAR_*`; accept the old variable names too, see `deploy/thinker` and
  `apps/api/src/cpdi_api/runtime.py`). Secrets come from files or the environment and never reach
  a log, an error or a page.

Billing is Polar (`apps/api/src/cpdi_api/commerce.py`): checkout, portal, signed webhook, and
`Gate::admits` refusing changes with `SUBSCRIPTION_REQUIRED` in the cases the old code does.

## Others need from you

`HostedGate`, `LinkGate`, `link::issue`, `routes()`, `install(App)`, and in `accounts`: the
service account behind a bearer request with its scopes, for usage budgets.
