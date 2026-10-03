import { relationshipAssertionSchema } from "./relationship-schema";
import { renewalReviewSchema, verifyRenewalReview } from "./renewal-review-schema";
import { escalationSchema } from "./review-escalation-schema";
import { commercialAssessmentSchema } from "./commercial-assessment-schema";
import { z } from "zod";
import { buyerCommercialContextSchema } from "./buyer-intent";
import { canonicalHash, type OpportunityEvidence } from "./opportunities";
import { PrivateRequestError, privateCaseRequest, safePrivateOrigin } from "./private-cases";
import { privateRequestFetch } from "./customer-auth";

const text = z.string();
const nullableDate = text.nullable();
export const scopeSchema = z.strictObject({ question: text, jurisdiction: text, relationship: text, activity: text, geography: text, as_of: text, offering_kind: z.enum(["goods", "service", "mixed"]), commercial_context: buyerCommercialContextSchema.optional(), specification: text, policy_name: text, policy_version: text });
export const qualificationSchema = z.strictObject({ status: z.enum(["discovered", "triage", "qualified", "pursuing", "won", "lost", "closed", "needs_information", "not_relevant"]), fit_reasons: text, exclusions: text, missing_evidence: text, rationale: text, next_action: text, due_date: nullableDate, win_receipt: text });
export const quoteSchema = z.strictObject({ origin: z.literal("customer_record"), receipt: text, currency: text, quantity: text, unit: text, total: text, tax_basis: text, delivery_basis: text, incoterm: text, quoted_on: text, valid_until: text });
export const supplierSchema = z.strictObject({ evidence_id: text, identity: z.enum(["source_observation", "unresolved", "corroborated", "disputed"]), identity_receipt: text, capability: text, capability_receipt: text, operating_site: text, certificate_holder: text, certificate_scope: text, certificate_expiry: nullableDate, certificate_receipt: text, delivery_evidence: text, unknowns: text, quote: quoteSchema.nullable() });
export const checkSchema = z.strictObject({ check_id: text, label: text, required: z.boolean(), execution: z.enum(["not_requested", "queued", "running", "succeeded", "partial", "failed", "cancelled"]), identity: z.enum(["source_observation", "unresolved", "corroborated", "disputed"]), outcome: z.enum(["not_checked", "no_match_within_scope", "candidate_finding", "unavailable", "stale", "not_applicable"]), provenance: z.enum(["official_publication", "counterparty_declaration", "customer_record", "licensed_provider"]), processing: z.enum(["original_observation", "extracted_value", "deterministic_calculation", "analyst_inference"]), review: z.enum(["unreviewed", "accepted", "rejected_match", "escalated", "needs_information"]), evidence_ids: z.array(text), receipt: text, rationale: text, valid_until: nullableDate });
export const alternativeSchema = z.strictObject({ option: text.min(1).max(300), rationale: text.min(1).max(1000), rejected_reason: text.min(1).max(1000) });
// A string is free text retained by revisions saved before structured alternatives.
// It is shown read-only and saved unchanged; new decisions record the bounded list.
export const decisionSchema = z.strictObject({ disposition: z.enum(["pending", "needs_information", "conditionally_approved", "approved", "declined", "expired"]), rationale: text, alternatives: z.union([z.array(alternativeSchema).max(10), text]), conditions: text, expires_on: nullableDate });
export const taskSchema = z.strictObject({ task_id: text, title: text, owner: text, due_date: nullableDate, status: z.enum(["open", "done", "cancelled"]), receipt: text, evidence_ids: z.array(text), escalation: escalationSchema.optional() });
export const contentSchema = z.strictObject({ renewal_reviews: z.array(renewalReviewSchema).max(10).optional(), relationship_assertions: z.array(relationshipAssertionSchema).max(20).optional(), commercial_assessments: z.array(commercialAssessmentSchema).max(20).optional(), owner: text, scope: scopeSchema, qualification: qualificationSchema.nullable(), shortlist: z.strictObject({ status: z.enum(["draft", "evidence_requested", "comparable", "selected", "closed"]), candidates: z.array(supplierSchema).max(10), selected_id: text.nullable(), rationale: text }).nullable(), checks: z.array(checkSchema), decision: decisionSchema, tasks: z.array(taskSchema), tags: z.array(text), note: text });
const evidenceSchema = z.strictObject({ evidence_id: text, kind: z.enum(["procurement", "directory", "screening", "market", "survey", "scenario", "policy", "private_list", "investigation"]), source_identity: text, source_revision: text, observed_at: text, complete: z.boolean(), payload: z.record(z.string(), z.unknown()), sha256: text });
export const workSchema = z.strictObject({ case_id: text, tenant_id: text, kind: z.enum(["opportunity", "shortlist", "relationship", "market"]), revision: z.number().int().positive(), title: text, content: contentSchema, evidence: z.array(evidenceSchema), updated_by: text, updated_at: text, decision_by: text.nullable(), decision_at: text.nullable(), previous_sha256: text.nullable(), sha256: text, reopened_reason: text.nullable() });
export const summarySchema = z.strictObject({ case_id: text, kind: workSchema.shape.kind, title: text, revision: z.number(), owner: text, status: text, updated_at: text, updated_by: text });
export const pageSchema = z.strictObject({ items: z.array(summarySchema), next_cursor: text.nullable() });
export const ownerChangeSchema = z.strictObject({ scope: z.enum(["case", "task"]), task_id: text.nullable(), before: text, after: text }).refine(value => (value.scope === "task") === (value.task_id !== null) && value.before !== value.after, "OWNER_CHANGE_INVALID");
export const historyItemSchema = summarySchema.extend({ reopened_reason: text.nullable(), owner_changes: z.array(ownerChangeSchema).max(101) });
export const historyPageSchema = z.strictObject({ items: z.array(historyItemSchema), next_cursor: text.nullable() });
export type WorkHistoryItem = z.infer<typeof historyItemSchema>;
export type DecisionAlternative = z.infer<typeof alternativeSchema>;
export type Work = z.infer<typeof workSchema>;
export type WorkContent = z.infer<typeof contentSchema>;
export type WorkSummary = z.infer<typeof summarySchema>;
export type WorkKind = Work["kind"];
export type CreateDraft = { kind: WorkKind; candidateIds?: string[]; opportunityCaseId?: string; title?: string; marketQuery?: string; marketFamily?: string; content?: WorkContent };
export const kindLabels = { opportunity: "Oportunidad", shortlist: "Lista de proveedores", relationship: "Revisión de relación", market: "Informe de mercado" };
export const labels: Record<string, string> = { pending: "Pendiente", needs_information: "Requiere información", approved: "Aprobado bajo política", conditionally_approved: "Aprobado con condiciones", declined: "Declinado", expired: "Vencido", discovered: "Descubierta", triage: "En evaluación", qualified: "Calificada", pursuing: "En seguimiento", won: "Ganada", lost: "Perdida", closed: "Cerrada", not_relevant: "No relevante", draft: "Borrador", evidence_requested: "Evidencia solicitada", comparable: "Comparable", selected: "Seleccionado", open: "Pendiente", done: "Completada", cancelled: "Cancelada", not_requested: "No solicitada", queued: "En cola", running: "En ejecución", succeeded: "Ejecutada", partial: "Parcial", failed: "Fallida", source_observation: "Observación fuente", unresolved: "Sin resolver", corroborated: "Corroborada", disputed: "Disputada", not_checked: "Sin verificar", no_match_within_scope: "Sin coincidencia en alcance", candidate_finding: "Hallazgo candidato", unavailable: "No disponible", stale: "Desactualizada", not_applicable: "No aplica", official_publication: "Publicación oficial", counterparty_declaration: "Declaración de contraparte", customer_record: "Registro del cliente", licensed_provider: "Proveedor licenciado", original_observation: "Observación original", extracted_value: "Valor extraído", deterministic_calculation: "Cálculo determinista", analyst_inference: "Inferencia del analista", unreviewed: "Sin revisar", accepted: "Aceptada", rejected_match: "Coincidencia descartada", escalated: "Escalada" };
export const reopenedLabels: Record<string, string> = { DECISION_EXPIRED: "la vigencia de la decisión terminó y el sistema la registró como vencida", REVIEW_SCOPE_OR_CHECKS_CHANGED: "cambió el alcance o las verificaciones", COMMERCIAL_SCOPE_CHANGED: "cambió el alcance comercial", COMMERCIAL_ASSESSMENT_CHANGED: "cambió una evaluación comercial citada", PUBLISHED_POLICY_APPLIED: "se aplicó una política publicada", SOURCE_EVIDENCE_CHANGED: "cambió la evidencia de una fuente", RELATIONSHIP_BASIS_CHANGED: "cambió la base de una relación declarada", ESCALATION_MATERIAL_CHANGED: "cambió la base de una revisión escalada", INVESTIGATION_EVIDENCE_ATTACHED: "se adjuntó evidencia de una investigación" };
export function initialContent(owner: string): WorkContent {
  return { owner, scope: { question: "", jurisdiction: "Colombia", relationship: "", activity: "", geography: "", as_of: new Date().toISOString().slice(0, 10), offering_kind: "goods", specification: "", policy_name: "", policy_version: "" }, qualification: null, shortlist: null, checks: [], decision: { disposition: "pending", rationale: "", alternatives: [], conditions: "", expires_on: null }, tasks: [], tags: [], note: "" };
}
/** Start qualification from the submitted intent, including service/mixed offerings. */
export function opportunityInitialContent(evidence: OpportunityEvidence, owner: string): WorkContent {
  const content = initialContent(owner);
  content.scope.question = evidence.intent.title;
  content.scope.geography = evidence.snapshot.scope.department ? `Departamento DIVIPOLA ${evidence.snapshot.scope.department} · registro del comprador` : "Nacional · fuente de compras públicas";
  content.scope.as_of = evidence.snapshot.observed_at.slice(0, 10);
  content.scope.offering_kind = evidence.intent.offering_kind;
  content.scope.specification = evidence.intent.specification;
  if (evidence.intent.commercial_context) content.scope.commercial_context = structuredClone(evidence.intent.commercial_context);
  return content;
}

