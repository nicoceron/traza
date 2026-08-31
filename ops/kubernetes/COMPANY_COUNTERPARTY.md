# Company-counterparty on-demand pilot

Status: design-only and suspended by default. This file is not included in the
existing Kustomize set and was not applied to the cluster.

## Decision

Use the smallest control path that keeps the existing CPDI data and writer
boundaries explicit:

```text
operator shell on Thinker
        -> Kubernetes API
        -> suspended runner Job on the data-labelled node
        -> bounded P21 company-counterparty CLI/runtime
        -> retained data and receipts on Pegasus
```

`company-counterparty-job.yaml` is a one-shot P21 runtime runner, not a new
API deployment. It invokes the worktree's bounded
`cpdi_orchestration.company_counterparty_cli` through the image's secure
entrypoint. It has no Service, Ingress, listener, port-forwarding step, backup
sidecar, or backup volume. The fixed-name Job is created suspended so creating
the object and allowing a run are separate operator decisions. The fixed name
is also the cluster-wide single-run guard: Kubernetes rejects a second company-
counterparty Job while the first object exists.

The existing retained `cpdi-data` PVC is mounted read-write at `/srv/cpdi`. Its
PV's immutable local-node affinity keeps the fat state on Pegasus. The Job also
requires the existing `cpdi.platform/role=data` and
`cpdi.platform/storage=large` labels, so a mislabeled small node is not an
acceptable fallback. The Job control path is light; the bounded CLI is the
data-processing workload and writes only through the configured P21 services.

## Important current gap

The current live image is the pinned `sha-c2f6dc8e236e0fef6150bc05343aea61982ce1b3`
release. The worktree now contains the company-counterparty CLI/runtime, but
that implementation is not in the live release image. Therefore this artifact
must remain suspended. It is not a claim that the lane is deployed or runnable.

Before any future execution, separately reviewed P21/runtime and operational
gates must:

1. publish/import a new immutable image containing the CLI, runtime stage, and
   activation data, then update this new template to the exact verified image
   or release ID;
2. verify that the bounded source, raw-evidence, quality, and graph services
   retain their one-writer, single-run, and idempotency constraints when
   invoked directly by the CLI rather than queued by a Dagster schedule;
3. provision the per-run `company-counterparty-request-secret` out of band with
   only the reviewed `company_nit`; `bootstrap.sh` creates the separate stable
   `cpdi-entity-secrets` key used by both writers and API readers; and
4. reconcile the run receipt, source/revision state, and retained output after
   every attempt before allowing another Job.

No secret value belongs in this file, in the request ConfigMap, or in a
command line copied into shell history. The existing `cpdi-runtime-secrets`
Secret is mounted using the same secure-entrypoint convention as the live
Dagster workloads. The company NIT is copied into the container's private,
memory-backed `/tmp/cpdi-secrets` volume before the CLI runs, and the identifier
key is copied there by the image entrypoint.

The request ConfigMap is intentionally an external per-run input. It contains
only the non-secret `period_start`, `period_end`, and `refresh_catalog` keys
consumed by the runner. The manifest keeps the current bounded defaults of
5,000 rows, 25,000,000 bytes, and one source page. Do not place credentials or
a NIT in the ConfigMap. Both request objects are made immutable before the Job
is created and are deleted after the run is reconciled.

## Read-only capability observations (2026-08-30)

These are observations from the live cluster, not deployment claims:

| Item | Observation |
| --- | --- |
| K3s | Kubernetes `v1.36.4+k3s1`, `linux/amd64` |
| `pegasus` | Ready worker; `cpdi.platform/role=data`, `cpdi.platform/storage=large`; 4 allocatable CPUs and 7,505,624 KiB allocatable memory |
| `thinker` | Ready control-plane/worker; `cpdi.platform/role=brain`; 4 allocatable CPUs and 11,532,624 KiB allocatable memory |
| Persistent storage | `cpdi-data` Bound to `cpdi-pegasus-data`, 300 GiB, `ReadWriteOnce`; local path `/srv/cpdi`; reclaim policy `Retain` |
| Storage class | `cpdi-pegasus-local`, no-provisioner, `WaitForFirstConsumer`, `Retain` |
| Company-counterparty input Secret | `company-counterparty-request-secret` absent from `cpdi`; it remains a per-run operator input |
| Current CPDI pods | API, Dagster code/web/daemon all Ready on Pegasus; no CPDI Jobs exist |
| Current services | API, Dagster code, and Dagster web are `ClusterIP`; Traefik is the LAN `LoadBalancer` edge |
| Metrics | Thinker reported 251m CPU / 1,220 MiB; Pegasus metrics were unavailable at inspection time |
| Scheduling safety | Neither node had a taint; both reported no memory, disk, or PID pressure |

