import { z } from "zod";
import { canonicalHash } from "./opportunities";
import { privateCaseRequest } from "./private-cases";

const id = z.string().min(1).max(160).regex(/^[A-Za-z0-9][A-Za-z0-9._:-]*$/);
const text = z.string().trim().min(1).max(1000);
const digest = z.string().regex(/^[a-f0-9]{64}$/);
export const policyCheckSchema = z.strictObject({ check_id: id, source_id: id, label: text.max(200), requirement: z.enum(["required", "optional", "not_applicable"]), collection: z.enum(["existing_reader", "manual_evidence", "private_list"]), freshness_hours: z.number().int().min(1).max(8760), rationale: text });
export const policyContentSchema = z.strictObject({ name: text.min(3).max(200), purpose: text, subject_type: z.enum(["legal_entity", "establishment", "project"]), jurisdiction: text.min(2).max(100), checks: z.array(policyCheckSchema).min(1).max(20), independent_reviewer: z.literal(true), review_role: z.literal("reviewer"), priority_rule: z.enum(["mandatory_gaps_then_candidate_findings_then_routine/1", "candidate_findings_then_mandatory_gaps_then_routine/1"]), change_reason: text });
export const policyRevisionSchema = z.strictObject({ schema_version: z.literal("review-policy/1"), policy_id: id, tenant_id: id, revision: z.number().int().positive(), status: z.enum(["draft", "published"]), content: policyContentSchema, updated_by: id, updated_at: z.string().datetime({ offset: true }), previous_sha256: digest.nullable(), sha256: digest });
export const policyPageSchema = z.strictObject({ items: z.array(policyRevisionSchema).max(50), next_cursor: z.string().nullable() });
export const policyPreviewSchema = z.strictObject({ content: policyContentSchema, content_sha256: digest, required_checks: z.array(id), manual_requirements: z.array(id), readers: z.array(id), private_lists: z.array(id), not_applicable: z.array(id), priority_explanation: text, limitations: z.array(text) });
export type PolicyContent = z.infer<typeof policyContentSchema>;
export type PolicyRevision = z.infer<typeof policyRevisionSchema>;
export type PolicyPreview = z.infer<typeof policyPreviewSchema>;
export type PolicyCommand = { action: "create"; body: PolicyContent } | { action: `draft:${string}`; body: { expected_revision: number; content: PolicyContent } } | { action: `publish:${string}`; body: { expected_revision: number; content_sha256: string } };

export async function validatePolicy(value: unknown, tenant: string) {
  const policy = policyRevisionSchema.parse(value); const { sha256, ...payload } = policy;
  if (policy.tenant_id !== tenant) throw new Error("POLICY_TENANT_MISMATCH");
  if (await canonicalHash(payload) !== sha256) throw new Error("POLICY_INTEGRITY_INVALID");
  return policy;
}
export async function readPolicy(token: string, tenant: string, policyId: string, revision?: number, manager = false) {
  id.parse(policyId); const query = new URLSearchParams({ published_only: String(!manager), ...(revision ? { revision: String(revision) } : {}) });
  const result = await validatePolicy(await privateCaseRequest(token, `/v1/policies/${policyId}?${query}`), tenant);
  if (result.policy_id !== policyId || revision && result.revision !== revision) throw new Error("POLICY_SCOPE_MISMATCH");
  return result;
}
export async function listPolicies(token: string, tenant: string, manager: boolean, cursor = "") {
  const query = new URLSearchParams({ published_only: String(!manager), limit: "20", ...(cursor ? { cursor } : {}) });
  const page = policyPageSchema.parse(await privateCaseRequest(token, `/v1/policies?${query}`));
  return { ...page, items: await Promise.all(page.items.map(item => validatePolicy(item, tenant))) };
}
export async function policyHistory(token: string, tenant: string, policyId: string, manager: boolean, before?: string) {
  id.parse(policyId); const query = new URLSearchParams({ published_only: String(!manager), limit: "20", ...(before ? { before } : {}) });
  const page = policyPageSchema.parse(await privateCaseRequest(token, `/v1/policies/${policyId}/history?${query}`));
  const items = await Promise.all(page.items.map(item => validatePolicy(item, tenant)));
  if (items.some(item => item.policy_id !== policyId)) throw new Error("POLICY_SCOPE_MISMATCH");
  return { ...page, items };
}
export async function testPolicy(token: string, content: PolicyContent) {
  const normalized = policyContentSchema.parse(content);
  const result = policyPreviewSchema.parse(await privateCaseRequest(token, "/v1/policies/test", normalized, crypto.randomUUID()));
  if (await canonicalHash(normalized) !== result.content_sha256 || await canonicalHash(result.content) !== result.content_sha256) throw new Error("POLICY_PREVIEW_MISMATCH");
  return result;
}
const markerSchema = z.strictObject({ key: z.string().uuid(), digest, action: z.string().min(1).max(180) });
const storageKey = (tenant: string, actor: string) => `cpdi-policy-operation:${tenant}:${actor}`;
export function pendingPolicy(tenant: string, actor: string) {
  const raw = sessionStorage.getItem(storageKey(tenant, actor));
  return raw ? markerSchema.parse(JSON.parse(raw)) : null;
}
export async function mutatePolicy(token: string, tenant: string, actor: string, command: PolicyCommand) {
  const hashed = await canonicalHash(command); const key = storageKey(tenant, actor);
  let marker = pendingPolicy(tenant, actor);
  if (marker && (marker.digest !== hashed || marker.action !== command.action)) throw new Error("POLICY_RECONCILE_REQUIRED");
  if (!marker) { marker = { key: crypto.randomUUID(), digest: hashed, action: command.action }; sessionStorage.setItem(key, JSON.stringify(marker)); }
  const [operation, policyId] = command.action.split(":");
  if (policyId) id.parse(policyId);
  const path = operation === "create" ? "/v1/policies" : `/v1/policies/${policyId}/${operation}`;
  let saved: PolicyRevision;
  try { saved = await validatePolicy(await privateCaseRequest(token, path, command.body, marker.key), tenant); }
  catch (failure) {
    if (failure instanceof Error && /^(?:POLICY_VERSION_CONFLICT|POLICY_DRAFT_REQUIRED|POLICY_PREVIEW_MISMATCH|POLICY_TOO_LARGE|REQUEST_VALIDATION_FAILED)$/.test(failure.message)) sessionStorage.removeItem(key);
    throw failure;
  }
  const reopened = await readPolicy(token, tenant, saved.policy_id, saved.revision, true);
  if (reopened.sha256 !== saved.sha256) throw new Error("POLICY_READBACK_MISMATCH");
  sessionStorage.removeItem(key); return reopened;
}
export async function reconcilePolicy(token: string, tenant: string, actor: string) {
  const marker = pendingPolicy(tenant, actor); if (!marker) throw new Error("POLICY_PENDING_REQUIRED");
  const saved = await validatePolicy(await privateCaseRequest(token, `/v1/policy-operations/${marker.key}?request_sha256=${marker.digest}`), tenant);
  const reopened = await readPolicy(token, tenant, saved.policy_id, saved.revision, true);
  if (saved.sha256 !== reopened.sha256) throw new Error("POLICY_READBACK_MISMATCH");
  sessionStorage.removeItem(storageKey(tenant, actor)); return reopened;
}
