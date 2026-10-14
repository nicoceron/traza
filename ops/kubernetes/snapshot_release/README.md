# Reusable content-snapshot operators

Run these modules from the repository root with Python 3.12 (`uv run python -m …`).
Each command requires an **absolute, existing, canonical `--snapshot` directory**.
Release identities come from its `source-snapshot.json` and `release-plan.json`;
no command infers the current release from the script's directory or a dated name.
Keep receipts under ignored `artifacts/releases/`; do not copy operator programs
into every new release directory.

The source of these operators is the reviewed September 30 integration tooling.
Existing historical scripts and receipts remain evidence of what ran then. These
modules preserve the exclusive outputs, complete OCI chain verification, scan
policy, compare-and-swap patches, fresh backup fingerprint and rollback restore.
The cutover now fences traffic and all writers before backup or promotion.
Post-rollout migration expectations come
from the frozen context's file inventory instead of a fixed migration count.

## Freeze, build and verify

For this home-cluster workspace, execute image builds, image runtime checks,
vulnerability scans and full test suites on **Pegasus**, through SSH. The Mac is
memory-constrained; use it for editing and lightweight orchestration only. Run
heavy jobs serially with a bounded resource budget, leaving capacity for the
existing cluster workloads. Do not start Docker Desktop or local containers for
this project. Prepare the supported build tooling on Pegasus before running the
commands below; K3s containerd alone cannot build Dockerfiles.

Use the existing `package-content-snapshot.py` and `prepare-snapshot-release.py`
as described in [the release contract](../../../docs/CONTENT_SNAPSHOT_RELEASE.md).
The packager includes this versioned tooling in the frozen context. Record any
later operator-tool change separately; it is not part of an already-frozen image.

```bash
snapshot_dir=/absolute/path/to/artifacts/releases/my-release/snapshot
uv run python -m ops.kubernetes.snapshot_release.verify_oci_chain \
  --snapshot "$snapshot_dir" --context-only
uv run python -m ops.kubernetes.snapshot_release.build_images api --snapshot "$snapshot_dir"
uv run python -m ops.kubernetes.snapshot_release.build_images dagster --snapshot "$snapshot_dir"
uv run python -m ops.kubernetes.snapshot_release.build_images web --snapshot "$snapshot_dir"
uv run python -m ops.kubernetes.snapshot_release.check_image_runtime --snapshot "$snapshot_dir"
uv run python -m ops.kubernetes.snapshot_release.scan_images --snapshot "$snapshot_dir"
uv run python -m ops.kubernetes.snapshot_release.verify_oci_chain \
  --snapshot "$snapshot_dir" api dagster web --finalize
```

Builds use the frozen tarball, never push images, and retain their logs. A failed
build needs an explicit `--attempt retry1` (through `retry9`); existing success
receipts and archives are never overwritten. `--no-save` is a build-only trial;
`--save-existing` later archives only the exact image ID recorded by that trial.

The offline runtime check starts the exact recorded API and Dagster image IDs
with no network, no host mounts, a read-only root, an unprivileged user and one
temporary memory filesystem. It verifies frozen P22 file hashes, imports every
P22 Python module except the stateful API entrypoint, compares the generated
current OpenAPI hash and initializes a disposable application database with the
exact frozen migration IDs/checksums and a passing integrity check. This replaces
dated import scripts and fixed migration counts. It does not open retained
application state, prove provider connectivity or replace pretraffic startup.
Failures retain their logs; `--attempt retry1` through `retry9` writes a separate
attempt and never overwrites the failed one.

The scanner writes full Trivy reports exclusively. Critical findings, fixable
high findings and unfixed application-package high findings block both scanning
acceptance and rollout. Unfixed OS-package highs retain the existing bounded LAN
pilot policy and are listed in `image-scan-receipt.json`; this is not production
security approval. Reports from failed attempts remain intact.

The OCI verifier checks every frozen source file, every image archive blob, all
descriptor sizes, index → linux/amd64 manifest → config identity, layer hashes and
the exact context labels. Finalization requires all three service receipts and
unchanged archive identities.

## Plan, close traffic, drain and back up

Prepare import Jobs with the explicit live prior release and retained manifest.
The preparer writes a non-executable `promotion-template.json` envelope. Only
`rollout promote` creates the promotion Job after checking a quiesced backup;
new Dagster promotion initializes state and must never precede that backup.
Transfer and compare full hashes before importing the images and provenance.

```bash
prior_identity=/absolute/path/to/prior/snapshot/oci-runtime-identity.json
uv run python -m ops.kubernetes.snapshot_release.rollout plan \
  --snapshot "$snapshot_dir" --prior-identity "$prior_identity"
```

