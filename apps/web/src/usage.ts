import { z } from "zod";
import { canonicalHash } from "./opportunities";
import { operationsRequest } from "./operations-client";

const id = z.string().min(1).max(160).regex(/^[A-Za-z0-9][A-Za-z0-9._:-]*$/);
const hash = z.string().regex(/^[a-f0-9]{64}$/);
const period = z.string().regex(/^20[0-9]{2}-(?:0[1-9]|1[0-2])$/);
const count = z.number().int().nonnegative();
const datetime = z.string().datetime({ offset: true });
const metric = z.enum(["billable_units", "run_attempts"]), scope = z.enum(["workspace", "service_account"]);
const outcome = z.enum(["completed", "partial", "failed", "cancelled", "interrupted", "reused", "refused"]);
export const refusalSchema = z.strictObject({ code: z.literal("USAGE_BUDGET_EXHAUSTED"), budget_id: id, scope, credential_id: id.nullable(), metric, period, limit: count, consumed: count, reserved: count, required: z.number().int().min(1).max(100) });
export const attemptSchema = z.strictObject({ schema_version: z.literal("usage-attempt/1"), attempt_id: id, tenant_id: id, logical_key: z.string().min(1).max(300), attempt_number: z.number().int().positive(), workflow: z.enum(["batch_refresh", "watch_refresh", "interactive_screening"]), resource_id: id, case_id: id, case_revision: z.number().int().positive().nullable(), outcome, units: z.union([z.literal(0), z.literal(1)]), already_billed: z.boolean(), source_calls: z.number().int().min(0).max(2).nullable(), sources: z.array(z.string().min(1).max(500)).max(20), principal_id: id, initiator: z.enum(["member", "service_account", "scheduler"]), credential_id: id.nullable(), trace_id: z.string().regex(/^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$/), error_code: z.string().regex(/^[A-Z][A-Z0-9_]{1,119}$/).nullable(), refusal: refusalSchema.nullable(), period, occurred_at: datetime, sha256: hash });
export const budgetSchema = z.strictObject({ schema_version: z.literal("usage-budget/1"), budget_id: id, tenant_id: id, revision: z.number().int().positive(), scope, credential_id: id.nullable(), metric, period: z.literal("calendar_month"), limit: count.nullable(), reason: z.string().min(10).max(1000), updated_by: id, updated_at: datetime, previous_sha256: hash.nullable(), sha256: hash });
const statusSchema = z.strictObject({ budget: budgetSchema, period, consumed: count, reserved: count, remaining: count.nullable(), state: z.enum(["within_budget", "exhausted", "no_limit"]) });
const breakdownSchema = z.strictObject({ key: z.string().min(1).max(500), attempts: count, units: count, retries: count, completed: count, partial: count, failed: count, cancelled: count, interrupted: count, reused: count, refused: count, known_source_calls: count.nullable(), unknown_source_call_attempts: count.nullable() });
export const summarySchema = z.strictObject({ schema_version: z.literal("usage-summary/1"), tenant_id: id, period, timezone: z.literal("America/Bogota"), starts_at: datetime, ends_at: datetime, generated_at: datetime, totals: breakdownSchema, by_workflow: z.array(breakdownSchema).max(10), by_source: z.array(breakdownSchema).max(200), by_initiator: z.array(breakdownSchema).max(200), by_initiator_truncated: z.boolean(), budgets: z.array(statusSchema).max(200), expired_reservations: count, pricing: z.strictObject({ configured: z.literal(false), statement: z.string() }), policy: z.string() });
const attemptPageSchema = z.strictObject({ items: z.array(attemptSchema).max(100), next_cursor: z.string().nullable() });
const budgetPageSchema = z.strictObject({ items: z.array(budgetSchema).max(50), next_cursor: z.string().nullable() });
export const admissionSchema = z.strictObject({ period, units: z.number().int().min(1).max(100), admitted: z.boolean(), refusal: refusalSchema.nullable(), budgets: z.array(statusSchema).max(10) });
export type UsageAttempt = z.infer<typeof attemptSchema>;
export type UsageBudget = z.infer<typeof budgetSchema>;
export type UsageSummary = z.infer<typeof summarySchema>;
export type UsageBreakdown = z.infer<typeof breakdownSchema>;
export type BudgetCommand = { expected_revision: number | null; scope: z.infer<typeof scope>; credential_id: string | null; metric: z.infer<typeof metric>; limit: number | null; reason: string };

export const outcomeLabels: Record<z.infer<typeof outcome>, string> = { completed: "Completada", partial: "Parcial o incompleta", failed: "Fallida", cancelled: "Cancelada en curso", interrupted: "Interrumpida", reused: "Reutilizada sin nueva consulta", refused: "Rechazada por presupuesto" };
export const workflowLabels = { batch_refresh: "Revisión por lotes", watch_refresh: "Monitoreo programado o manual", interactive_screening: "Verificación individual" } as const;
export const metricLabels = { billable_units: "Unidades completadas", run_attempts: "Intentos iniciados" } as const;
export const initiatorLabels = { member: "Miembro", service_account: "Cuenta de servicio", scheduler: "Programación" } as const;

async function verified<T extends { sha256: string; tenant_id: string }>(value: T, tenant: string, code: string) {
  const { sha256, ...payload } = value;
  if (value.tenant_id !== tenant || await canonicalHash(payload) !== sha256) throw new Error(code);
  return value;
}
export const verifyAttempt = (raw: unknown, tenant: string) => verified(attemptSchema.parse(raw), tenant, "USAGE_ATTEMPT_INTEGRITY_INVALID");
export const verifyBudget = (raw: unknown, tenant: string) => verified(budgetSchema.parse(raw), tenant, "USAGE_BUDGET_INTEGRITY_INVALID");

