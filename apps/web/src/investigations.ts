import { z } from "zod";
import { buyerChannelSchema, buyerIndustrySchema } from "./buyer-intent";
import { currentDecisionYear } from "./decision-read";
import { planAnswerabilitySchema, populations } from "./market-answerability";
import { canonicalHash } from "./opportunities";
import { PrivateRequestError, privateCaseRequest } from "./private-cases";
import { pageSchema as workPageSchema, readWork, type Work } from "./workflows";

// Durable investigations: every served plan, observation and summary is re-hashed here,
// claims are re-verified against their cited observations, and only operation markers
// (key, digest, action) ever reach sessionStorage.
const id = z.string().min(1).max(160).regex(/^[A-Za-z0-9][A-Za-z0-9._:-]*$/);
const hash = z.string().regex(/^[a-f0-9]{64}$/);
const stamp = z.string().datetime({ offset: true });
const text = z.string();
const observationId = z.string().regex(/^obs-[a-f0-9]{40}$/);
const capabilityId = z.enum(["company_directory_lookup", "organization_screening", "procurement_stage_lookup", "decision_recipe_read", "consumer_survey_brief", "territory_comparison"]);
export const capabilityKeys = ["company_directory_lookup", "organization_screening", "procurement_stage_lookup", "decision:procurement-methods", "decision:procurement-sectors", "decision:public-contracts", "decision:crop-supply", "decision:tourism-register", "consumer_survey_brief", "territory_comparison"] as const;
const stepState = z.enum(["queued", "running", "succeeded", "partial", "failed", "cancelled", "skipped"]);
const runState = z.enum(["queued", "running", "succeeded", "partial", "failed", "cancelled"]);
const limitsSchema = z.strictObject({ max_rows: z.number().int(), max_bytes: z.number().int(), timeout_seconds: z.number().int(), max_source_calls: z.number().int(), cost_units: z.number().int() });
export const planInputSchema = z.strictObject({
  question: z.string().trim().min(8).max(500), subject_name: z.string().trim().min(3).max(120).nullable(), subject_nit: z.string().regex(/^[89][0-9]{8}$/).nullable(),
  department: z.string().regex(/^[0-9]{2}$/).nullable(), comparator_department: z.string().regex(/^[0-9]{2}$/).nullable(), year: z.number().int().min(2022).refine(value => value <= currentDecisionYear(), "INVESTIGATION_YEAR_FUTURE"),
  procurement_term: z.string().trim().min(3).max(80).nullable(), procurement_stages: z.array(z.enum(["plans", "processes", "contracts"])).max(3),
  requested_capabilities: z.array(z.enum(capabilityKeys)).max(10), excluded_steps: z.array(id).max(20),
  // Optional market scope; the server omits absent values so earlier plan hashes stay intact.
  population: z.enum(populations).nullable().optional(), buyer_channel: buyerChannelSchema.nullable().optional(), buyer_industry: buyerIndustrySchema.nullable().optional(),
});
const contextSchema = z.strictObject({ available: z.array(capabilityId), departments: z.record(z.string(), text) });
const stepSchema = z.strictObject({ step_id: id, ordinal: z.number().int(), capability_id: capabilityId, capability_version: text, title: text, subquestion: text, parameters: z.record(z.string(), z.union([z.string(), z.number().int(), z.null()])), depends_on: z.array(id), topic_ids: z.array(id), source_ids: z.array(text), limits: limitsSchema, limitations: z.array(text) });
const unsupportedSchema = z.strictObject({ item_id: id, topic_id: id, label: text, matched_text: text, disposition: z.enum(["no_approved_capability", "missing_scope", "capability_not_configured", "excluded_by_user", "step_budget", "channel_incompatible"]), reason: text });
const budgetSchema = z.strictObject({ steps: z.number().int(), max_rows: z.number().int(), max_bytes: z.number().int(), max_duration_seconds: z.number().int(), max_source_calls: z.number().int(), cost_units: z.number().int(), max_attempts_per_step: z.literal(3), provider_cost: z.literal("no_paid_provider_authorized") });
export const previewSchema = z.strictObject({ planner_version: z.literal("investigation-planner/1"), capability_version: z.literal("investigation-capabilities/1"), input: planInputSchema, context: contextSchema, topics: z.array(z.strictObject({ topic_id: id, label: text, matched_text: text })), steps: z.array(stepSchema).max(8), unsupported: z.array(unsupportedSchema), budget: budgetSchema, executable: z.boolean(), answerability: planAnswerabilitySchema.optional(), preview_sha256: hash });
const planVersionSchema = z.strictObject({ schema_version: z.literal("investigation-plan/1"), investigation_id: id, tenant_id: id, version: z.number().int().positive(), plan: previewSchema, approved_by: id, approved_at: stamp, previous_sha256: hash.nullable(), sha256: hash });
const runSummarySchema = z.strictObject({ run_id: id, plan_version: z.number().int(), state: runState, created_by: id, created_at: stamp, updated_at: stamp });
export const investigationSchema = z.strictObject({ investigation_id: id, tenant_id: id, title: text, created_by: id, created_at: stamp, latest_plan_version: z.number().int(), plan: planVersionSchema, runs: z.array(runSummarySchema).max(20) });
const listSchema = z.strictObject({ items: z.array(z.strictObject({ investigation_id: id, title: text, created_by: id, created_at: stamp, latest_plan_version: z.number().int(), latest_run: runSummarySchema.nullable() })).max(50), next_cursor: text.nullable() });
const progressSchema = z.strictObject({ step_id: id, ordinal: z.number().int(), capability_id: capabilityId, title: text, state: stepState, depends_on: z.array(id), generation: z.number().int(), attempts: z.number().int(), lease_until: stamp.nullable(), lease_expired: z.boolean(), heartbeat_at: stamp.nullable(), started_at: stamp.nullable(), completed_at: stamp.nullable(), error_code: text.nullable(), observation_count: z.number().int(), result_sha256: hash.nullable(), source_calls: z.number().int(), cost_units: z.number().int(), rows_read: z.number().int(), bytes_read: z.number().int(), executor: z.enum(["api_session", "p21_dagster"]).nullable() });
const eventSchema = z.strictObject({ sequence: z.number().int(), event_type: z.enum(["run_started", "step_claimed", "step_completed", "step_skipped", "step_lease_expired", "cancel_requested", "run_resumed", "evidence_attached"]), step_id: id.nullable(), actor_id: id, at: stamp, detail: z.record(z.string(), z.union([z.string(), z.number(), z.null()])) });
export const runSchema = z.strictObject({ run_id: id, investigation_id: id, tenant_id: id, plan_version: z.number().int(), plan_sha256: hash, state: runState, control_version: z.number().int(), version: z.number().int(), cancel_requested: z.boolean(), created_by: id, created_at: stamp, updated_at: stamp, budget: budgetSchema, used: z.strictObject({ source_calls: z.number().int(), cost_units: z.number().int(), rows_read: z.number().int(), bytes_read: z.number().int() }), steps: z.array(progressSchema).max(8), events: z.array(eventSchema).max(50), observation_count: z.number().int() });
const factSchema = z.strictObject({ field: z.string().regex(/^[a-z][a-z0-9_]{0,63}$/), label: text, kind: z.enum(["number", "text", "date", "boolean"]), value: text.nullable(), unit: text.nullable() });
export const observationSchema = z.strictObject({
  kind: z.enum(["directory_search", "directory_candidate", "screening_check", "screening_candidate", "procurement_search", "procurement_record", "aggregate_read", "aggregate_group", "survey_brief", "survey_indicator", "comparison_row"]),
  processing: z.enum(["original_observation", "deterministic_calculation"]), label: text,
  entity: z.strictObject({ kind: z.enum(["organization", "public_buyer", "sanctions_listing"]), label: text, key: text, identifier: text.nullable(), identifier_scheme: text.nullable() }).nullable(),
  facts: z.array(factSchema).max(30),
  geography: z.strictObject({ scheme: z.literal("DIVIPOLA"), level: z.literal("department"), code: z.string().regex(/^[0-9]{2}$/), name: text, basis: text }).nullable(),
  period: text.nullable(), event_date: z.string().regex(/^[0-9]{4}-[0-9]{2}-[0-9]{2}$/).nullable(),
  relation: z.strictObject({ relation_type: z.literal("procurement_buyer_of_record"), source_key: text, source_label: text, target_key: text, target_label: text }).nullable(),
  locator: z.strictObject({ source_id: text, source_url: text.nullable(), source_revision: text, retrieved_at: stamp, record: text, content_sha256: hash.nullable(), query_sha256: hash.nullable() }),
  derived_from: z.array(observationId).max(10), limitations: z.array(text).max(10),
  schema_version: z.literal("investigation-observation/1"), observation_id: observationId, tenant_id: id, investigation_id: id, run_id: id, step_id: id, capability_id: capabilityId, generation: z.number().int(), ordinal: z.number().int(), observed_at: stamp, sha256: hash,
});
const observationPageSchema = z.strictObject({ items: z.array(observationSchema).max(100), next_cursor: text.nullable() });
const claimSchema = z.strictObject({ claim_id: id, step_id: id, text: z.string().min(1).max(600), observation_ids: z.array(observationId).min(1).max(20), relations: z.array(text).max(5) });
export const summarySchema = z.strictObject({ schema_version: z.literal("investigation-summary/1"), run_id: id, plan_version: z.number().int(), run_state: runState, claims: z.array(claimSchema).max(80), unanswered: z.array(z.strictObject({ item_id: id, subquestion: text, status: z.enum(["sin_respuesta", "sin_capacidad_aprobada", "pendiente"]), reason: text })).max(80), removed_claims: z.number().int(), conclusion: z.literal("human_review_required"), sha256: hash });
const receiptSchema = z.strictObject({ run_id: id, case_id: id, case_revision: z.number().int(), case_sha256: hash, attached: z.array(z.strictObject({ observation_id: observationId, observation_sha256: hash, evidence_id: id, evidence_sha256: hash })).min(1).max(20), attached_by: id, attached_at: stamp });
const attachmentsSchema = z.strictObject({ items: z.array(z.strictObject({ observation_id: observationId, case_id: id, case_revision: z.number().int(), evidence_id: id, attached_by: id, attached_at: stamp })).max(400) });
const catalogSchema = z.strictObject({
  planner_version: z.literal("investigation-planner/1"),
  capabilities: z.array(z.strictObject({ capability_id: capabilityId, version: text, title: text, description: text, source_ids: z.array(text), processing: z.enum(["original_observation", "deterministic_calculation"]), observation_kinds: z.array(text), limits: limitsSchema, limitations: z.array(text) })),
  context: contextSchema, topics: z.array(z.strictObject({ topic_id: id, label: text, pattern: text, capabilities: z.array(z.enum(capabilityKeys)), reason: text })),
  relation_types: z.array(z.strictObject({ relation_type: z.literal("procurement_buyer_of_record"), label: text, review: z.literal("reviewed_source_field_binding"), contract: text, meaning: text })),
  max_steps: z.literal(8), max_observations: z.literal(400),
});
const operationSchema = z.strictObject({ action: z.enum(["create", "revise", "start", "cancel", "resume", "attach"]), investigation: investigationSchema.nullable(), run: runSchema.nullable(), attachment: receiptSchema.nullable() });

