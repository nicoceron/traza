# CPDI home K3s pilot operating profile

Status: **historical reference profile** (active pilot from 2026-08-30; archived for reference).
The home two-node K3s cluster (`thinker` / `pegasus`) and the former Cloudflare tunnel at
`api.hyper.exposed` are not assumed live. For local development and evaluation, use the
standalone loopback launcher (`uv run python scripts/run_local_demo.py`) documented in
[`README.md`](../README.md).

## Decision

CPDI runs at zero infrastructure cost on the two-node home K3s cluster. This is
the active pilot environment; the unsuccessful Oracle Always Free provisioning
attempts are historical evidence, not the current target.

The topology follows one rule: the fat disk lives on Pegasus and the brain stays
light on Thinker.

| Node | Role | CPDI placement |
| --- | --- | --- |
| `thinker` | K3s control plane, CoreDNS, metrics and Traefik | Stateless analyst web/BFF; no retained data |
| `pegasus` | Worker with the large local disk | API, Dagster code/web/daemon and the retained 300 GiB PV |

Both nodes are `linux/amd64`. The deployed image release is pinned to
`c5d6828654ef00689049f492758e9b4b19b77c7a`; no mutable image tag or registry
credential is required by the cluster.

## Runtime boundary

- Prefer source APIs and bounded metadata scans.
- Materialize only data selected for a named decision or compliance journey.
- Do not bulk-download the complete public-data registry.
- Keep DuckDB at one thread and 512 MiB and Dagster at one concurrent run.
- Keep every schedule stopped until an operator enables a reviewed workload.
- Do not train or fine-tune a foundation model on these nodes.
- Do not retain production credentials, regulated customer case files or data
  with a contractual retention obligation in this profile.

The API, reconciled catalog, orchestration, Company 360 analytical views,
entity reads, and the reviewed DANE Territory & Market profile are live.
Generic metric execution, report drafts, document search, and the model agent
stay fail-closed until their own release-bound activation requirements pass.
Lance-backed document search is disabled because both laptops predate AVX2 and
the published Lance wheel is incompatible. The runtime returns
`LANCE_CPU_UNSUPPORTED` before loading the native module rather than crashing the
process.

## Storage and recovery boundary

Pegasus exposes `/srv/cpdi` through a static 300 GiB local PV with
`ReadWriteOnce` and `persistentVolumeReclaimPolicy: Retain`. The PV is immutable
to Pegasus through hostname affinity. Deleting a workload does not move its
SQLite or DuckLake files to Thinker.

The 300 GiB value is a capacity ceiling, not preloaded data. The live inventory
after the current Company 360 and DANE activation used 409 MiB:

| Persistent item | Live size or state | Purpose |
| --- | ---: | --- |
| `catalog.sqlite` | 419,880,960 bytes | Searchable source metadata, provenance, revisions and reported counts |
| `app.sqlite` | about 184 KiB | Principals, roles, API-client verifiers and small application/case state |
| `ducklake_catalog.sqlite` and Gold files | small bounded state within the 409 MiB total | Reviewed Company 360 snapshots and lineage |
| Compact DANE provider | 273,328 bytes within the image | Reviewed department profile; source workbooks are not on the PV |
| Dagster SQLite state | small bounded state within the 409 MiB total | Runs, schedules and orchestration state |
| Bounded raw and release evidence | retained within the 409 MiB total | Accepted source and activation receipts; transient Silver is deleted |

The release registry's 213 materialization-available Socrata datasets are
discovery facts; they are not 213 source-row copies on this volume. The first
accepted Company 360 run retained only its bounded raw evidence, cumulative Gold
views, lineage, and release evidence. The 3.258 billion source-reported Socrata
rows are not stored here.

Contracts, connector implementations, OpenAPI, policies and checked-in release
manifests live in immutable container images and the repository. The PV holds
mutable runtime state, a server-only mode-600 bootstrap credential file, and
small evidence artifacts; it is not a copy of the source-code repository or the
national public-data corpus.

