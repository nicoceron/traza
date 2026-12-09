# CPDI home K3s pilot

> **Historical reference deployment:** These manifests and runbooks document the earlier
> two-node home K3s LAN pilot (`thinker` / `pegasus`) and its former Cloudflare tunnel
> (`api.hyper.exposed`). They remain preserved and contract-tested under `ops/tests/`,
> but the pilot cluster and tunnel are not assumed live. To run Traza locally without
> Kubernetes, follow the quickstart in [`README.md`](../../README.md).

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
  Traefik, the stateless CPDI analyst web/BFF pod, the private ClamAV
  document scanner (`clamd.yaml`, reachable only from the API pods) and the
  Cloudflare tunnel connector (`cloudflared-tunnel.yaml`, see
  [Public address](#public-address)).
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
| `tunnel-public-read-rate-limit` | every path on the public tunnel hostname `api.hyper.exposed` (the API) | 120 requests per minute, burst 60 | `CF-Connecting-IP` |
| `tunnel-geo-read-rate-limit` | none yet; for `/api/cpdi-geo` if the web application is ever published through the tunnel | 2400 requests per minute, burst 400 | `CF-Connecting-IP` |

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

The public tunnel hostname (see [Public address](#public-address)) has its own
ingress, `cpdi-public-api`, with `cpdi-tunnel-public-read-rate-limit@kubernetescrd`,
and the connector pods carry `app.kubernetes.io/component: tunnel-connector`. The
LAN middlewares would key on the connector's address there, so every visitor would
share one bucket.

Apply edge changes with
`kubectl apply -f ops/kubernetes/visitor-rate-limits.yaml -f ops/kubernetes/ingress.yaml`.
The two ConfigMap keys reach the API with the next release, and the API reads them
at start. A load test from one address now meets these limits and reports
`LOAD_RATE_LIMITED`.

## Public address

`https://api.hyper.exposed` serves the API, `/v1` and `/health`, to the internet
through the named Cloudflare tunnel `traza-pilot`
(id `4508cc5b-8795-4dac-a368-c4154e2b521c`). It does not serve the web
application, which stays on the LAN.

How a request travels:

1. Cloudflare's edge terminates HTTPS for `api.hyper.exposed` with its own
   certificate and sets `CF-Connecting-IP` to the visitor's address.
2. It passes the request through the tunnel to a connected `cloudflared` connector.
   The connector dials out to Cloudflare on port 7844; no inbound port is open on
   the router or the nodes.
3. The tunnel's remote configuration, kept in Cloudflare and not in this
   repository, sends `api.hyper.exposed` to
   `http://traefik.kube-system.svc.cluster.local:80` with the Host header
   `api.hyper.exposed`, and answers 404 for any other hostname.
4. In Traefik, the `cpdi-public-api` ingress in [`ingress.yaml`](ingress.yaml) sends
   every path of that host to the `api` Service behind
   `tunnel-public-read-rate-limit` (see [Visitor rate limits](#visitor-rate-limits)).
   The API serves `/v1` and `/health/{live,startup,ready}` and answers 404 to
   anything else; it publishes no `/docs` or `/openapi.json` (`create_app` disables
   both). The ingress has a single `/` path, so no path of this host falls through
   to the host-less LAN rule and the web application, and each visitor has one
   bucket for the whole host.
5. The connector pod carries `app.kubernetes.io/component: tunnel-connector`, so
   the API believes the `CF-Connecting-IP` that arrives through it.

The connector is [`cloudflared-tunnel.yaml`](cloudflared-tunnel.yaml): one
`cloudflared tunnel --no-autoupdate run` pod on Thinker, next to Traefik, under
the restricted Pod Security profile (UID 65532, read-only root filesystem, every
capability dropped, RuntimeDefault seccomp, no service-account token, no volumes).
It reads `TUNNEL_TOKEN` from the Secret `cloudflared-tunnel-token` (key `token`) in
namespace `cpdi`. That Secret was created from the Cloudflare API and is never
committed; the manifest only references it. Readiness and liveness call `/ready`
on metrics port 2000, which answers 200 only while the connector holds a
connection to Cloudflare's edge. A rollout starts the new connector before it
stops the old one.

Network: the connector needs outbound internet (Cloudflare's edge on port 7844,
UDP for QUIC or TCP for HTTP/2) and in-cluster access to Traefik. The nodes' UFW
rules already route pod traffic out (`k3s-pod-routing`). No NetworkPolicy selects
the connector; the only policy in the namespace, `clamd-api-only`, keeps it away
from ClamAV like every pod other than the API.

Image: `docker.io/cloudflare/cloudflared:2026.8.2-amd64`, pinned by manifest digest
`sha256:de55830499e9adb1c580f7b5cbbdef86a3ff1715fb3ae6b3ff242f19de0afde8`.
Like ClamAV, it is a third-party image that `import-release-images.sh` does not
carry. The pod uses `imagePullPolicy: IfNotPresent`, and Thinker already holds
that digest (the retired quick tunnel used it). If Thinker lost it, the kubelet
would pull exactly that digest from Docker Hub over the same outbound access the
tunnel needs anyway. Check before a rollout:

```bash
kubectl get node thinker -o json | jq -r '.status.images[].names[]' \
  | grep -F sha256:de55830499e9adb1c580f7b5cbbdef86a3ff1715fb3ae6b3ff242f19de0afde8
```

To upgrade cloudflared, change the tag and digest together (the `-amd64` tag names
the single-platform manifest that the digest pins) and update this paragraph.

### Apply

The release tooling does not manage the edge. Like the rate limits, the connector
and the public ingress are applied with `kubectl`, outside a maintenance window:
maintenance `close` records the ingress inventory and refuses to continue if it
changes before `reopen`. Apply them once the API that reads `TUNNEL_CONNECTOR_HOSTS`
(CEN-141) is live, so tunnel visitors are told apart from the first request:

```bash
kubectl apply -f ops/kubernetes/visitor-rate-limits.yaml -f ops/kubernetes/ingress.yaml
kubectl apply -f ops/kubernetes/cloudflared-tunnel.yaml
kubectl -n cpdi rollout status deployment/cloudflared-tunnel --timeout=5m
```

The retired quick tunnel's stopped Deployment, `cloudflared-quick-tunnel`, is no
longer in this repository; delete it from the cluster once with
`kubectl -n cpdi delete deployment cloudflared-quick-tunnel`.

### Check

```bash
kubectl -n cpdi get pods -l app.kubernetes.io/component=tunnel-connector -o wide
kubectl -n cpdi logs deployment/cloudflared-tunnel --tail=50
curl -sS https://api.hyper.exposed/health/ready
curl -sS -o /dev/null -w '%{http_code}\n' https://api.hyper.exposed/customers
```

The pod is `1/1 Running` on Thinker and its log shows registered tunnel
connections. `/health/ready` answers the API's readiness document, and any path
outside `/v1` and `/health` gets the API's 404, never the web application. In the
Cloudflare dashboard, Networking > Tunnels shows `traza-pilot` as healthy.

Cloudflare error 1033 on `https://api.hyper.exposed` means Cloudflare found no
connected connector for the tunnel: the pod is not running or not Ready, cannot
reach Cloudflare on port 7844, or holds a rotated token. Check the pod and its log
as above. A 502 from Cloudflare instead means the connector is up but cannot reach
Traefik.

### Rotate the token

Anyone with the token can run a connector for this tunnel. To rotate it:

1. In the Cloudflare dashboard, open Networking > Tunnels > `traza-pilot` and
   select **Rotate token**. Connected connectors keep running until they restart;
   new connections need the new token.
2. Replace the Secret without printing the token, for example straight from the
   Cloudflare API with an API token allowed to read the tunnel token:

   ```bash
   curl -fsS "https://api.cloudflare.com/client/v4/accounts/${ACCOUNT_ID}/cfd_tunnel/4508cc5b-8795-4dac-a368-c4154e2b521c/token" \
       --oauth2-bearer "${CLOUDFLARE_API_TOKEN}" \
     | jq -j .result \
     | kubectl -n cpdi create secret generic cloudflared-tunnel-token \
         --from-file=token=/dev/stdin --dry-run=client -o yaml \
     | kubectl replace -f -
   ```

   `kubectl replace`, unlike `kubectl apply`, does not copy the token into a
   `last-applied-configuration` annotation.
3. Restart the connector with
   `kubectl -n cpdi rollout restart deployment/cloudflared-tunnel`. The new pod
   connects with the new token before the old one stops.

If the token leaked, rotate it, then delete the tunnel's existing connections
(`DELETE /accounts/${ACCOUNT_ID}/cfd_tunnel/<id>/connections` on the Cloudflare
API) before restarting the connector.

### Known limits

- The API keeps `CPDI_ENVIRONMENT=development`: production mode refuses to bind
  the API to `0.0.0.0` (`packages/cpdi-config/src/cpdi_config/models.py`), and the
  pod must listen on its pod address for the Service to reach it.
- `PUBLIC_BASE_URL` and `CORS_ALLOWED_ORIGINS` keep their LAN values. The API reads
  `PUBLIC_BASE_URL` only to require HTTPS in production mode. CORS concerns only
  browser pages on another origin: server-to-server clients send no `Origin`, and
  the API refuses a write only when it carries an `Origin` outside the allowlist.
  When a browser front end calls the API, add its origin to `CORS_ALLOWED_ORIGINS`
  in a release step of its own: the rollout tooling adds new ConfigMap keys but
  refuses changed values (`UNEXPECTED_CONFIG_DRIFT`).
- The host-less LAN rule stays, because an Ingress host cannot be an IP address,
  so the LAN address answers whatever Host header it receives. Through the
  tunnel only `api.hyper.exposed` reaches the cluster: Cloudflare routes no other
  hostname to it.
- A LAN client can send `Host: api.hyper.exposed` to the LAN address with a
  `CF-Connecting-IP` of its choice and so pick its edge bucket. The API's own
  limit still keys that request on the LAN address, because it did not enter
  through a connector.
- One connector on Thinker: a Thinker or home-internet outage takes the public
  address down (error 1033), as it takes down the LAN service.

## Pilot resource envelope

| Process | CPU request/limit | Memory request/limit |
| --- | ---: | ---: |
| Analyst web and read-only BFF | 0.02 / 0.25 | 48 MiB / 256 MiB |
| API, each of public and internal containers | 0.10 / 0.75 | 512 MiB / 2 GiB |
| Dagster code and run execution | 0.25 / 2.0 | 512 MiB / 3 GiB |
| Dagster web | 0.05 / 0.25 | 128 MiB / 512 MiB |
| Dagster daemon | 0.10 / 0.50 | 256 MiB / 1 GiB |
| ClamAV on Thinker | 0.05 / 1.0 | 1280 MiB / 3 GiB |
| Cloudflare tunnel connector on Thinker | 0.02 / 0.20 | 32 MiB / 256 MiB |

These live requests and limits were rechecked on October 2; the tunnel connector
row comes from its manifest (CEN-147). Limits can exceed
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

Do not expose Dagster. The LAN does not depend on Cloudflare; the public API
address is described in [Public address](#public-address). The Kustomize set
includes the tunnel connector, so the bootstrap applies it too. Without the
`cloudflared-tunnel-token` Secret its pod waits in `CreateContainerConfigError`
and the public address answers error 1033, while the LAN keeps working.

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

## Retained tables (SECOP) refresh

The six SECOP II tables are copied into the store at `/srv/cpdi/work/tables` by
`python -m ops.runtime.retained_tables` (format and store layout:
[`docs/RETAINED_TABLES.md`](../../docs/RETAINED_TABLES.md)). Two
CronJobs run it on Pegasus with the API image, 3 GiB / 2 CPU,
`concurrencyPolicy: Forbid` and the node lock
`/srv/cpdi/work/locks/heavy-jobs.lock` shared with the geographic refresh, so
heavy builds never overlap:

| CronJob | America/Bogota | Tables | Deadline |
| --- | --- | --- | --- |
| `retained-tables-nightly.yaml` | 04:30 | bids, suppliers, processes, contracts | 4 h |
| `retained-tables-evening.yaml` | 21:00 | plans, contract changes | 5 h 50 min |

Each refreshes its tables one at a time. Processes and contracts change every
night and are reloaded in full, which takes most of the nightly window; plans
reload only when the source changed, and contract changes (29.4M rows) fetch
only changed rows except for their weekly full reconcile, which alone takes
hours. That is why plans and contract changes have their own evening window.
An optional Socrata app token is read from the secret `cpdi-socrata-app-token`
(key `app_token`) when it exists.

Both CronJobs ship suspended and outside `kustomization.yaml`. Load each table
once with the one-table Job below, then activate them per release with the
accepted API tag:

```bash
for name in nightly evening; do
  sed s/ACCEPTED_API_TAG/sha-.../ ops/kubernetes/retained-tables-$name.yaml | kubectl apply -f -
done
kubectl -n cpdi create job retained-tables-manual-$(date +%Y%m%d%H%M) \
  --from=cronjob/retained-tables-nightly
kubectl -n cpdi logs -f job/retained-tables-manual-...   # one JSON receipt per table
kubectl -n cpdi patch cronjob retained-tables-nightly -p '{"spec":{"suspend":false}}'
kubectl -n cpdi patch cronjob retained-tables-evening -p '{"spec":{"suspend":false}}'
```

Unsuspend only after the manual run's final line reads `"status": "done"` with
no table `failed`.

**Run one table by hand** (a first load, or a rerun after a fix):

```bash
sed -e s/ACCEPTED_API_TAG/sha-.../ -e s/TABLE_ID/secop.contracts/ \
  -e s/TABLE_JOB/contracts-$(date +%Y%m%d%H%M)/ \
  ops/kubernetes/retained-tables-refresh.yaml | kubectl create -f -
```

Run one table at a time: a second Job waits up to an hour for the node lock and
then fails with `HEAVY_JOB_BUSY`. Add `--full` to the arguments to ignore the
unchanged-source skip and the incremental state.

**Read a failed run.** Every table prints one JSON receipt; a failed table has
`"status": "failed"` and a `code`, and keeps serving its previous revision. The
store keeps the same evidence after the pod is gone:

```bash
kubectl -n cpdi exec deploy/cpdi-api -c api -- \
  python -m ops.runtime.retained_tables status --root /srv/cpdi/work/tables
```

`status` shows, per table, the served revision, whether it still matches the
code (`servable`), the last attempt's phase and code, and `stale_since` /
`stale_reason` while attempts keep failing. Common codes:
`TABLE_SOURCE_SCHEMA_CHANGED` (a reviewed field was removed or retyped: update
the definition), `TABLE_SOURCE_CHANGED_DURING_SNAPSHOT` (SECOP was reloading
twice in a row; the next run retries), `TABLE_ROWS_UNRECONCILED` (fetched rows
differ from the source count in a year window), `TABLE_SOURCE_COUNT_INVALID` or
`FETCH_RETRIES_EXHAUSTED` (datos.gov.co timed out), `TABLE_REFRESH_DEADLINE`
(the run's time ran out before this table finished; the next run retries),
`HEAVY_JOB_BUSY` (another heavy job held the node lock for over an hour) and
`TABLE_REFRESH_INTERRUPTED` (the previous run was killed; settled automatically).
Add `--verify` to re-hash every served file.

**Roll a table back** to the other retained revision (`status` lists both):

```bash
kubectl -n cpdi exec deploy/cpdi-api -c api -- python -m ops.runtime.retained_tables \
  rollback --root /srv/cpdi/work/tables --table secop.contracts --revision 20261003T093000Z-...
```

Rollback re-hashes the revision before pointing `current.json` at it. The next
successful refresh publishes a new revision and the older one is pruned. To keep
a rolled-back table from being replaced, first suspend the CronJob that
refreshes it.

## Truthful limitations

- This is a non-production pilot with no backup or off-host recovery claim.
- One Pegasus failure stops the application and data plane.
- The public API address serves a development-mode API from this pilot; see the
  [known limits](#known-limits) of the public address.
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
