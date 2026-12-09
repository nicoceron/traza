"""Per-visitor API rate limits behind Traefik, the web gateways and a tunnel (CEN-141).

Addresses follow the pilot layout: the cluster pod network 10.42.0.0/16 holds
Traefik (10.42.0.82), the web pod (10.42.0.15), the ServiceLB pod that LAN
traffic arrives from (10.42.0.79) and the tunnel connector (10.42.0.30). Visitors
use documentation ranges (RFC 5737 / RFC 3849).
"""

from __future__ import annotations

import asyncio
import json

import pytest
from starlette.datastructures import Headers

from cpdi_api.middleware import RequestBoundaryMiddleware, SlidingWindowLimiter
from cpdi_api.visitor import ConnectorAddresses, VisitorResolver

CLUSTER = ["10.42.0.0/16"]
WEB, TRAEFIK, SERVICELB, CONNECTOR = "10.42.0.15", "10.42.0.82", "10.42.0.79", "10.42.0.30"


def _headers(**values: str | list[str]) -> Headers:
    raw = []
    for name, value in values.items():
        for item in value if isinstance(value, list) else [value]:
            raw.append((name.replace("_", "-").encode(), item.encode()))
    return Headers(raw=raw)


class StaticDns:
    def __init__(self, *addresses: str, fail: bool = False) -> None:
        self.addresses = addresses
        self.fail = fail
        self.calls = 0

    async def __call__(self, host: str) -> list[tuple]:
        self.calls += 1
        if self.fail:
            raise OSError("synthetic resolution failure")
        return [(2, 1, 6, "", (address, 0)) for address in self.addresses]


def _resolver(dns: StaticDns | None = None, now: list[float] | None = None) -> VisitorResolver:
    clock = now if now is not None else [0.0]
    connectors = ConnectorAddresses(
        ["tunnel-connector.cpdi.svc.cluster.local"],
        resolve=dns or StaticDns(CONNECTOR),
        monotonic=lambda: clock[0],
    )
    return VisitorResolver(CLUSTER, connectors)


def _key(resolver: VisitorResolver, peer: str | None, **headers: str | list[str]) -> str:
    return asyncio.run(resolver.key(peer, _headers(**headers)))


def test_without_configured_trust_the_socket_peer_is_the_visitor() -> None:
    resolver = VisitorResolver()
    assert (
        _key(resolver, WEB, x_forwarded_for="198.51.100.7", cf_connecting_ip="203.0.113.9") == WEB
    )
    assert _key(resolver, None) == "unknown"
    assert _key(resolver, "testclient") == "testclient"


def test_forwarding_headers_from_outside_the_cluster_are_ignored() -> None:
    # A LAN or internet client that reaches the API socket directly cannot pick its key.
    resolver = _resolver()
    spoofed = _key(
        resolver,
        "192.168.80.50",
        x_forwarded_for=f"198.51.100.7, {CONNECTOR}",
        cf_connecting_ip="203.0.113.9",
    )
    assert spoofed == "192.168.80.50"


def test_gateway_chain_names_the_first_hop_outside_the_cluster() -> None:
    resolver = _resolver()
    assert _key(resolver, WEB, x_forwarded_for=f"198.51.100.7, {TRAEFIK}") == "198.51.100.7"
    # Hops farther than the first untrusted one are the visitor's own claims.
    claimed = _key(resolver, WEB, x_forwarded_for=f"203.0.113.1, 198.51.100.7, {TRAEFIK}")
    assert claimed == "198.51.100.7"


def test_lan_traffic_keys_on_the_servicelb_hop_and_cannot_claim_a_tunnel_visitor() -> None:
    resolver = _resolver()
    chain = f"{SERVICELB}, {TRAEFIK}"
    assert _key(resolver, WEB, x_forwarded_for=chain) == SERVICELB
    # CF-Connecting-IP sent through the LAN entry is ignored: that hop is no connector.
    assert _key(resolver, WEB, x_forwarded_for=chain, cf_connecting_ip="203.0.113.9") == SERVICELB