There is deliberately no backup or off-host recovery claim in this pilot. The
user explicitly deferred backups while there is no client state. A Pegasus disk
or node failure can require a clean rebuild and must not be represented as a
passing RPO/RTO posture.

## Resource envelope

| Process | CPU request/limit | Memory request/limit |
| --- | ---: | ---: |
| Analyst web and read-only BFF | 0.02 / 0.25 | 48 MiB / 256 MiB |
| API | 0.10 / 0.75 | 256 MiB / 1 GiB |
| Dagster code and run execution | 0.25 / 2.0 | 512 MiB / 3 GiB |
| Dagster web | 0.05 / 0.25 | 128 MiB / 512 MiB |
| Dagster daemon | 0.10 / 0.50 | 256 MiB / 1 GiB |
| **Total** | **0.52 / 3.75** | **1.172 GiB / 5.75 GiB** |

The measured post-activation footprint on 2026-09-02 was 726 MiB and 121 mCPU
across the five CPDI pods. Retained CPDI state used 409 MiB. These are
point-in-time pilot observations, not capacity guarantees.

## Network boundary

Traefik on Thinker exposes the application over LAN HTTP at
`http://192.168.80.178/` and through the optional `cpdi.local` host. It routes
`/health` and `/v1` to the API and the remaining application paths to the
stateless web/BFF pod on Thinker. The BFF reaches health, redacted catalog GET
routes, and read-only public-organization search/detail/relationships through
an exact path/query allowlist. Its viewer credential comes from a Kubernetes
Secret and never enters the browser bundle. Dagster remains a private ClusterIP
service. The internal callback listener is reached through the namespace-local
Kubernetes Service `api`; HMAC callback signing remains mandatory.

CoreDNS uses reviewed non-loopback upstreams because the node-local systemd
stub is not reachable from the pod network. UFW stays enabled on both nodes and
permits only the K3s pod, service, and routed cross-node networks required by
this two-node topology. Pegasus advertises `192.168.80.130` on `enp4s0` through
the persistent K3s agent drop-in and root-owned agent environment. The stale
Wi-Fi override was replaced, and the fail-closed network workflow passed
persistent-binding, CoreDNS, cross-node pod, and Kubernetes service probes. The
K3s join credential was rotated after local operator-output exposure; Thinker
and Pegasus restarted with matching normalized credential hashes, while the
replacement value was not retained in this repository or its evidence receipt.

Public access to the API goes through the named Cloudflare tunnel `traza-pilot`
at `https://api.hyper.exposed` (CEN-147). A `cloudflared` connector on Thinker
dials out to Cloudflare and forwards that hostname to Traefik, which sends every
path of it to the API behind a per-visitor rate limit; the web application is not
published. No inbound port is opened, and the LAN path does not depend on
Cloudflare. The connector, its token Secret, rotation and checks are described
in the [public address section](../ops/kubernetes/README.md#public-address) of
the K3s runbook. The prior Vercel deployment is not the accepted runtime target
because a hosted service cannot call this private LAN address. Router port
forwarding and direct Dagster exposure remain out of scope.

## Upgrade triggers

Move to a production host plus durable object storage before the first of these
events:

- a client receives an uptime, recovery, security or retention commitment;
- irreplaceable reviewer decisions, cases, audit history or customer credentials
  are retained;
- sustained memory, CPU, queue or disk measurements exceed the pilot envelope;
- more than one ingestion or materialization worker is required concurrently;
- a promoted journey requires durable raw, lake or report artifacts;
- public production access, person-level processing or external report delivery
  is approved.

At that transition the external gates remain real: representative-user and
accessibility acceptance, production load/cost/live-source testing, off-host
replication with measured restore/RPO/RTO, and legal/privacy/source-terms and
release-owner approval.

## Cost decision

The infrastructure budget is zero. Paid compute, paid object storage, high
availability and horizontal scaling remain deferred until an upgrade trigger
provides an evidence-backed reason to incur them.
