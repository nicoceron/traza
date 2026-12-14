import test from "node:test";
import assert from "node:assert/strict";
import { createRequire } from "node:module";

const require = createRequire(import.meta.url);

test("decision proxy permits only the five released aggregate reads", () => {
  const { routePolicy } = require("../../../api/cpdi-public.js");
  assert.deepEqual([...routePolicy("/v1/decisions/crop-supply").query], ["department", "year"]);
  for (const recipe of ["procurement-methods", "procurement-sectors"]) {
    assert.deepEqual([...routePolicy(`/v1/decisions/${recipe}`).query], ["department", "year"]);
    assert.equal(routePolicy(`/v1/decisions/${recipe}`).authenticated, true);
  }
  for (const path of ["/v1/decisions/query", "/v1/decisions/crop-supply/run", "/v1/decisions/http://evil.test", "/v1/decisions/crop-supply%2Fsecret"]) {
    assert.equal(routePolicy(path), null);
  }
});
const handler = require("../../../api/cpdi-public.js");

test("survey and directory proxy permits only bounded read routes", () => {
  assert.deepEqual([...handler.routePolicy("/v1/survey-briefs").query], ["query", "family", "limit"]);
  assert.equal(handler.routePolicy("/v1/survey-briefs").authenticated, true);
  assert.equal(handler.routePolicy("/v1/survey-briefs/execute"), null);
  assert.deepEqual([...handler.routePolicy("/v1/organizations/discover").query], ["query", "limit"]);
  assert.deepEqual([...handler.routePolicy("/v1/surveys").query], ["query", "family", "offset", "limit"]);
  assert.deepEqual([...handler.routePolicy("/v1/surveys/691").query], ["query", "offset", "limit"]);
  assert.deepEqual([...handler.routePolicy("/v1/surveys/691/indicators").query], ["query", "offset", "limit"]);
  for (const path of ["/v1/surveys/sql", "/v1/surveys/691/download", "/v1/surveys/691%2findicators",
    "/v1/organizations/discover/refresh", "/v1/surveys/691/indicators/extra"]) {
    assert.equal(handler.routePolicy(path), null);
  }
});

test("public response reader bounds streamed bytes and rejects body failures", async () => {
  assert.equal((await handler.readBoundedBody(new Response('{"ok":true}'))).toString(), '{"ok":true}');
  let cancelled = false;
  const body = new ReadableStream({
    pull(controller) { controller.enqueue(new Uint8Array(1_000_001)); },
    cancel() { cancelled = true; },
  });
  await assert.rejects(handler.readBoundedBody(new Response(body)), /PUBLIC_RESPONSE_BOUND/);
  assert.equal(cancelled, true);
  await assert.rejects(handler.readBoundedBody(new Response("{}", {
    headers: { "Content-Length": "5000001" },
  })), /PUBLIC_RESPONSE_BOUND/);
  const broken = new ReadableStream({ start(controller) { controller.error(new Error("test body failure")); } });
  await assert.rejects(handler.readBoundedBody(new Response(broken)), /test body failure/);
});

function responseRecorder() {
  return {
    statusCode: 200,
    headers: new Map(),
    body: Buffer.alloc(0),
    setHeader(name, value) { this.headers.set(name.toLowerCase(), String(value)); },
    end(value = "") { this.body = Buffer.isBuffer(value) ? value : Buffer.from(value); },
    json() { return JSON.parse(this.body.toString("utf8")); },
  };
}

test("server proxy rejects every route outside the public GET allowlist", async () => {
  const response = responseRecorder();
  await handler({ method: "GET", url: "/api/cpdi-public?path=%2Fv1%2Fquery" }, response);
  assert.equal(response.statusCode, 404);
  assert.equal(response.json().error.code, "PUBLIC_ROUTE_NOT_FOUND");

  const mutation = responseRecorder();
  await handler({ method: "POST", url: "/api/cpdi-public?path=%2Fv1%2Fcatalog%2Fassets" }, mutation);
  assert.equal(mutation.statusCode, 405);
});

