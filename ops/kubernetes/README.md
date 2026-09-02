# CPDI home K3s pilot

This profile deploys the current embedded CPDI modular monolith onto the two-node
home K3s cluster without pretending that its SQLite and DuckLake files are a
distributed database.

The secret-free live acceptance evidence is recorded in
[`LIVE_RECEIPT.md`](LIVE_RECEIPT.md) and the machine-readable
[`catalog-reconciliation-k3s-verification-2026-09-01.json`](../../releases/native_stack_r1/catalog-reconciliation-k3s-verification-2026-09-01.json).
The current release's bounded Company 360 acceptance is recorded separately in
[`company-counterparty-k3s-verification-2026-09-01-e22febc.json`](../../releases/native_stack_r1/company-counterparty-k3s-verification-2026-09-01-e22febc.json).
The product requirements extracted from
the local compliance reference are kept separately in
[`docs/COMPLIANCE_REFERENCE_GAP_MAP.md`](../../docs/COMPLIANCE_REFERENCE_GAP_MAP.md).

## Placement

- `thinker`: K3s control plane, CoreDNS, metrics, local-path provisioner and the
  Traefik edge. Cloudflare connectors belong here.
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
`e22febc57ff621022b5a6bb2e36cfe61d98c9192`. The deployment uses that immutable
SHA tag with `imagePullPolicy: Never`. Exact archive, OCI-manifest, and scan
hashes are in the machine-readable live receipt. The accepted images were
transferred over the LAN and imported into Pegasus containerd; no registry
credential is stored in the cluster. For a private GHCR package, the same
importer accepts the workflow's exact API and Dagster artifacts:

```bash
ops/kubernetes/import-release-images.sh /path/to/downloaded/artifact-root
```

The importer verifies the workflow checksums, immutable tag and registry digest,
then resumes only missing or checksum-mismatched compressed archives over the
LAN. It verifies the remote copies before a bounded one-shot Job imports them
into Pegasus containerd. The Job is pinned to Pegasus, receives no service-account
token, mounts only the exact release transfer directory, K3s `ctr` client and
containerd socket, and is removed by a five-minute TTL. No registry credential is
stored in the cluster. The transfer defaults to the `pegasus` SSH alias, which is
the dedicated Ethernet path (`192.168.80.130`); Kubernetes, Flannel, and
cross-node pod traffic use the same `enp4s0` path. Set
`CPDI_PEGASUS_SSH_TARGET` only when that operator alias is unavailable. After a
clean cluster installation, configure and verify the home-network path before
bootstrapping CPDI:

```bash
ops/kubernetes/configure-home-cluster-network.sh
ops/kubernetes/bootstrap.sh
```

The networking workflow keeps UFW enabled, permits only the pod/service/routed
cluster networks between the two known LAN nodes, and verifies CoreDNS plus
cross-node pod and service traffic. It prefers passwordless SSH sudo. When that
is unavailable, it uses a digest-pinned, transient privileged DaemonSet only for
the root-owned host checks and UFW rules, and removes that helper on every exit.
It does not open an Internet-facing application port.
The server kubeconfig, Thinker user copy, and operator copy are mode `0600`;
the K3s unit now persists `--write-kubeconfig-mode 600` across restarts.
The bootstrap script verifies both expected nodes, labels them, and uses a
bounded one-shot Job to prepare `/srv/cpdi` on Pegasus as UID/GID 10001. That
Job mounts only `/srv`, receives no service-account token, has a five-minute
cleanup TTL, and is not part of the steady-state Kustomize set. The script then
creates non-committed runtime secrets, applies the manifests, waits for every
rollout, and runs `verify.sh`. The verifier compares live active counts with the
shipped Socrata and external manifests, rejects active legacy/canonical URL
overlap, and rejects any active legacy native dataset.

The LAN ingress is deliberately HTTP-only and host-bound during this profile:

```bash
curl -H 'Host: cpdi.local' http://192.168.80.178/health/ready
kubectl -n cpdi port-forward service/dagster-web 3000:3000
```

Do not expose Dagster. `cloudflared-quick-tunnel.yaml` is a testing-only bridge
that targets Traefik and is deliberately excluded from the default Kustomize
set. Its random URL changes after recreation. Replace it with a named,
remotely-managed tunnel on Thinker after a domain and tunnel token exist; every
tunnel must target Traefik, not an application pod or database.

The static manifests intentionally start without an activation-file path. The
live release currently has a reviewed Company 360 promotion, but a clean
bootstrap removes that runtime-only activation. After every bootstrap or image
release, run a bounded Company 360 materialization, reconcile its evidence, and
then execute `ops/kubernetes/promote-company-counterparty.sh`. Promotion is a
separate fail-closed step because a fresh deployment cannot point at evidence
that has not been generated yet. See
[`COMPANY_COUNTERPARTY.md`](COMPANY_COUNTERPARTY.md).

## Truthful limitations

- This is a non-production pilot with no backup or off-host recovery claim.
- One Pegasus failure stops the application and data plane.
- The cluster passed the recorded bounded probe soak and live Company 360
  journey, but it has not passed a production-duration soak or production load
  test.
- Company 360 analytical views and entity reads are active only for the exact
  reviewed Gold snapshots and release-bound evidence. Generic metric execution,
  geography profiles, report drafts, document search, and the agent remain
  fail-closed.
- No dataset is bulk-ingested automatically. The API-first/catalog-first and
  selective-materialization policy remains in force.
