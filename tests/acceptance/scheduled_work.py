"""Opt-in real daemon/gRPC worker-loss acceptance; no production state/network."""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
import re
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path

import httpx
import yaml
from apps.api.tests.conftest import api_bundle
from apps.api.tests.test_scheduled_work_routes import make_watch
from tests.acceptance.scheduled_stack import Clock, state

import dagster as dg
from cpdi_contracts import MutationContext, ReadContext
from cpdi_contracts.repeated_work import ScheduledExecuteRequest, UpdateWatch, WatchContent
from cpdi_orchestration import SignedReportStateCallbackClient

REPO = Path(__file__).resolve().parents[2]


def wait(label, check, *, seconds=180):
    end, progress = time.monotonic() + seconds, 0.0
    while time.monotonic() < end:
        value = check()
        if value:
            print(json.dumps({"event": label, "at": Clock().now_utc().isoformat()}), flush=True)
            return value
        if time.monotonic() >= progress:
            print(
                json.dumps({"waiting": label, "remaining_seconds": round(end - time.monotonic())}),
                flush=True,
            )
            progress = time.monotonic() + 60
        time.sleep(1)
    raise TimeoutError(label)


def port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def tcp_ready(value):
    try:
        with socket.create_connection(("127.0.0.1", value), timeout=0.5):
            return True
    except OSError:
        return False


def context(key):
    return MutationContext(
        trace_id="isolated-scheduler-acceptance",
        principal_id="admin-a",
        tenant_id="tenant-a",
        purpose_code="isolated_acceptance",
        idempotency_key=key,
    )


def saved(path, watch_id):
    ctx = ReadContext(
        trace_id="isolated-scheduler-read",
        principal_id="admin-a",
        tenant_id="tenant-a",
        purpose_code="isolated_acceptance",
    )
    with state(path).read(ctx) as session:
        watch = session.repeated_work.watch(watch_id, ctx)
        work = session.workflows.get(watch.case_id, ctx)
        usage = session.usage.attempts(ctx).items
    return {
        "watch": watch.model_dump(mode="json"),
        "work": work.model_dump(mode="json"),
        "usage": [row.model_dump(mode="json") for row in usage],
    }


def run_record(run):
    return {"run_id": run.run_id, "status": run.status.value, "tags": run.tags}


