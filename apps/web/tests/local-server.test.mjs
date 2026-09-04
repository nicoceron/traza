import test from "node:test";
import assert from "node:assert/strict";
import { normalizeDaneDepartmentBoundaries, staticFileForRequest } from "../server.mjs";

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
