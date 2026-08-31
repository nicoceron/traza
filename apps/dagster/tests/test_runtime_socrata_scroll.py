"""Production P21 binding proof for Socrata resource-ID deep scrolling."""

from __future__ import annotations

import asyncio
import hashlib
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from cpdi_contracts import (
    DiscoveryRequest,
    FetchRequest,
    HashRef,
    HttpObservation,
    RunContext,
    SourcePureDependencies,
)
from cpdi_ingest import FetchedResponse
from cpdi_orchestration.runtime import (
    _host_policies,
    _ManagedSourceProvider,
    _policy_lookup,
    _PortfolioPolicy,
    _source_bindings,
    _SystemClock,
    _UuidFactory,
)
from cpdi_source_socrata import SOCRATA_SOURCE_DESCRIPTOR


class _RecordedSocrataScrollHttp:
    def __init__(self, workspace: Path) -> None:
        self.workspace = workspace
        self.calls: list[FetchRequest] = []

    async def fetch(self, request: FetchRequest, context: RunContext) -> FetchedResponse:
        del context
        self.calls.append(request)
        values = dict(request.query)
        scroll_id = values["scroll_id"]
        records = {
            "0": ["aaaa-0001", "bbbb-0002"],
            "bbbb-0002": ["cccc-0003", "dddd-0004"],
        }[scroll_id]
        payload = json.dumps(
            {
                "resultSetSize": 4,
                "results": [
                    {
                        "resource": {"id": identifier, "name": f"Fixture {identifier}"},
                        "permalink": f"https://www.datos.gov.co/d/{identifier}",
                    }
                    for identifier in records
                ],
            }
        ).encode("utf-8")
        self.workspace.mkdir(parents=True, exist_ok=True)
        path = self.workspace / f"response-{len(self.calls)}.json"
        path.write_bytes(payload)
        return FetchedResponse(
            request=request,
            observation=HttpObservation(
                request_url=request.url,
                final_url=request.url,
                status_code=200,
                retrieved_at=datetime(2026, 8, 30, tzinfo=UTC),
                duration_ms=1,
                selected_headers={"content-type": "application/json"},
                redirect_chain=[],
                content_signature=None,
            ),
            local_spool_path=path,
            sha256=HashRef(hex_digest=hashlib.sha256(payload).hexdigest()),
            size_bytes=len(payload),
            detected_content_type="application/json",
            classification="expected_data",
            warning_codes=[],
        )


def test_production_socrata_binding_uses_deep_scroll_and_resumes_from_last_id(
    tmp_path: Path,
) -> None:
    policies = _host_policies()
    http = _RecordedSocrataScrollHttp(tmp_path / "http-spool")
    provider = _ManagedSourceProvider(http, _policy_lookup(policies))
    dependencies = SourcePureDependencies(
        clock=_SystemClock(), id_factory=_UuidFactory(), canonicalize_url=lambda value: value
    )
    bindings = _source_bindings(
        dependencies,
        provider,
        _PortfolioPolicy(None),
        frozenset(policy.host_policy_id for policy in policies),
    )
    binding = bindings[str(SOCRATA_SOURCE_DESCRIPTOR.source_system_id)]
    request = DiscoveryRequest(
        source_system_id=SOCRATA_SOURCE_DESCRIPTOR.source_system_id,
        seed="www.datos.gov.co",
        scan_run_id="socrata-scroll-first",
        max_items=2,
    )
    context = RunContext(
        trace_id="socrata-scroll-test",
        pipeline_run_id="socrata-scroll-test",
        package_id="P21",
        idempotency_key="socrata-scroll-test-0001",
        requested_by="pytest",
    )

    async def collect(discovery_request: DiscoveryRequest) -> list[Any]:
        with provider.bind(context):
            return [batch async for batch in binding.discoverer.discover(discovery_request)]

    first_batches = asyncio.run(collect(request))
    first_cursor = first_batches[-1].next_cursor
    assert first_cursor is not None
    assert first_cursor.state == {
        "domain": "www.datos.gov.co",
        "pagination": "resource_id_deep_scroll",
        "scroll_id": "bbbb-0002",
    }

    resumed_batches = asyncio.run(
        collect(
            request.model_copy(
                update={
                    "cursor": first_cursor,
                    "scan_run_id": "socrata-scroll-resumed",
                }
            )
        )
    )

    assert [item.external_id for item in first_batches[0].items] == [
        "www.datos.gov.co:aaaa-0001",
        "www.datos.gov.co:bbbb-0002",
    ]
    assert [item.external_id for item in resumed_batches[0].items] == [
        "www.datos.gov.co:cccc-0003",
        "www.datos.gov.co:dddd-0004",
    ]
    assert [request.query for request in http.calls] == [
        [
            ("domains", "www.datos.gov.co"),
            ("search_context", "www.datos.gov.co"),
            ("only", "datasets"),
            ("scroll_id", "0"),
            ("limit", "2"),
        ],
        [
            ("domains", "www.datos.gov.co"),
            ("search_context", "www.datos.gov.co"),
            ("only", "datasets"),
            ("scroll_id", "bbbb-0002"),
            ("limit", "2"),
        ],
    ]
    assert all("offset" not in dict(request.query) for request in http.calls)
    assert not list((tmp_path / "http-spool").iterdir())
