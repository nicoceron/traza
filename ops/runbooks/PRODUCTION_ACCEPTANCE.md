# Production acceptance

Production approval is evidence from the deployed release, not a local build
claim. Run this procedure only after the API has a real HTTPS origin, the
frontend points to that origin, and the target release images are deployed by
immutable digest.

## Load and cost receipt

Copy `ops/load/production-plan.example.json` outside the repository. Replace
the placeholder origin and every load-profile value with facts from the target
host: release ID, region, instance type, CPU, memory, catalog/materialization
counts, data volume, cache state, and measured cost. The runner rejects example
origins, secret-like plan fields, unsafe routes, more than 50 concurrent
workers, or more than 20,000 total requests.

If the API requires authentication, put a short-lived acceptance bearer token
in an absolute mode-`0600` regular file. Never place the token in the plan,
command line, repository, or evidence receipt.

Run the bounded profile from an independent host in the same user region:

```text
uv run python ops/runtime/load_acceptance.py \
  --plan /absolute/operator/path/production-plan.json \
  --token-file /absolute/operator/path/acceptance-token \
  --evidence-path /absolute/operator/path/load-acceptance.json
```

The receipt retains aggregate status, byte counts, p50/p95/p99 latency,
thresholds, the target origin, and the declared load/cost profile. It never
retains response bodies or the bearer token. A failed scenario is a failed
gate. Requests are interleaved round-robin across scenarios at the declared
bounded concurrency; this is a mixed acceptance sample, not a substitute for a
long-running soak. The default plan covers readiness, catalog search, geography search, and
entity search; add dataset detail, territorial/entity profiles, report
generation, representative large streaming, and source-job scenarios before
claiming every P0 performance test in `ACCEPTANCE_TESTS.md`.

After the run, reconcile API/Nginx/Dagster metrics for the same interval and
record CPU, memory, disk, object-store operations/bytes, network egress,
upstream `429`/retry behavior, and actual billed or prorated cost. Aggregate
HTTP latency alone does not prove source ingestion, report generation, soak,
capacity, or monthly availability.

## Bounded LAN pilot measurements

The same load runner accepts an explicit `"environment": "lan_pilot"` plan
for a private RFC 1918 IP origin. This mode supports anonymous GET requests only;
it rejects bearer credentials, writes, loopback, link-local and public addresses.
For the public geo gateway, only `view=layers`, `selection` and `hexbins` are
accepted. Existing production plans retain the HTTPS requirement.

Set unknown cost and inventory values to JSON `null` in a pilot plan, rather than claiming
that electricity, hardware or operator time is free. Fill every count and
resource field from the target host. The receipt records
`acceptance_scope: bounded_lan_pilot_http`; it cannot establish production load,
source refresh performance, customer-session acceptance or off-host recovery.
Include a health scenario to bind the declared release to the serving runtime.
`release_identity_verified` is true only when a health scenario ran and every
health response matched that release; a geo-only run leaves it false.
Keep the plan, thresholds, pod resource observations and receipt together.

## Frontend and accessibility


Build the frontend only with the production API origin and the same release ID:

```text
cd apps/web
NEXT_PUBLIC_CPDI_API_BASE_URL=https://<api-domain> \
NEXT_PUBLIC_CPDI_RELEASE_ID=<release-id> npm run build
```

Deploy `apps/web/dist` and confirm the configured frontend origin is present in
the API CORS allowlist. Run automated WCAG 2.2 AA checks on every core page,
then manually execute UX-001 through UX-015 and UAT-01 through UAT-10 with the
declared analyst/steward roles. Retain browser, API, audit, report, and
accessibility evidence by release ID. A Vercel deployment without a reachable
production API is not an accepted or connected deployment.

## External production gates

The following require target-environment or human evidence and cannot be
inferred from local tests:

- live government-source runs and denominator/error reconciliation;
- target-host load, cost, soak, and fault behavior;
- complete Litestream off-host isolated restore with measured RPO/RTO;
- public DNS/TLS/CORS/port validation;
- representative-user UAT and manual accessibility review;
- legal, privacy, source-terms, credential-rotation, and release-owner approval.

Keep each gate blocked until its actual receipt or named approval exists.
