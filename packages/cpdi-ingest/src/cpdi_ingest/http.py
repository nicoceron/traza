"""Managed bounded HTTP with host policy, SSRF defense, and deterministic retries."""

from __future__ import annotations

import asyncio
import hashlib
import ipaddress
import math
import mimetypes
import os
import socket
from collections.abc import AsyncIterator, Awaitable, Callable, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from pathlib import Path
from time import monotonic
from typing import Any, Literal
from urllib.parse import urljoin, urlsplit, urlunsplit

import httpx

from cpdi_contracts import (
    Clock,
    ContractViolation,
    FetchRequest,
    HashRef,
    HostPolicy,
    HttpObservation,
    RateLimited,
    RedirectHop,
    ResourceLimitExceeded,
    RetryableOperationFailure,
    RunContext,
    canonical_json_dumps,
    fetch_request_fingerprint,
)

type Resolver = Callable[[str], Awaitable[Sequence[str]]]
type Sleep = Callable[[float], Awaitable[None]]
type MonotonicClock = Callable[[], float]

_SELECTED_RESPONSE_HEADERS = {
    "content-type",
    "content-length",
    "etag",
    "last-modified",
    "content-disposition",
    "retry-after",
    # Socrata's data revision; a snapshot is consistent only while it stays the same.
    "x-soda2-truth-last-modified",
}
_JSON_CONTENT_TYPE = "application/json"
_MAX_JSON_BODY_BYTES = 65_536

# HTTPX's documented exception hierarchy; never persist exception text, which
# can contain request URLs, credentials, proxy details, or response fragments.
# https://www.python-httpx.org/exceptions/
_TRANSPORT_CATEGORIES = (
    (httpx.ConnectTimeout, "connect_timeout"),
    (httpx.ReadTimeout, "read_timeout"),
    (httpx.WriteTimeout, "write_timeout"),
    (httpx.PoolTimeout, "pool_timeout"),
    (httpx.TimeoutException, "timeout"),
    (httpx.ConnectError, "connect_error"),
    (httpx.ReadError, "read_error"),
    (httpx.WriteError, "write_error"),
    (httpx.CloseError, "close_error"),
    (httpx.LocalProtocolError, "local_protocol_error"),
    (httpx.RemoteProtocolError, "remote_protocol_error"),
    (httpx.ProxyError, "proxy_error"),
    (httpx.UnsupportedProtocol, "unsupported_protocol"),
    (httpx.TransportError, "transport_error"),
)
TRANSPORT_ERROR_CATEGORIES = frozenset(category for _, category in _TRANSPORT_CATEGORIES)


def _transport_details(error: httpx.TransportError, attempt: int, elapsed: float) -> dict[str, Any]:
    duration_ms = max(0, min(round(elapsed * 1000), 2_147_483_647)) if math.isfinite(elapsed) else 0
    return {
        "transport_category": next(
            category
            for error_type, category in _TRANSPORT_CATEGORIES
            if isinstance(error, error_type)
        ),
        "attempt": attempt,
        "duration_ms": duration_ms,
    }


@dataclass(frozen=True)
class FetchedResponse:
    request: FetchRequest
    observation: HttpObservation
    local_spool_path: Path
    sha256: HashRef
    size_bytes: int
    detected_content_type: str | None
    classification: Literal[
        "expected_data",
        "document",
        "empty",
        "maintenance_html",
        "error_body",
        "unsupported",
    ]
    warning_codes: list[str]


async def _default_resolver(host: str) -> Sequence[str]:
    records = await asyncio.to_thread(socket.getaddrinfo, host, None, type=socket.SOCK_STREAM)
    return sorted({record[4][0] for record in records})


