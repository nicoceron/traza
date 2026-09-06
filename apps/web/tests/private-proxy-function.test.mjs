import assert from "node:assert/strict";
import { Readable } from "node:stream";
import { createRequire } from "node:module";
import { test } from "node:test";
const require = createRequire(import.meta.url);
const handler = require("../../../api/cpdi-private.js");
const publicHandler = require("../../../api/cpdi-public.js");

function req(path, { method = "GET", token = "client.synthetic_bearer_1234567890", body, headers = {} } = {}) {
  return Object.assign(Readable.from(body ? [JSON.stringify(body)] : []), { url: `/api/cpdi-private?path=${encodeURIComponent(path)}`, method, headers: { host: "localhost:1234", ...(token ? { authorization: `Bearer ${token}` } : {}), ...(body ? { "content-type": "application/json", "idempotency-key": "synthetic-key" } : {}), ...headers } });
}
function res() { return { statusCode: 0, headers: {}, setHeader(k, v) { this.headers[k] = v; }, end(body) { this.body = JSON.parse(body); } }; }

test("private proxy never borrows public credentials or exposes private routes publicly", async () => {
  assert.equal(publicHandler.routePolicy("/v1/me"), null);
  assert.equal(publicHandler.routePolicy("/v1/cases"), null);
  assert.equal(handler.policy("/v1/query", "POST"), null);
  const response = res();
  await handler(req("/v1/cases", { token: "" }), response);
  assert.equal(response.statusCode, 401);
});

test("private proxy passes only caller identity, no cookies or server token, and never retries writes", async () => {
  const priorFetch = globalThis.fetch, priorBase = process.env.CPDI_UPSTREAM_API_BASE_URL;
  process.env.CPDI_UPSTREAM_API_BASE_URL = "https://api.example.test";
  let calls = 0;
  globalThis.fetch = async (url, options) => {
    calls++;
    assert.equal(String(url), "https://api.example.test/v1/cases");
    assert.equal(options.headers.Authorization, "Bearer client.synthetic_bearer_1234567890");
    assert.equal(options.headers.Cookie, undefined);
    throw new Error("Synthetic ambiguous network failure");
  };
  try {
    const response = res();
    await handler(req("/v1/cases", { method: "POST", body: { title: "Synthetic" }, headers: { cookie: "untrusted" } }), response);
    assert.equal(calls, 1);
    assert.equal(response.body.error.code, "PRIVATE_WRITE_OUTCOME_UNKNOWN");
  } finally { globalThis.fetch = priorFetch; if (priorBase === undefined) delete process.env.CPDI_UPSTREAM_API_BASE_URL; else process.env.CPDI_UPSTREAM_API_BASE_URL = priorBase; }
});

test("private proxy rejects cross-origin and missing idempotency before any upstream call", async () => {
  for (const [request, status] of [[req("/v1/cases", { headers: { origin: "https://attacker.test" } }), 403], [req("/v1/cases", { method: "POST", headers: { "content-type": "application/json" } }), 400]]) {
    const response = res(); await handler(request, response);
    assert.equal(response.statusCode, status);
  }
});
