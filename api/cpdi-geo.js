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
const { upstreamBase, readBoundedBody } = require("./cpdi-public.js");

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
const TILE_CACHE_BYTES = 32 * 1024 * 1024;
const TILE_CACHE_ENTRIES = 2048;
const error = (code, status = 503) => Object.assign(new Error(code), { status });
const norm = text => String(text).normalize("NFD").replace(/[̀-ͯ]/g, "").toLowerCase();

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
  layers: new Set(["view"]),
  tile: new Set(["view", "layer", "revision", "z", "x", "y"]),
  selection: null,
  hexbins: null,
};

function validateParameters(params) {
  const view = params.get("view") || "catalog";
  if (!Object.hasOwn(VIEWS, view)) throw error("GEO_INVALID_QUERY", 400);
  for (const key of new Set(params.keys())) if (params.getAll(key).length !== 1) throw error("GEO_INVALID_QUERY", 400);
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
      if (key === "view" || key === "layer") continue;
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
  const meta = await manifest();
  const q = norm(params.get("q") || ""), scope = params.get("scope") || "geo";
  const topic = params.get("topic") || "all", download = params.get("download") || "all";
  const offset = Number(params.get("offset") || 0), limit = Number(params.get("limit") || 25);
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
}

function upstreamPath(view, params) {
  const layer = params.get("layer");
  if (view === "layers") return "/v1/geo/catalog";
  if (view === "tile") return `/v1/geo/layers/${layer}/tiles/${params.get("revision")}/${params.get("z")}/${params.get("x")}/${params.get("y")}`;
  const query = new URLSearchParams(params);
  query.delete("view"); query.delete("layer");
  return `/v1/geo/layers/${layer}/${view}?${query}`;
}

async function upstream(view, params, fetcher = fetch) {
  const base = upstreamBase();
  const token = (process.env.CPDI_PUBLIC_READ_BEARER || "").trim();
  if (!base || !token) throw error("GEO_LAYERS_UNAVAILABLE");
  const url = new URL(upstreamPath(view, params), base);
  let response;
  try {
    response = await fetcher(url, {
      method: "GET",
      headers: { Accept: view === "tile" ? "application/vnd.mapbox-vector-tile" : "application/json", Authorization: `Bearer ${token}`, "X-Purpose-Code": "public_geo_analytics" },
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

/* Tiles are immutable per revision, so a small shared LRU spares the core API repeated reads. */
const tileCache = new Map();
let tileCacheBytes = 0;
function remember(key, entry) {
  if (entry.body.byteLength > TILE_CACHE_BYTES / 64) return;
  tileCacheBytes -= tileCache.get(key)?.body.byteLength ?? 0;
  tileCache.delete(key);
  tileCache.set(key, entry); tileCacheBytes += entry.body.byteLength;
  // Empty tiles also consume keys and metadata; a bytes-only bound grows forever.
  while (tileCacheBytes > TILE_CACHE_BYTES || tileCache.size > TILE_CACHE_ENTRIES) {
    const [oldest, value] = tileCache.entries().next().value;
    tileCache.delete(oldest); tileCacheBytes -= value.body.byteLength;
  }
}

async function tile(params, fetcher) {
  const key = params.toString();
  const cached = tileCache.get(key);
  if (cached) { tileCache.delete(key); tileCache.set(key, cached); return cached; }
  const result = await upstream("tile", params, fetcher);
  if (result.status === 204) { const empty = { status: 204, body: Buffer.alloc(0) }; remember(key, empty); return empty; }
  const type = result.headers.get("content-type") || "", encoding = result.headers.get("content-encoding") || "";
  if (result.status !== 200 || !type.startsWith("application/vnd.mapbox-vector-tile") || encoding !== "gzip") {
    const e = error(result.status >= 400 && result.status < 500 ? "GEO_TILE_NOT_FOUND" : "GEO_RESPONSE_INVALID", result.status >= 400 && result.status < 500 ? 404 : 502);
    throw e;
  }
  // fetch() transparently decodes Content-Encoding, so the bytes may arrive as raw MVT.
  const gzipped = result.body[0] === 0x1f && result.body[1] === 0x8b ? result.body : gzipSync(result.body, { level: 6 });
  const entry = { status: 200, body: gzipped };
  remember(key, entry);
  return entry;
}

function sendJson(response, status, payload, cache = "no-store") {
  const body = Buffer.from(JSON.stringify(payload));
  response.statusCode = status;
  response.setHeader("Content-Type", "application/json; charset=utf-8");
  response.setHeader("Cache-Control", cache);
  response.setHeader("Content-Length", body.byteLength);
  response.end(body);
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
      const result = await tile(params, fetcher);
      response.statusCode = result.status;
      response.setHeader("Cache-Control", "public, max-age=31536000, immutable");
      if (result.status === 200) {
        response.setHeader("Content-Type", "application/vnd.mapbox-vector-tile");
        response.setHeader("Content-Encoding", "gzip");
        response.setHeader("Content-Length", result.body.byteLength);
      }
      response.end(request.method === "HEAD" || result.status === 204 ? undefined : result.body);
      return;
    }
    if (view === "catalog" || view === "manifest") {
      sendJson(response, 200, view === "manifest" ? await manifest() : await catalogPage(params), "public, max-age=300");
      return;
    }
    const result = await upstream(view, params, fetcher);
    if (!(result.headers.get("content-type") || "").includes("application/json")) throw error("GEO_RESPONSE_INVALID", 502);
    let payload;
    try { payload = JSON.parse(result.body.toString("utf8")); } catch { throw error("GEO_RESPONSE_INVALID", 502); }
    // Upstream error envelopes keep their status and code; nothing else is forwarded.
    if (result.status >= 400) sendJson(response, result.status, { error: { code: /^[A-Z][A-Z0-9_]{2,80}$/.test(payload?.error?.code || "") ? payload.error.code : "GEO_REQUEST_FAILED" } });
    else sendJson(response, 200, payload, view === "layers" ? "no-store" : "public, max-age=60");
  } catch (e) {
    const code = /^GEO_[A-Z_]+$/.test(e.message) ? e.message : "GEO_LAYERS_UNAVAILABLE";
    sendJson(response, e.status || 503, { error: { code } });
  }
}

module.exports = handler;
module.exports._test = {
  validateParameters, catalogPage, upstreamPath, tileCache,
  clearTileCache() { tileCache.clear(); tileCacheBytes = 0; },
  tileCacheBytes: () => tileCacheBytes,
};
