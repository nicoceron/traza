# VPS bootstrap

Use Ubuntu LTS. Install Docker Engine/Compose, Nginx, Tailscale, and systemd packages from their signed vendor repositories. Enrol the host as `tag:cpdi-server`; do not expose SSH publicly.

Create UID/GID 10001 and `/srv/cpdi/{state,work,cache}` owned by `10001:10001`, mode `0750`. Create `/srv/cpdi/litestream-meta` owned by `10001:10001`, mode `0750`; this is the sidecar's only separate writable metadata volume. Create `/etc/cpdi/secrets` mode `0700`; each secret is a mode-`0600` regular file owned by the deployment operator and readable through the Compose secret mount only. Keep the live state directory writable for Litestream because SQLite backup needs access to active WAL files.

Copy the release to `/opt/cpdi`, set `/etc/cpdi/compose.env`, and provide digest-qualified release image references:

```text
CPDI_API_IMAGE=cpdi-api:r1@sha256:<api-image-digest>
CPDI_DAGSTER_IMAGE=cpdi-dagster:r1@sha256:<dagster-image-digest>
CPDI_LITESTREAM_IMAGE=cpdi-litestream:r1@sha256:<litestream-image-digest>
```

Validate `docker compose --file compose.yaml --file compose.production.yaml config --quiet`, then enable `cpdi-compose.service`. The systemd unit first runs `ops/runtime/image_preflight.py`, which rejects missing, tag-only, or malformed image references; the production overlay also disables image builds. Confirm only Nginx 80/443 is public; Dagster is reached through the tailnet listener.