class HostPolicyRegistry:
    def __init__(self, policies: Sequence[HostPolicy]) -> None:
        self._by_id: dict[str, HostPolicy] = {}
        self._by_host: dict[str, HostPolicy] = {}
        for policy in policies:
            if policy.host_policy_id in self._by_id:
                raise ContractViolation("Host-policy ID is duplicated.")
            self._by_id[policy.host_policy_id] = policy
            for host in policy.allowed_hosts:
                normalized = host.rstrip(".").lower()
                if normalized in self._by_host:
                    raise ContractViolation("A host belongs to more than one policy.")
                self._by_host[normalized] = policy

    @staticmethod
    def _parts(url: Any) -> tuple[str, str, int | None]:
        split = urlsplit(str(url))
        if split.username or split.password:
            raise ContractViolation(
                "Credentials in source URLs are forbidden.", code="URL_CREDENTIALS_FORBIDDEN"
            )
        if not split.hostname:
            raise ContractViolation("Source URL host is missing.", code="HOST_NOT_ALLOWED")
        return split.scheme.lower(), split.hostname.rstrip(".").lower(), split.port

    def get_for_url(self, url: Any) -> HostPolicy:
        scheme, host, port = self._parts(url)
        try:
            policy = self._by_host[host]
        except KeyError:
            raise ContractViolation(
                "Source URL host is not approved.", code="HOST_NOT_ALLOWED"
            ) from None
        if scheme not in policy.allowed_schemes:
            raise ContractViolation("Source URL scheme is not approved.", code="SCHEME_NOT_ALLOWED")
        if port is not None and port not in {80, 443}:
            raise ContractViolation("Source URL port is not approved.", code="PORT_NOT_ALLOWED")
        return policy

    def by_id(self, policy_id: str) -> HostPolicy:
        try:
            return self._by_id[policy_id]
        except KeyError:
            raise ContractViolation(
                "Host policy was not found.", code="HOST_POLICY_NOT_FOUND"
            ) from None

    def require_redirect(self, original: Any, target: Any) -> HostPolicy:
        original_policy = self.get_for_url(original)
        scheme, target_host, port = self._parts(target)
        if scheme not in original_policy.allowed_schemes:
            raise ContractViolation(
                "Redirect scheme is not approved.", code="REDIRECT_SCHEME_NOT_ALLOWED"
            )
        if port is not None and port not in {80, 443}:
            raise ContractViolation(
                "Redirect port is not approved.", code="REDIRECT_PORT_NOT_ALLOWED"
            )
        original_host = self._parts(original)[1]
        if (
            target_host != original_host
            and target_host not in original_policy.allowed_redirect_hosts
        ):
            raise ContractViolation(
                "Redirect host is not approved.", code="REDIRECT_HOST_NOT_ALLOWED"
            )
        target_policy = self._by_host.get(target_host, original_policy)
        return target_policy


class _RateLimiter:
    def __init__(self, rate: float, burst: int, clock: MonotonicClock, sleep: Sleep) -> None:
        self.rate = rate
        self.capacity = float(burst)
        self.tokens = float(burst)
        self.updated = clock()
        self.clock = clock
        self.sleep = sleep
        self.lock = asyncio.Lock()
        self.deferred_until = 0.0

    def defer(self, seconds: float) -> None:
        # A Retry-After is a host instruction, including for waiting siblings.
        self.deferred_until = max(self.deferred_until, self.clock() + seconds)

    @asynccontextmanager
    async def slot(self, semaphore: asyncio.Semaphore) -> AsyncIterator[None]:
        # Pace starts, including retries, only after a connection slot opens.
        async with semaphore:
            await self.acquire()
            yield

    async def acquire(self) -> None:
        async with self.lock:
            now = self.clock()
            while now < self.deferred_until:
                await self.sleep(self.deferred_until - now)
                now = self.clock()
            self.tokens = min(self.capacity, self.tokens + (now - self.updated) * self.rate)
            self.updated = now
            if self.tokens < 1:
                delay = (1 - self.tokens) / self.rate
                await self.sleep(delay)
                now = self.clock()
                while now < self.deferred_until:
                    await self.sleep(self.deferred_until - now)
                    now = self.clock()
                self.tokens = min(self.capacity, self.tokens + (now - self.updated) * self.rate)
                self.updated = now
            self.tokens = max(0, self.tokens - 1)


