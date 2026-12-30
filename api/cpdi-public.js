"use strict";

const { isIP } = require("node:net");
const { brotliCompressSync, constants: zlibConstants, gzipSync } = require("node:zlib");

const MAX_RESPONSE_BYTES = 5_000_000;
const COMPRESS_MIN_BYTES = 512;
const PUBLIC_CACHE_CONTROL = "public, max-age=60, s-maxage=1800, stale-while-revalidate=86400, stale-if-error=86400";
const PUBLIC_CDN_CACHE_CONTROL = "public, max-age=1800, stale-while-revalidate=86400, stale-if-error=86400";

function encodeBody(request, raw) {
  const buf = Buffer.isBuffer(raw) ? raw : Buffer.from(raw);
  if (buf.byteLength < COMPRESS_MIN_BYTES) return { body: buf, encoding: null };
  const accept = String(request?.headers?.["accept-encoding"] || "").toLowerCase();
  if (!accept) return { body: buf, encoding: null };
  if (/\bbr\b/.test(accept)) {
    const compressed = brotliCompressSync(buf, {
      params: {
        [zlibConstants.BROTLI_PARAM_MODE]: zlibConstants.BROTLI_MODE_TEXT,
        [zlibConstants.BROTLI_PARAM_QUALITY]: 4,
      },
    });
    if (compressed.byteLength < buf.byteLength) return { body: compressed, encoding: "br" };
  }
  if (/\bgzip\b/.test(accept)) {
    const compressed = gzipSync(buf, { level: 5 });
    if (compressed.byteLength < buf.byteLength) return { body: compressed, encoding: "gzip" };
  }
  return { body: buf, encoding: null };
}

function isCacheablePublicPath(path) {
  return typeof path === "string" && path !== "/v1/buyer-preview" && path !== "/v1/buyer-discovery" && !path.startsWith("/v1/organizations/") && !path.startsWith("/health/");
}
const MAX_FORWARDED_FOR = 1_024;
const MAX_URL_LENGTH = 8_192;
const UPSTREAM_ATTEMPTS = 2;
const UPSTREAM_TIMEOUT_MS = 20_000;
const RETRYABLE_UPSTREAM_STATUSES = new Set([502, 503, 504, 530]);
const ASSET_ID = "[A-Za-z0-9][A-Za-z0-9._:-]{0,255}";
const ENTITY_ID = "[A-Za-z0-9][A-Za-z0-9._:-]{0,255}";
const GEOGRAPHY_ID = "[A-Za-z0-9][A-Za-z0-9._:-]{0,255}";

function safeEnvelope(code, message, retryable) {
  return {
    contract_version: "1.0",
    trace_id: "trace-public-catalog-proxy",
    error: {
      code,
      safe_message: message,
      retryable,
      field: null,
      details: {},
    },
  };
}

function sendJson(response, status, payload) {
  const body = JSON.stringify(payload);
  response.statusCode = status;
  response.setHeader("Cache-Control", "private, no-store");
  response.setHeader("CDN-Cache-Control", "no-store");
  response.setHeader("Content-Type", "application/json; charset=utf-8");
  response.setHeader("Content-Length", Buffer.byteLength(body));
  response.setHeader("X-Content-Type-Options", "nosniff");
  response.end(body);
}

async function readBoundedBody(upstream) {
  const declared = Number(upstream.headers.get("content-length"));
  if (Number.isFinite(declared) && declared > MAX_RESPONSE_BYTES) {
    await upstream.body?.cancel();
    throw new Error("PUBLIC_RESPONSE_BOUND");
  }
  if (!upstream.body) return Buffer.alloc(0);
  const reader = upstream.body.getReader();
  const chunks = [];
  let total = 0;
  let timer;
  const deadline = new Promise((_, reject) => {
    timer = setTimeout(() => {
      void reader.cancel().catch(() => {});
      reject(new Error("PUBLIC_BODY_TIMEOUT"));
    }, UPSTREAM_TIMEOUT_MS);
  });
  try {
    while (true) {
      const { value, done } = await Promise.race([reader.read(), deadline]);
      if (done) break;
      total += value.byteLength;
      if (total > MAX_RESPONSE_BYTES) {
        await reader.cancel();
        throw new Error("PUBLIC_RESPONSE_BOUND");
      }
      chunks.push(Buffer.from(value));
    }
    return Buffer.concat(chunks, total);
  } finally {
    clearTimeout(timer);
    reader.releaseLock();
  }
}

