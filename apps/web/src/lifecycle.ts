import { z } from "zod";
import { privateCaseRequest } from "./private-cases";
import { canonicalHash } from "./opportunities";

const id = z.string().regex(/^[A-Za-z0-9][A-Za-z0-9._:-]{0,159}$/);
const date = z.string().datetime({ offset: true });
const digest = z.string().regex(/^[a-f0-9]{64}$/);
const derivativeDisclosure = z.strictObject({ derivative_sha256: digest, parent_input_sha256: digest, policy_sha256: digest, field_count: z.number().int().min(1).max(100) });
const artifact = z.strictObject({ kind: z.enum(["pdf", "html"]), sha256: digest, size_bytes: z.number().int().nonnegative() });
export const lifecycleSchema = z.strictObject({ case_id: id, tenant_id: id, version: z.number().int().nonnegative(), access: z.enum(["active", "restricted"]), retain_until: date.nullable(), reason: z.string(), holds: z.array(z.strictObject({ hold_id: id, reason: z.string(), created_by: id, created_at: date, released_by: id.nullable(), released_at: date.nullable(), release_reason: z.string().nullable() })), holds_history_truncated: z.boolean(), updated_by: id.nullable(), updated_at: date.nullable() });
export const shareSchema = z.strictObject({ derivative: derivativeDisclosure.nullable().optional(), share_id: id, tenant_id: id, case_id: id, report_id: id, case_revision: z.number().int().positive(), report_version: z.number().int().nonnegative(), title: z.string(), audience: z.string(), rationale: z.string(), artifacts: z.array(artifact), created_by: id, created_at: date, expires_at: date, revoked_at: date.nullable() });
export const planSchema = z.strictObject({ case_id: id, tenant_id: id, lifecycle_version: z.number().int().nonnegative(), generated_at: date, eligible_for_review: z.boolean(), blockers: z.array(z.string()), managed_objects: z.array(z.strictObject({ report_id: id, artifact_kind: z.string(), object_key: z.string(), sha256: digest, size_bytes: z.number().int().nonnegative(), owner: z.literal("P03") })), retained_record_counts: z.record(z.string(), z.number().int().nonnegative()), required_follow_up: z.array(z.string()), physical_deletion_enabled: z.literal(false), sha256: digest });
export const sharedViewSchema = z.strictObject({ derivative: derivativeDisclosure.nullable().optional(), title: z.string(), case_revision: z.number().int().positive(), report_version: z.number().int().nonnegative(), artifacts: z.array(artifact).min(1).max(2), expires_at: date, offline_copy_notice: z.string() });
export type Lifecycle = z.infer<typeof lifecycleSchema>;
export type ReportShare = z.infer<typeof shareSchema>;
export type RetentionPlan = z.infer<typeof planSchema>;
export type SharedView = z.infer<typeof sharedViewSchema>;

