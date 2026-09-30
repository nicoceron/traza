import { z } from "zod";
import { canonicalHash } from "./opportunities";
import { privateCaseRequest, safePrivateOrigin } from "./private-cases";

const text = z.string();
const nullableDate = text.nullable();
export const scopeSchema = z.strictObject({ question: text, jurisdiction: text, relationship: text, activity: text, geography: text, as_of: text, offering_kind: z.enum(["goods", "service", "mixed"]), specification: text, policy_name: text, policy_version: text });
export const qualificationSchema = z.strictObject({ status: z.enum(["discovered", "triage", "qualified", "pursuing", "won", "lost", "closed", "needs_information", "not_relevant"]), fit_reasons: text, exclusions: text, missing_evidence: text, rationale: text, next_action: text, due_date: nullableDate, win_receipt: text });
export const quoteSchema = z.strictObject({ origin: z.literal("customer_record"), receipt: text, currency: text, quantity: text, unit: text, total: text, tax_basis: text, delivery_basis: text, incoterm: text, quoted_on: text, valid_until: text });
export const supplierSchema = z.strictObject({ evidence_id: text, identity: z.enum(["source_observation", "unresolved", "corroborated", "disputed"]), identity_receipt: text, capability: text, capability_receipt: text, operating_site: text, certificate_holder: text, certificate_scope: text, certificate_expiry: nullableDate, certificate_receipt: text, delivery_evidence: text, unknowns: text, quote: quoteSchema.nullable() });
export const checkSchema = z.strictObject({ check_id: text, label: text, required: z.boolean(), execution: z.enum(["not_requested", "queued", "running", "succeeded", "partial", "failed", "cancelled"]), identity: z.enum(["source_observation", "unresolved", "corroborated", "disputed"]), outcome: z.enum(["not_checked", "no_match_within_scope", "candidate_finding", "unavailable", "stale", "not_applicable"]), provenance: z.enum(["official_publication", "counterparty_declaration", "customer_record", "licensed_provider"]), processing: z.enum(["original_observation", "extracted_value", "deterministic_calculation", "analyst_inference"]), review: z.enum(["unreviewed", "accepted", "rejected_match", "escalated", "needs_information"]), evidence_ids: z.array(text), receipt: text, rationale: text, valid_until: nullableDate });
export const decisionSchema = z.strictObject({ disposition: z.enum(["pending", "needs_information", "conditionally_approved", "approved", "declined", "expired"]), rationale: text, alternatives: text, conditions: text, expires_on: nullableDate });
export const taskSchema = z.strictObject({ task_id: text, title: text, owner: text, due_date: nullableDate, status: z.enum(["open", "done", "cancelled"]), receipt: text, evidence_ids: z.array(text) });
export const contentSchema = z.strictObject({ owner: text, scope: scopeSchema, qualification: qualificationSchema.nullable(), shortlist: z.strictObject({ status: z.enum(["draft", "evidence_requested", "comparable", "selected", "closed"]), candidates: z.array(supplierSchema).max(10), selected_id: text.nullable(), rationale: text }).nullable(), checks: z.array(checkSchema), decision: decisionSchema, tasks: z.array(taskSchema), tags: z.array(text), note: text });
const evidenceSchema = z.strictObject({ evidence_id: text, kind: z.enum(["procurement", "directory", "screening", "market", "survey", "scenario", "policy", "private_list", "investigation"]), source_identity: text, source_revision: text, observed_at: text, complete: z.boolean(), payload: z.record(z.string(), z.unknown()), sha256: text });
export const workSchema = z.strictObject({ case_id: text, tenant_id: text, kind: z.enum(["opportunity", "shortlist", "relationship", "market"]), revision: z.number().int().positive(), title: text, content: contentSchema, evidence: z.array(evidenceSchema), updated_by: text, updated_at: text, decision_by: text.nullable(), decision_at: text.nullable(), previous_sha256: text.nullable(), sha256: text, reopened_reason: text.nullable() });
export const summarySchema = z.strictObject({ case_id: text, kind: workSchema.shape.kind, title: text, revision: z.number(), owner: text, status: text, updated_at: text, updated_by: text });
export const pageSchema = z.strictObject({ items: z.array(summarySchema), next_cursor: text.nullable() });
export type Work = z.infer<typeof workSchema>;
export type WorkContent = z.infer<typeof contentSchema>;
export type WorkSummary = z.infer<typeof summarySchema>;
export type WorkKind = Work["kind"];
export type CreateDraft = { kind: WorkKind; candidateIds?: string[]; opportunityCaseId?: string; title?: string; marketQuery?: string; marketFamily?: string; content?: WorkContent };
export const kindLabels = { opportunity: "Oportunidad", shortlist: "Lista de proveedores", relationship: "Revisión de relación", market: "Informe de mercado" };
export const labels: Record<string, string> = { pending: "Pendiente", needs_information: "Requiere información", approved: "Aprobado bajo política", conditionally_approved: "Aprobado con condiciones", declined: "Declinado", expired: "Vencido", discovered: "Descubierta", triage: "En evaluación", qualified: "Calificada", pursuing: "En seguimiento", won: "Ganada", lost: "Perdida", closed: "Cerrada", not_relevant: "No relevante", draft: "Borrador", evidence_requested: "Evidencia solicitada", comparable: "Comparable", selected: "Seleccionado", open: "Pendiente", done: "Completada", cancelled: "Cancelada", not_requested: "No solicitada", queued: "En cola", running: "En ejecución", succeeded: "Ejecutada", partial: "Parcial", failed: "Fallida", source_observation: "Observación fuente", unresolved: "Sin resolver", corroborated: "Corroborada", disputed: "Disputada", not_checked: "Sin verificar", no_match_within_scope: "Sin coincidencia en alcance", candidate_finding: "Hallazgo candidato", unavailable: "No disponible", stale: "Desactualizada", not_applicable: "No aplica", official_publication: "Publicación oficial", counterparty_declaration: "Declaración de contraparte", customer_record: "Registro del cliente", licensed_provider: "Proveedor licenciado", original_observation: "Observación original", extracted_value: "Valor extraído", deterministic_calculation: "Cálculo determinista", analyst_inference: "Inferencia del analista", unreviewed: "Sin revisar", accepted: "Aceptada", rejected_match: "Coincidencia descartada", escalated: "Escalada" };
export function initialContent(owner: string): WorkContent {
  return { owner, scope: { question: "", jurisdiction: "Colombia", relationship: "", activity: "", geography: "", as_of: new Date().toISOString().slice(0, 10), offering_kind: "goods", specification: "", policy_name: "", policy_version: "" }, qualification: null, shortlist: null, checks: [], decision: { disposition: "pending", rationale: "", alternatives: "", conditions: "", expires_on: null }, tasks: [], tags: [], note: "" };
}
export async function validateWork(payload: unknown, tenant: string): Promise<Work> {
  const work = workSchema.parse(payload);
  if (work.tenant_id !== tenant) throw new Error("WORK_TENANT_MISMATCH");
  const { sha256, ...content } = work;
  if (await canonicalHash(content) !== sha256) throw new Error("WORK_INTEGRITY_INVALID");
  for (const evidence of work.evidence) if (await canonicalHash(evidence.payload) !== evidence.sha256) throw new Error("WORK_EVIDENCE_INTEGRITY_INVALID");
  return work;
}
export async function readWork(token: string, tenant: string, id: string, revision?: number) {
  const work = await validateWork(await privateCaseRequest(token, `/v1/workflows/${encodeURIComponent(id)}${revision ? `?revision=${revision}` : ""}`), tenant);
  if (work.case_id !== id || (revision && work.revision !== revision)) throw new Error("WORK_SCOPE_MISMATCH");
  return work;
}
function trimmed(value: unknown): unknown {
  if (typeof value === "string") return value.trim();
  if (Array.isArray(value)) return value.map(trimmed);
  if (value && typeof value === "object") return Object.fromEntries(Object.entries(value).map(([k, v]) => [k, trimmed(v)]));
  return value;
}
const pendingKey = "cpdi.workflow.operation.v1";
const markerSchema = z.strictObject({ key: z.string().uuid(), digest: z.string().regex(/^[a-f0-9]{64}$/) });
export function workPending() { const raw = sessionStorage.getItem(pendingKey); return raw ? markerSchema.parse(JSON.parse(raw)) : null; }
export async function mutateWork(token: string, tenant: string, action: string, path: string, input: unknown): Promise<Work> {
  const body = trimmed(input), digest = await canonicalHash({ action, body });
  const pending = workPending();
  if (pending && pending.digest !== digest) throw new Error("WORK_RECONCILE_PENDING_OPERATION");
  const marker = pending ?? { key: crypto.randomUUID(), digest };
  sessionStorage.setItem(pendingKey, JSON.stringify(marker));
  let saved: Work;
  try { saved = await validateWork(await privateCaseRequest(token, path, body, marker.key), tenant); }
  catch (error) {
    // Explicit validation/conflict responses prove this command did not commit.
    // Transport failures and 5xx retain their operation marker.
    if (error instanceof Error && /^(?:VERSION_CONFLICT|DIRECTORY_REFRESH_SCOPE_INVALID|IDENTITY_SOURCE_PROVENANCE_REQUIRED|DIRECTORY_REFRESH_QUERY_INVALID|WORK_OWNER_INVALID|QUALIFICATION_TRANSITION_INVALID|APPROVAL_REQUIRED_GAPS|INDEPENDENT_REVIEW_REQUIRED|QUOTES_NOT_COMPARABLE|VALIDATION_ERROR|REQUEST_VALIDATION_ERROR|REQUEST_VALIDATION_FAILED|WORK_KIND_MISMATCH|SHORTLIST_EVIDENCE_INVALID|WORK_INITIAL_REVIEW_INVALID|WORK_EVIDENCE_SCOPE_INVALID|CHECK_SOURCE_KIND_INVALID|WORK_POLICY_BINDING_INVALID|WORK_POLICY_CHECK_INVALID|WORK_POLICY_SUBJECT_UNSUPPORTED|WORK_POLICY_JURISDICTION_MISMATCH|WORK_POLICY_NO_AUTOMATIC_CHECKS|WORK_POLICY_SOURCE_SCOPE_INVALID|POLICY_NOT_FOUND|POLICY_HASH_MISMATCH|WORK_POLICY_NO_PRIVATE_LISTS|PRIVATE_LIST_SUBJECT_MISMATCH|WORK_SCREENING_SCOPE_INVALID|PERMISSION_DENIED|KYB_TASK_SUBMISSION_RECEIPT_REQUIRED|KYB_TASK_REQUEST_OPEN)$/.test(error.message)) sessionStorage.removeItem(pendingKey);
    throw error;
  }
  const reopened = await readWork(token, tenant, saved.case_id, saved.revision);
  if (reopened.sha256 !== saved.sha256) throw new Error("WORK_READBACK_MISMATCH");
  sessionStorage.removeItem(pendingKey);
  return reopened;
}
export async function reconcileWork(token: string, tenant: string) {
  const marker = workPending();
  if (!marker) throw new Error("WORK_PENDING_OPERATION_REQUIRED");
  const saved = await validateWork(await privateCaseRequest(token, `/v1/workflow-operations/${marker.key}?request_sha256=${marker.digest}`), tenant);
  const result = await readWork(token, tenant, saved.case_id, saved.revision);
  sessionStorage.removeItem(pendingKey); return result;
}
export async function downloadWorkReport(token: string, id: string, kind: "html" | "pdf" | "input_json" | "evidence_json", expectedHash: string) {
  if (!safePrivateOrigin(window.location.origin) || !/^[\w.:-]+$/.test(id)) throw new Error("PRIVATE_DOWNLOAD_INVALID");
  const query = new URLSearchParams({ path: `/v1/reports/${id}/artifacts/${kind}` });
  const response = await fetch(`/api/cpdi-private?${query}`, { headers: token ? { Authorization: `Bearer ${token}` } : {}, credentials: token ? "omit" : "same-origin", cache: "no-store", redirect: "error", signal: AbortSignal.timeout(30_000) });
  if (!response.ok) throw new Error(`PRIVATE_HTTP_${response.status}`);
  const bytes = await response.arrayBuffer();
  const hash = Array.from(new Uint8Array(await crypto.subtle.digest("SHA-256", bytes)), b => b.toString(16).padStart(2, "0")).join("");
  if (hash !== expectedHash) throw new Error("REPORT_DOWNLOAD_HASH_MISMATCH");
  const url = URL.createObjectURL(new Blob([bytes], { type: kind === "pdf" ? "application/pdf" : kind === "html" ? "text/html" : "application/json" }));
  const a = document.createElement("a"); a.href = url; a.download = `${id}-${kind}.${kind.endsWith("json") ? "json" : kind}`; a.click(); setTimeout(() => URL.revokeObjectURL(url), 1000);
}
