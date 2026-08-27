from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from pydantic import BaseModel

from cpdi_agent import AgentToolRegistry, ToolServices
from cpdi_contracts import (
    AgentContext,
    AnalyticalQueryResponse,
    AssetDetail,
    CatalogSearchResult,
    EvidenceRef,
    MetricResult,
    ReadContext,
    ReportDraftResult,
    SearchResponse,
)

ROOT = Path(__file__).resolve().parents[3]
FIXTURES = ROOT / "fixtures/contracts/valid"
NOW = datetime(2026, 8, 27, 16, 0, tzinfo=UTC)


class FixedClock:
    def __init__(self) -> None:
        self.value = NOW

    def now_utc(self) -> datetime:
        value = self.value
        self.value += timedelta(milliseconds=1)
        return value


class Timer:
    def __init__(self) -> None:
        self.value = 100.0

    def monotonic(self) -> float:
        self.value += 0.01
        return self.value


def evidence(evidence_id: str = "evidence-query-1") -> EvidenceRef:
    return EvidenceRef(
        evidence_id=evidence_id,
        evidence_type="query_execution",
        object_id="query-1",
        source_revision_id="revision-1",
        label="Approved query evidence",
        access_class="authorized",
        as_of=NOW,
    )


def load(model: type[BaseModel], name: str) -> BaseModel:
    payload = json.loads((FIXTURES / f"{name}.json").read_text(encoding="utf-8"))
    return model.model_validate(payload)


class CatalogService:
    def __init__(self) -> None:
        self.calls = []

    def search_assets(self, request, context):
        self.calls.append(("search", request, context))
        return load(CatalogSearchResult, "CatalogSearchResult")

    def get_asset(self, asset_id, options, context):
        self.calls.append(("get", asset_id, options, context))
        result = load(AssetDetail, "AssetDetail")
        return result.model_copy(update={"evidence": [evidence("evidence-asset-1")]})


class DocumentService:
    def __init__(self) -> None:
        self.calls = []

    def search(self, request, context):
        self.calls.append((request, context))
        return load(SearchResponse, "SearchResponse")


class MetricService:
    def __init__(self) -> None:
        self.calls = []

    def run(self, request, context):
        self.calls.append((request, context))
        result = load(MetricResult, "MetricResult")
        return result.model_copy(update={"evidence": [evidence("evidence-metric-1")]})


class QueryService:
    def __init__(self) -> None:
        self.calls = []

    def execute(self, request, context):
        self.calls.append((request, context))
        result = load(AnalyticalQueryResponse, "AnalyticalQueryResponse")
        return result.model_copy(
            update={
                "rows": [["11", 1.7]],
                "row_count": 1,
                "evidence": [evidence()],
            }
        )


class ReportService:
    def __init__(self) -> None:
        self.calls = []

    def prepare(self, request, context):
        self.calls.append((request, context))
        result = load(ReportDraftResult, "ReportDraftResult")
        return result.model_copy(update={"evidence": [evidence("evidence-report-1")]})


def agent_context(*, max_tool_calls: int = 6) -> AgentContext:
    return AgentContext(
        agent_run_id="agent-1",
        principal_id="analyst-a",
        tenant_id="tenant-a",
        roles=["analyst"],
        purpose_code="decision_support",
        locale="es-CO",
        max_tool_calls=max_tool_calls,
        max_query_rows=25,
    )


@pytest.fixture
def services():
    return ToolServices(
        catalog=CatalogService(),
        documents=DocumentService(),
        metrics=MetricService(),
        queries=QueryService(),
        reports=ReportService(),
    )


@pytest.fixture
def registry(services):
    return AgentToolRegistry(services)


@pytest.fixture
def context():
    return agent_context()


@pytest.fixture
def read_context():
    return ReadContext(
        trace_id="trace-agent",
        principal_id="analyst-a",
        tenant_id="tenant-a",
        purpose_code="decision_support",
    )


@pytest.fixture
def anyio_backend():
    return "asyncio"