// Whom this gateway forwards for (CEN-141). Like any proxy it appends its socket
// peer to the X-Forwarded-For chain it received and passes CF-Connecting-IP on.
// It decides nothing: the API believes these headers only from in-cluster proxies,
// walks the chain from its own socket inwards and accepts CF-Connecting-IP only
// when the request entered the cluster through a tunnel connector.
function forwardingHeaders(request) {
  const peer = request?.socket?.remoteAddress;
  if (typeof peer !== "string" || !isIP(peer)) return {};
  const prior = request.headers?.["x-forwarded-for"];
  const chain = typeof prior === "string" && prior.trim() ? `${prior.trim()}, ${peer}` : peer;
  const headers = { "X-Forwarded-For": chain.length <= MAX_FORWARDED_FOR ? chain : peer };
  const visitor = request.headers?.["cf-connecting-ip"];
  if (typeof visitor === "string" && isIP(visitor)) headers["CF-Connecting-IP"] = visitor;
  return headers;
}

// A rate-limited answer keeps its delay so the browser can say when to retry.
function retryAfter(headers) {
  const value = headers?.get?.("retry-after");
  return typeof value === "string" && /^[0-9]{1,6}$/.test(value) ? value : null;
}

function routePolicy(rawPath) {
  if (typeof rawPath !== "string" || rawPath.includes("%")) return null;
  const path = rawPath;
  if (path === "/v1/survey-briefs") {
    return { path, authenticated: true, purposeCode: "public_territory_pilot",
      query: new Set(["query", "family", "limit"]) };
  }
  if (/^\/v1\/organizations\/candidates\/company-candidate-[a-f0-9]{64}\/lookup$/.test(path)) {
    return { path, authenticated: true, purposeCode: "public_organization_observation",
      query: new Set() };
  }
  // Exact directory-NIT procurement join; one closed signature-year parameter.
  if (/^\/v1\/organizations\/candidates\/company-candidate-[a-f0-9]{64}\/procurement$/.test(path)) {
    return { path, authenticated: true, purposeCode: "public_organization_observation",
      query: new Set(["year"]) };
  }
  if (path === "/v1/organizations/discover") {
    return { path, authenticated: true, purposeCode: "public_organization_observation",
      query: new Set(["query", "limit"]) };
  }
  if (path === "/v1/buyer-preview") {
    return { path, authenticated: true, purposeCode: "public_procurement_research",
      query: new Set(["stage", "term", "year"]) };
  }
  if (path === "/v1/buyer-discovery") {
    return { path, authenticated: true, purposeCode: "public_procurement_research",
      query: new Set(["stage", "term", "year", "department", "limit", "buyer_channel", "order", "window_start", "page", "revision"]) };
  }
  // Reviewed answerability metadata only; private industry declarations never reach it.
  if (path === "/v1/market-answerability") {
    return { path, authenticated: true, purposeCode: "public_procurement_research", query: new Set() };
  }
  if (/^\/v1\/surveys(?:\/(?:[0-9]{1,8}|publication-[a-f0-9]{24})(?:\/indicators)?)?$/.test(path)) {
    return { path, authenticated: true, purposeCode: "public_territory_pilot",
      query: new Set(path === "/v1/surveys" ? ["query", "family", "offset", "limit"] :
        ["query", "offset", "limit"]) };
  }
  if (path === "/v1/organizations/lookup" || path === "/v1/organizations/screening") {
    return { path, authenticated: true, purposeCode: "public_organization_observation",
      query: new Set(path.endsWith("lookup") ? ["kind", "value"] : ["name"]) };
  }
  if (["/v1/ontology", "/v1/ontology/datasets", "/v1/ontology/resources"].includes(path)) {
    return { path, authenticated: true, purposeCode: "public_catalog_pilot",
      query: new Set(path.endsWith("datasets") ? ["query", "status", "offset", "limit"] : path.endsWith("resources") ? ["query", "kind", "access_status", "offset", "limit"] : []) };
  }
  if (/^\/v1\/decisions(?:\/(?:crop-supply|tourism-register|public-contracts|procurement-methods|procurement-sectors))?$/.test(path)) {
    return { path, authenticated: true, purposeCode: "public_territory_pilot",
      query: new Set(path === "/v1/decisions" ? [] : ["department", "year"]) };
  }
  if (["/health/live", "/health/startup", "/health/ready"].includes(path)) {
    return { path, authenticated: false, purposeCode: "public_health", query: new Set() };
  }
  if (path === "/v1/catalog/assets") {
    return {
      path,
      authenticated: true,
      purposeCode: "public_catalog_pilot",
      query: new Set([
        "query",
        "resource_kinds",
        "source_system_ids",
        "access_classes",
        "statuses",
        "limit",
        "cursor",
      ]),
    };
  }
  if (path === "/v1/catalog/coverage") {
    return {
      path,
      authenticated: true,
      purposeCode: "public_catalog_pilot",
      query: new Set(["source_system_ids", "scan_run_id"]),
    };
  }
  if (new RegExp(`^/v1/catalog/assets/${ASSET_ID}/revisions$`).test(path)) {
    return {
      path,
      authenticated: true,
      purposeCode: "public_catalog_pilot",
      query: new Set(["limit", "cursor"]),
    };
  }
  if (new RegExp(`^/v1/catalog/assets/${ASSET_ID}$`).test(path)) {
    return {
      path,
      authenticated: true,
      purposeCode: "public_catalog_pilot",
      query: new Set(["include_quality", "as_of"]),
    };
  }
  if (path === "/v1/entities") {
    return {
      path,
      authenticated: true,
      purposeCode: "public_company_demo",
      query: new Set([
        "query",
        "entity_types",
        "identifier_scheme",
        "statuses",
        "limit",
        "cursor",
      ]),
    };
  }
  if (new RegExp(`^/v1/entities/${ENTITY_ID}/relationships$`).test(path)) {
    return {
      path,
      authenticated: true,
      purposeCode: "public_company_demo",
      query: new Set([
        "direction",
        "relationship_types",
        "as_of",
        "limit",
        "cursor",
      ]),
    };
  }
  if (new RegExp(`^/v1/entities/${ENTITY_ID}$`).test(path)) {
    return {
      path,
      authenticated: true,
      purposeCode: "public_company_demo",
      query: new Set(),
    };
  }
  if (path === "/v1/geographies") {
    return {
      path,
      authenticated: true,
      purposeCode: "public_territory_pilot",
      query: new Set([
        "query",
        "schemes",
        "levels",
        "parent_geography_id",
        "reference_date",
        "limit",
        "cursor",
      ]),
    };
  }
  if (new RegExp(`^/v1/geographies/${GEOGRAPHY_ID}/profile$`).test(path)) {
    return {
      path,
      authenticated: true,
      purposeCode: "public_territory_pilot",
      query: new Set(["as_of"]),
    };
  }
  // Public workspace search groups only; the private case group is never proxied here.
  if (path === "/v1/search/public") {
    return { path, authenticated: true, purposeCode: "public_workspace_search", query: new Set(["query"]) };
  }
  return null;
}

