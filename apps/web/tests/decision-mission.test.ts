import { describe, expect, it, vi } from "vitest";
import fixture from "../../web-contract/fixtures/decision-result-v3.json";
import { currentDecisionYear, daneComparisonFields, parseDecisionResult } from "../src/decision-read";
import { missionTemplates, planDecisionMission, runDecisionMission, type MissionRead, type MissionRequest } from "../src/decision-mission";

// Explicit synthetic source projections, never installed as user-visible data.
function response(recipe = "crop-supply", code = "05") {
  const result = structuredClone(fixture) as any;
  result.department = { code, name: code === "05" ? "Antioquia" : "Atlántico" };
  result.run_id = `decision-${(code + ({ "crop-supply": "1", "tourism-register": "2", "procurement-methods": "3", "procurement-sectors": "4" } as Record<string, string>)[recipe]).padEnd(32, "0")}`;
  if (recipe !== "crop-supply") {
    const tourism = recipe === "tourism-register";
    const dimension = tourism ? "category" : recipe === "procurement-methods" ? "procurement_method" : "buyer_sector";
    result.recipe.recipe_id = recipe;
    result.recipe.dataset_id = tourism ? "thwd-ivmp" : "jbjy-vk9h";
    result.recipe.source_url = `https://www.datos.gov.co/d/${result.recipe.dataset_id}`;
    result.recipe.dimensions = tourism ? ["category", "registration_status"] : [dimension];
    result.recipe.numbers = tourism ? ["records", "registrations"] : ["records", "contracts", "value_cop"];
    result.recipe.units = tourism ? { records: "filas fuente", registrations: "RNT distintos dentro del grupo" } : { records: "filas fuente", contracts: "contratos distintos dentro del grupo", value_cop: "COP nominales; solo si no hay IDs duplicados" };
    result.rows = [2023, 2024].map(year => ({ kind: recipe, year, records: 2, warnings: [], [dimension]: "Synthetic group", ...(tourism ? { registration_status: "active", registrations: 2 } : { contracts: 2, value_count: 2, value_cop: 100 }) }));
    result.comparisons = [];
    result.evidence.forEach((item: any) => { item.dataset_id = result.recipe.dataset_id; item.source_url = result.recipe.source_url; });
  }
  result.territory_context = {
    status: "aligned_context", geography: { code, level: "department", scheme: "DIVIPOLA", geography_version_id: "synthetic-v1" },
    missing_periods: {}, metrics: [...new Set(daneComparisonFields.map(item => item.metric))].map(metric => ({
      metric_version_id: metric, evidence: [], rows: [2023, 2024].map(period => ({ period: String(period), ...Object.fromEntries(daneComparisonFields.filter(item => item.metric === metric).map(item => [item.field, 100])) })),
    })),
  };
  return parseDecisionResult(result);
}
function catalog() {
  return {
    version: "decision-reads/4", recipes: [...new Set(missionTemplates.flatMap(item => [...item.recipes]))].map(id => response(id).recipe),
    departments: [{ code: "05", name: "Antioquia" }, { code: "08", name: "Atlántico" }],
    retention: { cache_seconds: 21600, scratch_seconds: 0, evidence: "immutable_aggregate_responses_and_results" }, not_implemented: [],
  };
}
const request: MissionRequest = { template_id: "public-purchasing", primary: "05", secondary: "08", year: 2024 };
const source = async (read: MissionRead) => response(read.recipe_id, read.department);
const signal = () => new AbortController().signal;

describe("closed, bounded decision brief plan", () => {
  it("makes at most four reads from reviewed templates and only selected departments", () => {
    const plan = planDecisionMission(request, catalog());
    expect(plan.reads.map(item => `${item.recipe_id}:${item.department}`)).toEqual(["procurement-methods:05", "procurement-methods:08", "procurement-sectors:05", "procurement-sectors:08"]);
    expect(plan.execution).toBe("sequential");
  });
  it.each([
    { ...request, primary: "00" }, { ...request, secondary: "05" }, { ...request, year: currentDecisionYear() + 1 },
    { ...request, template_id: "SELECT *" }, { ...request, sql: "SELECT *" }, { ...request, product: "software" },
  ])("rejects unknown source, SQL, inferred product filters or bad scope", input => {
    expect(() => planDecisionMission(input, catalog())).toThrow();
  });
  it("requires every needed recipe to be actually released", () => {
    const value = catalog(); value.recipes = value.recipes.filter(item => item.recipe_id !== "procurement-sectors");
    expect(() => planDecisionMission(request, value)).toThrow("MISSION_RECIPE_UNAVAILABLE");
  });
  it("does not fetch before plan validation", async () => {
    const read = vi.fn(source);
    await expect(runDecisionMission({ ...request, primary: "00" }, catalog(), signal(), () => {}, read)).rejects.toThrow();
    expect(read).not.toHaveBeenCalled();
  });
});

