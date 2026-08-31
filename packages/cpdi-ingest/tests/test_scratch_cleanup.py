from __future__ import annotations

import asyncio
import hashlib
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from cpdi_contracts import (
    ContractViolation,
    FetchRequest,
    HashRef,
    HttpObservation,
    RunContext,
    SnapshotPlan,
    SourceAsset,
)
from cpdi_ingest.http import FetchedResponse
from cpdi_ingest.raw import RawPreservationService
from cpdi_ingest.runners import SnapshotRunner

NOW = datetime(2026, 8, 30, tzinfo=UTC)


def _context() -> RunContext:
    return RunContext(
        trace_id="scratch-cleanup-test",
        pipeline_run_id="scratch-cleanup-pipeline",
        package_id="P07",
        idempotency_key="scratch-cleanup-0001",
        requested_by="pytest",
    )


def _request() -> FetchRequest:
    return FetchRequest(
        source_system_id="source-test",
        asset_id="asset-test",
        url="https://data.example.test/data.csv",
        host_policy_id="source-policy",
        expected_content_types=["text/csv"],
        idempotency_key="scratch-fetch-0001",
    )


def _asset() -> SourceAsset:
    return SourceAsset(
        asset_id="asset-test",
        source_system_id="source-test",
        external_id="dataset-test",
        canonical_url="https://data.example.test/data.csv",
        resource_kind="dataset",
        title="Test dataset",
        access_class="PUBLIC",
        materialization_tier=1,
        source_metadata={},
    )


def _fetched(path: Path, request: FetchRequest, *, classification: str) -> FetchedResponse:
    payload = path.read_bytes()
    return FetchedResponse(
        request=request,
        observation=HttpObservation(
            request_url=request.url,
            final_url=request.url,
            status_code=200,
            retrieved_at=NOW,
            duration_ms=1,
            selected_headers={"content-type": "text/html"},
            redirect_chain=[],
            content_signature=hashlib.sha256(payload).hexdigest(),
        ),
        local_spool_path=path,
        sha256=HashRef(hex_digest=hashlib.sha256(payload).hexdigest()),
        size_bytes=len(payload),
        detected_content_type="text/html",
        classification=classification,  # type: ignore[arg-type]
        warning_codes=[],
    )


class _FailingStore:
    def put_file(self, path: Path, key: Any, metadata: Any) -> Any:
        del path, key, metadata
        raise RuntimeError("fixture object store failure")


def test_raw_spool_is_removed_when_immutable_preservation_fails(tmp_path: Path) -> None:
    spool = tmp_path / "spool.part"
    spool.write_bytes(b"id\n1\n")
    request = _request()
    fetched = _fetched(spool, request, classification="expected_data")
    service = RawPreservationService(_FailingStore(), lambda _asset_id: _asset(), tmp_path / "raw")

    with pytest.raises(RuntimeError, match="object store failure"):
        service.preserve(request, fetched, None, _context())

    assert not spool.exists()


class _MaintenanceHttp:
    def __init__(self, fetched: FetchedResponse) -> None:
        self.fetched = fetched

    async def fetch(self, request: FetchRequest, context: RunContext) -> FetchedResponse:
        del request, context
        return self.fetched


class _Planner:
    def __init__(self, request: FetchRequest) -> None:
        self.request = request

    def plan_snapshot(self, asset: SourceAsset, previous: Any) -> SnapshotPlan:
        del previous
        return SnapshotPlan(
            asset_id=asset.asset_id,
            mode="full_snapshot",
            access_class=asset.access_class,
            parts=[
                {
                    "part_id": "data",
                    "role": "data",
                    "request": self.request,
                    "required": True,
                }
            ],
        )


def test_snapshot_runner_cleans_required_failure_spool(tmp_path: Path) -> None:
    spool = tmp_path / "required-failure.part"
    spool.write_text("Maintenance in progress", encoding="utf-8")
    request = _request()
    fetched = _fetched(spool, request, classification="maintenance_html")
    runner = SnapshotRunner(_MaintenanceHttp(fetched), object(), object())

    with pytest.raises(ContractViolation) as caught:
        asyncio.run(
            runner.run(
                _Planner(request),
                object(),
                _asset(),
                None,
                _context(),
            )
        )

    assert caught.value.to_error_detail().code == "FETCH_MAINTENANCE_HTML"
    assert not spool.exists()