function upstreamBase() {
  const value = (process.env.CPDI_UPSTREAM_API_BASE_URL || "").trim();
  let parsed;
  try {
    parsed = new URL(value);
  } catch {
    return null;
  }
  const privateClusterHttp =
    process.env.CPDI_ALLOW_CLUSTER_HTTP_UPSTREAM === "true" &&
    parsed.protocol === "http:" &&
    parsed.hostname === "api.cpdi.svc.cluster.local" &&
    parsed.port === "8000";
  const localLoopbackHttp =
    process.env.CPDI_ALLOW_LOCAL_HTTP_UPSTREAM === "true" &&
    parsed.protocol === "http:" &&
    (parsed.hostname === "127.0.0.1" || parsed.hostname === "localhost") &&
    /^[1-9][0-9]{0,4}$/.test(parsed.port) &&
    Number(parsed.port) <= 65535;
  if (
    (parsed.protocol !== "https:" && !privateClusterHttp && !localLoopbackHttp) ||
    parsed.username ||
    parsed.password ||
    parsed.pathname !== "/" ||
    parsed.search ||
    parsed.hash
  ) {
    return null;
  }
  return parsed;
}

async function fetchUpstream(upstreamUrl, headers) {
  const decisionRead = /^\/v1\/(?:decisions|organizations)\//.test(new URL(upstreamUrl).pathname) || new URL(upstreamUrl).pathname === "/v1/buyer-discovery";
  const attempts = decisionRead ? 1 : UPSTREAM_ATTEMPTS;
  const timeoutMs = new URL(upstreamUrl).pathname === "/v1/organizations/screening" ? 105_000 : decisionRead ? 50_000 : UPSTREAM_TIMEOUT_MS;
  let lastError;
  for (let attempt = 1; attempt <= attempts; attempt += 1) {
    try {
      const upstream = await fetch(upstreamUrl, {
        method: "GET",
        headers,
        redirect: "error",
        cache: "no-store",
        signal: AbortSignal.timeout(timeoutMs),
      });
      if (!RETRYABLE_UPSTREAM_STATUSES.has(upstream.status) || attempt === attempts) {
        return upstream;
      }
      if (upstream.body) await upstream.body.cancel();
    } catch (error) {
      lastError = error;
      if (attempt === attempts) throw error;
    }
  }
  throw lastError || new Error("PUBLIC_READ_UPSTREAM_UNAVAILABLE");
}

