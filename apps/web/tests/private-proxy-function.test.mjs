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

test("workflow commands and reports remain private with exact method and query policies", () => {
  for (const path of ["/v1/workflows", "/v1/workspace/members", "/v1/workflows/test-case/history", "/v1/reports/test-report/artifacts/pdf"]) {
    assert.equal(publicHandler.routePolicy(path), null);
    assert.notEqual(handler.policy(path, "GET"), null);
    assert.equal(handler.policy(path, "DELETE"), null);
  }
  assert.deepEqual(handler.policy("/v1/workflows/test-case/screening", "POST"), []);
  assert.equal(handler.policy("/v1/workflows/test-case/screening", "GET"), null);
  assert.equal(handler.policy("/v1/reports/test-report/artifacts/javascript", "GET"), null);
  assert.deepEqual(handler.policy("/v1/workflows/test-case", "GET"), ["revision"]);
});

test("private report download preserves bytes and forces sandboxed attachment", async () => {
  const priorFetch = globalThis.fetch, priorBase = process.env.CPDI_UPSTREAM_API_BASE_URL;
  process.env.CPDI_UPSTREAM_API_BASE_URL = "https://api.example.test";
  const pdf = Buffer.from("%PDF-1.7\nIsolated unit bytes");
  globalThis.fetch = async () => new Response(pdf, { headers: { "Content-Type": "application/pdf", ETag: '"test-hash"' } });
  try {
    const response = { ...res(), end(bytes) { this.body = bytes; } };
    await handler(req("/v1/reports/test-report/artifacts/pdf"), response);
    assert.equal(response.statusCode, 200); assert.deepEqual(response.body, pdf);
    assert.match(response.headers["Cache-Control"], /no-store/);
    assert.match(response.headers["Content-Disposition"], /^attachment/);
    assert.match(response.headers["Content-Security-Policy"], /^sandbox/);
    assert.equal(response.headers.ETag, '"test-hash"');
    globalThis.fetch = async () => new Response("not a PDF", { headers: { "Content-Type": "application/pdf" } });
    const invalid = res(); await handler(req("/v1/reports/test-report/artifacts/pdf"), invalid);
    assert.equal(invalid.statusCode, 502); assert.equal(invalid.body.error.code, "PRIVATE_ARTIFACT_INVALID");
  } finally { globalThis.fetch = priorFetch; if (priorBase === undefined) delete process.env.CPDI_UPSTREAM_API_BASE_URL; else process.env.CPDI_UPSTREAM_API_BASE_URL = priorBase; }
});
