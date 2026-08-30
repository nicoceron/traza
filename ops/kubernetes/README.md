# CPDI home K3s pilot

This profile deploys the current embedded CPDI modular monolith onto the two-node
home K3s cluster without pretending that its SQLite and DuckLake files are a
distributed database.

The secret-free live acceptance evidence is recorded in
[`LIVE_RECEIPT.md`](LIVE_RECEIPT.md). The product requirements extracted from
the local compliance reference are kept separately in
[`docs/COMPLIANCE_REFERENCE_GAP_MAP.md`](../../docs/COMPLIANCE_REFERENCE_GAP_MAP.md).

## Placement

- `thinker`: K3s control plane, CoreDNS, metrics, local-path provisioner and the
  Traefik edge. A future Cloudflare Tunnel belongs here.
- `pegasus`: CPDI API, Dagster code/web/daemon, and the retained `/srv/cpdi`
  local persistent volume. Pegasus is selected by both a node label and the
  local PV's immutable hostname affinity.
- No live SQLite database is mounted through NFS. `ReadWriteOnce` still allows
  the four CPDI pods to share the volume because all four run on the same node.

The static 300 GiB PV uses `persistentVolumeReclaimPolicy: Retain`. Deleting the
PVC or uninstalling these manifests does not erase `/srv/cpdi`; manual operator
action is required to reclaim the directory.

## Pilot resource envelope

| Process | CPU request/limit | Memory request/limit |
| --- | ---: | ---: |
| API | 0.10 / 0.75 | 256 MiB / 1 GiB |
| Dagster code and run execution | 0.25 / 2.0 | 512 MiB / 3 GiB |
| Dagster web | 0.05 / 0.25 | 128 MiB / 512 MiB |
| Dagster daemon | 0.10 / 0.50 | 256 MiB / 1 GiB |
| **Total** | **0.50 / 3.50** | **1.125 GiB / 5.5 GiB** |

The runtime additionally limits DuckDB to one thread and 512 MiB and Dagster to
one run. Every schedule is stopped by the checked-in definitions. Live ingestion
therefore starts only through an explicit bounded operator run.

## CPU compatibility

Both laptops predate AVX2. The API and orchestration environments therefore use
Polars' documented compatibility runtime. The published `pylance` 10.0.0 Linux
x86_64 wheel still executes AVX2 while importing, so CPDI loads Lance only when
the optional search domain is requested and rejects that request with
`LANCE_CPU_UNSUPPORTED` before the native module can crash the process. Search is
disabled in this pilot. Catalog, cases, source ingestion, metrics, entity review
and reports do not depend on loading Lance at process startup.

Enabling Lance search on these nodes requires an upstream pre-Haswell-compatible
wheel or moving that workload to an AVX2-capable node; it must not be enabled by
removing the CPU guard.

Dagster code health uses Kubernetes' native gRPC probe instead of launching a
fresh Python CLI process for every check. The latter exceeded its three-second
timeout on Pegasus even while the server was healthy. Dagster daemon CLI probes
are omitted, matching the official Helm default; an exited daemon is still
restarted by the Deployment, while daemon health is observed through Dagster's
persisted heartbeat and the pilot verification journey.

## Bootstrap and verify

The API and Dagster images were built for `linux/amd64` from release commit
`c2f6dc8e236e0fef6150bc05343aea61982ce1b3`. The deployment uses that immutable
SHA tag. For a private GHCR package, download the workflow's exact one-day API
and Dagster acceptance artifacts and import them without persisting a broad
GitHub credential in the cluster:

```bash
ops/kubernetes/import-release-images.sh /path/to/downloaded/artifact-root
```

The importer verifies the workflow checksums, copies only the two compressed
image archives to Pegasus over the LAN, and uses a bounded one-shot Job to call
the host's static K3s client against its containerd socket. That Job is pinned
to Pegasus, receives no service-account token, mounts only the exact transfer
directory, K3s `ctr` client and containerd socket, and is removed by a five-minute
TTL. Then run:

```bash
ops/kubernetes/bootstrap.sh
```

The script verifies both expected nodes, labels them, and uses a bounded one-shot
Job to prepare `/srv/cpdi` on Pegasus as UID/GID 10001. That Job mounts only
`/srv`, receives no service-account token, has a five-minute cleanup TTL, and is
not part of the steady-state Kustomize set. The script then creates non-committed
runtime secrets, applies the manifests, waits for every rollout, and runs
`verify.sh`.

The LAN ingress is deliberately HTTP-only and host-bound during this profile:

```bash
curl -H 'Host: cpdi.local' http://192.168.80.178/health/ready
kubectl -n cpdi port-forward service/dagster-web 3000:3000
```

Do not expose Dagster. Add a Cloudflare Tunnel on Thinker only after a domain and
tunnel token exist; the tunnel should target Traefik, not a pod or a database.

## Truthful limitations

- This is a non-production pilot with no backup or off-host recovery claim.
- One Pegasus failure stops the application and data plane.
- The cluster is new and has not passed a long soak or production load test.
- Analytical, search, entity, report and agent domains remain fail-closed until
  reviewed source-backed activation evidence is promoted.
- No dataset is bulk-ingested automatically. The API-first/catalog-first and
  selective-materialization policy remains in force.
