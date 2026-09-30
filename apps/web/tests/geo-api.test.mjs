import test from "node:test";
import assert from "node:assert/strict";
import { createRequire } from "node:module";
const handler = createRequire(import.meta.url)("../../../api/cpdi-geo.js");
const { validateParameters, featuresFor, normalizeCrash, normalizePolygon, numberOrNull, catalogPage } = handler._test;
const params = text => new URLSearchParams(text);
const reply = data => new Response(JSON.stringify(data), { headers: { "Content-Type": "application/json" } });
const polygon = id => ({ type: "Feature", properties: { OBJECTID: id, CONNPISOS: 3, CONALTURA: null }, geometry: { type: "Polygon", coordinates: [[[-74.055, 4.675], [-74.054, 4.675], [-74.054, 4.676], [-74.055, 4.675]]] } });

test("geo API rejects arbitrary sources, query injection, oversized requests and invalid layers", () => {
  for (const query of ["url=https://example.com", "view=features&layer=__proto__", "view=features&layer=buildings&lon=-75&lat=4.6", "view=manifest&view=catalog", "limit=41", "offset=-1", "$where=1=1", "q=" + "x".repeat(161)]) assert.throws(() => validateParameters(params(query)), /GEO_/);
  assert.equal(validateParameters(params("view=features&layer=census&lon=-74.063&lat=4.653")), "features");
  assert.equal(validateParameters(params("view=features&layer=census&lon=-75.575&lat=6.244")), "features");
  assert.throws(() => validateParameters(params("view=features&layer=census&lon=0&lat=0")), /GEO_OUTSIDE_COVERAGE/);
});
test("geo endpoint is read only", async () => {
  const headers = {};
  const res = { setHeader: (key, value) => { headers[key] = value; }, end() {} };
  await handler({ method: "POST", url: "/api/cpdi-geo" }, res);
  assert.equal(res.statusCode, 405);
  assert.equal(headers.Allow, "GET, HEAD");
});
test("geometry paging reconciles the exact requested identities", async () => {
  const calls = [];
  const result = await featuresFor(params("layer=buildings&lon=-74.055&lat=4.675"), async (url, options) => {
    const u = new URL(url); calls.push(u);
    assert.equal(u.hostname, "serviciosgis.catastrobogota.gov.co");
    assert.equal(options.redirect, "error");
    if (u.searchParams.has("returnIdsOnly")) return reply({ objectIds: Array.from({ length: 251 }, (_, i) => i + 1) });
    return reply({ type: "FeatureCollection", features: u.searchParams.get("objectIds").split(",").map(Number).map(polygon) });
  });
  assert.equal(calls.length, 3);
  assert.equal(result.features.length, 251);
  assert.equal(result.source.complete_retrieval, true);
  assert.match(result.source.receipt, /^[a-f0-9]{64}$/);
});
test("missing, duplicated and transfer-limited geometry cannot produce successful totals", async () => {
  for (const response of [ { type: "FeatureCollection", features: [polygon(1)] }, { type: "FeatureCollection", features: [polygon(1), polygon(1)] }, { type: "FeatureCollection", features: [polygon(1), polygon(2)], exceededTransferLimit: true } ]) {
    await assert.rejects(featuresFor(params("layer=buildings&lon=-74.055&lat=4.675"), async url => reply(new URL(url).searchParams.has("returnIdsOnly") ? { objectIds: [1, 2] } : response)), /GEO_INCOMPLETE_RESULT/);
  }
});
test("geometry paging bounds concurrency and preserves all identities across page groups", async () => {
  let active = 0, peak = 0;
  const result = await featuresFor(params("layer=buildings&lon=-74.055&lat=4.675"), async url => {
    const q = new URL(url).searchParams;
    if (q.has("returnIdsOnly")) return reply({ objectIds: Array.from({ length: 751 }, (_, i) => i + 1) });
    active++; peak = Math.max(peak, active);
    await new Promise(resolve => setImmediate(resolve));
    active--;
    return reply({ type: "FeatureCollection", features: q.get("objectIds").split(",").map(Number).map(polygon) });
  });
  assert.equal(peak, 2);
  assert.equal(result.features.length, 751);
  assert.deepEqual(result.features.map(f => Number(f.id)), Array.from({ length: 751 }, (_, i) => i + 1));
});
test("Socrata reads every page and detects changing source counts", async () => {
  let counts = 0; const offsets = [];
  const source = async url => {
    const q = new URL(url).searchParams;
    if (q.get("$select") === "count(*)") { counts++; return reply([{ count: "1001" }]); }
    offsets.push(q.get("$offset"));
    assert.equal(q.get("$select"), "fecha,hora,clase_siniestro,lat,long");
    return reply(Array.from({ length: q.get("$offset") === "0" ? 1000 : 1 }, () => ({ lat: "3.532", long: "-76.302", fecha: "2024-01-01", hora: "08:00" })));
  };
  const result = await featuresFor(params("layer=crashes"), source);
  assert.equal(result.features.length, 1001); assert.equal(counts, 2); assert.deepEqual(offsets, ["0", "1000"]);
  counts = 0;
  await assert.rejects(featuresFor(params("layer=crashes"), async url => {
    if (new URL(url).searchParams.get("$select") === "count(*)") return reply([{ count: String(++counts) }]);
    return reply([{ lat: "3.532", long: "-76.302" }]);
  }), /GEO_SOURCE_CHANGED/);
});
test("normalization drops invalid locations and does not propagate raw person or address attributes", () => {
  assert.equal(normalizeCrash({ lat: "0", long: "0" }, 0), null);
  const f = normalizeCrash({ lat: "3,532", long: "-76,302", fecha: "2/3/2024", hora: "25:00", nombre: "private", direccion: "private" }, 0);
  assert.equal(f.properties.date, "2024-03-02"); assert.equal(f.properties.hour, null);
  assert.equal(JSON.stringify(f).includes("private"), false);
  for (const value of [null, "", -1, "unknown", Infinity]) assert.equal(numberOrNull(value), null);
  assert.equal(numberOrNull("0"), 0);
  assert.throws(() => normalizePolygon({ ...polygon(1), properties: { OBJECTID: 1 } }, "buildings"), /SCHEMA_CHANGED/);
});
test("review catalog includes non-downloaded records and full inventory, independently of geo candidacy", async () => {
  const all = await catalogPage(params("scope=all&download=not_downloaded&limit=2"));
  assert.equal(all.manifest.total, 121714);
  assert.equal(all.total, all.manifest.counts.not_downloaded);
  assert.ok(all.total > 8000);
  assert.ok(all.items.every(row => row.download === "not_downloaded" && row.review === "pending_review"));
  const next = await catalogPage(params("scope=all&download=not_downloaded&offset=2&limit=2"));
  assert.equal(next.items.some(row => all.items.some(first => first.id === row.id)), false);
  const unknown = await catalogPage(params("scope=all&download=unconfirmed&limit=1"));
  assert.equal(unknown.total, unknown.manifest.counts.unconfirmed);
  assert.ok(unknown.total > 100000);
});
