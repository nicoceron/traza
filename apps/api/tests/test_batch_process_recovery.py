"""Kill a separate API worker: real HTTP/state/parser path, isolated fixture transport."""

from __future__ import annotations

import asyncio
import json
import multiprocessing
import os
import signal
import socket
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import httpx
import pytest
import uvicorn
from ops.runtime.organization_reads import SCREENING_TTL_SECONDS, OrganizationReads
from test_batch_execution_concurrency import context, queued
from tests.e2e.test_multisource_organization_screening import SourceFetcher

from cpdi_api import ApiServices, RepeatedWorkService, StaticHealthService, create_app
from cpdi_app_state import SQLiteApplicationState
from cpdi_config import ApiSettings
from cpdi_contracts import Conflict, MutationContext
from cpdi_contracts.repeated_work import ClaimedItem


class Clock:
    def __init__(self, path):
        self.path = Path(path)

    def now_utc(self):
        return datetime.fromisoformat(self.path.read_text())


class Ids:
    def new_uuid(self):
        return str(uuid4())


class Log:
    def warning(self, *_args, **_kwargs):
        pass

    info = error = debug = warning


def reopen(root):
    return SQLiteApplicationState(
        root / "app.sqlite",
        clock=Clock(root / "clock.txt"),
        id_factory=Ids(),
        pepper_file=root / "pepper",
    )


class ObservedReads(OrganizationReads):
    """Only control the documented source clock/transport, not accepted results."""

    def __init__(self, root, blocked, mode):
        self.subjects = 0
        self.source_clock = root / "source-clock.txt"
        fixture = SourceFetcher()
        counter = 0

        async def fetch(request, context, work):
            nonlocal counter
            counter += 1
            with (root / "fetches.jsonl").open("a") as stream:
                stream.write(json.dumps({"mode": mode, "url": str(request.url)}) + "\n")
                stream.flush()
                os.fsync(stream.fileno())
            if mode == "interrupt" and counter == 3:
                spool = work / "download.part"
                spool.write_bytes(b"ISOLATED_INTERRUPTED_RAW_SOURCE")
                blocked.send(str(spool))
                await asyncio.Event().wait()
            return await fixture(request, context, work)

        super().__init__(
            root / "sources", fetcher=fetch, now=lambda: float(self.source_clock.read_text())
        )

    def _advance_if_second(self):
        self.subjects += 1
        if self.subjects == 2:
            epoch = float(self.source_clock.read_text()) + SCREENING_TTL_SECONDS + 1
            self.source_clock.write_text(str(epoch))

    async def screening(self, name):
        self._advance_if_second()
        return await super().screening(name)

    async def screening_sources(self, name, source_ids):
        self._advance_if_second()
        return await super().screening_sources(name, source_ids)


def serve(root, settings, sock, ready, blocked, mode):
    """Normal ASGI app/auth, real batch executor; unrelated services are unused."""
    root = Path(root)
    state, unused = reopen(root), SimpleNamespace()
    reads = ObservedReads(root, blocked, mode)
    services = ApiServices(
        catalog=unused,
        application_state=state,
        quality=unused,
        geographies=unused,
        geometry=unused,
        entities=unused,
        metric_registry=unused,
        metrics=unused,
        documents=unused,
        queries=unused,
        report_drafts=unused,
        reports=unused,
        agents=unused,
        health=StaticHealthService("isolated-crash", state._clock),
        logger=Log(),
        organization_reads=reads,
        repeated_work=RepeatedWorkService(state, reads),
    )
    app = create_app(ApiSettings.model_validate(settings), services)
    # State was initialized by the fixture. This slice exercises requests and
    # process death, not startup maintenance or unrelated report/document services.
    config = uvicorn.Config(app, log_level="error", lifespan="off")
    ready.set()
    uvicorn.Server(config).run(sockets=[sock])


