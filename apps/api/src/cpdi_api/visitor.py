"""Who a request is for: the per-visitor rate-limit key (CEN-141).

Requests reach the API from three kinds of peer: the web pod's gateways
(browser -> Traefik -> web -> API), Traefik itself (API client -> Traefik -> API),
and anything else that can open a socket to the API.

Only a peer inside ``TRUSTED_PROXY_CIDRS`` (in the pilot, the cluster pod network)
may say whom it forwards for, and only through ``X-Forwarded-For``. Traefik trusts
no forwarded headers, so it discards a client's own ``X-Forwarded-For`` and
records the address it accepted the connection from; each web gateway appends its
own socket peer, as any proxy does. The visitor is therefore the nearest hop
outside the trusted range, walking the chain from the socket inwards.

When every hop is inside the cluster, the farthest hop is where the request
entered it: the K3s ServiceLB pod for LAN clients (ServiceLB masquerades their
address, so the LAN shares one key per node address), or a tunnel connector. Only
when that hop is one of the connectors named by ``TUNNEL_CONNECTOR_HOSTS`` is the
visitor the ``CF-Connecting-IP`` set by Cloudflare's edge; from any other hop that
header is ignored, so a LAN client cannot claim to be a tunnel visitor.
"""

from __future__ import annotations

import asyncio
import ipaddress
import re
import socket
import time
from collections.abc import Awaitable, Callable, Sequence
from ipaddress import IPv4Address, IPv4Network, IPv6Address, IPv6Network
from typing import Any

from starlette.datastructures import Headers

IPAddress = IPv4Address | IPv6Address
Resolver = Callable[[str], Awaitable[list[Any]]]

# Literal IPv4/IPv6 text only: no zone index, brackets, port or whitespace.
_ADDRESS_TEXT = re.compile(r"[0-9A-Fa-f:.]{2,45}")
_MAX_FORWARDED_FOR = 1_024
_MAX_HOPS = 16


def parse_address(value: object) -> IPAddress | None:
    """An IP literal, with IPv4-mapped IPv6 read as IPv4; anything else is None."""

    if not isinstance(value, str) or not _ADDRESS_TEXT.fullmatch(value):
        return None
    try:
        address = ipaddress.ip_address(value)
    except ValueError:
        return None
    if isinstance(address, IPv6Address) and address.ipv4_mapped is not None:
        return address.ipv4_mapped
    return address


def rate_key(address: IPAddress) -> str:
    """One IPv4 address, or one IPv6 /64: a single IPv6 host can use its whole /64."""

    if isinstance(address, IPv6Address):
        return str(IPv6Network((address, 64), strict=False))
    return str(address)


def _single(values: list[str]) -> IPAddress | None:
    return parse_address(values[0]) if len(values) == 1 else None


def _forwarded_hops(values: list[str]) -> list[IPAddress] | None:
    """The X-Forwarded-For chain, left (farthest) to right; None if malformed."""

    text = ",".join(values)
    if not text:
        return []
    if len(text) > _MAX_FORWARDED_FOR:
        return None
    hops = [parse_address(item.strip()) for item in text.split(",")]
    if len(hops) > _MAX_HOPS or any(hop is None for hop in hops):
        return None
    return [hop for hop in hops if hop is not None]


async def _system_resolve(host: str) -> list[Any]:
    return await asyncio.get_running_loop().getaddrinfo(host, None, type=socket.SOCK_STREAM)


class ConnectorAddresses:
    """The tunnel connectors' current pod addresses, from cluster DNS, briefly cached.

    A headless Service resolves to its Ready pods. A failed or slow lookup yields no
    connectors, so ``CF-Connecting-IP`` is ignored until the next lookup succeeds.
    """

    def __init__(
        self,
        hosts: Sequence[str],
        *,
        ttl_seconds: float = 5.0,
        timeout_seconds: float = 1.0,
        resolve: Resolver = _system_resolve,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        self._hosts = tuple(hosts)
        self._ttl = ttl_seconds
        self._timeout = timeout_seconds
        self._resolve = resolve
        self._monotonic = monotonic
        self._addresses: frozenset[IPAddress] = frozenset()
        self._expires = float("-inf")
        self._lock = asyncio.Lock()

    async def current(self) -> frozenset[IPAddress]:
        if self._monotonic() < self._expires:
            return self._addresses
        async with self._lock:
            if self._monotonic() < self._expires:
                return self._addresses
            found: set[IPAddress] = set()
            for host in self._hosts:
                try:
                    infos = await asyncio.wait_for(self._resolve(host), self._timeout)
                except (OSError, TimeoutError, UnicodeError):
                    continue
                for info in infos:
                    address = parse_address(str(info[4][0]))
                    if address is not None:
                        found.add(address)
            self._addresses = frozenset(found)
            self._expires = self._monotonic() + self._ttl
            return self._addresses


class VisitorResolver:
    """Derive the rate-limit key from the socket peer and believed forwarding headers."""

    def __init__(
        self,
        trusted_proxy_cidrs: Sequence[str] = (),
        connectors: ConnectorAddresses | None = None,
    ) -> None:
        self._trusted: tuple[IPv4Network | IPv6Network, ...] = tuple(
            ipaddress.ip_network(value, strict=False) for value in trusted_proxy_cidrs
        )
        self._connectors = connectors

    def _is_trusted(self, address: IPAddress) -> bool:
        return any(address in network for network in self._trusted)

    async def key(self, peer: str | None, headers: Headers) -> str:
        if peer is None:
            return "unknown"
        socket_peer = parse_address(peer)
        if socket_peer is None:
            # A non-IP transport name (an in-process test client): it is its own key.
            return peer
        if not self._is_trusted(socket_peer):
            return rate_key(socket_peer)
        hops = _forwarded_hops(headers.getlist("x-forwarded-for"))
        if hops is None:
            # A trusted proxy sent a chain it should never build: believe the socket only.
            return rate_key(socket_peer)
        entry = socket_peer
        for hop in reversed(hops):
            if not self._is_trusted(hop):
                return rate_key(hop)
            entry = hop
        # Every hop is in-cluster; ``entry`` is the hop the edge accepted the request from.
        if self._connectors is not None:
            visitor = _single(headers.getlist("cf-connecting-ip"))
            if visitor is not None and entry in await self._connectors.current():
                return rate_key(visitor)
        return rate_key(entry)


__all__ = ["ConnectorAddresses", "VisitorResolver", "parse_address", "rate_key"]
