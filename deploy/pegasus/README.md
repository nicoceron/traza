# Historical deployment only

**Retired.** Use the [Thinker runbook](../thinker/README.md) for production.
`deploy/pegasus/compose.yaml` was deleted so this retired stack cannot be
started accidentally and create a second writer against the production
checkpoint. The Mac monitor scripts in this directory still serve the current
deployment.

# Traza on Pegasus

The production Worker serves the SPA and forwards API requests, sign-in callbacks,
Polar webhooks and health checks through the `traza-pegasus` VPC service and
dedicated tunnel. The connector and API share a network namespace. HTTP stays
on 127.0.0.1 port 3000 inside that namespace. No host ports or public tunnel
hostnames are required. The Worker forwards redirects to the browser.

**Keep exactly one writer.** No automatic failover to Cloudflare Containers.
A second writer can accept stale data even if R2 rejects its later checkpoint.
The old container class remains in the Worker configuration for a controlled
rollback. Deploy the Worker with `--containers-rollout=none`.

## Host

Pegasus must stay online, on AC power, with Docker enabled. Both services use
`restart: unless-stopped`. A host or uplink outage interrupts the API. Static
pages remain on Cloudflare. Check [Workers VPC availability and pricing](https://developers.cloudflare.com/workers-vpc/get-started/)
before relying on the beta for customer commitments. Monitor free disk space
and the size of the public evidence directory. Fresh SECOP queries reserve
2 GiB of disk headroom. The disposable public evidence lives in the container
writable layer. Never delete individual objects while the application is running.

From the Mac, check the existing deployment without displaying environment values.

```sh
ssh pegasus 'cd ~/apps/traza && docker compose ps && df -h / && free -h'
cd deploy/cloudflare
./node_modules/.bin/wrangler deployments status
./node_modules/.bin/wrangler tunnel info traza-pegasus
./node_modules/.bin/wrangler vpc service list
```

## Configuration

Keep secrets outside the checkout in `~/.config/agent-secrets` with directory
mode 0700 and file mode 0600. On Pegasus, the connector reads
`traza-pegasus-tunnel` as UID 1000. The API uses `traza-pegasus.env` in raw
Docker Compose format. Keep one unquoted value per line for each variable.

- `CPDI_OIDC_ISSUER`, `CPDI_OIDC_CLIENT_ID`, `CPDI_OIDC_CLIENT_SECRET`
- `TRAZA_POLAR_ENVIRONMENT`, `TRAZA_POLAR_ORGANIZATION`, `TRAZA_POLAR_PRODUCT`,
  `TRAZA_POLAR_TOKEN`, `TRAZA_POLAR_WEBHOOK`
- `TRAZA_CHECKPOINT_TOKEN`, a random 32-byte value encoded as 64 hex digits.
  The Worker uses the same secret via `traza-pegasus-worker.json` on the Mac.
  The supervisor removes it from the environment before starting the API and BFF.

The supervisor reads and conditionally replaces one checkpoint through the
Worker. Boot requires a verified database, a valid archive and successful
initial synchronization. Keep the [R2 recovery procedure](../cloudflare/RECOVERY.md)
available separately. Rotate the shared secret with the API stopped.

## Release (retired)

The standalone Pegasus `compose.yaml` stack was retired in favor of the
[Thinker runbook](../thinker/README.md). Do not deploy a second writer against
the production R2 checkpoint.

## Monitoring, backup and directory updates

Cloudflare runs an API readiness check every minute through the private
VPC service. It stores a report in `ops/latest.json` in the private R2 bucket
and retains the most recent failure at `ops/last-failure.json`. The same
schedule checks a weekday archive, rolling at 07:15 UTC. Backup work runs
even if the API check fails. A missed rotation retries on the next tick.

On the owner's Mac, run `deploy/pegasus/install-watch.sh` from this checkout
to install or update the per-user LaunchAgent. It needs Python 3.11 or later,
Node and the existing authenticated Wrangler account. It copies the program
and installs a pinned Wrangler outside the worktree. Every five minutes it
reads the private heartbeat, reports a check more than 15 minutes old, and
verifies one daily independent backup before rotating that weekday's file.
A failed verification leaves the previous local archive in place. Notifications
use macOS and depend on the user being logged in, the Mac being awake,
notification preferences and connectivity. No external messages are sent.
A short outage while the Mac sleeps may only be recorded in Cloudflare.

```sh
launchctl print "gui/$(id -u)/dev.nicocerond.traza-ops"
cat "$HOME/.local/share/traza-ops/monitor.json"
ssh pegasus 'systemctl --user list-timers traza-directory.timer; systemctl --user show traza-directory.service -p Result -p ExecMainStatus'
```

Keep `~/.config/agent-secrets/traza-daily/day-N.zip` private. The archive
contains workspace data and runtime secrets. Follow the recovery procedure
before opening or restoring any copy. For failed checks, inspect the tunnel,
API service, R2 objects and the LaunchAgent error log. Resolve any uncertain
writes before starting a replacement. A Mac status failure can also mean
Wrangler needs reauthentication.

Pegasus runs the bounded Supersociedades directory refresh through the
existing API container at 08:20 UTC daily with up to two minutes of jitter.
Its first verified run checked 50,000 rows in ten pages and retained 19,393
candidates. The command verifies the revision and page counts before it
replaces the directory. It leaves the previous committed index on failure.
Do not use this timer to publish reviewed generations or run a RUES import.

```sh
scp deploy/pegasus/traza-directory.{service,timer} pegasus:.config/systemd/user/
ssh pegasus 'systemctl --user daemon-reload && systemctl --user enable --now traza-directory.timer'
```
