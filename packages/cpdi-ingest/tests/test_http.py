from __future__ import annotations

import asyncio
import hashlib
from datetime import UTC, datetime
from pathlib import Path

import httpx
import pytest

from cpdi_contracts import (
    ContractViolation,
    FetchRequest,
    HostPolicy,
    RateLimited,
    ResourceLimitExceeded,
    RunContext,
)
from cpdi_ingest.http import HostPolicyRegistry, ManagedHttpClient

NOW = datetime(2026, 8, 27, 12, 0, tzinfo=UTC)


class FixedClock:
    def now_utc(self) -> datetime:
        return NOW


class FakeTime:
    def __init__(self) -> None:
        self.value = 0.0
        self.sleeps: list[float] = []

    def monotonic(self) -> float:
        return self.value

    async def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.value += seconds


class BrokenBody(httpx.AsyncByteStream):
    async def __aiter__(self):
        yield b"partial"
        raise httpx.ReadError("connection dropped")


async def public_resolver(_host: str) -> list[str]:
    return ["93.184.216.34"]


def policy(*, attempts: int = 3, max_bytes: int = 1024) -> HostPolicy:
    return HostPolicy(
        host_policy_id="source-policy",
        allowed_schemes={"https"},
        allowed_hosts={"data.example.test"},
        allowed_redirect_hosts={"cdn.example.test"},
        max_concurrency=2,
        requests_per_second=100,
        burst=100,
        connect_timeout_seconds=1,
        read_timeout_seconds=2,
        max_response_bytes=max_bytes,
        retryable_status_codes={429, 500, 502, 503, 504},
        max_attempts=attempts,
        user_agent="cpdi-test/1.0",
    )


def request(**updates: object) -> FetchRequest:
    values: dict[str, object] = {
        "source_system_id": "source-test",
        "asset_id": "asset-test",
        "url": "https://data.example.test/file.csv",
        "host_policy_id": "source-policy",
        "expected_content_types": ["text/csv"],
        "idempotency_key": "fetch-test-0001",
        "headers": {"Authorization": "Bearer never-persist-this"},
    }
    values.update(updates)
    return FetchRequest.model_validate(values)


def context(*, dry_run: bool = False) -> RunContext:
    return RunContext(
        trace_id="trace-test",
        pipeline_run_id="pipeline-test",
        package_id="P07",
        idempotency_key="run-test-0001",
        requested_by="pytest",
        dry_run=dry_run,
    )


def managed(
    tmp_path: Path,
    handler,
    *,
    host_policy: HostPolicy | None = None,
    fake_time: FakeTime | None = None,
    resolver=public_resolver,
) -> ManagedHttpClient:
    timer = fake_time or FakeTime()
    client = httpx.AsyncClient(transport=httpx.MockTransport(handler), follow_redirects=False)
    return ManagedHttpClient(
        HostPolicyRegistry([host_policy or policy()]),
        tmp_path,
        clock=FixedClock(),
        client=client,
        resolver=resolver,
        sleep=timer.sleep,
        monotonic_clock=timer.monotonic,
    )


def test_success_streams_to_bounded_spool_and_omits_secret_headers(tmp_path: Path) -> None:
    seen_headers: list[httpx.Headers] = []

    def handler(incoming: httpx.Request) -> httpx.Response:
        seen_headers.append(incoming.headers)
        return httpx.Response(
            200,
            headers={"Content-Type": "text/csv", "Set-Cookie": "secret-cookie"},
            content=b"id,name\n1,Bogota\n",
        )

    runtime = managed(tmp_path, handler)
    result = asyncio.run(runtime.fetch(request(), context()))

    assert result.local_spool_path.read_bytes() == b"id,name\n1,Bogota\n"
    assert (
        result.sha256.hex_digest == hashlib.sha256(result.local_spool_path.read_bytes()).hexdigest()
    )
    assert result.classification == "expected_data"
    assert result.observation.retrieved_at == NOW
    assert result.observation.selected_headers == {
        "content-length": "17",
        "content-type": "text/csv",
    }
    assert "never-persist-this" not in result.observation.model_dump_json()
    assert seen_headers[0]["authorization"] == "Bearer never-persist-this"
    assert seen_headers[0]["user-agent"] == "cpdi-test/1.0"


def test_redirect_is_checked_before_following_and_query_is_not_duplicated(tmp_path: Path) -> None:
    urls: list[str] = []

    def handler(incoming: httpx.Request) -> httpx.Response:
        urls.append(str(incoming.url))
        if incoming.url.host == "data.example.test":
            return httpx.Response(302, headers={"Location": "https://cdn.example.test/final.csv"})
        return httpx.Response(200, headers={"Content-Type": "text/csv"}, content=b"x\n1\n")

    runtime = managed(tmp_path, handler)
    result = asyncio.run(runtime.fetch(request(query=[("page", "1")]), context()))

    assert urls == [
        "https://data.example.test/file.csv?page=1",
        "https://cdn.example.test/final.csv",
    ]
    assert len(result.observation.redirect_chain) == 1
    assert str(result.observation.final_url) == "https://cdn.example.test/final.csv"


