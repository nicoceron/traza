import { z } from "zod";
import { RATE_LIMITED, rateLimitedError, rateLimitMessage } from "./rate-limit";

export const recipeIds = ["crop-supply", "tourism-register", "public-contracts", "procurement-methods", "procurement-sectors"] as const;
const recipeId = z.enum(recipeIds);
export function currentDecisionYear(now: Date = new Date()): number {
  const value = Number(
    new Intl.DateTimeFormat("en-CA", { year: "numeric", timeZone: "America/Bogota" }).format(now),
  );
  return Number.isInteger(value) && value >= 2025 ? value : 2025;
}
const year = z.number().int().min(2021).refine(value => value <= currentDecisionYear(), "DECISION_YEAR_FUTURE");
const count = z.number().int().nonnegative().max(Number.MAX_SAFE_INTEGER);
const amount = z.number().nonnegative().nullable();
const label = z.string().max(300).nullable();
const digest = z.string().regex(/^[a-f0-9]{64}$/);
const department = z.strictObject({ code: z.string().regex(/^\d{2}$/), name: z.string() });
// Wire assertions mirror P20, not user-provided or metadata-inferred mappings.
const procurementUnits = { records: "filas fuente", contracts: "contratos distintos dentro del grupo", value_cop: "COP nominales; solo si no hay IDs duplicados" };
const recipeContracts = {
  "crop-supply": { dataset: "uejq-wxrr", dimensions: ["crop_code", "crop", "physical_state", "cycle"], numbers: ["records", "production_tonnes", "harvested_hectares"], units: { records: "filas fuente", production_tonnes: "toneladas", harvested_hectares: "hectáreas", yield_t_ha: "toneladas/hectárea" } },
  "tourism-register": { dataset: "thwd-ivmp", dimensions: ["category", "registration_status"], numbers: ["records", "registrations"], units: { records: "filas fuente", registrations: "RNT distintos dentro del grupo" } },
  "public-contracts": { dataset: "jbjy-vk9h", dimensions: ["category"], numbers: ["records", "contracts", "value_cop"], units: procurementUnits },
  "procurement-methods": { dataset: "jbjy-vk9h", dimensions: ["procurement_method"], numbers: ["records", "contracts", "value_cop"], units: procurementUnits },
  "procurement-sectors": { dataset: "jbjy-vk9h", dimensions: ["buyer_sector"], numbers: ["records", "contracts", "value_cop"], units: procurementUnits },
};
export const decisionRecipeSchema = z.strictObject({
  recipe_id: recipeId, title: z.string(), dataset_id: z.string().regex(/^[a-z0-9]{4}-[a-z0-9]{4}$/),
  source_url: z.string().regex(/^https:\/\/www\.datos\.gov\.co\/d\/[a-z0-9]{4}-[a-z0-9]{4}$/),
  version: z.literal("decision-reads/4"), dimensions: z.array(z.string()), numbers: z.array(z.string()),
  units: z.record(z.string(), z.string()), limitations: z.array(z.string()),
  years: z.array(year), status: z.literal("bounded_live_read"),
}).superRefine((recipe, ctx) => {
  const expected = recipeContracts[recipe.recipe_id];
  const units = Object.entries(expected.units);
  const validYears = recipe.years.length >= 4 && recipe.years[0] === 2022 && recipe.years[recipe.years.length - 1]! <= currentDecisionYear() && recipe.years.every((item, index) => item === 2022 + index);
  if (recipe.dataset_id !== expected.dataset || recipe.source_url !== `https://www.datos.gov.co/d/${expected.dataset}` || JSON.stringify(recipe.dimensions) !== JSON.stringify(expected.dimensions) || JSON.stringify(recipe.numbers) !== JSON.stringify(expected.numbers) || Object.keys(recipe.units).length !== units.length || units.some(([key, unit]) => recipe.units[key] !== unit) || !validYears) ctx.addIssue({ code: "custom", message: "DECISION_RECIPE_SCHEMA_MISMATCH" });
});
export const decisionCatalogSchema = z.strictObject({
  version: z.literal("decision-reads/4"), recipes: z.array(decisionRecipeSchema), departments: z.array(department),
  retention: z.strictObject({ cache_seconds: z.literal(21600), scratch_seconds: z.literal(0), evidence: z.literal("immutable_aggregate_responses_and_results") }),
  not_implemented: z.array(z.string()),
});
const common = { year, records: count, warnings: z.array(z.string()) };
const procurement = { ...common, contracts: count, value_cop: amount, value_count: count };
const decisionRowSchema = z.discriminatedUnion("kind", [
  z.strictObject({ ...common, kind: z.literal("crop-supply"), crop_code: label, crop: label, physical_state: label, cycle: label, production_tonnes: amount, harvested_hectares: amount, production_count: count, area_count: count, yield_t_ha: amount }),
  z.strictObject({ ...common, kind: z.literal("tourism-register"), category: label, registration_status: label, registrations: count }),
  z.strictObject({ ...procurement, kind: z.literal("public-contracts"), category: label }),
  z.strictObject({ ...procurement, kind: z.literal("procurement-methods"), procurement_method: label }),
  z.strictObject({ ...procurement, kind: z.literal("procurement-sectors"), buyer_sector: label }),
]);
const comparison = z.strictObject({
  metric: z.enum(["production_tonnes", "contracts"]), previous_year: year, year, previous: amount, current: amount,
  change_percent: z.number().nullable(), comparison_status: z.enum(["comparable", "missing_or_zero_baseline", "methodology_break"]),
  crop_code: label.optional(), crop: label.optional(), physical_state: label.optional(), cycle: label.optional(),
  category: label.optional(), procurement_method: label.optional(), buyer_sector: label.optional(),
});
const contextSchema = z.strictObject({
  status: z.enum(["aligned_context", "partial_context", "no_matching_periods", "unavailable"]),
  join_basis: z.literal("explicit_department_code_and_reference_year").nullable().optional(),
  geography: z.record(z.string(), z.unknown()).nullable().optional(),
  metrics: z.array(z.looseObject({ metric_version_id: z.string(), rows: z.array(z.record(z.string(), z.unknown())), evidence: z.array(z.unknown()) })).max(3).optional(),
  missing_metrics: z.array(z.string()).optional(), missing_periods: z.record(z.string(), z.array(year)).optional(),
  source_revision_ids: z.array(z.string()).optional(), caveats: z.array(z.string()).optional(), safe_code: z.string().nullable().optional(),
});
const decisionRecordObject = z.strictObject({
  schema_version: z.literal("decision-reads/4"), run_id: z.string().regex(/^decision-[a-f0-9]{32}$/),
  recipe: decisionRecipeSchema, department, year: year.min(2022), rows: z.array(decisionRowSchema).max(2000),
  comparisons: z.array(comparison).max(1000),
  evidence: z.array(z.strictObject({
    source_url: z.string(), dataset_id: z.string(), year, retrieved_at: z.iso.datetime({ offset: true }),
    body_sha256: digest, size_bytes: count.max(2097152), query: z.array(z.tuple([z.string(), z.string()])),
    group_count: count.max(1000), revision_id: z.string(), manifest_sha256: digest,
  })).length(2),
  empty_periods: z.array(year), coverage: z.literal("bounded_source_aggregate_not_universal"),
  scratch_removed: z.literal(true), created_at: z.iso.datetime({ offset: true }),
});
function validateDecisionRecord(result: z.infer<typeof decisionRecordObject>, ctx: z.RefinementCtx) {
  const years = [result.year - 1, result.year];
  const sameSource = result.recipe.source_url === `https://www.datos.gov.co/d/${result.recipe.dataset_id}`;
  const sameRows = result.rows.every(row => row.kind === result.recipe.recipe_id && years.includes(row.year));
  const grains = new Set(result.rows.map(row => JSON.stringify([row.year, ...result.recipe.dimensions.map(d => (row as Record<string, unknown>)[d])])));
  const sameEvidence = years.every(period => result.evidence.filter(e => e.year === period).length === 1)
    && result.evidence.every(e => e.source_url === result.recipe.source_url && e.dataset_id === result.recipe.dataset_id && e.group_count === result.rows.filter(row => row.year === e.year).length);
  const empty = years.filter(period => !result.rows.some(row => row.year === period));
  const sameEmpty = JSON.stringify([...result.empty_periods].sort()) === JSON.stringify(empty.sort());
  if (!sameSource || !sameRows || !sameEvidence || !sameEmpty || grains.size !== result.rows.length) ctx.addIssue({ code: "custom", message: "DECISION_EVIDENCE_SCOPE_MISMATCH" });
  if (result.recipe.recipe_id === "tourism-register" && result.comparisons.length) ctx.addIssue({ code: "custom", message: "DECISION_COHORT_COMPARISON_FORBIDDEN" });
}
export const decisionRecordSchema = decisionRecordObject.superRefine(validateDecisionRecord);
export const decisionResultSchema = decisionRecordObject.extend({
  cache_status: z.enum(["fetched", "reused", "stale"]), upstream_error: z.string().nullable(),
  served_at: z.iso.datetime({ offset: true }), territory_context: contextSchema.nullable().optional(),
  retained_result_sha256: digest.nullable().optional(),
}).superRefine(validateDecisionRecord);

