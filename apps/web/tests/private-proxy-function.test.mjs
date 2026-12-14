import assert from "node:assert/strict";
import { Readable } from "node:stream";
import { createRequire } from "node:module";
import { test } from "node:test";
const require = createRequire(import.meta.url);
const handler = require("../../../api/cpdi-private.js");
const publicHandler = require("../../../api/cpdi-public.js");

test("published consumer catalog and commands stay private and exact", () => {
  for (const suffix of ["", "/catalog", "/preview"]) {
    const path = "/v1/published-consumer-briefs" + suffix;
    assert.deepEqual(handler.policy(path, "POST"), []);
    assert.equal(handler.policy(path, "GET"), null);
    assert.equal(handler.policy(path + "/extra", "POST"), null);
    assert.equal(publicHandler.routePolicy(path), null);
  }
});

test("ENUT brief commands use private closed POST routes only", () => {
  for (const path of ["/v1/consumer-briefs", "/v1/consumer-briefs/preview"]) {
    assert.deepEqual(handler.policy(path, "POST"), []);
    assert.equal(handler.policy(path, "GET"), null);
    assert.equal(publicHandler.routePolicy(path), null);
    assert.equal(handler.policy(path + "/extra", "POST"), null);
  }
});

test("contract renewal review commands stay on exact private POST paths", () => {
  for (const path of ["/v1/workflows/case-one/renewal-review", "/v1/workflows/case-one/renewal-review/preview"]) {
    assert.deepEqual(handler.policy(path, "POST"), []);
    assert.equal(handler.policy(path, "GET"), null);
    assert.equal(publicHandler.routePolicy(path), null);
    assert.equal(handler.policy(path + "/extra", "POST"), null);
  }
});

test("review escalation commands are private exact POST routes", () => {
  for (const path of ["/v1/workflows/case-one/review-escalations", "/v1/workflows/case-one/review-escalations/review-one"]) {
    assert.deepEqual(handler.policy(path, "POST"), []);
    assert.equal(handler.policy(path, "GET"), null);
    assert.equal(publicHandler.routePolicy(path), null);
  }
  assert.equal(handler.policy("/v1/workflows/case-one/review-escalations/review-one/extra", "POST"), null);
});

test("retained scenario commands use closed private POST routes", () => {
  for (const suffix of ["scenario-preview", "scenario-comparison", "scenario"]) {
    const path = `/v1/workflows/case-one/${suffix}`;
    assert.deepEqual(handler.policy(path, "POST"), []);
    assert.equal(handler.policy(path, "GET"), null);
    assert.equal(publicHandler.routePolicy(path), null);
    assert.equal(handler.policy(path + "/extra", "POST"), null);
  }
});

test("unfinished owner reads are private, read-only and narrowly routed", () => {
  assert.deepEqual(handler.policy("/v1/unfinished-work", "GET"), ["kind", "limit", "cursor"]);
  for (const path of ["/v1/unfinished-work", "/v1/watches/watch-one/occurrences/dispatch-one", "/v1/workflows/case-one/reports/report-one"]) {
    assert.notEqual(handler.policy(path, "GET"), null);
    assert.equal(handler.policy(path, "POST"), null);
    assert.equal(publicHandler.routePolicy(path), null);
  }
  assert.equal(handler.policy("/v1/watches/watch-one/occurrences", "GET"), null);
});

test("report-family removal uses private exact lifecycle methods and closed receipt reads", () => {
  const digest = "a".repeat(64);
  for (const [path, method, query] of [
    ["/v1/lifecycle/cases/case-test/reports", "GET", ["after", "limit"]],
    ["/v1/lifecycle/reports/report-test/retention-plan", "GET", []],
    ["/v1/lifecycle/reports/report-test/retire", "POST", []],
    ["/v1/lifecycle/report-operations/operation-test", "GET", ["request_sha256"]],
    [`/v1/lifecycle/report-removals/${digest}`, "GET", []],
    [`/v1/lifecycle/report-removals/${digest}/resume`, "POST", []],
  ]) {
    assert.deepEqual(handler.policy(path, method), query);
    assert.equal(handler.policy(path, method === "GET" ? "POST" : "GET"), null);
    assert.equal(publicHandler.routePolicy(path), null);
  }
  assert.equal(handler.policy("/v1/lifecycle/report-removals/not-a-digest", "GET"), null);
  assert.equal(handler.policy("/v1/lifecycle/reports/report-test/content", "GET"), null);
  assert.equal(handler.policy(`/v1/lifecycle/report-removals/${digest}/cancel`, "POST"), null);
});