export async function usageSummary(token: string, tenant: string, month?: string) {
  const value = summarySchema.parse(await operationsRequest(token, `/v1/usage/summary${month ? `?period=${period.parse(month)}` : ""}`));
  if (value.tenant_id !== tenant || month && value.period !== month) throw new Error("USAGE_SCOPE_MISMATCH");
  await Promise.all(value.budgets.map(item => verifyBudget(item.budget, tenant)));
  return value;
}
export async function usageAttempts(token: string, tenant: string, month: string, filter = "all", cursor?: string) {
  const query = new URLSearchParams({ period: period.parse(month), outcome: filter, limit: "25", ...(cursor ? { cursor } : {}) });
  const page = attemptPageSchema.parse(await operationsRequest(token, `/v1/usage/attempts?${query}`));
  const items = await Promise.all(page.items.map(item => verifyAttempt(item, tenant)));
  if (items.some(item => item.period !== month)) throw new Error("USAGE_SCOPE_MISMATCH");
  return { ...page, items };
}
export async function usageAdmission(token: string, units: number, tenant?: string) {
  const value = admissionSchema.parse(await operationsRequest(token, `/v1/usage/admission?units=${z.number().int().min(1).max(100).parse(units)}`));
  if (value.units !== units || value.admitted === (value.refusal !== null)) throw new Error("USAGE_SCOPE_MISMATCH");
  if (tenant) await Promise.all(value.budgets.map(item => verifyBudget(item.budget, tenant)));
  return value;
}
export async function budgetHistory(token: string, tenant: string, budgetId: string, before?: number) {
  id.parse(budgetId);
  const page = budgetPageSchema.parse(await operationsRequest(token, `/v1/usage/budgets/${budgetId}/history?${new URLSearchParams({ limit: "20", ...(before ? { before: String(before) } : {}) })}`));
  const items = await Promise.all(page.items.map(item => verifyBudget(item, tenant)));
  if (items.some(item => item.budget_id !== budgetId)) throw new Error("USAGE_SCOPE_MISMATCH");
  return { ...page, items };
}

const storageKey = (tenant: string, actor: string) => `cpdi-usage-operation:${tenant}:${actor}`;
const markerSchema = z.strictObject({ key: z.string().uuid(), digest: hash, budget_id: id });
export function pendingBudget(tenant: string, actor: string) { const raw = sessionStorage.getItem(storageKey(tenant, actor)); return raw ? markerSchema.parse(JSON.parse(raw)) : null; }
export function budgetIdentifier(body: Pick<BudgetCommand, "scope" | "metric" | "credential_id">) { return `budget:${body.scope}:${body.credential_id ?? "workspace"}:${body.metric}`; }
async function readback(token: string, tenant: string, saved: UsageBudget) {
  const latest = (await budgetHistory(token, tenant, saved.budget_id, saved.revision + 1)).items[0];
  if (!latest || latest.revision !== saved.revision || latest.sha256 !== saved.sha256) throw new Error("USAGE_READBACK_MISMATCH");
  return latest;
}
/** Only the key, digest and budget identity are kept in session storage, never the reason. */
export async function setBudget(token: string, tenant: string, actor: string, input: BudgetCommand) {
  const body = { ...input, reason: input.reason.trim() };
  const digest = await canonicalHash({ action: "set_budget", body }), key = storageKey(tenant, actor), budgetId = budgetIdentifier(body);
  const pending = pendingBudget(tenant, actor);
  if (pending && (pending.digest !== digest || pending.budget_id !== budgetId)) throw new Error("USAGE_RECONCILE_REQUIRED");
  const marker = pending ?? { key: crypto.randomUUID(), digest, budget_id: budgetId };
  sessionStorage.setItem(key, JSON.stringify(marker));
  let saved: UsageBudget;
  try { saved = await verifyBudget(await operationsRequest(token, "/v1/usage/budgets", body, marker.key), tenant); }
  catch (error) {
    if (error instanceof Error && /^(?:USAGE_BUDGET_VERSION_CONFLICT|USAGE_BUDGET_UNCHANGED|USAGE_CREDENTIAL_UNKNOWN|REQUEST_VALIDATION_FAILED|PERMISSION_DENIED)$/.test(error.message)) sessionStorage.removeItem(key);
    throw error;
  }
  if (saved.budget_id !== budgetId || saved.updated_by !== actor || saved.limit !== body.limit || saved.revision !== (body.expected_revision ?? 0) + 1) throw new Error("USAGE_SCOPE_MISMATCH");
  const reopened = await readback(token, tenant, saved);
  sessionStorage.removeItem(key); return reopened;
}
export async function reconcileBudget(token: string, tenant: string, actor: string) {
  const pending = pendingBudget(tenant, actor); if (!pending) throw new Error("USAGE_PENDING_REQUIRED");
  const saved = await verifyBudget(await operationsRequest(token, `/v1/usage-operations/${pending.key}?request_sha256=${pending.digest}`), tenant);
  if (saved.budget_id !== pending.budget_id || saved.updated_by !== actor) throw new Error("USAGE_SCOPE_MISMATCH");
  const reopened = await readback(token, tenant, saved);
  sessionStorage.removeItem(storageKey(tenant, actor)); return reopened;
}
export function currentPeriod(now = new Date()) {
  // Bogotá keeps a fixed UTC-05:00 offset, matching the server's calendar months.
  return new Date(now.getTime() - 5 * 3600 * 1000).toISOString().slice(0, 7);
}
export function shiftPeriod(value: string, months: number) {
  const [year, month] = period.parse(value).split("-").map(Number) as [number, number];
  const index = year * 12 + month - 1 + months;
  return `${Math.floor(index / 12)}-${String(index % 12 + 1).padStart(2, "0")}`;
}