export async function validateWork(payload: unknown, tenant: string): Promise<Work> {
  const work = workSchema.parse(payload);
  if (work.tenant_id !== tenant) throw new Error("WORK_TENANT_MISMATCH");
  const { sha256, ...content } = work;
  if (await canonicalHash(content) !== sha256) throw new Error("WORK_INTEGRITY_INVALID");
  for (const evidence of work.evidence) if (await canonicalHash(evidence.payload) !== evidence.sha256) throw new Error("WORK_EVIDENCE_INTEGRITY_INVALID");
  for (const review of work.content.renewal_reviews ?? []) {
    await verifyRenewalReview(review);
    const preview = review.preview;
    const selected = preview.request.selection;
    const evidence = work.evidence.find(item => item.evidence_id === selected.evidence_id);
    if (preview.tenant_id !== tenant || preview.case_id !== work.case_id
      || !evidence || evidence.kind !== "procurement" || evidence.sha256 !== selected.evidence_sha256
      || selected.expected_revision >= work.revision) throw new Error("RENEWAL_REVIEW_SCOPE_INVALID");
  }
  return work;
}
/** Relationship reviews whose current revision selected this exact directory observation. */
export async function readCandidateReviews(token: string, candidateId: string): Promise<WorkSummary[]> {
  if (!/^company-candidate-[a-f0-9]{64}$/.test(candidateId)) throw new Error("COMPANY_CANDIDATE_ID_INVALID");
  const page = pageSchema.parse(await privateCaseRequest(token, `/v1/workflows?kind=relationship&candidate_id=${candidateId}&limit=20`));
  if (page.items.some(item => item.kind !== "relationship")) throw new Error("WORK_SCOPE_MISMATCH");
  return page.items;
}
export async function readWork(token: string, tenant: string, id: string, revision?: number) {
  const work = await validateWork(await privateCaseRequest(token, `/v1/workflows/${encodeURIComponent(id)}${revision ? `?revision=${revision}` : ""}`), tenant);
  if (work.case_id !== id || (revision && work.revision !== revision)) throw new Error("WORK_SCOPE_MISMATCH");
  return work;
}
function trimmed(value: unknown): unknown {
  if (typeof value === "string") return value.trim();
  if (Array.isArray(value)) return value.map(trimmed);
  if (value && typeof value === "object") return Object.fromEntries(Object.entries(value).map(([k, v]) => [k, k === "renewal_reviews" ? v : trimmed(v)]));
  return value;
}
export type WorkActor = { tenant: string; actor: string };
const legacyPendingKey = "cpdi.workflow.operation.v1";
const markerSchema = z.strictObject({ key: z.string().uuid(), digest: z.string().regex(/^[a-f0-9]{64}$/) });
function pendingKey(scope: WorkActor) {
  if (!scope.tenant || !scope.actor) throw new Error("WORK_ACTOR_REQUIRED");
  return `cpdi.workflow.operation.v2:${JSON.stringify([scope.tenant, scope.actor])}`;
}
function pendingOperation(scope: WorkActor) {
  // Older clients did not record an actor. Keep their uncertain command recoverable;
  // only a successful actor-authorized receipt and readback may clear that marker.
  for (const storageKey of [pendingKey(scope), legacyPendingKey]) {
    const raw = sessionStorage.getItem(storageKey);
    if (raw) return { storageKey, raw, marker: markerSchema.parse(JSON.parse(raw)) };
  }
  return null;
}
export function workPending(scope: WorkActor) { return pendingOperation(scope)?.marker ?? null; }
function requireCurrent(current: () => boolean) {
  if (!current()) throw new Error("WORK_SCOPE_CHANGED");
}
function clearOperation(storageKey: string, raw: string) {
  if (sessionStorage.getItem(storageKey) !== raw) throw new Error("WORK_PENDING_CHANGED");
  sessionStorage.removeItem(storageKey);
}
function operationPath(marker: z.infer<typeof markerSchema>) {
  return `/v1/workflow-operations/${marker.key}?request_sha256=${marker.digest}`;
}
// These rejections permit correction only after an authorized, exact absence
// lookup. A retry can be rejected even though its earlier reply was lost.
const correctableRejection = /^(?:RENEWAL_WORK_CHANGED|RENEWAL_CASE_INVALID|RENEWAL_SELECTION_INVALID|RENEWAL_IDENTITY_UNRESOLVED|RENEWAL_PREVIEW_CHANGED|RENEWAL_REVIEW_LIMIT|RENEWAL_COMMAND_REQUIRED|RELATIONSHIP_ENDPOINT_INVALID|RELATIONSHIP_ENDPOINT_TEXT_REQUIRED|RELATIONSHIP_COMMAND_REQUIRED|RELATIONSHIP_WORK_KIND_INVALID|RELATIONSHIP_WORK_CHANGED|RELATIONSHIP_ASSERTION_CHANGED|RELATIONSHIP_LIMIT|RELATIONSHIP_REVIEW_UNCHANGED|RELATIONSHIP_EXTRACTION_REVIEW_REQUIRED|RELATIONSHIP_EVIDENCE_CHANGED|RELATIONSHIP_EVIDENCE_UNAVAILABLE|ESCALATION_POLICY_CHECK_REQUIRED|ESCALATION_WORK_CHANGED|ESCALATION_CHECK_CHANGED|ESCALATION_ALREADY_OPEN|ESCALATION_TASK_NOT_OPEN|ESCALATION_REBASE_NOT_REQUIRED|ESCALATION_REBASE_REQUIRED|ESCALATION_REVIEWER_UNAVAILABLE|ESCALATION_COMMAND_REQUIRED|PUBLISHED_REGISTRY_CHANGED|PUBLISHED_CELLS_INVALID|PUBLISHED_WORK_SCOPE_INVALID|CONSUMER_BRIEF_PREVIEW_CHANGED|CONSUMER_BRIEF_WORK_SCOPE_INVALID|SCENARIO_INPUT_REVIEW_REQUIRED|SCENARIO_SELECTION_CHANGED|SCENARIO_SELECTION_INVALID|SCENARIO_PREVIEW_CHANGED|SCENARIO_TEMPLATE_CHANGED|SCENARIO_CHECK_REFERENCE|TERRITORY_BRIEF_PREVIEW_CHANGED|TERRITORY_BRIEF_COMPARISON_INCOMPATIBLE|TERRITORY_BRIEF_INVALID|GEO_BRIEF_PREVIEW_CHANGED|GEO_BRIEF_COMPARISON_INCOMPATIBLE|GEO_BRIEF_INVALID|GEO_BRIEF_WORK_SCOPE_MISMATCH|VERSION_CONFLICT|DIRECTORY_REFRESH_SCOPE_INVALID|IDENTITY_SOURCE_PROVENANCE_REQUIRED|DIRECTORY_REFRESH_QUERY_INVALID|WORK_OWNER_INVALID|DECISION_ALTERNATIVES_STRUCTURED_REQUIRED|QUALIFICATION_TRANSITION_INVALID|APPROVAL_REQUIRED_GAPS|INDEPENDENT_REVIEW_REQUIRED|QUOTES_NOT_COMPARABLE|VALIDATION_ERROR|REQUEST_VALIDATION_ERROR|REQUEST_VALIDATION_FAILED|WORK_KIND_MISMATCH|SHORTLIST_EVIDENCE_INVALID|WORK_INITIAL_REVIEW_INVALID|WORK_EVIDENCE_SCOPE_INVALID|CHECK_SOURCE_KIND_INVALID|WORK_POLICY_BINDING_INVALID|WORK_POLICY_CHECK_INVALID|WORK_POLICY_SUBJECT_UNSUPPORTED|WORK_POLICY_JURISDICTION_MISMATCH|WORK_POLICY_NO_AUTOMATIC_CHECKS|WORK_POLICY_SOURCE_SCOPE_INVALID|POLICY_NOT_FOUND|POLICY_HASH_MISMATCH|WORK_POLICY_NO_PRIVATE_LISTS|PRIVATE_LIST_SUBJECT_MISMATCH|WORK_SCREENING_SCOPE_INVALID|KYB_TASK_SUBMISSION_RECEIPT_REQUIRED|KYB_TASK_REQUEST_OPEN|QUALIFICATION_CITED_FIT_REQUIRED|COMMERCIAL_CITATION_INVALID|COMMERCIAL_KIND_SCOPE_INVALID|COMMERCIAL_EVIDENCE_CHANGED|COMMERCIAL_EVIDENCE_UNAVAILABLE|COMMERCIAL_SPECIFICATION_REQUIRED|CERTIFICATE_TARGET_SCOPE_MISMATCH|CERTIFICATE_HOLDER_MISMATCH|CERTIFICATE_NOT_CURRENT|CERTIFICATE_TEXT_SUPPORT_REQUIRED|PROFILE_BRIEF_PREVIEW_CHANGED|PROFILE_BRIEF_DESCRIPTOR_CHANGED|PROFILE_BRIEF_SELECTION_INVALID|PROFILE_BRIEF_WORK_SCOPE_INVALID)$/;
export async function mutateWork(token: string, scope: WorkActor, action: string, path: string, input: unknown, current: () => boolean = () => true): Promise<Work> {
  requireCurrent(current);
  const body = trimmed(input), digest = await canonicalHash({ action, body });
  requireCurrent(current);
  // Read after hashing, immediately before admission; another view may have
  // retained a different command while the digest was being calculated.
  const operation = pendingOperation(scope);
  if (operation?.storageKey === legacyPendingKey) throw new Error("WORK_RECONCILE_PENDING_OPERATION");
  const pending = operation?.marker;
  if (pending && pending.digest !== digest) throw new Error("WORK_RECONCILE_PENDING_OPERATION");
  const marker = pending ?? { key: crypto.randomUUID(), digest };
  const storageKey = pendingKey(scope), raw = operation?.raw ?? JSON.stringify(marker);
  sessionStorage.setItem(storageKey, raw);
  let saved: Work;
  try {
    saved = await validateWork(await privateCaseRequest(token, path, body, marker.key), scope.tenant);
  } catch (error) {
    requireCurrent(current);
    if (error instanceof PrivateRequestError && ([400, 409, 422].includes(error.status) && correctableRejection.test(error.message) || error.status === 404 && /^(DECISION_RESULT_UNAVAILABLE|GEO_REVISION_UNAVAILABLE|GEO_REVISION_RETIRED|GEO_LAYER_UNPUBLISHED)$/.test(error.message))) {
      let absent = false;
      try { await privateCaseRequest(token, operationPath(marker)); }
      catch (lookup) { absent = lookup instanceof PrivateRequestError && lookup.status === 404 && lookup.message === "WORK_OPERATION_NOT_FOUND"; }
      requireCurrent(current);
      if (absent) clearOperation(storageKey, raw);
    }
    throw error;
  }
  requireCurrent(current);
  const target = /^\/v1\/workflows\/([^/]+)(?:\/|$)/.exec(path)?.[1];
  if (target && saved.case_id !== decodeURIComponent(target)) throw new Error("WORK_SCOPE_MISMATCH");
  const reopened = await readWork(token, scope.tenant, saved.case_id, saved.revision);
  requireCurrent(current);
  if (reopened.sha256 !== saved.sha256) throw new Error("WORK_READBACK_MISMATCH");
  clearOperation(storageKey, raw);
  return reopened;
}
export async function reconcileWork(token: string, scope: WorkActor, current: () => boolean = () => true) {
  requireCurrent(current);
  const operation = pendingOperation(scope);
  if (!operation) throw new Error("WORK_PENDING_OPERATION_REQUIRED");
  const { marker, storageKey, raw } = operation;
  const saved = await validateWork(await privateCaseRequest(token, operationPath(marker)), scope.tenant);
  requireCurrent(current);
  const result = await readWork(token, scope.tenant, saved.case_id, saved.revision);
  requireCurrent(current);
  if (result.sha256 !== saved.sha256) throw new Error("WORK_READBACK_MISMATCH");
  clearOperation(storageKey, raw);
  return result;
}
export async function downloadWorkReport(token: string, id: string, kind: "html" | "pdf" | "input_json" | "evidence_json", expectedHash: string) {
  if (!safePrivateOrigin(window.location.origin) || !/^[\w.:-]+$/.test(id)) throw new Error("PRIVATE_DOWNLOAD_INVALID");
  const query = new URLSearchParams({ path: `/v1/reports/${id}/artifacts/${kind}` });
  const response = await privateRequestFetch(token, `/api/cpdi-private?${query}`, { cache: "no-store", redirect: "error", signal: AbortSignal.timeout(30_000) });
  if (!response.ok) throw new Error(`PRIVATE_HTTP_${response.status}`);
  const bytes = await response.arrayBuffer();
  const hash = Array.from(new Uint8Array(await crypto.subtle.digest("SHA-256", bytes)), b => b.toString(16).padStart(2, "0")).join("");
  if (hash !== expectedHash) throw new Error("REPORT_DOWNLOAD_HASH_MISMATCH");
  const url = URL.createObjectURL(new Blob([bytes], { type: kind === "pdf" ? "application/pdf" : kind === "html" ? "text/html" : "application/json" }));
  const a = document.createElement("a"); a.href = url; a.download = `${id}-${kind}.${kind.endsWith("json") ? "json" : kind}`; a.click(); setTimeout(() => URL.revokeObjectURL(url), 1000);
}
