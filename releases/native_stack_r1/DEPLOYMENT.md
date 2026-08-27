# Native-stack R1 deployment

This candidate is a single-node beta. Nginx and Tailscale run as native host services; Docker Compose runs only `api`, `dagster-web`, `dagster-daemon`, and `dagster-code`.

Before deployment, create `/srv/cpdi/state`, `/srv/cpdi/work`, `/srv/cpdi/cache`, and a root-readable secrets directory. Supply separate 32-byte-or-longer files for `internal_callback_secret` and `app_token_pepper`; never put their values in Compose, environment files, logs, or the release bundle. Install a publicly trusted Nginx certificate, keep detailed administration tailnet-only, and leave `LITESTREAM_ENABLED=false` unless a separately validated recovery release changes the contract.

Set `CPDI_RELEASE_ID`, `CPDI_SECRETS_DIR`, and, when the defaults are unsuitable, `CPDI_STATE_HOST_DIR`, `CPDI_WORK_HOST_DIR`, and `CPDI_CACHE_HOST_DIR`. Run `docker compose config --quiet`, apply the P04/P05/P06 migration checks, then run `docker compose up --detach --remove-orphans --wait`. Validate `/health/live`, `/health/startup`, and `/health/ready` through native Nginx. Only Nginx 80/443 is public; FastAPI 8000 and Dagster 3000 remain loopback/private, and gRPC 4000 remains Compose-internal.

The API creates one pilot bearer token at `/srv/cpdi/state/bootstrap-api-token` with mode 0600. Retrieve it through an authorized host session, provision a durable client, then remove the bootstrap token only after verifying the durable client. Never copy it into tickets, shell history, source control, or evidence.

The 213-dataset Socrata corpus is registered from `data/materialized-socrata-registry.json`. The underlying Parquet root must be mounted or registered separately for analyst-side DuckDB views. Those datasets remain external bronze, review-required, and absent from the public API until a steward approves privacy, provenance, license, quality, and use-case-specific gold contracts.

Rollback uses `rollback-pointer.json`: stop traffic, stop Compose, preserve immutable evidence, restore the pre-deploy mutable-state snapshot, and start the pinned prior images. Do not run an older image against a schema it does not declare compatible.