test("entity route policy is exact and read-only", () => {
  assert.equal(handler.routePolicy("/v1/entities").purposeCode, "public_company_demo");
  assert.equal(
    handler.routePolicy("/v1/entities/entity-001").purposeCode,
    "public_company_demo",
  );
  assert.deepEqual(
    [...handler.routePolicy("/v1/entities/entity-001/relationships").query].sort(),
    ["as_of", "cursor", "direction", "limit", "relationship_types"],
  );
  assert.equal(handler.routePolicy("/v1/entities/entity-001/relationships/extra"), null);
  assert.equal(handler.routePolicy("/v1/entities/entity-001%2Frelationships"), null);
});

test("geography route policy is exact, bounded, and read-only", () => {
  assert.deepEqual(
    [...handler.routePolicy("/v1/geographies").query].sort(),
    ["cursor", "levels", "limit", "parent_geography_id", "query", "reference_date", "schemes"],
  );
  assert.equal(
    handler.routePolicy("/v1/geographies/geo-divipola-05/profile").purposeCode,
    "public_territory_pilot",
  );
  assert.deepEqual(
    [...handler.routePolicy("/v1/geographies/geo-divipola-05/profile").query],
    ["as_of"],
  );
  assert.equal(handler.routePolicy("/v1/geographies/geo-divipola-05/profile/extra"), null);
  assert.equal(handler.routePolicy("/v1/geographies/geo-divipola-05%2Fprofile"), null);
});

test("server proxy injects its token for an allowlisted geography profile", async () => {
  const priorBase = process.env.CPDI_UPSTREAM_API_BASE_URL;
  const priorToken = process.env.CPDI_PUBLIC_READ_BEARER;
  const priorFetch = globalThis.fetch;
  process.env.CPDI_UPSTREAM_API_BASE_URL = "https://api.cpdi.test";
  process.env.CPDI_PUBLIC_READ_BEARER = "client_test.test-secret-not-real";
  let observed;
  globalThis.fetch = async (url, init) => {
    observed = { url: String(url), init };
    return new Response('{"geography":{"code":"05"},"metrics":[],"source_revision_ids":["revision-1"],"caveats":[]}', {
      status: 200,
      headers: { "Content-Type": "application/json" },
    });
  };
  try {
    const response = responseRecorder();
    await handler({ method: "GET", url: "/api/cpdi-public?path=%2Fv1%2Fgeographies%2Fgeo-divipola-05%2Fprofile" }, response);
    assert.equal(response.statusCode, 200);
    assert.equal(observed.url, "https://api.cpdi.test/v1/geographies/geo-divipola-05/profile");
    assert.equal(observed.init.headers.get("Authorization"), "Bearer client_test.test-secret-not-real");
    assert.equal(observed.init.headers.get("X-Purpose-Code"), "public_territory_pilot");
  } finally {
    globalThis.fetch = priorFetch;
    if (priorBase === undefined) delete process.env.CPDI_UPSTREAM_API_BASE_URL;
    else process.env.CPDI_UPSTREAM_API_BASE_URL = priorBase;
    if (priorToken === undefined) delete process.env.CPDI_PUBLIC_READ_BEARER;
    else process.env.CPDI_PUBLIC_READ_BEARER = priorToken;
  }
});

