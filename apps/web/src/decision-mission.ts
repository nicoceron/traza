import { z } from "zod";
import {
  compareDaneContext, compareTerritories, currentDecisionYear, daneComparisonFields, decisionCatalogSchema, decisionRead,
  parseDecisionResult, type DecisionCatalog, type DecisionResult,
} from "./decision-read";

export const missionTemplates = [
  {
    id: "public-purchasing", title: "Entender el mercado de compras públicas",
    question: "¿Cómo compra el Estado y qué sectores compradores tienen actividad en estos territorios?",
    recipes: ["procurement-methods", "procurement-sectors"],
    unanswered: ["Demanda de un producto, servicio o CIIU específico.", "Licitaciones abiertas y probabilidad de adjudicación.", "Concentración por comprador individual, pagos o ingresos de proveedores."],
  },
  {
    id: "agricultural-supply", title: "Comparar oferta agrícola y contexto",
    question: "¿Qué producción agrícola se observa y cómo cambia en estos territorios?",
    recipes: ["crop-supply"],
    unanswered: ["Demanda de consumidores, ventas, márgenes o rentabilidad futura.", "Comparación de precios por mercado o costos logísticos.", "Suma de cultivos con estados físicos o ciclos incompatibles."],
  },
  {
    id: "tourism-landscape", title: "Explorar prestadores turísticos y contexto",
    question: "¿Qué cohortes de registros turísticos se observan por categoría y estado?",
    recipes: ["tourism-register"],
    unanswered: ["Ocupación, visitantes, ventas o demanda turística.", "Stock histórico de prestadores activos o aperturas netas.", "Crecimiento calculado entre cohortes de registro."],
  },
] as const;

const requestSchema = z.strictObject({
  template_id: z.enum(["public-purchasing", "agricultural-supply", "tourism-landscape"]),
  primary: z.string().regex(/^\d{2}$/), secondary: z.string().regex(/^\d{2}$/).nullable(),
  year: z.number().int().min(2022).refine(value => value <= currentDecisionYear(), "MISSION_YEAR_FUTURE"),
}).refine(value => value.primary !== value.secondary, "Choose distinct departments");
export type MissionRequest = z.infer<typeof requestSchema>;
type RecipeId = DecisionResult["recipe"]["recipe_id"];
export type MissionRead = { recipe_id: RecipeId; department: string; year: number };
export type MissionPlan = {
  request: MissionRequest; template: typeof missionTemplates[number]; reads: MissionRead[];
  max_reads: 4; execution: "sequential"; catalog_version: DecisionCatalog["version"];
};
export type MissionOutcome = MissionRead & {
  status: "succeeded" | "failed" | "not_attempted"; safe_code: string | null; result: DecisionResult | null;
};
export type MissionProgress = { completed: number; total: number; active: MissionRead | null };
export type MissionSource = (read: MissionRead, signal: AbortSignal) => Promise<unknown>;
export type MissionClaim = {
  run_id: string; recipe_id: RecipeId; department: string; period: number;
  group: string; metric: string; value: number; unit: string;
  prior_value: number | null; change_percent: number | null;
  source_evidence: DecisionResult["evidence"]; classification: "descriptive_observation";
};
export type DecisionBrief = {
  contract: "cpdi-decision-brief/1"; generated_at: string; plan: MissionPlan;
  status: "ready_for_review" | "partial" | "unavailable" | "cancelled";
  outcomes: MissionOutcome[]; observations: MissionClaim[];
  comparisons: { recipe_id: RecipeId; period: number; groups: ReturnType<typeof compareTerritories>; dane_context: ReturnType<typeof compareDaneContext> }[];
  unanswered_questions: readonly string[]; limitations: string[];
  retention: { brief: "browser_memory_unless_exported"; source_evidence: "retained_by_existing_read_service"; scratch: "read_service_cleanup" };
  conclusion: "human_review_required";
};