class ManagedHttpClient:
    def __init__(
        self,
        policies: HostPolicyRegistry,
        spool_dir: Path,
        *,
        clock: Clock,
        client: httpx.AsyncClient | None = None,
        resolver: Resolver = _default_resolver,
        sleep: Sleep = asyncio.sleep,
        monotonic_clock: MonotonicClock = monotonic,
        max_redirects: int = 5,
    ) -> None:
        self._policies = policies
        self._spool_dir = Path(spool_dir).resolve(strict=False)
        self._spool_dir.mkdir(parents=True, exist_ok=True)
        self._client = client or httpx.AsyncClient(follow_redirects=False)
        self._owns_client = client is None
        self._wall_clock = clock
        self._resolver = resolver
        self._sleep = sleep
        self._clock = monotonic_clock
        self._max_redirects = max_redirects
        self._semaphores: dict[str, asyncio.Semaphore] = {}
        self._limiters: dict[str, _RateLimiter] = {}

    async def _validate_dns(self, host: str) -> None:
        try:
            addresses = await self._resolver(host)
        except (OSError, socket.gaierror):
            raise RetryableOperationFailure(
                "Source host DNS resolution failed.", code="DNS_FAILED"
            ) from None
        if not addresses:
            raise RetryableOperationFailure(
                "Source host DNS returned no addresses.", code="DNS_EMPTY"
            )
        for value in addresses:
            address = ipaddress.ip_address(value)
            if not address.is_global:
                raise ContractViolation(
                    "Source host resolves to a non-public address.", code="SSRF_ADDRESS_REJECTED"
                )

    def _controls(self, policy: HostPolicy) -> tuple[asyncio.Semaphore, _RateLimiter]:
        if policy.host_policy_id not in self._semaphores:
            self._semaphores[policy.host_policy_id] = asyncio.Semaphore(policy.max_concurrency)
            self._limiters[policy.host_policy_id] = _RateLimiter(
                policy.requests_per_second,
                policy.burst,
                self._clock,
                self._sleep,
            )
        return self._semaphores[policy.host_policy_id], self._limiters[policy.host_policy_id]

    @staticmethod
    def _canonical_json_body(request: FetchRequest) -> bytes | None:
        if request.method != "POST":
            if (
                request.json_body is not None
                or request.json_body_sha256 is not None
                or request.json_body_size_bytes is not None
            ):
                raise ContractViolation(
                    "JSON request bodies are only valid for POST.",
                    code="JSON_BODY_METHOD_MISMATCH",
                )
            return None
        if (
            request.json_body is None
            or request.json_body_sha256 is None
            or request.json_body_size_bytes is None
        ):
            raise ContractViolation(
                "POST requires a typed JSON body, canonical hash, and byte size.",
                code="POST_JSON_BODY_REQUIRED",
            )
        try:
            body = canonical_json_dumps(request.json_body).encode("utf-8")
        except (TypeError, ValueError, OverflowError):
            raise ContractViolation(
                "POST JSON body is not safely serializable.", code="POST_JSON_BODY_INVALID"
            ) from None
        if len(body) > _MAX_JSON_BODY_BYTES:
            raise ContractViolation(
                "POST JSON body exceeds the configured byte bound.",
                code="POST_JSON_BODY_TOO_LARGE",
            )
        digest = hashlib.sha256(body).hexdigest()
        if (
            len(body) != request.json_body_size_bytes
            or digest != request.json_body_sha256.hex_digest
        ):
            raise ContractViolation(
                "POST JSON body integrity metadata does not match the canonical body.",
                code="POST_JSON_BODY_INTEGRITY_FAILED",
            )
        return body

    @staticmethod
    def _headers(request: FetchRequest, policy: HostPolicy) -> dict[str, str]:
        content_types = [
            value for key, value in request.headers.items() if key.casefold() == "content-type"
        ]
        if request.method == "POST" and any(value != _JSON_CONTENT_TYPE for value in content_types):
            raise ContractViolation(
                "POST Content-Type must be exactly application/json.",
                code="POST_CONTENT_TYPE_INVALID",
            )
        headers = {
            key: value for key, value in request.headers.items() if key.casefold() != "content-type"
        }
        if request.method == "POST":
            headers["Content-Type"] = _JSON_CONTENT_TYPE
        headers["User-Agent"] = policy.user_agent
        return headers

    @staticmethod
    def _backoff(
        attempt: int, response: httpx.Response | None = None, *, now: datetime | None = None
    ) -> float:
        # RFC 9110 section 10.2.3 permits delay-seconds or an HTTP-date. Never
        # shorten a source's requested delay; long waits are deferred by fetch.
        if response is not None:
            retry_after = response.headers.get("retry-after")
            if retry_after:
                if retry_after.isascii() and retry_after.isdigit():
                    return float(retry_after)
                try:
                    retry_at = parsedate_to_datetime(retry_after)
                    if retry_at.tzinfo is not None:
                        return max(0.0, (retry_at - (now or datetime.now(UTC))).total_seconds())
                except (ValueError, TypeError, OverflowError):
                    pass
        return min(0.5 * (2 ** (attempt - 1)), 30.0)

    @staticmethod
    def _observed_url(value: Any) -> str:
        """Return a receipt-safe URL without query credentials or fragments."""
        split = urlsplit(str(value))
        return urlunsplit((split.scheme, split.netloc, split.path, "", ""))

    @staticmethod
    def _content_type_matches(actual: str, expected: str) -> bool:
        actual_parts = [part.strip().lower() for part in actual.split(";") if part.strip()]
        expected_parts = [part.strip().lower() for part in expected.split(";") if part.strip()]
        if not actual_parts or not expected_parts:
            return False
        actual_base, *actual_parameters = actual_parts
        expected_base, *expected_parameters = expected_parts
        base_matches = actual_base == expected_base
        if expected_base == "application/json":
            base_matches = actual_base == expected_base or actual_base.endswith("+json")
        elif expected_base in {"application/xml", "text/xml"}:
            base_matches = actual_base in {"application/xml", "text/xml"} or actual_base.endswith(
                "+xml"
            )
        return base_matches and set(expected_parameters).issubset(actual_parameters)

    @staticmethod
    def _classification(
        status: int,
        content_type: str | None,
        size: int,
        prefix: bytes,
        expected: Sequence[str],
    ) -> tuple[str, list[str]]:
        warnings: list[str] = []
        if size == 0:
            return "empty", warnings
        if status >= 400:
            return "error_body", warnings
        normalized = ";".join(
            part.strip().lower() for part in (content_type or "").split(";") if part.strip()
        )
        if expected and not any(
            ManagedHttpClient._content_type_matches(normalized, item) for item in expected
        ):
            warnings.append("CONTENT_TYPE_MISMATCH")
        lowered = prefix.lower()
        media_type = normalized.split(";", 1)[0]
        if media_type == "text/html" and any(
            token in lowered
            for token in (b"maintenance", b"temporarily unavailable", b"mantenimiento")
        ):
            return "maintenance_html", warnings
        if media_type in {"text/html", "application/pdf"}:
            return "document", warnings
        if expected and "CONTENT_TYPE_MISMATCH" in warnings:
            return "unsupported", warnings
        return "expected_data", warnings

    async def fetch(
        self, request: FetchRequest, context: RunContext, *, spool_dir: Path | None = None
    ) -> FetchedResponse:
        # A shared transport can isolate each run in a separate existing directory.
        destination = self._spool_dir if spool_dir is None else spool_dir.resolve(strict=True)
        if not destination.is_relative_to(self._spool_dir):
            raise ValueError("Spool directory must be inside this client's root")
        if context.dry_run:
            raise ContractViolation(
                "A dry-run context cannot execute HTTP.", code="DRY_RUN_NETWORK"
            )
        policy = self._policies.get_for_url(request.url)
        if policy.host_policy_id != request.host_policy_id:
            raise ContractViolation(
                "Fetch request host policy does not match URL.", code="HOST_POLICY_MISMATCH"
            )
        if request.method not in policy.allowed_methods:
            raise ContractViolation(
                "Fetch method is not permitted by the source host policy.",
                code="HTTP_METHOD_NOT_ALLOWED_BY_HOST_POLICY",
            )
        body = self._canonical_json_body(request)
        request_fingerprint = fetch_request_fingerprint(request).hex_digest
        limit = min(
            policy.max_response_bytes,
            request.max_response_bytes or policy.max_response_bytes,
        )
        original_url = str(request.url)
        last_error: Exception | None = None
        last_error_details: dict[str, Any] = {}
        fetch_started = self._clock()
        for attempt in range(1, policy.max_attempts + 1):
            spool_name = hashlib.sha256(
                f"{context.pipeline_run_id}:{request.idempotency_key}:{request_fingerprint}:{attempt}".encode()
            ).hexdigest()[:24]
            path = destination / f"fetch-{spool_name}.part"
            path.unlink(missing_ok=True)
            try:
                current_url = original_url
                active_policy = policy
                redirects: list[RedirectHop] = []
                started = self._clock()
                while True:
                    await self._validate_dns(urlsplit(current_url).hostname or "")
                    semaphore, limiter = self._controls(active_policy)
                    timeout = httpx.Timeout(
                        connect=active_policy.connect_timeout_seconds,
                        read=active_policy.read_timeout_seconds,
                        write=active_policy.read_timeout_seconds,
                        pool=active_policy.connect_timeout_seconds,
                    )
                    headers = self._headers(request, active_policy)
                    async with (
                        limiter.slot(semaphore),
                        self._client.stream(
                            request.method,
                            current_url,
                            params=request.query if not redirects and request.query else None,
                            headers=headers,
                            content=body,
                            timeout=timeout,
                        ) as response,
                    ):
                        if response.is_redirect:
                            location = response.headers.get("location")
                            if not location or len(redirects) >= self._max_redirects:
                                raise ContractViolation(
                                    "Redirect chain is invalid or too long.", code="REDIRECT_LIMIT"
                                )
                            target = urljoin(current_url, location)
                            next_policy = self._policies.require_redirect(original_url, target)
                            if request.method == "POST":
                                try:
                                    next_policy = self._policies.get_for_url(target)
                                except ContractViolation:
                                    raise ContractViolation(
                                        "POST redirect target is not an approved host.",
                                        code="POST_REDIRECT_HOST_NOT_ALLOWED",
                                    ) from None
                                if request.method not in next_policy.allowed_methods:
                                    raise ContractViolation(
                                        "POST redirect target does not permit POST.",
                                        code="POST_REDIRECT_METHOD_NOT_ALLOWED",
                                    )
                            redirects.append(
                                RedirectHop(
                                    status_code=response.status_code,
                                    url=self._observed_url(current_url),
                                    location=self._observed_url(target),
                                )
                            )
                            current_url = target
                            active_policy = next_policy
                            continue
                        if response.status_code in active_policy.retryable_status_codes:
                            delay = self._backoff(attempt, response, now=self._wall_clock.now_utc())
                            if response.status_code == 429 or response.headers.get("retry-after"):
                                limiter.defer(delay)
                            # Do not block a bounded job indefinitely, or retry
                            # earlier than a long Retry-After permits. Callers
                            # can checkpoint this safe structured deferral.
                            retry_details = {
                                "status_code": response.status_code,
                                "attempt": attempt,
                                "retry_after_seconds": delay,
                            }
                            if delay > 60:
                                raise RateLimited(
                                    "Source requested a retry beyond this bounded attempt window.",
                                    code="HTTP_RETRY_DEFERRED",
                                    details=retry_details,
                                )
                            if (
                                attempt == policy.max_attempts
                                or request.method not in policy.retryable_methods
                            ):
                                if request.method not in policy.retryable_methods:
                                    raise RetryableOperationFailure(
                                        "Source retry is not enabled for this HTTP method.",
                                        code="HTTP_METHOD_RETRY_NOT_ALLOWED",
                                    )
                                if response.status_code == 429 or response.headers.get(
                                    "retry-after"
                                ):
                                    raise RateLimited(
                                        "Source rate limit persisted after retries.",
                                        code="HTTP_RETRY_DEFERRED",
                                        details=retry_details,
                                    )
                                raise RetryableOperationFailure(
                                    "Source retryable status persisted.", details=retry_details
                                )
                            await self._sleep(delay)
                            break
                        digest = hashlib.sha256()
                        size = 0
                        prefix = bytearray()
                        with path.open("wb") as output:
                            async for chunk in response.aiter_bytes():
                                size += len(chunk)
                                if size > limit:
                                    raise ResourceLimitExceeded(
                                        "Source response exceeded the configured byte limit.",
                                        code="RESPONSE_TOO_LARGE",
                                    )
                                digest.update(chunk)
                                if len(prefix) < 4096:
                                    prefix.extend(chunk[: 4096 - len(prefix)])
                                output.write(chunk)
                            output.flush()
                            os.fsync(output.fileno())
                        content_type = response.headers.get("content-type")
                        classification, warnings = self._classification(
                            response.status_code,
                            content_type,
                            size,
                            bytes(prefix),
                            request.expected_content_types,
                        )
                        observation = HttpObservation(
                            request_url=self._observed_url(request.url),
                            final_url=self._observed_url(current_url),
                            status_code=response.status_code,
                            retrieved_at=self._wall_clock.now_utc(),
                            duration_ms=max(0, round((self._clock() - started) * 1000)),
                            selected_headers={
                                key.lower(): value
                                for key, value in response.headers.items()
                                if key.lower() in _SELECTED_RESPONSE_HEADERS
                            },
                            redirect_chain=redirects,
                            content_signature=bytes(prefix[:32]).hex() or None,
                        )
                        detected = content_type or mimetypes.guess_type(current_url)[0]
                        return FetchedResponse(
                            request=request,
                            observation=observation,
                            local_spool_path=path,
                            sha256=HashRef(hex_digest=digest.hexdigest()),
                            size_bytes=size,
                            detected_content_type=detected,
                            classification=classification,
                            warning_codes=warnings,
                        )
                continue
            except (httpx.TimeoutException, httpx.TransportError) as exc:
                last_error = exc
                last_error_details = _transport_details(exc, attempt, self._clock() - fetch_started)
                path.unlink(missing_ok=True)
                if attempt < policy.max_attempts and request.method in policy.retryable_methods:
                    await self._sleep(self._backoff(attempt))
                    continue
                if request.method not in policy.retryable_methods:
                    raise RetryableOperationFailure(
                        "Source retry is not enabled for this HTTP method.",
                        code="HTTP_METHOD_RETRY_NOT_ALLOWED",
                        details=last_error_details,
                    ) from None
            except BaseException:
                # Cancellation/KeyboardInterrupt must not leave a partial raw body.
                path.unlink(missing_ok=True)
                raise
        raise RetryableOperationFailure(
            "Source fetch failed after bounded retries.",
            code="FETCH_RETRIES_EXHAUSTED",
            details=last_error_details,
        ) from last_error

    async def close(self) -> None:
        if self._owns_client:
            await self._client.aclose()


__all__ = ["FetchedResponse", "HostPolicyRegistry", "ManagedHttpClient"]
