# Traza production origins

Cloudflare serves static assets. The Worker routes API, Google and Polar requests
to the single active API over Workers VPC. Thinker uses `traza-thinker` and
`/srv/traza`. Pegasus uses `traza-standby` and `~/apps/traza-standby`.
Leave the retired `~/apps/traza` project on Pegasus disabled. The inactive host
runs its tunnel and controller plus one parked API process. The process imports
the application, prepares its public catalog and waits on a private pipe
before issuing the bootstrap and reader credentials or listening for traffic.
Jobs, scanning and public refreshes run on the active host only.

## Automatic recovery

Each host runs `traza-role.timer` every 15 seconds after reconciliation. On
the standby it checks images and storage before starting the API in prepare
mode. The supervisor restores a read-only copy and checks free space before
each authenticated pulse. The Worker probes the active host over Workers VPC
on each pulse. Pulses normally pause 2.5 seconds between replies and 1.1 seconds
after a failed check. The short probe has a 2.5-second timeout. A quota
response alone cannot trigger the fast path.

Two failures at least one second apart within 15 seconds can elect a prepared
peer once the route is 30 seconds old. The peer's generation must match and
its readiness stamp must be younger than 30 seconds. The minute cron remains
a slower fallback. The Worker conditionally replaces `ops/route.json` and
records the new generation and its parent. There is no automatic switch back.

On election the waiting supervisor restores the latest checkpoint again and
checks key continuity before releasing the API. It conditionally publishes a
new checkpoint before serving. The controller adopts that process and brings
up ancillary services separately. A failed activation falls back to a fresh
start on the elected host. The old host loses checkpoint and delivery authority.
Local volumes are caches. For up to 32 seconds the Worker may retry only
readiness and sign-in configuration, plan and session GETs. Never automatically
replay a purchase, sign-in callback or write. Open searches may need a refresh.

Both machines share power and connectivity. This setup cannot cover a site
outage. Recovery depends on R2, the tunnels, the checkpoint size and the
number of missing file bodies. Keep independent backups.

Read the live assignment on either host with `python3 role.py status` in its
Compose directory. For planned return, verify the backup, both tunnels, images,
scheduler queues, free space and both `peerReady` and `prepared` first. Run
`python3 role.py promote CURRENT_HOST CURRENT_GENERATION` with the exact
active host and generation from status. Reconcile status after any ambiguous
result. Verify the browser journey, remote writer metadata, sensor logs and
the inactive host. Never reset the routing object or reuse an old generation.

## Verification and capacity

Run `node scripts/e2e/recovery.mjs` from the deployment machine immediately
after stopping the outgoing API during a controlled drill. Record the UTC
container exit time, route election, readiness response and arrival at Google.
Check the second listener on port 8001, the scanner and all four sensor polls
after recovery. Confirm the route stays elected and the restored checkpoint
has the new writer. A successful browser redirect alone is insufficient.
Confirm fresh backups, a prepared peer, healthy services and no customer
work in progress before intentionally switching. Provide an independent
timer to resume the old controller if the operator disconnects.

Run `node scripts/e2e/volume.mjs` against the isolated stack on port 31742.
For an authorized read-only production exercise add `--live-public --mixed`.
Each Chrome context opens the search form, submits a public search, checks
the returned scope and displayed row count, selects a buyer and checks the
CSV selection control. The default 24 visitors run 25 waves at least 16
seconds apart. Mixed mode starts with three searches and rotates in one
additional scope each wave up to 27. The script stops after a failed wave.
Use `TRAZA_VISITORS` and `TRAZA_ROUNDS` for smaller exercises.

For independent cold searches use the separate Chrome journey below. Run it
from the repo root. Use a new journal in a private directory and add
`--live-public` only for an authorized production exercise.

```sh
mkdir -p artifacts/fresh
TRAZA_JOURNAL=artifacts/fresh/run.jsonl TRAZA_VISITORS=2 \
  node scripts/e2e/fresh-searches.mjs
```

Set `TRAZA_BROWSER=chromium` for the Playwright Chromium channel. The
default is installed Chrome. See the [production run](../../docs/product/reviews/2026-12-14-fresh-searches.md)
for timings, exclusions and evidence.

The fixture has 600 distinct Spanish phrases, one per form submission,
split evenly across processes, contracts and plans for 2025. Use
`TRAZA_YEAR` and `TRAZA_COUNT` to select another year or a smaller sample.
The journal checks the actual dataset, scope, fresh response, observation
time, distinct query and snapshot hashes, row count, and selection or empty
state. Keep the journal from every pass. Inspect failures before running
the same command with `--resume`. Only explicit retryable failures and
unattempted cases qualify. Never delete production caches to make a run
pass. Reconcile the three source receipts per snapshot before changing
origins. The public cache and its raw provenance are host-local.

