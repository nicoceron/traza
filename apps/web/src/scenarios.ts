import { z } from "zod";
import { canonicalHash } from "./opportunities";

const text = z.string().trim().min(1).max(1000);
const key = z.string().regex(/^[a-z][a-z0-9_]{0,59}$/);
const date = z.iso.date();
const digest = z.string().regex(/^[a-f0-9]{64}$/);
// Arithmetic belongs to the server Decimal implementation. No parseFloat coercion.
export const scenarioDecimal = z.string().regex(/^(?:0|[1-9]\d{0,15})(?:\.\d{1,8})?$/, "Escribe un número no negativo; hasta ocho decimales, con punto decimal.")
  .refine(value => value.replace(/^0+|\./g, "").length <= 24, "Máximo 24 dígitos.");
export const scenarioUnitSchema = z.enum(["m2", "surface_ratio", "coats", "m2_per_litre", "fraction", "rooms", "days", "kg_per_occupied_room_night", "money", "delivered_units"]);
export const scenarioInputSchema = z.strictObject({
  value: scenarioDecimal, unit: scenarioUnitSchema, origin: z.enum(["customer_record", "assumption", "source_reference", "proxy"]),
  explanation: text, locator: text, source_id: text.nullable(), source_revision: text.nullable(),
  valid_from: date, valid_until: date, geography: text, universe: text,
});
export const scenarioScopeSchema = z.strictObject({ question: text, geography: text.max(300), universe: text, period_start: date, period_end: date, as_of: date });
const sensitivitySchema = z.strictObject({ input_key: key, low: scenarioDecimal, high: scenarioDecimal });
const common = {
  schema_version: z.literal("scenario-input/1"), title: z.string().trim().min(3).max(200), scope: scenarioScopeSchema,
  inputs: z.record(key, scenarioInputSchema), sensitivity: z.array(sensitivitySchema).max(10),
};
export const scenarioCostSchema = z.strictObject({
  cost_id: key, kind: z.enum(["product", "freight", "handling", "tax"]), amount: scenarioInputSchema,
  currency: z.string().regex(/^[A-Z]{3}$/), delivery_basis: text,
  tax_basis: z.enum(["excluded", "included", "not_applicable"]), tax_code: key.nullable(), applies_to: z.array(key).max(20),
});
export const scenarioRequestSchema = z.discriminatedUnion("template", [
  z.strictObject({ ...common, template: z.literal("paint"), area_basis: z.enum(["measured_existing_surface", "specified_construction_scope"]), area_eligibility: text }),
  z.strictObject({ ...common, template: z.literal("laundry") }),
  z.strictObject({ ...common, template: z.literal("delivered_cost"), currency: z.string().regex(/^[A-Z]{3}$/), delivered_unit: z.string().trim().min(1).max(80), delivery_basis: text, costs: z.array(scenarioCostSchema).min(2).max(20) }),
]);
export type ScenarioRequest = z.infer<typeof scenarioRequestSchema>;
export type ScenarioInput = z.infer<typeof scenarioInputSchema>;
export type ScenarioTemplate = ScenarioRequest["template"];
export type ScenarioCostKind = z.infer<typeof scenarioCostSchema>["kind"];
export const scenarioResultSchema = z.strictObject({
  schema_version: z.literal("scenario-result/1"), evidence_class: z.literal("scenario"),
  formula_version: z.enum(["paint/1", "laundry/1", "delivered_cost/1"]), formula: text,
  request: scenarioRequestSchema, result: z.string().regex(/^\d+(?:\.\d+)?$/), unit: text, currency: z.string().regex(/^[A-Z]{3}$/).nullable(),
  precision: z.literal("28 significant decimal digits; ROUND_HALF_EVEN"),
  sensitivity: z.array(z.strictObject({ input_key: key, low_input: scenarioDecimal, high_input: scenarioDecimal,
    low_result: z.string().regex(/^\d+(?:\.\d+)?$/), high_result: z.string().regex(/^\d+(?:\.\d+)?$/),
    interpretation: z.literal("one_input_at_a_time_not_confidence_interval"),
  })).max(10), limitations: z.array(text).min(1).max(20), input_sha256: digest, sha256: digest,
});
export type ScenarioResult = z.infer<typeof scenarioResultSchema>;

export const scenarioTemplates = {
  paint: { label: "Pintura", formula: "Área × superficie pintable × capas ÷ cobertura × (1 + desperdicio)", inputs: [
    ["area", "Área pertinente", "m2"], ["surface_ratio", "Superficie pintable / área", "surface_ratio"], ["coats", "Capas", "coats"],
    ["coverage", "Cobertura por litro", "m2_per_litre"], ["waste", "Fracción de desperdicio", "fraction"],
  ] },
  laundry: { label: "Lavandería", formula: "Habitaciones × días operativos × ocupación × kg por habitación-noche ocupada", inputs: [
    ["rooms", "Habitaciones", "rooms"], ["operating_days", "Días operativos", "days"],
    ["occupancy", "Fracción de ocupación", "fraction"], ["load", "Carga por habitación-noche ocupada", "kg_per_occupied_room_night"],
  ] },
  delivered_cost: { label: "Costo entregado", formula: "(Producto + flete + manejo elegible + impuestos no incluidos) ÷ unidades entregadas", inputs: [
    ["units", "Cantidad entregada", "delivered_units"],
  ] },
} as const;
export const scenarioOriginLabels = { customer_record: "Registro del cliente", assumption: "Supuesto del cliente", source_reference: "Referencia de fuente aportada", proxy: "Proxy de fuente: otro territorio o universo" } as const;
export const scenarioUnitLabels: Record<ScenarioInput["unit"], string> = {
  m2: "m²", surface_ratio: "m² pintables / m² de área", coats: "capas", m2_per_litre: "m² / litro por capa", fraction: "fracción de 0 a 1",
  rooms: "habitaciones", days: "días", kg_per_occupied_room_night: "kg / habitación-noche ocupada", money: "importe total en la moneda indicada", delivered_units: "unidades entregadas",
};