def test_tunnel_visitor_is_cf_connecting_ip_behind_a_connector() -> None:
    resolver = _resolver()
    through_web = _key(
        resolver, WEB, x_forwarded_for=f"{CONNECTOR}, {TRAEFIK}", cf_connecting_ip="203.0.113.9"
    )
    direct_api = _key(resolver, TRAEFIK, x_forwarded_for=CONNECTOR, cf_connecting_ip="203.0.113.9")
    assert through_web == direct_api == "203.0.113.9"
    # Without the header, every tunnel visitor would share the connector's key.
    assert _key(resolver, WEB, x_forwarded_for=f"{CONNECTOR}, {TRAEFIK}") == CONNECTOR


@pytest.mark.parametrize(
    "visitor",
    [["203.0.113.9", "203.0.113.10"], ["203.0.113.9, 203.0.113.10"], ["not-an-address"]],
)
def test_ambiguous_cf_connecting_ip_is_ignored(visitor: list[str]) -> None:
    resolver = _resolver()
    chain = f"{CONNECTOR}, {TRAEFIK}"
    assert _key(resolver, WEB, x_forwarded_for=chain, cf_connecting_ip=visitor) == CONNECTOR


@pytest.mark.parametrize(
    "chain",
    [
        f"198.51.100.7, not-an-address, {TRAEFIK}",
        f"198.51.100.7,, {TRAEFIK}",
        f"[2001:db8::1], {TRAEFIK}",
        f"fe80::1%eth0, {TRAEFIK}",
        ", ".join(["198.51.100.7"] * 17),
        "1" * 1_025,
    ],
)
def test_malformed_chain_from_a_trusted_proxy_believes_only_the_socket(chain: str) -> None:
    assert _key(_resolver(), WEB, x_forwarded_for=chain) == WEB


def test_ipv6_visitors_share_their_slash_64_and_mapped_ipv4_is_ipv4() -> None:
    resolver = _resolver()
    chain = f"{CONNECTOR}, {TRAEFIK}"
    first = _key(resolver, WEB, x_forwarded_for=chain, cf_connecting_ip="2001:db8:1:2::5")
    second = _key(resolver, WEB, x_forwarded_for=chain, cf_connecting_ip="2001:db8:1:2:ffff::1")
    other = _key(resolver, WEB, x_forwarded_for=chain, cf_connecting_ip="2001:db8:1:3::5")
    assert first == second == "2001:db8:1:2::/64" != other
    assert _key(resolver, "::ffff:192.168.80.50") == "192.168.80.50"


def test_connector_lookup_is_cached_and_fails_closed() -> None:
    dns, clock = StaticDns(CONNECTOR), [0.0]
    resolver = _resolver(dns, clock)
    chain = f"{CONNECTOR}, {TRAEFIK}"
    for _ in range(3):
        assert _key(resolver, WEB, x_forwarded_for=chain, cf_connecting_ip="203.0.113.9") == (
            "203.0.113.9"
        )
    assert dns.calls == 1
    clock[0] = 6.0
    _key(resolver, WEB, x_forwarded_for=chain, cf_connecting_ip="203.0.113.9")
    assert dns.calls == 2

    # No answer from cluster DNS means no connector is believed.
    failing = _resolver(StaticDns(fail=True))
    assert _key(failing, WEB, x_forwarded_for=chain, cf_connecting_ip="203.0.113.9") == CONNECTOR


def _middleware(limit: int, clock: list[float]) -> RequestBoundaryMiddleware:
    async def app(scope, receive, send):
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b""})

    return RequestBoundaryMiddleware(
        app,
        max_request_bytes=1024,
        max_concurrent_requests=4,
        allowed_origins=frozenset(),
        rate_limiter=SlidingWindowLimiter(limit=limit),
        visitors=_resolver(),
        monotonic=lambda: clock[0],
    )


