import assert from "node:assert/strict";
import { Readable } from "node:stream";
import { createRequire } from "node:module";
import { test } from "node:test";
const require = createRequire(import.meta.url);
const portal = require("../../../api/cpdi-counterparty.js");
const privateHandler = require("../../../api/cpdi-private.js");
const publicHandler = require("../../../api/cpdi-public.js");

const COOKIE = "__Host-cpdi-submit=" + "s".repeat(43);
function req(path, { method = "GET", body, headers = {} } = {}) {
  const bytes = body === undefined ? [] : [typeof body === "string" || Buffer.isBuffer(body) ? body : JSON.stringify(body)];
  return Object.assign(Readable.from(bytes), { url: `/api/cpdi-counterparty?path=${encodeURIComponent(path)}`, method, headers: { host: "portal.example.test", ...headers } });
}
function res() { return { statusCode: 0, headers: {}, setHeader(k, v) { this.headers[k] = v; }, end(body) { this.body = JSON.parse(body); } }; }
async function withUpstream(fetchImpl, run) {
  const priorFetch = globalThis.fetch, priorBase = process.env.CPDI_UPSTREAM_API_BASE_URL;
  process.env.CPDI_UPSTREAM_API_BASE_URL = "https://api.example.test";
  globalThis.fetch = fetchImpl;
  try { await run(); } finally { globalThis.fetch = priorFetch; if (priorBase === undefined) delete process.env.CPDI_UPSTREAM_API_BASE_URL; else process.env.CPDI_UPSTREAM_API_BASE_URL = priorBase; }
}

test("the portal gateway exposes only the seven capability routes", () => {
  for (const [path, method] of [["/v1/submissions/exchange", "POST"], ["/v1/submissions/current", "GET"], ["/v1/submissions/current/draft", "POST"], ["/v1/submissions/current/documents", "POST"], ["/v1/submissions/current/documents/document_0001/remove", "POST"], ["/v1/submissions/current/submit", "POST"], ["/v1/submissions/current/close", "POST"]]) assert.notEqual(portal.route(path, method), null, path);
  for (const [path, method] of [["/v1/cases", "GET"], ["/v1/documents", "POST"], ["/v1/kyb/requests", "GET"], ["/v1/submissions/current", "POST"], ["/v1/submissions/current/documents/../../cases/remove", "POST"], ["/v1/shared/session", "GET"], ["/v1/me", "GET"]]) assert.equal(portal.route(path, method), null, path);
  // Neither the private nor the public gateway reaches the capability portal.
  assert.equal(privateHandler.policy("/v1/submissions/current", "GET"), null);
  assert.equal(privateHandler.policy("/v1/submissions/exchange", "POST"), null);
  assert.equal(publicHandler.routePolicy("/v1/submissions/current"), null);
  assert.equal(publicHandler.routePolicy("/v1/documents"), null);
});

test("only the capability cookie is forwarded; bearers and sessions never are", async () => {
  let calls = 0;
  await withUpstream(async (url, options) => {
    calls++;
    assert.equal(String(url), "https://api.example.test/v1/submissions/current");
    assert.equal(options.headers.Cookie, COOKIE);
    assert.equal(options.headers.Authorization, undefined);
    return Response.json({ status: "open" });
  }, async () => {
    const response = res();
    await portal(req("/v1/submissions/current", { headers: { cookie: `__Host-cpdi-session=workspace_session_123; ${COOKIE}; other=x` } }), response);
    assert.equal(response.statusCode, 200); assert.equal(calls, 1);
    const bearer = res();
    await portal(req("/v1/submissions/current", { headers: { cookie: COOKIE, authorization: "Bearer client.secret_value_123456" } }), bearer);
    assert.equal(bearer.statusCode, 400); assert.equal(calls, 1);
    const none = res();
    await portal(req("/v1/submissions/current", { headers: { cookie: "__Host-cpdi-session=workspace_session_123" } }), none);
    assert.equal(none.statusCode, 401); assert.equal(calls, 1);
    const query = res();
    const extra = req("/v1/submissions/current", { headers: { cookie: COOKIE } }); extra.url += "&tenant_id=other";
    await portal(extra, query);
    assert.equal(query.statusCode, 403); assert.equal(calls, 1);
  });
});