function scoped<T extends { tenant_id: string; case_id: string }>(value: T, tenant: string, caseId: string): T {
  if (value.tenant_id !== tenant || value.case_id !== caseId) throw new Error("LIFECYCLE_SCOPE_MISMATCH");
  return value;
}
export async function loadLifecycle(token: string, tenant: string, caseId: string) {
  id.parse(caseId);
  return scoped(lifecycleSchema.parse(await privateCaseRequest(token, `/v1/lifecycle/cases/${caseId}`)), tenant, caseId);
}
export async function loadRetentionPlan(token: string, tenant: string, caseId: string) {
  id.parse(caseId);
  const result = scoped(planSchema.parse(await privateCaseRequest(token, `/v1/lifecycle/cases/${caseId}/retention-plan`)), tenant, caseId);
  const { sha256, ...body } = result;
  if (await canonicalHash(body) !== sha256) throw new Error("RETENTION_PLAN_INTEGRITY");
  return result;
}
export async function listShares(token: string, tenant: string, caseId: string, offset = 0) {
  id.parse(caseId);
  if (!Number.isInteger(offset) || offset < 0 || offset > 100_000) throw new Error("SHARE_PAGE_INVALID");
  return z.array(shareSchema).max(50).parse(await privateCaseRequest(token, `/v1/lifecycle/cases/${caseId}/shares?limit=50&offset=${offset}`)).map(item => scoped(item, tenant, caseId));
}
const markerKey = (tenant: string, actor: string) => `cpdi-lifecycle-operation:${tenant}:${actor}`;
const markerSchema = z.strictObject({ key: z.string().uuid(), digest, path: z.string() });
export async function getShare(token: string, tenant: string, shareId: string) {
  id.parse(shareId);
  const result = shareSchema.parse(await privateCaseRequest(token, `/v1/lifecycle/shares/${shareId}`));
  if (result.tenant_id !== tenant || result.share_id !== shareId) throw new Error("LIFECYCLE_SCOPE_MISMATCH");
  return result;
}
export async function recoverLifecyclePending(token: string, tenant: string, actor: string, isCurrent: () => boolean = () => true) {
  if (!isCurrent()) throw new Error("LIFECYCLE_REQUEST_SUPERSEDED");
  const storageKey = markerKey(tenant, actor); const raw = sessionStorage.getItem(storageKey);
  if (!raw) throw new Error("LIFECYCLE_PENDING_REQUIRED");
  const marker = markerSchema.parse(JSON.parse(raw));
  const result = await privateCaseRequest(token, `/v1/lifecycle/operations/${marker.key}`);
  if (!isCurrent()) throw new Error("LIFECYCLE_REQUEST_SUPERSEDED");
  let caseId: string;
  if (marker.path.endsWith("/shares") || /\/shares\/[^/]+\/revoke$/.test(marker.path)) {
    const saved = shareSchema.parse(result);
    if (saved.tenant_id !== tenant || (marker.path.endsWith("/shares") ? saved.case_id : saved.share_id) !== marker.path.split("/")[4]) throw new Error("LIFECYCLE_SCOPE_MISMATCH");
    const reopened = await getShare(token, tenant, saved.share_id); caseId = reopened.case_id;
  } else {
    const saved = scoped(lifecycleSchema.parse(result), tenant, marker.path.split("/")[4]!);
    const reopened = await loadLifecycle(token, tenant, saved.case_id);
    if (reopened.version < saved.version) throw new Error("LIFECYCLE_READBACK_MISMATCH");
    caseId = reopened.case_id;
  }
  if (!isCurrent()) throw new Error("LIFECYCLE_REQUEST_SUPERSEDED");
  if (sessionStorage.getItem(storageKey) === raw) sessionStorage.removeItem(storageKey); return { case_id: caseId };
}
export async function mutateLifecycle(token: string, tenant: string, actor: string, path: string, body: unknown, isCurrent: () => boolean = () => true) {
  if (!isCurrent()) throw new Error("LIFECYCLE_REQUEST_SUPERSEDED");
  const requestHash = await canonicalHash({ path, body });
  if (!isCurrent()) throw new Error("LIFECYCLE_REQUEST_SUPERSEDED");
  const storageKey = markerKey(tenant, actor);
  const prior = sessionStorage.getItem(storageKey); const marker = prior ? markerSchema.parse(JSON.parse(prior)) : { key: crypto.randomUUID(), digest: requestHash, path };
  if (marker.digest !== requestHash || marker.path !== path) throw new Error("LIFECYCLE_RECONCILE_REQUIRED");
  sessionStorage.setItem(storageKey, JSON.stringify(marker));
  try {
    const result = await privateCaseRequest(token, path, body, marker.key);
    if (!isCurrent()) throw new Error("LIFECYCLE_REQUEST_SUPERSEDED");
    if (path === "/v1/lifecycle/workspace/offboard") {
      const saved = z.strictObject({ tenant_id: id, status: z.literal("offboarded"), physical_deletion: z.literal(false), retained_evidence: z.string() }).parse(result);
      if (saved.tenant_id !== tenant) throw new Error("LIFECYCLE_SCOPE_MISMATCH");
    } else if (path.endsWith("/shares") || /\/shares\/[^/]+\/revoke$/.test(path)) {
      const created = path.endsWith("/shares");
      const saved = created ? z.strictObject({ share: shareSchema, token: z.string().regex(/^[A-Za-z0-9_-]{43}$/) }).parse(result).share : shareSchema.parse(result);
      if (saved.tenant_id !== tenant || (created && saved.case_id !== path.split("/")[4]) || (!created && saved.share_id !== path.split("/")[4])) throw new Error("LIFECYCLE_SCOPE_MISMATCH");
      if (created) {
        const requested = z.object({ report_id: id, expected_case_revision: z.number().int().positive(), artifact_kinds: z.array(z.enum(["pdf", "html"])), expected_report_version: z.number().int().nonnegative().optional(), expected_derivative_sha256: digest.optional() }).parse(body);
        if (saved.report_id !== requested.report_id || saved.case_revision !== requested.expected_case_revision || (requested.expected_report_version !== undefined && saved.report_version !== requested.expected_report_version) || (saved.derivative?.derivative_sha256 ?? undefined) !== requested.expected_derivative_sha256 || [...saved.artifacts.map(item => item.kind)].sort().join() !== [...requested.artifact_kinds].sort().join()) throw new Error("LIFECYCLE_SCOPE_MISMATCH");
      }
      const reopened = await getShare(token, tenant, saved.share_id);
      if (!reopened || JSON.stringify(reopened) !== JSON.stringify(saved)) throw new Error("LIFECYCLE_READBACK_MISMATCH");
    } else {
      const saved = scoped(lifecycleSchema.parse(result), tenant, path.split("/")[4]!);
      const reopened = await loadLifecycle(token, tenant, saved.case_id);
      if (reopened.version !== saved.version || JSON.stringify(reopened) !== JSON.stringify(saved)) throw new Error("LIFECYCLE_READBACK_MISMATCH");
    }
    if (!isCurrent()) throw new Error("LIFECYCLE_REQUEST_SUPERSEDED");
    if (sessionStorage.getItem(storageKey) === JSON.stringify(marker)) sessionStorage.removeItem(storageKey); return result;
  }
  catch (failure) {
    if (isCurrent() && failure instanceof Error && /^(LIFECYCLE_VERSION_CONFLICT|REQUEST_VALIDATION_FAILED)$/.test(failure.message)) sessionStorage.removeItem(storageKey);
    throw failure;
  }
}
export function shareUrl(token: string): string {
  if (window.location.protocol !== "https:" || !/^[A-Za-z0-9_-]{43}$/.test(token)) throw new Error("SHARE_LINK_INVALID");
  return `${window.location.origin}/shared#share=${token}`;
}
export function consumeShareFragment(): string {
  const fragment = window.location.hash;
  // Clear the secret synchronously, before requesting any resource or exchanging it.
  if (fragment) window.history.replaceState(null, "", window.location.pathname);
  if (!fragment) return "";
  const found = /^#share=([A-Za-z0-9_-]{43})$/.exec(fragment);
  if (!found) throw new Error("SHARE_LINK_INVALID");
  return found[1]!;
}
async function sharedRequest(path: string, body?: unknown) {
  if (window.location.protocol !== "https:") throw new Error("SHARE_HTTPS_REQUIRED");
  if (!/^\/v1\/shared\/(?:exchange|session|close|artifacts\/(?:pdf|html))$/.test(path)) throw new Error("SHARE_ROUTE_INVALID");
  const response = await fetch(`/api/cpdi-private?${new URLSearchParams({ path })}`, { method: body === undefined ? "GET" : "POST", credentials: "same-origin", cache: "no-store", redirect: "error", headers: body === undefined ? {} : { "Content-Type": "application/json" }, ...(body === undefined ? {} : { body: JSON.stringify(body) }), signal: AbortSignal.timeout(25_000) });
  if (!response.ok) throw new Error("SHARE_UNAVAILABLE");
  return response;
}
export async function exchangeShare(token: string) {
  if (!/^[A-Za-z0-9_-]{43}$/.test(token)) throw new Error("SHARE_LINK_INVALID");
  return sharedViewSchema.parse(await (await sharedRequest("/v1/shared/exchange", { token })).json());
}
export async function currentSharedReport() { return sharedViewSchema.parse(await (await sharedRequest("/v1/shared/session")).json()); }
export async function closeSharedReport() { await sharedRequest("/v1/shared/close", {}); }
export async function downloadSharedReport(view: SharedView, kind: "pdf" | "html") {
  const expected = view.artifacts.find(value => value.kind === kind);
  if (!expected) throw new Error("SHARE_ARTIFACT_INVALID");
  const response = await sharedRequest(`/v1/shared/artifacts/${kind}`);
  const bytes = await response.arrayBuffer();
  const actual = [...new Uint8Array(await crypto.subtle.digest("SHA-256", bytes))].map(value => value.toString(16).padStart(2, "0")).join("");
  if (bytes.byteLength !== expected.size_bytes || actual !== expected.sha256) throw new Error("SHARE_ARTIFACT_INTEGRITY");
  const url = URL.createObjectURL(new Blob([bytes], { type: kind === "pdf" ? "application/pdf" : "text/html" }));
  const anchor = document.createElement("a"); anchor.href = url; anchor.download = `shared-report.${kind}`; anchor.click();
  setTimeout(() => URL.revokeObjectURL(url), 10_000);
}
