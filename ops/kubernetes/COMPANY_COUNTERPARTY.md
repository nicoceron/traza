# Company 360 on-demand lane

Status: runtime lane deployed on the home K3s pilot at release
`sha-81d0858a30dae054152e0a3f028b5b42be42a465`. A fresh bounded organization
run was reconciled and promoted for this exact release, so Company 360
analytical views and entity reads are active. The checked-in static manifests
still contain no activation path; a clean bootstrap therefore fails closed and
requires a new reviewed promotion.

The lane is deliberately selective. It does not ingest the complete 8,390-record
current Socrata catalog. An operator submits one company identifier and period;
the runner discovers the exact allowlisted source records, preserves immutable
raw evidence, validates and links the bounded observations, writes ten atomic
Gold commits, and removes transient Silver data. The API reads only the reviewed
Gold views activated for the same immutable release.

```text
operator on Thinker
        -> Kubernetes API
        -> one suspended, fixed-name Job on Pegasus
        -> bounded P21 source/evidence/quality/graph pipeline
        -> retained raw evidence + Gold snapshots on /srv/cpdi
        -> release-evidence promotion
        -> authenticated API queries and entity review
```

## Placement and safety

- The fixed Job name is a cluster-wide single-run guard. `parallelism`,
  `completions`, every writer limit, and Dagster concurrency are one.
- The Job starts suspended. Creating the object and authorizing execution are
  separate operator actions.
- The Job requires both `cpdi.platform/role=data` and
  `cpdi.platform/storage=large`; the retained `cpdi-data` PVC and immutable PV
  affinity keep all state on Pegasus.
- `backoffLimit: 0` prevents an automatic duplicate source run.
- Source work is bounded to 5,000 rows, 25,000,000 bytes, and one page per
  allowlisted request. A bound or evidence failure stops the run.
- The company identifier is supplied through the per-run Secret only. It is
  copied into the container's memory-backed private secret directory and is not
  placed in a ConfigMap, command line, receipt, or log.
- Candidate identity matches and inferred relationships stay review-required.
  Name-only matches cannot merge entities or support a compliance conclusion.
- Supersociedades financial rows and SECOP contract rows are optional evidence,
  not prerequisites for a valid exact-identifier company profile. A zero-row
  bounded lookup is retained as source evidence, materializes an empty typed
  Gold snapshot, and must carry the corresponding review-required absence
  signal before promotion. Absence never becomes a legal-status or no-contract
  conclusion.
- The Job has no Service, Ingress, listener, public port, backup sidecar, or
  backup volume.

## Run one bounded request

The stable `cpdi-entity-secrets` Secret must already exist. Create the per-run
identifier file outside the repository with mode `0600`, then create immutable
request objects:

```bash
COMPANY_COUNTERPARTY_NIT_FILE=/absolute/private/path/company_nit
COMPANY_COUNTERPARTY_PERIOD_START=YYYY-MM-DD
COMPANY_COUNTERPARTY_PERIOD_END=YYYY-MM-DD

test "$(stat -f '%Lp' "${COMPANY_COUNTERPARTY_NIT_FILE}" 2>/dev/null || \
  stat -c '%a' "${COMPANY_COUNTERPARTY_NIT_FILE}")" = "600"

kubectl -n cpdi create secret generic company-counterparty-request-secret \
  --from-file=company_nit="${COMPANY_COUNTERPARTY_NIT_FILE}"
kubectl -n cpdi patch secret company-counterparty-request-secret \
  --type=merge -p '{"immutable":true}'
kubectl -n cpdi create configmap company-counterparty-request \
  --from-literal=period_start="${COMPANY_COUNTERPARTY_PERIOD_START}" \
  --from-literal=period_end="${COMPANY_COUNTERPARTY_PERIOD_END}" \
  --from-literal=refresh_catalog=false
kubectl -n cpdi patch configmap company-counterparty-request \
  --type=merge -p '{"immutable":true}'
```

Use `refresh_catalog=true` only for an empty catalog or an explicit refresh.
Validate the exact object before creating it:

```bash
kubectl create --dry-run=client --validate=strict \
  -f ops/kubernetes/company-counterparty-job.yaml
kubectl create --dry-run=server --validate=strict \
  -f ops/kubernetes/company-counterparty-job.yaml
kubectl -n cpdi create -f ops/kubernetes/company-counterparty-job.yaml
kubectl -n cpdi get job company-counterparty-run -o wide
```

Confirm no incompatible writer is active, inspect the suspended Job, and only
then cross the execution boundary:

