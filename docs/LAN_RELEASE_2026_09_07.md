# LAN product release — 2026-09-07

Status: **deployed to the LAN and accepted for the bounded workflows below**.
All five application deployments use the same verified content snapshot. An
authenticated synthetic case and note survived a real API pod replacement.
This is not full source-semantic approval or production approval.

## Exact deployed release

- Release: `sha-3dac03565e6397fa65ca51749a53991e23bb5109`.
- Full frozen-context SHA-256:
  `3dac03565e6397fa65ca51749a53991e23bb510955c7ea09e5e61c59c27edb2b`.
- Content snapshot of the intentional dirty branch `codex/coverage-gap-resolution`,
  based on `20fa986d0882934a24723b6ae42c80e04445ec4d`; not an invented Git commit.
- API, Dagster and frontend built from that same archive for Linux/AMD64.
- Python: 2,333 passed, one skipped, one deselected. Separate focused operations
  and health tests: 31 passed. Frontend: 24 Node and 87 Vitest tests plus TypeScript
  passed; frontend source did not change during the health correction.
- Full receipts are local under `artifacts/releases/product-20260907/`.
  No raw datasets or container archives were pushed to Git.

## Live acceptance

Open [the local SSH-forwarded application](http://127.0.0.1:8080/markets?department=geo-divipola-05)
on this Mac, or [the LAN read-only application](http://192.168.80.178/) on the home
network. The loopback URL depends on the existing SSH forward. Private credentials
are refused on unencrypted LAN HTTP; use loopback through SSH or HTTPS, not a
weakened browser credential guard. SSO and customer invitations remain pending.

| Check | Observed result | Receipt under `artifacts/releases/product-20260907/` |
| --- | --- | --- |
| Exact images, runtime configuration, placement and limits | Five deployments ready, matching configuration digests, zero container restarts; retained Pegasus volume and tunnel disabled | `runtime-acceptance-v4-after-restart.json` |
| Company lookup and independent OFAC/UN checks | Bounded lookup and shared publication reuse; separate source receipts; no name candidate is not clearance | `live-product-v4.json` |
| Five decision recipes | Same retained evidence on reuse, aligned DANE context for 2023/2024 Antioquia, 565,499 retained bytes, zero scratch entries | `live-decisions-v4.json` |
| Saved private case | Same case ID, version and note after changed API pod UID and container ID; reopened without writes | `case-restart-v4.json` |
| Simultaneous screening, decision and source-page reads | All HTTP 200; 33 readiness probes over 35.761 seconds, zero failures, slowest probe 0.354 seconds | `readiness-combined-v4.json` |
| Public browser | Company finance and screening scopes inspected; source recovery and resource pages inspected; final refreshed DANE Antioquia page shows 874 observations, 11 analytical groups and 10 source revisions | Browser observations in this task |

The last application-memory snapshot was 715 MiB across the five pods, excluding
K3s, the OS and other workloads; this is an idle/bounded-test observation, not a
capacity guarantee. Startup probes briefly reported connection refused while
services initialized, then recovered. The final runtime check found no container
restarts or post-start readiness timeout on the current API pod. The controlled
case restart is not a backup restore, node-failure test or human UAT.

The small code-repository release receipt is
[`releases/deployments/cpdi-lan-3dac03565e63.json`](../releases/deployments/cpdi-lan-3dac03565e63.json).
It records the content and runtime image identities without raw rows or credentials.
The generated snapshot release plan and that receipt describe the live release;
historical image tags in base Kubernetes templates are not an upgrade instruction.

### Post-freeze operator correction

The first private-case verifier invocation stopped before an API request because
global placeholder replacement corrupted a Python error-code string. The host-side
operator now binds parameters before the program, compiles it before execution,
and records its own SHA-256. Both create and reopen modes have regression tests:
12 focused operator tests pass. The accepted operator SHA-256 is
`791baf5d7d7982d9a5641f093b3b61d31d6fc3c49a5fd728d29f84e08afff759`.

`post-freeze-operator-correction.json` reconciles all 963 frozen inputs: only the
operator and its test file changed. Neither path is copied into runtime images.
The original frozen context, full-suite receipt and code-scan receipts are not
rewritten or represented as covering this later host-side edit.

## Product and source boundaries

Company 360 retains the promoted profile and contractual relationships. Broader
Supersociedades lookup is bounded by name or NIT, independently of that promoted
index. OFAC SDN and UN Security Council organization-name screening have separate
versions, receipts, errors and shared-publication caches. Exact normalized names
and qualified strong aliases do not prove identity or clearance. PEP, judicial,
adverse media, ownership rules and universal registry coverage are not delivered.

DANE-backed territory profiles include economic activity, population, poverty,
prices, economic units and available employment indicators, with period and
geographic scope. Five decision recipes retain bounded aggregate evidence,
reuse shared results, and remove scratch files. They are not arbitrary joins
across the whole national catalog.

The source workbench exposes all **121,711 known source objects**, including
datasets, distributions, archive members, services and locators. This is not
121,711 unique usable datasets. The current registry has 22,120 entries and
108,078 exact field ownerships. The 612-resource recovery assignment accounts
for all 4,127 targeted fields: 3,140 actual value profiles, 966 native zero
non-null counts, 12 empty scoped probes, eight retired declarations and one
field with presence evidence but no observed value profile.

The separate terminal pass recovered one exact total (36,634,541 rows for
`8kpz-m6cc`) and a non-null presence count (3,165,441 for
`gw2d-7n7y.fch_publ_tarifa_apl`). A presence count is not a value profile. Three
exact totals remain unknown. Both SIEP flows now have identified, bounded row
evidence, but their two requested complete bounded queries remain unresolved.
Historical failed attempts are preserved rather than relabeled.

`first_layer_complete=false` remains intentional. Four scoped executable
projection contracts do not approve whole datasets. Unresolved meanings, units,
scales, grain, universes and business joins remain visible. The financial UI
no longer labels unverified Supersociedades numbers as COP or computes a
comparable growth percentage from them. Identifier verification in an index is
not described as a verified cross-source identity bridge.

## Reliability correction

The initial live combined checks exposed readiness timeouts without OOM or
container restart. The 430,776,320-byte catalog ran a full integrity scan on
every readiness request; an isolated read-only scan took 0.761 seconds on
Pegasus. This repeated work competed with customer reads.

The corrected runtime primes integrity checks at startup and refreshes them
through the existing single-worker mechanism. Freshness is 30 seconds with a
hard 60-second age bound: a stuck check returns `HEALTH_CHECK_STALE`, an exception
returns `HEALTH_CHECK_FAILED`, and a still-pending initial check is unavailable.
Failures are not suppressed, and old success cannot remain healthy indefinitely.
Twenty-three independent deterministic tests cover concurrency, stale expiry,
exceptions, recovery, thread-start failure and actual runtime composition.

This preserves the full [SQLite integrity check](https://www.sqlite.org/pragma.html#pragma_integrity_check)
rather than substituting a weaker test. No memory limit, probe timeout, source
evidence gate or authentication check was relaxed.

## Errors and infrastructure

- Earlier candidate startup failed on a missing `defusedxml` dependency. The
  old release was restored, direct production dependencies were fixed, and both
  final Docker builds import the enabled services without development packages.
- A mounted promotion helper lacked the `/app` import root. The corrected Job
  declares [Python's documented `PYTHONPATH`](https://docs.python.org/3/using/cmdline.html#envvar-PYTHONPATH).
  A generator regression checks the emitted configuration. The failed Job and
  its original manifest remain separate from the successful retry.
- OCI index, platform manifest and runtime configuration digests are verified
  as a chain; different digest kinds are not compared as though they were equal.
- Pegasus Ethernet remained 10 Mbps/full duplex after one documented
  renegotiation; no configured speed cap was found. The owner-authorized Wi-Fi
  fallback transfers release files only. Application traffic, IPs, routing,
  firewalls, DNS and K3s configuration were not changed. A known-good cable and
  another LAN port are the next physical checks; a specific fault is not proven.
- The retained 300 GiB PVC stays on Pegasus with `Retain`; the frontend stays on
  Thinker. Resource limits remain 5.75 GiB total across the five application pods.
  Public Cloudflare tunnel replicas remain zero. No backups were added.
- Trivy reports no critical or fixable high findings. API and Dagster each retain
  the same unfixed high `CVE-2026-22020` in `libpng`; the publisher's rejected-CVE
  text and affected-package state conflict and remain unsuppressed.
- The exact frozen code scan has 32 reviewed non-secret matches. Reconciliation
  proves identical finding locations and file hashes to the prior review.
  The earlier recursive archive scan did not finish and is not called a PASS.

SSO/invitations, complete screening-source coverage, broad semantic approval,
production load acceptance and owner-deferred backup/governance work remain
outside this release's completion claim. Private API case persistence and
public browser acceptance are separate checks; neither implies a full human UAT.
