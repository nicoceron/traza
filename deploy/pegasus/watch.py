"""Read the private Worker heartbeat and keep seven verified daily Mac backups."""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import subprocess
import sys
import tarfile
import tempfile
import time
import zipfile
from contextlib import closing
from datetime import UTC, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

if not (Path(__file__).parent / "private_files.py").exists():
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "cloudflare"))

from private_files import KEY, MANIFEST, matches, parse_manifest

HOME = Path.home()
ROOT = HOME / ".local/share/traza-ops"
PRIVATE = HOME / ".config/agent-secrets/traza-daily"
CLI = ROOT / "node_modules/.bin/wrangler"
STATE = ROOT / "monitor.json"


def download(key: str, target: Path) -> None:
    # Never emit CLI output, authorization data or archive contents.
    subprocess.run(  # noqa: S603
        [str(CLI), "r2", "object", "get", "traza-state/" + key, "--remote", "--file", str(target)],
        cwd=ROOT,
        timeout=90,
        capture_output=True,
        check=True,
    )
    target.chmod(0o600)


def references(bundle: zipfile.ZipFile) -> set[str]:
    legacy = ("work/object-store.tar.gz", "work/tenant-documents.tar.gz")
    if MANIFEST not in bundle.namelist():
        if not all(key in bundle.namelist() for key in legacy):
            raise ValueError("Missing archives")
        return set()
    raw = bundle.read(MANIFEST)
    if bundle.comment != hashlib.sha256(raw).hexdigest().encode("ascii"):
        raise ValueError("Invalid manifest")
    return set(parse_manifest(raw).values())


def prune_copies() -> None:
    # Only rotate files no longer used by ANY of our seven independently saved slots.
    keep = set()
    for path in PRIVATE.glob("day-[0-6].zip"):
        with zipfile.ZipFile(path) as bundle:
            keep.update(references(bundle))
    for path in (PRIVATE / "private/v3").glob("*"):
        key = str(path.relative_to(PRIVATE))
        if KEY.fullmatch(key) and key not in keep and path.is_file():
            path.unlink()


def verify(path: Path, work: Path, *, mirror: bool = False, retain: bool = False) -> None:
    with zipfile.ZipFile(path) as bundle:
        if bundle.testzip() or bundle.getinfo("state/runtime-secrets.json").file_size < 100:
            raise ValueError("Invalid archive")
        keys = references(bundle)
        if MANIFEST in bundle.namelist():
            for key in keys:
                dest = (PRIVATE if mirror else path.parent) / key
                if matches(dest, key):
                    continue
                scratch = work / "download.part"
                download(key, scratch)
                if not matches(scratch, key):
                    raise ValueError("Invalid private object")
                if mirror or retain:
                    dest.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
                    os.replace(scratch, dest)
                else:
                    scratch.unlink()
        else:
            for name in ("work/object-store.tar.gz", "work/tenant-documents.tar.gz"):
                with (
                    bundle.open(name) as stream,
                    tarfile.open(fileobj=stream, mode="r|gz") as archive,
                ):
                    for member in archive:
                        if not (member.isdir() or member.isfile()):
                            raise ValueError("Invalid archive member")
        for name in ("state/app.sqlite", "state/buyer-attempts.sqlite"):
            if "buyer" in name and not bundle.getinfo(name).file_size:
                continue
            file = work / Path(name).name
            file.write_bytes(bundle.read(name))
            with closing(sqlite3.connect(file.as_uri() + "?mode=ro&immutable=1", uri=True)) as db:
                if db.execute("PRAGMA quick_check").fetchall() != [("ok",)]:
                    raise ValueError("Integrity check failed")
                if db.execute("PRAGMA foreign_key_check").fetchone():
                    raise ValueError("Broken reference")
                if name == "state/app.sqlite":
                    if not db.execute("SELECT 1 FROM identity_membership LIMIT 1").fetchone():
                        raise ValueError("Missing membership")
                    db.execute("SELECT 1 FROM billing_workspace LIMIT 1")