test("server proxy injects its token only for allowlisted catalog requests", async () => {
  const priorBase = process.env.CPDI_UPSTREAM_API_BASE_URL;
  const priorToken = process.env.CPDI_PUBLIC_READ_BEARER;
  const priorFetch = globalThis.fetch;
  process.env.CPDI_UPSTREAM_API_BASE_URL = "https://api.cpdi.test";
  process.env.CPDI_PUBLIC_READ_BEARER = "client_test.test-secret-not-real";
  let observed;
  globalThis.fetch = async (url, init) => {
    observed = { url: String(url), init };
    return new Response('{"items":[],"next_cursor":null,"total_estimate":0}', {
      status: 200,
      headers: { "Content-Type": "application/json", "X-Trace-ID": "trace-test" },
    });
  };
  try {
    const response = responseRecorder();
    await handler({ method: "GET", url: "/api/cpdi-public?path=%2Fv1%2Fcatalog%2Fassets&query=DANE&limit=3" }, response);
    assert.equal(response.statusCode, 200);
    assert.equal(observed.url, "https://api.cpdi.test/v1/catalog/assets?query=DANE&limit=3");
    assert.equal(observed.init.headers.get("Authorization"), "Bearer client_test.test-secret-not-real");
    assert.equal(observed.init.headers.get("X-Purpose-Code"), "public_catalog_pilot");
    assert.deepEqual(response.json(), { items: [], next_cursor: null, total_estimate: 0 });
  } finally {
    globalThis.fetch = priorFetch;
    if (priorBase === undefined) delete process.env.CPDI_UPSTREAM_API_BASE_URL;
    else process.env.CPDI_UPSTREAM_API_BASE_URL = priorBase;
    if (priorToken === undefined) delete process.env.CPDI_PUBLIC_READ_BEARER;
    else process.env.CPDI_PUBLIC_READ_BEARER = priorToken;
  }
});

test("server proxy exposes only read-only entity routes with a public demo purpose", async () => {
  const priorBase = process.env.CPDI_UPSTREAM_API_BASE_URL;
  const priorToken = process.env.CPDI_PUBLIC_READ_BEARER;
  const priorFetch = globalThis.fetch;
  process.env.CPDI_UPSTREAM_API_BASE_URL = "https://api.cpdi.test";
  process.env.CPDI_PUBLIC_READ_BEARER = "client_test.test-secret-not-real";
  let observed;
  globalThis.fetch = async (url, init) => {
    observed = { url: String(url), init };
    return new Response('{"items":[],"next_cursor":null}', {
      status: 200,
      headers: { "Content-Type": "application/json" },
    });
  };
  try {
    const response = responseRecorder();
    await handler({ method: "GET", url: "/api/cpdi-public?path=%2Fv1%2Fentities&query=BUK&limit=20" }, response);
    assert.equal(response.statusCode, 200);
    assert.equal(observed.url, "https://api.cpdi.test/v1/entities?query=BUK&limit=20");
    assert.equal(observed.init.headers.get("Authorization"), "Bearer client_test.test-secret-not-real");
    assert.equal(observed.init.headers.get("X-Purpose-Code"), "public_company_demo");
  } finally {
    globalThis.fetch = priorFetch;
    if (priorBase === undefined) delete process.env.CPDI_UPSTREAM_API_BASE_URL;
    else process.env.CPDI_UPSTREAM_API_BASE_URL = priorBase;
    if (priorToken === undefined) delete process.env.CPDI_PUBLIC_READ_BEARER;
    else process.env.CPDI_PUBLIC_READ_BEARER = priorToken;
  }
});

test("server proxy retries one transient read failure without widening access", async () => {
  const priorBase = process.env.CPDI_UPSTREAM_API_BASE_URL;
  const priorToken = process.env.CPDI_PUBLIC_READ_BEARER;
  const priorFetch = globalThis.fetch;
  process.env.CPDI_UPSTREAM_API_BASE_URL = "https://api.cpdi.test";
  process.env.CPDI_PUBLIC_READ_BEARER = "client_test.test-secret-not-real";
  const calls = [];
  globalThis.fetch = async (url, init) => {
    calls.push({ url: String(url), init });
    if (calls.length === 1) throw new TypeError("transient network failure");
    return new Response('{"items":[],"next_cursor":null}', {
      status: 200,
      headers: { "Content-Type": "application/json" },
    });
  };
  try {
    const response = responseRecorder();
    await handler({ method: "GET", url: "/api/cpdi-public?path=%2Fv1%2Fentities&query=BUK&limit=20" }, response);
    assert.equal(response.statusCode, 200);
    assert.equal(calls.length, 2);
    assert.equal(calls[0].url, calls[1].url);
    assert.equal(calls[0].init.method, "GET");
    assert.equal(calls[1].init.headers.get("X-Purpose-Code"), "public_company_demo");
  } finally {
    globalThis.fetch = priorFetch;
    if (priorBase === undefined) delete process.env.CPDI_UPSTREAM_API_BASE_URL;
    else process.env.CPDI_UPSTREAM_API_BASE_URL = priorBase;
    if (priorToken === undefined) delete process.env.CPDI_PUBLIC_READ_BEARER;
    else process.env.CPDI_PUBLIC_READ_BEARER = priorToken;
  }
});

