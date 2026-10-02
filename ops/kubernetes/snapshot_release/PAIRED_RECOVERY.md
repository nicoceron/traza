# Paired application and catalog recovery

This optional operator mode covers `app.sqlite` (P05) and `catalog.sqlite`
(P04) together. It does not back up DuckLake or its Parquet files. Existing
commands default to `--recovery-mode app-only`; catalog migration changes require
`--recovery-mode app-catalog` on plan, backup, rollout and verification commands.
The immutable rollout plan binds the choice. Maintenance derives it from that
plan. Neither mode permits DuckLake SQL migration changes.

Paired mode permits additive catalog migrations only, retains the prior migration
checksums, and requires unchanged lake runtime source and dependency lock. The
prior helper records actual DuckDB native-library and extension hashes; promotion
checks the new image before starting application code. DuckLake metadata is read
through SQLite without attaching DuckDB and must remain unchanged through
promotion, application, pretraffic acceptance and restoration. Changed metadata
requires a broader recovery procedure; this mode must not claim it restored the
lake. These guards do not back up or authorize deletion of lake data files.

Every backup requires the existing closed ingress/Services, suspended PVC
CronJobs, drained Dagster runs and PVC Jobs, zero runtime Deployments and owned
ReplicaSets, and no remaining writer pods. One prior-image helper fingerprints
both live stores before copying either, uses SQLite online backup for each, then
checks both live stores again. Each copy must have integrity `ok`, the exact
prior migration IDs and checksums, and the same canonical content fingerprint.
The immutable receipt binds both files, their hashes and sizes, prior activation,
lake metadata/runtime, the maintenance receipt and the rollout plan. Partial
copies never produce an accepted pair. Failed attempts are retained.

Online backup includes committed WAL content. Only the copies are converted to
DELETE journal mode. Never copy a live main file alone or discard a live WAL.
SQLite guarantees atomicity within one WAL database, not across attached WAL
databases; writer quiescence supplies the common backup interval. See SQLite's
[online backup](https://www.sqlite.org/backup.html),
[WAL](https://www.sqlite.org/wal.html) and
[multi-database transaction](https://www.sqlite.org/lang_attach.html) contracts.

Paired rollback first records a durable local restore intent, then validates
both backup files and stages both replacements. A durable PVC journal binds the
exact pair and inventories failed main/WAL/SHM/journal files before moving any.
The helper preserves those files and installs the replacements with atomic
per-file renames and directory fsync. This is a recoverable two-file operation,
not an atomic two-file rename. An interruption blocks startup and reopening.
An explicit restore retry must use the same stamp, backup receipt and plan;
reconciliation only resumes that journal after repeating writer-absence checks.
It refuses changed or missing evidence, unexpected live writes and a different
backup pair. Successful rollback requires both restored databases verified and
the prior Kubernetes configuration restored with existing compare-and-swap
checks. Prior-image pretraffic acceptance remains mandatory.

Any `public-writes-open.json` marker under any plan directory permanently forbids
backup restoration, including after an uncertain reopen. A normal source
generation rollback after reopening is a new authorized catalog promotion, not
restoration of old app or catalog state.

P04 owns accepted/previous generation pointers and the authoritative promotion
receipt in one catalog transaction. P05 audit may be a recoverable projection;
the two databases are not transactionally atomic together. Immutable generation
files referenced by either retained database must remain available, including
prior generations. This mode does not back up those files or allow garbage
collection. Generation readers/promotion must verify their content hashes and
reject symlinks and paths outside the configured root. All database, backup,
restore and runtime-library paths used by the recovery helper reject symlinks in
every component. DuckLake likewise separates its metadata catalog from data
files; see its [backup and recovery guide](https://ducklake.select/docs/stable/duckdb/guides/backups_and_recovery).

No Kubernetes execution, off-host recovery, storage-loss recovery or live
cutover is established by offline operator tests. Retain the old images, frozen
contexts, receipts, generation files and backup pair until a separately reviewed
retention policy permits removal.