test("submitted-document retention uses private lifecycle metadata and exact methods", () => {
  for (const [path, query] of [
    ["/v1/lifecycle/cases/case-test/documents", ["after", "limit"]],
    ["/v1/lifecycle/documents/doc-test", ["revision"]],
    ["/v1/lifecycle/documents/doc-test/retention-plan", []],
    ["/v1/lifecycle/document-operations/operation-test", ["request_sha256"]],
  ]) {
    assert.deepEqual(handler.policy(path, "GET"), query);
    assert.equal(handler.policy(path, "POST"), null);
    assert.equal(publicHandler.routePolicy(path), null);
  }
  assert.deepEqual(handler.policy("/v1/lifecycle/documents/doc-test/retire", "POST"), []);
  assert.equal(handler.policy("/v1/lifecycle/documents/doc-test/retire", "GET"), null);
  assert.equal(handler.policy("/v1/lifecycle/documents/doc-test/content", "GET"), null);
});

test("retained department briefs use private closed POST routes only", () => {
  for (const path of ["/v1/territory-briefs", "/v1/territory-briefs/preview"]) {
    assert.deepEqual(handler.policy(path, "POST"), []);
    assert.equal(handler.policy(path, "GET"), null);
    assert.equal(publicHandler.routePolicy(path), null);
  }
  assert.equal(handler.policy("/v1/territory-briefs/arbitrary", "POST"), null);
});

test("DANE profile catalog and commands stay private, closed and uncached", async () => {
  const catalog = "/v1/profile-briefs/catalog";
  assert.deepEqual(handler.policy(catalog, "GET"), ["geography_id", "as_of"]);
  assert.equal(handler.policy(catalog, "POST"), null);
  for (const path of ["/v1/profile-briefs", "/v1/profile-briefs/preview"]) {
    assert.deepEqual(handler.policy(path, "POST"), []);
    assert.equal(handler.policy(path, "GET"), null);
    assert.equal(handler.policy(path + "/extra", "POST"), null);
  }
  for (const path of [catalog, "/v1/profile-briefs", "/v1/profile-briefs/preview"]) assert.equal(publicHandler.routePolicy(path), null);
  const anonymous = res(); await handler(req(catalog, { token: "" }), anonymous);
  assert.equal(anonymous.statusCode, 401);
  for (const query of ["&geography_id=geo-divipola-05&geography_id=geo-divipola-11", "&geography_id=geo-divipola-05&tenant_id=foreign"]) {
    const request = req(catalog); request.url += query;
    const rejected = res(); await handler(request, rejected);
    assert.equal(rejected.statusCode, 400);
  }
  const priorFetch = globalThis.fetch, priorBase = process.env.CPDI_UPSTREAM_API_BASE_URL;
  process.env.CPDI_UPSTREAM_API_BASE_URL = "https://api.example.test";
  let calls = 0;
  globalThis.fetch = async (url, options) => {
    calls++;
    assert.equal(String(url), "https://api.example.test/v1/profile-briefs/catalog?geography_id=geo-divipola-05");
    assert.equal(options.cache, "no-store");
    return Response.json({ isolated: true });
  };
  try {
    const request = req(catalog); request.url += "&geography_id=geo-divipola-05";
    const accepted = res(); await handler(request, accepted);
    assert.equal(accepted.statusCode, 200); assert.equal(calls, 1);
    assert.match(accepted.headers["Cache-Control"], /no-store/);
  } finally { globalThis.fetch = priorFetch; if (priorBase === undefined) delete process.env.CPDI_UPSTREAM_API_BASE_URL; else process.env.CPDI_UPSTREAM_API_BASE_URL = priorBase; }
});

test("change inbox history is a bounded private read with closed filters", () => {
  assert.deepEqual(handler.policy("/v1/changes", "GET"), ["cursor", "limit", "state", "owner", "case_id"]);
  assert.deepEqual(handler.policy("/v1/changes/change-test/history", "GET"), ["cursor", "limit"]);
  assert.deepEqual(handler.policy("/v1/changes/change-test/history/2", "GET"), []);
  for (const path of ["/v1/changes/change-test/history", "/v1/changes/change-test/history/2"]) {
    assert.equal(handler.policy(path, "POST"), null);
    assert.equal(publicHandler.routePolicy(path), null);
  }
  assert.equal(handler.policy("/v1/changes/change-test/history/0", "GET"), null);
});