export type PlanInput = z.infer<typeof planInputSchema>;
export type PlanPreview = z.infer<typeof previewSchema>;
export type Investigation = z.infer<typeof investigationSchema>;
export type InvestigationRun = z.infer<typeof runSchema>;
export type InvestigationPage = z.infer<typeof listSchema>;
export type StepProgress = InvestigationRun["steps"][number];
export type Observation = z.infer<typeof observationSchema>;
export type Summary = z.infer<typeof summarySchema>;
export type Claim = Summary["claims"][number];
export type AttachmentReceipt = z.infer<typeof receiptSchema>;
export type CapabilityCatalog = z.infer<typeof catalogSchema>;

export const stepStateLabels: Record<StepProgress["state"], string> = { queued: "En cola", running: "En ejecución", succeeded: "Completado", partial: "Parcial", failed: "Falló", cancelled: "Cancelado", skipped: "Omitido" };
export const runStateLabels: Record<InvestigationRun["state"], string> = { queued: "En cola", running: "En ejecución", succeeded: "Completada", partial: "Parcial", failed: "Sin resultado", cancelled: "Cancelada" };
export const dispositionLabels: Record<PlanPreview["unsupported"][number]["disposition"], string> = { no_approved_capability: "Sin capacidad aprobada", missing_scope: "Falta alcance explícito", capability_not_configured: "No configurada en este servidor", excluded_by_user: "Excluido por ti", step_budget: "Fuera del presupuesto", channel_incompatible: "No responde a este canal" };
export const kindLabels: Record<Observation["kind"], string> = { directory_search: "Búsqueda en directorio", directory_candidate: "Candidato de directorio", screening_check: "Verificación de lista", screening_candidate: "Candidato en lista", procurement_search: "Consulta SECOP", procurement_record: "Registro SECOP", aggregate_read: "Lectura agregada", aggregate_group: "Grupo agregado", survey_brief: "Contexto publicado", survey_indicator: "Indicador publicado", comparison_row: "Comparación calculada" };
export const errorLabels: Record<string, string> = { SOURCE_PARTIAL: "Una fuente no respondió por completo", SOURCE_UNAVAILABLE: "Fuente no disponible", SOURCE_READ_FAILED: "La lectura falló", SOURCE_RESPONSE_INVALID: "La fuente devolvió un contrato inválido; no se retuvo", STEP_TIMEOUT: "Se agotó el tiempo del paso", STEP_BUDGET_EXCEEDED: "La respuesta excedió el presupuesto aprobado", RUN_OBSERVATION_BUDGET_EXCEEDED: "Se alcanzó el máximo de observaciones", ATTEMPT_LIMIT: "Se agotaron los tres intentos", DEPENDENCY_UNAVAILABLE: "Un paso previo no produjo observaciones", CANCELLED_BY_USER: "Cancelado por una persona", CANCELLED_WHILE_INTERRUPTED: "Interrumpido y cancelado", RUN_AUTHORIZER_REVOKED: "El acceso de quien inició la ejecución fue revocado", RESULT_TRUNCATED: "Resultado truncado en el límite", SOURCE_STALE: "Copia anterior de la fuente", NO_GROUPS_IN_PERIOD: "Sin grupos en el periodo", NO_COMPARABLE_GROUPS: "Sin grupos comparables", NO_OBSERVATIONS: "Sin observaciones", PUBLISHED_CONTEXT_PARTIAL: "Contexto publicado parcial" };
export const errorLabel = (code: string | null) => code ? `${errorLabels[code] ?? "Resultado no disponible"} (${code})` : "";

