import assert from "node:assert/strict";
import { createRequire } from "node:module";
import { test } from "node:test";
const require = createRequire(import.meta.url);
const handler = require("../../../api/cpdi-private.js");
const publicHandler = require("../../../api/cpdi-public.js");

test("usage, support and source operations are private, closed and query-bounded", () => {
  assert.deepEqual(handler.policy("/v1/usage/summary", "GET"), ["period"]);
  assert.deepEqual(handler.policy("/v1/usage/budgets", "POST"), []);
  assert.equal(handler.policy("/v1/usage/budgets", "DELETE"), null);
  assert.deepEqual(handler.policy("/v1/usage/budgets/budget:workspace:workspace:billable_units/history", "GET"), ["before", "limit"]);
  assert.deepEqual(handler.policy("/v1/support/status", "GET"), []);
  assert.equal(handler.policy("/v1/support/status", "POST"), null);
  assert.deepEqual(handler.policy("/v1/support/requests/support_1/respond", "POST"), []);
  assert.equal(handler.policy("/v1/support/requests/support_1/respond", "GET"), null);
  assert.deepEqual(handler.policy("/v1/source-operations/capabilities/organization_screening/decisions", "POST"), []);
  assert.equal(handler.policy("/v1/source-operations/capabilities/../decisions", "POST"), null);
  assert.deepEqual(handler.policy("/v1/source-operations/capabilities/geo:bogota-hazard-flood/decisions", "POST"), []);
  assert.deepEqual(handler.policy("/v1/source-operations/capabilities/geo:bogota-census-2018", "GET"), []);
  assert.equal(handler.policy("/v1/source-operations/capabilities/geo:../decisions", "POST"), null);
  assert.deepEqual(handler.policy("/v1/source-operations/meaning/contract", "GET"), ["mapping_id"]);
  assert.equal(handler.policy("/internal/health/details", "GET"), null);
  for (const path of ["/v1/usage/summary", "/v1/support/status", "/v1/source-operations/capabilities"]) assert.equal(publicHandler.routePolicy(path), null);
});


test("source generation commands are private, finite and have no URL/path execution inputs", () => {
  assert.deepEqual(handler.policy("/v1/source-generations", "GET"), ["before", "limit"]);
  assert.deepEqual(handler.policy("/v1/source-generations/stage-retained", "POST"), []);
  assert.equal(handler.policy("/v1/source-generations/stage-retained", "GET"), null);
  assert.deepEqual(handler.policy(`/v1/source-generations/generation-${"a".repeat(64)}/preview`, "GET"), ["action"]);
  assert.equal(handler.policy("/v1/source-generations/arbitrary/preview", "GET"), null);
  assert.deepEqual(handler.policy("/v1/source-generation-operations/op-123456/reconcile", "POST"), []);
  assert.equal(handler.policy("/v1/source-generation-operations/op-123456/reconcile", "GET"), null);
  assert.equal(publicHandler.routePolicy("/v1/source-generations"), null);
});

test("fixed directory schema probes keep writes, receipt reads and reconciliation closed", () => {
  const base = "/v1/source-operations/company-directory/schema-probes";
  assert.deepEqual(handler.policy(base, "POST"), []);
  assert.equal(handler.policy(base, "GET"), null);
  assert.deepEqual(handler.policy(`${base}/probe-123`, "GET"), []);
  assert.equal(handler.policy(`${base}/probe-123`, "POST"), null);
  assert.deepEqual(handler.policy(`${base}/probe-123/reconcile`, "POST"), []);
  assert.equal(handler.policy(`${base}/probe-123/reconcile`, "GET"), null);
  assert.equal(handler.policy(base.replace("company-directory", "arbitrary"), "POST"), null);
  assert.equal(publicHandler.routePolicy(base), null);
});
