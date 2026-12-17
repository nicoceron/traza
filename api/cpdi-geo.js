/* Geo Analytics gateway.
 *
 * - view=catalog|manifest: the hash-verified review inventory shipped with the web image.
 * - view=layers|tile|selection|hexbins: read-only proxies to the core API's retained city
 *   layers. Callers never choose a host or path; every parameter is allowlisted and bounded.
 */
const { createReadStream } = require("node:fs");
const { readFile } = require("node:fs/promises");
const { resolve } = require("node:path");
const { createGunzip, gzipSync } = require("node:zlib");
const { createInterface } = require("node:readline");
const { createHash } = require("node:crypto");
const { upstreamBase, readBoundedBody, forwardingHeaders, retryAfter, encodeBody } = require("./cpdi-public.js");

const root = resolve(__dirname, "../releases/native_stack_r1/data/geo-analytics");
const LAYER = /^[a-z][a-z0-9-]{2,63}$/;
const REVISION = /^[0-9]{8}T[0-9]{6}Z-[a-f0-9]{12}$/;
const FILTER_NAME = /^[a-z][a-z0-9_]{0,62}$/;
const FILTER_VALUE = /^[A-Za-z0-9 ._:,-]{1,400}$/;
const INTEGER = /^(0|[1-9][0-9]{0,6})$/;
const NUMBER = /^-?[0-9]{1,5}(\.[0-9]{1,8})?$/;
const UPSTREAM_TIMEOUT_MS = 20_000;
// The core permits a 20 s analytical-slot wait before executing the query.
const ANALYTICS_TIMEOUT_MS = 60_000;
const error = (code, status = 503) => Object.assign(new Error(code), { status });
const norm = text => String(text).normalize("NFD").replace(/[̀-ͯ]/g, "").toLowerCase();

const PUBLIC_GEO_CACHE_CONTROL = "public, max-age=60, s-maxage=1800, stale-while-revalidate=86400, stale-if-error=86400";
const PUBLIC_GEO_CDN_CACHE_CONTROL = "public, max-age=1800, stale-while-revalidate=86400, stale-if-error=86400";
const CATALOG_PAGE_CACHE_MAX = 64;
const catalogPageCache = new Map();

let manifestPromise;
async function manifest() {
  if (!manifestPromise) manifestPromise = (async () => {
    const meta = JSON.parse(await readFile(resolve(root, "manifest.json"), "utf8"));
    const hash = createHash("sha256");
    for await (const bytes of createReadStream(resolve(root, "catalog.jsonl.gz"))) hash.update(bytes);
    if (hash.digest("hex") !== meta.catalog_sha256) throw error("GEO_CATALOG_INTEGRITY");
    return meta;
  })().catch(e => { manifestPromise = undefined; throw e; });
  return manifestPromise;
}

const VIEWS = {
  catalog: new Set(["view", "q", "topic", "scope", "download", "offset", "limit"]),
  manifest: new Set(["view"]),
  layers: new Set(["view", "delivery"]),
  tile: new Set(["view", "layer", "revision", "z", "x", "y", "delivery"]),
  selection: null,
  hexbins: null,
};

function validateParameters(params) {
  const view = params.get("view") || "catalog";
  if (!Object.hasOwn(VIEWS, view)) throw error("GEO_INVALID_QUERY", 400);
  for (const key of new Set(params.keys())) if (params.getAll(key).length !== 1) throw error("GEO_INVALID_QUERY", 400);
  if (params.has("delivery") && (!["layers", "tile", "selection", "hexbins"].includes(view) || params.get("delivery") !== "2")) throw error("GEO_INVALID_QUERY", 400);
  const fixed = VIEWS[view];
  if (fixed) for (const key of params.keys()) if (!fixed.has(key)) throw error("GEO_INVALID_QUERY", 400);
  if (view === "catalog") {
    if ((params.get("q") || "").length > 160) throw error("GEO_INVALID_QUERY", 400);
    for (const [key, choices] of Object.entries({ topic: ["all", "urban", "mobility", "environment", "hazards", "land", "access"], scope: ["geo", "all"], download: ["all", "downloaded", "not_downloaded", "unconfirmed"] })) {
      if (params.has(key) && !choices.includes(params.get(key))) throw error("GEO_INVALID_QUERY", 400);
    }
    for (const [key, max] of [["offset", 200000], ["limit", 40]]) {
      if (params.has(key) && (!INTEGER.test(params.get(key)) || Number(params.get(key)) > max || (key === "limit" && Number(params.get(key)) < 1))) throw error("GEO_INVALID_QUERY", 400);
    }
  }
  if (view === "tile") {
    if (!LAYER.test(params.get("layer") || "") || !REVISION.test(params.get("revision") || "")) throw error("GEO_INVALID_QUERY", 400);
    for (const key of ["z", "x", "y"]) if (!INTEGER.test(params.get(key) || "")) throw error("GEO_INVALID_QUERY", 400);
    if (Number(params.get("z")) > 20) throw error("GEO_INVALID_QUERY", 400);
  }
  if (view === "selection" || view === "hexbins") {
    if (!LAYER.test(params.get("layer") || "")) throw error("GEO_INVALID_QUERY", 400);
    const numeric = new Set(["lon", "lat", "radius_m", "west", "south", "east", "north", "resolution"]);
    for (const [key, value] of params.entries()) {
      if (key === "view" || key === "layer" || key === "delivery") continue;
      if (key === "revision") {
        if (!REVISION.test(value)) throw error("GEO_INVALID_QUERY", 400);
        continue;
      }
      if (numeric.has(key) ? !NUMBER.test(value) : !FILTER_NAME.test(key) || !FILTER_VALUE.test(value)) throw error("GEO_INVALID_QUERY", 400);
    }
    if ([...params.keys()].length > 24) throw error("GEO_INVALID_QUERY", 400);
  }
  return view;
}