// Integrity -------------------------------------------------------------------
async function sealed<T extends { sha256: string }>(value: T, code: string) {
  const { sha256, ...body } = value;
  if (await canonicalHash(body) !== sha256) throw new Error(code);
  return value;
}
export async function verifyInvestigation(raw: unknown, tenant: string) {
  const value = investigationSchema.parse(raw);
  if (value.tenant_id !== tenant || value.plan.tenant_id !== tenant || value.plan.investigation_id !== value.investigation_id) throw new Error("INVESTIGATION_SCOPE_MISMATCH");
  await sealed(value.plan, "INVESTIGATION_PLAN_INTEGRITY_INVALID");
  const { preview_sha256, ...preview } = value.plan.plan;
  if (await canonicalHash(preview) !== preview_sha256) throw new Error("INVESTIGATION_PLAN_INTEGRITY_INVALID");
  return value;
}
export async function verifyObservation(raw: unknown, tenant: string, runId: string) {
  const value = observationSchema.parse(raw);
  if (value.tenant_id !== tenant || value.run_id !== runId) throw new Error("INVESTIGATION_SCOPE_MISMATCH");
  if (value.observation_id !== `obs-${(await canonicalHash([value.run_id, value.step_id, value.generation, value.ordinal])).slice(0, 40)}`) throw new Error("INVESTIGATION_OBSERVATION_ID_INVALID");
  return sealed(value, "INVESTIGATION_OBSERVATION_INTEGRITY_INVALID");
}

