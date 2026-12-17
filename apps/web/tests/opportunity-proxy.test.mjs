// Isolated transport fixtures only. No upstream/source acquisition or product data.
import assert from "node:assert/strict";
import { createRequire } from "node:module";
import { Readable } from "node:stream";
import { test } from "node:test";
const require = createRequire(import.meta.url);
const publicHandler = require("../../../api/cpdi-public.js");
const privateHandler = require("../../../api/cpdi-private.js");
const operation = "11111111-1111-4111-8111-111111111111";
const hash = "a".repeat(64);
function response() { return { statusCode: 0, headers: {}, setHeader(key, value) { this.headers[key.toLowerCase()] = value; }, end(body) { this.body = JSON.parse(String(body)); } }; }
function request(channel, path, { method = "GET", extra = "", token = "fixture.client_token_not_a_credential", body } = {}) {
  return Object.assign(Readable.from(body ? [JSON.stringify(body)] : []), { method, url: `/api/cpdi-${channel}?path=${encodeURIComponent(path)}${extra}`, headers: { host: "localhost:18080", authorization: `Bearer ${token}`, cookie: "fixture=must-not-forward", ...(body ? { "content-type": "application/json", "idempotency-key": operation } : {}) } });
}
async function isolated(work) {
  const originalFetch = globalThis.fetch;
  const originalBase = process.env.CPDI_UPSTREAM_API_BASE_URL;
  const originalToken = process.env.CPDI_PUBLIC_READ_BEARER;
  process.env.CPDI_UPSTREAM_API_BASE_URL = "https://api.cpdi.test";
  process.env.CPDI_PUBLIC_READ_BEARER = "fixture.server_only_public_token";
  try { await work(); } finally {
    globalThis.fetch = originalFetch;
    if (originalBase === undefined) delete process.env.CPDI_UPSTREAM_API_BASE_URL; else process.env.CPDI_UPSTREAM_API_BASE_URL = originalBase;
    if (originalToken === undefined) delete process.env.CPDI_PUBLIC_READ_BEARER; else process.env.CPDI_PUBLIC_READ_BEARER = originalToken;
  }
}
test("buyer public policy is exact; all opportunity/private routes stay nonpublic", () => {
  assert.deepEqual([...publicHandler.routePolicy("/v1/buyer-discovery").query], ["stage", "term", "year", "department", "limit", "buyer_channel", "order", "window_start", "page", "revision"]);
  assert.deepEqual([...publicHandler.routePolicy("/v1/buyer-preview").query], ["stage", "term", "year"]);
  for (const path of ["/v1/cases", "/v1/cases/from-opportunity", "/v1/cases/fixture/opportunity", `/v1/case-operations/${operation}`, "/v1/buyer-discovery/refresh"]) assert.equal(publicHandler.routePolicy(path), null);
  assert.deepEqual(privateHandler.policy("/v1/cases/from-opportunity", "POST"), []);
  assert.deepEqual(privateHandler.policy("/v1/cases/fixture/opportunity", "GET"), []);
  assert.deepEqual(privateHandler.policy(`/v1/case-operations/${operation}`, "GET"), ["request_sha256"]);
  for (const method of ["POST", "PUT", "DELETE"]) assert.equal(privateHandler.policy(`/v1/case-operations/${operation}`, method), null);
  for (const method of ["PUT", "DELETE", "PATCH"]) assert.equal(privateHandler.policy("/v1/cases/from-opportunity", method), null);
});
test("buyer public GET has server bearer only, no cookies/private text and one upstream attempt", () => isolated(async () => {
  let calls = 0;
  globalThis.fetch = async (url, init) => {
    calls++;
    assert.equal(new URL(url).pathname, "/v1/buyer-discovery");
    assert.equal(init.method, "GET");
    assert.equal(init.headers.get("Authorization"), "Bearer fixture.server_only_public_token");
    assert.equal(init.headers.get("Cookie"), null);
    assert.equal(new URL(url).searchParams.has("note"), false);
    return new Response(JSON.stringify({ error: { code: "TEST_ONLY_SOURCE_FAILURE" } }), { status: 503, headers: { "Content-Type": "application/json" } });
  };
  const out = response();
  await publicHandler(request("public", "/v1/buyer-discovery", { extra: "&stage=plans&term=papel&year=2026&limit=20" }), out);
  assert.equal(calls, 1);
  assert.equal(out.statusCode, 503);
}));
test("public buyer rejects mutations, private inputs and duplicate routing/query before upstream", () => isolated(async () => {
  let calls = 0; globalThis.fetch = async () => { calls++; throw new Error("NO_UPSTREAM_EXPECTED"); };
  for (const options of [
    { method: "POST" }, { extra: "&specification=private" }, { extra: "&note=private" },
    { extra: "&path=%2Fv1%2Fcases" }, { extra: "&year=2026&year=2022" }, { extra: "&stage=plans&stage=contracts" },
  ]) { const out = response(); await publicHandler(request("public", "/v1/buyer-discovery", options), out); assert.ok([400, 403, 405].includes(out.statusCode), `expected rejection, got ${out.statusCode}`); }
  assert.equal(calls, 0);
}));
test("answerability is a closed public GET; a private industry never reaches upstream", () => isolated(async () => {
  assert.deepEqual([...publicHandler.routePolicy("/v1/market-answerability").query], []);
  assert.equal(publicHandler.routePolicy("/v1/market-answerability/5511"), null);
  let calls = 0;
  globalThis.fetch = async (url, init) => {
    calls++;
    assert.equal(new URL(url).pathname, "/v1/market-answerability");
    assert.equal(new URL(url).search, "");
    assert.equal(init.headers.get("Authorization"), "Bearer fixture.server_only_public_token");
    return new Response(JSON.stringify({ fixture_only: true }), { status: 200, headers: { "Content-Type": "application/json" } });
  };
  for (const extra of ["&buyer_industry=5511", "&code=5511", "&buyer_channel=households"]) {
    const out = response(); await publicHandler(request("public", "/v1/market-answerability", { extra }), out);
    assert.equal(out.statusCode, 400);
  }
  assert.equal(calls, 0);
  const out = response(); await publicHandler(request("public", "/v1/market-answerability"), out);
  assert.equal(calls, 1);
  assert.equal(out.statusCode, 200);
}));
test("atomic opportunity POST passes caller bearer and key once, not public token", () => isolated(async () => {
  let calls = 0;
  globalThis.fetch = async (url, init) => {
    calls++; assert.equal(new URL(url).pathname, "/v1/cases/from-opportunity");
    assert.equal(init.headers.Authorization, "Bearer fixture.client_token_not_a_credential");
    assert.equal(init.headers["Idempotency-Key"], operation); assert.equal(init.headers.Cookie, undefined);
    assert.equal(init.headers["X-Purpose-Code"], "public_procurement_research");
    throw new Error("TEST_ONLY_AMBIGUOUS_WRITE");
  };
  const out = response(); await privateHandler(request("private", "/v1/cases/from-opportunity", { method: "POST", body: { title: "Unit fixture only" } }), out);
  assert.equal(calls, 1); assert.equal(out.body.error.code, "PRIVATE_WRITE_OUTCOME_UNKNOWN");
}));
test("operation reconciliation forwards only digest and caller bearer as private GET", () => isolated(async () => {
  let calls = 0;
  globalThis.fetch = async (url, init) => {
    calls++; assert.equal(new URL(url).search, `?request_sha256=${hash}`); assert.equal(init.method, "GET");
    assert.equal(init.headers.Authorization, "Bearer fixture.client_token_not_a_credential");
    assert.equal(init.body, undefined); assert.equal(init.headers.Cookie, undefined);
    return new Response('{"unit_fixture_only":true}', { headers: { "Content-Type": "application/json" } });
  };
  const out = response(); await privateHandler(request("private", `/v1/case-operations/${operation}`, { extra: `&request_sha256=${hash}` }), out);
  assert.equal(calls, 1); assert.equal(out.statusCode, 200); assert.equal(out.headers["cache-control"], "no-store, private");
}));
test("private operation rejects duplicate digest/path, extra text, wrong verb and absent bearer", () => isolated(async () => {
  let calls = 0; globalThis.fetch = async () => { calls++; throw new Error("NO_UPSTREAM_EXPECTED"); };
  for (const options of [
    { extra: `&request_sha256=${hash}&request_sha256=${hash}` }, { extra: "&path=%2Fv1%2Fcases" },
    { extra: "&note=private" }, { method: "POST" }, { token: "" },
  ]) { const out = response(); await privateHandler(request("private", `/v1/case-operations/${operation}`, options), out); assert.ok([400, 401, 403].includes(out.statusCode), `expected rejection, got ${out.statusCode}`); }
  assert.equal(calls, 0);
}));
