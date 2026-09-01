# CPDI home K3s live deployment receipt

Captured: 2026-09-01T07:29:16Z

## Acceptance result

Release `sha-52f6c67c6183f2f0601cf4ed7f0b41f5557316aa` is live on the
two-node home K3s cluster. CI and immutable image publication passed. The API,
Dagster code server, web server, and daemon are Ready on Pegasus with zero
restarts. The 300 GiB local PV is Bound to Pegasus with `Retain` policy.

This is a home-pilot acceptance, not a production approval. The receipt contains
no credentials, API tokens, company identifiers, names, raw source rows, or raw
values. Machine-readable evidence is in
[`catalog-reconciliation-k3s-verification-2026-09-01.json`](../../releases/native_stack_r1/catalog-reconciliation-k3s-verification-2026-09-01.json).

## Catalog reconciliation

The deployed catalog has 22,318 active assets and 30,709 records when preserved
historical states are included:

| Source/status | Records |
| --- | ---: |
| Current canonical Socrata datasets | 8,390 active |
| ICDE GeoNetwork | 10,003 active |
| ICDE geoservices | 3,655 active |
| Priority public-source seeds | 72 active |
| Unique legacy Socrata non-dataset assets | 198 active |
| Exact legacy Socrata URL aliases | 8,389 superseded |
| Legacy native datasets absent from the current catalog | 2 missing |

The canonical Socrata manifest contains metadata and exact counts for all 8,390
current datasets, zero metadata/count gaps, and a source-reported aggregate of
3,258,355,766 logical rows. The retained 198 legacy assets are 145 derived views,
3 external links, 1 file, 7 maps, 39 stories, and 3 unknown assets. There are
zero active legacy native datasets and zero active canonical-URL overlaps.

The verifier reads the shipped manifests and live SQLite state after every
bootstrap. A count mismatch, active alias overlap, or active legacy native
dataset now fails deployment acceptance. Historical evidence is retained rather
than deleted.

## Authenticated API behavior

The live API returned HTTP 200 and active-only defaults:

| Query | Total | Returned status |
| --- | ---: | --- |
| Canonical Socrata, default status | 8,390 | active |
| Legacy Socrata, default status | 198 | active |
| Legacy Socrata, explicit `missing` | 2 | missing |
| Legacy Socrata, explicit `superseded` | 8,389 | superseded |

This proves the 8,389 aliases no longer pollute normal search while remaining
available for provenance and audit queries.

## Runtime and supply-chain evidence

- The immutable API and Dagster tags match source commit `52f6c67...`; workflow
  checksums, registry digests, archive hashes, and runtime image IDs reconcile.
- Images were imported into Pegasus containerd with `imagePullPolicy: Never`.
  No GHCR credential is stored in the cluster.
- Four readiness samples returned HTTP 200 in 1.811–4.657 seconds.
- All four application pods were Ready on Pegasus with zero restarts.
- Observed aggregate use was 317 mCPU and 788 MiB. Retained state used 402 MiB.
- `PRAGMA quick_check` passed for the application and catalog SQLite databases.
- The 300 GiB PV is Bound, retained, and hostname-affined to Pegasus.

## Persistent-volume inventory

The `300 GiB` PVC is allocated headroom, not current consumption. A fresh
secret-safe inventory on 2026-09-01 measured 402 MiB total. The 419,880,960-byte
`catalog.sqlite` file accounts for effectively all of it; `app.sqlite` is
188,416 bytes, `ducklake_catalog.sqlite` is 286,720 bytes, Dagster state is
484 KiB, and the local object store, Gold files and release evidence are tiny.

The catalog database contains source descriptors, revisions, metadata, reported
counts and provenance. It does not contain the 3,258,355,766 logical Socrata
rows. Live catalog state has zero materialization records and zero quality
results/anomalies. The DuckLake catalog has 12 tables, three snapshots and one
data-file reference, all in a sub-megabyte pilot footprint. The 213 datasets
marked materialization-available in release metadata are not deployed source-row
copies.

Application contracts, connectors, OpenAPI and release policy are in the
immutable images/repository. Mutable application/authentication/orchestration
state and small evidence artifacts are on the PV. No credential value or raw row
was read or retained for this inventory.

## Current activation boundary

Company 360 is not promoted for this immutable release. Bootstrap intentionally
removed the previous activation-file setting. A fresh bounded company request,
reviewed Gold snapshots, and release-bound evidence are required before the
promotion workflow can enable analytical/entity reads. The historical 2026-08-31
Company 360 receipt remains evidence for its own older release only.

## Accepted limitations

- Public acceptance currently uses a restart-unstable Cloudflare Quick Tunnel;
  no stable custom hostname or named tunnel exists yet.