async def _call(middleware, peer: str, **headers: str) -> dict:
    sent: list[dict] = []

    async def send(message):
        sent.append(message)

    async def receive():
        return {"type": "http.request", "body": b""}

    scope = {
        "type": "http",
        "method": "GET",
        "path": "/v1/buyer-discovery",
        "headers": [(k.replace("_", "-").encode(), v.encode()) for k, v in headers.items()],
        "client": (peer, 40_000),
    }
    await middleware(scope, receive, send)
    start = sent[0]
    body = sent[1]["body"]
    return {
        "status": start["status"],
        "headers": dict(start["headers"]),
        "json": json.loads(body) if body else None,
    }


def test_one_visitor_over_the_limit_does_not_block_another_behind_the_same_gateway() -> None:
    clock = [100.0]
    middleware = _middleware(limit=2, clock=clock)

    async def scenario():
        first = [
            (await _call(middleware, WEB, x_forwarded_for=f"198.51.100.7, {TRAEFIK}"))["status"]
            for _ in range(3)
        ]
        second = await _call(middleware, WEB, x_forwarded_for=f"198.51.100.8, {TRAEFIK}")
        tunnel = await _call(
            middleware,
            WEB,
            x_forwarded_for=f"{CONNECTOR}, {TRAEFIK}",
            cf_connecting_ip="203.0.113.9",
        )
        return first, second["status"], tunnel["status"]

    assert asyncio.run(scenario()) == ([200, 200, 429], 200, 200)


def test_rotating_spoofed_headers_from_outside_the_cluster_does_not_reset_the_limit() -> None:
    clock = [100.0]
    middleware = _middleware(limit=2, clock=clock)

    async def scenario():
        return [
            (
                await _call(
                    middleware,
                    "192.168.80.50",
                    x_forwarded_for=f"198.51.100.{index}",
                    cf_connecting_ip=f"203.0.113.{index}",
                )
            )["status"]
            for index in range(1, 4)
        ]

    assert asyncio.run(scenario()) == [200, 200, 429]


def test_rate_limited_response_says_when_to_retry() -> None:
    clock = [100.0]
    middleware = _middleware(limit=1, clock=clock)

    async def scenario():
        await _call(middleware, "192.168.80.50")
        clock[0] = 117.5
        return await _call(middleware, "192.168.80.50")

    limited = asyncio.run(scenario())
    assert limited["status"] == 429
    assert limited["headers"][b"retry-after"] == b"43"
    error = limited["json"]["error"]
    assert error["code"] == "RATE_LIMITED" and error["retryable"] is True
    assert error["details"] == {"retry_after_seconds": 43}
    assert "43 seconds" in error["safe_message"]


def test_limiter_drops_idle_visitors_and_bounds_tracked_keys() -> None:
    limiter = SlidingWindowLimiter(limit=1, window_seconds=60.0, max_keys=2)

    async def scenario():
        admitted = [await limiter.admit(key, 0.0) for key in ("a", "b")]
        # Past the key bound, new visitors share one overflow bucket.
        overflow = [await limiter.admit(key, 1.0) for key in ("c", "d")]
        assert len(limiter._events) == 3
        # A full window later every idle key is dropped and new keys are admitted.
        later = await limiter.admit("e", 61.5)
        return admitted, overflow, later, sorted(limiter._events)

    admitted, overflow, later, keys = asyncio.run(scenario())
    assert admitted == [0.0, 0.0]
    assert overflow[0] == 0.0 and overflow[1] == pytest.approx(60.0)
    assert later == 0.0 and keys == ["e"]


def test_cloudflare_worker_container_chain_isolates_visitors() -> None:
    resolver = VisitorResolver(
        [
            "127.0.0.1/32",
            "::1/128",
            "10.0.0.0/8",
            "172.16.0.0/12",
            "192.168.0.0/16",
            "100.64.0.0/10",
        ]
    )
    # Worker stamps CF-Connecting-IP as X-Forwarded-For; Node BFF appends its container bridge hop.
    visitor_a = _key(resolver, "127.0.0.1", x_forwarded_for="198.51.100.10, 10.0.0.2")
    visitor_b = _key(resolver, "127.0.0.1", x_forwarded_for="203.0.113.20, 10.0.0.2")
    assert visitor_a == "198.51.100.10"
    assert visitor_b == "203.0.113.20"
    assert visitor_a != visitor_b
