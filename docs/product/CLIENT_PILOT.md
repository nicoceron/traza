# Traza customer and operator guide

## Production check on 13 December 2026

[Traza](https://traza.nicocerond.workers.dev) offers a
[US$99 monthly subscription per organization](https://traza.nicocerond.workers.dev/suscripcion).
Polar showed account approval, verified identity and a connected payout
account after a fresh dashboard load. The live product is active and the
production webhook is enabled with API version 2026-10.

An existing owner signed in with Google, saw a read-only workspace and
opened the live Polar checkout from Traza. The payment form showed $99 per
month. The session ended without submitting payment. A public search for
`computadores` returned 20 records and a CSV with SECOP attribution.

The Worker routes requests to the active host on a private tunnel. Thinker and
Pegasus share one elected writer and a recovery checkpoint. See the [production record](reviews/2026-12-13-production.md)
for live checks and the [Thinker runbook](../../deploy/thinker/README.md) for recovery.

A subscribed analyst can save a selection, assign follow-up, record a decision,
generate a PDF and HTML report, and attach a PDF, PNG or JPEG. Files are private
and quarantined pending a clean scan. Text extraction requires a readable PDF
text layer. The individual file limit is 10 MB. Separate private objects store attachments and reports. Keep originals and download the reports you need.
Use the in-app workspace and copy invitations manually. Traza does not send
customer email. For automatic delivery, open a saved case as workspace admin,
choose **Configurar entregas de este caso**, select the event type and authorize
the Traza receiver. The [receipt log](CUSTOMER_WEBHOOKS.md) shows each attempt.
To opt out, open Integraciones, enter a reason and revoke the subscription. Consult the UN list manually. An incomplete OFAC response needs
another check and cannot establish absence from a list. Direct privacy
requests to the [published contact](https://traza.nicocerond.workers.dev/privacidad).
Polar receipts and customer support keep their existing address.

### First sale verification

Check the first genuine order and subscription in Polar, confirm the webhook
delivery and verify that the paying organization gains access. Reconcile the
first payout separately. The exercises below used sandbox payments.
Keep customer identifiers, checkout links and payment details out of this file.
[Polar's review guidance](https://polar.sh/docs/merchant-of-record/account-reviews)
rules out live card testing.

See [data reuse](reviews/2026-12-13-data-use.md) and the [production record](reviews/2026-12-13-production.md) for review scope and remaining constraints.

## What a sales team can do

Start at **Encontrar clientes**. Type a public phrase such as `computadores`.
Choose Bienes, Instituciones públicas, Desconocida, Procesos, 2026, Nacional
and Más recientes primero. Submit once. Open the published record and verify
the buyer, current schedule and amendments in SECOP. Use the 90-day option to
prioritize records by published response date. Contract end dates help plan
follow-up. The selected year always refers to first publication or signature,
so check prior cohorts for long-running contracts.

Select up to ten observations from a page. Download the public CSV or sign in,
add a private title and specification, and save. Open the case, add a task in
**Tareas**, set its owner and due date, then save the follow-up. Open **Casos**
to find the same opportunity and task. Use **Cerrar sesión** on shared machines.
In the opportunity, expand **Observación pública guardada y recibos** and
choose **Comparar con la búsqueda guardada** to see which rows appeared,
changed or left the same page. The saved evidence stays intact. A row moving
to another page is not evidence of deletion. The CSV includes public source
descriptions, identifiers, attribution and dates.
Use only public terms in the search field. Keep buyer strategy in private fields.

For a supplier, use **Buscar proveedores**, search by legal name or NIT, and
review a shortlisted candidate. Inspect corporate observations, contract matches
and name checks separately. A directory match cannot establish capability,
ownership, identity or compliance. A missing match can reflect coverage, stale
data or a different identifier. Review the original evidence before deciding.
Use **Territorio y mercado** for the indicators and periods shown. Sector or
geographic context alone cannot establish private purchase intent.

## How data moves

| Source | Acquisition | Limit on the result |
| --- | --- | --- |
| SECOP II | On submit, request a field projection, literal match, date and optional buyer department. Read metadata on both sides of each uncached page. | 20 results plus one overflow row in the UI, up to ten pages. Reuse verified pages for six hours. An upstream change can require restarting the search. |
| Supersociedades | Prepare a local search index from [the largest-company publication](https://www.datos.gov.co/d/6cat-2gcs). Reuse it for subsequent searches. | Local opt-in refresh at launcher startup if missing or older than seven days. The image includes an initial snapshot. Thinker schedules the bounded refresh daily at 08:20 UTC. This excludes many Colombian businesses. |
| Catalog and markets | Local registry metadata, reviewed releases, geometry and source-specific queries. | A catalog entry indicates discoverability. Check the individual observation period and coverage. |
| OFAC and UN | Compare organization names with OFAC. Refer users to the official UN list for manual review. Some lists require full source files. | No automated clearance, ownership conclusion or continuous monitoring. |

[Socrata projections](https://dev.socrata.com/docs/queries/select.html),
[ordering](https://dev.socrata.com/docs/queries/order.html),
[limits](https://dev.socrata.com/docs/queries/limit.html) and
[offsets](https://dev.socrata.com/docs/queries/offset.html) let the publisher
perform search and pagination. The [SECOP process publisher](https://www.colombiacompra.gov.co/archivos/conjunto-datos-abier/procesos-de-contratacion)
describes its publication cycle. A fresh request can still reflect a delayed
publication. The 90-day window includes the entire first day, even a deadline
that has already passed. A plan is an intention and contract expiry is only a lead.

The [international benchmark](GLOBAL_BENCHMARK.md) covers saved views,
expiry tracking, export and publisher APIs. Repeated searches benefit from
bounded reads, while company comparisons can reuse a partial index.
See the [buyer contract](BUYER_DISCOVERY_CONTRACT.md) for query semantics.

## Reproduce the browser journey

Follow the [local quickstart](../../README.md#quickstart-local-demo). Use a
dedicated local demo workspace and installed Chrome. The full journey expects
the default workspace, the full catalog, the directory and the provisioner.
It creates a local organization, replaces the first invitation for an invalid
test domain, creates an opportunity and saves a task. It sends no invitations.
The test uses live data or a still-valid source snapshot. Changing results,
upstream throttling and an expired provisioner can stop it.

```sh
npm --prefix scripts/e2e ci
TRAZA_WEB_PORT=3000 npm --prefix scripts/e2e test
TRAZA_WEB_PORT=3000 npm --prefix scripts/e2e test -- --public-only
npm --prefix scripts/e2e test -- --live-public
node scripts/e2e/shared-search.mjs
node scripts/e2e/accessibility.mjs --live-public
```

For manual local use, the analyst and onboarding operator are separate. Use the
launcher-reported local analyst file for cases. The optional provisioner lives
in `artifacts/local-demo/secrets/organization-provisioner` with mode 0600.
Use **Equipo y acceso → Acceso de operador** to create a workspace. Verify the
organization and administrator address before generating the one-time link.
An unused first link can be replaced only by the issuing operator for the same
address before any member joins. The local launch has no customer sign-in.
Do not give a client either operator key. The provisioning credential expires
after seven days. Resolve pending invitations before rotating it. Start without
`--with-provisioner` for ordinary use. Use [customer identity](CUSTOMER_IDENTITY.md)
for the HTTPS sign-in and membership procedure.

## Measured locally on 11 December 2026

- Launched the container supervisor on loopback with the materialized catalog,
  no SECOP fixture tables, an empty buyer cache, R2 off and OIDC off. A real
  Chrome session ran six live requests for `computadores` in 2026. The two
  recent process pages displayed 20 rows each. The process date window showed
  2 rows, the contract window 20, recent contracts 20 and plans 20. These are
  page observations and can overlap across searches.
- The six sets of source receipts recorded 76,844 bytes of projections and
  323,336 bytes of metadata, totaling 400,180 response-body bytes. These exclude
  protocol overhead. Cold click-to-response times were 2.46–7.46 seconds in
  this sample. The local full-catalog run reused the six searches. No production
  latency, concurrency or billing guarantee follows from these measurements.
- The supplier refresh read 50,000 rows across ten pages (6,679,249 bytes),
  excluded 52 unusable source names and kept 49,948 observations for 19,393
  candidate companies. The corporate lookup returned five observations for
  the chosen example. Its scoped procurement lookup returned zero matches.
- The full browser run also checked the 375-pixel layout, source inspection,
  page continuity, CSV content, private case and task readback after navigation,
  sign-out, invitation replacement, corporate and list lookups, the catalog and
  the Antioquia economic profile. This used an operator credential in a real
  local database. No actual customer completed the OIDC flow.

## Release evidence

The Cloudflare image build counted 8,390 Socrata metadata records, 13,730
external metadata records and 19,393 company candidates. The image includes
no recorded procurement fixtures. A browser against the packaged service
read six uncached SECOP pages in 2.3–9.1 seconds each. The local private
journey also reopened a case after logout, added a task and compared the saved
search from the library. These observations are not performance commitments.

The dedicated Google project uses the production audience and the Traza HTTPS
callback. The production Polar organization has a private monthly product,
an authenticated webhook destination, and a verified public support contact.
The separate Polar sandbox accepted a test checkout. The customer portal
showed the invoice and accepted cancellation, and Polar reported active access
through the end of the period with renewal disabled. No live card was charged.
A second exercise joined the full application to the real Polar sandbox and a
local [Dex identity provider](https://dexidp.io/docs/connectors/local/). Three
browser contexts used independent logins over HTTPS. The owner went from signup
to a US$99 monthly sandbox checkout, back to Traza and into a paid workspace.
An unrelated login could not redeem the invitation. The invited analyst saw the
owner's saved SECOP case. The second organization had an empty library.
A role change ended the member session, and revocation prevented re-entry.
The owner opened the portal from Traza and canceled renewal. A temporary
sandbox destination delivered four signed updates, all acknowledged with HTTP
200, including renewal reinstatement and a second cancellation. It was removed
after the exercise. The sandbox subscription ended the test with renewal off.
In a repeat run, the hosted form did not return automatically on the first
attempt. The owner resumed the existing open session through Traza and
finished the sandbox checkout. The browser journey resumed at the active
plan and passed the access, saved case, role and cancellation checks.
Polar listed the same checkout ID as succeeded and all three sandbox
subscriptions with renewal disabled.

To exercise these steps again, run `node scripts/e2e/subscription-journey.mjs`
with local Traza on `https://localhost:9443`, Dex on `https://localhost:9444`,
three fresh password accounts and a separate Polar sandbox organization.
Set `TRAZA_QA_CERT_SPKI` to the development certificate public key hash and
`TRAZA_QA_LOGINS` to a private mode-0600 JSON file with `emails` (three
addresses on a deliverable domain) and the local accounts' shared test-only
`password`. Never use real customer logins. The test uses the official
[Polar sandbox card](https://polar.sh/docs/integrate/sandbox) on the sandbox
host only. Verify the last subscription status in Polar after an interruption.

For local [Polar CLI forwarding](https://polar.sh/docs/integrate/cli/webhooks),
run `polar webhook listen http://127.0.0.1:18420/api/polar/webhook` with
`POLAR_ENVIRONMENT=sandbox` and the sandbox organization selected. Substitute
the local web server port if it differs. Set `TRAZA_POLAR_ENVIRONMENT=sandbox`
and `TRAZA_POLAR_CLI=1` in both processes, `TRAZA_LOOPBACK_ONLY=true` on
the web server and `CPDI_ENVIRONMENT=development` on the API. Use the
listener's signing secret in Standard Webhooks format (`whsec_` plus the
base64 of its raw bytes) in the private `TRAZA_POLAR_WEBHOOK_FILE`.
The CLI omits the endpoint version. This mode still verifies the signature
and rejects any supplied version other than `2026-10`. Leave the CLI flag
unset for registered endpoints.

On the production host, the owner created a workspace through Google and
signed back in. The workspace was read-only while payment was unavailable.
After a full container restart the same session reopened the same workspace.
The restored R2 database contained one owner membership and passed the
foreign-key check. The supervisor also checks for changes every ten seconds.
This restart covered the owner account only. Paid workspaces, file recovery
and separation between independent paying customers still need acceptance.

### Earlier Pegasus release

Worker `683cb09f-9959-470f-a70a-538bb1e86858` routed all API traffic to
the single running Pegasus instance via Workers VPC. The retired Cloudflare
Container had zero active instances after the change. The initial browser
visit reached API readiness in 1.80 seconds, displayed sign-in in 2.27 seconds
and reached the Google account screen. After 626 seconds without test traffic,
a fresh browser reached readiness in 1.27 seconds and displayed sign-in in
1.74 seconds. Five repeated searches rendered in 832–870 ms. The origin
reported zero restarts. A machine reboot still requires the
origin to restore R2 and initialize its services. This release has since been retired.

Six new production SECOP pages took 2.90–5.86 seconds. Five isolated browser
contexts displayed the same cached results in 921–922 ms. The private
checkpoint retained one owner membership and passed ZIP, SQLite and foreign
key checks. The ledger advanced from 18 to 24 successes. The automated
accessibility checks reported zero findings across 13 routes at two widths.

An independent clean local browser session rendered 101 distinct new SECOP
results in 102 attempts. One upstream fetch exhausted its retries. The
database recorded the same counts. To repeat this check, opt in explicitly
with `TRAZA_WEB_PORT=31477 node scripts/e2e/search-capacity.mjs` against a
fresh loopback runtime. It sends real requests to SECOP over several minutes.

### Earlier Cloudflare Container release

The public HTML remained available during API startup. The first release
took about 70 seconds. After precompilation and single-process viewer
initialization, container version 9 took about 39 seconds from the first
readiness request to the next page load. Six live uncached SECOP searches took
2.55–8.69 seconds. Five simultaneous browser contexts at 375, 414, 820, 1024
and 1366 pixels completed the same cached search in 263–405 ms from click
to displayed results. The persisted 24-hour ledger advanced from six to
twelve attempts across the image change. The browser checked source links,
pagination, selection, public CSV export and the mobile offer and support
pages. Live checkout, webhook delivery, paid access and refunds remain
unverified pending seller approval. The Worker serves static pages during
rollouts. One search was interrupted as Cloudflare stopped the old instance.
Rerun the public journey after the container rollout completes.

Worker `e4586971-a8cc-4480-ba20-b72d2130bdf8` received 100% of traffic with
container version 9. A separate private copy of the production checkpoint
passed ZIP integrity, SQLite quick check and foreign-key checks. This deployment predates the Pegasus switch.

On the sources screen, the first accessibility pass found small disclosure
targets and a table that was unreachable by keyboard at mobile width. After
the correction, the deployed release passed the automated axe WCAG A and AA
rules on 13 signed-out routes at 375 and 1366 pixels, with zero reported
violations across 26 page checks. Keyboard navigation from the skip link to
main content also passed. Manual assistive-technology review and authenticated
pages require separate coverage.

## Paid release checks on Pegasus

The 11 December 2026 exercise used an isolated copy of the serving image on
Pegasus, three Dex accounts, a private TLS endpoint and two real Polar
sandbox subscriptions. No live payment or customer database was involved.
The first return included Polar's optional portal parameter. The new edge
and local handlers discard it with a redirect before rendering the page.
The second checkout returned to the clean subscription URL. A wrong account
could not redeem an invitation, a member could read the owner's saved SECOP
case, and the independent paying organization could neither list it nor open
its direct link. Changing role ended the session. Revocation blocked reentry.

Recreating the test API with the checkpoint recovered both organizations,
the case and the revocation. Both renewals were canceled through Polar's portal.
A full sandbox refund left the subscription active. After immediate cancellation,
the refunded owner could read the saved case and could no longer edit it.
The other organization retained its own access. For a refund that should also
end service, verify and reconcile the cancellation separately in Polar.

Run `scripts/e2e/subscription-journey.mjs` with `--prepare-second` then
`--paired` using fresh test identities. After replacing the sandbox API and
restoring the isolated checkpoint, run `--restore`. Use `--after-refund`
after refunding the first owner and immediately canceling that subscription.
Keep checkout logs outside the repository with mode 0600.

The production Worker wrote its private heartbeat and the Friday archive.
The archive passed ZIP, SQLite and foreign key checks. The Mac LaunchAgent
also saved and validated a separate copy. See the
[origin runbook](../../deploy/thinker/README.md) for health and alert checks.

## Additional acceptance for customer commitments

1. **Identity and isolation.** Exercise initial acceptance, wrong
   account, role changes, revocation and two separate customer workspaces on
   the target host. Retain [tenant isolation evidence](TENANT_ISOLATION_ACCEPTANCE.md).
2. **Recovery.** A single named writer stores the application database, runtime
   configuration, file manifest and rolling search ledger in
   `state/checkpoint-v2.zip` and the corresponding objects under `private/v3/`. A confirmed private write waits for the checkpoint.
   A failed response can mean the write was committed locally. Reconcile the
   same operation before retrying. A missing archive stops startup. Keep the
   independent backup, monitor `TRAZA_R2_SYNC_FAILED` and verify the daily
   copies in `recovery/day-0.zip` through `recovery/day-6.zip`. A clean sandbox
   restored the paid workspace, private case, revocation and subscription using
   this format. An isolated Thinker restore also recovered a PDF upload and both report formats.
   See the [recovery procedure](../../deploy/cloudflare/RECOVERY.md).
3. **Capacity and cost.** Buyer searches have no daily query quota. The
   application admits one source fill at a time, keeps six-hour verified pages
   and enforces a 60-second cooldown for the same uncached request. Monitor
   source errors and disk growth. New fills preserve 2 GiB of free space.
   The 24-hour ledger persists across checkpoints. Replacements start with
   an empty result cache. Run the target-host
   [production acceptance procedure](../../ops/runbooks/PRODUCTION_ACCEPTANCE.md).
4. **Operations.** Verify the deployed image, background workers, report jobs,
   scheduled refresh, document scanning and delivery channels before including
   them in a contract. Test source interruptions, backup alarms and recovery.
   Review dependencies at release time and perform accessibility and client acceptance
   reviews against the chosen release.
5. **Commercial approval.** Monitor provider review status and payout eligibility.
   Confirm support, volume and invoicing with the owner. Review terms, reuse rights by source,
   retention, privacy and attribution before accepting customer data or
   distributing exports. Measure the number of relevant opportunities actually assigned
   to a person, time to qualification and rejection reasons with a pilot customer.
