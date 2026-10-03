# CPDI home K3s pilot

This profile deploys the current embedded CPDI modular monolith onto the two-node
home K3s cluster without pretending that its SQLite and DuckLake files are a
distributed database.

The secret-free live acceptance evidence is recorded in
[`LIVE_RECEIPT.md`](LIVE_RECEIPT.md) and the machine-readable
[`catalog-reconciliation-k3s-verification-2026-09-01.json`](../../releases/native_stack_r1/catalog-reconciliation-k3s-verification-2026-09-01.json).
Historical bounded decision-read, Company 360 and DANE acceptance is recorded in
[`decision-reads-k3s-verification-2026-09-05.json`](../../releases/native_stack_r1/decision-reads-k3s-verification-2026-09-05.json).
Earlier receipts above are historical evidence, not the current release proof.
Follow the
[content-snapshot release contract](../../docs/CONTENT_SNAPSHOT_RELEASE.md) and
[versioned operator commands](snapshot_release/README.md) for coordinated releases.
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

## Web gateway

The web pod (`web.yaml`) serves the static build and the four same-origin
gateways in `api/`. It reaches the API at `CPDI_UPSTREAM_API_BASE_URL` and holds
one server-only credential, `CPDI_PUBLIC_READ_BEARER`, from the
`cpdi-public-reader` secret. That credential must have only the `viewer` role
and is never sent to a browser. It expires; rotate it with
[`PUBLIC_READER_ROTATION.md`](../runtime/PUBLIC_READER_ROTATION.md).

- `api/cpdi-public.js` accepts only allowlisted read-only GET paths and query
  parameters, forwards no browser cookie or authorization header, and adds the
  viewer credential. It makes at most two upstream attempts of 20 seconds each,
  retrying only a transport error or an upstream 502/503/504/530. Decision,
  buyer and organization reads get a single attempt (50 seconds; 105 seconds
  for organization screening).
- `api/cpdi-private.js` forwards only the caller's own bearer or session, never
  the viewer credential. Writes require an idempotency key, get one upstream
  attempt of 20 seconds, and are not retried; an uncertain result is reconciled
  with its original key. It is not a login provider.
- `api/cpdi-geo.js` serves map layers and the review catalogue;
  `api/cpdi-counterparty.js` serves the counterparty submission portal.
