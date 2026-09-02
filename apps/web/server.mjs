import { createServer } from "node:http";
import { readFile, stat } from "node:fs/promises";
import { createRequire } from "node:module";
import { dirname, extname, resolve, sep } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

const require = createRequire(import.meta.url);
const proxyHandler = require("../../api/cpdi-public.js");
const moduleDirectory = dirname(fileURLToPath(import.meta.url));
const distributionRoot = resolve(moduleDirectory, "dist");
const contentTypes = new Map([
  [".css", "text/css; charset=utf-8"],
  [".html", "text/html; charset=utf-8"],
  [".js", "text/javascript; charset=utf-8"],
  [".json", "application/json; charset=utf-8"],
  [".map", "application/json; charset=utf-8"],
  [".svg", "image/svg+xml"],
]);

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
    const metadata = await stat(candidate);
    if (!metadata.isFile()) throw new Error("NOT_A_FILE");
    const body = await readFile(candidate);
    setSecurityHeaders(response);
    response.statusCode = 200;
    response.setHeader("Content-Type", contentTypes.get(extname(candidate)) || "application/octet-stream");
    response.setHeader("Content-Length", body.byteLength);
    response.setHeader("Cache-Control", candidate.endsWith("index.html") ? "no-store" : "public, max-age=300");
    response.end(request.method === "HEAD" ? undefined : body);
  } catch {
    response.statusCode = 404;
    response.setHeader("Content-Type", "text/plain; charset=utf-8");
    response.end("Not found");
  }
}

export function createCpdiWebServer() {
  return createServer(async (request, response) => {
    setSecurityHeaders(response);
    if (request.url?.startsWith("/api/cpdi-public")) {
      await proxyHandler(request, response);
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
  createCpdiWebServer().listen(port, "0.0.0.0", () => {
    process.stdout.write("CPDI_WEB_READY:" + port + "\n");
  });
}