Review `plan/kubectl-diff.txt`, rendered manifests, `rollout-plan.json` and
`rollback-plan.json`. The plan proves image/config patches against the frozen
manifests and current Kubernetes defaults. The prior source archive and all three
prior OCI identities are required. A read-only trial can use
`--allow-missing-scans`; mutating commands always enforce the scan gate.

```bash
uv run python -m ops.kubernetes.snapshot_release.maintenance close --snapshot "$snapshot_dir"
uv run python -m ops.kubernetes.snapshot_release.maintenance quiesce --snapshot "$snapshot_dir"
uv run python -m ops.kubernetes.snapshot_release.backup_app_state \
  --snapshot "$snapshot_dir" --prior-identity "$prior_identity"
```

Closing redirects the recorded ingresses to an absent maintenance Service,
fences web and Dagster UI Services, suspends PVC CronJobs and stops the Dagster
daemon. `quiesce` refuses until Dagster queued/active runs and PVC Jobs have
drained, then closes the API Service and scales all five runtimes to zero. It
checks pod disappearance, not just requested replicas. It never cancels an
active run. Preserve interrupted-run journals and reconcile the live state
against completed receipts before retrying, as described below.

A failure before quiesce mutations can be retried after the existing runs drain.
A mutation journal without its completed receipt requires explicit live-state
reconciliation; do not delete the journal or blindly repeat the command. A plan
retry uses a new `--plan-dir plan-retry1`, carried through every subsequent
command. Any reopen marker in any plan directory permanently prohibits restoring
this release's old backup.

The default `--recovery-mode app-only` backs up **app.sqlite only** and refuses
catalog/DuckLake migration inventory changes. For additive P04 catalog migrations,
the explicit `--recovery-mode app-catalog` backs up and restores app.sqlite and
catalog.sqlite as one bound recovery set. Carry that flag through `rollout plan`,
backup, every rollout command and `verify_release`; maintenance derives the mode
from the immutable plan. Omission cannot downgrade a paired plan. The historical
`app-state-backup.json` filename remains; its paired-mode receipt names both files.

Read [paired recovery and its limits](PAIRED_RECOVERY.md) before selecting that
mode. Both modes refuse DuckLake schema changes. Paired mode also verifies
unchanged lake runtime source/dependencies, actual native/extension bytes and
unchanged DuckLake metadata during the closed cutover. Neither mode backs up
DuckLake data or immutable company-directory generation files. Those files must
remain retained and hash-verified; this mode authorizes no garbage collection.

The backup runs one bounded stdlib Job using the exact prior API image with only
data/tmp mounts. It verifies integrity, prior migrations, file SHA-256, canonical
content and the prior activation hash while no runtime writer exists. A failed
backup attempt remains evidence; an explicit `--attempt retry1` through `retry9`
creates a new receipt before any promotion Job exists. Select that exact receipt
with `--backup-receipt app-state-backup.retry1.json` in later commands.