// Admit public searches before starting their upstream deadline. Tickets are
// single-use, short-lived and bound to the exact public scope. No private
// request, credential, result or live socket is kept while waiting in line.
const { randomUUID } = require("node:crypto");
const buyerQueue = new Map();
const MAX_QUEUED_SEARCHES = 768;
const SEARCH_SLOTS = 2;
const LEASE_MS = 150_000;
let activeSearches = 0;

function expireBuyers(now) {
  for (const [key, item] of buyerQueue) {
    if (item.expires <= now || item.deadline <= now) buyerQueue.delete(key);
  }
}
setInterval(() => expireBuyers(Date.now()), 30_000).unref();

async function admitBuyer(request, response, url) {
  const now = Date.now();
  expireBuyers(now);
  const key = request.headers["x-traza-queue"];
  const scope = url.search;
  let item = key === undefined ? null : buyerQueue.get(key);
  if (key !== undefined && (!item || item.scope !== scope)) {
    sendJson(response, 410, safeEnvelope("BUYER_QUEUE_EXPIRED", "La consulta venció.", true));
    return false;
  }
  if (request.headers["x-traza-cancel"] === "1") {
    if (item) buyerQueue.delete(key);
    sendJson(response, 200, { cancelled: true });
    return false;
  }
  if (!item && buyerQueue.size >= MAX_QUEUED_SEARCHES) {
    response.setHeader("Retry-After", "60");
    sendJson(response, 429, safeEnvelope("BUYER_QUEUE_FULL", "La cola está llena.", true));
    return false;
  }
  if (!item) {
    item = { ticket: randomUUID(), scope, deadline: now + 75 * 60_000 };
    buyerQueue.set(item.ticket, item);
  }
  item.expires = now + LEASE_MS;
  let ahead = 0;
  for (const other of buyerQueue.values()) {
    if (other === item) break;
    ahead++;
  }
  // At the head of the line, wake a waiting browser as soon as a
  // slot opens. Farther back, return a ticket without holding a connection.
  if (key && ahead < 6 && ahead + activeSearches >= SEARCH_SLOTS && !item.wake) {
    await new Promise(resolve => {
      const wake = () => {
        clearTimeout(timer);
        response.off("close", wake);
        delete item.wake;
        resolve();
      };
      const timer = setTimeout(wake, 10_000);
      item.wake = wake;
      response.once("close", wake);
    });
    if (response.destroyed) return false;
    if (!buyerQueue.has(key)) {
      sendJson(response, 410, safeEnvelope("BUYER_QUEUE_EXPIRED", "La consulta venció.", true));
      return false;
    }
    ahead = 0;
    for (const other of buyerQueue.values()) {
      if (other === item) break;
      ahead++;
    }
  }
  if (ahead + activeSearches < SEARCH_SLOTS) {
    buyerQueue.delete(item.ticket);
    activeSearches++;
    return true;
  }
  const delay = Math.min(45, Math.max(1, Math.floor(ahead * 0.8)));
  response.setHeader("Retry-After", String(delay));
  sendJson(response, 202, {
    ticket: item.ticket, ahead: ahead + activeSearches, retrySeconds: delay,
  });
  return false;
}

