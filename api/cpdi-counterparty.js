"use strict";

// Minimal same-origin gateway for the external counterparty portal. It forwards only
// the request-capability cookie to seven exact portal routes. It never forwards a
// bearer token or customer session, and no workspace route is reachable through it.
const { upstreamBase, forwardingHeaders, retryAfter } = require("./cpdi-public.js");
const MAX_JSON = 64_000, MAX_UPLOAD = 10 * 1024 * 1024 + 64 * 1024, MAX_RESPONSE = 1_000_000;
const DOCUMENT = "document_[A-Za-z0-9-]{1,80}";
const MULTIPART = /^multipart\/form-data; ?boundary=([0-9A-Za-z'()+_,./:=?-]{1,70})$/;
const COOKIE = /^__Host-cpdi-submit=[A-Za-z0-9_-]{40,128}$/;

function route(path, method) {
  if (path === "/v1/submissions/exchange" && method === "POST") return "exchange";
  if (path === "/v1/submissions/current" && method === "GET") return "read";
  if (["/v1/submissions/current/draft", "/v1/submissions/current/submit"].includes(path) && method === "POST") return "write";
  if (path === "/v1/submissions/current/documents" && method === "POST") return "upload";
  if (new RegExp(`^/v1/submissions/current/documents/${DOCUMENT}/remove$`).test(path) && method === "POST") return "write";
  if (path === "/v1/submissions/current/close" && method === "POST") return "close";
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
async function bounded(stream, limit) {
  const chunks = []; let length = 0;
  for await (const chunk of stream) {
    const bytes = Buffer.from(chunk); length += bytes.length;
    if (length > limit) throw new Error("BODY_BOUND");
    chunks.push(bytes);
  }
  return Buffer.concat(chunks);
}
async function handler(request, response) {
  response.setHeader("Referrer-Policy", "no-referrer");
  const url = new URL(request.url, "http://counterparty-gateway.invalid");
  const paths = url.searchParams.getAll("path");
  const path = paths[0], method = request.method;
  const kind = paths.length === 1 ? route(path, method) : null;
  if (!kind || [...url.searchParams.keys()].some(key => key !== "path")) return error(response, 403, "PORTAL_ROUTE_DENIED");
  const origin = request.headers.origin;
  if (origin) {
    try { if (new URL(origin).host !== request.headers.host) return error(response, 403, "PORTAL_ORIGIN_DENIED"); }
    catch { return error(response, 403, "PORTAL_ORIGIN_DENIED"); }
  }
  if (request.headers["sec-fetch-site"] === "cross-site") return error(response, 403, "PORTAL_ORIGIN_DENIED");
  if (request.headers.authorization !== undefined) return error(response, 400, "PORTAL_CREDENTIAL_DENIED");
  const cookie = String(request.headers.cookie || "").split(";").map(value => value.trim()).find(value => COOKIE.test(value));
  if (kind !== "exchange" && !cookie) return error(response, 401, "PORTAL_SESSION_REQUIRED");
  const headers = { Accept: "application/json", "X-Purpose-Code": "kyb_counterparty_capability", ...forwardingHeaders(request) };
  if (cookie && kind !== "exchange") headers.Cookie = cookie;
  let body;
  if (method === "POST") {
    if (!origin) return error(response, 403, "PORTAL_ORIGIN_REQUIRED");
    headers.Origin = origin;
    const idempotency = request.headers["idempotency-key"];
    if (["write", "upload"].includes(kind)) {
      if (typeof idempotency !== "string" || !/^[A-Za-z0-9][A-Za-z0-9._:-]{7,127}$/.test(idempotency)) return error(response, 400, "IDEMPOTENCY_KEY_REQUIRED");
      headers["Idempotency-Key"] = idempotency;
    }
    const type = request.headers["content-type"] || "";
    if (kind === "upload" ? !MULTIPART.test(type) : !type.toLowerCase().startsWith("application/json")) return error(response, 415, "PORTAL_CONTENT_TYPE_DENIED");
    headers["Content-Type"] = kind === "upload" ? type : "application/json";
    try {
      const limit = kind === "upload" ? MAX_UPLOAD : MAX_JSON;
      body = request.body === undefined ? await bounded(request, limit) : Buffer.from(typeof request.body === "string" || Buffer.isBuffer(request.body) ? request.body : JSON.stringify(request.body));
      if (body.length > limit) return error(response, 413, "PORTAL_BODY_BOUND");
      if (kind !== "upload") JSON.parse(body.toString("utf8"));
    } catch (failure) { return error(response, failure.message === "BODY_BOUND" ? 413 : 400, failure.message === "BODY_BOUND" ? "PORTAL_BODY_BOUND" : "PORTAL_BODY_INVALID"); }
  }
  const base = upstreamBase();
  if (!base) return error(response, 503, "PORTAL_UPSTREAM_UNCONFIGURED");
  try {
    // Exactly one attempt; the portal reconciles uncertain writes with its same key.
    const result = await fetch(new URL(path, base), { method, headers, body, redirect: "manual", cache: "no-store", signal: AbortSignal.timeout(kind === "upload" ? 60_000 : 20_000) });
    if (method === "POST" && result.ok) await require("./checkpoint.js")();
    if (result.status === 429 && retryAfter(result.headers)) response.setHeader("Retry-After", retryAfter(result.headers));
    const setCookies = result.headers.getSetCookie().filter(value => /^__Host-cpdi-submit=/.test(value));
    if (setCookies.length) response.setHeader("Set-Cookie", setCookies);
    if (!result.headers.get("content-type")?.includes("application/json")) return error(response, 502, "PORTAL_RESPONSE_INVALID");
    send(response, result.status, JSON.parse((await bounded(result.body, MAX_RESPONSE)).toString("utf8")));
  } catch { error(response, 503, method === "POST" ? "PORTAL_WRITE_OUTCOME_UNKNOWN" : "PORTAL_UPSTREAM_UNAVAILABLE"); }
}
module.exports = handler;
module.exports.route = route;
