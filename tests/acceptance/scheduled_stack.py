"""Local process fixture: production definitions/API with bounded fixture transport."""

from __future__ import annotations

import asyncio
import json
import os
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

from ops.runtime.organization_reads import OrganizationReads
from tests.e2e.test_multisource_organization_screening import SourceFetcher

from cpdi_api import (
    ApiServices,
    RepeatedWorkService,
    StaticHealthService,
    create_internal_callback_app,
)
from cpdi_app_state import SQLiteApplicationState
from cpdi_config import ApiSettings
from cpdi_orchestration import SignedReportStateCallbackClient, build_definitions


def root():
    value = Path(os.environ["CPDI_SCHEDULED_ACCEPTANCE_ROOT"])
    if (
        not value.is_absolute()
        or value.resolve() != value
        or not (value / "isolated.json").is_file()
    ):
        raise ValueError("ISOLATED_ROOT_REQUIRED")
    return value


class Clock:
    def now_utc(self):
        return datetime.now(UTC)


class Ids:
    def new_uuid(self):
        return str(uuid4())


class Logger:
    def warning(self, *_args, **_kwargs):
        pass

    info = debug = error = warning


def state(path):
    return SQLiteApplicationState(
        path / "app.sqlite", clock=Clock(), id_factory=Ids(), pepper_file=path / "pepper"
    )


def append(path, value):
    with path.open("a") as stream:
        stream.write(json.dumps(value) + "\n")
        stream.flush()
        os.fsync(stream.fileno())


def definitions():
    path = root()
    settings = json.loads((path / "isolated.json").read_text())
    resources = SimpleNamespace(
        report_callbacks=SignedReportStateCallbackClient(
            f"http://127.0.0.1:{settings['api_port']}", path / "callback-secret"
        )
    )
    return build_definitions(resources)


def app():
    path = root()
    settings = ApiSettings.model_validate_json((path / "api-settings.json").read_text())
    database, unused, fixture = state(path), SimpleNamespace(), SourceFetcher()

    async def fetch(request, context, work):
        append(
            path / "source-calls.jsonl", {"url": str(request.url), "run": context.pipeline_run_id}
        )
        control = json.loads((path / "control.json").read_text())
        if control["phase"] == "crash":
            spool = work / "download.part"
            spool.write_bytes(b"ISOLATED_INTERRUPTED_SOURCE")
            (path / "source-barrier.json").write_text(
                json.dumps({"pid": os.getpid(), "spool": str(spool)})
            )
            await asyncio.Event().wait()
        return await fixture(request, context, work)

    reads = OrganizationReads(path / "sources", fetcher=fetch)
    services = ApiServices(
        catalog=unused,
        application_state=database,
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
        health=StaticHealthService("isolated-scheduler", Clock()),
        logger=Logger(),
        organization_reads=reads,
        repeated_work=RepeatedWorkService(database, reads),
    )
    internal = create_internal_callback_app(settings, services)

    async def transport(scope, receive, send):
        if scope["type"] == "http" and scope["path"] == "/internal/v1/repeated-work:execute":
            append(
                path / "callback-requests.jsonl",
                {
                    "run_id": dict(scope["headers"])[b"x-cpdi-run-id"].decode(),
                    "at": Clock().now_utc().isoformat(),
                },
            )

        async def observed_send(message):
            control = json.loads((path / "control.json").read_text())
            if (
                scope["type"] == "http"
                and scope["path"] == "/internal/v1/repeated-work:execute"
                and message["type"] == "http.response.start"
                and control["phase"] == "cancel"
            ):
                # The normal handler has already committed. Hold only delivery.
                headers = dict(scope["headers"])
                (path / "response-barrier.json").write_text(
                    json.dumps(
                        {"run_id": headers[b"x-cpdi-run-id"].decode(), "status": message["status"]}
                    )
                )
                async with asyncio.timeout(90):
                    while not (path / "release-response").exists():
                        await asyncio.sleep(0.1)
            await send(message)

        await internal(scope, receive, observed_send)

    return transport
