"""Back up app.sqlite with the exact prior image during verified writer quiescence.

The bounded stdlib helper uses SQLite online backup and verifies the copy's
integrity, migration inventory, file hash and canonical content fingerprint.
Promotion is forbidden before this receipt; explicit retry names preserve failed
attempt evidence. No serving pod or new runtime is started to take the backup.
"""

# ruff: noqa: S603, S607 -- operator-installed tools; validated argument lists, no shell.

import argparse
import json
import re
import subprocess
from datetime import UTC, datetime

from ops.kubernetes.snapshot_release import recovery
from ops.kubernetes.snapshot_release.common import (
    file_hash,
)

SCRIPT = r"""
import hashlib, json, os, sqlite3, sys
from pathlib import Path

source_path, directory, name = "/srv/cpdi/state/app.sqlite", Path(sys.argv[1]), sys.argv[2]
prior_activation = Path(sys.argv[3])
assert prior_activation.is_file() and not prior_activation.is_symlink(), "PRIOR_ACTIVATION_PATH"
prior_activation_sha256 = hashlib.sha256(prior_activation.read_bytes()).hexdigest()
directory.mkdir(parents=True, exist_ok=True)
target = directory / name
os.close(os.open(target, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o640))  # exclusive create
source = sqlite3.connect(f"file:{source_path}?mode=ro", uri=True)
before = hashlib.sha256("\n".join(source.iterdump()).encode()).hexdigest()
copy = sqlite3.connect(target)
source.backup(copy)
# The page copy inherits WAL mode; make the backup one self-contained file.
assert copy.execute("PRAGMA journal_mode=DELETE").fetchone()[0] == "delete"
copy.close()
after = hashlib.sha256("\n".join(source.iterdump()).encode()).hexdigest()
source.close()
check = sqlite3.connect(f"file:{target}?mode=ro", uri=True)
integrity = check.execute("PRAGMA integrity_check").fetchone()[0]
migrations = [r[0] for r in check.execute("SELECT migration_id FROM schema_migration ORDER BY 1")]
copied = hashlib.sha256("\n".join(check.iterdump()).encode()).hexdigest()
tables = {
    t: check.execute(f'SELECT count(*) FROM "{t}"').fetchone()[0]
    for (t,) in check.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY 1"
    )
}
check.close()
for suffix in ("-wal", "-shm"):
    leftover = Path(str(target) + suffix)
    assert not leftover.exists(), "BACKUP_SIDECAR_LEFT:" + suffix
fd = os.open(target, os.O_RDONLY)
os.fsync(fd)
os.close(fd)
os.chmod(target, 0o440)
for durable in (target, directory, directory.parent):
    fd = os.open(durable, os.O_RDONLY)
    os.fsync(fd)
    os.close(fd)
print(
    "CPDI_APP_STATE_BACKUP_RESULT:"
    + json.dumps(
        {
            "backup_path": str(target),
            "prior_activation_sha256": prior_activation_sha256,
            "backup_sha256": hashlib.sha256(target.read_bytes()).hexdigest(),
            "backup_bytes": target.stat().st_size,
            "integrity": integrity,
            "migrations": migrations,
            "content_sha256": copied,
            "live_unchanged_during_backup": before == after == copied,
            "table_row_counts": tables,
        }
    )
)
"""


def require(ok, code):
    if not ok:
        raise SystemExit("BACKUP_REFUSED:" + code)


def main():
    from ops.kubernetes.snapshot_release.maintenance import assert_quiesced
    from ops.kubernetes.snapshot_release.rollout import Release, plan_dir, run_helper

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--snapshot", required=True)
    parser.add_argument("--prior-identity", required=True)
    parser.add_argument("--plan-dir", default="plan")
    parser.add_argument("--recovery-mode", choices=recovery.MODES, default="app-only")
    parser.add_argument("--attempt", default="initial", help="initial or retry1 through retry9")
    args = parser.parse_args()
    require(re.fullmatch(r"initial|retry[1-9]", args.attempt), "ATTEMPT")
    release = Release(args.snapshot, args.prior_identity, recovery_mode=args.recovery_mode)
    snapshot, new, prior = release.dir, release.release, release.prior
    base = plan_dir(release, args.plan_dir)
    recovery.assert_restore_complete(release.dir, base)
    maintenance = assert_quiesced(snapshot, args.plan_dir)
    suffix = "" if args.attempt == "initial" else "." + args.attempt
    receipt_path = snapshot / f"app-state-backup{suffix}.json"
    require(not receipt_path.exists(), "RECEIPT_EXISTS")
    require(not list(snapshot.glob("plan*/promotion-job.json")), "PROMOTION_ALREADY_REQUESTED")
    promotion = subprocess.run(
        [
            "kubectl",
            "-n",
            "cpdi",
            "get",
            "job",
            release.plan["promotion_job"],
            "--ignore-not-found",
            "-o",
            "json",
        ],
        capture_output=True,
        text=True,
        timeout=60,
        check=True,
    )
    require(not promotion.stdout.strip(), "PROMOTION_ALREADY_CREATED_BEFORE_BACKUP")
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    directory = f"/srv/cpdi/work/release-backups/{new}"
    name = f"app.sqlite.pre-{new}.{stamp}"
    paired = args.recovery_mode == "app-catalog"
    if paired:
        binding = {
            "directory": directory + f"/pair.{stamp}.{args.attempt}",
            "release": new,
            "migrations": recovery.paired_migrations(release.prior_source),
            "activation_path": release.plan["prior_activation_manifest"],
        }
    output, helper = run_helper(
        release,
        maintenance,
        base,
        f"cpdi-backup-{new[4:16]}-{args.attempt}",
        recovery.helper_source() if paired else SCRIPT,
        ["backup", json.dumps(binding)]
        if paired
        else [directory, name, release.plan["prior_activation_manifest"]],
    )
    assert_quiesced(snapshot, args.plan_dir)
    lines = (
        [line for line in output.splitlines() if line.startswith("CPDI_APP_STATE_BACKUP_RESULT:")]
        if not paired
        else [output]
    )
    require(len(lines) == 1, "NO_RESULT_LINE")
    result = json.loads(lines[0] if paired else lines[0].split(":", 1)[1])
    require(
        result["integrity"] == "ok" and result["live_unchanged_during_backup"] is True,
        "BACKUP_NOT_CONSISTENT",
    )
    if paired:
        recovery.validate_pair(release, result)
    else:
        require(result["migrations"] == release.prior_migrations, "PRIOR_MIGRATION_IDS")
        require(result["backup_path"] == directory + "/" + name, "BACKUP_PATH")
    receipt = {
        "status": "backed_up",
        "new_release": new,
        "prior_release": prior,
        "taken_at": datetime.now(UTC).isoformat(),
        "maintenance_receipt_sha256": file_hash(base / "maintenance.json"),
        "rollout_plan_sha256": file_hash(base / "rollout-plan.json"),
        "prior_api_config_digest": release.prior_configs["api"],
        **helper,
        **result,
    }
    recovery.durable_new(receipt_path, receipt)
    print(
        json.dumps(
            {
                k: receipt[k]
                for k in (
                    ("status", "recovery_mode", "stores", "integrity")
                    if paired
                    else ("status", "backup_path", "backup_sha256", "integrity", "migrations")
                )
            }
        )
    )


if __name__ == "__main__":
    main()
