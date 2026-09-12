"use strict";

// Existing bearer/RBAC API, not a shared-token login or a new identity system.
const { upstreamBase } = require("./cpdi-public.js");
const MAX_BODY = 60_000, MAX_RESPONSE = 2_000_000;
const ID = "[A-Za-z0-9][A-Za-z0-9._:-]{0,127}";
function policy(path, method) {
  if (path === "/v1/workflows") return method === "GET" ? ["query", "kind", "limit", "cursor"] : method === "POST" ? [] : null;
  if (path === "/v1/workspace/members" && method === "GET") return [];
  if (new RegExp(`^/v1/workflow-operations/${ID}$`).test(path) && method === "GET") return ["request_sha256"];
  if (new RegExp(`^/v1/workflows/${ID}$`).test(path)) return method === "GET" ? ["revision"] : method === "POST" ? [] : null;
  if (new RegExp(`^/v1/workflows/${ID}/history$`).test(path) && method === "GET") return ["limit", "cursor"];
  if (new RegExp(`^/v1/workflows/${ID}/screening$`).test(path) && method === "POST") return [];
  if (new RegExp(`^/v1/workflows/${ID}/readiness$`).test(path) && method === "GET") return [];
  if (new RegExp(`^/v1/workflows/${ID}/reports$`).test(path) && ["GET", "POST"].includes(method)) return [];
  if (new RegExp(`^/v1/workflows/${ID}/reports/${ID}/execute$`).test(path) && method === "POST") return [];
  if (new RegExp(`^/v1/reports/${ID}(?:/artifacts/(?:pdf|html|input_json|evidence_json))?$`).test(path) && method === "GET") return [];
  if (path === "/v1/me" && method === "GET") return [];
  if (path === "/v1/cases" && method === "GET") return ["query", "limit", "cursor", "statuses"];
  if (path === "/v1/cases" && method === "POST") return [];
  if (path === "/v1/cases/from-opportunity") return method === "POST" ? [] : null;
  if (new RegExp(`^/v1/case-operations/${ID}$`).test(path) && method === "GET") return ["request_sha256"];
  if (new RegExp(`^/v1/cases/${ID}/opportunity$`).test(path) && method === "GET") return [];
  if (new RegExp(`^/v1/cases/${ID}$`).test(path) && method === "GET") return [];
  if (new RegExp(`^/v1/cases/${ID}/notes$`).test(path) && method === "POST") return [];
  return null;
}
function send(response, status, data) {
  response.statusCode = status;
  response.setHeader("Cache-Control", "no-store, private");
  response.setHeader("Content-Type", "application/json; charset=utf-8");
  response.setHeader("X-Content-Type-Options", "nosniff");
  response.end(JSON.stringify(data));
}
function error(response, status, code) { send(response, status, { error: { code, safe_message: code } }); }
async function boundedBody(stream, limit) {
  const chunks = []; let length = 0;
  for await (const chunk of stream) {
    const bytes = Buffer.from(chunk); length += bytes.length;
    if (length > limit) throw new Error("BODY_BOUND");
    chunks.push(bytes);
  }
  return Buffer.concat(chunks);
}
async function handler(request, response) {
  const url = new URL(request.url, "http://private-proxy.invalid");
  const path = url.searchParams.get("path"), method = request.method;
  const allowed = policy(path, method);
  if (allowed === null || url.searchParams.getAll("path").length !== 1) return error(response, 403, "PRIVATE_ROUTE_DENIED");
  for (const key of url.searchParams.keys()) {
    if (key !== "path" && !allowed.includes(key)) return error(response, 400, "PRIVATE_QUERY_DENIED");
    // Case status is an existing repeated-list parameter. New operation/snapshot
    // reads accept exactly one value and never choose between ambiguous digests.
    if (!(path === "/v1/cases" && key === "statuses") && url.searchParams.getAll(key).length !== 1) return error(response, 400, "PRIVATE_QUERY_DENIED");
  }
  // No ambient cookies, no server bootstrap token and no cross-origin browser use.
  const origin = request.headers.origin;
  if (origin) {
    try { if (new URL(origin).host !== request.headers.host) return error(response, 403, "PRIVATE_ORIGIN_DENIED"); }
    catch { return error(response, 403, "PRIVATE_ORIGIN_DENIED"); }
  }
  if (request.headers["sec-fetch-site"] === "cross-site") return error(response, 403, "PRIVATE_ORIGIN_DENIED");
  const authorization = request.headers.authorization;
  if (typeof authorization !== "string" || !/^Bearer [A-Za-z0-9._~-]{16,4096}$/.test(authorization)) return error(response, 401, "PRIVATE_BEARER_REQUIRED");
  const headers = { Accept: "application/json", Authorization: authorization, "X-Purpose-Code": "organization_due_diligence" };
  if (path.startsWith("/v1/workflows") || path.startsWith("/v1/workflow-operations")) headers["X-Purpose-Code"] = "private_workflow";
  if (path === "/v1/cases/from-opportunity" || path.startsWith("/v1/case-operations/") || path.endsWith("/opportunity")) headers["X-Purpose-Code"] = "public_procurement_research";
  let body;
  if (method === "POST") {
    const idempotency = request.headers["idempotency-key"];
    if (typeof idempotency !== "string" || !/^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$/.test(idempotency)) return error(response, 400, "IDEMPOTENCY_KEY_REQUIRED");
    if (!(request.headers["content-type"] || "").toLowerCase().startsWith("application/json")) return error(response, 415, "PRIVATE_JSON_REQUIRED");
    headers["Content-Type"] = "application/json"; headers["Idempotency-Key"] = idempotency;
    try {
      body = request.body === undefined ? await boundedBody(request, MAX_BODY) : Buffer.from(typeof request.body === "string" ? request.body : JSON.stringify(request.body));
      if (body.length > MAX_BODY) return error(response, 413, "PRIVATE_BODY_BOUND");
      JSON.parse(body.toString("utf8"));
    } catch (failure) { return error(response, failure.message === "BODY_BOUND" ? 413 : 400, failure.message === "BODY_BOUND" ? "PRIVATE_BODY_BOUND" : "PRIVATE_BODY_INVALID"); }
  }
  const base = upstreamBase();
  if (!base) return error(response, 503, "PRIVATE_UPSTREAM_UNCONFIGURED");
  const upstream = new URL(path, base);
  for (const [key, value] of url.searchParams) if (key !== "path") upstream.searchParams.append(key, value);
  try {
    // Exactly one attempt. An uncertain write must be reconciled with its same key.
    const result = await fetch(upstream, { method, headers, body, redirect: "error", cache: "no-store", signal: AbortSignal.timeout(20_000) });
    if (result.ok && /^\/v1\/reports\/[^/]+\/artifacts\//.test(path)) {
      const kind = path.split("/").at(-1);
      const types = { pdf: "application/pdf", html: "text/html", input_json: "application/json", evidence_json: "application/json" };
      if (!result.headers.get("content-type")?.startsWith(types[kind])) return error(response, 502, "PRIVATE_ARTIFACT_INVALID");
      const bytes = await boundedBody(result.body, kind === "pdf" ? 25_000_000 : MAX_RESPONSE);
      if (kind === "pdf" && !bytes.subarray(0, 5).equals(Buffer.from("%PDF-"))) return error(response, 502, "PRIVATE_ARTIFACT_INVALID");
      response.statusCode = 200;
      response.setHeader("Cache-Control", "no-store, private");
      response.setHeader("Content-Type", types[kind]);
      response.setHeader("X-Content-Type-Options", "nosniff");
      response.setHeader("Content-Security-Policy", "sandbox; default-src 'none'; style-src 'unsafe-inline'");
      response.setHeader("Content-Disposition", `attachment; filename="${path.split("/")[3]}-${kind}.${kind.endsWith("json") ? "json" : kind}"`);
      if (result.headers.get("etag")) response.setHeader("ETag", result.headers.get("etag"));
      response.end(bytes); return;
    }
    if (!result.headers.get("content-type")?.includes("application/json")) return error(response, 502, "PRIVATE_RESPONSE_INVALID");
    const payload = JSON.parse((await boundedBody(result.body, MAX_RESPONSE)).toString("utf8"));
    send(response, result.status, payload);
  } catch { error(response, 503, method === "POST" ? "PRIVATE_WRITE_OUTCOME_UNKNOWN" : "PRIVATE_UPSTREAM_UNAVAILABLE"); }
}
module.exports = handler;
module.exports.policy = policy;
