from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from pydantic import SecretStr

from cpdi_api import ApiServices, StaticHealthService, create_app, create_internal_callback_app
from cpdi_app_state import SQLiteApplicationState
from cpdi_config import ApiSettings
from cpdi_contracts import (
    AgentRunResult,
    AnalyticalQueryResponse,
    CatalogSearchResult,
    CreateApiClientRequest,
    CursorPage,
    HashRef,
    MutationContext,
    ObjectRef,
    QueryLimits,
    ReportArtifact,
    SearchResponse,
)

NOW = datetime(2026, 8, 27, 12, 0, tzinfo=UTC)


class Clock:
    def __init__(self) -> None:
        self.value = NOW

    def now_utc(self) -> datetime:
        value = self.value
        self.value += timedelta(microseconds=1)
        return value


class Ids:
    def __init__(self) -> None:
        self.value = 0

    def new_uuid(self) -> str:
        self.value += 1
        return f"{self.value:08d}"


class Logger:
    def __init__(self) -> None:
        self.events: list[tuple[str, dict[str, Any]]] = []

    def bind(self, **context: Any) -> Logger:
        del context
        return self

    def debug(self, event: str, **fields: Any) -> None:
        self.events.append((event, fields))

    info = debug
    warning = debug
    error = debug


class Catalog:
    def __init__(self) -> None:
        self.last: tuple[Any, Any] | None = None

    def search_assets(self, request, context):
        self.last = (request, context)
        return CatalogSearchResult(items=[], next_cursor=None, total_estimate=0)


class Documents:
    def __init__(self) -> None:
        self.last: tuple[Any, Any] | None = None

    def search(self, request, context):
        self.last = (request, context)
        return SearchResponse(
            index_version="test-v1", hits=[], warnings=[], trace_id=context.trace_id
        )


class Geographies:
    def __init__(self) -> None:
        self.last: tuple[Any, Any, Any] | None = None

    def search(self, request, page, context):
        self.last = (request, page, context)
        return CursorPage(items=[], next_cursor=None)


class Queries:
    def __init__(self) -> None:
        self.last: tuple[Any, Any] | None = None

    def execute(self, request, context):
        self.last = (request, context)
        digest = HashRef(hex_digest="0" * 64)
        return AnalyticalQueryResponse(
            query_execution_id="query-test",
            query_hash=digest,
            columns=[],
            rows=[],
            row_count=0,
            truncated=False,
            result_hash=digest,
            evidence=[],
            duration_ms=0,
            warnings=[],
        )


class Reports:
    def __init__(self) -> None:
        digest = HashRef(hex_digest="a" * 64)
        self.artifact = ReportArtifact(
            kind="pdf",
            object=ObjectRef(
                bucket="test",
                key="reports/test.pdf",
                sha256=digest,
                size_bytes=7,
                content_type="application/pdf",
            ),
            artifact_hash=digest,
        )

    def get(self, report_id, context):
        raise AssertionError((report_id, context))

    def get_artifact(self, report_id, kind, context):
        del report_id, context
        return self.artifact.model_copy(update={"kind": kind})

    def open_artifact(self, report_id, kind, context):
        del report_id, kind, context
        return BytesIO(b"%PDF-x")


class Agent:
    async def run(self, request, context):
        del request
        return AgentRunResult(
            agent_run_id=context.agent_run_id,
            status="insufficient_evidence",
            answer_markdown=None,
            claims=[],
            evidence=[],
            caveats=["TEST_NO_EVIDENCE"],
            unresolved_questions=[],
            model="fake",
            prompt_version="test-v1",
            tool_call_count=0,
            duration_ms=1,
            estimated_cost_usd=Decimal("0"),
        )


@pytest.fixture
def api_bundle(tmp_path: Path):
    clock = Clock()
    pepper = tmp_path / "pepper"
    pepper.write_bytes(b"p" * 32)
    pepper.chmod(0o600)
    callback = tmp_path / "callback-secret"
    callback.write_bytes(b"c" * 32)
    callback.chmod(0o600)
    state = SQLiteApplicationState(
        tmp_path / "app.sqlite",
        clock=clock,
        id_factory=Ids(),
        pepper_file=pepper,
        token_factory=lambda: "s" * 43,
    )
    state.initialize()
    state.bootstrap_tenant("tenant-a", "admin-a")
    state.bootstrap_tenant("tenant-b", "admin-b")
    state.register_internal_service("dagster-callback")
    context = MutationContext(
        trace_id="trace-bootstrap",
        principal_id="admin-a",
        tenant_id="tenant-a",
        purpose_code="bootstrap",
        idempotency_key="issue-api-client",
    )
    with state.write(context) as session:
        issued = session.principals.create_api_client(
            CreateApiClientRequest(
                tenant_id="tenant-a", display_name="API test", roles=["analyst"]
            ),
            context,
        )
    settings = ApiSettings.model_validate(
        {
            "common": {
                "environment": "test",
                "release_id": "release-test",
                "service_name": "api",
                "state_dir": str(tmp_path / "state"),
                "work_dir": str(tmp_path / "work"),
                "cache_dir": str(tmp_path / "cache"),
            },
            "edge": {"mode": "direct", "public_base_url": "https://api.example.test"},
            "cors_allowed_origins": ["https://app.example.test"],
            "max_request_bytes": 1024,
            "max_concurrent_requests": 4,
            "catalog_db_path": str(tmp_path / "catalog.sqlite"),
            "app_db_path": str(tmp_path / "app.sqlite"),
            "internal_callback_secret_file": str(callback),
            "app_token_pepper_file": str(pepper),
            "agent_enabled": True,
        }
    )
    logger = Logger()
    catalog = Catalog()
    documents = Documents()
    geographies = Geographies()
    queries = Queries()
    reports = Reports()
    services = ApiServices(
        catalog=catalog,
        application_state=state,
        quality=SimpleNamespace(),
        geographies=geographies,
        geometry=SimpleNamespace(),
        entities=SimpleNamespace(),
        metric_registry=SimpleNamespace(),
        metrics=SimpleNamespace(),
        documents=documents,
        queries=queries,
        report_drafts=SimpleNamespace(),
        reports=reports,
        agents=Agent(),
        health=StaticHealthService(settings.common.release_id, clock),
        logger=logger,
    )
    token = issued.bearer_token.get_secret_value()
    return SimpleNamespace(
        settings=settings,
        services=services,
        state=state,
        token=token,
        auth={"Authorization": f"Bearer {token}"},
        public=create_app(settings, services),
        internal=create_internal_callback_app(settings, services),
        callback_secret=SecretStr("c" * 32),
        logger=logger,
        catalog=catalog,
        documents=documents,
        geographies=geographies,
        queries=queries,
        reports=reports,
    )


@pytest.fixture
def valid_query_body() -> dict[str, Any]:
    return {
        "sql": "SELECT 1 FROM gold.allowed",
        "parameters": {},
        "limits": QueryLimits().model_dump(mode="json"),
    }
