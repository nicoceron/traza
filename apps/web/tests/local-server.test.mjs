import test from "node:test";
import assert from "node:assert/strict";
import { readFile, readdir } from "node:fs/promises";
import { createCpdiWebServer, normalizeDaneDepartmentBoundaries, staticFileForRequest } from "../server.mjs";

test("release packaging retains every gateway the server loads and the P22 OFAC adapter", async () => {
  const dockerfile = await readFile(new URL("../../../deploy/cloudflare/Dockerfile", import.meta.url), "utf8");
  const server = await readFile(new URL("../server.mjs", import.meta.url), "utf8");
  // Derived from the server itself: a gateway added there but not packaged fails startup.
  const gateways = [...server.matchAll(/require\("\.\.\/\.\.\/api\/([a-z-]+\.js)"\)/g)].map(match => match[1]);
  assert.deepEqual(gateways.slice().sort(), ["cpdi-counterparty.js", "cpdi-geo.js", "cpdi-private.js", "cpdi-public.js"]);
  for (const name of gateways) assert(dockerfile.includes(`COPY --chown=10001:10001 api/${name} /app/api/${name}`));
  assert(dockerfile.includes("uv sync --locked --no-dev --no-editable --inexact --package cpdi-source-web"));
  assert(dockerfile.includes("uv sync --locked --no-dev --no-editable --inexact --package cpdi-parsers"));
});

test("private GET and POST reach the authenticated handler, never static fallback", async () => {
  const server = createCpdiWebServer();
  await new Promise(resolve => server.listen(0, "127.0.0.1", resolve));
  try {
    for (const method of ["GET", "POST"]) {
      const response = await fetch(`http://127.0.0.1:${server.address().port}/api/cpdi-private?path=%2Fv1%2Fcases`, { method });
      assert.equal(response.status, 401);
      assert.equal((await response.json()).error.code, "PRIVATE_BEARER_REQUIRED");
    }
  } finally { server.closeAllConnections(); await new Promise(resolve => server.close(resolve)); }
});

test("OIDC callback reaches auth gateway even without an HTML Accept header", async () => {
  const prior = process.env.CPDI_UPSTREAM_API_BASE_URL;
  delete process.env.CPDI_UPSTREAM_API_BASE_URL;
  const server = createCpdiWebServer();
  await new Promise(resolve => server.listen(0, "127.0.0.1", resolve));
  try {
    const response = await fetch(`http://127.0.0.1:${server.address().port}/v1/auth/callback?code=isolated-code&state=isolated-state`, { headers: { accept: "application/json" }, redirect: "manual" });
    assert.equal(response.status, 503);
    assert.equal((await response.json()).error.code, "PRIVATE_UPSTREAM_UNCONFIGURED");
    assert.equal(response.headers.get("referrer-policy"), "no-referrer");
  } finally { server.closeAllConnections(); await new Promise(resolve => server.close(resolve)); if (prior !== undefined) process.env.CPDI_UPSTREAM_API_BASE_URL = prior; }
});

test("production retains the installed UI components' license notice", async () => {
  const license = await readFile(new URL("../dist/shadcn-ui-LICENSE.txt", import.meta.url), "utf8");
  assert.match(license, /Copyright \(c\) 2023 shadcn/);
  assert.match(license, /MIT License/);
});

test("production serves a bundled MapLibre worker as JavaScript", async () => {
  const assets = await readdir(new URL("../dist/assets/", import.meta.url));
  const worker = assets.find((file) => /^maplibre-gl-worker-.*\.js$/.test(file));
  assert.ok(worker, "The worker must be emitted by the production build");
  const body = await readFile(new URL(`../dist/assets/${worker}`, import.meta.url), "utf8");
  assert.ok(!body.includes("./maplibre-gl-shared.mjs"), "Worker dependencies must be bundled");
  const server = createCpdiWebServer();
  await new Promise((resolve) => server.listen(0, "127.0.0.1", resolve));
  try {
    const response = await fetch(`http://127.0.0.1:${server.address().port}/assets/${worker}`);
    assert.equal(response.status, 200);
    assert.match(response.headers.get("content-type"), /javascript/);
    assert.equal(await response.text(), body);
  } finally {
    server.closeAllConnections();
    await new Promise((resolve) => server.close(resolve));
  }
});

test("local web server resolves only files below the built distribution", () => {
  assert.match(staticFileForRequest("/") ?? "", /apps\/web\/dist\/index\.html$/);
  assert.match(
    staticFileForRequest("/assets/index-example.js?release=1") ?? "",
    /apps\/web\/dist\/assets\/index-example\.js$/,
  );
  assert.equal(staticFileForRequest("/../../../../etc/passwd"), null);
  assert.equal(staticFileForRequest("/%2e%2e/%2e%2e/etc/passwd"), null);
  assert.equal(staticFileForRequest("/folder%5cfile"), null);
});

test("accepts only the exact 33-feature DANE department boundary contract", () => {
  const features = Array.from({ length: 33 }, (_, index) => ({
    type: "Feature",
    properties: {
      DPTO_CCDGO: String(index + 1).padStart(2, "0"),
      DPTO_CNMBRE: `Department ${index + 1}`,
    },
    geometry: {
      type: "Polygon",
      coordinates: [[[index, 0], [index + 1, 0], [index + 1, 1], [index, 0]]],
    },
  }));
  const normalized = normalizeDaneDepartmentBoundaries({ type: "FeatureCollection", features });
  assert.equal(normalized.features.length, 33);
  assert.deepEqual(normalized.features[0].properties, { code: "01", name: "Department 1" });
  assert.throws(
    () => normalizeDaneDepartmentBoundaries({ type: "FeatureCollection", features: features.slice(1) }),
    /DANE_BOUNDARY_COVERAGE_INVALID/,
  );
});

test("serves the hash-verified bundled 33-department Colombia GeoJSON offline", async () => {
  const server = createCpdiWebServer();
  await new Promise((resolve) => server.listen(0, "127.0.0.1", resolve));
  try {
    const response = await fetch(`http://127.0.0.1:${server.address().port}/api/dane-department-boundaries`);
    assert.equal(response.status, 200);
    assert.match(response.headers.get("content-type"), /geo\+json/);
    const payload = await response.json();
    assert.equal(payload.type, "FeatureCollection");
    assert.equal(payload.features.length, 33);
    const codes = new Set(payload.features.map((f) => f.properties.code));
    assert.equal(codes.size, 33);
    assert(codes.has("05") && codes.has("11") && codes.has("88"));
  } finally {
    server.closeAllConnections();
    await new Promise((resolve) => server.close(resolve));
  }
});