def test_unapproved_redirect_and_private_dns_are_rejected_without_second_request(
    tmp_path: Path,
) -> None:
    calls = 0

    def redirect_handler(_incoming: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(302, headers={"Location": "https://evil.example.test/file"})

    runtime = managed(tmp_path, redirect_handler)
    with pytest.raises(ContractViolation, match="Redirect host"):
        asyncio.run(runtime.fetch(request(), context()))
    assert calls == 1

    async def private_resolver(_host: str) -> list[str]:
        return ["127.0.0.1"]

    private_runtime = managed(tmp_path, redirect_handler, resolver=private_resolver)
    with pytest.raises(ContractViolation, match="non-public"):
        asyncio.run(private_runtime.fetch(request(), context()))
    assert calls == 1


def test_retry_after_and_transport_failures_are_bounded_and_deterministic(tmp_path: Path) -> None:
    timer = FakeTime()
    calls = 0

    def handler(incoming: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        if calls == 1:
            raise httpx.ConnectTimeout("timeout", request=incoming)
        if calls == 2:
            return httpx.Response(200, headers={"Content-Type": "text/csv"}, stream=BrokenBody())
        return httpx.Response(200, headers={"Content-Type": "text/csv"}, content=b"x\n1\n")

    runtime = managed(tmp_path, handler, fake_time=timer)
    result = asyncio.run(runtime.fetch(request(), context()))

    assert result.size_bytes == 4
    assert calls == 3
    assert timer.sleeps == [0.5, 1.0]
    assert list(tmp_path.glob("*.part")) == [result.local_spool_path]


def test_429_honors_retry_after_and_has_terminal_rate_limit(tmp_path: Path) -> None:
    timer = FakeTime()
    calls = 0

    def handler(_incoming: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(429, headers={"Retry-After": "3"}, content=b"wait")

    runtime = managed(tmp_path, handler, host_policy=policy(attempts=2), fake_time=timer)
    with pytest.raises(RateLimited):
        asyncio.run(runtime.fetch(request(), context()))

    assert calls == 2
    assert timer.sleeps == [3.0]
    assert not list(tmp_path.glob("*.part"))


def test_oversize_response_removes_partial_spool(tmp_path: Path) -> None:
    def handler(_incoming: httpx.Request) -> httpx.Response:
        return httpx.Response(200, headers={"Content-Type": "text/csv"}, content=b"12345")

    runtime = managed(tmp_path, handler, host_policy=policy(max_bytes=4))
    with pytest.raises(ResourceLimitExceeded):
        asyncio.run(runtime.fetch(request(), context()))
    assert not list(tmp_path.glob("*.part"))


@pytest.mark.parametrize(
    ("status", "content_type", "body", "classification", "warnings"),
    [
        (200, "application/json", b"{}", "unsupported", ["CONTENT_TYPE_MISMATCH"]),
        (
            200,
            "text/html",
            b"Maintenance in progress",
            "maintenance_html",
            ["CONTENT_TYPE_MISMATCH"],
        ),
        (404, "text/plain", b"missing", "error_body", []),
        (200, "text/csv", b"", "empty", []),
    ],
)
def test_response_classification(
    tmp_path: Path,
    status: int,
    content_type: str,
    body: bytes,
    classification: str,
    warnings: list[str],
) -> None:
    def handler(_incoming: httpx.Request) -> httpx.Response:
        return httpx.Response(status, headers={"Content-Type": content_type}, content=body)

    result = asyncio.run(managed(tmp_path, handler).fetch(request(), context()))
    assert result.classification == classification
    assert result.warning_codes == warnings


def test_dry_run_credentials_and_port_are_rejected_before_transport(tmp_path: Path) -> None:
    calls = 0

    def handler(_incoming: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(200)

    runtime = managed(tmp_path, handler)
    with pytest.raises(ContractViolation, match="dry-run"):
        asyncio.run(runtime.fetch(request(), context(dry_run=True)))
    with pytest.raises(ContractViolation, match="Credentials"):
        asyncio.run(
            runtime.fetch(request(url="https://user:password@data.example.test/file"), context())
        )
    with pytest.raises(ContractViolation, match="port"):
        asyncio.run(runtime.fetch(request(url="https://data.example.test:8443/file"), context()))
    assert calls == 0