// The local preview has its own small pool. Its work never waits behind SECOP.
let activePreviews = 0;
const previewQueue = [];
async function deliverPreview(request, response, upstreamUrl, headers, policy) {
  if (activePreviews >= 8) {
    if (previewQueue.length >= 768) {
      response.setHeader("Retry-After", "10");
      return sendJson(response, 429, safeEnvelope("INDEX_BUSY", "Intenta de nuevo.", true));
    }
    await new Promise(resolve => previewQueue.push(resolve));
  } else activePreviews++;
  try {
    if (!response.destroyed) await deliver(request, response, upstreamUrl, headers, policy);
  } finally {
    const next = previewQueue.shift();
    if (next) next();
    else activePreviews--;
  }
}

async function handler(request, response) {
  if (request.method !== "GET") {
    response.setHeader("Allow", "GET");
    sendJson(response, 405, safeEnvelope("METHOD_NOT_ALLOWED", "Only GET is allowed.", false));
    return;
  }
  const incoming = new URL(request.url || "/", "https://cpdi-public.invalid");
  if (incoming.toString().length > MAX_URL_LENGTH) {
    sendJson(response, 414, safeEnvelope("REQUEST_URI_TOO_LONG", "The request URI is too long.", false));
    return;
  }
  const rawPath = incoming.searchParams.get("path") || "";
  if (incoming.searchParams.getAll("path").length > 1) {
    sendJson(response, 400, safeEnvelope("QUERY_PARAMETER_NOT_ALLOWED", "Repeated route parameters are not allowed.", false));
    return;
  }
  incoming.searchParams.delete("path");
  const policy = routePolicy(rawPath);
  if (!policy) {
    sendJson(response, 404, safeEnvelope("PUBLIC_ROUTE_NOT_FOUND", "This route is not public.", false));
    return;
  }
  for (const key of incoming.searchParams.keys()) {
    if (!policy.query.has(key) || (policy.path.startsWith("/v1/buyer-") && incoming.searchParams.getAll(key).length !== 1)) {
      sendJson(response, 400, safeEnvelope("QUERY_PARAMETER_NOT_ALLOWED", "A query parameter is not allowed.", false));
      return;
    }
  }
  const base = upstreamBase();
  const token = (process.env.CPDI_PUBLIC_READ_BEARER || "").trim();
  if (!base || (policy.authenticated && !token)) {
    sendJson(response, 503, safeEnvelope("PUBLIC_READ_SESSION_UNAVAILABLE", "The public data session is temporarily unavailable.", true));
    return;
  }
  const upstreamUrl = new URL(policy.path, base);
  for (const [key, value] of incoming.searchParams.entries()) {
    upstreamUrl.searchParams.append(key, value);
  }
  const headers = new Headers({ Accept: "application/json", "X-Purpose-Code": policy.purposeCode, ...forwardingHeaders(request) });
  if (policy.authenticated) headers.set("Authorization", `Bearer ${token}`);
  if (policy.path === "/v1/buyer-preview") {
    return deliverPreview(request, response, upstreamUrl, headers, policy);
  }
  const isBuyerDiscovery = policy.path === "/v1/buyer-discovery";
  const asyncBuyer = isBuyerDiscovery &&
    (request.headers?.prefer === "respond-async" || request.headers?.["x-traza-queue"] !== undefined);
  let acquiredSlot = false;
  if (asyncBuyer) {
    if (!(await admitBuyer(request, response, upstreamUrl))) return;
    acquiredSlot = true;
  } else if (isBuyerDiscovery) {
    expireBuyers(Date.now());
    if (activeSearches + buyerQueue.size >= SEARCH_SLOTS) {
      const delay = Math.min(45, Math.max(1, Math.floor(Math.max(1, buyerQueue.size) * 0.8)));
      response.setHeader("Retry-After", String(delay));
      sendJson(response, 429, safeEnvelope("BUYER_QUEUE_FULL", "La búsqueda pública está ocupada. Envía Prefer: respond-async o intenta de nuevo.", true));
      return;
    }
    activeSearches++;
    acquiredSlot = true;
  }
  try {
    await deliver(request, response, upstreamUrl, headers, policy);
  } finally {
    if (acquiredSlot) {
      activeSearches--;
      for (const item of buyerQueue.values()) {
        if (item.wake) { item.wake(); break; }
      }
    }
  }
}

