# VPS bootstrap

Use Ubuntu LTS. Install Docker Engine/Compose, Nginx, Tailscale, and systemd packages from their signed vendor repositories. Enrol the host as `tag:cpdi-server`; do not expose SSH publicly.

Create UID/GID 10001 and `/srv/cpdi/{state,work,cache}` owned by `10001:10001`, mode `0750`. Create `/etc/cpdi/secrets` mode `0700`; each secret is a mode-`0600` regular file owned by the deployment operator and readable through the Compose secret mount only.

Copy the release to `/opt/cpdi`, set `/etc/cpdi/compose.env`, validate `docker compose config --quiet`, then enable `cpdi-compose.service`. Confirm only Nginx 80/443 is public; Dagster is reached through the tailnet listener.