async function catalogPage(params) {
  const q = norm(params.get("q") || ""), scope = params.get("scope") || "geo";
  const topic = params.get("topic") || "all", download = params.get("download") || "all";
  const offset = Number(params.get("offset") || 0), limit = Number(params.get("limit") || 25);
  const cacheKey = `${scope}\0${topic}\0${download}\0${offset}\0${limit}\0${q}`;
  const cached = catalogPageCache.get(cacheKey);
  if (cached) {
    catalogPageCache.delete(cacheKey);
    catalogPageCache.set(cacheKey, cached);
    return cached;
  }
  const pending = (async () => {
    const meta = await manifest();
    const items = [];
    let total = 0;
    const input = createReadStream(resolve(root, "catalog.jsonl.gz"));
    const unzip = input.pipe(createGunzip());
    input.on("error", e => unzip.destroy(e));
    const lines = createInterface({ input: unzip, crlfDelay: Infinity });
    try {
      for await (const line of lines) {
        const row = JSON.parse(line);
        if (scope === "geo" && !row.geo_candidate) continue;
        if (topic !== "all" && !row.topics.includes(topic)) continue;
        if (download !== "all" && row.download !== download) continue;
        if (q && !norm(`${row.title} ${row.id} ${row.publisher} ${row.fields.join(" ")}`).includes(q)) continue;
        if (total >= offset && items.length < limit) items.push(row);
        total++;
      }
    } finally { lines.close(); input.destroy(); unzip.destroy(); }
    return { items, total, offset, next_offset: offset + items.length < total ? offset + items.length : null, manifest: meta };
  })().catch(e => {
    catalogPageCache.delete(cacheKey);
    throw e;
  });
  if (catalogPageCache.size >= CATALOG_PAGE_CACHE_MAX) {
    const oldest = catalogPageCache.keys().next().value;
    if (oldest !== undefined) catalogPageCache.delete(oldest);
  }
  catalogPageCache.set(cacheKey, pending);
  return pending;
}

function upstreamPath(view, params) {
  const layer = params.get("layer");
  if (view === "layers") return "/v1/geo/catalog";
  if (view === "tile") return `/v1/geo/layers/${layer}/tiles/${params.get("revision")}/${params.get("z")}/${params.get("x")}/${params.get("y")}`;
  const query = new URLSearchParams(params);
  query.delete("view"); query.delete("layer"); query.delete("delivery");
  return `/v1/geo/layers/${layer}/${view}?${query}`;
}

async function upstream(view, params, fetcher = fetch, forwarding = {}) {
  const base = upstreamBase();
  const token = (process.env.CPDI_PUBLIC_READ_BEARER || "").trim();
  if (!base || !token) throw error("GEO_LAYERS_UNAVAILABLE");
  const url = new URL(upstreamPath(view, params), base);
  let response;
  try {
    response = await fetcher(url, {
      method: "GET",
      headers: { Accept: view === "tile" ? "application/vnd.mapbox-vector-tile" : "application/json", Authorization: `Bearer ${token}`, "X-Purpose-Code": "public_geo_analytics", ...forwarding },
      redirect: "error",
      cache: "no-store",
      signal: AbortSignal.timeout(view === "selection" || view === "hexbins" ? ANALYTICS_TIMEOUT_MS : UPSTREAM_TIMEOUT_MS),
    });
  } catch {
    throw error("GEO_LAYERS_UNAVAILABLE");
  }
  if ([401, 403].includes(response.status)) { await response.body?.cancel().catch(() => {}); throw error("GEO_LAYERS_UNAVAILABLE"); }
  let body;
  try { body = await readBoundedBody(response); } catch { throw error("GEO_RESPONSE_INVALID", 502); }
  return { status: response.status, headers: response.headers, body };
}

