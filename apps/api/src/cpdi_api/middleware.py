"""ASGI request boundaries that run before body parsing or domain services."""

from __future__ import annotations

import asyncio
import json
import math
import re
import time
from collections import deque
from collections.abc import Callable
from uuid import uuid4

from starlette.datastructures import Headers
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from cpdi_api.security import safe_identifier
from cpdi_api.visitor import VisitorResolver
from cpdi_app_state import preview_reads


def _error(
    trace_id: str,
    code: str,
    message: str,
    retryable: bool = False,
    details: dict[str, int] | None = None,
) -> bytes:
    return json.dumps(
        {
            "contract_version": "1.0",
            "trace_id": trace_id,
            "error": {
                "code": code,
                "safe_message": message,
                "retryable": retryable,
                "field": None,
                "details": details or {},
            },
        },
        sort_keys=True,
        separators=(",", ":"),
    ).encode()


async def _respond(
    send: Send,
    status: int,
    body: bytes,
    trace_id: str,
    extra_headers: tuple[tuple[bytes, bytes], ...] = (),
) -> None:
    await send(
        {
            "type": "http.response.start",
            "status": status,
            "headers": [
                (b"content-type", b"application/json"),
                (b"content-length", str(len(body)).encode()),
                (b"x-trace-id", trace_id.encode()),
                (b"cache-control", b"no-store"),
                *extra_headers,
            ],
        }
    )
    await send({"type": "http.response.body", "body": body})


_VECTOR_TILE_PATH = re.compile(
    r"^/v1/geo/layers/[a-z][a-z0-9-]{2,63}/tiles/[0-9]{8}T[0-9]{6}Z-[a-f0-9]{12}/[0-9]{1,2}/[0-9]{1,7}/[0-9]{1,7}$"
)


# Not an IP literal or transport name, so no visitor can own this key.
_OVERFLOW_KEY = "\x00overflow"


class SlidingWindowLimiter:
    """Process-local per-visitor admission; Traefik applies the outer edge limit.

    Keys are visitor addresses (``cpdi_api.visitor``), so they come and go: idle keys
    are dropped once per window, and past ``max_keys`` new visitors share one
    overflow bucket instead of growing memory without bound.
    """

    def __init__(
        self, limit: int = 120, window_seconds: float = 60.0, max_keys: int = 50_000
    ) -> None:
        self.limit = limit
        self.window_seconds = window_seconds
        self.max_keys = max_keys
        self._events: dict[str, deque[float]] = {}
        self._next_sweep: float | None = None
        self._lock = asyncio.Lock()

    async def admit(self, key: str, now: float) -> float:
        """Count one request: 0.0 if admitted, else the seconds until a slot frees."""

        async with self._lock:
            cutoff = now - self.window_seconds
            if self._next_sweep is None or now >= self._next_sweep:
                self._next_sweep = now + self.window_seconds
                idle = [
                    k for k, events in self._events.items() if not events or events[-1] <= cutoff
                ]
                for stale in idle:
                    del self._events[stale]
            if key not in self._events and len(self._events) >= self.max_keys:
                key = _OVERFLOW_KEY
            events = self._events.setdefault(key, deque())
            while events and events[0] <= cutoff:
                events.popleft()
            if len(events) >= self.limit:
                return events[0] + self.window_seconds - now
            events.append(now)
            return 0.0

    async def allow(self, key: str, now: float) -> bool:
        return await self.admit(key, now) == 0.0