- No backup or off-host recovery claim, by explicit pilot decision.
- Pegasus is a single point of failure for the application and data plane.
- No production-duration soak, production load test, human UAT/accessibility,
  or legal/privacy/source-terms approval.
- The catalog is metadata-first. CPDI does not bulk-ingest every source row;
  bounded use cases materialize only what they need and may remove transient
  working data after reviewed publication.
- Company 360, generic metric execution, geography profiles, report drafts,
  document search, and the model agent remain fail-closed until their own
  release-bound acceptance requirements pass.

## Post-reboot Ethernet verification

On 2026-09-01 Pegasus was rebooted after replacing the stale Wi-Fi K3s override.
The worker rejoined with InternalIP `192.168.80.130`; K3s and Flannel both use
`enp4s0`. The retained PV rebound, all four deployments became Ready, both node
ingress addresses returned the same release health payload, and the catalog
reconciliation verifier passed again.

## Public analyst-console activation

On 2026-09-01 the `cpdi-analyst` Vercel project was created. Production
deployment `dpl_6Kva5XTPrx9hUgNqMWrTskNVXrcq` is currently aliased to
`https://cpdi-analyst.vercel.app`; it uploaded only the allowlisted application
source, not repository archives or data artifacts. Browser-visible
configuration contains only the public API origin and immutable release ID.

A digest-pinned `cloudflared` Quick Tunnel pod runs on Thinker with a 20 mCPU /
32 MiB request and 200 mCPU / 128 MiB limit. It targets the Traefik service with
host `cpdi.local`; Dagster remains private. Public readiness returned HTTP 200.
The console now routes readiness and the redacted catalog GET shapes through a
same-origin Vercel function with an exact route/query allowlist and a server-only,
viewer-role credential expiring after 90 days. The browser never receives that
credential. Anonymous production acceptance returned HTTP 200 for readiness and
a three-item DANE search (56 estimated matches). A POST returned 405, a
non-catalog path returned 404, and an unknown query parameter returned 400.

Real-browser acceptance found and corrected two deployment defects before
approval: the remote TypeScript build emitted the shared client as CommonJS
when its parent package declaration was excluded, and the client sent an unused
header outside the frozen CORS contract. The production browser now renders the
release readiness response and exposes Overview/Catalog as a public session.
Protected entity, metric, case, query and report workspaces still require a real
per-user analyst token; mutations are not proxied. The literal upstream error
`A bearer token is required` is no longer in the production page, and the
15-test web/proxy suite passes. No bearer value was retained in this receipt or
browser storage.

Credential hygiene also reconciled the live API-client ledger: the Vercel proxy
has one active, expiring viewer client; the mode-600 server bootstrap file still
resolves to the current analyst/reviewer client; and one superseded broad client
from the previous bootstrap was revoked. The public catalog was retested after
revocation and remained HTTP 200.

The Quick Tunnel is Cloudflare's testing-only path: it has no SLA and its random
hostname changes after pod recreation. The checked-in base keeps the LAN public
URL; the live ConfigMap is temporarily patched to the current tunnel. Stable
cutover remains blocked only on selecting a domain/subdomain and creating a
named remotely managed tunnel.

The temporary-tunnel limitation produced a real acceptance incident later on
2026-09-01: the connector pod restarted, Cloudflare assigned a new random
hostname, and the Vercel upstream still referenced the prior hostname. Public
readiness and catalog requests returned Cloudflare HTTP 530 / error 1033 until
the sensitive production upstream variable was replaced and the console was
redeployed. The first redeploy omitted the required
`-A ops/vercel/analyst.json` deployment contract: the function was healthy but
the root page returned 404. The documented root deployment was then run and
real-browser acceptance completed. Final probes returned 200 for the root,
readiness, and catalog; 404 for a non-public entity route; 405 for POST; and 400
for an unapproved query parameter. Response bodies contained no bearer value.
This is evidence that a Quick Tunnel is suitable only for temporary acceptance,
not a stable production ingress, and that both the page and API function must be
tested after every Vercel deployment.

## Local Docker cleanup

The obsolete local acceptance containers `cpdi-api-1`,
`cpdi-dagster-code-1`, `cpdi-dagster-web-1`, `cpdi-dagster-daemon-1`, and
`cpdi-nginx-p25` were stopped and removed. Their unused `cpdi-backend` network
and release-83193ec API/Dagster image tags were removed. The named volumes
`cpdi_cpdi-state`, `cpdi_cpdi-work`, and `cpdi_cpdi-cache` were preserved, as
were every non-CPDI Docker container and project. The removed containers can be
recreated from the Compose contract; their preserved volume data was not
deleted.
