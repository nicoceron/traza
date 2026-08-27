"""Managed bounded HTTP with host policy, SSRF defense, and deterministic retries."""

from __future__ import annotations

import asyncio
import hashlib
import ipaddress
import mimetypes
import os
import socket
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from time import monotonic
from typing import Any, Literal
from urllib.parse import urljoin, urlsplit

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

    async def acquire(self) -> None:
        async with self.lock:
            now = self.clock()
            self.tokens = min(self.capacity, self.tokens + (now - self.updated) * self.rate)
            self.updated = now
            if self.tokens < 1:
                delay = (1 - self.tokens) / self.rate
                await self.sleep(delay)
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
    def _backoff(attempt: int, response: httpx.Response | None = None) -> float:
        if response is not None:
            retry_after = response.headers.get("retry-after")
            if retry_after and retry_after.isdigit():
                return min(float(retry_after), 60.0)
        return min(0.5 * (2 ** (attempt - 1)), 30.0)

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
        normalized = (content_type or "").split(";", 1)[0].strip().lower()
        if expected and not any(normalized == item.lower() for item in expected):
            warnings.append("CONTENT_TYPE_MISMATCH")
        lowered = prefix.lower()
        if normalized == "text/html" and any(
            token in lowered
            for token in (b"maintenance", b"temporarily unavailable", b"mantenimiento")
        ):
            return "maintenance_html", warnings
        if normalized.startswith("text/html") or normalized.startswith("application/pdf"):
            return "document", warnings
        if expected and "CONTENT_TYPE_MISMATCH" in warnings:
            return "unsupported", warnings
        return "expected_data", warnings

    async def fetch(self, request: FetchRequest, context: RunContext) -> FetchedResponse:
        if context.dry_run:
            raise ContractViolation(
                "A dry-run context cannot execute HTTP.", code="DRY_RUN_NETWORK"
            )
        policy = self._policies.get_for_url(request.url)
        if policy.host_policy_id != request.host_policy_id:
            raise ContractViolation(
                "Fetch request host policy does not match URL.", code="HOST_POLICY_MISMATCH"
            )
        limit = min(
            policy.max_response_bytes,
            request.max_response_bytes or policy.max_response_bytes,
        )
        original_url = str(request.url)
        last_error: Exception | None = None
        for attempt in range(1, policy.max_attempts + 1):
            spool_name = hashlib.sha256(
                f"{context.pipeline_run_id}:{request.idempotency_key}:{attempt}".encode()
            ).hexdigest()[:24]
            path = self._spool_dir / f"fetch-{spool_name}.part"
            path.unlink(missing_ok=True)
            try:
                current_url = original_url
                active_policy = policy
                redirects: list[RedirectHop] = []
                started = self._clock()
                while True:
                    await self._validate_dns(urlsplit(current_url).hostname or "")
                    semaphore, limiter = self._controls(active_policy)
                    await limiter.acquire()
                    timeout = httpx.Timeout(
                        connect=active_policy.connect_timeout_seconds,
                        read=active_policy.read_timeout_seconds,
                        write=active_policy.read_timeout_seconds,
                        pool=active_policy.connect_timeout_seconds,
                    )
                    headers = {**request.headers, "User-Agent": active_policy.user_agent}
                    async with (
                        semaphore,
                        self._client.stream(
                            request.method,
                            current_url,
                            params=request.query if not redirects else None,
                            headers=headers,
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
                            redirects.append(
                                RedirectHop(
                                    status_code=response.status_code,
                                    url=current_url,
                                    location=location,
                                )
                            )
                            current_url = target
                            active_policy = next_policy
                            continue
                        if response.status_code in active_policy.retryable_status_codes:
                            if attempt == policy.max_attempts:
                                if response.status_code == 429:
                                    raise RateLimited("Source rate limit persisted after retries.")
                                raise RetryableOperationFailure(
                                    "Source retryable status persisted."
                                )
                            await self._sleep(self._backoff(attempt, response))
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
                            request_url=request.url,
                            final_url=current_url,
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
                path.unlink(missing_ok=True)
                if attempt < policy.max_attempts:
                    await self._sleep(self._backoff(attempt))
                    continue
            except Exception:
                path.unlink(missing_ok=True)
                raise
        raise RetryableOperationFailure(
            "Source fetch failed after bounded retries.",
            code="FETCH_RETRIES_EXHAUSTED",
        ) from last_error

    async def close(self) -> None:
        if self._owns_client:
            await self._client.aclose()


__all__ = ["FetchedResponse", "HostPolicyRegistry", "ManagedHttpClient"]