- Every gateway appends its socket peer to `X-Forwarded-For` and passes
  `CF-Connecting-IP` on, so the API can limit each visitor separately (see
  [Visitor rate limits](#visitor-rate-limits)). A `Retry-After` on an upstream
  429 is passed back to the browser.

## Visitor rate limits

Public reads are limited per visitor twice: by Traefik at the edge and again by
the API. Both answer HTTP 429 with `Retry-After` in seconds, and the web
application tells the visitor how long to wait.

Edge limits are Traefik `Middleware` objects in
[`visitor-rate-limits.yaml`](visitor-rate-limits.yaml), attached by the
`cpdi-public-reads` and `cpdi-geo-reads` ingresses in [`ingress.yaml`](ingress.yaml).
Each is a token bucket: `average` requests per `period`, with up to `burst`
requests at once.

| Middleware | Routes | Limit per visitor | Visitor key |
| --- | --- | --- | --- |
| `public-read-rate-limit` | `/api/cpdi-public`, `/v1` | 120 requests per minute, burst 60 | address Traefik accepted the connection from |
| `geo-read-rate-limit` | `/api/cpdi-geo` (a map view loads dozens of tiles at once) | 2400 requests per minute, burst 400 | address Traefik accepted the connection from |
| `tunnel-public-read-rate-limit` | the same routes on the public tunnel hostname | 120 requests per minute, burst 60 | `CF-Connecting-IP` |
| `tunnel-geo-read-rate-limit` | `/api/cpdi-geo` on the public tunnel hostname | 2400 requests per minute, burst 400 | `CF-Connecting-IP` |

`/health`, static files and the private and portal gateways have no edge limit.
The API limit is in code (`apps/api/src/cpdi_api/middleware.py`): 120 requests
per sliding minute per visitor (2,400 for vector tiles), answered with error code
`RATE_LIMITED` and `details.retry_after_seconds`.

The API finds the visitor with a trusted-proxy chain, configured in
[`config.yaml`](config.yaml):

1. Traefik trusts no forwarded headers. It drops a client's own
   `X-Forwarded-For` and `X-Real-Ip` and records the address it accepted the
   connection from. Keep it so: do not set `forwardedHeaders.trustedIPs` or
   `forwardedHeaders.insecure` on Traefik's entry points, or LAN clients could
   name any visitor.
2. The web gateways append their socket peer to that chain.
3. The API believes `X-Forwarded-For` only from a peer inside
   `TRUSTED_PROXY_CIDRS` (`10.42.0.0/16`, the K3s pod network, which holds Traefik
   and the web pod). Walking the chain from its own socket inwards, the visitor is
   the first hop outside that range. From any other peer the headers are ignored
   and the peer itself is the visitor.
4. When every hop is a pod, the farthest hop is where the request entered the
   cluster. If it is a tunnel connector, a Ready pod behind the headless
   `tunnel-connector` Service named by `TUNNEL_CONNECTOR_HOSTS`, the visitor is the
   `CF-Connecting-IP` that Cloudflare's edge set. From any other hop that header is
   ignored, so a LAN client cannot pose as a tunnel visitor. IPv6 visitors are
   limited per /64.

Known limit on the LAN: K3s ServiceLB (klipper-lb) masquerades client addresses,
so Traefik sees every LAN client as the ServiceLB pod of the node it connected
to. All LAN clients of one node address therefore share one bucket at the edge
and in the API. Visitors through the tunnel are limited individually.

For the public tunnel (CEN-147), the named tunnel Deployment must label its pods
`app.kubernetes.io/component: tunnel-connector`, and the public hostname needs its
own ingresses for `/api/cpdi-public` and `/v1` and for `/api/cpdi-geo` with
`cpdi-tunnel-public-read-rate-limit@kubernetescrd` and
`cpdi-tunnel-geo-read-rate-limit@kubernetescrd`. The quick-tunnel manifest already
carries the label.

Apply edge changes with
`kubectl apply -f ops/kubernetes/visitor-rate-limits.yaml -f ops/kubernetes/ingress.yaml`.
The two ConfigMap keys reach the API with the next release, and the API reads them
at start. A load test from one address now meets these limits and reports
`LOAD_RATE_LIMITED`.

## Pilot resource envelope

| Process | CPU request/limit | Memory request/limit |
| --- | ---: | ---: |
| Analyst web and read-only BFF | 0.02 / 0.25 | 48 MiB / 256 MiB |
| API, each of public and internal containers | 0.10 / 0.75 | 512 MiB / 2 GiB |
| Dagster code and run execution | 0.25 / 2.0 | 512 MiB / 3 GiB |
| Dagster web | 0.05 / 0.25 | 128 MiB / 512 MiB |
| Dagster daemon | 0.10 / 0.50 | 256 MiB / 1 GiB |
| ClamAV on Thinker | 0.05 / 1.0 | 1280 MiB / 3 GiB |

These live requests and limits were rechecked on October 2. Limits can exceed
physical RAM in aggregate; they are not a capacity guarantee. The public and
internal API containers isolate ingress capabilities while sharing application
state on Pegasus. Check live manifests before changing the resource envelope.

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

API, Dagster and web currently share the coordinated content-snapshot identity
`sha-72b56e9f23e01984643e9eee62d99138317c3fdc` (verified October 2 at 14:19 UTC).
This identifies a frozen context archive, not a Git commit. Images target
`linux/amd64` and use immutable SHA tags with `imagePullPolicy: Never`.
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
(`192.168.80.129` when rechecked October 2); Kubernetes, Flannel, and cross-node pod traffic use the same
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
Pegasus now persists `node-ip` and `flannel-iface` in the documented K3s YAML
drop-in. Unsupported `K3S_NODE_IP`/`K3S_FLANNEL_IFACE` environment variables do
not count as configuration. The preflight attests a conservative subset of the
default K3s YAML files: top-level scalars and scalar lists, with every network
pin expressed as the same nonempty scalar. Plain, single-quoted and
double-quoted pin values are accepted. Conflicting values, pin lists, append
keys, nulls, aliases, merge keys and complex YAML require manual review, as do
CLI network pins or custom config paths. This check does not claim to resolve
arbitrary systemd commands or all K3s configuration precedence. K3s supports
more configurations than this preflight accepts; see the documented
[configuration merge behavior](https://docs.k3s.io/installation/configuration).
The verifier checks only the two target nodes, so
an unrelated offline node does not prevent validation. Keep the chosen address
assigned with a router reservation or static host configuration; the K3s pin
does not reserve a DHCP lease.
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