/** Compile only reviewed templates. Prose and catalog labels never become SQL or joins. */
export function planDecisionMission(input: unknown, catalogInput: unknown): MissionPlan {
  const request = requestSchema.parse(input);
  const catalog = decisionCatalogSchema.parse(catalogInput);
  const template = missionTemplates.find(item => item.id === request.template_id)!;
  const departments = request.secondary ? [request.primary, request.secondary] : [request.primary];
  if (departments.some(code => catalog.departments.filter(item => item.code === code).length !== 1)) throw new Error("MISSION_DEPARTMENT_UNAVAILABLE");
  for (const id of template.recipes) {
    const recipes = catalog.recipes.filter(item => item.recipe_id === id);
    if (recipes.length !== 1 || !recipes[0]!.years.includes(request.year)) throw new Error("MISSION_RECIPE_UNAVAILABLE");
  }
  const reads = template.recipes.flatMap(recipe_id => departments.map(department => ({ recipe_id, department, year: request.year })));
  if (reads.length > 4) throw new Error("MISSION_READ_BUDGET_EXCEEDED");
  return { request, template, reads, max_reads: 4, execution: "sequential", catalog_version: catalog.version };
}

function observations(result: DecisionResult): MissionClaim[] {
  const metric = result.recipe.recipe_id === "crop-supply" ? "production_tonnes" : result.recipe.recipe_id === "tourism-register" ? "registrations" : "contracts";
  const grain = (row: Record<string, unknown>) => JSON.stringify(result.recipe.dimensions.map(key => row[key]));
  const prior = new Map(result.rows.filter(row => row.year === result.year - 1).map(row => [grain(row), row]));
  return result.rows.filter(row => row.year === result.year && typeof row[metric] === "number")
    .sort((a, b) => Number(b[metric]) - Number(a[metric])).slice(0, 5).map(row => {
      const value = Number(row[metric]);
      const baseline = prior.get(grain(row))?.[metric];
      const comparable = result.recipe.recipe_id !== "tourism-register" && result.recipe.dimensions.every(key => row[key] !== null);
      const priorValue = comparable && typeof baseline === "number" ? baseline : null;
      const change = priorValue !== null && priorValue > 0 ? (value - priorValue) / priorValue * 100 : null;
      return {
        run_id: result.run_id, recipe_id: result.recipe.recipe_id, department: result.department.code,
        period: result.year, group: result.recipe.dimensions.map(key => row[key] ?? "Sin etiqueta").join(" · "),
        metric, value, unit: result.recipe.units[metric]!, prior_value: priorValue,
        change_percent: change !== null && Number.isFinite(change) ? change : null,
        source_evidence: result.evidence.filter(item => item.year === result.year || (priorValue !== null && item.year === result.year - 1)),
        classification: "descriptive_observation" as const,
      };
    });
}

const safeErrors = new Set(["DECISION_FILL_BUSY", "DECISION_QUERY_BUDGET", "HTTP_429", "RATE_LIMITED", "DECISION_RESPONSE_INVALID", "DECISION_SOURCE_UNAVAILABLE"]);
function safeCode(error: unknown) {
  const words = error instanceof Error ? error.message.match(/[A-Z][A-Z_0-9]{3,80}/g) ?? [] : [];
  return words.find(code => safeErrors.has(code)) ?? "MISSION_READ_FAILED";
}
const defaultSource: MissionSource = (read, signal) => decisionRead<DecisionResult>(`/v1/decisions/${read.recipe_id}`, { department: read.department, year: String(read.year) }, signal);

function contextComplete(result: DecisionResult) {
  const context = result.territory_context, geo = context?.geography;
  if (context?.status !== "aligned_context" || geo?.code !== result.department.code || geo?.scheme !== "DIVIPOLA" || geo?.level !== "department" || !geo.geography_version_id) return false;
  return daneComparisonFields.every(field => {
    const metrics = context.metrics?.filter(metric => metric.metric_version_id === field.metric) ?? [];
    if (metrics.length !== 1) return false;
    return [result.year - 1, result.year].every(period => {
      const rows = metrics[0]!.rows.filter(row => String(row.period) === String(period));
      const value = rows[0]?.[field.field];
      return rows.length === 1 && typeof value === "number" && Number.isFinite(value);
    });
  });
}

