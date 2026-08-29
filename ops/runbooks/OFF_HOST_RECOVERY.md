# Off-host recovery drill

Production runs the pinned `cpdi-litestream` sidecar. It reproducibly builds
the official Litestream v0.5.16 release commit with a fixed Go toolchain and
dependency set, then places that static binary in a small shell-bearing wrapper
so Docker secret files can be read without putting credentials in Compose
environment values or logs. The wrapper fails closed when either secret is
missing, empty, or a symlink. The sidecar replicates:

- `/srv/cpdi/state/catalog.sqlite`
- `/srv/cpdi/state/app.sqlite`
- `/srv/cpdi/state/ducklake_catalog.sqlite`
- every recursive `/srv/cpdi/state/dagster/**/*.db` file

The production overlay sets `CPDI_LITESTREAM_REQUIRED=true` and the Dagster
preflight requires the config, S3 replica URI, credentials, and operator-owned
RPO/RTO limits. `LITESTREAM_ENABLED=true` and
`CPDI_LITESTREAM_REQUIRED=true` must agree in production; startup fails closed
when either flag is false or the replica contract is incomplete.

The systemd start path uses the production overlay, whose `build` entries are
disabled. Set all three image values in `/etc/cpdi/compose.env` to the exact
release image plus digest recorded by the release evidence, for example:

```text
CPDI_API_IMAGE=cpdi-api:r1@sha256:<api-image-digest>
CPDI_DAGSTER_IMAGE=cpdi-dagster:r1@sha256:<dagster-image-digest>
CPDI_LITESTREAM_IMAGE=cpdi-litestream:r1@sha256:<litestream-image-digest>
```

Do not use a mutable tag by itself. The recovery drill requires the
digest-qualified Litestream reference when it invokes Docker.

Run the non-network readiness check inside the release environment:

```text
set -a; . /etc/cpdi/compose.env; set +a
export CPDI_COMPOSE_PROJECT_DIR=/opt/cpdi
export CPDI_LITESTREAM_CONFIG_HOST_PATH=/opt/cpdi/ops/litestream/litestream.yml
uv run python ops/runtime/recovery_drill.py \
  --evidence-path /srv/cpdi/work/recovery/recovery-readiness.json
```

Commit a new non-sensitive recovery probe into every live database first. This
also writes the private sentinel manifest atomically:

```text
uv run python ops/runtime/recovery_drill.py --prepare-sentinel
```

Then run the real drill only against an isolated destination. It invokes one
`docker compose run --rm --no-deps litestream restore` per live SQLite file,
using the digest-qualified release container with image pulling disabled.
Preload that exact release image before the drill. Compose mounts the real state
directory read-only for the drill, the release Litestream configuration at
`/etc/cpdi/litestream/litestream.yml`, the Docker secret files at
`/run/secrets/*`, and the isolated destination at
`/srv/cpdi/work/recovery`. It never overwrites the state volume:

```text
uv run python ops/runtime/recovery_drill.py --execute \
  --destination-dir /srv/cpdi/work/recovery/restore-<timestamp> \
  --evidence-path /srv/cpdi/work/recovery/recovery-drill.json
```

The one-shot restore container runs as `0:0` with all Linux capabilities
dropped, `no-new-privileges`, and a read-only root filesystem. This narrowly
bounded exception is required because local Compose file-backed secrets are
bind mounts and cannot remap their UID/GID to the non-root service user. The
container can read only the explicitly mounted state/config/secret paths and
can write only the isolated restore destination; the long-running replication
sidecar remains `10001:10001`.

The generated manifest contains a unique `sentinel_id`, an RFC-3339
`sentinel_committed_at`, and the expected probe identity for every static
database and every recursive Dagster database. Do not hand-author this file.
For example:

```json
{
  "sentinel_id": "drill-2026-08-27T120000Z",
  "sentinel_committed_at": "2026-08-27T12:00:00+00:00",
  "databases": {
    "catalog.sqlite": {"sentinel_id": "drill-2026-08-27T120000Z"},
    "app.sqlite": {"sentinel_id": "drill-2026-08-27T120000Z"},
    "ducklake_catalog.sqlite": {"sentinel_id": "drill-2026-08-27T120000Z"},
    "dagster/runs.db": {"sentinel_id": "drill-2026-08-27T120000Z"}
  }
}
```

The drill waits the bounded `CPDI_RECOVERY_SYNC_WAIT_SECONDS` interval,
restores each exact mapped remote path, checks SQLite integrity, and requires
the newly committed probe to be present in every restored database. This is a
semantic freshness check: whole-file hashes are invalid for active WAL-mode
SQLite databases even when their committed contents are equivalent. Its RPO is measured as
restore completion minus `sentinel_committed_at`, and RTO is actual restore
elapsed time. The drill also requires Litestream's JSON receipt, S3 replica
type, transaction ID, and full integrity-check result. A stale replica, missing
probe, malformed receipt, or non-remote/test evidence cannot pass or set
`off_host_restore_passed`.
A successful MinIO round-trip is useful local acceptance only and is not
production off-host evidence.

The replication sidecar has a read-only container root and journald logging.
Its Litestream metadata is isolated in the writable
`cpdi-litestream-meta` volume (`CPDI_LITESTREAM_META_HOST_DIR`, default
`/srv/cpdi/litestream-meta`). The state volume itself remains writable for the
replication sidecar: active SQLite backup needs access to the database and WAL
files, and Litestream may need to coordinate checkpoints. The recovery drill
overrides that state mount to read-only because it only restores into its
isolated output. Do not make the live state/WAL mount read-only without a
validated Litestream compatibility test.

The exact production inputs are non-secret values in the operator-owned
Compose environment plus these Docker secret files:

```text
HETZNER_S3_ENDPOINT
HETZNER_S3_REGION
HETZNER_S3_BUCKET
CPDI_LITESTREAM_PREFIX
CPDI_RECOVERY_RPO_SECONDS
CPDI_RECOVERY_RTO_SECONDS
CPDI_RECOVERY_SYNC_WAIT_SECONDS
LITESTREAM_ENABLED=true
CPDI_LITESTREAM_REQUIRED=true
CPDI_COMPOSE_PROJECT_DIR
CPDI_LITESTREAM_CONFIG_HOST_PATH
CPDI_API_IMAGE
CPDI_DAGSTER_IMAGE
CPDI_LITESTREAM_IMAGE
CPDI_LITESTREAM_META_HOST_DIR
/opt/cpdi
/srv/cpdi/work/recovery/recovery-sentinel.json
/etc/cpdi/secrets/hetzner_s3_access_key_id
/etc/cpdi/secrets/hetzner_s3_secret_access_key
```

When running the drill from a shell, execute it from the release directory
(`/opt/cpdi`) or export `CPDI_COMPOSE_PROJECT_DIR=/opt/cpdi`. The two object
store secret filenames must remain exactly the names shown above so Compose can
mount them with UID/GID `10001` and mode `0400`.

Do not mark off-host recovery as proven until the real bucket drill passes.

## Activation and report assets

P21 writes the release manifest to the shared work volume at
`/srv/cpdi/work/release-evidence/<release-id>/activation-manifest.json`. On
first boot that file may not exist; this is an intentional fail-closed
state where analytical domains remain disabled. After P21 promotion, verify
the manifest hash is present at that exact path, then restart the API service
so it loads the promotion:

```text
docker compose -f compose.yaml -f compose.production.yaml up --detach --wait api
```

The API overlay mounts the real `divipola-*.json` release bundle and the
reviewed report templates under `/app/templates/reports`; `manifest.json` is
not treated as a geography data bundle.
