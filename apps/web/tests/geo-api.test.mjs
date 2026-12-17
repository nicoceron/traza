import test from "node:test";
import assert from "node:assert/strict";
import { createRequire } from "node:module";
import { gunzipSync } from "node:zlib";
const handler = createRequire(import.meta.url)("../../../api/cpdi-geo.js");
const { validateParameters, catalogPage, upstreamPath } = handler._test;
const params = text => new URLSearchParams(text);
const REVISION = "20260930T190113Z-9f3eb0734252";

function capture() {
  const headers = {};
  let body;
  const response = { setHeader: (key, value) => { headers[key.toLowerCase()] = value; }, end(value) { body = value; } };
  return { response, headers, get body() { return body; } };
}
function withUpstream(env, action) {
  const saved = { base: process.env.CPDI_UPSTREAM_API_BASE_URL, token: process.env.CPDI_PUBLIC_READ_BEARER };
  process.env.CPDI_UPSTREAM_API_BASE_URL = env.base ?? "https://api.cpdi.test/";
  process.env.CPDI_PUBLIC_READ_BEARER = env.token ?? "public-read-token";
  return action().finally(() => {
    for (const [key, name] of [["base", "CPDI_UPSTREAM_API_BASE_URL"], ["token", "CPDI_PUBLIC_READ_BEARER"]]) {
      if (saved[key] === undefined) delete process.env[name]; else process.env[name] = saved[key];
    }
  });
}

test("geo gateway rejects unknown views, repeated or injected parameters and malformed identities", () => {
  for (const query of [
    "view=features&layer=census", "url=https://example.com", "view=manifest&view=catalog", "limit=41", "offset=-1",
    "view=tile&layer=bogota-census-2018&revision=latest&z=14&x=1&y=1", "view=tile&layer=../x&revision=" + REVISION + "&z=1&x=1&y=1",
    "view=tile&layer=bogota-census-2018&revision=" + REVISION + "&z=21&x=1&y=1", "view=selection&layer=bogota-census-2018&lon=-74%20OR%201",
    "view=selection&layer=bogota-buildings&floors;drop=1", "view=hexbins&layer=bogota-crashes&resolution=9&path=/v1/private",
    "view=layers&extra=1", "view=layers&delivery=1", "view=manifest&delivery=2", "q=" + "x".repeat(161),
    "view=selection&layer=bogota-buildings&revision=latest",
  ]) assert.throws(() => validateParameters(params(query)), /GEO_INVALID_QUERY/, query);
  assert.equal(validateParameters(params("view=selection&layer=bogota-buildings&lon=-74.063&lat=4.653&radius_m=500&floors=3,10")), "selection");
  assert.equal(validateParameters(params(`view=tile&layer=bogota-census-2018&revision=${REVISION}&z=14&x=4820&y=7981`)), "tile");
  assert.equal(validateParameters(params(`view=selection&layer=bogota-buildings&revision=${REVISION}`)), "selection");
});

test("upstream paths are composed only from validated parts", () => {
  assert.equal(upstreamPath("layers", params("view=layers")), "/v1/geo/catalog");
  assert.equal(upstreamPath("tile", params(`view=tile&layer=bogota-census-2018&revision=${REVISION}&z=14&x=4820&y=7981`)), `/v1/geo/layers/bogota-census-2018/tiles/${REVISION}/14/4820/7981`);
  assert.equal(upstreamPath("selection", params("view=selection&layer=bogota-buildings&lon=-74.06&lat=4.65&radius_m=500")), "/v1/geo/layers/bogota-buildings/selection?lon=-74.06&lat=4.65&radius_m=500");
});

test("geo gateway is read only", async () => {
  const out = capture();
  await handler({ method: "POST", url: "/api/cpdi-geo" }, out.response);
  assert.equal(out.response.statusCode, 405);
  assert.equal(out.headers.allow, "GET, HEAD");
});

test("tiles are always delivered as gzip even when fetch already decoded the upstream body", async () => {
  const raw = Buffer.from("raw-mvt-bytes");
  const fetcher = async () => new Response(raw, { status: 200, headers: { "Content-Type": "application/vnd.mapbox-vector-tile", "Content-Encoding": "gzip" } });
  const out = capture();
  await withUpstream({}, () => handler({ method: "GET", url: `/api/cpdi-geo?view=tile&layer=bogota-census-2018&revision=${REVISION}&z=13&x=1&y=1` }, out.response, fetcher));
  assert.equal(out.headers["content-encoding"], "gzip");
  assert.deepEqual(gunzipSync(out.body), raw);
});