test("shared report capability never inherits a customer session or bearer", async () => {
  const priorFetch = globalThis.fetch, priorBase = process.env.CPDI_UPSTREAM_API_BASE_URL;
  process.env.CPDI_UPSTREAM_API_BASE_URL = "https://api.example.test";
  let calls = 0;
  globalThis.fetch = async (_url, options) => {
    calls++;
    assert.equal(options.headers.Authorization, undefined);
    assert.equal(options.headers.Cookie, "__Host-cpdi-share=isolated_share_cookie");
    return Response.json({ title: "Isolated selected report" });
  };
  try {
    const headers = { cookie: "__Host-cpdi-session=customer_session; __Host-cpdi-share=isolated_share_cookie; arbitrary=ignored" };
    const response = res(); await handler(req("/v1/shared/session", { headers }), response);
    assert.equal(response.statusCode, 200); assert.equal(calls, 1);
    const denied = res(); await handler(req("/v1/shared/artifacts/input_json", { headers }), denied);
    assert.equal(denied.statusCode, 403); assert.equal(calls, 1);
    const noOrigin = res(); await handler(req("/v1/shared/exchange", { method: "POST", body: { token: "isolated" }, headers }), noOrigin);
    assert.equal(noOrigin.statusCode, 403); assert.equal(calls, 1);
    assert.equal(publicHandler.routePolicy("/v1/shared/session"), null);
  } finally { globalThis.fetch = priorFetch; if (priorBase === undefined) delete process.env.CPDI_UPSTREAM_API_BASE_URL; else process.env.CPDI_UPSTREAM_API_BASE_URL = priorBase; }
});

test("a share cookie alone cannot authenticate an ordinary private workflow", async () => {
  const response = res();
  await handler(req("/v1/workflows", { token: "", headers: { cookie: "__Host-cpdi-share=isolated_share_cookie" } }), response);
  assert.equal(response.statusCode, 401);
});

function req(path, { method = "GET", token = "client.synthetic_bearer_1234567890", body, headers = {} } = {}) {
  return Object.assign(Readable.from(body ? [JSON.stringify(body)] : []), { url: `/api/cpdi-private?path=${encodeURIComponent(path)}`, method, headers: { host: "localhost:1234", ...(token ? { authorization: `Bearer ${token}` } : {}), ...(body ? { "content-type": "application/json", "idempotency-key": "synthetic-key" } : {}), ...headers } });
}
function res() { return { statusCode: 0, headers: {}, setHeader(k, v) { this.headers[k] = v; }, end(body) { this.body = JSON.parse(body); } }; }

test("batch CSV intake uses only its private POST route and a bounded larger JSON body", async () => {
  const path = "/v1/batches/import/preview";
  assert.deepEqual(handler.policy(path, "POST"), []);
  assert.equal(handler.policy(path, "GET"), null);
  assert.equal(publicHandler.routePolicy(path), null);
  const priorFetch = globalThis.fetch, priorBase = process.env.CPDI_UPSTREAM_API_BASE_URL;
  process.env.CPDI_UPSTREAM_API_BASE_URL = "https://api.example.test";
  let calls = 0;
  globalThis.fetch = async (_url, options) => { calls++; assert.equal(options.headers.Authorization, "Bearer client.synthetic_bearer_1234567890"); return Response.json({ bounded: true }); };
  try {
    for (const route of [path, "/v1/batches/preview", "/v1/batches"]) {
      const accepted = res();
      await handler(req(route, { method: "POST", body: { csv_text: "x".repeat(65_000) } }), accepted);
      assert.equal(accepted.statusCode, 200);
    }
    const oversized = res();
    await handler(req(path, { method: "POST", body: { csv_text: "x".repeat(350_001) } }), oversized);
    assert.equal(oversized.statusCode, 413);
    assert.equal(oversized.body.error.code, "PRIVATE_BODY_BOUND");
    assert.equal(calls, 3);
    const ordinary = res();
    await handler(req("/v1/cases", { method: "POST", body: { title: "x".repeat(65_000) } }), ordinary);
    assert.equal(ordinary.statusCode, 413);
  } finally { globalThis.fetch = priorFetch; if (priorBase === undefined) delete process.env.CPDI_UPSTREAM_API_BASE_URL; else process.env.CPDI_UPSTREAM_API_BASE_URL = priorBase; }
});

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

