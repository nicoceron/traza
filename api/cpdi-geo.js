/* Public, read-only geospatial adapters. URLs/fields are fixed here, never supplied by callers. */
const { createReadStream } = require("node:fs");
const { readFile } = require("node:fs/promises");
const { resolve } = require("node:path");
const { createGunzip } = require("node:zlib");
const { createInterface } = require("node:readline");
const { createHash } = require("node:crypto");
const root = resolve(__dirname, "../releases/native_stack_r1/data/geo-analytics");
const fields = ["TP27_PERSO", "TP16_HOG", "TP32_1_SEX", "TP32_2_SEX", ...Array.from({ length: 9 }, (_, i) => `TP34_${i + 1}_EDA`), ...Array.from({ length: 6 }, (_, i) => `TP14_${i + 1}_TIP`)];
const layers = {
  buildings: { url: "https://serviciosgis.catastrobogota.gov.co/arcgis/rest/services/catastro/construccion/MapServer/0", fields: ["CONNPISOS", "CONALTURA"], title: "Construcciones · Bogotá", publisher: "Catastro Bogotá · IDECA", period: "Vigencia publicada por Catastro", kind: "polygon" },
  census: { url: "https://geoportal.dane.gov.co/mparcgis/rest/services/MGN2018/Serv_CapaManzanaInt_2018/MapServer/0", fields, title: "Población y vivienda · CNPV 2018", publisher: "DANE", period: "Censo 2018", kind: "polygon" },
  crashes: { url: "https://www.datos.gov.co/resource/sjpx-eqfp.json", title: "Registros viales · Palmira", publisher: "Alcaldía de Palmira · datos.gov.co", period: "2024", kind: "point" },
};
const cache = new Map();
const pending = new Map();
let manifestPromise;
const error = (code, status = 503) => Object.assign(new Error(code), { status });
const norm = text => String(text).normalize("NFD").replace(/[\u0300-\u036f]/g, "").toLowerCase();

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

