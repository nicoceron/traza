import { describe, expect, it } from "vitest";
import { compareTerritories, comparisonMetrics, finiteObservation } from "../src/territory-comparison";
import type { GeographyProfile } from "../src/models";
const spec = comparisonMetrics[0];
function profile(id: string, rows: Array<Record<string, unknown>>): GeographyProfile {
  return { geography: { geography_id: id, name: id, code: id, level: "department", scheme: "DIVIPOLA", geography_version_id: "v1" }, metrics: [{ metric_version_id: spec.version, query_execution_id: id, columns: [], rows, result_hash: { hex_digest: "test" }, evidence: [], warnings: [] }], caveats: [], source_revision_ids: [] };
}
const row = (period: string, value: unknown) => ({ period, [spec.field]: value });
describe("territorial comparison contract", () => {
  it.each([null, undefined, "", " ", false, true, [], {}, Infinity, "unknown"])("does not coerce missing or non-observations %s into zero", value => { expect(finiteObservation(value)).toBeNull(); });
  it("preserves genuine zero", () => { expect(finiteObservation(0)).toBe(0); expect(finiteObservation("0")).toBe(0); });
  it("aligns exact periods, calculates percentage points, and does not interpolate", () => {
    const result = compareTerritories(profile("05", [row("2022", 2), row("2024", 4)]), profile("25", [row("2023", 3), row("2024", 1)]), spec);
    expect(result.rows).toEqual([{ period: "2024", left: 4, right: 1, difference: 3 }]);
    expect(result.spec.differenceUnit).toBe("puntos porcentuales");
  });
  it("rejects ambiguous repeated periods including three duplicates", () => {
    const result = compareTerritories(profile("05", [row("2024", 4), row("2024", 6), row("2024", 8)]), profile("25", [row("2024", 1)]), spec);
    expect(result.rows).toEqual([]); expect(result.reason).toContain("inequívocos");
  });
  it("rejects geography level, identity, and version mismatches", () => {
    const a = profile("05", [row("2024", 4)]), b = profile("25", [row("2024", 1)]);
    expect(compareTerritories(a, a, spec).reason).toContain("diferentes");
    b.geography.level = "municipality";
    expect(compareTerritories(a, b, spec).reason).toContain("niveles");
    b.geography.level = "department"; b.geography.geography_version_id = "v2";
    expect(compareTerritories(a, b, spec).reason).toContain("versiones");
  });
  it("does not substitute a different metric version or national indicator", () => {
    const b = profile("25", [row("2024", 1)]); b.metrics[0]!.metric_version_id = "national-gdp";
    expect(compareTerritories(profile("05", [row("2024", 4)]), b, spec).reason).toContain("misma versión");
  });
});