Prior-image helpers retain the Job UID returned by creation, then poll that exact
Job with a 300-second observation deadline and bounded reads. `Failed` or
`FailureTarget` ends polling immediately;
Job/pod snapshots and bounded pod logs remain beside the requested manifest.
Diagnostic capture can add up to 30 seconds per command after failure detection.
Missing/replaced/terminating Jobs cannot count as success. Failure detection does
not prove the pods stopped: a retry still requires the normal quiescence check,
a new explicit attempt, and retained evidence. No helper automatically retries,
cancels or deletes a Job. See [Kubernetes Job conditions](https://kubernetes.io/docs/concepts/workloads/controllers/job/#terminal-job-conditions).

## Promote, patch at zero and verify before opening

```bash
uv run python -m ops.kubernetes.snapshot_release.rollout promote \
  --snapshot "$snapshot_dir" --prior-identity "$prior_identity"
uv run python -m ops.kubernetes.snapshot_release.rollout apply \
  --snapshot "$snapshot_dir" --prior-identity "$prior_identity" \
  --i-have-reviewed-kubectl-diff
uv run python -m ops.kubernetes.snapshot_release.rollout start \
  --snapshot "$snapshot_dir" --prior-identity "$prior_identity"
uv run python -m ops.kubernetes.snapshot_release.verify_release \
  --snapshot "$snapshot_dir" --prior-oci-identity "$prior_identity" --phase pretraffic
```

Promotion verifies the fresh backup, unchanged pre-promotion state and exact
mounted helper/identity bytes before loading the new runtime. Its receipt binds
the resulting state fingerprint and activation hash. `apply` verifies that
post-promotion state with another bounded prior-image reader, checks maintenance
again, and sends compare-and-swap config/image patches while replicas remain
zero. Closing Services does not relax old-value or resource-version tests; the
API port patch keeps the maintenance selector. `start` launches four runtimes
behind closed traffic; the daemon stays stopped.

The pretraffic verifier checks OCI identities, migrations/checksums, activation,
internal API/callback health, scanning, the static gateway manifest and direct
API pod probes from inside the closed deployment. Full BFF acceptance follows
reopening in posttraffic verification. It records current deployment/config resource versions and
hashes of the exact maintenance and rollout receipts. Use its returned path:

```bash
uv run python -m ops.kubernetes.snapshot_release.maintenance reopen \
  --snapshot "$snapshot_dir" --acceptance /absolute/path/to/pretraffic-receipt.json
uv run python -m ops.kubernetes.snapshot_release.verify_release \
  --snapshot "$snapshot_dir" --prior-oci-identity "$prior_identity" \
  --phase posttraffic --lan http://actual-ingress-address
```

Reopen requires fresh matching pretraffic proof and journals `public-writes-open`
**before** changing any launch/traffic fence. Thereafter, even an uncertain
reopen or failed posttraffic check forbids restoring the old database backup:
new writes may exist. Preserve state and use a newly reviewed forward repair.
Future PVC CronJobs remain suspended on normal reopen until their image and
source-refresh admission have separate validation; the receipt lists them.
Live browser and real-source workflow acceptance remain distinct gates. These
commands never insert synthetic product records.

## Recovery while traffic is still closed

If promotion, startup or pretraffic verification fails, preserve all journals
and inspect the exact cluster state. If runtime pods started, stop them using
`maintenance halt` before recovery; active PVC Jobs still cause refusal.

```bash
uv run python -m ops.kubernetes.snapshot_release.maintenance halt --snapshot "$snapshot_dir"
uv run python -m ops.kubernetes.snapshot_release.rollout rollback \
  --snapshot "$snapshot_dir" --prior-identity "$prior_identity" --stamp YYYYMMDDTHHMMSSZ
uv run python -m ops.kubernetes.snapshot_release.rollout start \
  --snapshot "$snapshot_dir" --prior-identity "$prior_identity" --rollback
uv run python -m ops.kubernetes.snapshot_release.verify_release \
  --snapshot "$snapshot_dir" --prior-oci-identity "$prior_identity" --phase pretraffic --rollback
uv run python -m ops.kubernetes.snapshot_release.maintenance reopen \
  --snapshot "$snapshot_dir" --acceptance /absolute/path/to/rollback-pretraffic.json --rollback
```

`rollback` verifies the retained backup's release, exact prior image/migrations,
content hash and maintenance binding before a prior-image helper moves failed
state/WAL files aside and restores the prior database. It restores the recorded
prior config/templates at zero replicas using current UID/resource-version and
whole-field tests, preserving closed Service selectors. It accepts only the
recorded old or planned new specs, so unrelated drift fails closed. Recovery
writes `rollback-restored.json` and requires prior-runtime pretraffic acceptance
before reopening. `restore-job` only emits a non-executable inspection envelope;
use the guarded `rollback` command for execution.

In paired mode an interrupted restore permanently blocks normal startup and
normal reopening for that snapshot. After inspecting the retained Job, logs and
state, and proving its helper is no longer active, repeat `rollback` with the
same plan, backup receipt and `--stamp`, plus `--resume-restore
--restore-attempt retry1` (through `retry9`). Each attempt creates a separate
bounded Job; the durable PVC intent allows only the same backup pair and retains
the failed main/WAL/SHM/journal files. No operator deletes an earlier Job or its
evidence. A successful paired restore requires `start --rollback` and fresh prior
pretraffic acceptance. Never remove a restore intent to unblock traffic.

Do not run prior readers against new state merely because the migration count
is unchanged: new application payload fields can also break an older reader.
The startup lock is an extra check, not a substitute for verified writer absence.

### Private-list removal receipts

The host-side `private_list_retention` module exports a pinned removal inventory
and verifies a separately governed candidate backup. It belongs to this operator
package; serving images do not include these Kubernetes recovery dependencies.

Paired restore validates the sealed candidate's private-list removal receipts,
tombstones and absence of match keys without opening a failed live database.
The permanent post-public-write rollback fence remains authoritative. Separate
disaster restore must also verify against an independently known-current, pinned
removal inventory; see [entry retention and restore limits](../../../docs/product/PRIVATE_LIST_ENTRY_RETENTION.md).
A self-consistent old backup is not proof that no later removal occurred.