class RequestBoundaryMiddleware:
    """Enforce request identity, media type, size, concurrency, and rate bounds."""

    def __init__(
        self,
        app: ASGIApp,
        *,
        max_request_bytes: int,
        max_concurrent_requests: int,
        allowed_origins: frozenset[str],
        rate_limiter: SlidingWindowLimiter | None = None,
        tile_rate_limiter: SlidingWindowLimiter | None = None,
        visitors: VisitorResolver | None = None,
        monotonic: Callable[[], float] = time.monotonic,
        multipart_paths: frozenset[str] = frozenset(),
        max_multipart_bytes: int = 0,
    ) -> None:
        self.app = app
        self.max_request_bytes = max_request_bytes
        # Exact upload routes stream their own bounded body into scratch storage.
        self.multipart_paths = multipart_paths
        self.max_multipart_bytes = max_multipart_bytes
        self._semaphore = asyncio.Semaphore(max_concurrent_requests)
        # Leave part of the configured concurrency for other routes when an
        # upstream takes a long time to answer a burst of public searches.
        self._buyer_slots = asyncio.Semaphore(max(1, max_concurrent_requests * 3 // 4))
        self._buyer_waiting = 0
        self._buyer_queue_limit = min(64, max_concurrent_requests * 3)
        self.allowed_origins = allowed_origins
        self.rate_limiter = rate_limiter or SlidingWindowLimiter()
        # Session and offer refreshes share an office IP with normal navigation.
        # Reserve capacity for these reads independently of searches and writes.
        self.bootstrap_reads = SlidingWindowLimiter()
        # Independent public index lookups never consume live source capacity.
        self.preview_reads = SlidingWindowLimiter(limit=1200)
        # A map view legitimately requests dozens of immutable vector tiles at once;
        # they get their own explicit bucket instead of exhausting API admission.
        self.tile_rate_limiter = tile_rate_limiter or SlidingWindowLimiter(limit=2_400)
        # Without configured trust, every socket peer is its own visitor.
        self.visitors = visitors or VisitorResolver()
        self.monotonic = monotonic

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        headers = Headers(scope=scope)
        trace_id = safe_identifier(headers.get("x-trace-id"), f"trace-{uuid4()}")
        request_id = safe_identifier(headers.get("x-request-id"), f"request-{uuid4()}")
        scope.setdefault("state", {})["trace_id"] = trace_id
        scope["state"]["request_id"] = request_id
        method = scope.get("method", "GET").upper()
        unsafe = method in {"POST", "PUT", "PATCH", "DELETE"}
        content_type = (headers.get("content-type") or "").split(";", 1)[0].strip().lower()
        streamed = (
            method == "POST"
            and scope.get("path") in self.multipart_paths
            and content_type == "multipart/form-data"
        )
        limit = self.max_multipart_bytes if streamed else self.max_request_bytes
        if unsafe:
            if content_type != "application/json" and not streamed:
                await _respond(
                    send,
                    415,
                    _error(
                        trace_id, "JSON_CONTENT_TYPE_REQUIRED", "JSON content type is required."
                    ),
                    trace_id,
                )
                return
            origin = headers.get("origin")
            if origin and origin not in self.allowed_origins:
                await _respond(
                    send,
                    403,
                    _error(trace_id, "ORIGIN_NOT_ALLOWED", "The request origin is not allowed."),
                    trace_id,
                )
                return
            cookie = (headers.get("cookie") or "").casefold()
            if getattr(scope.get("app").state, "oidc_configuration", None) is not None:
                cookie = ";".join(
                    part
                    for part in cookie.split(";")
                    if part.strip().partition("=")[0]
                    not in {"__host-cpdi-session", "__host-cpdi-oauth"}
                )
            if any(name in cookie for name in ("authorization=", "access_token=", "session=")):
                await _respond(
                    send,
                    403,
                    _error(
                        trace_id,
                        "COOKIE_AUTH_FORBIDDEN",
                        "Credential cookies are not accepted for API mutations.",
                    ),
                    trace_id,
                )
                return
        content_length = headers.get("content-length")
        if content_length:
            try:
                if int(content_length) > limit:
                    raise ValueError
            except ValueError:
                await _respond(
                    send,
                    413,
                    _error(trace_id, "REQUEST_TOO_LARGE", "The request exceeds the size limit."),
                    trace_id,
                )
                return

        client = scope.get("client")
        client_key = await self.visitors.key(None if client is None else str(client[0]), headers)
        limiter = (
            self.tile_rate_limiter
            if method == "GET" and _VECTOR_TILE_PATH.fullmatch(scope.get("path", ""))
            else self.rate_limiter
        )
        if method == "GET" and scope.get("path") in {
            "/health/ready",
            "/v1/auth/plan",
            "/v1/auth/config",
            "/v1/auth/session",
            "/v1/billing/status",
        }:
            limiter = self.bootstrap_reads
            # A tab requests three different reads on entry, then polls the
            # public plan. A plan refresh must not cost a coworker a session.
            # Only these fixed paths can create keys in this bounded limiter.
            client_key = f"{client_key}|{scope['path']}"
        if method == "GET" and scope.get("path") == "/v1/buyer-preview":
            limiter = self.preview_reads
        wait = await limiter.admit(client_key, self.monotonic())
        if wait > 0:
            seconds = max(1, math.ceil(wait))
            await _respond(
                send,
                429,
                _error(
                    trace_id,
                    "RATE_LIMITED",
                    f"Too many requests. Try again in {seconds} seconds.",
                    True,
                    {"retry_after_seconds": seconds},
                ),
                trace_id,
                ((b"retry-after", str(seconds).encode()),),
            )
            return
        buyer = method == "GET" and scope.get("path") == "/v1/buyer-discovery"
        reserved = False
        try:
            if buyer:
                if self._buyer_waiting >= self._buyer_queue_limit:
                    raise TimeoutError
                self._buyer_waiting += 1
                try:
                    # The gateway allows 50 seconds including the 45-second source deadline.
                    async with asyncio.timeout(4):
                        await self._buyer_slots.acquire()
                        reserved = True
                        await self._semaphore.acquire()
                finally:
                    self._buyer_waiting -= 1
            else:
                async with asyncio.timeout(0.5 if method == "GET" else 0.01):
                    await self._semaphore.acquire()
        except asyncio.CancelledError:
            if reserved:
                self._buyer_slots.release()
            raise
        except TimeoutError:
            if reserved:
                self._buyer_slots.release()
            await _respond(
                send,
                503,
                _error(trace_id, "CONCURRENCY_LIMITED", "The API is at capacity.", True),
                trace_id,
            )
            return

        try:
            buffered: list[Message] = []
            if unsafe and not streamed:
                consumed = 0
                while True:
                    message = await receive()
                    buffered.append(message)
                    if message["type"] == "http.request":
                        consumed += len(message.get("body", b""))
                        if consumed > self.max_request_bytes:
                            await _respond(
                                send,
                                413,
                                _error(
                                    trace_id,
                                    "REQUEST_TOO_LARGE",
                                    "The request exceeds the size limit.",
                                ),
                                trace_id,
                            )
                            return
                        if not message.get("more_body", False):
                            break
                    else:
                        break
            buffered_index = 0

            async def bounded_receive() -> Message:
                nonlocal buffered_index
                if buffered_index < len(buffered):
                    message = buffered[buffered_index]
                    buffered_index += 1
                    return message
                return await receive()

            async def decorated_send(message: Message) -> None:
                if message["type"] == "http.response.start":
                    response_headers = list(message.get("headers", []))
                    response_headers.extend(
                        [
                            (b"x-request-id", request_id.encode()),
                            (b"x-trace-id", trace_id.encode()),
                            (b"x-content-type-options", b"nosniff"),
                            (b"referrer-policy", b"no-referrer"),
                            (b"permissions-policy", b"geolocation=(), microphone=(), camera=()"),
                        ]
                    )
                    message["headers"] = response_headers
                await send(message)

            if limiter is self.preview_reads:
                with preview_reads():
                    await self.app(scope, bounded_receive, decorated_send)
            else:
                await self.app(scope, bounded_receive, decorated_send)
        finally:
            self._semaphore.release()
            if reserved:
                self._buyer_slots.release()


__all__ = ["RequestBoundaryMiddleware", "SlidingWindowLimiter"]
