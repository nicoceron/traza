import { z } from "zod";
import { canonicalHash } from "./opportunities";
import { privateCaseRequest } from "./private-cases";

const id = z.string().min(1).max(160).regex(/^[A-Za-z0-9][A-Za-z0-9._:-]*$/);
const hash = z.string().regex(/^[a-f0-9]{64}$/);
const explanation = z.string().trim().min(3).max(2000);
export const feedbackSubmissionSchema = z.strictObject({ case_id: id, case_revision: z.number().int().positive(), case_sha256: hash, evidence_id: id, evidence_sha256: hash, category: z.enum(["wrong_subject", "wrong_meaning", "missing_source", "irrelevant_result"]), explanation, expected_behavior: explanation });
export const feedbackTriageSchema = z.strictObject({ expected_revision: z.number().int().positive(), status: z.enum(["open", "in_review", "resolved", "declined"]), rationale: explanation });
export const feedbackSchema = z.strictObject({ schema_version: z.literal("product-feedback/1"), feedback_id: id, tenant_id: id, revision: z.number().int().positive(), submission: feedbackSubmissionSchema, status: feedbackTriageSchema.shape.status, rationale: explanation, submitted_by: id, updated_by: id, updated_at: z.string().datetime({ offset: true }), previous_sha256: hash.nullable(), sha256: hash });
const pageSchema = z.strictObject({ items: z.array(feedbackSchema).max(50), next_cursor: z.string().nullable() });
export type Feedback = z.infer<typeof feedbackSchema>;
export type FeedbackCommand = { action: "submit"; body: z.infer<typeof feedbackSubmissionSchema> } | { action: `triage:${string}`; body: z.infer<typeof feedbackTriageSchema> };
export const feedbackCategories = { wrong_subject: "Sujeto incorrecto", wrong_meaning: "Significado incorrecto", missing_source: "Fuente faltante", irrelevant_result: "Resultado no relevante" };
export const feedbackStatuses = { open: "Pendiente", in_review: "En revisión", resolved: "Atendida", declined: "Descartada con razón" };
export async function validateFeedback(raw: unknown, tenant: string) {
  const value = feedbackSchema.parse(raw); const { sha256, ...payload } = value;
  if (value.tenant_id !== tenant || await canonicalHash(payload) !== sha256) throw new Error("FEEDBACK_INTEGRITY_INVALID");
  return value;
}
export async function readFeedback(token: string, tenant: string, feedbackId: string, revision?: number) {
  id.parse(feedbackId);
  const value = await validateFeedback(await privateCaseRequest(token, `/v1/feedback/${feedbackId}${revision ? `?revision=${revision}` : ""}`), tenant);
  if (value.feedback_id !== feedbackId || revision && value.revision !== revision) throw new Error("FEEDBACK_SCOPE_MISMATCH");
  return value;
}
export async function listFeedback(token: string, tenant: string, caseId: string, cursor = "") {
  id.parse(caseId);
  const page = pageSchema.parse(await privateCaseRequest(token, `/v1/feedback?${new URLSearchParams({ case_id: caseId, cursor, limit: "20" })}`));
  const items = await Promise.all(page.items.map(item => validateFeedback(item, tenant)));
  if (items.some(item => item.submission.case_id !== caseId)) throw new Error("FEEDBACK_SCOPE_MISMATCH");
  return { ...page, items };
}
export async function feedbackHistory(token: string, tenant: string, feedbackId: string, before?: string) {
  id.parse(feedbackId);
  const page = pageSchema.parse(await privateCaseRequest(token, `/v1/feedback/${feedbackId}/history?${new URLSearchParams({ limit: "20", ...(before ? { before } : {}) })}`));
  const items = await Promise.all(page.items.map(item => validateFeedback(item, tenant)));
  if (items.some(item => item.feedback_id !== feedbackId)) throw new Error("FEEDBACK_SCOPE_MISMATCH");
  return { ...page, items };
}
const storageKey = (tenant: string, actor: string) => `cpdi-feedback-operation:${tenant}:${actor}`;
const pendingSchema = z.strictObject({ key: z.string().uuid(), digest: hash, action: z.string().min(1).max(180) });
export function pendingFeedback(tenant: string, actor: string) {
  const raw = sessionStorage.getItem(storageKey(tenant, actor));
  return raw ? pendingSchema.parse(JSON.parse(raw)) : null;
}
async function readback(token: string, tenant: string, saved: Feedback) {
  const result = await readFeedback(token, tenant, saved.feedback_id, saved.revision);
  if (result.sha256 !== saved.sha256) throw new Error("FEEDBACK_READBACK_MISMATCH");
  return result;
}
export async function mutateFeedback(token: string, tenant: string, actor: string, input: FeedbackCommand) {
  const command = input.action === "submit" ? { ...input, body: feedbackSubmissionSchema.parse(input.body) } : { ...input, body: feedbackTriageSchema.parse(input.body) };
  const digest = await canonicalHash(command), key = storageKey(tenant, actor);
  const pending = pendingFeedback(tenant, actor);
  if (pending && (pending.digest !== digest || pending.action !== command.action)) throw new Error("FEEDBACK_RECONCILE_REQUIRED");
  const marker = pending ?? { key: crypto.randomUUID(), digest, action: command.action };
  const feedbackId = command.action.startsWith("triage:") ? command.action.slice(7) : null;
  if (feedbackId) id.parse(feedbackId);
  sessionStorage.setItem(key, JSON.stringify(marker));
  let saved: Feedback;
  try { saved = await validateFeedback(await privateCaseRequest(token, feedbackId ? `/v1/feedback/${feedbackId}/triage` : "/v1/feedback", command.body, marker.key), tenant); }
  catch (error) {
    if (error instanceof Error && /^(?:FEEDBACK_VERSION_CONFLICT|FEEDBACK_CASE_MISMATCH|FEEDBACK_EVIDENCE_MISMATCH|FEEDBACK_STATE_UNCHANGED|FEEDBACK_TOO_LARGE|REQUEST_VALIDATION_FAILED)$/.test(error.message)) sessionStorage.removeItem(key);
    throw error;
  }
  if (saved.updated_by !== actor || (feedbackId ? saved.feedback_id !== feedbackId || saved.revision !== (command.body as z.infer<typeof feedbackTriageSchema>).expected_revision + 1 || saved.status !== (command.body as z.infer<typeof feedbackTriageSchema>).status || saved.rationale !== (command.body as z.infer<typeof feedbackTriageSchema>).rationale : saved.revision !== 1 || await canonicalHash(saved.submission) !== await canonicalHash(command.body))) throw new Error("FEEDBACK_SCOPE_MISMATCH");
  const reopened = await readback(token, tenant, saved);
  sessionStorage.removeItem(key); return reopened;
}
export async function reconcileFeedback(token: string, tenant: string, actor: string) {
  const pending = pendingFeedback(tenant, actor); if (!pending) throw new Error("FEEDBACK_PENDING_REQUIRED");
  const saved = await validateFeedback(await privateCaseRequest(token, `/v1/feedback-operations/${pending.key}?request_sha256=${pending.digest}`), tenant);
  if (saved.updated_by !== actor) throw new Error("FEEDBACK_SCOPE_MISMATCH");
  let command: FeedbackCommand;
  if (pending.action === "submit" && saved.revision === 1 && saved.previous_sha256 === null && saved.status === "open" && saved.submitted_by === actor) command = { action: "submit", body: saved.submission };
  else if (pending.action === `triage:${saved.feedback_id}` && saved.revision > 1 && saved.previous_sha256 !== null) command = { action: `triage:${saved.feedback_id}`, body: { expected_revision: saved.revision - 1, status: saved.status, rationale: saved.rationale } };
  else throw new Error("FEEDBACK_SCOPE_MISMATCH");
  if (await canonicalHash(command) !== pending.digest) throw new Error("FEEDBACK_SCOPE_MISMATCH");
  const reopened = await readback(token, tenant, saved);
  sessionStorage.removeItem(storageKey(tenant, actor)); return reopened;
}