class Stack:
    def __init__(self, path):
        self.path, self.children, self.logs = path, [], []
        self.env = {
            **os.environ,
            "DAGSTER_HOME": str(path / "dagster"),
            "CPDI_SCHEDULED_ACCEPTANCE_ROOT": str(path),
        }
        self.bin = Path(sys.executable).parent
        self.api_port, self.grpc_port = port(), port()
        self.workspace = path / "workspace.yaml"

    def start(self, name, command):
        log = (self.path / f"{name}-{len(self.children)}.log").open("wb")
        child = subprocess.Popen(
            command,
            cwd=REPO,
            env=self.env,
            stdout=log,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
        self.children.append(child)
        self.logs.append(log)
        return child

    def api(self):
        child = self.start(
            "api",
            [
                str(self.bin / "uvicorn"),
                "tests.acceptance.scheduled_stack:app",
                "--factory",
                "--host",
                "127.0.0.1",
                "--port",
                str(self.api_port),
                "--lifespan",
                "off",
                "--log-level",
                "warning",
            ],
        )
        wait("api_ready", lambda: tcp_ready(self.api_port))
        assert (
            httpx.get(f"http://127.0.0.1:{self.api_port}/internal/health/details").status_code
            == 200
        )
        return child

    def code(self):
        child = self.start(
            "code",
            [
                str(self.bin / "dagster"),
                "api",
                "grpc",
                "--host",
                "127.0.0.1",
                "--port",
                str(self.grpc_port),
                "-m",
                "tests.acceptance.scheduled_stack",
                "-a",
                "definitions",
            ],
        )
        wait("code_ready", lambda: tcp_ready(self.grpc_port))
        return child

    def daemon(self):
        return self.start(
            "daemon", [str(self.bin / "dagster-daemon"), "run", "-w", str(self.workspace)]
        )

    def cli(self, *args):
        return subprocess.run(
            [str(self.bin / "dagster"), *args],
            cwd=REPO,
            env=self.env,
            check=True,
            capture_output=True,
            text=True,
            timeout=60,
        ).stdout

    def close(self):
        for child in reversed(self.children):
            if child.poll() is None:
                os.killpg(child.pid, signal.SIGTERM)
                try:
                    child.wait(10)
                except subprocess.TimeoutExpired:
                    os.killpg(child.pid, signal.SIGKILL)
                    child.wait(5)
        for log in self.logs:
            log.close()


def ticks(instance):
    sensor = next(
        row for row in instance.all_instigator_state() if row.name == "scheduled_watch_sensor"
    )
    return instance.get_ticks(sensor.instigator_origin_id, sensor.selector_id, limit=10)


def cancellation(path, stack, instance, watch, callbacks, receipt):
    wait("committed_response_barrier", lambda: (path / "response-barrier.json").is_file())
    barrier = json.loads((path / "response-barrier.json").read_text())
    run = instance.get_run_by_id(barrier["run_id"])
    assert run.status is dg.DagsterRunStatus.STARTED and barrier["status"] == 200
    accepted = saved(path, watch.watch_id)
    assert accepted["watch"]["last_success"] is not None
    assert len(accepted["usage"]) == 1 and accepted["usage"][0]["units"] == 1
    assert len((path / "source-calls.jsonl").read_text().splitlines()) == 3
    # The normal launcher sends the gRPC termination request to the real worker.
    # Do not report a terminal Dagster event or alter application state ourselves.
    assert instance.run_launcher.terminate(run.run_id)
    terminal = wait(
        "worker_cancelled",
        lambda: value if (value := instance.get_run_by_id(run.run_id)).is_finished else None,
    )
    assert terminal.status is dg.DagsterRunStatus.CANCELED
    assert not any(
        event.dagster_event_type == dg.DagsterEventType.STEP_RESTARTED
        for event in instance.all_logs(run.run_id)
    )
    assert len((path / "callback-requests.jsonl").read_text().splitlines()) == 1
    (path / "release-response").touch()
    (path / "control.json").write_text(json.dumps({"phase": "recover"}))
    ticket = ScheduledExecuteRequest(dispatch_id=run.tags["cpdi/request_id"], attempt=1)
    replay = asyncio.run(callbacks.repeated_execute(ticket, run.run_id))
    assert replay.state == "completed"
    assert saved(path, watch.watch_id) == accepted
    ctx = context("pause-after-delivery-cancel")
    body = UpdateWatch(
        expected_version=accepted["watch"]["version"],
        content=WatchContent.model_validate(
            {**accepted["watch"], "enabled": False}, extra="ignore"
        ),
    )
    with state(path).write(ctx) as session:
        paused = session.repeated_work.update_watch(watch.watch_id, body, ctx)
    assert paused.activity == "paused"
    boundary = time.time()
    wait(
        "paused_sensor_tick",
        lambda: any(t.timestamp > boundary and t.is_completed for t in ticks(instance)),
    )
    after = saved(path, watch.watch_id)
    assert after["work"] == accepted["work"] and after["usage"] == accepted["usage"]
    assert len(instance.get_runs(filters=dg.RunsFilter(job_name="scheduled_watch_job"))) == 1
    assert len((path / "source-calls.jsonl").read_text().splitlines()) == 3
    assert len((path / "callback-requests.jsonl").read_text().splitlines()) == 2
    receipt["cancellation"] = {
        "run": run_record(terminal),
        "accepted_before_cancel": accepted,
        "replayed": replay.model_dump(mode="json"),
        "paused": after,
    }


def finish(path, instance, receipt):
    assert all(
        hashlib.sha256((REPO / relative).read_bytes()).hexdigest() == digest
        for relative, digest in receipt["source_sha256"].items()
    )
    receipt["heartbeats"] = {
        key: {"timestamp": value.timestamp, "daemon_id": value.daemon_id}
        for key, value in instance.get_daemon_heartbeats().items()
    }
    receipt["ticks"] = [
        {
            "id": tick.tick_id,
            "status": tick.status.value,
            "timestamp": tick.timestamp,
            "run_ids": tick.run_ids,
        }
        for tick in ticks(instance)
    ]
    assert all(
        row.name == "scheduled_watch_sensor"
        for row in instance.all_instigator_state()
        if row.is_running
    )
    receipt["completed_at"] = Clock().now_utc().isoformat()
    (path / "receipt.json").write_text(json.dumps(receipt, indent=2) + "\n")
    print(json.dumps({"passed": True, "receipt": str(path / "receipt.json")}), flush=True)


def acceptance(path, scenario):
    stack = Stack(path)
    bundle = api_bundle.__wrapped__(path)
    bundle.state._clock = Clock()
    for name in ("pepper", "callback-secret"):
        # File-based signers trim whitespace; encode random bytes as text.
        (path / name).write_text(os.urandom(32).hex())
        (path / name).chmod(0o600)
    (path / "api-settings.json").write_text(bundle.settings.model_dump_json())
    (path / "isolated.json").write_text(json.dumps({"api_port": stack.api_port}))
    (path / "control.json").write_text(json.dumps({"phase": scenario}))
    home = path / "dagster"
    home.mkdir()
    config = {
        "local_artifact_storage": {
            "module": "dagster._core.storage.root",
            "class": "LocalArtifactStorage",
            "config": {"base_dir": str(home / "storage")},
        },
        "storage": {"sqlite": {"base_dir": str(home / "sqlite")}},
        "run_launcher": {"module": "dagster._core.launcher", "class": "DefaultRunLauncher"},
        "run_coordinator": {
            "module": "dagster._core.run_coordinator",
            "class": "QueuedRunCoordinator",
        },
        "run_monitoring": {"enabled": True, "free_slots_after_run_end_seconds": 300},
        "concurrency": {
            "runs": {"max_concurrent_runs": 1},
            "pools": {"granularity": "op", "default_limit": 1},
        },
        "telemetry": {"enabled": False},
    }
    (home / "dagster.yaml").write_text(yaml.safe_dump(config))
    stack.workspace.write_text(
        yaml.safe_dump(
            {
                "load_from": [
                    {
                        "grpc_server": {
                            "host": "127.0.0.1",
                            "port": stack.grpc_port,
                            "location_name": "isolated_scheduled_work",
                        }
                    }
                ]
            }
        )
    )
    watch = make_watch(bundle.state)
    receipt = {
        "scope": "isolated_actual_daemon_fixture_transport",
        "scenario": scenario,
        "real_wall_clock": True,
        "git_commit": subprocess.check_output(
            ["git", "rev-parse", "HEAD"], cwd=REPO, text=True
        ).strip(),
        "source_sha256": {
            relative: hashlib.sha256((REPO / relative).read_bytes()).hexdigest()
            for relative in (
                "tests/acceptance/scheduled_work.py",
                "tests/acceptance/scheduled_stack.py",
                "tests/e2e/test_multisource_organization_screening.py",
                "apps/api/tests/test_scheduled_work_routes.py",
                "apps/api/tests/conftest.py",
                "apps/dagster/src/cpdi_orchestration/repeated_work.py",
                "apps/dagster/src/cpdi_orchestration/sensors.py",
                "apps/dagster/src/cpdi_orchestration/callbacks.py",
                "apps/api/src/cpdi_api/internal_repeated_work_routes.py",
                "ops/runtime/organization_reads.py",
                "uv.lock",
            )
        },
        "dagster_version": dg.__version__,
        "watch_id": watch.watch_id,
        "started_at": Clock().now_utc().isoformat(),
    }
    callbacks = SignedReportStateCallbackClient(
        f"http://127.0.0.1:{stack.api_port}", path / "callback-secret"
    )
    try:
        api, code = stack.api(), stack.code()
        stack.cli("instance", "migrate")
        stack.cli("sensor", "start", "-w", str(stack.workspace), "scheduled_watch_sensor")
        daemon = stack.daemon()
        with dg.DagsterInstance.from_config(str(home)) as instance:

            def runs():
                return instance.get_runs(filters=dg.RunsFilter(job_name="scheduled_watch_job"))

            if scenario == "cancel":
                cancellation(path, stack, instance, watch, callbacks, receipt)
                finish(path, instance, receipt)
                return
            wait("source_barrier", lambda: (path / "source-barrier.json").is_file())
            barrier = json.loads((path / "source-barrier.json").read_text())
            original = runs()[0]
            assert original.status is dg.DagsterRunStatus.STARTED
            assert original.tags["dagster/max_runtime"] == "1800"
            pid = None
            for event in instance.all_logs(original.run_id):
                match = re.fullmatch(r"Started process for run \(pid: (\d+)\)\.", event.message)
                if match:
                    pid = int(match.group(1))
            assert pid and os.getpgid(pid) == code.pid and barrier["pid"] == api.pid
            assert Path(barrier["spool"]).is_relative_to(path / "sources" / "scratch")
            before = saved(path, watch.watch_id)
            assert not before["usage"] and before["watch"]["last_success"] is None
            receipt["before_crash"] = {
                "run": run_record(original),
                "worker_pid": pid,
                "code_pid": code.pid,
                "api_pid": api.pid,
                "state": before,
            }
            # Stop the parent first so its cleanup thread cannot record child loss.
            os.kill(code.pid, signal.SIGSTOP)
            os.killpg(code.pid, signal.SIGKILL)
            api.kill()
            code.wait(5)
            api.wait(5)
            assert instance.get_run_by_id(original.run_id).status is dg.DagsterRunStatus.STARTED
            (path / "control.json").write_text(json.dumps({"phase": "recover"}))
            stack.api()
            stack.code()
            ticket = ScheduledExecuteRequest(
                dispatch_id=original.tags["cpdi/request_id"], attempt=1
            )
            current = asyncio.run(callbacks.repeated_execute(ticket, original.run_id))
            assert current.state == "running"
            assert len((path / "source-calls.jsonl").read_text().splitlines()) == 1
            receipt["live_lease_refusal"] = current.model_dump(mode="json")
            (path / "progress.json").write_text(json.dumps(receipt, indent=2))

            def orphan_finished():
                current_runs = runs()
                current = next(row for row in current_runs if row.run_id == original.run_id)
                if current.is_finished:
                    return current
                assert len(current_runs) == 1, "Active Dagster run must prevent redispatch"
                return None

            failed = wait("monitor_failed_orphan", orphan_finished, seconds=2040)
            assert failed.status is dg.DagsterRunStatus.FAILURE
            events = instance.all_logs(original.run_id)
            assert any("maximum runtime of 1800 seconds" in event.message for event in events)
            receipt["orphan_terminal"] = run_record(failed)
            replacement = wait(
                "replacement_succeeded",
                lambda: next(
                    (
                        run
                        for run in runs()
                        if run.run_id != original.run_id
                        and run.status is dg.DagsterRunStatus.SUCCESS
                    ),
                    None,
                ),
                seconds=360,
            )
            failed_record = instance.get_run_record_by_id(original.run_id)
            replacement_record = instance.get_run_record_by_id(replacement.run_id)
            assert replacement_record.start_time >= failed_record.end_time
            assert failed_record.end_time - failed_record.start_time >= 1800
            receipt["timing"] = {
                "original_start": failed_record.start_time,
                "original_end": failed_record.end_time,
                "replacement_start": replacement_record.start_time,
            }
            assert replacement.tags["cpdi/repeat_attempt"] == "2"
            assert replacement.tags["cpdi/request_id"] == original.tags["cpdi/request_id"]
            accepted = saved(path, watch.watch_id)
            assert accepted["work"]["revision"] == before["work"]["revision"] + 1
            assert accepted["watch"]["last_success"] is not None
            assert sorted(row["outcome"] for row in accepted["usage"]) == [
                "completed",
                "interrupted",
            ]
            assert sum(row["units"] for row in accepted["usage"]) == 1
            interrupted = next(row for row in accepted["usage"] if row["outcome"] == "interrupted")
            assert interrupted["source_calls"] is None and interrupted["units"] == 0
            assert not Path(barrier["spool"]).exists()
            assert len((path / "source-calls.jsonl").read_text().splitlines()) == 4
            assert (
                asyncio.run(callbacks.repeated_execute(ticket, original.run_id)).state
                == "completed"
            )
            assert saved(path, watch.watch_id) == accepted
            receipt["recovered"] = {"run": run_record(replacement), "state": accepted}
            daemon.terminate()
            daemon.wait(15)
            restarted = time.time()
            stack.daemon()
            wait(
                "restarted_daemon_tick",
                lambda: any(
                    tick.timestamp > restarted and tick.is_completed for tick in ticks(instance)
                ),
            )
            assert len(runs()) == 2 and saved(path, watch.watch_id) == accepted
            receipt["daemon_restart_no_duplicate"] = True
            finish(path, instance, receipt)
    finally:
        stack.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--scenario", choices=["crash", "cancel"], required=True)
    args = parser.parse_args()
    path = args.root
    if os.name != "posix":
        raise ValueError("POSIX_PROCESS_LIFECYCLE_REQUIRED")
    if (
        not path.is_absolute()
        or path.resolve() != path
        or not path.is_relative_to(REPO / "artifacts")
    ):
        raise ValueError("NEW_ABSOLUTE_ARTIFACT_DIRECTORY_REQUIRED")
    path.mkdir(mode=0o700, parents=True, exist_ok=False)
    acceptance(path, args.scenario)


if __name__ == "__main__":
    main()