test("writes require an origin, idempotency and the declared content type", async () => {
  let calls = 0;
  await withUpstream(async (_url, options) => {
    calls++;
    assert.equal(options.headers.Origin, "https://portal.example.test");
    return new Response(JSON.stringify({ ok: true }), { headers: { "content-type": "application/json", "set-cookie": "__Host-cpdi-submit=new_session_value; Secure; HttpOnly; Path=/" } });
  }, async () => {
    const base = { method: "POST", body: { expected_version: 0, content: {} }, headers: { cookie: COOKIE, "content-type": "application/json" } };
    const noOrigin = res(); await portal(req("/v1/submissions/current/draft", base), noOrigin);
    assert.equal(noOrigin.statusCode, 403);
    const foreign = res(); await portal(req("/v1/submissions/current/draft", { ...base, headers: { ...base.headers, origin: "https://attacker.test" } }), foreign);
    assert.equal(foreign.statusCode, 403);
    const noKey = res(); await portal(req("/v1/submissions/current/draft", { ...base, headers: { ...base.headers, origin: "https://portal.example.test" } }), noKey);
    assert.equal(noKey.statusCode, 400);
    const ok = res(); await portal(req("/v1/submissions/current/draft", { ...base, headers: { ...base.headers, origin: "https://portal.example.test", "idempotency-key": "portal-draft-0001" } }), ok);
    assert.equal(ok.statusCode, 200); assert.equal(calls, 1);
    const exchange = res(); await portal(req("/v1/submissions/exchange", { method: "POST", body: { token: "t".repeat(43) }, headers: { "content-type": "application/json", origin: "https://portal.example.test" } }), exchange);
    assert.deepEqual(exchange.headers["Set-Cookie"], ["__Host-cpdi-submit=new_session_value; Secure; HttpOnly; Path=/"]);
    const jsonUpload = res(); await portal(req("/v1/submissions/current/documents", { method: "POST", body: {}, headers: { cookie: COOKIE, origin: "https://portal.example.test", "content-type": "application/json", "idempotency-key": "portal-upload-01" } }), jsonUpload);
    assert.equal(jsonUpload.statusCode, 415); assert.equal(calls, 2);
  });
});

test("an upstream failure after a write is reported as an unknown outcome", async () => {
  await withUpstream(async () => { throw new Error("isolated network failure"); }, async () => {
    const response = res();
    await portal(req("/v1/submissions/current/submit", { method: "POST", body: {}, headers: { cookie: COOKIE, origin: "https://portal.example.test", "content-type": "application/json", "idempotency-key": "portal-submit-01" } }), response);
    assert.equal(response.body.error.code, "PORTAL_WRITE_OUTCOME_UNKNOWN");
  });
});

test("private document upload forwards the multipart body only on the exact route", async () => {
  const boundary = "cpdi-test-boundary";
  const multipart = Buffer.from(`--${boundary}\r\nContent-Disposition: form-data; name="case_id"\r\n\r\ncase_1\r\n--${boundary}--\r\n`);
  let calls = 0;
  await withUpstream(async (_url, options) => {
    calls++;
    assert.equal(options.headers["Content-Type"], `multipart/form-data; boundary=${boundary}`);
    assert.deepEqual(Buffer.from(options.body), multipart);
    return Response.json({ document: {} }, { status: 201 });
  }, async () => {
    const make = (path, headers = {}) => Object.assign(Readable.from([multipart]), { url: `/api/cpdi-private?path=${encodeURIComponent(path)}`, method: "POST", headers: { host: "localhost:1234", authorization: "Bearer client.synthetic_bearer_1234567890", "content-type": `multipart/form-data; boundary=${boundary}`, "idempotency-key": "upload-0001", ...headers } });
    const ok = res(); await privateHandler(make("/v1/documents"), ok);
    assert.equal(ok.statusCode, 201); assert.equal(calls, 1);
    const elsewhere = res(); await privateHandler(make("/v1/feedback"), elsewhere);
    assert.equal(elsewhere.statusCode, 415); assert.equal(calls, 1);
    const keyless = res(); await privateHandler(make("/v1/documents", { "idempotency-key": "" }), keyless);
    assert.equal(keyless.statusCode, 400); assert.equal(calls, 1);
  });
});

test("private document download re-proves the file type and forces a sandboxed attachment", async () => {
  const pdf = Buffer.from("%PDF-1.7 isolated");
  await withUpstream(async () => new Response(pdf, { headers: { "content-type": "application/pdf", etag: '"hash"' } }), async () => {
    const response = { ...res(), end(bytes) { this.body = bytes; } };
    const request = Object.assign(Readable.from([]), { url: `/api/cpdi-private?path=${encodeURIComponent("/v1/documents/document_1/content")}`, method: "GET", headers: { host: "localhost:1234", authorization: "Bearer client.synthetic_bearer_1234567890" } });
    await privateHandler(request, response);
    assert.equal(response.statusCode, 200); assert.deepEqual(response.body, pdf);
    assert.match(response.headers["Content-Disposition"], /^attachment; filename="documento-document_1\.pdf"$/);
    assert.match(response.headers["Content-Security-Policy"], /^sandbox/);
  });
  await withUpstream(async () => new Response("<html>not a pdf</html>", { headers: { "content-type": "application/pdf" } }), async () => {
    const response = res();
    const request = Object.assign(Readable.from([]), { url: `/api/cpdi-private?path=${encodeURIComponent("/v1/documents/document_1/content")}`, method: "GET", headers: { host: "localhost:1234", authorization: "Bearer client.synthetic_bearer_1234567890" } });
    await privateHandler(request, response);
    assert.equal(response.statusCode, 502); assert.equal(response.body.error.code, "PRIVATE_DOCUMENT_INVALID");
  });
});