def check_processing(host: str) -> list[str]:
    if host not in {"thinker", "pegasus"}:
        raise ValueError("Invalid active origin")
    directory = "/srv/traza" if host == "thinker" else "/home/ceron/apps/traza-standby"
    # Neither the Worker nor a successful static page can detect stopped processing jobs.
    result = subprocess.run(  # noqa: S603
        [
            "/usr/bin/ssh",
            "-o",
            "BatchMode=yes",
            "-o",
            "ConnectTimeout=8",
            host,
            "cd " + directory + " && systemctl --user is-active --quiet traza-role.timer"
            " && docker compose ps --format '{{.Service}} {{.State}} {{.Health}}'"
            " && systemctl --user is-active --quiet traza-directory.timer"
            ' && test "$(systemctl --user show -p Result --value'
            ' traza-directory.service)" = success'
            " && systemctl --user is-active --quiet traza-screening.timer"
            ' && test "$(systemctl --user show -p Result --value'
            ' traza-screening.service)" = success'
            " && docker compose exec -T api du -sk /app/runtime/work/object-store"
            " /app/runtime/work/tenant-documents"
            " && docker compose exec -T api df -Pk /app/runtime/work"
            " | awk 'NR==2{print $4, \"free\"}'"
            # Daemon liveness alone doesn't prove the signed callbacks are running.
            # Only send fixed status labels off the host, never log contents.
            " && docker compose logs --no-color --since 10m jobs | awk '"
            "/sensor: webhook_delivery_sensor/ {h=1} "
            "/sensor: document_processing_sensor/ {d=1} "
            "/sensor: scheduled_watch_sensor/ {w=1} "
            "/sensor: investigation_step_sensor/ {i=1} "
            "/RUN_FAILURE|ERROR/ {e=1} "
            'END {if (d && w && i && h) print "polling"; if (e) print "job-error"}\'',
        ],
        timeout=25,
        capture_output=True,
        text=True,
        check=True,
    )
    rows = [line.split() for line in result.stdout.splitlines()]
    failures = []
    if ["polling"] not in rows:
        failures.append("missing scheduled work checks")
    if ["job-error"] in rows:
        failures.append("background work failed")
    for name in ("api", "scanner", "definitions", "jobs"):
        if [name, "running", "healthy"] not in rows:
            failures.append(name + " unhealthy")
    sizes = [
        int(row[0])
        for row in rows
        if len(row) == 2 and row[0].isdigit() and row[1].startswith("/app/")
    ]
    if len(sizes) != 2:
        failures.append("cannot measure private storage")
    elif sum(sizes) >= 1024 * 1024:
        failures.append("review shared Cloudflare storage usage")
    if not any(len(row) == 2 and row[1] == "free" and int(row[0]) > 5 * 1024**2 for row in rows):
        failures.append("check active host free space")
    return failures


def run() -> None:
    os.umask(0o077)
    PRIVATE.mkdir(mode=0o700, exist_ok=True)
    if PRIVATE.is_symlink() or PRIVATE.stat().st_mode & 0o077:
        raise RuntimeError("Invalid backup directory")
    previous = json.loads(STATE.read_text()) if STATE.exists() else {}
    now = datetime.now(UTC)
    day = now - timedelta(hours=7, minutes=15)
    slot = (day.weekday() + 1) % 7
    daily = PRIVATE / f"day-{slot}.zip"
    date = day.date().isoformat()
    state = {"checked": now.isoformat(), "backup": previous.get("backup")}
    failures: list[str] = []
    with tempfile.TemporaryDirectory(dir=PRIVATE) as folder:
        work = Path(folder)
        try:
            report = work / "status.json"
            download("ops/latest.json", report)
            result = json.loads(report.read_text())
            if not -60 <= time.time() - result["checkedAt"] / 1000 <= 900:
                failures.append("stale heartbeat")
            if result["failures"]:
                failures.extend("Cloudflare check " + name for name in result["failures"])
            state["worker"] = result
        except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError):
            failures.append("cannot read Cloudflare status")
        if state["backup"] != date or not daily.is_file():
            try:
                candidate = work / "checkpoint.zip"
                download("state/checkpoint-v2.zip", candidate)
                verify(candidate, work, mirror=True)
                os.replace(candidate, daily)
                prune_copies()
                state["backup"] = date
            except (
                OSError,
                subprocess.SubprocessError,
                ValueError,
                KeyError,
                sqlite3.Error,
                tarfile.TarError,
                zipfile.BadZipFile,
                EOFError,
            ):
                failures.append("backup unavailable or invalid")
    try:
        failures.extend(check_processing(state.get("worker", {}).get("active", "thinker")))
    except (OSError, ValueError, subprocess.SubprocessError):
        failures.append("cannot verify active jobs or public sources")
    # A successful relay records the original publication mtime, so an
    # hourly sync of an old generation cannot make it look fresh.
    year = now.astimezone(ZoneInfo("America/Bogota")).year
    for y in (year - 1, year):
        for stage in ("contracts", "plans", "processes"):
            receipt = ROOT / "public-index" / f"{stage}-{y}.sqlite.sent"
            try:
                issued, size = map(int, receipt.read_text().strip().split(":"))
                if not 0 < size or not -60 <= now.timestamp() - issued < 36 * 3600:
                    failures.append(f"index refresh overdue {stage} {y}")
            except (OSError, ValueError):
                failures.append(f"index sync unverified {stage} {y}")
    state["failures"] = failures
    # Record the transition first. A stalled macOS notification must never
    # make an earlier successful check appear current or trigger a retry storm.
    temp = STATE.with_suffix(".tmp")
    temp.write_text(json.dumps(state, sort_keys=True))
    temp.replace(STATE)
    old = previous.get("failures", [])
    if set(failures) - set(old) or (old and not failures):
        message = ", ".join(failures) if failures else "Service and backups recovered"
        try:
            subprocess.run(  # noqa: S603
                [
                    "/usr/bin/osascript",
                    "-e",
                    f'display notification "{message}" with title "Traza"',
                ],
                timeout=10,
                check=True,
            )
        except (OSError, subprocess.SubprocessError):
            print(f"{now.isoformat()} Traza notification unavailable: {message}", file=sys.stderr)
    if failures:
        raise SystemExit(1)


if __name__ == "__main__":
    run()
