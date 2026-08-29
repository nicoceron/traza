# Native-stack R1 deployment

Read `acceptance-summary.json` before using any artifact in `bundle/`. The bundle is an immutable historical receipt bound to its recorded commit, build, and image IDs; it is not evidence for a newer or dirty worktree. When the two summaries differ, the top-level current summary governs candidate status and the bundle remains historical only.

This release uses one production application host with off-host state replication. Nginx and Tailscale run as native host services; Docker Compose runs `api`, `dagster-web`, `dagster-daemon`, `dagster-code`, and the `litestream` replication sidecar.

Before deployment, create `/srv/cpdi/state`, `/srv/cpdi/work`, `/srv/cpdi/cache`, and a root-readable secrets directory. Supply separate 32-byte-or-longer files for `internal_callback_secret` and `app_token_pepper`, plus separate mode-0600 object-store access-key and secret-key files; never put their values in Compose, environment files, logs, or the release bundle. Install a publicly trusted Nginx certificate, keep detailed administration tailnet-only, and set `LITESTREAM_ENABLED=true`. Production preflight fails when the replica endpoint, bucket, region, prefix, or credential files are absent.

Build a new release bundle only from explicitly supplied current runtime-acceptance and supply-chain evidence directories. The builder verifies the runtime receipt commit, exact image digests, probe hashes, registry-digest availability, SBOM/Trivy/Gitleaks hashes, and zero critical/high/secret findings before copying evidence. `artifacts/p25-compose` and the checked-in `bundle/` are historical inputs and are not implicit defaults.

```text
uv run python releases/native_stack_r1/release_bundle.py \
  --output /absolute/operator/path/release-bundle \
  --release-id <release-id> \
  --build-id <build-id> \
  --generated-at <ISO-8601-timestamp> \
  --image-digests /absolute/operator/path/image-digests.json \
  --acceptance releases/native_stack_r1/acceptance-summary.json \
  --acceptance-evidence /absolute/operator/path/runtime-acceptance \
  --supply-chain-evidence /absolute/operator/path/supply-chain \
  --recovery-evidence /absolute/operator/path/recovery-drill.json
```

Set `CPDI_RELEASE_ID`, `CPDI_SECRETS_DIR`, `CPDI_PUBLIC_BASE_URL`, `CPDI_CORS_ALLOWED_ORIGINS`, the host state/work/cache directories, and all object-store/Litestream settings. Run the production overlay preflight and `docker compose config --quiet`, apply the P04/P05/P06 migration checks, prepare non-sensitive recovery sentinels, then run `docker compose up --detach --remove-orphans --wait`. Validate `/health/live`, `/health/startup`, and `/health/ready` through native Nginx. Only Nginx 80/443 is public; FastAPI 8000 and Dagster 3000 remain loopback/private, and gRPC 4000 remains Compose-internal.

The API creates one pilot bearer token at `/srv/cpdi/state/bootstrap-api-token` with mode 0600. Retrieve it through an authorized host session, provision a durable client, then remove the bootstrap token only after verifying the durable client. Never copy it into tickets, shell history, source control, or evidence.

The 213-dataset Socrata corpus is registered from `data/materialized-socrata-registry.json`. The underlying Parquet root must be mounted or registered separately for analyst-side DuckDB views. Those datasets remain external bronze, review-required, and absent from the public API until a steward approves privacy, provenance, license, quality, and use-case-specific gold contracts.

Rollback uses `rollback-pointer.json`: stop traffic, stop Compose, preserve immutable evidence, restore the pre-deploy mutable-state snapshot, and start the pinned prior images. Do not run an older image against a schema it does not declare compatible. A release may claim off-host recovery only after `ops/runtime/recovery_drill.py` restores every declared database into an isolated directory and records passing full integrity, sentinel, RPO, and RTO evidence.
