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
    HashRef,
    HostPolicy,
    RateLimited,
    ResourceLimitExceeded,
    RetryableOperationFailure,
    RunContext,
    canonical_json_dumps,
    fetch_request_fingerprint,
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


def policy(
    *,
    attempts: int = 3,
    max_bytes: int = 1024,
    host: str = "data.example.test",
    policy_id: str = "source-policy",
    allowed_methods: set[str] | None = None,
    retryable_methods: set[str] | None = None,
    allowed_redirect_hosts: set[str] | None = None,
) -> HostPolicy:
    return HostPolicy(
        host_policy_id=policy_id,
        allowed_schemes={"https"},
        allowed_hosts={host},
        allowed_redirect_hosts=allowed_redirect_hosts or {"cdn.example.test"},
        allowed_methods=allowed_methods or {"GET", "HEAD"},
        retryable_methods=retryable_methods or {"GET", "HEAD"},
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


def post_request(body: dict[str, object] | None = None, **updates: object) -> FetchRequest:
    json_body = body or {"module": "economic", "variables": ["employment"]}
    encoded = canonical_json_dumps(json_body).encode("utf-8")
    values = {
        "method": "POST",
        "headers": {"Content-Type": "application/json"},
        "json_body": json_body,
        "json_body_sha256": HashRef(hex_digest=hashlib.sha256(encoded).hexdigest()),
        "json_body_size_bytes": len(encoded),
        "idempotency_key": "post-fetch-test-0001",
    }
    values.update(updates)
    return request(**values)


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


def test_cancelled_stream_removes_partial_spool_without_retry(tmp_path: Path) -> None:
    async def scenario() -> None:
        streamed = asyncio.Event()
        requests = []

        class SlowBody(httpx.AsyncByteStream):
            async def __aiter__(self):
                yield b"private-partial-body"
                streamed.set()
                await asyncio.Event().wait()

        def handler(incoming):
            requests.append(incoming)
            return httpx.Response(200, stream=SlowBody())

        runtime = managed(tmp_path, handler)
        task = asyncio.create_task(runtime.fetch(request(), context()))
        await asyncio.wait_for(streamed.wait(), timeout=5)
        assert list(tmp_path.rglob("*.part"))
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert not list(tmp_path.rglob("*.part"))
        assert len(requests) == 1

    asyncio.run(scenario())


@pytest.mark.parametrize(
    "error_type,category",
    [
        (httpx.ConnectTimeout, "connect_timeout"),
        (httpx.ReadTimeout, "read_timeout"),
        (httpx.WriteTimeout, "write_timeout"),
        (httpx.PoolTimeout, "pool_timeout"),
        (httpx.ConnectError, "connect_error"),
        (httpx.ReadError, "read_error"),
        (httpx.RemoteProtocolError, "remote_protocol_error"),
        (httpx.TransportError, "transport_error"),
    ],
)
def test_exhausted_transport_retries_retain_only_safe_diagnostics(tmp_path, error_type, category):
    timer = FakeTime()
    calls = []

    def handler(incoming):
        calls.append(incoming)
        timer.value += 1
        raise error_type(
            "secret-token and private-response at https://private.invalid/", request=incoming
        )

    runtime = managed(tmp_path, handler, fake_time=timer, host_policy=policy(attempts=2))
    with pytest.raises(RetryableOperationFailure) as raised:
        asyncio.run(runtime.fetch(request(), context()))
    detail = raised.value.to_error_detail()
    assert detail.code == "FETCH_RETRIES_EXHAUSTED"
    assert detail.details == {"transport_category": category, "attempt": 2, "duration_ms": 2500}
    assert "secret-token" not in detail.model_dump_json()
    assert "private.invalid" not in detail.model_dump_json()
    assert len(calls) == 2
    assert timer.sleeps == [0.5]
    assert not list(tmp_path.rglob("*.part"))


def test_interrupted_body_has_diagnostic_and_no_retained_partial_spool(tmp_path):
    runtime = managed(
        tmp_path, lambda _: httpx.Response(200, stream=BrokenBody()), host_policy=policy(attempts=1)
    )
    with pytest.raises(RetryableOperationFailure) as raised:
        asyncio.run(runtime.fetch(request(), context()))
    assert raised.value.to_error_detail().details["transport_category"] == "read_error"
    assert not list(tmp_path.rglob("*.part"))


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
            return httpx.Response(
                302,
                headers={
                    "Location": (
                        "https://cdn.example.test/final.csv?"
                        "X-Amz-Credential=temporary&X-Amz-Signature=secret"
                    )
                },
            )
        return httpx.Response(200, headers={"Content-Type": "text/csv"}, content=b"x\n1\n")

    runtime = managed(tmp_path, handler)
    result = asyncio.run(runtime.fetch(request(query=[("page", "1")]), context()))

    assert urls == [
        "https://data.example.test/file.csv?page=1",
        ("https://cdn.example.test/final.csv?X-Amz-Credential=temporary&X-Amz-Signature=secret"),
    ]
    assert len(result.observation.redirect_chain) == 1
    assert str(result.observation.final_url) == "https://cdn.example.test/final.csv"
    assert str(result.observation.request_url) == "https://data.example.test/file.csv"
    assert str(result.observation.redirect_chain[0].location) == (
        "https://cdn.example.test/final.csv"
    )
    assert "temporary" not in result.observation.model_dump_json()
    assert "secret" not in result.observation.model_dump_json()


def test_url_embedded_query_is_preserved_when_typed_query_is_empty(tmp_path: Path) -> None:
    urls: list[str] = []

    def handler(incoming: httpx.Request) -> httpx.Response:
        urls.append(str(incoming.url))
        return httpx.Response(
            200,
            headers={"Content-Type": "application/json"},
            content=b"{}",
        )

    runtime = managed(tmp_path, handler)
    result = asyncio.run(
        runtime.fetch(
            request(
                url="https://data.example.test/file.csv?format=json&per_page=20000",
                query=[],
                expected_content_types=["application/json"],
            ),
            context(),
        )
    )

    assert urls == ["https://data.example.test/file.csv?format=json&per_page=20000"]
    assert str(result.observation.request_url) == "https://data.example.test/file.csv"
    assert str(result.observation.final_url) == "https://data.example.test/file.csv"


def test_content_type_parameter_whitespace_is_semantically_ignored(tmp_path: Path) -> None:
    runtime = managed(
        tmp_path,
        lambda _incoming: httpx.Response(
            200,
            headers={"Content-Type": "application/vnd.sdmx.structure+xml; version=2.1"},
            content=b"<Structure/>",
        ),
    )

    result = asyncio.run(
        runtime.fetch(
            request(expected_content_types=["application/xml"]),
            context(),
        )
    )

    assert result.classification == "expected_data"
    assert result.warning_codes == []


def test_post_sends_canonical_json_only_to_explicitly_permitted_host(tmp_path: Path) -> None:
    seen: list[tuple[str, str, str, bytes]] = []

    def handler(incoming: httpx.Request) -> httpx.Response:
        seen.append(
            (
                incoming.method,
                str(incoming.url),
                incoming.headers["content-type"],
                incoming.content,
            )
        )
        return httpx.Response(200, headers={"Content-Type": "application/json"}, content=b"{}")

    body = {"variables": ["employment"], "module": "economic"}
    post = post_request(body)
    post_policy = policy(allowed_methods={"GET", "HEAD", "POST"})
    runtime = managed(tmp_path, handler, host_policy=post_policy)
    asyncio.run(runtime.fetch(post, context()))

    assert seen == [
        (
            "POST",
            "https://data.example.test/file.csv",
            "application/json",
            b'{"module":"economic","variables":["employment"]}',
        )
    ]
    changed = post_request({"module": "economic", "variables": ["units"]})
    assert fetch_request_fingerprint(post) != fetch_request_fingerprint(changed)


def test_post_requires_policy_permission_and_valid_body_metadata_before_transport(
    tmp_path: Path,
) -> None:
    calls = 0

    def handler(_incoming: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(200, headers={"Content-Type": "application/json"}, content=b"{}")

    post = post_request()
    runtime = managed(tmp_path, handler)
    with pytest.raises(ContractViolation, match="not permitted"):
        asyncio.run(runtime.fetch(post, context()))
    assert calls == 0

    permitted = managed(
        tmp_path,
        handler,
        host_policy=policy(allowed_methods={"GET", "HEAD", "POST"}),
    )
    with pytest.raises(ContractViolation, match="integrity metadata"):
        asyncio.run(
            permitted.fetch(
                post.model_copy(update={"json_body_size_bytes": post.json_body_size_bytes + 1}),
                context(),
            )
        )
    assert calls == 0


def test_post_redirect_does_not_replay_to_host_without_post_permission(tmp_path: Path) -> None:
    urls: list[str] = []

    def handler(incoming: httpx.Request) -> httpx.Response:
        urls.append(str(incoming.url))
        return httpx.Response(302, headers={"Location": "https://cdn.example.test/final.json"})

    source_policy = policy(
        allowed_methods={"GET", "HEAD", "POST"},
        allowed_redirect_hosts={"cdn.example.test"},
    )
    redirect_policy = policy(
        host="cdn.example.test",
        policy_id="cdn-policy",
        allowed_methods={"GET", "HEAD"},
        allowed_redirect_hosts=set(),
    )
    runtime = ManagedHttpClient(
        HostPolicyRegistry([source_policy, redirect_policy]),
        tmp_path,
        clock=FixedClock(),
        client=httpx.AsyncClient(transport=httpx.MockTransport(handler), follow_redirects=False),
        resolver=public_resolver,
    )
    with pytest.raises(ContractViolation, match="does not permit POST"):
        asyncio.run(runtime.fetch(post_request(), context()))
    assert urls == ["https://data.example.test/file.csv"]


def test_post_retry_is_disabled_unless_policy_explicitly_allows_replay(tmp_path: Path) -> None:
    calls = 0

    def handler(_incoming: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(500, headers={"Content-Type": "application/json"}, content=b"error")

    runtime = managed(
        tmp_path,
        handler,
        host_policy=policy(allowed_methods={"GET", "HEAD", "POST"}),
    )
    with pytest.raises(RetryableOperationFailure, match="not enabled"):
        asyncio.run(runtime.fetch(post_request(), context()))
    assert calls == 1


def test_post_body_is_redacted_from_validation_errors(tmp_path: Path) -> None:
    body = {"secret_value": "MUST NOT APPEAR IN ERROR"}
    post = post_request(body)
    runtime = managed(
        tmp_path,
        lambda _incoming: httpx.Response(200),
        host_policy=policy(allowed_methods={"GET", "HEAD", "POST"}),
    )
    with pytest.raises(ContractViolation) as caught:
        asyncio.run(
            runtime.fetch(
                post.model_copy(update={"json_body_sha256": HashRef(hex_digest="0" * 64)}),
                context(),
            )
        )
    assert "MUST NOT APPEAR IN ERROR" not in str(caught.value)
    assert "MUST NOT APPEAR IN ERROR" not in caught.value.to_error_detail().model_dump_json()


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
    with pytest.raises(RateLimited) as caught:
        asyncio.run(runtime.fetch(request(), context()))

    assert calls == 2
    assert caught.value.to_error_detail().code == "HTTP_RETRY_DEFERRED"
    assert caught.value.to_error_detail().details["retry_after_seconds"] == 3.0
    assert timer.sleeps == [3.0]
    assert not list(tmp_path.glob("*.part"))


@pytest.mark.parametrize("header", ["120", "Thu, 27 Aug 2026 12:02:00 GMT"])
def test_long_retry_after_defers_without_retrying_early(tmp_path: Path, header: str) -> None:
    timer = FakeTime()
    calls = 0

    def handler(_incoming: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(429, headers={"Retry-After": header})

    runtime = managed(tmp_path, handler, fake_time=timer)
    with pytest.raises(RateLimited) as caught:
        asyncio.run(runtime.fetch(request(), context()))
    detail = caught.value.to_error_detail()
    assert detail.code == "HTTP_RETRY_DEFERRED"
    assert detail.details == {"attempt": 1, "status_code": 429, "retry_after_seconds": 120.0}
    assert calls == 1 and timer.sleeps == []
    assert not list(tmp_path.glob("*.part"))


def test_short_http_date_retry_after_uses_injected_clock(tmp_path: Path) -> None:
    timer = FakeTime()
    calls = 0

    def handler(_incoming: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        if calls == 1:
            return httpx.Response(503, headers={"Retry-After": "Thu, 27 Aug 2026 12:00:04 GMT"})
        return httpx.Response(200, headers={"Content-Type": "text/csv"}, content=b"x\n1\n")

    runtime = managed(tmp_path, handler, fake_time=timer)
    asyncio.run(runtime.fetch(request(), context()))
    assert calls == 2 and timer.sleeps == [4.0]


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