export function canonicalScenarioRequest(request: ScenarioRequest): ScenarioRequest {
  const parsed = scenarioRequestSchema.parse(request);
  const decimal = (value: string) => value.includes(".") ? value.replace(/0+$/, "").replace(/\.$/, "") : value;
  for (const item of Object.values(parsed.inputs)) item.value = decimal(item.value);
  for (const item of parsed.sensitivity) { item.low = decimal(item.low); item.high = decimal(item.high); }
  if (parsed.template === "delivered_cost") for (const cost of parsed.costs) cost.amount.value = decimal(cost.amount.value);
  return parsed;
}

export async function validateScenarioResult(value: unknown, expected?: ScenarioRequest): Promise<ScenarioResult> {
  const result = scenarioResultSchema.parse(value);
  const { sha256, ...payload } = result;
  if (await canonicalHash(payload) !== sha256 || await canonicalHash(result.request) !== result.input_sha256) throw new Error("SCENARIO_INTEGRITY_MISMATCH");
  if (expected && await canonicalHash(canonicalScenarioRequest(expected)) !== result.input_sha256) throw new Error("SCENARIO_SCOPE_MISMATCH");
  if (result.formula_version !== `${result.request.template}/1`) throw new Error("SCENARIO_FORMULA_MISMATCH");
  return result;
}

export type ScenarioCostSlot = { id: string; kind: ScenarioCostKind };
/** Restore only the exact retained request; no inferred business defaults. */
export function scenarioFormValues(request: ScenarioRequest): Record<string, string | string[]> {
  const result: Record<string, string | string[]> = { title: request.title, ...request.scope };
  const input = (name: string, value: ScenarioInput) => { for (const [key, item] of Object.entries(value)) if (item !== null) result[`${name}.${key}`] = item; };
  for (const [key, value] of Object.entries(request.inputs)) input(key, value);
  for (const bounds of request.sensitivity) { result[`${bounds.input_key}.low`] = bounds.low; result[`${bounds.input_key}.high`] = bounds.high; }
  if (request.template === "paint") { result.area_basis = request.area_basis; result.area_eligibility = request.area_eligibility; }
  if (request.template === "delivered_cost") {
    result.currency = request.currency; result.delivered_unit = request.delivered_unit; result.delivery_basis = request.delivery_basis;
    for (const cost of request.costs) { input(cost.cost_id, cost.amount); for (const key of ["currency", "delivery_basis", "tax_basis", "tax_code", "applies_to"] as const) if (cost[key] !== null) result[`${cost.cost_id}.${key}`] = cost[key]; }
  }
  return result;
}
export function scenarioFromForm(form: FormData, template: ScenarioTemplate, costs: readonly ScenarioCostSlot[]): ScenarioRequest {
  const read = (name: string) => { const value = form.get(name); return typeof value === "string" ? value.trim() : ""; };
  const input = (name: string, unit: ScenarioInput["unit"]) => ({
    value: read(`${name}.value`), unit, origin: read(`${name}.origin`), explanation: read(`${name}.explanation`), locator: read(`${name}.locator`),
    source_id: read(`${name}.source_id`) || null, source_revision: read(`${name}.source_revision`) || null,
    valid_from: read(`${name}.valid_from`), valid_until: read(`${name}.valid_until`), geography: read(`${name}.geography`), universe: read(`${name}.universe`),
  });
  const request = {
    schema_version: "scenario-input/1", template, title: read("title"), scope: {
      question: read("question"), geography: read("geography"), universe: read("universe"), period_start: read("period_start"), period_end: read("period_end"), as_of: read("as_of"),
    }, inputs: Object.fromEntries(scenarioTemplates[template].inputs.map(([name, , unit]) => [name, input(name, unit)])),
    sensitivity: [...scenarioTemplates[template].inputs.map(([name]) => name), ...(template === "delivered_cost" ? costs.map(cost => cost.id) : [])]
      .filter(name => read(`${name}.low`) !== "" || read(`${name}.high`) !== "")
      .map(name => ({ input_key: name, low: read(`${name}.low`), high: read(`${name}.high`) })),
  };
  if (template === "paint") return scenarioRequestSchema.parse({ ...request, area_basis: read("area_basis"), area_eligibility: read("area_eligibility") });
  if (template === "delivered_cost") return scenarioRequestSchema.parse({ ...request, currency: read("currency"), delivered_unit: read("delivered_unit"), delivery_basis: read("delivery_basis"), costs: costs.map(cost => ({
    cost_id: cost.id, kind: cost.kind, amount: input(cost.id, "money"), currency: read(`${cost.id}.currency`), delivery_basis: read(`${cost.id}.delivery_basis`),
    tax_basis: read(`${cost.id}.tax_basis`), tax_code: read(`${cost.id}.tax_code`) || null,
    applies_to: form.getAll(`${cost.id}.applies_to`).filter((value): value is string => typeof value === "string"),
  })) });
  return scenarioRequestSchema.parse(request);
}
