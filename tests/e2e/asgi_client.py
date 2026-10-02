"""HTTPX's documented in-process ASGI transport; no framework or live network.

These tests inject already-initialized services and do not test lifespan events.
https://www.python-httpx.org/advanced/transports/#asgi-transport
"""

import asyncio

import httpx


class ASGIClient:
    __test__ = False

    def __init__(self, app, *, base_url="http://testserver"):
        self.app = app
        self.base_url = base_url

    def get(self, path, **kwargs):
        return self.request("GET", path, **kwargs)

    def post(self, path, **kwargs):
        return self.request("POST", path, **kwargs)

    def request(self, method, path, **kwargs):
        async def request():
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=self.app), base_url=self.base_url
            ) as client:
                return await client.request(method, path, **kwargs)

        return asyncio.run(request())