The current API pod is on Pegasus, while Traefik runs on Thinker and routes the
LAN `cpdi.local` ingress. This change does not silently relocate that API to
Thinker: doing so would require a separate stateless control/API contract and
RBAC path, and the current API owns SQLite state on the Pegasus-local PVC.

## Future operator path

Run these commands only after the image, runtime, and secret gates above are
complete. The commands below are documented for the operator on Thinker. Only
the two dry-run validation commands were executed while preparing this change;
no ConfigMap, Job, or running workload was created or changed.

1. Confirm `cpdi-entity-secrets` exists, then provision
   `company-counterparty-request-secret` through the approved secret mechanism.
   It must provide only the `company_nit` key; do not put its value in this
   repository, a ConfigMap, or shell history. Then create the reviewed,
   non-secret request ConfigMap:

   ```bash
   COMPANY_COUNTERPARTY_NIT_FILE="/absolute/private/path/company_nit"
   COMPANY_COUNTERPARTY_PERIOD_START="YYYY-MM-DD"
   COMPANY_COUNTERPARTY_PERIOD_END="YYYY-MM-DD"
   test "$(stat -c '%a' "${COMPANY_COUNTERPARTY_NIT_FILE}")" = "600"
   kubectl -n cpdi create secret generic company-counterparty-request-secret \
     --from-file=company_nit="${COMPANY_COUNTERPARTY_NIT_FILE}"
   kubectl -n cpdi patch secret company-counterparty-request-secret \
     --type=merge -p '{"immutable":true}'
   kubectl -n cpdi create configmap company-counterparty-request \
     --from-literal=period_start="${COMPANY_COUNTERPARTY_PERIOD_START}" \
     --from-literal=period_end="${COMPANY_COUNTERPARTY_PERIOD_END}" \
     --from-literal=refresh_catalog="false"
   kubectl -n cpdi patch configmap company-counterparty-request \
     --type=merge -p '{"immutable":true}'
   ```

   Replace the placeholders only in the operator's local shell. Set
   `refresh_catalog=true` only for the first run on an empty catalog or an
   explicit catalog refresh. Because both request objects are immutable, a
   changed request requires deleting and recreating them before a Job exists.

2. Validate only the fixed-name, suspended object:

   ```bash
   kubectl create --dry-run=client --validate=strict \
     -f ops/kubernetes/company-counterparty-job.yaml
   kubectl create --dry-run=server --validate=strict \
     -f ops/kubernetes/company-counterparty-job.yaml
   ```

3. Confirm no existing company-counterparty or incompatible CPDI writer is
   active, then create the still-suspended Job:

   ```bash
   kubectl -n cpdi get job company-counterparty-run -o wide
   kubectl -n cpdi create -f ops/kubernetes/company-counterparty-job.yaml
   kubectl -n cpdi get job company-counterparty-run -o wide
   ```

4. Inspect the Job and confirm no incompatible writer is active. Only then
   resume the fixed Job. The patch is the deliberate execution boundary:

   ```bash
   kubectl -n cpdi describe job/company-counterparty-run
   kubectl -n cpdi patch job/company-counterparty-run \
     --type=merge -p '{"spec":{"suspend":false}}'
   kubectl -n cpdi wait --for=condition=complete \
     job/company-counterparty-run --timeout=30m
   kubectl -n cpdi logs job/company-counterparty-run
   ```

5. Treat a failed Job as failed. Do not retry by deleting and recreating it
   until the run receipt, source/revision idempotency, and retained graph/lake
   state are reconciled. `backoffLimit: 0` prevents an automatic duplicate
   launch. After successful reconciliation, remove the per-run inputs; the
   five-minute TTL removes only the completed Job object—not `/srv/cpdi` data:

   ```bash
   kubectl -n cpdi delete secret company-counterparty-request-secret
   kubectl -n cpdi delete configmap company-counterparty-request
   ```

There is no port-forwarding command here. The pilot remains LAN-only and
non-production, with no backup or off-host recovery claim by decision.