async function deliver(request, response, upstreamUrl, headers, policy) {
  let upstream;
  try {
    upstream = await fetchUpstream(upstreamUrl, headers);
  } catch {
    sendJson(response, 503, safeEnvelope("PUBLIC_READ_UPSTREAM_UNAVAILABLE", "The public data service is temporarily unavailable.", true));
    return;
  }
  if (policy.authenticated && [401, 403].includes(upstream.status)) {
    sendJson(response, 503, safeEnvelope("PUBLIC_READ_SESSION_UNAVAILABLE", "The public data session is temporarily unavailable.", true));
    return;
  }
  const contentType = upstream.headers.get("content-type") || "";
  if (!contentType.toLowerCase().includes("application/json")) {
    await upstream.body?.cancel().catch(() => {});
    sendJson(response, 502, safeEnvelope("PUBLIC_READ_RESPONSE_INVALID", "The public data service returned an invalid response.", true));
    return;
  }
  let body;
  try {
    body = await readBoundedBody(upstream);
  } catch {
    sendJson(response, 502, safeEnvelope("PUBLIC_READ_RESPONSE_INVALID", "The public data service returned an invalid response.", true));
    return;
  }
  response.statusCode = upstream.status;
  const cacheable = upstream.status === 200 && isCacheablePublicPath(policy.path);
  response.setHeader("Cache-Control", cacheable ? PUBLIC_CACHE_CONTROL : "private, no-store");
  response.setHeader("CDN-Cache-Control", cacheable ? PUBLIC_CDN_CACHE_CONTROL : "no-store");
  response.setHeader("Content-Type", contentType);
  response.setHeader("X-Content-Type-Options", "nosniff");
  response.setHeader("Vary", "Accept-Encoding");
  for (const name of ["etag", "x-request-id", "x-trace-id"]) {
    const value = upstream.headers.get(name);
    if (value) response.setHeader(name, value);
  }
  if (upstream.status === 429 && retryAfter(upstream.headers)) response.setHeader("Retry-After", retryAfter(upstream.headers));
  const encoded = encodeBody(request, body);
  if (encoded.encoding) response.setHeader("Content-Encoding", encoded.encoding);
  response.setHeader("Content-Length", encoded.body.byteLength);
  response.end(encoded.body);
}

module.exports = handler;
module.exports.fetchUpstream = fetchUpstream;
module.exports.routePolicy = routePolicy;
module.exports.upstreamBase = upstreamBase;
module.exports.readBoundedBody = readBoundedBody;
module.exports.forwardingHeaders = forwardingHeaders;
module.exports.retryAfter = retryAfter;
module.exports.encodeBody = encodeBody;
module.exports.isCacheablePublicPath = isCacheablePublicPath;
module.exports.PUBLIC_CACHE_CONTROL = PUBLIC_CACHE_CONTROL;
