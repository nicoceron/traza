import { afterEach, describe, expect, it, vi } from "vitest";
import fixture from "../../web-contract/fixtures/decision-result-v3.json";
import { compareDaneContext, compareTerritories, parseDecisionResult, readTerritoryPair } from "../src/decision-read";

function result(code = "05") {
  const copy = structuredClone(fixture);
  copy.department = { code, name: code === "05" ? "Antioquia" : "Atlántico" };
  return parseDecisionResult(copy);
}
afterEach(() => vi.unstubAllGlobals());

describe("strict decision wire contract", () => {
  it("accepts the same synthetic fixture as P20", () => {
    expect(result().rows).toHaveLength(2);
  });
  it.each(["privacy", "receipt", "period", "kind", "duplicates", "unit", "dataset", "dimensions"])("rejects %s corruption without echoing raw values", kind => {
    const copy = structuredClone(fixture) as any;
    if (kind === "privacy") copy.rows[0].email = "private-synthetic-value";
    if (kind === "receipt") copy.evidence[0].group_count = 999;
    if (kind === "period") copy.rows[0].year = 2022;
    if (kind === "kind") copy.rows[0].kind = "public-contracts";
    if (kind === "duplicates") { copy.rows.push(copy.rows[0]); copy.evidence[0].group_count = 2; }
    if (kind === "unit") copy.recipe.units.production_tonnes = "kilograms";
    if (kind === "dataset") copy.recipe.dataset_id = "aaaa-bbbb";
    if (kind === "dimensions") copy.recipe.dimensions = ["crop"];
    expect(() => parseDecisionResult(copy)).toThrow(/DECISION_RESPONSE_INVALID/);
    try { parseDecisionResult(copy); } catch (error) { expect(String(error)).not.toContain("private-synthetic-value"); }
  });
});

describe("territory comparisons", () => {
  it("keeps null for an absent territory group and preserves every receipt", () => {
    const first = result(), second = result("08");
    second.rows = second.rows.filter(row => row.year !== 2024);
    const receiptBefore = JSON.stringify(first.evidence);
    const rows = compareTerritories(first, second, 2024);
    expect(rows[0]).toMatchObject({ left: 45, right: null, status: "missing_or_ambiguous_group" });
    expect(JSON.stringify(first.evidence)).toBe(receiptBefore);
  });
  it("never joins changed units, recipes, or identical territories", () => {
    expect(() => compareTerritories(result(), result(), 2024)).toThrow(/incompatible/);
    const second = result("08"); second.recipe.units.production_tonnes = "kilograms";
    expect(() => compareTerritories(result(), second, 2024)).toThrow(/incompatible/);
  });
  it("does not silently overwrite or join null dimension keys", () => {
    const first = result(), second = result("08");
    first.rows[1]!.crop_code = null; second.rows[1]!.crop_code = null;
    expect(compareTerritories(first, second, 2024)[0]?.status).toBe("missing_or_ambiguous_group");
  });
  it("preserves the primary result when the second source fails", async () => {
    const fetch = vi.fn().mockResolvedValueOnce(new Response(JSON.stringify(result())))
      .mockResolvedValueOnce(new Response(JSON.stringify({ error: { code: "HTTP_503", safe_message: "Unavailable" } }), { status: 503 }));
    vi.stubGlobal("fetch", fetch);
    const pair = await readTerritoryPair("crop-supply", "05", "08", 2024, new AbortController().signal);
    expect(pair.primary.rows).toHaveLength(2);
    expect(pair.comparison).toBeNull(); expect(pair.comparisonError).toContain("HTTP_503");
    expect(fetch).toHaveBeenCalledTimes(2);
  });
  it("does not start a second request after cancellation", async () => {
    const controller = new AbortController();
    const fetch = vi.fn().mockImplementation(async () => { controller.abort(); return new Response(JSON.stringify(result())); });
    vi.stubGlobal("fetch", fetch);
    await expect(readTerritoryPair("crop-supply", "05", "08", 2024, controller.signal)).rejects.toThrow();
    expect(fetch).toHaveBeenCalledTimes(1);
  });
  it("does not substitute a DANE national metric or another period", () => {
    const first = result(), second = result("08");
    first.territory_context = { status: "partial_context", geography: { code: "05", level: "department", scheme: "DIVIPOLA", geography_version_id: "v1" }, metrics: [{ metric_version_id: "profile-dane-department-population-v2", rows: [{ period: "2023", total_population: 100 }], evidence: [] }] };
    second.territory_context = { ...first.territory_context, geography: { ...first.territory_context.geography, code: "08" } };
    expect(compareDaneContext(first, second, 2024).every(row => row.left === null && row.right === null)).toBe(true);
    expect(compareDaneContext(first, second, 2023).find(row => row.field === "total_population")).toMatchObject({ left: 100, right: 100 });
    expect(() => compareDaneContext(first, second, 2025)).toThrow(/incompatible/);
    second.territory_context.geography!.geography_version_id = "v2";
    expect(compareDaneContext(first, second, 2023).every(row => row.left === null && row.right === null)).toBe(true);
  });
});