export type DecisionRecipe = z.infer<typeof decisionRecipeSchema>;
export type DecisionCatalog = z.infer<typeof decisionCatalogSchema>;
export type DecisionResult = Omit<z.infer<typeof decisionResultSchema>, "rows" | "comparisons"> & {
  rows: (z.infer<typeof decisionRowSchema> & Record<string, unknown>)[];
  comparisons: (z.infer<typeof comparison> & Record<string, unknown>)[];
};

export function parseDecisionResult(value: unknown): DecisionResult {
  const parsed = decisionResultSchema.safeParse(value);
  if (!parsed.success) throw new Error("Respuesta de análisis inválida (DECISION_RESPONSE_INVALID). No se mostraron datos sin validar.");
  return parsed.data;
}

export async function decisionRead<T extends DecisionCatalog | DecisionResult>(path: string, parameters: Record<string, string> = {}, signal?: AbortSignal): Promise<T> {
  const query = new URLSearchParams({ path, ...parameters });
  const response = await fetch(`/api/cpdi-public?${query}`, { ...(signal ? { signal } : {}), credentials: "omit", redirect: "error", headers: { Accept: "application/json" } });
  const limited = rateLimitedError(response);
  if (limited) throw new Error(`${rateLimitMessage(limited.retryAfterSeconds)} (${RATE_LIMITED})`);
  let value: unknown;
  try { value = await response.json(); } catch { throw new Error("La fuente no devolvió JSON válido (DECISION_RESPONSE_INVALID)."); }
  if (!response.ok) {
    const error = z.object({ error: z.object({ safe_message: z.string(), code: z.string() }) }).safeParse(value);
    throw new Error(error.success ? `${error.data.error.safe_message} (${error.data.error.code})` : `Análisis no disponible (${response.status})`);
  }
  if (path === "/v1/decisions") {
    const parsed = decisionCatalogSchema.safeParse(value);
    if (!parsed.success) throw new Error("Catálogo de análisis incompatible (DECISION_RESPONSE_INVALID).");
    return parsed.data as T;
  }
  const result = parseDecisionResult(value);
  if (path !== `/v1/decisions/${result.recipe.recipe_id}` || parameters.department !== result.department.code || Number(parameters.year) !== result.year) {
    throw new Error("El resultado no corresponde a la selección (DECISION_RESPONSE_SCOPE_MISMATCH).");
  }
  return result as T;
}

