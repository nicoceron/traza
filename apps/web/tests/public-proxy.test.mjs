import test from "node:test";
import assert from "node:assert/strict";
import { createPilotFetch } from "../dist/web/src/public-proxy.js";

function recorder() {
  const calls = [];
  const transport = async (input, init) => {
    calls.push({ url: input instanceof Request ? input.url : String(input), init });
    return new Response("{}", { headers: { "Content-Type": "application/json" } });
  };
  return { calls, transport };
}

test("routes public catalog GETs through the same-origin proxy", async () => {
  const { calls, transport } = recorder();
  const pilotFetch = createPilotFetch(
    "https://api.cpdi.test",
    "https://cpdi-analyst.vercel.app",
    transport,
  );
  await pilotFetch("https://api.cpdi.test/v1/catalog/assets?query=DANE&limit=3", {
    method: "GET",
    headers: { Authorization: "Bearer must-not-cross" },
  });
  assert.equal(calls.length, 1);
  const proxied = new URL(calls[0].url);
  assert.equal(proxied.origin, "https://cpdi-analyst.vercel.app");
  assert.equal(proxied.pathname, "/api/cpdi-public");
  assert.equal(proxied.searchParams.get("path"), "/v1/catalog/assets");
  assert.equal(proxied.searchParams.get("query"), "DANE");
  assert.equal(proxied.searchParams.get("limit"), "3");
  assert.equal(new Headers(calls[0].init.headers).has("Authorization"), false);
});

test("routes read-only entity GETs without forwarding browser credentials", async () => {
  const { calls, transport } = recorder();
  const pilotFetch = createPilotFetch(
    "https://api.cpdi.test",
    "https://cpdi-analyst.vercel.app",
    transport,
  );
  await pilotFetch("https://api.cpdi.test/v1/entities?query=BUK&limit=20", {
    headers: { Authorization: "Bearer must-not-cross" },
  });
  await pilotFetch("https://api.cpdi.test/v1/entities/entity-001/relationships?direction=both", {
    headers: { Authorization: "Bearer must-not-cross" },
  });
  assert.equal(calls.length, 2);
  for (const call of calls) {
    const proxied = new URL(call.url);
    assert.equal(proxied.origin, "https://cpdi-analyst.vercel.app");
    assert.equal(proxied.pathname, "/api/cpdi-public");
    assert.equal(new Headers(call.init.headers).has("Authorization"), false);
  }
  assert.equal(new URL(calls[0].url).searchParams.get("path"), "/v1/entities");
  assert.equal(
    new URL(calls[1].url).searchParams.get("path"),
    "/v1/entities/entity-001/relationships",
  );
});

test("routes only read-only geography list and profile GETs through the proxy", async () => {
  const { calls, transport } = recorder();
  const pilotFetch = createPilotFetch(
    "https://api.cpdi.test",
    "https://cpdi-analyst.vercel.app",
    transport,
  );
  await pilotFetch("https://api.cpdi.test/v1/geographies?schemes=DIVIPOLA&levels=department", {
    headers: { Authorization: "Bearer must-not-cross" },
  });
  await pilotFetch("https://api.cpdi.test/v1/geographies/geo-divipola-05/profile", {
    headers: { Authorization: "Bearer must-not-cross" },
  });
  assert.equal(calls.length, 2);
  assert.equal(new URL(calls[0].url).searchParams.get("path"), "/v1/geographies");
  assert.equal(
    new URL(calls[1].url).searchParams.get("path"),
    "/v1/geographies/geo-divipola-05/profile",
  );
  assert.equal(new Headers(calls[0].init.headers).has("Authorization"), false);
  assert.equal(new Headers(calls[1].init.headers).has("Authorization"), false);
});

test("keeps protected and mutating requests on the configured API", async () => {
  const { calls, transport } = recorder();
  const pilotFetch = createPilotFetch(
    "https://api.cpdi.test",
    "https://cpdi-analyst.vercel.app",
    transport,
  );
  await pilotFetch("https://api.cpdi.test/v1/cases?query=ACME", {
    headers: { Authorization: "Bearer operator" },
  });
  await pilotFetch("https://api.cpdi.test/v1/catalog/assets", { method: "POST" });
  assert.equal(calls[0].url, "https://api.cpdi.test/v1/cases?query=ACME");
  assert.equal(new Headers(calls[0].init.headers).get("Authorization"), "Bearer operator");
  assert.equal(calls[1].url, "https://api.cpdi.test/v1/catalog/assets");
  assert.equal(calls[1].init.method, "POST");
});

test("routes health checks without forwarding browser credentials", async () => {
  const { calls, transport } = recorder();
  const pilotFetch = createPilotFetch(
    "https://api.cpdi.test",
    "https://cpdi-analyst.vercel.app",
    transport,
  );
  await pilotFetch("https://api.cpdi.test/health/ready", {
    headers: { Authorization: "Bearer must-not-cross" },
  });
  const proxied = new URL(calls[0].url);
  assert.equal(proxied.searchParams.get("path"), "/health/ready");
  assert.equal(new Headers(calls[0].init.headers).has("Authorization"), false);
});