// Claim support (mirror of cpdi_contracts.investigations.verify_claims) --------
const QUOTED = /«([^«»]{1,500})»/g;
const DATE_TOKEN = /(?<![0-9])[0-9]{4}-[0-9]{2}-[0-9]{2}(?![0-9])/g;
const NUMBER_TOKEN = /(?<![\p{L}\p{N}_.,\u202f-])-?(?:[0-9]{1,3}(?:\u202f[0-9]{3})+|[0-9]+)(?:,[0-9]+)?(?![\p{L}\p{N}_\u202f]|,[0-9])/gu;
/** Exact half-even rounding to cents on decimal text; no binary floating point. */
export function centKey(value: string) {
  const match = /^(-?)([0-9]+)(?:\.([0-9]+))?$/.exec(value.replaceAll("\u202f", "").replace(",", "."));
  if (!match) return null;
  const scaled = BigInt(match[2]! + (match[3] ?? "").padEnd(6, "0").slice(0, 6));
  let cents = scaled / 10_000n; const rest = scaled % 10_000n;
  if (rest > 5_000n || (rest === 5_000n && cents % 2n === 1n)) cents += 1n;
  return `${cents === 0n ? "" : match[1]}${cents}`;
}
export function verifyClaims(claims: Claim[], observations: Map<string, Observation>) {
  const kept: Claim[] = [], removed: Claim[] = [];
  for (const claim of claims) {
    const cited = claim.observation_ids.map(item => observations.get(item));
    if (cited.some(item => !item)) { removed.push(claim); continue; }
    const texts = new Set<string>(), numbers = new Set<string>(), dates = new Set<string>(), relations = new Set<string>();
    for (const item of cited as Observation[]) {
      texts.add(item.label);
      if (item.entity) { texts.add(item.entity.label); if (item.entity.identifier) texts.add(item.entity.identifier); }
      if (item.geography) texts.add(item.geography.name);
      if (item.relation) { texts.add(item.relation.source_label); texts.add(item.relation.target_label); relations.add(relationKey(item.relation)); }
      if (item.period) texts.add(item.period);
      if (item.event_date) dates.add(item.event_date);
      for (const fact of item.facts) {
        if (fact.value === null) continue;
        if (fact.kind === "number") { const key = centKey(fact.value); if (key) numbers.add(key); }
        else if (fact.kind === "date") dates.add(fact.value);
        else texts.add(fact.value);
      }
    }
    let supported = claim.relations.every(item => relations.has(item));
    for (const match of claim.text.matchAll(QUOTED)) supported &&= texts.has(match[1]!);
    let remainder = claim.text.replace(QUOTED, " ");
    for (const match of remainder.matchAll(DATE_TOKEN)) supported &&= dates.has(match[0]);
    remainder = remainder.replace(DATE_TOKEN, " ");
    for (const match of remainder.matchAll(NUMBER_TOKEN)) { const key = centKey(match[0]); supported &&= key !== null && numbers.has(key); }
    (supported ? kept : removed).push(claim);
  }
  return { kept, removed };
}
export const relationKey = (relation: NonNullable<Observation["relation"]>) => `${relation.relation_type}:${relation.source_key}->${relation.target_key}`;