Health, public plan, sign-in configuration, session and billing status
GETs each have separate per-visitor rate accounting. The preview has its own 1,200-per-minute visitor budget. The usual
120-per-minute visitor limit applies to live searches after admission. A failed query
can have a separate one-minute source cooldown. Check both the public
response code and the source attempt ledger before attributing a 429 to
capacity. Avoid publishing customer queries or user identifiers.

Each API allows 32 requests in flight. Up to 24 may be buyer searches.
A bounded queue waits up to four seconds for admission inside the gateway
budget. The source still has a separate fill deadline and controlled access.
Concurrent repeated queries can share work. These tests cannot establish
capacity for the same number of independent uncached government queries.

## Host installation

Use matching image IDs on both hosts. Install `role.py`, both Compose files,
scanner configuration, public refresh script and user units together. Install
the units in `~/.config/systemd/user` substituting each host's actual working
directory for `/srv/traza` in the service files. Enable user lingering, reload
systemd, and enable all three timers. The controller owns the local `.env`,
`.standby`, `.active` and `.warmed` files. Seed a replacement standby with
`TRAZA_GENERATION=inactive`, its host name in `TRAZA_NODE`, and the correct
`COMPOSE_PROJECT_NAME` and `TRAZA_PROFILE` pair. These are `traza` and `thinker`
on Thinker, `traza-standby` and `standby` on Pegasus. Start only the tunnel from
Compose. Confirm the controller reaches the existing route and publishes readiness.
If that route is missing, recover the assignment from the last verified transfer
and checkpoint with both hosts stopped. Avoid automatic initialization.

## Check the active deployment

From the repository root, confirm the production Worker version, then match
its `TRAZA_ORIGIN` service ID to `traza-thinker`. Use the installed Wrangler
and the existing account. A warning-only log level hides status output.

```sh
ssh thinker 'cd /srv/traza && docker compose config -q && docker compose ps && df -h /'
ssh thinker 'systemctl --user list-timers traza-directory.timer && systemctl --user show traza-directory.service -p Result -p ExecMainStatus -p ExecMainExitTimestamp'
cat "$HOME/.local/share/traza-ops/monitor.json"
(
  cd deploy/cloudflare || exit 1
  export WRANGLER_LOG=log
  ./node_modules/.bin/wrangler deployments status
  ./node_modules/.bin/wrangler vpc service list
)
```

In that same Cloudflare directory run
`WRANGLER_LOG=log ./node_modules/.bin/wrangler versions view "$VERSION_ID"`
with the active version from deployments status. Confirm the R2 binding
points to `traza-state`. Check the live subscription page and a SECOP search
in a browser. A successful static page load alone cannot confirm API health.

## Host configuration and recovery

Use [compose.yaml](compose.yaml). Keep the tunnel file `traza-thinker-tunnel`
and raw Compose environment file `traza-thinker.env` under the host user's
`~/.config/agent-secrets/` with mode 0600. Preserve the Google client and
Polar production configuration and the shared Worker checkpoint secret.
Use the standby profile on Pegasus with `traza-standby.env` and
`traza-standby-tunnel`. Both hosts need a mode-0600 `traza-receiver.env`
with the same receiver key as the Worker. See [delivery](../../docs/product/CUSTOMER_WEBHOOKS.md).
Never print the expanded Compose configuration. Run validation with `-q`.

Follow [workspace recovery](../cloudflare/RECOVERY.md) before any image,
database or credential change. Verify an independent backup, drain the API
and confirm its final checkpoint before replacing the sole writer. Recreate
the API together with the tunnel if the shared network namespace changes.
Keep the previous compatible image and Worker version available. A code
rollback cannot undo a database change.

The Worker checks readiness every minute. It rotates seven private
daily copies after 07:15 UTC. The Mac LaunchAgent uses the shared
[monitor installer](../pegasus/install-watch.sh) and verifies a separate
daily copy while the Mac is awake. Check the timestamp, backup day and
failures in the monitor report. The [user timer](traza-directory.timer)
refreshes the company directory at 08:20 UTC with up to two minutes of jitter.
Check the last run of the [service](traza-directory.service) as well as
the next timer activation.

## Billing