describe("decision brief execution and evidence", () => {
  it("executes sequentially, compares exact scope and retains receipts on every observation", async () => {
    let active = 0, peak = 0;
    const progress: number[] = [];
    const read = vi.fn(async (input: MissionRead) => { active++; peak = Math.max(peak, active); await Promise.resolve(); active--; return source(input); });
    const result = await runDecisionMission(request, catalog(), signal(), item => progress.push(item.completed), read);
    expect(peak).toBe(1); expect(read).toHaveBeenCalledTimes(4);
    expect(progress).toEqual([0, 1, 2, 3, 4]);
    expect(result.status).toBe("ready_for_review"); expect(result.conclusion).toBe("human_review_required");
    expect(result.comparisons).toHaveLength(2); expect(result.observations).toHaveLength(4);
    expect(result.observations.every(item => item.source_evidence.length === 2 && item.unit && item.change_percent === 0)).toBe(true);
    expect(result.unanswered_questions.some(item => item.includes("CIIU"))).toBe(true);
  });
  it("does not invent zero or drop other results when one read fails", async () => {
    const result = await runDecisionMission(request, catalog(), signal(), () => {}, async read => {
      if (read.recipe_id === "procurement-methods" && read.department === "08") throw new Error("raw-sensitive-untrusted-message");
      return source(read);
    });
    expect(result.status).toBe("partial"); expect(result.comparisons).toHaveLength(1);
    expect(result.outcomes[1]).toMatchObject({ status: "failed", result: null, safe_code: "MISSION_READ_FAILED" });
    expect(JSON.stringify(result)).not.toContain("raw-sensitive-untrusted-message");
  });
  it.each(["DECISION_FILL_BUSY", "DECISION_QUERY_BUDGET", "HTTP_429", "RATE_LIMITED"])("stops further calls on %s without retries", async code => {
    const read = vi.fn(async () => { throw new Error(`Safe provider error (${code})`); });
    const result = await runDecisionMission(request, catalog(), signal(), () => {}, read);
    expect(read).toHaveBeenCalledTimes(1); expect(result.status).toBe("unavailable");
    expect(result.outcomes.slice(1).every(item => item.status === "not_attempted")).toBe(true);
  });
  it("preserves completed results after cancellation, with no later calls", async () => {
    const controller = new AbortController(), read = vi.fn(async (input: MissionRead) => { controller.abort(); return source(input); });
    const result = await runDecisionMission(request, catalog(), controller.signal, () => {}, read);
    expect(result.status).toBe("cancelled"); expect(read).toHaveBeenCalledTimes(1);
    expect(result.outcomes[0]?.status).toBe("succeeded"); expect(result.observations).toHaveLength(1);
    expect(result.outcomes.slice(1).every(item => item.status === "not_attempted")).toBe(true);
  });
  it("does nothing when already cancelled", async () => {
    const controller = new AbortController(); controller.abort(); const read = vi.fn(source);
    const result = await runDecisionMission(request, catalog(), controller.signal, () => {}, read);
    expect(result.status).toBe("cancelled"); expect(read).not.toHaveBeenCalled();
  });
  it("rejects valid-looking results for a different department", async () => {
    const result = await runDecisionMission({ ...request, secondary: null }, catalog(), signal(), () => {}, read => source({ ...read, department: "08" }));
    expect(result.status).toBe("unavailable"); expect(result.observations).toEqual([]);
    expect(result.outcomes.every(item => item.safe_code === "DECISION_RESPONSE_INVALID")).toBe(true);
  });
  it.each(["missing_context", "stale", "quality", "empty", "missing_metric", "missing_period"])("marks %s as limited rather than complete", async kind => {
    const result = await runDecisionMission({ ...request, secondary: null }, catalog(), signal(), () => {}, async read => {
      const value = await source(read);
      if (kind === "missing_context") value.territory_context = null;
      if (kind === "stale") value.cache_status = "stale";
      if (kind === "quality") value.rows[0]!.warnings.push("SOURCE_QUALITY_WARNING");
      if (kind === "empty") { value.rows = []; value.empty_periods = [2023, 2024]; value.evidence.forEach(item => item.group_count = 0); }
      if (kind === "missing_metric") value.territory_context!.metrics = [];
      if (kind === "missing_period") value.territory_context!.metrics![0]!.rows.pop();
      return value;
    });
    expect(result.status).toBe("partial");
  });
  it("never invents a tourism cohort growth rate", async () => {
    const result = await runDecisionMission({ ...request, template_id: "tourism-landscape", secondary: null }, catalog(), signal(), () => {}, source);
    expect(result.observations[0]).toMatchObject({ prior_value: null, change_percent: null });
  });
  it("derives crop changes from exact source row grain, without mutating input", async () => {
    const value = response(); const before = JSON.stringify(value);
    const result = await runDecisionMission({ ...request, template_id: "agricultural-supply", secondary: null }, catalog(), signal(), () => {}, async () => value);
    expect(result.observations[0]).toMatchObject({ value: 45, prior_value: 30, change_percent: 50, unit: "toneladas" });
    expect(JSON.stringify(value)).toBe(before);
  });
});