export function decisionRows(result: DecisionResult, period: number, term: string) {
  const normalized = term.toLocaleLowerCase("es-CO").trim();
  return result.rows.filter(row => row.year === period && (!normalized || result.recipe.dimensions.some(key => String(row[key] ?? "").toLocaleLowerCase("es-CO").includes(normalized))));
}

export type TerritoryPair = { primary: DecisionResult; comparison: DecisionResult | null; comparisonError: string | null };
export async function readTerritoryPair(recipe: string, primary: string, secondary: string, year: number, signal: AbortSignal): Promise<TerritoryPair> {
  // Sequential fills share the existing one-worker cache. Never fan out across 33 departments.
  if (primary === secondary) throw new Error("Elige dos departamentos diferentes.");
  const path = `/v1/decisions/${recipe}`;
  const first = await decisionRead<DecisionResult>(path, { department: primary, year: String(year) }, signal);
  signal.throwIfAborted();
  try {
    const second = await decisionRead<DecisionResult>(path, { department: secondary, year: String(year) }, signal);
    return { primary: first, comparison: second, comparisonError: null };
  } catch (error) {
    signal.throwIfAborted();
    return { primary: first, comparison: null, comparisonError: String(error) };
  }
}

export function compareTerritories(first: DecisionResult, second: DecisionResult, period: number) {
  if (first.recipe.recipe_id !== second.recipe.recipe_id || first.recipe.version !== second.recipe.version || first.recipe.dataset_id !== second.recipe.dataset_id || first.year !== second.year || first.department.code === second.department.code || JSON.stringify(first.recipe.dimensions) !== JSON.stringify(second.recipe.dimensions) || JSON.stringify(first.recipe.units) !== JSON.stringify(second.recipe.units) || ![first.year - 1, first.year].includes(period)) {
    throw new Error("Comparación incompatible: fuente, receta, unidades, territorio o periodo.");
  }
  const dimensions = first.recipe.dimensions;
  const key = (row: Record<string, unknown>) => JSON.stringify(dimensions.map(name => row[name]));
  const a = new Map(decisionRows(first, period, "").map(row => [key(row), row]));
  const b = new Map(decisionRows(second, period, "").map(row => [key(row), row]));
  const metric = first.recipe.recipe_id === "crop-supply" ? "production_tonnes" : first.recipe.recipe_id === "tourism-register" ? "registrations" : "contracts";
  return [...new Set([...a.keys(), ...b.keys()])].map(group => {
    const left = a.get(group), right = b.get(group), row = left ?? right!;
    const sameGrain = dimensions.every(name => row[name] !== null);
    const leftValue = left?.[metric] as number | null | undefined, rightValue = right?.[metric] as number | null | undefined;
    return { group: dimensions.map(name => String(row[name] ?? "Sin etiqueta")).join(" · "), metric, unit: first.recipe.units[metric], left: leftValue ?? null, right: rightValue ?? null,
      status: sameGrain && leftValue != null && rightValue != null ? "comparable" : "missing_or_ambiguous_group",
    };
  });
}