/* Retained bytes do not cache serving permission; every request reaches the API. */
async function tile(params, fetcher, forwarding) {
  const result = await upstream("tile", params, fetcher, forwarding);
  if (result.status === 204) return { status: 204, body: Buffer.alloc(0) };
  if (result.status === 429) throw Object.assign(error("RATE_LIMITED", 429), { retryAfter: retryAfter(result.headers) });
  if (result.status >= 400) {
    let payload;
    try { payload = JSON.parse(result.body.toString("utf8")); } catch { throw error("GEO_RESPONSE_INVALID", 502); }
    const code = payload?.error?.code;
    throw error(/^(?:GEO_[A-Z_]+|CAPABILITY_(?:QUARANTINED|WITHDRAWN|MEANING_BLOCKED|STATE_UNAVAILABLE))$/.test(code || "") ? code : "GEO_REQUEST_FAILED", result.status);
  }
  const type = result.headers.get("content-type") || "", encoding = result.headers.get("content-encoding") || "";
  if (result.status !== 200 || !type.startsWith("application/vnd.mapbox-vector-tile") || encoding !== "gzip") {
    const e = error(result.status >= 400 && result.status < 500 ? "GEO_TILE_NOT_FOUND" : "GEO_RESPONSE_INVALID", result.status >= 400 && result.status < 500 ? 404 : 502);
    throw e;
  }
  // fetch() transparently decodes Content-Encoding, so the bytes may arrive as raw MVT.
  const gzipped = result.body[0] === 0x1f && result.body[1] === 0x8b ? result.body : gzipSync(result.body, { level: 6 });
  const entry = { status: 200, body: gzipped };
  return entry;
}

function sendJson(response, status, payload, cache = "private, no-store", request = null, cdnCache = "no-store") {
  const encoded = encodeBody(request, Buffer.from(JSON.stringify(payload)));
  response.statusCode = status;
  response.setHeader("Content-Type", "application/json; charset=utf-8");
  response.setHeader("Cache-Control", cache);
  response.setHeader("CDN-Cache-Control", cdnCache);
  if (encoded.encoding) {
    response.setHeader("Content-Encoding", encoded.encoding);
    response.setHeader("Vary", "Accept-Encoding");
  }
  response.setHeader("Content-Length", encoded.body.byteLength);
  response.end(request?.method === "HEAD" ? undefined : encoded.body);
}

async function handler(request, response, fetcher = fetch) {
  response.setHeader("X-Content-Type-Options", "nosniff");
  if (request.method !== "GET" && request.method !== "HEAD") {
    response.statusCode = 405; response.setHeader("Allow", "GET, HEAD"); response.end(); return;
  }
  try {
    const params = new URL(request.url, "http://cpdi.local").searchParams;
    const view = validateParameters(params);
    if (view === "tile") {
      const result = await tile(params, fetcher, forwardingHeaders(request));
      response.statusCode = result.status;
      response.setHeader("Cache-Control", "no-store");
      if (result.status === 200) {
        response.setHeader("Content-Type", "application/vnd.mapbox-vector-tile");
        response.setHeader("Content-Encoding", "gzip");
        response.setHeader("Content-Length", result.body.byteLength);
      }
      response.end(request.method === "HEAD" || result.status === 204 ? undefined : result.body);
      return;
    }
    if (view === "catalog" || view === "manifest") {
      sendJson(
        response,
        200,
        view === "manifest" ? await manifest() : await catalogPage(params),
        PUBLIC_GEO_CACHE_CONTROL,
        request,
        PUBLIC_GEO_CDN_CACHE_CONTROL,
      );
      return;
    }
    const result = await upstream(view, params, fetcher, forwardingHeaders(request));
    if (result.status === 429 && retryAfter(result.headers)) response.setHeader("Retry-After", retryAfter(result.headers));
    if (!(result.headers.get("content-type") || "").includes("application/json")) throw error("GEO_RESPONSE_INVALID", 502);
    let payload;
    try { payload = JSON.parse(result.body.toString("utf8")); } catch { throw error("GEO_RESPONSE_INVALID", 502); }
    // Upstream error envelopes keep their status and code; nothing else is forwarded.
    if (result.status >= 400) sendJson(response, result.status, { error: { code: /^[A-Z][A-Z0-9_]{2,80}$/.test(payload?.error?.code || "") ? payload.error.code : "GEO_REQUEST_FAILED" } }, "no-store", request);
    else sendJson(response, 200, payload, "no-store", request);
  } catch (e) {
    if (e.retryAfter) response.setHeader("Retry-After", e.retryAfter);
    const code = /^(?:GEO_[A-Z_]+|RATE_LIMITED|CAPABILITY_(?:QUARANTINED|WITHDRAWN|MEANING_BLOCKED|STATE_UNAVAILABLE))$/.test(e.message) ? e.message : "GEO_LAYERS_UNAVAILABLE";
    sendJson(response, e.status || 503, { error: { code } });
  }
}

module.exports = handler;
module.exports._test = { validateParameters, catalogPage, upstreamPath };
