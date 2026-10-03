import test from "node:test";
import assert from "node:assert/strict";
import { createRequire } from "node:module";
import { Readable } from "node:stream";

// CEN-141: every gateway tells the API whom it forwards for and passes a rate-limit
// delay back to the browser. Addresses follow the pilot: Traefik 10.42.0.82, the
// LAN ServiceLB hop 10.42.0.79, documentation ranges for visitors.
const require = createRequire(import.meta.url);
const publicHandler = require("../../../api/cpdi-public.js");
const geoHandler = require("../../../api/cpdi-geo.js");
const privateHandler = require("../../../api/cpdi-private.js");
const portalHandler = require("../../../api/cpdi-counterparty.js");
const { forwardingHeaders, retryAfter } = publicHandler;
const REVISION = "20260930T190113Z-9f3eb0734252";

function incoming(url, { method = "GET", peer = "10.42.0.82", headers = {} } = {}) {
  return Object.assign(Readable.from([]), { url, method, socket: { remoteAddress: peer }, headers: { host: "cpdi.local", ...headers } });
}
function recorder() {
  return {
    statusCode: 0, headers: {}, body: Buffer.alloc(0),
    setHeader(name, value) { this.headers[name.toLowerCase()] = String(value); },
    end(value = "") { this.body = Buffer.isBuffer(value) ? value : Buffer.from(value); },
    json() { return JSON.parse(this.body.toString("utf8")); },
  };
}
const limited = () => new Response('{"error":{"code":"RATE_LIMITED","safe_message":"Too many requests. Try again in 43 seconds.","details":{"retry_after_seconds":43}}}', {
  status: 429, headers: { "Content-Type": "application/json", "Retry-After": "43" },
});
async function withUpstream(fetchImpl, run) {
  const prior = { fetch: globalThis.fetch, base: process.env.CPDI_UPSTREAM_API_BASE_URL, token: process.env.CPDI_PUBLIC_READ_BEARER };
  process.env.CPDI_UPSTREAM_API_BASE_URL = "https://api.cpdi.test/";
  process.env.CPDI_PUBLIC_READ_BEARER = "client_test.test-secret-not-real";
  globalThis.fetch = fetchImpl;
  try { await run(); } finally {
    globalThis.fetch = prior.fetch;
    for (const [key, name] of [["base", "CPDI_UPSTREAM_API_BASE_URL"], ["token", "CPDI_PUBLIC_READ_BEARER"]]) {
      if (prior[key] === undefined) delete process.env[name]; else process.env[name] = prior[key];
    }
  }
}

test("a gateway appends its socket peer to the chain it received, as a proxy does", () => {
  assert.deepEqual(forwardingHeaders(incoming("/", { headers: { "x-forwarded-for": "10.42.0.79" } })), { "X-Forwarded-For": "10.42.0.79, 10.42.0.82" });
  assert.deepEqual(forwardingHeaders(incoming("/")), { "X-Forwarded-For": "10.42.0.82" });
  // CF-Connecting-IP is passed on for the API to judge; malformed values are dropped.
  assert.deepEqual(forwardingHeaders(incoming("/", { headers: { "x-forwarded-for": "10.42.0.30", "cf-connecting-ip": "203.0.113.9" } })), { "X-Forwarded-For": "10.42.0.30, 10.42.0.82", "CF-Connecting-IP": "203.0.113.9" });
  assert.equal(forwardingHeaders(incoming("/", { headers: { "cf-connecting-ip": "203.0.113.9, 198.51.100.7" } }))["CF-Connecting-IP"], undefined);
  // An oversized chain is replaced by the one hop the gateway knows itself.
  assert.deepEqual(forwardingHeaders(incoming("/", { headers: { "x-forwarded-for": "1".repeat(1_100) } })), { "X-Forwarded-For": "10.42.0.82" });
  // No socket (an in-process caller): nothing is claimed.
  assert.deepEqual(forwardingHeaders({ url: "/", headers: { "x-forwarded-for": "198.51.100.7" } }), {});
  assert.deepEqual(forwardingHeaders(incoming("/", { peer: "not-an-address" })), {});
});

test("only a plain delay-seconds Retry-After is passed back", () => {
  assert.equal(retryAfter(new Headers({ "Retry-After": "43" })), "43");
  for (const value of ["Wed, 21 Oct 2026 07:28:00 GMT", "-1", "1.5", "9999999"]) assert.equal(retryAfter(new Headers({ "Retry-After": value })), null);
  assert.equal(retryAfter(new Headers()), null);
});

test("public reads forward the visitor chain and keep a rate-limit delay", async () => {
  let observed;
  await withUpstream(async (url, init) => { observed = init.headers; return limited(); }, async () => {
    const response = recorder();
    await publicHandler(incoming("/api/cpdi-public?path=%2Fv1%2Fbuyer-discovery&stage=open", { headers: { "x-forwarded-for": "10.42.0.79" } }), response);
    assert.equal(observed.get("X-Forwarded-For"), "10.42.0.79, 10.42.0.82");
    assert.equal(response.statusCode, 429);
    assert.equal(response.headers["retry-after"], "43");
    assert.equal(response.json().error.code, "RATE_LIMITED");
  });
});

test("geo reads and tiles forward the visitor chain and keep a rate-limit delay", async () => {
  const seen = [];
  const fetcher = async (url, init) => { seen.push(init.headers); return limited(); };
  await withUpstream(globalThis.fetch, async () => {
    const layers = recorder();
    await geoHandler(incoming("/api/cpdi-geo?view=layers", { headers: { "x-forwarded-for": "10.42.0.79" } }), layers, fetcher);
    assert.equal(layers.statusCode, 429);
    assert.equal(layers.headers["retry-after"], "43");
    assert.equal(layers.json().error.code, "RATE_LIMITED");
    const tile = recorder();
    await geoHandler(incoming(`/api/cpdi-geo?view=tile&layer=bogota-census-2018&revision=${REVISION}&z=14&x=4820&y=7981`), tile, fetcher);
    assert.equal(tile.statusCode, 429);
    assert.equal(tile.headers["retry-after"], "43");
    assert.equal(tile.json().error.code, "RATE_LIMITED");
  });
  assert.deepEqual(seen.map(headers => headers["X-Forwarded-For"]), ["10.42.0.79, 10.42.0.82", "10.42.0.82"]);
});

test("private and portal gateways forward the visitor chain and keep a rate-limit delay", async () => {
  const seen = [];
  await withUpstream(async (url, init) => { seen.push(init.headers); return limited(); }, async () => {
    const workspace = recorder();
    await privateHandler(incoming("/api/cpdi-private?path=%2Fv1%2Fme", { headers: { authorization: "Bearer client.secret_value_123456" } }), workspace);
    assert.equal(workspace.statusCode, 429);
    assert.equal(workspace.headers["retry-after"], "43");
    const portal = recorder();
    await portalHandler(incoming("/api/cpdi-counterparty?path=%2Fv1%2Fsubmissions%2Fcurrent", { headers: { cookie: "__Host-cpdi-submit=" + "s".repeat(43) } }), portal);
    assert.equal(portal.statusCode, 429);
    assert.equal(portal.headers["retry-after"], "43");
  });
  assert.deepEqual(seen.map(headers => headers["X-Forwarded-For"]), ["10.42.0.82", "10.42.0.82"]);
});