export const daneComparisonFields = [
  { metric: "profile-dane-department-gdp-v2", field: "annual_real_growth_percent", label: "Crecimiento real del PIB", unit: "% anual" },
  { metric: "profile-dane-department-gdp-v2", field: "current_price_cop_billions", label: "PIB a precios corrientes", unit: "miles de millones COP" },
  { metric: "profile-dane-department-population-v2", field: "total_population", label: "Población proyectada", unit: "personas" },
  { metric: "profile-dane-department-poverty-v1", field: "monetary_poverty_percent", label: "Pobreza monetaria", unit: "% de población" },
] as const;

export function compareDaneContext(first: DecisionResult, second: DecisionResult, period: number) {
  if (first.year !== second.year || first.department.code === second.department.code || ![first.year - 1, first.year].includes(period)) throw new Error("Comparación DANE incompatible: territorio o periodo.");
  const value = (result: DecisionResult, metricId: string, field: string) => {
    const context = result.territory_context;
    const geo = context?.geography;
    if (!context || !["aligned_context", "partial_context"].includes(context.status) || geo?.scheme !== "DIVIPOLA" || geo?.level !== "department" || geo?.code !== result.department.code || !geo.geography_version_id) return null;
    const metrics = context.metrics?.filter(item => item.metric_version_id === metricId) ?? [];
    if (metrics.length !== 1) return null;
    const rows = metrics[0]?.rows.filter(row => String(row.period) === String(period)) ?? [];
    const candidate = rows.length === 1 ? rows[0]?.[field] : null;
    return typeof candidate === "number" && Number.isFinite(candidate) ? candidate : null;
  };
  const firstVersion = first.territory_context?.geography?.geography_version_id;
  const secondVersion = second.territory_context?.geography?.geography_version_id;
  const sameVersion = typeof firstVersion === "string" && Boolean(firstVersion) && firstVersion === secondVersion;
  return daneComparisonFields.map(item => ({ ...item,
    left: sameVersion ? value(first, item.metric, item.field) : null,
    right: sameVersion ? value(second, item.metric, item.field) : null,
    status: sameVersion ? "exact_period_context" : firstVersion && secondVersion ? "geography_version_mismatch" : "context_unavailable",
  }));
}