/** A bounded browser composition, not a persisted agent/job or compliance decision. */
export async function runDecisionMission(input: unknown, catalog: unknown, signal: AbortSignal, onProgress: (progress: MissionProgress) => void = () => {}, source: MissionSource = defaultSource): Promise<DecisionBrief> {
  const plan = planDecisionMission(input, catalog);
  const outcomes: MissionOutcome[] = [];
  let stopCode: string | null = null;
  for (const read of plan.reads) {
    if (signal.aborted) stopCode = "MISSION_CANCELLED";
    if (stopCode) {
      outcomes.push({ ...read, status: "not_attempted", safe_code: stopCode, result: null });
      continue;
    }
    onProgress({ completed: outcomes.length, total: plan.reads.length, active: read });
    try {
      const result = parseDecisionResult(await source(read, signal));
      if (result.recipe.recipe_id !== read.recipe_id || result.department.code !== read.department || result.year !== read.year) throw new Error("DECISION_RESPONSE_INVALID");
      outcomes.push({ ...read, status: "succeeded", safe_code: null, result });
    } catch (error) {
      const code = signal.aborted ? "MISSION_CANCELLED" : safeCode(error);
      outcomes.push({ ...read, status: "failed", safe_code: code, result: null });
      // Do not turn back-pressure into retries or a fanout to other cold keys.
      if (["MISSION_CANCELLED", "DECISION_FILL_BUSY", "DECISION_QUERY_BUDGET", "HTTP_429", "RATE_LIMITED"].includes(code)) stopCode = code;
    }
  }
  onProgress({ completed: outcomes.filter(item => item.status !== "not_attempted").length, total: plan.reads.length, active: null });
  const results = outcomes.flatMap(item => item.result ? [item.result] : []);
  const comparisons: DecisionBrief["comparisons"] = [];
  if (plan.request.secondary) for (const recipe_id of plan.template.recipes) {
    const first = results.find(result => result.recipe.recipe_id === recipe_id && result.department.code === plan.request.primary);
    const second = results.find(result => result.recipe.recipe_id === recipe_id && result.department.code === plan.request.secondary);
    if (first && second) comparisons.push({ recipe_id, period: plan.request.year, groups: compareTerritories(first, second, plan.request.year), dane_context: compareDaneContext(first, second, plan.request.year) });
  }
  const limited = results.some(result => result.cache_status === "stale" || result.empty_periods.length || !contextComplete(result) || result.rows.some(row => row.warnings.length))
    || comparisons.some(comparison => comparison.dane_context.some(row => row.left === null || row.right === null));
  return {
    contract: "cpdi-decision-brief/1", generated_at: new Date().toISOString(), plan,
    status: signal.aborted ? "cancelled" : !results.length ? "unavailable" : results.length !== plan.reads.length || limited ? "partial" : "ready_for_review",
    outcomes, observations: results.flatMap(observations), comparisons,
    unanswered_questions: plan.template.unanswered, conclusion: "human_review_required",
    limitations: [
      "El estado describe la ejecución del alcance, no cobertura universal ni una decisión aprobada.",
      "No es un certificado de cumplimiento, pronóstico de demanda o recomendación de inversión.",
      "Cinco grupos principales por lectura; no sumar como total único. Una base pequeña puede exagerar cambios porcentuales.",
      "Capturas independientes; no una instantánea atómica. Sin grupo observado no significa cero.",
      "El contexto DANE es independiente y revisionado; no atribuye causalidad a los grupos fuente.",
      "No se consultaron sanciones, PEP, procesos judiciales, beneficiarios finales ni medios adversos.",
    ],
    retention: { brief: "browser_memory_unless_exported", source_evidence: "retained_by_existing_read_service", scratch: "read_service_cleanup" },
  };
}