```bash
kubectl -n cpdi describe job/company-counterparty-run
kubectl -n cpdi patch job/company-counterparty-run \
  --type=merge -p '{"spec":{"suspend":false}}'
kubectl -n cpdi wait --for=condition=complete \
  job/company-counterparty-run --timeout=30m
```

Do not print the Job log into a shared transcript. Reconcile its secret-free
run receipt, source revisions, raw evidence, ten Gold commit receipts, and
transient cleanup before another run.

Generate the checked, secret-free release candidate receipt while the completed
Job still exists. The reconciler reads the log only in memory, drops the
provider bridge rows, executes all five closed approved queries against the
committed Gold snapshot, cross-checks zero-row source limitations, and writes
only the privacy-scanned evidence object:

```bash
ops/kubernetes/reconcile_company_counterparty.py \
  --output /absolute/path/company-counterparty-verification.json \
  --release-id sha-<deployed-commit>
```

Company 360 Gold tables use reviewed `merge` contracts so one customer's
materialization never erases another's. Promotion therefore requires the new
run's exact source revisions to be a subset of the current cumulative Gold
lineage, validates that the relevant contracts are still `merge`, and proves
the selected materialization independently through all five scoped approved
queries. It does not interpret historical revisions as evidence for the new
company.

## Promote reviewed output

Kustomize intentionally does not contain `CPDI_API_ACTIVATION_FILE`: on a clean
deployment the file does not exist until a successful materialization has been
reviewed. After reconciliation, run the checked-in promotion workflow:

```bash
ops/kubernetes/promote-company-counterparty.sh
```

The workflow verifies the live release, current Gold quality snapshot, source
revisions, and approved-view registry; invokes the repository's official
release-evidence stage inside the Dagster code pod; validates the generated
manifest and hash; patches `CPDI_API_ACTIVATION_FILE`; rolls the API; and proves
that `analytical_query` and `entities` are no longer degraded. A later
`ops/kubernetes/bootstrap.sh` intentionally removes an existing runtime promotion
before applying a static release, so rerun this step after every new accepted
materialization or release. A plain `kubectl apply -k ops/kubernetes` is not a
promotion-cleanup command because server-side fields added after the prior apply
can be preserved.

Finally remove only the per-run control objects:

```bash
kubectl -n cpdi delete secret company-counterparty-request-secret \
  --ignore-not-found
kubectl -n cpdi delete configmap company-counterparty-request \
  --ignore-not-found
kubectl -n cpdi delete job company-counterparty-run --ignore-not-found
```

These commands do not delete `/srv/cpdi`. The PV reclaim policy is `Retain`.
There is intentionally no backup claim for this pilot.

## Current accepted live proof

The 2026-09-02 release-bound run reused the accepted current catalog and issued
four one-page bounded source requests: one Supersociedades company-profile
lookup, a SECOP provider-registry lookup plus reverse verification, and one
SECOP contracts lookup. It observed four company-profile source rows, two
provider bridge observations, and 478 contract rows. Ten Gold commits published
175 entity profiles, 20 financial observations, 956 procurement observations,
478 relationships, 3,773 review-required match candidates, one review signal,
and 6,057 composite lineage rows.

All five approved views were queried after commit and returned evidence: one
profile row, 20 financial rows, 956 procurement rows, 478 relationship rows,
and one review-signal row. None was truncated. Raw evidence was retained and
transient Silver was deleted. Four optional CIIU values were quarantined rather
than coerced. The tracked receipt contains no company identifier, name,
credential, raw row, or raw source value. See
[`company-counterparty-k3s-verification-2026-09-02-81d0858.json`](../../releases/native_stack_r1/company-counterparty-k3s-verification-2026-09-02-81d0858.json).

The activation manifest is release-bound at
`/srv/cpdi/work/release-evidence/sha-81d0858a30dae054152e0a3f028b5b42be42a465/activation-manifest-with-dane.json`.
Removing the per-run Job, Secret, and ConfigMap after acceptance did not delete
the retained evidence or cumulative Gold state.

## Historical accepted live proof

The 2026-08-31 home-cluster run reached a terminal 8,391-record catalog scan and
published ten atomic Gold commits. Authenticated API acceptance observed five
financial rows, two procurement rows, one company profile, one relationship,
two review signals, and 19 lineage records. An incorrect materialization ID
returned zero rows, entity detail required authentication, and every returned
result carried evidence. Raw values, company identifiers, names, and credentials
are excluded from the tracked receipt.

See
[`company-counterparty-k3s-verification-2026-08-31.json`](../../releases/native_stack_r1/company-counterparty-k3s-verification-2026-08-31.json)
for the exact secret-free evidence of that older immutable release. It must not
be used to activate the current release.
