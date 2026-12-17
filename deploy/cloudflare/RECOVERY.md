# Traza workspace recovery

One elected application container owns the database. Read the current
assignment with `python3 role.py status` from the production Compose directory.
Cloudflare routes requests over one of two private tunnels. Keep the retired
Pegasus project and old Cloudflare Container disabled. See the [origin runbook](../thinker/README.md).
The server synchronizes successful private and counterparty writes,
including OAuth callback state, over a process-local Unix socket before
acknowledging success. The supervisor publishes application state to the private R2 bucket.
It uploads changed files once to immutable private keys. Only after those
writes finish does it publish the compressed database and file manifest
with an ETag precondition. An old writer
cannot overwrite a newer checkpoint. If a response is lost, reconcile the
original operation in the UI before resubmitting anything.

## What constitutes a backup

The stable R2 checkpoint key remains `state/checkpoint-v2.zip`. Older ZIPs
contain two embedded work archives. A version 3 ZIP contains the database,
runtime configuration, search ledger and `state/files-v3.json`. Current
checkpoints also include `state/writer.json` with host, generation and nonce.
Verify these against the elected writer before a planned switch. Its ZIP
comment is the SHA-256 of the manifest. Each entry points to a unique
`private/v3/` object whose suffix is its SHA-256. The ZIP alone cannot
restore files. Keep the whole set. Never mix snapshots or fall back to a
blank database when an object is missing. Restore a missing object at the
original key from a verified independent copy before starting the writer.

The host mounts two private volumes. The supervisor checks each local file
against the committed index, fetches absent or mismatched objects and drops
unreferenced cache files on startup. Never attach volumes from a different
environment. V2 restore imports the two embedded archives and publishes
a new file index before readiness. Keep a copy of the original archive.
Once migrated, use an API and Worker that both support v3.

The Worker checks all existing daily slots and the live index before
retiring unreferenced objects older than 24 hours. Changed snapshots,
missing references or a damaged manifest interrupt maintenance. The Mac
agent mirrors and verifies file bodies once across its seven slots, pruning
unused copies only after rotation. Keep the Mac's private/v3 tree alongside
its ZIPs. Restoring a ZIP that references files outside the retained set
requires its independent file copy. The installer updates both Python files.

## Routine checks

- The Worker checks the origin and today's recovery slot every minute.
  The day rolls at 07:15 UTC. Sunday is day 0. The first successful tick
  copies the last checkpoint for that day. Later ticks verify its ETag.
  An absent or invalid copy is retried independently of the origin health check.
  This rotation shares the production bucket and account. Retain an independent
  protected copy before deployments or data migrations.
- Look for `TRAZA_R2_SYNC_FAILED`, `TRAZA_R2_CHECKPOINT_UNCONFIRMED`,
  `TRAZA_CHECKPOINT_MISSING` and `TRAZA_RECOVERY_COPY_FAILED`. Investigate
  missing or delayed backups before allowing new writes. An ambiguous upload
  can leave an outdated ETag in memory. Reconcile the stored archive first.
- Use a private directory. The archive contains customer records, hashed
  session records and runtime secrets. Never commit, print, email, extract into
  the repository or attach it to an issue.

From the directory containing the Wrangler configuration, use the existing
authenticated account and verify the target deployment.

```sh
set -e
umask 077
backup="$(mktemp -d "$HOME/.config/agent-secrets/traza-recovery.XXXXXXXX")"
./node_modules/.bin/wrangler deployments status
./node_modules/.bin/wrangler r2 object get traza-state/state/checkpoint-v2.zip \
  --remote --file "$backup/current.zip"
unzip -tq "$backup/current.zip"
PYTHONPATH=../pegasus python3 - "$backup" <<'VERIFY'
import sys
from pathlib import Path
from watch import verify
root = Path(sys.argv[1])
verify(root / "current.zip", root, retain=True)
VERIFY
unzip -p "$backup/current.zip" state/app.sqlite > "$backup/current.sqlite"
sqlite3 -readonly "$backup/current.sqlite" 'PRAGMA quick_check; PRAGMA foreign_key_check; SELECT count(*) FROM identity_membership;'
```

Confirm a successful ZIP check, SQLite `ok`, no foreign key violations and
the expected tenant membership counts. Verify the runtime bundle, application
database, buyer ledger and file set are from one copy. For a
previous day use `traza-state/recovery/day-N.zip` with the intended slot,
and a different local filename. The older loose R2 keys predate this format
and are never a replacement for the current archive.

## Restoration

Rehearse with a fresh prewarmed runtime and a **copy** of a sandbox archive
in an isolated mode-0700 directory alongside its private/v3 tree. Set `TRAZA_OFFLINE_CHECKPOINT` to the
private absolute path of that copy, leave `TRAZA_R2_BRIDGE_URL` unset and
use `https://localhost:9443` and sandbox billing. The local process updates
its copy. Verify membership, revocation, billing, case readback and any files
through the browser. Never direct a sandbox at production storage.

For destructive recovery, stop both role timers and services, suspend incoming
writes, let the two-minute standby readiness expire, drain the
single writer, save the final checkpoint independently, and compare it with
the recovery candidate. Record the interval of changes that would be lost.
Obtain the owner's approval for the specific rollback before replacing data.
Restore the complete validated archive, restart the sole Thinker API, verify
the expected workspace, restrictions and evidence in a browser and verify a
new independent read of the next checkpoint before reopening access.
A Worker rollback alone cannot restore application data.
