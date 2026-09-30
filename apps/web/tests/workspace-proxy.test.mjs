import assert from "node:assert/strict";
import { Readable } from "node:stream";
import { createRequire } from "node:module";
import { test } from "node:test";
const require = createRequire(import.meta.url);
const privateHandler = require("../../../api/cpdi-private.js");
const publicHandler = require("../../../api/cpdi-public.js");
const draft = "draft-" + "a".repeat(40);

function req(path, { method = "GET", body, headers = {}, query = "" } = {}) {
  return Object.assign(Readable.from(body ? [JSON.stringify(body)] : []), { url: `/api/cpdi-private?path=${encodeURIComponent(path)}${query}`, method, headers: { host: "localhost:1234", authorization: "Bearer client.synthetic_bearer_1234567890", ...(body ? { "content-type": "application/json" } : {}), ...headers } });
}
function res() { return { statusCode: 0, headers: {}, setHeader(k, v) { this.headers[k] = v; }, end(body) { this.body = JSON.parse(body); } }; }

test("workspace search, library and drafts are private with exact methods and query lists", () => {
  assert.deepEqual(privateHandler.policy("/v1/search", "GET"), ["query"]);
  assert.equal(privateHandler.policy("/v1/search", "POST"), null);
  assert.deepEqual(privateHandler.policy("/v1/case-library", "GET"), ["query", "kind", "owner", "assignee", "reviewer", "review", "disposition", "freshness", "updated_from", "updated_to", "limit", "cursor"]);
  assert.deepEqual(privateHandler.policy("/v1/drafts", "GET"), ["limit", "cursor"]);
  assert.equal(privateHandler.policy("/v1/drafts", "POST"), null);
  assert.deepEqual(privateHandler.policy(`/v1/drafts/${draft}`, "POST"), []);
  assert.deepEqual(privateHandler.policy(`/v1/drafts/${draft}/discard`, "POST"), []);
  assert.equal(privateHandler.policy(`/v1/drafts/${draft}/discard`, "GET"), null);
  assert.equal(privateHandler.policy("/v1/drafts/other-identity", "GET"), null);
  assert.equal(privateHandler.policy(`/v1/drafts/${draft}`, "DELETE"), null);
  assert.deepEqual(privateHandler.policy("/v1/draft-operations/11111111-1111-4111-8111-111111111111", "GET"), ["request_sha256"]);
  for (const path of ["/v1/search", "/v1/case-library", "/v1/drafts", `/v1/drafts/${draft}`]) assert.equal(publicHandler.routePolicy(path), null);
  const open = publicHandler.routePolicy("/v1/search/public");
  assert.equal(open.purposeCode, "public_workspace_search");
  assert.deepEqual([...open.query], ["query"]);
  assert.equal(privateHandler.policy("/v1/search/public", "GET"), null);
});

test("unknown or repeated private workspace parameters and unkeyed draft writes never reach the API", async () => {
  const prior = globalThis.fetch; let calls = 0;
  globalThis.fetch = async () => { calls++; return Response.json({}); };
  try {
    for (const [request, status] of [
      [req("/v1/case-library", { query: "&unbounded=1" }), 400],
      [req("/v1/search", { query: "&query=ab&query=cd" }), 400],
      [req(`/v1/drafts/${draft}`, { method: "POST", body: { expected_version: 0 } }), 400],
    ]) {
      const response = res(); await privateHandler(request, response);
      assert.equal(response.statusCode, status);
    }
    assert.equal(calls, 0);
  } finally { globalThis.fetch = prior; }
});
