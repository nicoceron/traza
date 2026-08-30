# CPDI home K3s pilot operating profile

Status: active from 2026-08-30 until an upgrade trigger is met

## Decision

CPDI runs at zero infrastructure cost on the two-node home K3s cluster. This is
the active pilot environment; the unsuccessful Oracle Always Free provisioning
attempts are historical evidence, not the current target.

The topology follows one rule: the fat disk lives on Pegasus and the brain stays
light on Thinker.

| Node | Role | CPDI placement |
| --- | --- | --- |
| `thinker` | K3s control plane, CoreDNS, metrics and Traefik | No CPDI data-plane pod; future Cloudflare Tunnel only |
| `pegasus` | Worker with the large local disk | API, Dagster code/web/daemon and the retained 300 GiB PV |

Both nodes are `linux/amd64`. The deployed image release is pinned to
`c2f6dc8e236e0fef6150bc05343aea61982ce1b3`; no mutable image tag or registry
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

The API, catalog, orchestration, cases, entity review, metrics and report
boundaries are available. Lance-backed document search is disabled because both
laptops predate AVX2 and the published Lance wheel is incompatible. The runtime
returns `LANCE_CPU_UNSUPPORTED` before loading the native module rather than
crashing the process.

## Storage and recovery boundary

Pegasus exposes `/srv/cpdi` through a static 300 GiB local PV with
`ReadWriteOnce` and `persistentVolumeReclaimPolicy: Retain`. The PV is immutable
to Pegasus through hostname affinity. Deleting a workload does not move its
SQLite or DuckLake files to Thinker.

There is deliberately no backup or off-host recovery claim in this pilot. The
user explicitly deferred backups while there is no client state. A Pegasus disk
or node failure can require a clean rebuild and must not be represented as a
passing RPO/RTO posture.

## Resource envelope

| Process | CPU request/limit | Memory request/limit |
| --- | ---: | ---: |
| API | 0.10 / 0.75 | 256 MiB / 1 GiB |
| Dagster code and run execution | 0.25 / 2.0 | 512 MiB / 3 GiB |
| Dagster web | 0.05 / 0.25 | 128 MiB / 512 MiB |
| Dagster daemon | 0.10 / 0.50 | 256 MiB / 1 GiB |
| **Total** | **0.50 / 3.50** | **1.125 GiB / 5.5 GiB** |

The measured post-scan footprint on 2026-08-30 was about 581 MiB across the
four CPDI pods. Pegasus used 1.2 GiB total node memory and 7% CPU at the sample
instant. The retained CPDI state used 8.3 MiB after a 1,000-item source metadata
scan.

## Network boundary

Traefik on Thinker exposes only the API over LAN HTTP with host `cpdi.local`.
Dagster remains a private ClusterIP service. The internal callback listener is
reached through the namespace-local Kubernetes Service `api`; HMAC callback
signing remains mandatory.

There is no public hostname or TLS endpoint yet. Public access requires a domain
or subdomain and a Cloudflare Tunnel on Thinker targeting Traefik. Router port
forwarding and direct Dagster exposure are out of scope.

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
