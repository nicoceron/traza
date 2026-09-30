# CPDI home K3s pilot

This profile deploys the current embedded CPDI modular monolith onto the two-node
home K3s cluster without pretending that its SQLite and DuckLake files are a
distributed database.

The secret-free live acceptance evidence is recorded in
[`LIVE_RECEIPT.md`](LIVE_RECEIPT.md) and the machine-readable
[`catalog-reconciliation-k3s-verification-2026-09-01.json`](../../releases/native_stack_r1/catalog-reconciliation-k3s-verification-2026-09-01.json).
Current bounded decision-read, Company 360 and DANE acceptance is recorded in
[`decision-reads-k3s-verification-2026-09-05.json`](../../releases/native_stack_r1/decision-reads-k3s-verification-2026-09-05.json).
Earlier receipts above are historical evidence, not the current release proof.
The product requirements extracted from
the local compliance reference are kept separately in
[`docs/COMPLIANCE_REFERENCE_GAP_MAP.md`](../../docs/COMPLIANCE_REFERENCE_GAP_MAP.md).

## Placement

- `thinker`: K3s control plane, CoreDNS, metrics, local-path provisioner,
  Traefik, the stateless CPDI analyst web/BFF pod and the private ClamAV
  document scanner (`clamd.yaml`, reachable only from the API pods).
- `pegasus`: CPDI API, Dagster code/web/daemon, and the retained `/srv/cpdi`
  local persistent volume. Pegasus is selected by both a node label and the
  local PV's immutable hostname affinity.
- No live SQLite database is mounted through NFS. `ReadWriteOnce` still allows
  the API and three Dagster pods to share the volume because all four run on
  Pegasus. The web/BFF pod on Thinker is stateless.

The static 300 GiB PV uses `persistentVolumeReclaimPolicy: Retain`. Deleting the
PVC or uninstalling these manifests does not erase `/srv/cpdi`; manual operator
action is required to reclaim the directory.

## Pilot resource envelope

| Process | CPU request/limit | Memory request/limit |
| --- | ---: | ---: |
| Analyst web and read-only BFF | 0.02 / 0.25 | 48 MiB / 256 MiB |
| API | 0.10 / 0.75 | 256 MiB / 1 GiB |
| Dagster code and run execution | 0.25 / 2.0 | 512 MiB / 3 GiB |
| Dagster web | 0.05 / 0.25 | 128 MiB / 512 MiB |
| Dagster daemon | 0.10 / 0.50 | 256 MiB / 1 GiB |
| **Total** | **0.52 / 3.75** | **1.172 GiB / 5.75 GiB** |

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

The current analyst web image is independently versioned at
`3dba204fd10fab6815e5f20ccb4af3489120a6b1`. It adds bounded decision reads and
uses a minimal, patched runtime without npm/Yarn.
The API/data activation is at `d94311a28b4b41e02bbce4231f1170c7a2b4360f`.
The importer verifies the web release separately; a UI-only update does not
re-ingest data or change the existing activation evidence.

The API, Dagster, and web images were built for `linux/amd64` from those exact
commits. The deployment uses immutable SHA tags with `imagePullPolicy: Never`.
Exact archive, OCI-manifest, and scan
hashes are in the machine-readable live receipt. The accepted images were
transferred over the LAN. API and Dagster were imported into Pegasus containerd;
web was imported into Thinker containerd. No registry credential is stored in
the cluster. For a private GHCR package, the same importer accepts the workflow's
exact API, Dagster, and web artifacts:

```bash
ops/kubernetes/import-release-images.sh /path/to/downloaded/artifact-root
```

The importer verifies the workflow checksums, immutable tag and registry digest,
then resumes only missing or checksum-mismatched compressed archives over the
LAN. It verifies the remote copies before bounded one-shot Jobs import the data
images on Pegasus and the web image on Thinker. Each Job receives no
service-account token, mounts only the exact release transfer directory, K3s
`ctr` client and containerd socket, and is removed by a five-minute TTL. The
data transfer defaults to the `pegasus` Ethernet SSH alias
(`192.168.80.130`); Kubernetes, Flannel, and cross-node pod traffic use the same
`enp4s0` path. The web transfer defaults to `thinker`. After a clean cluster
installation, configure and verify the home-network path before bootstrapping
CPDI:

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

The LAN ingress is deliberately HTTP-only. It accepts `cpdi.local` and direct
LAN-IP requests, routes `/health` and `/v1` to the API, and routes the
remaining application paths to the web/BFF pod:

```bash
open http://192.168.80.178/
curl http://192.168.80.178/health/ready
kubectl -n cpdi port-forward service/dagster-web 3000:3000
```

Do not expose Dagster. Cloudflare is not required for LAN use and its Deployment
is stopped. `cloudflared-quick-tunnel.yaml` remains a testing-only manifest,
excluded from the default Kustomize set. If public access is approved later, a
named tunnel must target Traefik rather than an application pod or database.

The static manifests intentionally start without an activation-file path. The
live release currently has a reviewed Company 360 promotion, but a clean
bootstrap removes that runtime-only activation. After every bootstrap or image
release, restore the reviewed Company 360 activation and then add the independently
verified DANE territory profile:

```bash
ops/kubernetes/promote-company-counterparty.sh
ops/kubernetes/promote-dane-market-profile.sh
```

Each promotion is a separate fail-closed step because a fresh deployment cannot
point at evidence that has not been generated and validated. The second workflow
preserves the first workflow's domains and promotes only the exact tracked DANE
profile. See [`COMPANY_COUNTERPARTY.md`](COMPANY_COUNTERPARTY.md) and
[`DANE_MARKET_PROFILE.md`](DANE_MARKET_PROFILE.md).

## Truthful limitations

- This is a non-production pilot with no backup or off-host recovery claim.
- One Pegasus failure stops the application and data plane.
- The cluster passed the recorded bounded probe soak and live Company 360
  journey, but it has not passed a production-duration soak or production load
  test.
- Company 360 analytical views, entity reads, and DANE geography profiles are
  active only after their independent release-bound promotions. Generic metric
  execution, report drafts, document search, and the agent remain fail-closed.
- No dataset is bulk-ingested automatically. The API-first/catalog-first and
  selective-materialization policy remains in force.
- Fresh Company 360 loading currently takes about 25–30 seconds for 478
  relationships over five bounded API pages. This is pilot behavior, not a
  production SLO.
