import { createServer } from "node:http";
import { createHash } from "node:crypto";
import { readFile, stat } from "node:fs/promises";
import { createRequire } from "node:module";
import { dirname, extname, resolve, sep } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import { gunzipSync } from "node:zlib";

const require = createRequire(import.meta.url);
const proxyHandler = require("../../api/cpdi-public.js");
const privateProxyHandler = require("../../api/cpdi-private.js");
const counterpartyHandler = require("../../api/cpdi-counterparty.js");
const geoHandler = require("../../api/cpdi-geo.js");
const moduleDirectory = dirname(fileURLToPath(import.meta.url));
const distributionRoot = resolve(moduleDirectory, "dist");
const BUNDLED_BOUNDARIES_DIR = resolve(moduleDirectory, "../../releases/native_stack_r1/data/geography");
const BUNDLED_BOUNDARIES_MANIFEST = resolve(BUNDLED_BOUNDARIES_DIR, "colombia-departments-igac-2024.manifest.json");
const DANE_DEPARTMENT_BOUNDARIES_URL = "https://geoportal.dane.gov.co/mparcgis/rest/services/Divipola/Serv_DIVIPOLA_MGN_2025/FeatureServer/319/query?where=1%3D1&outFields=DPTO_CCDGO%2CDPTO_CNMBRE&returnGeometry=true&f=geojson&outSR=4326&geometryPrecision=3&maxAllowableOffset=0.005";
const DANE_BOUNDARY_CACHE_MS = 6 * 60 * 60 * 1000;
const DANE_BOUNDARY_MAX_BYTES = 2_000_000;
let daneBoundaryCache = null;
const contentTypes = new Map([
  [".css", "text/css; charset=utf-8"],
  [".geojson", "application/geo+json; charset=utf-8"],
  [".html", "text/html; charset=utf-8"],
  [".js", "text/javascript; charset=utf-8"],
  [".json", "application/json; charset=utf-8"],
  [".map", "application/json; charset=utf-8"],
  [".svg", "image/svg+xml"],
  [".txt", "text/plain; charset=utf-8"],
  [".woff2", "font/woff2"],
]);
const COMPRESSIBLE_EXTENSIONS = new Set([".css", ".geojson", ".html", ".js", ".json", ".map", ".svg", ".txt"]);
const DEFAULT_CSP = "default-src 'self'; connect-src 'self' https://tile.openstreetmap.org; img-src 'self' data: https://tile.openstreetmap.org; style-src 'self' 'unsafe-inline'; script-src 'self'; worker-src 'self' blob:; font-src 'self' data:; object-src 'none'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'";