// Reads -------------------------------------------------------------------------
export async function readCapabilities(token: string) { return catalogSchema.parse(await privateCaseRequest(token, "/v1/investigation-capabilities")); }
export async function previewPlan(token: string, input: PlanInput) {
  const value = previewSchema.parse(await privateCaseRequest(token, "/v1/investigations/preview", planInputSchema.parse(input), crypto.randomUUID()));
  const { preview_sha256, ...body } = value;
  if (await canonicalHash(body) !== preview_sha256) throw new Error("INVESTIGATION_PREVIEW_INTEGRITY_INVALID");
  return value;
}
export async function listInvestigations(token: string, cursor?: string | null, limit = 20) {
  if (!Number.isInteger(limit) || limit < 1 || limit > 50) throw new Error("INVESTIGATION_PAGE_LIMIT");
  const page = listSchema.parse(await privateCaseRequest(token, `/v1/investigations?${new URLSearchParams({ limit: String(limit), ...(cursor ? { cursor } : {}) })}`));
  if (page.items.length > limit || new Set(page.items.map(item => item.investigation_id)).size !== page.items.length) throw new Error("INVESTIGATION_PAGE_INVALID");
  return page;
}
export const investigationAccessFailure = (error: unknown) => error instanceof PrivateRequestError && [401, 403, 404].includes(error.status);
export const investigationRetry = (attempt: number, error: unknown) => !investigationAccessFailure(error) && attempt < 3;
export function investigationLink(investigationId: string, runId?: string) {
  id.parse(investigationId); if (runId) id.parse(runId);
  return { to: "/investigations" as const, search: { q: "", tab: "investigation" as const, investigation: investigationId, ...(runId ? { run: runId } : {}) } };
}
export async function readInvestigation(token: string, tenant: string, investigationId: string, version?: number) {
  id.parse(investigationId);
  const value = await verifyInvestigation(await privateCaseRequest(token, `/v1/investigations/${investigationId}${version ? `?version=${version}` : ""}`), tenant);
  if (value.investigation_id !== investigationId || (version && value.plan.version !== version)) throw new Error("INVESTIGATION_SCOPE_MISMATCH");
  return value;
}
export async function readRun(token: string, tenant: string, runId: string) {
  id.parse(runId);
  const value = runSchema.parse(await privateCaseRequest(token, `/v1/investigation-runs/${runId}`));
  if (value.run_id !== runId || value.tenant_id !== tenant) throw new Error("INVESTIGATION_SCOPE_MISMATCH");
  return value;
}
/** Bind a bookmarked run to its displayed investigation and exact approved plan. */
export async function readInvestigationRun(token: string, tenant: string, runId: string, investigation: Investigation) {
  const value = await readRun(token, tenant, runId);
  if (value.investigation_id !== investigation.investigation_id) throw new Error("INVESTIGATION_SCOPE_MISMATCH");
  const approved = value.plan_version === investigation.plan.version ? investigation : await readInvestigation(token, tenant, investigation.investigation_id, value.plan_version);
  if (value.plan_sha256 !== approved.plan.sha256) throw new Error("INVESTIGATION_PLAN_INTEGRITY_INVALID");
  return value;
}
/** Every page of a run's retained observations (bounded to 400), each re-hashed. */
export async function readObservations(token: string, tenant: string, runId: string, signal?: AbortSignal) {
  const items: Observation[] = []; let cursor = "";
  for (let page = 0; page < 5; page++) {
    signal?.throwIfAborted();
    const value = observationPageSchema.parse(await privateCaseRequest(token, `/v1/investigation-runs/${runId}/observations?${new URLSearchParams({ limit: "100", ...(cursor ? { cursor } : {}) })}`));
    for (const item of value.items) items.push(await verifyObservation(item, tenant, runId));
    if (!value.next_cursor) return items;
    cursor = value.next_cursor;
  }
  throw new Error("INVESTIGATION_OBSERVATION_BOUND");
}
export async function readSummary(token: string, runId: string, observations: Observation[]) {
  const value = await sealed(summarySchema.parse(await privateCaseRequest(token, `/v1/investigation-runs/${runId}/summary`)), "INVESTIGATION_SUMMARY_INTEGRITY_INVALID");
  if (value.run_id !== runId) throw new Error("INVESTIGATION_SCOPE_MISMATCH");
  // Defense in depth: a claim this browser cannot verify is shown as unanswered, not text.
  const { kept, removed } = verifyClaims(value.claims, new Map(observations.map(item => [item.observation_id, item])));
  return { ...value, claims: kept, locallyRemoved: removed };
}
export async function readAttachments(token: string, runId: string) { return attachmentsSchema.parse(await privateCaseRequest(token, `/v1/investigation-runs/${runId}/attachments`)).items; }
export async function listCases(token: string) { return workPageSchema.parse(await privateCaseRequest(token, "/v1/workflows?limit=50")).items; }

