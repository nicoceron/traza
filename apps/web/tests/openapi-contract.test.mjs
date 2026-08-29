import test from "node:test";
import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";

const openapi = JSON.parse(
  await readFile(new URL("../../api/openapi-v1.json", import.meta.url), "utf8"),
);

function parameter(path, name) {
  return openapi.paths[path].get.parameters.find((item) => item.name === name);
}

test("search screens honor required API query contracts", () => {
  assert.equal(parameter("/v1/catalog/assets", "query").required, true);
  assert.equal(parameter("/v1/entities", "query").required, true);
  assert.equal(parameter("/v1/geographies", "query").required, false);
});

test("metric rows and case creation match the current producer schema", () => {
  const metricRows = openapi.components.schemas.MetricResult.properties.rows;
  assert.equal(metricRows.type, "array");
  assert.equal(metricRows.items.type, "object");
  assert.deepEqual(
    openapi.components.schemas.CreateCaseRequest.properties.classification.enum,
    ["standard", "sensitive"],
  );
  assert.equal(
    openapi.components.schemas.ReportRequestState.properties.status.enum.includes(
      "ready_for_review",
    ),
    true,
  );
});
