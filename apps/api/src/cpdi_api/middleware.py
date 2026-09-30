"""ASGI request boundaries that run before body parsing or domain services."""

from __future__ import annotations

import asyncio
import json
import re
import time
from collections import defaultdict, deque
from collections.abc import Callable
from uuid import uuid4

from starlette.datastructures import Headers
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from cpdi_api.security import safe_identifier


def _error(trace_id: str, code: str, message: str, retryable: bool = False) -> bytes:
    return json.dumps(
        {
            "contract_version": "1.0",
            "trace_id": trace_id,
            "error": {
                "code": code,
                "safe_message": message,
                "retryable": retryable,
                "field": None,
                "details": {},
            },
        },
        sort_keys=True,
        separators=(",", ":"),
    ).encode()


async def _respond(send: Send, status: int, body: bytes, trace_id: str) -> None:
    await send(
        {
            "type": "http.response.start",
            "status": status,
            "headers": [
                (b"content-type", b"application/json"),
                (b"content-length", str(len(body)).encode()),
                (b"x-trace-id", trace_id.encode()),
                (b"cache-control", b"no-store"),
            ],
        }
    )
    await send({"type": "http.response.body", "body": body})


_VECTOR_TILE_PATH = re.compile(
    r"^/v1/geo/layers/[a-z][a-z0-9-]{2,63}/tiles/[0-9]{8}T[0-9]{6}Z-[a-f0-9]{12}/[0-9]{1,2}/[0-9]{1,7}/[0-9]{1,7}$"
)


class SlidingWindowLimiter:
    """Process-local admission limiter; Nginx supplies the outer distributed boundary."""

    def __init__(self, limit: int = 120, window_seconds: float = 60.0) -> None:
        self.limit = limit
        self.window_seconds = window_seconds
        self._events: dict[str, deque[float]] = defaultdict(deque)
        self._lock = asyncio.Lock()

    async def allow(self, key: str, now: float) -> bool:
        async with self._lock:
            events = self._events[key]
            cutoff = now - self.window_seconds
            while events and events[0] <= cutoff:
                events.popleft()
            if len(events) >= self.limit:
                return False
            events.append(now)
            if not events:
                self._events.pop(key, None)
            return True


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
        self.allowed_origins = allowed_origins
        self.rate_limiter = rate_limiter or SlidingWindowLimiter()
        # A map view legitimately requests dozens of immutable vector tiles at once;
        # they get their own explicit bucket instead of exhausting API admission.
        self.tile_rate_limiter = tile_rate_limiter or SlidingWindowLimiter(limit=2_400)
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
        client_key = "unknown" if client is None else str(client[0])
        limiter = (
            self.tile_rate_limiter
            if method == "GET" and _VECTOR_TILE_PATH.fullmatch(scope.get("path", ""))
            else self.rate_limiter
        )
        if not await limiter.allow(client_key, self.monotonic()):
            await _respond(
                send,
                429,
                _error(trace_id, "RATE_LIMITED", "The request rate limit was exceeded.", True),
                trace_id,
            )
            return
        try:
            await asyncio.wait_for(self._semaphore.acquire(), timeout=0.01)
        except TimeoutError:
            await _respond(
                send,
                503,
                _error(trace_id, "CONCURRENCY_LIMITED", "The API is at capacity.", True),
                trace_id,
            )
            return

        buffered: list[Message] = []
        if unsafe and not streamed:
            consumed = 0
            while True:
                message = await receive()
                buffered.append(message)
                if message["type"] == "http.request":
                    consumed += len(message.get("body", b""))
                    if consumed > self.max_request_bytes:
                        self._semaphore.release()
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

        try:
            await self.app(scope, bounded_receive, decorated_send)
        finally:
            self._semaphore.release()


__all__ = ["RequestBoundaryMiddleware", "SlidingWindowLimiter"]