test("source impact is an authenticated read with one exact revision query", async () => {
  const path = "/v1/workflows/test-case/source-impact";
  assert.deepEqual(handler.policy(path, "GET"), ["revision"]);
  assert.equal(handler.policy(path, "POST"), null);
  assert.equal(publicHandler.routePolicy(path), null);
  const unauthenticated = res(); await handler(req(path, { token: "" }), unauthenticated);
  assert.equal(unauthenticated.statusCode, 401);
  for (const query of ["&revision=1&revision=2", "&revision=1&tenant_id=foreign"]) {
    const request = req(path); request.url += query;
    const rejected = res(); await handler(request, rejected);
    assert.equal(rejected.statusCode, 400);
  }
});

test("screening recovery stays private with separate read and reconciliation methods", async () => {
  const path = "/v1/screening-operations/11111111-1111-4111-8111-111111111111";
  assert.deepEqual(handler.policy(path, "GET"), ["request_sha256"]);
  assert.equal(handler.policy(path, "POST"), null);
  assert.deepEqual(handler.policy(`${path}/reconcile`, "POST"), []);
  assert.equal(handler.policy(`${path}/reconcile`, "GET"), null);
  for (const target of [path, `${path}/reconcile`]) assert.equal(publicHandler.routePolicy(target), null);
  const anonymous = res(); await handler(req(path, { token: "" }), anonymous);
  assert.equal(anonymous.statusCode, 401);
  for (const query of ["&request_sha256=a&request_sha256=b", "&tenant_id=foreign"]) {
    const request = req(path); request.url += query;
    const rejected = res(); await handler(request, rejected);
    assert.equal(rejected.statusCode, 400);
  }
  const noCsrf = res();
  await handler(req(`${path}/reconcile`, { method: "POST", token: "", body: { action: "cancel" }, headers: { cookie: "__Host-cpdi-session=isolated_session", origin: "https://localhost:1234" } }), noCsrf);
  assert.equal(noCsrf.statusCode, 403);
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

test("customer mutations forward only scoped cookies and require an origin and csrf token", async () => {
  const priorFetch = globalThis.fetch, priorBase = process.env.CPDI_UPSTREAM_API_BASE_URL;
  process.env.CPDI_UPSTREAM_API_BASE_URL = "https://api.example.test";
  let calls = 0;
  globalThis.fetch = async (_url, options) => {
    calls++;
    assert.equal(options.headers.Cookie, "__Host-cpdi-session=session_token_1234567890");
    assert.equal(options.headers.Authorization, undefined);
    assert.equal(options.headers.Origin, "https://localhost:1234");
    assert.equal(options.headers["X-CSRF-Token"], "csrf_token_1234567890");
    return Response.json({ saved: true });
  };
  try {
    const headers = { cookie: "other=secret; __Host-cpdi-session=session_token_1234567890", origin: "https://localhost:1234", "x-csrf-token": "csrf_token_1234567890" };
    const response = res();
    await handler(req("/v1/portfolios", { token: "", method: "POST", body: {}, headers }), response);
    assert.equal(response.statusCode, 200); assert.equal(calls, 1);
    delete headers["x-csrf-token"];
    const rejected = res();
    await handler(req("/v1/portfolios", { token: "", method: "POST", body: {}, headers }), rejected);
    assert.equal(rejected.statusCode, 403); assert.equal(calls, 1);
  } finally { globalThis.fetch = priorFetch; if (priorBase === undefined) delete process.env.CPDI_UPSTREAM_API_BASE_URL; else process.env.CPDI_UPSTREAM_API_BASE_URL = priorBase; }
});

test("OIDC callback preserves separate cookies and permits only fixed customer redirects", async () => {
  const priorFetch = globalThis.fetch, priorBase = process.env.CPDI_UPSTREAM_API_BASE_URL, priorOrigin = process.env.CPDI_CUSTOMER_PUBLIC_ORIGIN;
  process.env.CPDI_UPSTREAM_API_BASE_URL = "https://api.example.test";
  process.env.CPDI_CUSTOMER_PUBLIC_ORIGIN = "https://localhost:1234";
  const cookies = ["__Host-cpdi-session=new-session; Secure; HttpOnly; Path=/", "__Host-cpdi-oauth=; Max-Age=0; Secure; HttpOnly; Path=/"];
  const oauthCookie = "__Host-cpdi-oauth=" + Buffer.from("{}").toString("base64") + ".signature";
  let location = "https://localhost:1234/cases";
  globalThis.fetch = async (_url, options) => { assert.equal(options.headers.Cookie, oauthCookie); const headers = new Headers({ location }); cookies.forEach(cookie => headers.append("set-cookie", cookie)); return new Response(null, { status: 303, headers }); };
  try {
    const response = { ...res(), end(body) { this.body = body; } };
    await handler(req("/v1/auth/callback", { token: "", headers: { "sec-fetch-site": "cross-site", cookie: oauthCookie } }), response);
    assert.equal(response.statusCode, 303); assert.equal(response.headers.Location, "/cases"); assert.deepEqual(response.headers["Set-Cookie"], cookies);
    location = "https://attacker.test/cases";
    const rejected = res(); await handler(req("/v1/auth/callback", { token: "", headers: { cookie: oauthCookie } }), rejected);
    assert.equal(rejected.statusCode, 502);
  } finally { globalThis.fetch = priorFetch; if (priorBase === undefined) delete process.env.CPDI_UPSTREAM_API_BASE_URL; else process.env.CPDI_UPSTREAM_API_BASE_URL = priorBase; if (priorOrigin === undefined) delete process.env.CPDI_CUSTOMER_PUBLIC_ORIGIN; else process.env.CPDI_CUSTOMER_PUBLIC_ORIGIN = priorOrigin; }
});

test("review integrations stay private and reject unrecognized commands before forwarding", async () => {
  const paths = ["/v1/review-queue", "/v1/feedback", "/v1/identity-mappings", "/v1/service-accounts", "/v1/webhooks"];
  for (const path of paths) {
    assert.equal(publicHandler.routePolicy(path), null);
    assert.notEqual(handler.policy(path, "GET"), null);
    assert.equal(handler.policy(path, "DELETE"), null);
  }
  assert.deepEqual(handler.policy("/v1/review-queue/test-case/acknowledge", "POST"), []);
  assert.equal(handler.policy("/v1/review-queue/test-case/approve", "POST"), null);
  assert.equal(handler.policy("/v1/review-queue/test-case/acknowledge", "GET"), null);
  const priorFetch = globalThis.fetch;
  let calls = 0;
  globalThis.fetch = async () => { calls++; throw new Error("Must reject before network"); };
  try {
    for (const path of ["/v1/review-queue?tenant_id=another-tenant", "/v1/review-queue?owner=a&owner=b", "/v1/service-accounts?scope=*"]) {
      const [pathname, query] = path.split("?");
      const request = req(pathname); request.url += `&${query}`;
      const response = res(); await handler(request, response);
      assert.equal(response.statusCode, 400);
    }
    assert.equal(calls, 0);
  } finally { globalThis.fetch = priorFetch; }
});

test("private lists stay private, keep content out of URLs and bound only import bodies", async () => {
  for (const path of ["/v1/private-lists", "/v1/private-lists/plist_test", "/v1/private-lists/plist_test/entries/search"]) assert.equal(publicHandler.routePolicy(path), null);
  assert.deepEqual(handler.policy("/v1/private-lists", "GET"), ["cursor", "limit"]);
  assert.deepEqual(handler.policy("/v1/private-lists/plist_test/entries/search", "POST"), []);
  assert.equal(handler.policy("/v1/private-lists/plist_test/entries/search", "GET"), null);
  assert.equal(handler.policy("/v1/private-lists/plist_test/entries", "GET"), null);
  assert.equal(handler.policy("/v1/private-lists/another-id", "GET"), null);
  assert.equal(handler.policy("/v1/private-lists/plist_test/exports", "GET"), null);
  assert.deepEqual(handler.policy("/v1/workflows/test-case/private-lists", "POST"), []);
  for (const part of ["plan", "receipt"]) {
    assert.deepEqual(handler.policy(`/v1/private-lists/plist_test/retention/${part}`, "GET"), []);
    assert.equal(handler.policy(`/v1/private-lists/plist_test/retention/${part}`, "POST"), null);
    assert.equal(publicHandler.routePolicy(`/v1/private-lists/plist_test/retention/${part}`), null);
  }
  assert.deepEqual(handler.policy("/v1/private-lists/plist_test/retention/purge", "POST"), []);
  assert.equal(handler.policy("/v1/private-lists/plist_test/retention/purge", "GET"), null);
  assert.deepEqual(handler.policy("/v1/private-list-purge-operations/test-key", "GET"), ["request_sha256"]);
  const priorFetch = globalThis.fetch, priorBase = process.env.CPDI_UPSTREAM_API_BASE_URL;
  process.env.CPDI_UPSTREAM_API_BASE_URL = "https://api.example.test";
  const seen = [];
  globalThis.fetch = async (url, options) => { seen.push([String(url), options.body?.length ?? 0]); return Response.json({ ok: true }); };
  try {
    const search = req("/v1/private-lists/plist_test"); search.url += "&query=Empresa";
    const denied = res(); await handler(search, denied);
    assert.equal(denied.statusCode, 400);
    const csv = "nombre\n" + "Empresa aislada\n".repeat(20_000);
    const accepted = res(); await handler(req("/v1/private-lists/plist_test/imports/preview", { method: "POST", body: { expected_version: 0, csv_text: csv } }), accepted);
    assert.equal(accepted.statusCode, 200);
    const bounded = res(); await handler(req("/v1/private-lists/plist_test/entries", { method: "POST", body: { reason: csv } }), bounded);
    assert.equal(bounded.statusCode, 413);
    assert.deepEqual(seen.map(([url]) => url), ["https://api.example.test/v1/private-lists/plist_test/imports/preview"]);
  } finally { globalThis.fetch = priorFetch; if (priorBase === undefined) delete process.env.CPDI_UPSTREAM_API_BASE_URL; else process.env.CPDI_UPSTREAM_API_BASE_URL = priorBase; }
});

test("durable investigation routes stay private with exact methods, queries and purpose", async () => {
  for (const [path, method, query] of [["/v1/investigations", "GET", ["cursor", "limit"]], ["/v1/investigations/investigation_1", "GET", ["version"]], ["/v1/investigation-runs/run_1/observations", "GET", ["step_id", "cursor", "limit"]], ["/v1/investigation-operations/key-1", "GET", ["request_sha256"]], ["/v1/investigation-runs/run_1/execute", "POST", []], ["/v1/investigation-runs/run_1/attachments", "POST", []]]) {
    assert.equal(publicHandler.routePolicy(path), null);
    assert.deepEqual(handler.policy(path, method), query);
  }
  for (const [path, method] of [["/v1/investigation-runs/run_1/execute", "GET"], ["/v1/investigation-runs/run_1/observations", "POST"], ["/v1/investigations/a/b", "GET"], ["/internal/v1/investigations:due", "POST"]]) assert.equal(handler.policy(path, method), null);
  const priorFetch = globalThis.fetch, priorBase = process.env.CPDI_UPSTREAM_API_BASE_URL;
  process.env.CPDI_UPSTREAM_API_BASE_URL = "https://api.example.test";
  let seen;
  globalThis.fetch = async (url, options) => { seen = { url: String(url), purpose: options.headers["X-Purpose-Code"] }; return Response.json({ items: [], next_cursor: null }); };
  try {
    const denied = res(); await handler(req("/v1/investigations?unbounded=1"), denied);
    assert.equal(denied.statusCode, 403);
    const response = res(); await handler({ ...req("/v1/investigations"), url: `/api/cpdi-private?path=${encodeURIComponent("/v1/investigations")}&limit=20` }, response);
    assert.equal(response.statusCode, 200);
    assert.deepEqual(seen, { url: "https://api.example.test/v1/investigations?limit=20", purpose: "private_investigation" });
  } finally { globalThis.fetch = priorFetch; if (priorBase === undefined) delete process.env.CPDI_UPSTREAM_API_BASE_URL; else process.env.CPDI_UPSTREAM_API_BASE_URL = priorBase; }
});

test("retained views and derivatives use exact private methods and closed query keys", () => {
  const root = "/v1/workflows/case-a/reports/report-a";
  assert.deepEqual(handler.policy(`${root}/view`, "GET"), ["version"]);
  for (const suffix of ["redaction-preview", "derivatives"]) {
    assert.deepEqual(handler.policy(`${root}/${suffix}`, "POST"), []);
    assert.equal(handler.policy(`${root}/${suffix}`, "GET"), null);
    assert.equal(publicHandler.routePolicy(`${root}/${suffix}`), null);
  }
  assert.equal(handler.policy(`${root}/view`, "POST"), null);
  assert.deepEqual(handler.policy("/v1/report-derivatives/report-a", "GET"), []);
  assert.deepEqual(handler.policy("/v1/report-derivative-operations/11111111-1111-4111-8111-111111111111", "GET"), ["request_sha256"]);
  assert.equal(handler.policy("/v1/report-derivative-operations/11111111-1111-4111-8111-111111111111", "POST"), null);
  assert.equal(publicHandler.routePolicy(`${root}/view`), null);
});

test("finite case assignment permits only explicit preview/commit and hash-bound receipt reads", async () => {
  for (const path of ["/v1/case-assignments", "/v1/case-assignments/preview"]) {
    assert.deepEqual(handler.policy(path, "POST"), []);
    assert.equal(handler.policy(path, "GET"), null);
    assert.equal(publicHandler.routePolicy(path), null);
  }
  const operation = "/v1/case-assignment-operations/4f6994b2-7f08-4a99-8c74-4517a3b60ba2";
  assert.deepEqual(handler.policy(operation, "GET"), ["request_sha256"]);
  assert.equal(handler.policy(operation, "POST"), null);
  assert.equal(publicHandler.routePolicy(operation), null);
  const response = res();
  await handler(req(operation + "&all=true"), response);
  assert.equal(response.statusCode, 403);
});

test("meaningful change deliveries are a closed private read, never a public or write route", () => {
  const path = "/v1/webhooks/changes/change-test/deliveries";
  assert.deepEqual(handler.policy(path, "GET"), ["after", "limit"]);
  assert.equal(handler.policy(path, "POST"), null);
  assert.equal(publicHandler.routePolicy(path), null);
});

test("retained city briefs have only bounded private preview/save POST routes", () => {
  for (const path of ["/v1/geo-briefs", "/v1/geo-briefs/preview"]) {
    assert.deepEqual(handler.policy(path, "POST"), []);
    assert.equal(handler.policy(path, "GET"), null);
    assert.equal(publicHandler.routePolicy(path), null);
  }
  assert.equal(handler.policy("/v1/geo-briefs/arbitrary", "POST"), null);
});

test("commercial citations remain private with explicit read revision and closed mutation query", () => {
  const path = "/v1/workflows/case-test/commercial-assessments";
  assert.deepEqual(handler.policy(path, "GET"), ["revision"]);
  assert.deepEqual(handler.policy(path, "POST"), []);
  assert.equal(handler.policy(path, "DELETE"), null);
  assert.equal(publicHandler.routePolicy(path), null);
});

test("extraction corrections and retained history stay private with exact verbs", () => {
  assert.deepEqual(handler.policy("/v1/extractions/extraction-test/correct", "POST"), []);
  assert.deepEqual(handler.policy("/v1/extractions/extraction-test/history", "GET"), ["before", "limit"]);
  assert.equal(handler.policy("/v1/extractions/extraction-test/correct", "GET"), null);
  assert.equal(handler.policy("/v1/extractions/extraction-test/history", "POST"), null);
  assert.equal(publicHandler.routePolicy("/v1/extractions/extraction-test/history"), null);
  assert.equal(handler.policy("/v1/extractions/extraction-test/export", "GET"), null);
});

test("private relationship assertions have exact private methods and revision reads", () => {
  const root = "/v1/workflows/case-test/relationships";
  assert.deepEqual(handler.policy(root, "GET"), ["revision"]);
  assert.deepEqual(handler.policy(root, "POST"), []);
  for (const suffix of ["review", "withdraw"]) {
    const path = `${root}/assertion-test/${suffix}`;
    assert.deepEqual(handler.policy(path, "POST"), []);
    assert.equal(handler.policy(path, "GET"), null);
    assert.equal(publicHandler.routePolicy(path), null);
  }
  assert.equal(handler.policy(root + "/assertion-test", "POST"), null);
  assert.equal(handler.policy(root + "/assertion-test/delete", "POST"), null);
  assert.equal(publicHandler.routePolicy(root), null);
});

test("batch result exports are exact private GET attachments with a requested type", async () => {
  const path = "/v1/batches/batch_Test:1/export";
  assert.deepEqual(handler.policy(path, "GET"), ["version", "format"]);
  assert.equal(handler.policy(path, "POST"), null);
  assert.equal(handler.policy(path + "/extra", "GET"), null);
  assert.deepEqual(handler.policy("/v1/portfolios/portfolio-one/watches", "GET"), []);
  assert.equal(handler.policy("/v1/portfolios/portfolio-one/watches", "POST"), null);
  for (const route of [path, "/v1/portfolios/portfolio-one/watches"]) assert.equal(publicHandler.routePolicy(route), null);
  const priorFetch = globalThis.fetch, priorBase = process.env.CPDI_UPSTREAM_API_BASE_URL;
  process.env.CPDI_UPSTREAM_API_BASE_URL = "https://api.example.test";
  const csv = Buffer.from('"lote_id"\r\n"=isolated"\r\n');
  const requested = [];
  globalThis.fetch = async (url) => { requested.push(String(url)); return new Response(csv, { headers: { "Content-Type": "text/csv; charset=utf-8", ETag: '"isolated-hash"', "Content-Disposition": 'attachment; filename="../upstream.html"' } }); };
  const download = (query) => { const request = req(path); request.url += query; return request; };
  try {
    const response = { ...res(), end(bytes) { this.body = bytes; } };
    await handler(download("&version=4&format=csv"), response);
    assert.equal(response.statusCode, 200); assert.deepEqual(response.body, csv);
    assert.equal(response.headers["Content-Type"], "text/csv; charset=utf-8");
    assert.equal(response.headers["Content-Disposition"], 'attachment; filename="lote-batch-test-1-v4.csv"');
    assert.match(response.headers["Cache-Control"], /no-store/);
    assert.equal(response.headers.ETag, '"isolated-hash"');
    assert.equal(new URL(requested[0]).searchParams.get("format"), "csv");
    const mismatch = res(); await handler(download("&version=4&format=json"), mismatch);
    assert.equal(mismatch.statusCode, 502); assert.equal(mismatch.body.error.code, "PRIVATE_EXPORT_INVALID");
    for (const query of ["&version=4&format=csv&tenant_id=foreign", "&version=4&version=5&format=csv"]) {
      const rejected = res(); await handler(download(query), rejected);
      assert.equal(rejected.statusCode, 400);
    }
    globalThis.fetch = async () => Response.json({ error: { code: "BATCH_EXPORT_VERSION_CHANGED" } }, { status: 409 });
    const stale = res(); await handler(download("&version=4&format=csv"), stale);
    assert.equal(stale.statusCode, 409); assert.equal(stale.body.error.code, "BATCH_EXPORT_VERSION_CHANGED");
  } finally { globalThis.fetch = priorFetch; if (priorBase === undefined) delete process.env.CPDI_UPSTREAM_API_BASE_URL; else process.env.CPDI_UPSTREAM_API_BASE_URL = priorBase; }
});

test("workflow list accepts the exact directory-candidate review filter", () => {
  assert.deepEqual(handler.policy("/v1/workflows", "GET"), ["query", "kind", "limit", "cursor", "candidate_id"]);
});

test("private proxy applies route-specific timeout budgets for slow evidence workflows", () => {
  assert.equal(handler.upstreamTimeoutMs("/v1/workflows/case-1/renewal-review/preview"), 55_000);
  assert.equal(handler.upstreamTimeoutMs("/v1/workflows/case-1/renewal-review"), 55_000);
  assert.equal(handler.upstreamTimeoutMs("/v1/territory-briefs/preview"), 55_000);
  assert.equal(handler.upstreamTimeoutMs("/v1/workflows/case-1/screening"), 105_000);
  assert.equal(handler.upstreamTimeoutMs("/v1/watches/watch-1/execute"), 105_000);
  assert.equal(handler.upstreamTimeoutMs("/v1/batches/batch-1/execute"), 105_000);
  assert.equal(handler.upstreamTimeoutMs("/v1/cases"), 20_000);
});