@contextmanager
def worker(bundle, root, mode):
    mp = multiprocessing.get_context("spawn")
    receive, send = mp.Pipe(duplex=False)
    ready = mp.Event()
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        sock.listen(8)
        port = sock.getsockname()[1]
        process = mp.Process(
            target=serve,
            args=(root, bundle.settings.model_dump(mode="json"), sock, ready, send, mode),
        )
        process.start()
        try:
            assert ready.wait(15), "isolated API composition did not finish"
            with httpx.Client(
                base_url=f"http://127.0.0.1:{port}", timeout=15, headers=bundle.auth
            ) as client:
                # The inherited listening socket accepts a request while uvicorn starts.
                assert client.get("/health/live").status_code == 200
                yield process, client, receive
        finally:
            if process.is_alive():
                process.terminate()
            process.join(5)
            if process.is_alive():
                process.kill()
                process.join(5)
            send.close()
            receive.close()
            process.close()


def fetches(root):
    path = root / "fetches.jsonl"
    return path.read_text().splitlines() if path.exists() else []


def execute(client, identity, body, key):
    return client.post(
        f"/v1/batches/{identity}/execute", json=body, headers={"Idempotency-Key": key}
    )


@pytest.mark.skipif(os.name != "posix", reason="requires actual POSIX SIGKILL")
@pytest.mark.parametrize("recovery", ["lease_expiry", "cancel_resume"])
def test_sigkill_recovery_never_rebills_completed_or_expands_confirmed_work(
    api_bundle, tmp_path, recovery
):
    batch, _cases = queued(api_bundle.state, count=3)
    now = api_bundle.state._clock.now_utc()
    (tmp_path / "clock.txt").write_text(now.isoformat())
    (tmp_path / "source-clock.txt").write_text(str(now.timestamp()))
    original = {"max_items": 2, "expected_version": batch.version}
    key = "isolated-killed-execution"
    with worker(api_bundle, tmp_path, "interrupt") as (process, client, blocked):
        with ThreadPoolExecutor(max_workers=1) as requests:
            pending = requests.submit(execute, client, batch.batch_id, original, key)
            assert blocked.poll(12), "worker did not reach second-row download"
            orphan = Path(blocked.recv())
            assert orphan.is_file()
            response = client.get(f"/v1/batches/{batch.batch_id}")
            assert response.status_code == 200, response.text
            interrupted = response.json()
            assert [item["state"] for item in interrupted["items"]] == [
                "succeeded",
                "running",
                "pending",
            ]
            durable = reopen(tmp_path)
            ctx = context("read-before-kill")
            with durable.read(ctx) as session:
                first = session.workflows.get(batch.items[0].case_id, ctx)
                usage = session.usage.attempts(ctx).items
            assert len(usage) == 1 and usage[0].units == 1
            os.kill(process.pid, signal.SIGKILL)
            process.join(5)
            assert process.exitcode == -signal.SIGKILL
            with pytest.raises(httpx.TransportError):
                pending.result(5)
    calls = fetches(tmp_path)
    assert len(calls) == 3 and orphan.is_file()
    with worker(api_bundle, tmp_path, "resume") as (_process, client, _blocked):
        principal = client.get("/v1/me").json()["principal_id"]
        replay = execute(client, batch.batch_id, original, key)
        assert replay.status_code == 200 and replay.json() == interrupted
        assert fetches(tmp_path) == calls
        active = execute(
            client,
            batch.batch_id,
            {"max_items": 1, "expected_version": interrupted["version"]},
            "isolated-before-expiry",
        )
        assert (
            active.status_code == 409
            and active.json()["error"]["code"] == "REPEAT_EXECUTION_ACTIVE"
        )
        assert fetches(tmp_path) == calls
        # Retain the original lease for a late-result fencing check; read only.
        with durable._database.connection() as db:
            row = db.execute(
                "SELECT * FROM repeat_item_lease WHERE batch_id=?", (batch.batch_id,)
            ).fetchone()
        item = interrupted["items"][1]
        stale = ClaimedItem(
            batch_id=batch.batch_id,
            row_id=item["row_id"],
            case_id=item["case_id"],
            case_revision=item["case_revision"],
            policy_version=batch.policy_version,
            lease_token=row["lease_token"],
            lease_until=datetime.fromisoformat(row["lease_until"]),
            operation_key=f"repeat:{batch.batch_id}:{item['row_id']}:{item['refresh_generation']}",
        )
        expected_version = interrupted["version"]
        if recovery == "cancel_resume":
            for action, expected_states in (
                ("cancel", ["succeeded", "cancelled", "cancelled"]),
                ("resume", ["succeeded", "pending", "pending"]),
            ):
                body = {"expected_version": expected_version}
                headers = {"Idempotency-Key": f"isolated-{action}"}
                route = f"/v1/batches/{batch.batch_id}/{action}"
                command = client.post(route, json=body, headers=headers)
                assert command.status_code == 200, command.text
                assert [item["state"] for item in command.json()["items"]] == expected_states
                assert command.json()["items"][0] == interrupted["items"][0]
                assert client.post(route, json=body, headers=headers).json() == command.json()
                expected_version = command.json()["version"]
                assert fetches(tmp_path) == calls
            # Neither command revives or extends the killed command's row set.
            replay = execute(client, batch.batch_id, original, key)
            assert replay.status_code == 200 and replay.json() == interrupted
            assert fetches(tmp_path) == calls
        # Let both clocks converge after the kill. This expires the lease and
        # source cooldown without creating future-dated accepted evidence.
        source_clock = tmp_path / "source-clock.txt"
        epoch = float(source_clock.read_text()) + 360
        source_clock.write_text(str(epoch))
        now = datetime.fromtimestamp(epoch, tz=Clock(tmp_path / "clock.txt").now_utc().tzinfo)
        (tmp_path / "clock.txt").write_text(now.isoformat())
        recovered = execute(
            client,
            batch.batch_id,
            {"max_items": 1, "expected_version": expected_version},
            "isolated-explicit-recovery",
        )
        assert recovered.status_code == 200, recovered.text
        value = recovered.json()
        assert [item["state"] for item in value["items"]] == ["succeeded", "succeeded", "pending"]
        assert [item["attempts"] for item in value["items"]] == [
            1,
            2 if recovery == "lease_expiry" else 1,
            0,
        ]
        assert value["items"][0] == interrupted["items"][0]
        assert len(fetches(tmp_path)) == 5
        assert not orphan.exists(), "next exclusive source fill must clean killed-process scratch"
        final_calls = fetches(tmp_path)
        retained = execute(
            client,
            batch.batch_id,
            {"max_items": 1, "expected_version": expected_version},
            "isolated-explicit-recovery",
        )
        assert retained.status_code == 200 and retained.json() == value
        assert fetches(tmp_path) == final_calls
        assert replay.json()["items"][2]["state"] == "pending"
        with durable.read(ctx) as session:
            assert session.workflows.get(first.case_id, ctx) == first
            entries = session.usage.attempts(ctx).items
        assert usage[0] in entries
        assert sum(row.units for row in entries) == 2
        outcome = "interrupted" if recovery == "lease_expiry" else "cancelled"
        abandoned = [row for row in entries if row.outcome == outcome]
        assert len(entries) == 3
        assert all(row.source_calls == 1 for row in entries if row.outcome == "completed")
        assert len(abandoned) == 1 and abandoned[0].source_calls is None and abandoned[0].units == 0
        old_context = MutationContext(
            trace_id="stale-completion",
            principal_id=principal,
            tenant_id="tenant-a",
            purpose_code="private_repeated_work",
            idempotency_key=key,
        )
        with durable.write(old_context) as session, pytest.raises(Conflict) as rejected:
            session.repeated_work.complete_refresh(stale, [], None, old_context)
        assert rejected.value.to_error_detail().code == "REPEAT_VERSION_CONFLICT"
        with durable.read(ctx) as session:
            assert session.repeated_work.batch(batch.batch_id, ctx).model_dump(mode="json") == value
            assert session.usage.attempts(ctx).items == entries