Use [Polar Finance](https://polar.sh/dashboard/traza/finance/account) to
check approval and payout status. Traza has its own connected payout account.
Keep the other organizations' accounts linked to their respective businesses.
[Polar only permits switching to an unlinked account](https://polar.sh/docs/features/finance/accounts).

If the buy button is missing, check owner sign-in, workspace status and the
`checkout_payments` and `subscription_renewals` capabilities. The API caches
the decision for 60 seconds. Reload the page after that interval. For a
completed purchase, reconcile the order, subscription and signed delivery to
`/api/polar/webhook` before asking a customer to retry. See the
[subscription contract](../../docs/product/CUSTOMER_IDENTITY.md#self-service-subscription).

## Release verification

See the [13 December production record](../../docs/product/reviews/2026-12-13-production.md)
for the image IDs, recovery observations and coverage of the public checks.
Compare the running image ID with the staged build before reopening writes.
Use the image ID in the comparison even if the tag looks right.

```sh
ssh thinker 'docker inspect traza-api-1 --format "{{.Image}} restarts={{.RestartCount}} oom={{.State.OOMKilled}}"'
node scripts/e2e/first-visit.mjs --google
node scripts/e2e/client-journey.mjs --live-public
node scripts/e2e/shared-search.mjs
node scripts/e2e/accessibility.mjs --live-public
```

The shared search exercises the already loaded page. A partial list result
can have HTTP 200. Check source status and alias coverage. Never treat the
presence of a primary count as evidence that all checks completed. After a
release, check the next Worker heartbeat and independently download and
verify the new checkpoint using the [recovery procedure](../cloudflare/RECOVERY.md).
If restoration is required, keep the rescue environment disconnected from
production and disable all outbound traffic. Use a working copy in private
temporary storage. Confirm application health and the integrity of the
repacked archive before considering any change to the live database.

## Processing services and upgrades

Use [the production record](../../docs/product/reviews/2026-12-13-production.md)
for the current release. Keep both Compose files, clamd.conf and freshclam.conf
together in the Compose directory on both hosts. Plain Docker Compose automatically merges
[compose.override.yaml](compose.override.yaml). Specifying only the base
file disables jobs and managed artifact storage. Verify all five services
with `docker compose config --services`. Never publish a host port.

Build from the repository root on the Mac for linux/amd64. Use new image tags
for upgrades. The default directory stage reads the public publisher. If it
is unavailable, the build argument DIRECTORY_IMAGE may point at an accepted,
secret-free release image. Only its public projection is copied. The build
rejects an incomplete, empty or older-than-two-days index.

```sh
docker build --platform linux/amd64 -f deploy/cloudflare/Dockerfile -t "traza:$RELEASE" .
docker build --platform linux/amd64 -f deploy/thinker/jobs.Dockerfile -t "traza-jobs:$RELEASE" .
for host in thinker pegasus; do
  docker save "traza:$RELEASE" "traza-jobs:$RELEASE" | gzip -1 | ssh "$host" 'gzip -d | docker load'
done
```

1. Compare both image IDs on each host. Rehearse with [acceptance.yaml](acceptance.yaml)
   and the override in an isolated directory. Use separate volumes, a private
   offline copy and the acceptance port forwarded over SSH. Exercise
   [the analyst journey](../../scripts/e2e/private-artifacts.mjs) with the
   disposable analyst login piped directly to stdin. Preserve the stopped
   sandbox archive privately, restore a fresh API, then use `--restore --accessibility`
   and compare all three SHA-256 values. Never use the live callback volume.
2. Before replacing the production API, validate a separate backup. Stage
   compatible images on both hosts. For a planned switch use the current host
   and generation as described above. For an in-place upgrade stop the role timer
   on the affected host, ensure the role service has exited, and recheck
   ownership before and after the change. Stop jobs,
   drain the API and verify its exit and the final remote checkpoint. Preserve
   the old configuration and image IDs. Reconcile a failed or ambiguous
   checkpoint before replacing the writer. Never remove production volumes.
3. Update image references, check `docker compose config -q`, and check tunnel,
   definitions and scanner health. Start the API with
   `docker compose up -d --wait --no-deps api` and then start jobs the same way.
   Restart the role timer and confirm the new generation and independent backup.
   Recreate all namespace consumers when replacing the tunnel. The callback
   volume conveys only the private signing key. Jobs receive no R2 or billing
   credentials. Dagster history is local. Business records recover from R2.
4. Verify real sensor evaluations, scanner signature age and the directory
   timer. Run the live public browser journeys after Worker release. Read a
   fresh independent backup. Do not roll back to a version unable to preserve
   existing files or a changed schema.
5. The Mac agent checks API, scanner, signature updater, scheduler, recent
   sensor activity and job errors.
   It prompts a Cloudflare usage review at 1 GiB of local files and a disk
   check at 5 GiB free. These alerts do not stop uploads. The API protects
   the final 2 GiB of host space. Existing Cloudflare usage is shared with
   other services, so the warning is no guarantee of free-tier availability.
   The daily copy and notifications require a logged-in, awake Mac.
6. Follow [recovery](../cloudflare/RECOVERY.md) for v2 import, v3 file
   integrity and rotation. The QA recovery volume must start owner-only
   (UID/GID 10001, mode 0700). For cold restore replace only the QA reports
   and documents volumes after a clean stop, retaining its recovery volume.
   Run the analyst browser journey with `--files-only --bulk`, then after
   scanning and restore with `--files-only --verify-bulk --delete`. After
   the purge job finishes, restore again and check `--files-only --after-delete`.
   Never run the destructive steps on production.

## OFAC refresh

Install [refresh_screening.py](refresh_screening.py) alongside the Compose
files and the matching [user service](traza-screening.service) and
[timer](traza-screening.timer) under ~/.config/systemd/user. Reload the
user manager and enable the timer. After an API replacement start the
service once to warm the disposable cache. Check the service result and
the browser's primary and alias counts. No name or tenant data enters
this task. It reads the two [official Treasury publications](https://ofac.treasury.gov/sanctions-list-service)
through the same bounded readers and parsers as foreground screening.

The timer checks every ten minutes with jitter. Allow 280 seconds for a
cold primary download and 110 seconds for aliases. Interactive lookups
retain their shorter deadline. Check both projected counts after switching. A verified projection
younger than 40 minutes is reused. Only reader-valid entries under one hour
are eligible in the UI. Alias entries are bound to a digest of the primary
projection. The scheduled refresh uses separate scratch space. It removes
only its own disposable cache objects after two hours. Failure is visible
through systemd and the Mac monitor. The UN link remains a manual check.


## Synchronized national searches

Use an isolated acceptance environment with real SECOP access. Bind the QA
tunnel to loopback port 31742. Use a separate Compose project and volume on
31743 for the indexed exercise. Keep the production tunnel and credentials
out of both. Prepare the recovery volume with UID/GID 10001 and mode 0700.
Build and mount the indexes as described below. With sufficient browser RAM,
run the commands from the repo root on a workstation with the two local
forwards. The full live exercise makes at least 1,800 government requests
and can take tens of minutes. Never run this on production to clear a cache.

```sh
mkdir -p artifacts/burst
TRAZA_JOURNAL=artifacts/burst/live.jsonl node scripts/e2e/simultaneous-searches.mjs
TRAZA_INDEXED=1 TRAZA_JOURNAL=artifacts/burst/indexed.jsonl node scripts/e2e/simultaneous-searches.mjs
node scripts/e2e/queued-search.mjs
node scripts/e2e/quick-search.mjs
```

The barrier launches 600 public forms with one tab per search and one
Chromium context per 50 tabs. Set `TRAZA_ISOLATED=1` for a new browser
context per user. This requires substantially more RAM and processes.
`TRAZA_QA_PORTS=31744,31745,31746,31747,31748` spreads isolated Mac
index sessions across five independent SSH loopback forwards to the same
31743 listener on Thinker. This avoids dropping local connections at the
workstation's listen backlog. The server sees the same visitor identity
and rate limits. Set up each forward before starting the client. To split a run, set `TRAZA_VISITORS` and
`TRAZA_OFFSET` for disjoint ranges, a separate `TRAZA_JOURNAL` per runner
and a new `TRAZA_BARRIER_FILE` on each. Once both report ready, publish the
same future Unix millisecond value atomically to the two barrier files.
Use synchronized clocks and leave enough time to arm every tab.
`TRAZA_QA_CONTAINER=1` selects port 3000 inside the QA network. Check all
600 start times against the first final response and reconcile live query
and snapshot digests with retained receipts before retiring QA. The
`quick-search.mjs --live-public` smoke journey checks the customer link,
both years, mobile width, the live result and a real CSV download.

## Preview refresh and standby replication

The two-year SECOP index is a disposable public projection kept outside
customer checkpoints. Create `~/traza-buyer-index` mode 0755 on each host.
The API mounts this directory read-only. Install `refresh-index.sh` in
`/srv/traza` on Thinker, and the two `traza-buyer-index` systemd units under
`~/.config/systemd/user`. Run `systemctl --user daemon-reload`, enable
`traza-buyer-index.timer` with `--now` and start the service once for first
build. Thinker alone runs the daily check at 10:30 UTC with up to five
minutes of jitter. It runs independently of the elected application writer.
The builder uses the deployed image without account files, one CPU and
1,500 MiB memory. It checks the publisher first, replaces complete files
atomically, and keeps the last verified copy on failure. Inspect
`journalctl --user -u traza-buyer-index.service` for individual stages.

Run `deploy/pegasus/install-index-sync.sh` on the Mac. The hourly agent
streams changed public files through the awake Mac to Pegasus, checks
SHA-256 before replacement and leaves the previous file intact if interrupted.
Inspect the agent exit status and `~/.local/share/traza-ops/index-sync.errors`.
The Mac monitor checks all six sync receipts and warns after 36 hours.
If Thinker or the relay stays offline, expired indexes fail closed after 48 hours. Live
search remains available. Retire older out-of-window files after confirming
the new annual generation on both hosts.