function validateParameters(params) {
  const allowed = new Set(["view", "q", "topic", "scope", "download", "offset", "limit", "layer", "lon", "lat"]);
  for (const key of params.keys()) if (!allowed.has(key) || params.getAll(key).length !== 1) throw error("GEO_INVALID_QUERY", 400);
  const view = params.get("view") || "catalog";
  if (!["catalog", "features", "manifest"].includes(view)) throw error("GEO_INVALID_QUERY", 400);
  if ((params.get("q") || "").length > 160) throw error("GEO_INVALID_QUERY", 400);
  for (const [key, choices] of Object.entries({ topic: ["all", "urban", "mobility", "environment", "hazards", "land", "access"], scope: ["geo", "all"], download: ["all", "downloaded", "not_downloaded", "unconfirmed"] })) {
    if (params.has(key) && !choices.includes(params.get(key))) throw error("GEO_INVALID_QUERY", 400);
  }
  for (const [key, max] of [["offset", 200000], ["limit", 40]]) {
    if (params.has(key) && (!/^\d+$/.test(params.get(key)) || Number(params.get(key)) > max || (key === "limit" && Number(params.get(key)) < 1))) throw error("GEO_INVALID_QUERY", 400);
  }
  if (view === "features") {
    if (!Object.hasOwn(layers, params.get("layer"))) throw error("GEO_INVALID_LAYER", 400);
    if (params.get("layer") !== "crashes") {
      const lon = Number(params.get("lon")), lat = Number(params.get("lat"));
      const bounds = params.get("layer") === "census" ? [-82, -5, -66, 14] : [-74.4, 3.82, -73.99, 4.84];
      if (!params.get("lon") || !params.get("lat") || !Number.isFinite(lon) || !Number.isFinite(lat) || lon < bounds[0] || lon > bounds[2] || lat < bounds[1] || lat > bounds[3]) throw error("GEO_OUTSIDE_COVERAGE", 400);
    }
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

async function sourceJson(url, fetcher = fetch) {
  const response = await fetcher(url, { headers: { Accept: "application/json, application/geo+json", "User-Agent": "CPDI-GeoAnalytics/1.0" }, redirect: "error", credentials: "omit", signal: AbortSignal.timeout(25000) });
  if (!response.ok) throw error("GEO_SOURCE_UNAVAILABLE");
  const reader = response.body.getReader();
  const chunks = []; let bytes = 0;
  try {
    while (true) {
      const item = await reader.read();
      if (item.done) break;
      bytes += item.value.byteLength;
      if (bytes > 8000000) { await reader.cancel(); throw error("GEO_SOURCE_TOO_LARGE"); }
      chunks.push(Buffer.from(item.value));
    }
  } finally { reader.releaseLock(); }
  const body = Buffer.concat(chunks);
  const data = JSON.parse(body.toString("utf8"));
  if (data.error || data.errorCode) throw error("GEO_SOURCE_UNAVAILABLE");
  return { data, sha256: createHash("sha256").update(body).digest("hex") };
}

function numberOrNull(value, max = 100000000) {
  if (value === null || value === undefined || String(value).trim() === "") return null;
  const n = Number(String(value).replace(",", "."));
  return Number.isFinite(n) && n >= 0 && n <= max ? n : null;
}
function coordinate(value, min, max) {
  if (value === null || value === undefined || String(value).trim() === "") return null;
  const n = Number(String(value).replace(",", "."));
  return Number.isFinite(n) && n >= min && n <= max ? n : null;
}
function geometryValid(geometry) {
  if (!geometry || !["Polygon", "MultiPolygon"].includes(geometry.type)) return false;
  const polygons = geometry.type === "Polygon" ? [geometry.coordinates] : geometry.coordinates;
  return Array.isArray(polygons) && polygons.length > 0 && polygons.every(rings => Array.isArray(rings) && rings.length && rings.every(ring => Array.isArray(ring) && ring.length >= 4 && ring.every(p => Array.isArray(p) && typeof p[0] === "number" && typeof p[1] === "number" && coordinate(p[0], -82, -66) !== null && coordinate(p[1], -5, 14) !== null) && ring[0][0] === ring.at(-1)[0] && ring[0][1] === ring.at(-1)[1]));
}
function normalizePolygon(feature, key) {
  if (!geometryValid(feature.geometry)) return null;
  const p = feature.properties || {};
  const id = p.OBJECTID ?? feature.id;
  if (id === undefined || id === null) throw error("GEO_SOURCE_SCHEMA_CHANGED");
  const properties = { id: String(id) };
  for (const f of layers[key].fields) {
    if (!Object.hasOwn(p, f)) throw error("GEO_SOURCE_SCHEMA_CHANGED");
    properties[f] = numberOrNull(p[f], f === "CONNPISOS" ? 150 : f === "CONALTURA" ? 600 : 100000000);
  }
  return { type: "Feature", id: String(id), geometry: feature.geometry, properties };
}
function normalizeCrash(row, index) {
  const lon = coordinate(row.long, -76.8, -75.8), lat = coordinate(row.lat, 3.2, 4.1);
  if (lon === null || lat === null) return null;
  const text = String(row.fecha || "");
  const iso = text.match(/^(\d{4})-(\d{2})-(\d{2})/);
  const local = text.match(/^(\d{1,2})\/(\d{1,2})\/(\d{4})/);
  let date = iso ? iso[0] : local ? `${local[3]}-${local[2].padStart(2, "0")}-${local[1].padStart(2, "0")}` : null;
  if (date && (Number.isNaN(Date.parse(`${date}T00:00:00Z`)) || new Date(`${date}T00:00:00Z`).toISOString().slice(0, 10) !== date)) date = null;
  const hourMatch = String(row.hora || "").match(/^(\d{1,2}):/);
  const hour = hourMatch && Number(hourMatch[1]) < 24 ? Number(hourMatch[1]) : null;
  return { type: "Feature", id: String(index), geometry: { type: "Point", coordinates: [lon, lat] }, properties: { id: String(index), date, hour, category: String(row.clase_siniestro || "Sin clase reportada").slice(0, 100) } };
}

async function featuresFor(params, fetcher = fetch) {
  const deadline = AbortSignal.timeout(55000);
  const upstream = fetcher;
  fetcher = (url, options) => upstream(url, { ...options, signal: AbortSignal.any([options.signal, deadline]) });
  const key = params.get("layer"), spec = layers[key], receipts = [];
  let rows = [], expected, bbox = null;
  if (key === "crashes") {
    const count = await sourceJson(`${spec.url}?${new URLSearchParams({ $select: "count(*)" })}`, fetcher);
    expected = Number(count.data[0]?.count); receipts.push(count.sha256);
    if (!Number.isSafeInteger(expected) || expected < 0 || expected > 6000) throw error("GEO_AREA_TOO_LARGE", 422);
    for (let offset = 0; offset < expected; offset += 1000) {
      const page = await sourceJson(`${spec.url}?${new URLSearchParams({ $select: "fecha,hora,clase_siniestro,lat,long", $order: ":id", $limit: "1000", $offset: String(offset) })}`, fetcher);
      if (!Array.isArray(page.data)) throw error("GEO_SOURCE_SCHEMA_CHANGED");
      rows.push(...page.data); receipts.push(page.sha256);
    }
    const after = await sourceJson(`${spec.url}?${new URLSearchParams({ $select: "count(*)" })}`, fetcher);
    if (Number(after.data[0]?.count) !== expected) throw error("GEO_SOURCE_CHANGED");
  } else {
    const lon = Number(params.get("lon")), lat = Number(params.get("lat"));
    // Detailed construction geometry uses a smaller envelope than census blocks.
    const span = key === "buildings" ? 0.007 : 0.014;
    bbox = [lon - span, lat - span, lon + span, lat + span].map(n => Number(n.toFixed(6)));
    const query = { where: "1=1", geometry: bbox.join(","), geometryType: "esriGeometryEnvelope", inSR: "4326", spatialRel: "esriSpatialRelIntersects", f: "json", returnIdsOnly: "true" };
    const ids = await sourceJson(`${spec.url}/query?${new URLSearchParams(query)}`, fetcher);
    if (ids.data.objectIds !== null && !Array.isArray(ids.data.objectIds)) throw error("GEO_SOURCE_SCHEMA_CHANGED");
    const objectIds = ids.data.objectIds || [];
    if (objectIds.some(id => !Number.isSafeInteger(id))) throw error("GEO_SOURCE_SCHEMA_CHANGED");
    expected = objectIds.length; receipts.push(ids.sha256);
    if (expected > 10000) throw error("GEO_AREA_TOO_LARGE", 422);
    const batch = key === "census" ? 100 : 250;
    // Small ID batches avoid the provider's URL-length ceiling. Two concurrent
    // pages reduce loading time without an unbounded burst against the source.
    for (let offset = 0; offset < expected; offset += batch * 2) {
      const starts = [offset, offset + batch].filter(start => start < expected);
      const pages = await Promise.all(starts.map(start => sourceJson(`${spec.url}/query?${new URLSearchParams({ objectIds: objectIds.slice(start, start + batch).join(","), outFields: ["OBJECTID", ...spec.fields].join(","), outSR: "4326", returnGeometry: "true", geometryPrecision: "6", f: "geojson" })}`, fetcher)));
      for (const page of pages) {
        if (page.data.type !== "FeatureCollection" || !Array.isArray(page.data.features) || page.data.exceededTransferLimit) throw error("GEO_INCOMPLETE_RESULT");
        rows.push(...page.data.features); receipts.push(page.sha256);
      }
    }
    const idsReceived = new Set(rows.map(f => String(f.properties?.OBJECTID ?? f.id)));
    if (idsReceived.size !== expected || objectIds.some(id => !idsReceived.has(String(id)))) throw error("GEO_INCOMPLETE_RESULT");
  }
  if (rows.length !== expected) throw error("GEO_INCOMPLETE_RESULT");
  const features = rows.map((row, index) => key === "crashes" ? normalizeCrash(row, index) : normalizePolygon(row, key)).filter(Boolean);
  return { type: "FeatureCollection", features, source: { key, title: spec.title, publisher: spec.publisher, url: spec.url, period: spec.period, retrieved_at: new Date().toISOString(), received: expected, excluded_geometry: expected - features.length, bbox, complete_retrieval: true, review: "exploratory", receipt: createHash("sha256").update(receipts.join("\n")).digest("hex") } };
}

async function cached(key, action) {
  const value = cache.get(key);
  if (value && value.expires > Date.now()) return value.data;
  if (pending.has(key)) return pending.get(key);
  if (pending.size >= 4) throw error("GEO_BUSY", 429);
  const task = action().then(data => {
    while (cache.size >= 8) cache.delete(cache.keys().next().value);
    cache.set(key, { data, expires: Date.now() + 10 * 60000 }); return data;
  }).finally(() => pending.delete(key));
  pending.set(key, task); return task;
}

async function handler(request, response) {
  response.setHeader("Content-Type", "application/json; charset=utf-8");
  response.setHeader("X-Content-Type-Options", "nosniff");
  if (request.method !== "GET" && request.method !== "HEAD") {
    response.statusCode = 405; response.setHeader("Allow", "GET, HEAD"); response.end(); return;
  }
  try {
    const params = new URL(request.url, "http://cpdi.local").searchParams;
    const view = validateParameters(params);
    params.sort();
    const payload = await cached(params.toString(), () => view === "manifest" ? manifest() : view === "features" ? featuresFor(params) : catalogPage(params));
    const body = JSON.stringify(payload);
    if (Buffer.byteLength(body) > 4000000) throw error("GEO_AREA_TOO_LARGE", 422);
    response.statusCode = 200; response.setHeader("Cache-Control", "public, max-age=300");
    response.end(request.method === "HEAD" ? undefined : body);
  } catch (e) {
    response.statusCode = e.status || 503; response.setHeader("Cache-Control", "no-store");
    const code = /^GEO_[A-Z_]+$/.test(e.message) ? e.message : "GEO_SOURCE_UNAVAILABLE";
    response.end(JSON.stringify({ error: { code } }));
  }
}
module.exports = handler;
module.exports._test = { validateParameters, catalogPage, featuresFor, normalizeCrash, normalizePolygon, numberOrNull, sourceJson };