test("server proxy never forwards unknown query parameters", async () => {
  const response = responseRecorder();
  await handler({ method: "GET", url: "/api/cpdi-public?path=%2Fv1%2Fcatalog%2Fassets&query=DANE&target=https%3A%2F%2Fevil.test" }, response);
  assert.equal(response.statusCode, 400);
  assert.equal(response.json().error.code, "QUERY_PARAMETER_NOT_ALLOWED");
});

test("server proxy permits only the explicit in-cluster HTTP API", () => {
  const priorBase = process.env.CPDI_UPSTREAM_API_BASE_URL;
  const priorFlag = process.env.CPDI_ALLOW_CLUSTER_HTTP_UPSTREAM;
  try {
    process.env.CPDI_ALLOW_CLUSTER_HTTP_UPSTREAM = "true";
    process.env.CPDI_UPSTREAM_API_BASE_URL = "http://api.cpdi.svc.cluster.local:8000";
    assert.equal(handler.upstreamBase()?.origin, "http://api.cpdi.svc.cluster.local:8000");

    process.env.CPDI_UPSTREAM_API_BASE_URL = "http://api.cpdi.svc.cluster.local:8080";
    assert.equal(handler.upstreamBase(), null);
    process.env.CPDI_UPSTREAM_API_BASE_URL = "http://other.cpdi.svc.cluster.local:8000";
    assert.equal(handler.upstreamBase(), null);
    process.env.CPDI_UPSTREAM_API_BASE_URL = "http://127.0.0.1:8000";
    assert.equal(handler.upstreamBase(), null);
  } finally {
    if (priorBase === undefined) delete process.env.CPDI_UPSTREAM_API_BASE_URL;
    else process.env.CPDI_UPSTREAM_API_BASE_URL = priorBase;
    if (priorFlag === undefined) delete process.env.CPDI_ALLOW_CLUSTER_HTTP_UPSTREAM;
    else process.env.CPDI_ALLOW_CLUSTER_HTTP_UPSTREAM = priorFlag;
  }
});

test("company procurement join proxy permits one candidate and one closed year parameter", () => {
  const path = `/v1/organizations/candidates/company-candidate-${"c".repeat(64)}/procurement`;
  assert.deepEqual([...handler.routePolicy(path).query], ["year"]);
  assert.equal(handler.routePolicy(path).authenticated, true);
  for (const unsafe of [`${path}/refresh`, "/v1/organizations/candidates/company-candidate-short/procurement", path.replace("procurement", "procurement%2F")]) {
    assert.equal(handler.routePolicy(unsafe), null);
  }
});

test("evidence-bearing decision recipe responses are excluded from generic CDN caching", () => {
  assert.equal(handler.isCacheablePublicPath("/v1/decisions/public-contracts"), false);
  assert.equal(handler.isCacheablePublicPath("/v1/decisions/crop-supply"), false);
  assert.equal(handler.isCacheablePublicPath("/v1/buyer-discovery"), false);
  assert.equal(handler.isCacheablePublicPath("/v1/organizations/screening"), false);
  assert.equal(handler.isCacheablePublicPath("/v1/decisions"), true);
  assert.equal(handler.isCacheablePublicPath("/v1/geographies"), true);
});