// Commands ----------------------------------------------------------------------
export type InvestigationCommand =
  | { action: "create"; body: { input: PlanInput; preview_sha256: string } }
  | { action: `revise:${string}`; body: { input: PlanInput; preview_sha256: string; expected_version: number } }
  | { action: `start:${string}`; body: { plan_version: number; plan_sha256: string } }
  | { action: `cancel:${string}` | `resume:${string}`; body: { expected_control_version: number } }
  | { action: `attach:${string}`; body: { case_id: string; expected_case_revision: number; observation_ids: string[] } };
type Result = { investigation?: Investigation; run?: InvestigationRun; attachment?: AttachmentReceipt; work?: Work };
const markerSchema = z.strictObject({ key: z.string().uuid(), digest: hash, action: z.string().min(1).max(200) });
const storageKey = (tenant: string, actor: string) => `cpdi-investigation-operation:${tenant}:${actor}`;
export function pendingInvestigation(tenant: string, actor: string) {
  const raw = sessionStorage.getItem(storageKey(tenant, actor));
  return raw ? markerSchema.parse(JSON.parse(raw)) : null;
}
function path(action: string) {
  const [verb, target] = action.split(":") as [string, string | undefined];
  if (target !== undefined) id.parse(target);
  return verb === "create" ? "/v1/investigations" : verb === "revise" ? `/v1/investigations/${target}/plans` : verb === "start" ? `/v1/investigations/${target}/runs` : verb === "attach" ? `/v1/investigation-runs/${target}/attachments` : `/v1/investigation-runs/${target}/${verb}`;
}
/** Readback proves the committed state; a mismatch is never shown as success. */
async function readback(token: string, tenant: string, command: InvestigationCommand, raw: unknown): Promise<Result> {
  const verb = command.action.split(":")[0];
  if (verb === "create" || verb === "revise") {
    const saved = await verifyInvestigation(raw, tenant);
    const reopened = await readInvestigation(token, tenant, saved.investigation_id, saved.plan.version);
    const body = command.body as { preview_sha256: string };
    if (reopened.plan.sha256 !== saved.plan.sha256 || reopened.plan.plan.preview_sha256 !== body.preview_sha256) throw new Error("INVESTIGATION_READBACK_MISMATCH");
    return { investigation: reopened };
  }
  if (verb === "attach") {
    const receipt = receiptSchema.parse(raw);
    const body = command.body as { case_id: string; observation_ids: string[] };
    const work = await readWork(token, tenant, receipt.case_id, receipt.case_revision);
    if (receipt.case_id !== body.case_id || work.sha256 !== receipt.case_sha256 || receipt.attached.some(item => !body.observation_ids.includes(item.observation_id) || !work.evidence.some(entry => entry.kind === "investigation" && entry.evidence_id === item.evidence_id && entry.sha256 === item.evidence_sha256))) throw new Error("INVESTIGATION_READBACK_MISMATCH");
    return { attachment: receipt, work };
  }
  const run = runSchema.parse(raw);
  if (run.tenant_id !== tenant) throw new Error("INVESTIGATION_SCOPE_MISMATCH");
  const reopened = await readRun(token, tenant, run.run_id);
  if (reopened.control_version < run.control_version || (verb === "start" && reopened.plan_sha256 !== (command.body as { plan_sha256: string }).plan_sha256)) throw new Error("INVESTIGATION_READBACK_MISMATCH");
  return { run: reopened };
}
const definitive = /^(?:INVESTIGATION_(?:PREVIEW_CHANGED|PLAN_EMPTY|PLAN_CONFLICT|RUN_ACTIVE|RUN_CONFLICT|RUN_FINISHED|RESUME_INVALID|PLAN_MISMATCH|PLAN_SUPERSEDED|CASE_CONFLICT|EVIDENCE_ALREADY_ATTACHED|ATTACH_LIMIT|OPERATION_CONFLICT|DEPARTMENT_UNAVAILABLE)|REQUEST_VALIDATION_FAILED|WORK_OWNER_INVALID)$/;
function requireActive(active: () => boolean) { if (!active()) throw new Error("INVESTIGATION_SESSION_CHANGED"); }
function clearMatchingMarker(key: string, marker: z.infer<typeof markerSchema>, active: () => boolean) {
  requireActive(active);
  if (sessionStorage.getItem(key) === JSON.stringify(marker)) sessionStorage.removeItem(key);
}
export async function mutateInvestigation(token: string, tenant: string, actor: string, command: InvestigationCommand, active: () => boolean = () => true): Promise<Result> {
  requireActive(active);
  const digest = await canonicalHash(command), key = storageKey(tenant, actor);
  requireActive(active);
  const pending = pendingInvestigation(tenant, actor);
  if (pending && (pending.digest !== digest || pending.action !== command.action)) throw new Error("INVESTIGATION_RECONCILE_REQUIRED");
  const marker = pending ?? { key: crypto.randomUUID(), digest, action: command.action };
  sessionStorage.setItem(key, JSON.stringify(marker));
  let raw: unknown;
  try { raw = await privateCaseRequest(token, path(command.action), command.body, marker.key); }
  catch (error) {
    // An explicit refusal proves nothing committed; transport failures keep the marker.
    if (active() && error instanceof Error && definitive.test(error.message)) clearMatchingMarker(key, marker, active);
    throw error;
  }
  requireActive(active);
  const result = await readback(token, tenant, command, raw);
  clearMatchingMarker(key, marker, active); return result;
}
export async function reconcileInvestigation(token: string, tenant: string, actor: string, active: () => boolean = () => true): Promise<Result & { action: string }> {
  requireActive(active);
  const pending = pendingInvestigation(tenant, actor); if (!pending) throw new Error("INVESTIGATION_PENDING_REQUIRED");
  const operation = operationSchema.parse(await privateCaseRequest(token, `/v1/investigation-operations/${pending.key}?request_sha256=${pending.digest}`));
  if (operation.action !== pending.action.split(":")[0]) throw new Error("INVESTIGATION_SCOPE_MISMATCH");
  const value = operation.investigation ?? operation.run ?? operation.attachment;
  if (!value) throw new Error("INVESTIGATION_SCOPE_MISMATCH");
  requireActive(active);
  let result: Result;
  if (operation.investigation) result = { investigation: await readInvestigation(token, tenant, operation.investigation.investigation_id, operation.investigation.plan.version) };
  else if (operation.run) result = { run: await readRun(token, tenant, operation.run.run_id) };
  else { const receipt = operation.attachment!; result = { attachment: receipt, work: await readWork(token, tenant, receipt.case_id, receipt.case_revision) }; }
  clearMatchingMarker(storageKey(tenant, actor), pending, active);
  return { ...result, action: pending.action };
}
/** Foreground execution of at most one step under the same P05 lease as the scheduler. */
export async function executeNextStep(token: string, tenant: string, runId: string) {
  id.parse(runId);
  const run = runSchema.parse(await privateCaseRequest(token, `/v1/investigation-runs/${runId}/execute`, {}, crypto.randomUUID()));
  if (run.run_id !== runId || run.tenant_id !== tenant) throw new Error("INVESTIGATION_SCOPE_MISMATCH");
  return run;
}
export const activeRun = (run: InvestigationRun | null | undefined) => Boolean(run && ["queued", "running"].includes(run.state));
export const interruptedStep = (run: InvestigationRun) => run.steps.find(step => step.state === "running" && step.lease_expired) ?? null;