test("tiles pass through gzip but every request rechecks current upstream authority", async () => {
  const calls = [];
  const fetcher = async (url, options) => {
    calls.push({ url: String(url), options });
    return new Response(new Uint8Array([31, 139, 8, 0]), { status: 200, headers: { "Content-Type": "application/vnd.mapbox-vector-tile", "Content-Encoding": "gzip" } });
  };
  const url = `/api/cpdi-geo?view=tile&layer=bogota-census-2018&revision=${REVISION}&z=14&x=4820&y=7981`;
  await withUpstream({}, async () => {
    for (let i = 0; i < 2; i++) {
      const out = capture();
      await handler({ method: "GET", url }, out.response, fetcher);
      assert.equal(out.response.statusCode, 200);
      assert.equal(out.headers["content-encoding"], "gzip");
      assert.equal(out.headers["cache-control"], "no-store");
      assert.equal(out.body.byteLength, 4);
    }
  });
  assert.equal(calls.length, 2);
  assert.equal(calls[0].url, `https://api.cpdi.test/v1/geo/layers/bogota-census-2018/tiles/${REVISION}/14/4820/7981`);
  assert.equal(calls[0].options.redirect, "error");
  assert.equal(calls[0].options.headers.Authorization, "Bearer public-read-token");
});

test("previous nonempty and empty tile responses cannot bypass later withdrawal", async () => {
  for (const firstStatus of [200, 204]) await withUpstream({}, async () => {
    const url = `/api/cpdi-geo?view=tile&layer=bogota-census-2018&revision=${REVISION}&delivery=2&z=14&x=4820&y=7981`;
    let calls = 0;
    const fetcher = async (target) => {
      assert.equal(new URL(target).searchParams.has("delivery"), false);
      calls++;
      if (calls === 1) return firstStatus === 204 ? new Response(null, { status: 204 }) : new Response(Buffer.from("mvt"), { headers: { "Content-Type": "application/vnd.mapbox-vector-tile", "Content-Encoding": "gzip" } });
      return new Response(JSON.stringify({ error: { code: "CAPABILITY_WITHDRAWN", details: { secret: "hidden" } } }), { status: 503, headers: { "Content-Type": "application/json" } });
    };
    const first = capture(), second = capture();
    await handler({ method: "GET", url }, first.response, fetcher);
    await handler({ method: "GET", url }, second.response, fetcher);
    assert.equal(first.response.statusCode, firstStatus);
    assert.equal(second.response.statusCode, 503);
    assert.deepEqual(JSON.parse(second.body), { error: { code: "CAPABILITY_WITHDRAWN" } });
    assert.equal(second.headers["cache-control"], "private, no-store");
    assert.equal(calls, 2);
  });
});

test("revision-bound analytics preserve the selected revision through the gateway", async () => {
  await withUpstream({}, async () => {
    const out = capture();
    await handler({ method: "GET", url: `/api/cpdi-geo?view=hexbins&layer=bogota-crashes&revision=${REVISION}&resolution=9&west=-74.2&south=4.5&east=-74&north=4.7` }, out.response, async url => {
      assert.equal(new URL(url).searchParams.get("revision"), REVISION);
      return new Response(JSON.stringify({ revision_id: REVISION }), { headers: { "Content-Type": "application/json" } });
    });
    assert.equal(out.response.statusCode, 200);
    assert.equal(JSON.parse(out.body).revision_id, REVISION);
    assert.equal(out.headers["cache-control"], "no-store");
  });
});

test("analytics forward only the upstream error code and never unconfigured success", async () => {
  const failing = async () => new Response(JSON.stringify({ contract_version: "1.0", trace_id: "t", error: { code: "GEO_RADIUS_TOO_LARGE", safe_message: "x", details: { secret: "no" } } }), { status: 422, headers: { "Content-Type": "application/json" } });
  await withUpstream({}, async () => {
    const out = capture();
    await handler({ method: "GET", url: "/api/cpdi-geo?view=selection&layer=bogota-census-2018&lon=-74.08&lat=4.61&radius_m=9000" }, out.response, failing);
    assert.equal(out.response.statusCode, 422);
    assert.deepEqual(JSON.parse(out.body), { error: { code: "GEO_RADIUS_TOO_LARGE" } });
  });
  await withUpstream({ token: "" }, async () => {
    const out = capture();
    await handler({ method: "GET", url: "/api/cpdi-geo?view=layers" }, out.response, async () => assert.fail("no upstream without a session"));
    assert.equal(out.response.statusCode, 503);
    assert.deepEqual(JSON.parse(out.body), { error: { code: "GEO_LAYERS_UNAVAILABLE" } });
  });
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
