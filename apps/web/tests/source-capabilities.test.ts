import { execFileSync } from "node:child_process";
import { fileURLToPath } from "node:url";
import { expect, it } from "vitest";
import { capabilityIds, capabilityLabels, capabilitySchema } from "../src/source-capabilities";
import { statusSchema } from "../src/support";

it("keeps the closed browser capability set identical to the P01 serving owner", () => {
  const root = fileURLToPath(new URL("../../../", import.meta.url));
  const actual = JSON.parse(execFileSync(`${root}/.venv/bin/python`, ["-c", "import json; from cpdi_contracts.source_operations import CAPABILITY_BINDINGS; print(json.dumps({'ids':list(CAPABILITY_BINDINGS),'labels':{k:v.label for k,v in CAPABILITY_BINDINGS.items()}}))"], { encoding: "utf8" }));
  expect(capabilityIds).toEqual(actual.ids);
  expect(capabilityLabels).toEqual(actual.labels);
  expect(capabilityIds).toHaveLength(23);
  expect(() => capabilitySchema.parse("geo:unknown-source")).toThrow();
  expect(capabilitySchema.parse("geo:bogota-population-upz-2026")).toBe("geo:bogota-population-upz-2026");
});

it("accepts explicit geo availability in customer service status", () => {
  const time = "2026-10-02T12:00:00Z";
  const result = statusSchema.parse({ schema_version: "service-status/1", ready: true, checked_at: time,
    components: [{ key: "geo:bogota-census-2018", label: "Censo Bogotá 2018", status: "unavailable", checked_at: time, explanation: "La capa está en revisión." }], unlisted_unavailable: 0 });
  expect(result.components[0]!.status).toBe("unavailable");
});