export function staticFileForRequest(rawUrl) {
  const rawPath = String(rawUrl || "/").split(/[?#]/, 1)[0] || "/";
  if (/(?:^|\/)\.{1,2}(?:\/|$)/.test(rawPath) || /%2e/i.test(rawPath)) return null;
  const url = new URL(rawUrl || "/", "http://cpdi.local");
  let pathname;
  try {
    pathname = decodeURIComponent(url.pathname);
  } catch {
    return null;
  }
  if (pathname.includes("\0") || pathname.includes("\\")) return null;
  const relative = pathname === "/" ? "index.html" : pathname.replace(/^\/+/, "");
  const candidate = resolve(distributionRoot, relative);
  if (candidate !== distributionRoot && !candidate.startsWith(distributionRoot + sep)) {
    return null;
  }
  return candidate;
}

function setSecurityHeaders(response) {
  response.setHeader("Strict-Transport-Security", "max-age=63072000; includeSubDomains; preload");
  response.setHeader("Content-Security-Policy", DEFAULT_CSP);
  response.setHeader("X-Content-Type-Options", "nosniff");
  response.setHeader("X-Frame-Options", "DENY");
  response.setHeader("Referrer-Policy", "no-referrer");
  response.setHeader("Permissions-Policy", "camera=(), microphone=(), geolocation=(), payment=(), usb=()");
}

async function serveStatic(request, response) {
  if (!["GET", "HEAD"].includes(request.method || "")) {
    response.statusCode = 405;
    response.setHeader("Allow", "GET, HEAD");
    response.end();
    return;
  }
  const candidate = staticFileForRequest(request.url);
  if (!candidate) {
    response.statusCode = 400;
    response.end("Bad request");
    return;
  }
  try {
    let resolvedCandidate = candidate;
    let metadata;
    try {
      metadata = await stat(resolvedCandidate);
    } catch (error) {
      const acceptsHtml = String(request.headers.accept || "").includes("text/html");
      if (!acceptsHtml || extname(resolvedCandidate)) throw error;
      resolvedCandidate = resolve(distributionRoot, "index.html");
      metadata = await stat(resolvedCandidate);
    }
    if (!metadata.isFile()) throw new Error("NOT_A_FILE");
    const rawBody = await readFile(resolvedCandidate);
    const ext = extname(resolvedCandidate);
    const encoded = COMPRESSIBLE_EXTENSIONS.has(ext)
      ? proxyHandler.encodeBody(request, rawBody)
      : { body: rawBody, encoding: null };
    setSecurityHeaders(response);
    response.statusCode = 200;
    response.setHeader("Content-Type", contentTypes.get(ext) || "application/octet-stream");
    if (encoded.encoding) {
      response.setHeader("Content-Encoding", encoded.encoding);
      response.setHeader("Vary", "Accept-Encoding");
    }
    response.setHeader("Content-Length", encoded.body.byteLength);
    response.setHeader(
      "Cache-Control",
      resolvedCandidate.endsWith("index.html")
        ? "no-store"
        : ext === ".geojson"
          ? "public, max-age=86400, s-maxage=86400, stale-while-revalidate=604800"
          : "public, max-age=300",
    );
    response.end(request.method === "HEAD" ? undefined : encoded.body);
  } catch {
    response.statusCode = 404;
    response.setHeader("Content-Type", "text/plain; charset=utf-8");
    response.end("Not found");
  }
}

export function normalizeDaneDepartmentBoundaries(payload) {
  if (!payload || payload.type !== "FeatureCollection" || !Array.isArray(payload.features)) {
    throw new Error("DANE_BOUNDARY_RESPONSE_INVALID");
  }
  const features = payload.features.map((feature) => {
    const code = feature?.properties?.DPTO_CCDGO;
    const name = feature?.properties?.DPTO_CNMBRE;
    const geometry = feature?.geometry;
    if (
      typeof code !== "string" || !/^\d{2}$/.test(code) ||
      typeof name !== "string" || !name.trim() ||
      !geometry || !["Polygon", "MultiPolygon"].includes(geometry.type) ||
      !Array.isArray(geometry.coordinates)
    ) {
      throw new Error("DANE_BOUNDARY_FEATURE_INVALID");
    }
    return {
      type: "Feature",
      id: code,
      properties: { code, name: name.trim() },
      geometry,
    };
  });
  const codes = new Set(features.map((feature) => feature.properties.code));
  if (features.length !== 33 || codes.size !== 33) {
    throw new Error("DANE_BOUNDARY_COVERAGE_INVALID");
  }
  return {
    type: "FeatureCollection",
    source: {
      publisher: "DANE",
      product: "DIVIPOLA MGN 2025",
      url: DANE_DEPARTMENT_BOUNDARIES_URL,
    },
    features,
  };
}

export async function loadBundledDepartmentBoundaries() {
  const manifest = JSON.parse(await readFile(BUNDLED_BOUNDARIES_MANIFEST, "utf8"));
  const gzBytes = await readFile(resolve(BUNDLED_BOUNDARIES_DIR, manifest.artifact));
  const gzHash = createHash("sha256").update(gzBytes).digest("hex");
  if (gzHash !== manifest.compressed_sha256) {
    throw new Error("BUNDLED_BOUNDARY_HASH_MISMATCH");
  }
  const rawBytes = gunzipSync(gzBytes);
  const rawHash = createHash("sha256").update(rawBytes).digest("hex");
  if (rawHash !== manifest.uncompressed_sha256) {
    throw new Error("BUNDLED_BOUNDARY_PAYLOAD_HASH_MISMATCH");
  }
  const payload = JSON.parse(rawBytes.toString("utf8"));
  if (!payload || payload.type !== "FeatureCollection" || !Array.isArray(payload.features) || payload.features.length !== 33) {
    throw new Error("BUNDLED_BOUNDARY_COVERAGE_INVALID");
  }
  return payload;
}

async function loadDaneDepartmentBoundaries() {
  const now = Date.now();
  if (daneBoundaryCache && now - daneBoundaryCache.loadedAt < DANE_BOUNDARY_CACHE_MS) {
    return daneBoundaryCache;
  }
  // Prefer the hash-verified bundled IGAC/DIVIPOLA 33-department GeoJSON so the map
  // renders reliably without blocking on flaky government ArcGIS endpoints.
  try {
    const payload = await loadBundledDepartmentBoundaries();
    daneBoundaryCache = { loadedAt: now, payload, buffer: Buffer.from(JSON.stringify(payload)) };
    return daneBoundaryCache;
  } catch {
    // Fall back to live DANE MGN only if the bundled artifact is absent.
  }
  const upstream = await fetch(DANE_DEPARTMENT_BOUNDARIES_URL, {
    method: "GET",
    headers: { Accept: "application/geo+json, application/json" },
    credentials: "omit",
    redirect: "error",
    signal: AbortSignal.timeout(20_000),
  });
  if (!upstream.ok) throw new Error(`DANE_BOUNDARY_HTTP_${upstream.status}`);
  const body = Buffer.from(await upstream.arrayBuffer());
  if (body.byteLength > DANE_BOUNDARY_MAX_BYTES) throw new Error("DANE_BOUNDARY_RESPONSE_TOO_LARGE");
  const payload = normalizeDaneDepartmentBoundaries(JSON.parse(body.toString("utf8")));
  daneBoundaryCache = { loadedAt: now, payload, buffer: Buffer.from(JSON.stringify(payload)) };
  return daneBoundaryCache;
}

async function serveDaneBoundaries(request, response) {
  if (!['GET', 'HEAD'].includes(request.method || "")) {
    response.statusCode = 405;
    response.setHeader("Allow", "GET, HEAD");
    response.end();
    return;
  }
  try {
    const { buffer } = await loadDaneDepartmentBoundaries();
    const encoded = proxyHandler.encodeBody(request, buffer);
    response.statusCode = 200;
    response.setHeader("Content-Type", "application/geo+json; charset=utf-8");
    response.setHeader("Cache-Control", "public, max-age=86400, s-maxage=86400, stale-while-revalidate=604800");
    response.setHeader("Vary", "Accept-Encoding");
    if (encoded.encoding) response.setHeader("Content-Encoding", encoded.encoding);
    response.setHeader("Content-Length", encoded.body.byteLength);
    response.end(request.method === "HEAD" ? undefined : encoded.body);
  } catch {
    const payload = JSON.stringify({
      code: "DANE_BOUNDARY_UPSTREAM_UNAVAILABLE",
      message: "El límite departamental oficial no está disponible temporalmente.",
    });
    response.statusCode = 503;
    response.setHeader("Content-Type", "application/json; charset=utf-8");
    response.setHeader("Cache-Control", "no-store");
    response.end(payload);
  }
}

export function createCpdiWebServer() {
  return createServer(async (request, response) => {
    setSecurityHeaders(response);
    if (request.url?.startsWith("/suscripcion?")) {
      const query = new URLSearchParams(request.url.slice(request.url.indexOf("?") + 1));
      if (query.has("customer_session_token")) {
        response.writeHead(303, {
          Location: query.get("retorno") === "1" ? "/suscripcion?retorno=1" : "/suscripcion",
          "Cache-Control": "no-store",
          "Referrer-Policy": "no-referrer",
        });
        response.end();
        return;
      }
    }
    if (request.url === "/api/polar/webhook") {
      await privateProxyHandler.polarWebhook(request, response);
      return;
    }
    if (request.url?.split("?", 1)[0] === "/api/cpdi-geo") {
      await geoHandler(request, response);
      return;
    }
    if (request.url?.split("?", 1)[0] === "/v1/auth/callback") {
      const callback = new URL(request.url, "http://cpdi.local");
      callback.searchParams.set("path", "/v1/auth/callback");
      request.url = `/api/cpdi-private?${callback.searchParams}`;
      await privateProxyHandler(request, response);
      return;
    }
    if (request.url?.split("?", 1)[0] === "/api/cpdi-private") {
      await privateProxyHandler(request, response);
      return;
    }
    if (request.url?.split("?", 1)[0] === "/api/cpdi-counterparty") {
      await counterpartyHandler(request, response);
      return;
    }
    if (request.url?.startsWith("/api/cpdi-public")) {
      await proxyHandler(request, response);
      return;
    }
    if (request.url === "/api/dane-department-boundaries") {
      await serveDaneBoundaries(request, response);
      return;
    }
    if (request.url === "/healthz") {
      response.statusCode = 200;
      response.setHeader("Content-Type", "application/json; charset=utf-8");
      response.end('{"ready":true}');
      return;
    }
    await serveStatic(request, response);
  });
}

const invokedPath = process.argv[1] ? pathToFileURL(resolve(process.argv[1])).href : "";
if (import.meta.url === invokedPath) {
  const port = Number(process.env.PORT || "3000");
  if (!Number.isInteger(port) || port < 1 || port > 65535) {
    throw new Error("CPDI_WEB_PORT_INVALID");
  }
  const host = process.env.TRAZA_LOOPBACK_ONLY === "true" ? "127.0.0.1" : "0.0.0.0";
  createCpdiWebServer().listen(port, host, () => {
    process.stdout.write("CPDI_WEB_READY:" + port + "\n");
  });
}
