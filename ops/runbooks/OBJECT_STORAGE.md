# Production object storage

The production path is an overlay on the existing four-service Compose project:

```text
docker compose --file compose.yaml --file compose.production.yaml config --quiet
docker compose --file compose.yaml --file compose.production.yaml up --detach --remove-orphans --wait
```

The base `compose.yaml` remains the local Docker acceptance path and does not
require object-storage credentials. The production overlay is strict: missing
endpoint, region, bucket, portfolio path, secret directory, or secret files
causes Compose interpolation or the container preflight to fail closed.

Provision the two credential files outside the repository:

```text
/etc/cpdi/secrets/hetzner_s3_access_key_id
/etc/cpdi/secrets/hetzner_s3_secret_access_key
```

They must be regular files, mode `0600`, non-empty, and contain no placeholder
value. `/etc/cpdi/compose.env` contains only the endpoint, region, bucket, and
portfolio host path from `ops/env/production-storage.env.example`. Secret
values are never environment variables, image layers, Compose labels, or logs.

The overlay mounts the priority portfolio and the explicit host-policy allowlist
read-only. `secure_entrypoint.py` copies the mounted credentials into the
container-private tmpfs, validates the portfolio/policies and storage inputs,
then starts the fixed Dagster command. No P22 process opens an S3 client; P03
owns the S3 adapter and performs its own capability check before writes.

Each policy record carries `portfolio_ids`, `profile_ids`, `source_system_ids`,
and `allowed_methods`. Preflight resolves every canonical portfolio entry by
exact `portfolio_id`, and if a P12 `profile_id` is present it must resolve to
the same exact policy; host matching alone cannot authorize a new entry. The
static P12 bindings include `dane-official-attachments-v1` and
`dian-trade-attachments-v1`. CENU and SIPSA are the only policies that allow
`POST`, because their exact JSON API profiles require it; all other policies
remain `GET`/`HEAD`.

The operator must still run the bounded P03 Hetzner capability suite and record
the bucket identifier and image/config hashes. A successful configuration
preflight is not proof that the remote bucket is reachable.