// Synchronized evidence views -------------------------------------------------
export type EvidenceFilter = { query: string; stepId: string; kind: string };
export const emptyFilter: EvidenceFilter = { query: "", stepId: "", kind: "" };
const fold = (value: string) => value.normalize("NFD").replace(/\p{M}/gu, "").toLocaleLowerCase("es");
export function filterObservations(items: Observation[], filter: EvidenceFilter) {
  const query = fold(filter.query.trim());
  return items.filter(item => (!filter.stepId || item.step_id === filter.stepId) && (!filter.kind || item.kind === filter.kind) && (!query || fold([item.label, item.entity?.label ?? "", item.geography?.name ?? "", ...item.facts.map(fact => fact.value ?? "")].join(" ")).includes(query)));
}
/** A selection filtered out of view is cleared everywhere, never left highlighted. */
export function reconcileSelection(selected: string | null, visible: Observation[]) {
  return selected && visible.some(item => item.observation_id === selected) ? selected : null;
}
export function timelineItems(items: Observation[]) {
  return items.filter(item => item.event_date).sort((a, b) => a.event_date!.localeCompare(b.event_date!) || a.observation_id.localeCompare(b.observation_id));
}
/** Map features only for observations bound to an exact DIVIPOLA department code. */
export function mapDepartments(items: Observation[]) {
  const groups = new Map<string, { code: string; name: string; basis: string; observationIds: string[] }>();
  for (const item of items) {
    if (!item.geography) continue;
    const group = groups.get(item.geography.code) ?? { code: item.geography.code, name: item.geography.name, basis: item.geography.basis, observationIds: [] };
    group.observationIds.push(item.observation_id); groups.set(item.geography.code, group);
  }
  return [...groups.values()].sort((a, b) => a.code.localeCompare(b.code));
}
/** Graph elements only for edge types the server lists as reviewed. */
export function graphElements(items: Observation[], reviewed: readonly string[]) {
  const nodes = new Map<string, { id: string; label: string; kind: "source" | "target" }>();
  const edges: { id: string; source: string; target: string; observationId: string; label: string }[] = [];
  for (const item of items) {
    if (!item.relation || !reviewed.includes(item.relation.relation_type)) continue;
    nodes.set(item.relation.source_key, { id: item.relation.source_key, label: item.relation.source_label, kind: "source" });
    nodes.set(item.relation.target_key, { id: item.relation.target_key, label: item.relation.target_label, kind: "target" });
    edges.push({ id: item.observation_id, source: item.relation.source_key, target: item.relation.target_key, observationId: item.observation_id, label: item.relation.relation_type });
  }
  return { nodes: [...nodes.values()], edges };
}
export function factValue(item: Observation, field: string) { return item.facts.find(fact => fact.field === field) ?? null; }
export function displayFact(fact: Observation["facts"][number]) {
  if (fact.value === null) return "Sin dato";
  if (fact.kind === "boolean") return fact.value === "true" ? "Sí" : "No";
  if (fact.kind === "number") { const [whole, fraction] = fact.value.split("."); return `${whole!.replace(/\B(?=(\d{3})+(?!\d))/g, "\u202f")}${fraction ? `,${fraction}` : ""}${fact.unit ? ` ${fact.unit}` : ""}`; }
  return fact.value;
}
