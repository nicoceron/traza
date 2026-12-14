"""Reconcile the local Compose stack with the single writer elected in R2."""

import json
import os
import shutil
import subprocess
import sys
import urllib.request
from pathlib import Path

BASE = "https://traza.nicocerond.workers.dev/api/origin/"
node = "pegasus" if Path.cwd().name == "traza-standby" else "thinker"
profile = "standby" if node == "pegasus" else node
project = "traza-standby" if node == "pegasus" else "traza"
private = Path.home() / ".config/agent-secrets"
services = ("jobs", "api", "scanner", "definitions")


def request(path, generation="", source=node):
    file = private / f"traza-{profile}.env"
    if file.stat().st_mode & 0o077:
        raise RuntimeError("Unsafe environment file mode")
    token = next(
        line.partition("=")[2]
        for line in file.read_text().splitlines()
        if line.startswith("TRAZA_CHECKPOINT_TOKEN=")
    )
    req = urllib.request.Request(BASE + path, method="GET" if path == "role" else "POST")  # noqa: S310
    req.add_header("User-Agent", "TrazaCheckpoint/1.0 (+https://traza.nicocerond.workers.dev)")
    req.add_unredirected_header("Authorization", "Bearer " + token)
    req.add_unredirected_header("X-Traza-Node", source)
    req.add_unredirected_header("X-Traza-Generation", generation)
    with urllib.request.urlopen(req, timeout=10) as response:  # noqa: S310
        return json.loads(response.read() or b"{}")


def run(*cmd):
    return subprocess.run(  # noqa: S603
        cmd, check=True, capture_output=True, text=True, timeout=100
    ).stdout.strip()


def compose(*args):
    return run("docker", "compose", *args)


def configure(generation, *, prepare):
    config = Path(".env.next")
    config.write_text(
        f"COMPOSE_PROJECT_NAME={project}\nTRAZA_PROFILE={profile}\n"
        f"TRAZA_NODE={node}\nTRAZA_GENERATION={generation}\n"
        f"TRAZA_PREPARE={int(prepare)}\n"
    )
    config.replace(".env")


def reconcile(role):
    generation = role["generation"]
    rows = compose("ps", "--format", "{{.Service}} {{.State}}:{{.Health}}")
    status = dict(row.split() for row in rows.splitlines())
    if not status.get("tunnel", "").startswith("running"):
        compose("up", "-d", "--no-recreate", "tunnel")
        return
    active = Path(".active")
    parked = Path(".standby")
    live_api = status.get("api") in ("running:healthy", "running:starting")
    if node != role["active"]:
        if parked.exists() and parked.read_text() == generation and live_api:
            return
        if request("role")["generation"] != generation:
            return
        active.unlink(missing_ok=True)
        parked.unlink(missing_ok=True)
        if any(name in status for name in services):
            compose("stop", "--timeout", "12", *services)
        if shutil.disk_usage(".").free < 5 * 1024**3:
            raise RuntimeError("Standby storage low")
        run(
            "docker",
            "image",
            "inspect",
            "--format",
            "{{.Id}}",
            *set(compose("config", "--images").splitlines()),
        )
        configure(generation, prepare=True)
        compose("config", "-q")
        compose("up", "-d", "--no-deps", "--force-recreate", "api")
        parked.write_text(generation)
        return

    if not live_api or not active.exists() or active.read_text() != generation:
        # The prepared process owns its own activation. Never restart it between
        # receiving the election and publishing its initial checkpoint.
        adopting = live_api and parked.exists() and parked.read_text() == role.get("parent")
        active.unlink(missing_ok=True)
        if "jobs" in status:
            compose("stop", "--timeout", "12", "jobs")
        if request("role")["generation"] != generation:
            return
        configure(generation, prepare=False)
        if not adopting:
            compose("up", "-d", "--no-deps", "--force-recreate", "api")
        active.write_text(generation)
        parked.unlink(missing_ok=True)
        Path(".warmed").unlink(missing_ok=True)
        # Start ancillary services independently of sign-in and public search.
        compose("up", "-d", "--no-recreate", "definitions", "scanner")
        return
    if status.get("api") == "running:healthy":
        for name in ("scanner", "definitions", "jobs"):
            if status.get(name) not in ("running:healthy", "running:starting"):
                compose("up", "-d", "--no-deps", "--force-recreate", name)
        warmed = Path(".warmed")
        if not warmed.exists() or warmed.read_text() != generation:
            run(
                "systemctl",
                "--user",
                "start",
                "--no-block",
                "traza-screening.service",
                "traza-directory.service",
            )
            warmed.write_text(generation)


def run_job(role, job_name):
    """Execute a scheduled container job with the live elected role and generation."""
    jobs = {
        "directory-publish": (
            True,
            [
                "python",
                "-m",
                "ops.runtime.directory_release",
                "publish",
                "--root",
                "/app/runtime/state/company-directory",
            ],
        ),
        "directory-hydrate": (
            False,
            [
                "python",
                "-m",
                "ops.runtime.directory_release",
                "hydrate",
                "--root",
                "/app/runtime/state/company-directory",
            ],
        ),
        "rollups-publish": (
            True,
            [
                "python",
                "-m",
                "ops.runtime.selective_rollups",
                "publish",
                "--recipe",
                "all",
                "--root",
                "/app/runtime/state/rollups",
            ],
        ),
        "rollups-hydrate": (
            False,
            [
                "python",
                "-m",
                "ops.runtime.selective_rollups",
                "hydrate",
                "--recipe",
                "all",
                "--root",
                "/app/runtime/state/rollups",
            ],
        ),
    }
    if job_name not in jobs:
        raise SystemExit(f"Unknown job: {job_name}")
    requires_active, command = jobs[job_name]
    is_active = role["active"] == node
    if requires_active and not is_active:
        return
    env_flags = [
        "-e",
        f"TRAZA_NODE={node}",
        "-e",
        f"TRAZA_GENERATION={role['generation']}",
        "-e",
        f"TRAZA_PREPARE={0 if is_active else 1}",
        "-e",
        "TRAZA_ACTIVE_GENERATION_FILE=",
        "-e",
        "TRAZA_EVIDENCE_TOKEN_FILE=/app/runtime/secrets/evidence-bridge-token",
        "-e",
        "CPDI_SOCRATA_APP_TOKEN_FILE=/app/runtime/secrets/socrata-app-token",
    ]
    docker_bin = shutil.which("docker") or "/usr/bin/docker"
    subprocess.run(  # noqa: S603
        [docker_bin, "compose", "exec", "-T", *env_flags, "api", *command],
        check=True,
        timeout=900,
    )


if __name__ == "__main__":
    os.umask(0o077)
    current = request("role")
    if sys.argv[1:] == ["status"]:
        print(json.dumps(current))
    elif sys.argv[1:] == ["promote", current["active"], current["generation"]]:
        print(json.dumps(request("promote", current["generation"], current["active"])))
    elif len(sys.argv) == 3 and sys.argv[1] == "run-job":
        run_job(current, sys.argv[2])
    elif not sys.argv[1:]:
        reconcile(current)
    else:
        raise SystemExit(
            "Expected status, run-job <job>, or promote CURRENT_HOST CURRENT_GENERATION"
        )
