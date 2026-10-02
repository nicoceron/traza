import { z } from "zod";
import { canonicalHash } from "./opportunities";
import { PrivateRequestError, privateCaseRequest } from "./private-cases";

const digest = z.string().regex(/^[a-f0-9]{64}$/);
const listId = z.string().regex(/^plist_[A-Za-z0-9._:-]+$/).max(160);
const count = z.number().int().nonnegative();
const planSchema = z.strictObject({ schema_version: z.literal("private-list-purge-plan/1"), tenant_id: z.string(), list_id: listId, list_revision: z.number().int().positive(), list_sha256: digest, content_version: count, evaluated_on: z.string(), retain_until: z.string(), entry_revisions: count, match_keys: count, entry_payload_bytes: count, linked_cases: count, case_uses: count, active_holds: count, inventory_sha256: digest.nullable(), eligible: z.boolean(), blockers: z.array(z.enum(["LIST_NOT_RETIRED", "RETENTION_NOT_DUE", "ACTIVE_CASE_HOLD", "INVENTORY_LIMIT", "ALREADY_PURGED"])).max(5), prior_receipt_sha256: digest.nullable(), sha256: digest });
const receiptSchema = z.strictObject({ schema_version: z.literal("private-list-purge-receipt/1"), tenant_id: z.string(), list_id: listId, list_revision: z.number().int().positive(), list_sha256: digest, plan_sha256: digest, inventory_sha256: digest, entry_payloads_removed: count, match_keys_removed: count, removed_at: z.string(), removed_by: z.string(), scope: z.literal("current_sqlite_entry_payloads_and_match_keys"), secure_delete_enabled: z.literal(true), wal_scrub_verified: z.literal(false), backups_erased: z.literal(false), exported_copies_recalled: z.literal(false), governance_and_case_evidence_retained: z.literal(true), sha256: digest });
const markerSchema = z.strictObject({ key: z.string().uuid(), digest, list: listId, revision: z.number().int().positive(), plan: digest });
type Marker = z.infer<typeof markerSchema>;
export type ListPurgePlan = z.infer<typeof planSchema>;
export type ListPurgeReceipt = z.infer<typeof receiptSchema>;
export type ListRetentionSession = { token: string; tenant: string; actor: string };
const storage = (session: ListRetentionSession) => `cpdi-private-list-purge:${session.tenant}:${session.actor}`;
const base = (list: string) => `/v1/private-lists/${listId.parse(list)}/retention`;
const current = (isCurrent: () => boolean) => { if (!isCurrent()) throw new Error("PRIVATE_LIST_SESSION_CHANGED"); };
export const purgeBlockers = { LIST_NOT_RETIRED: "Retira la lista antes de eliminar su contenido.", RETENTION_NOT_DUE: "El plazo de conservación todavía no ha terminado.", ACTIVE_CASE_HOLD: "Un caso vinculado tiene una orden de conservación activa.", INVENTORY_LIMIT: "El inventario supera el límite de esta operación; requiere revisión del operador.", ALREADY_PURGED: "El contenido de las entradas ya fue eliminado." };
export function pendingListPurge(session: ListRetentionSession) { const value = sessionStorage.getItem(storage(session)); return value ? markerSchema.parse(JSON.parse(value)) : null; }
function clear(session: ListRetentionSession, marker: Marker) { if (sessionStorage.getItem(storage(session)) === JSON.stringify(marker)) sessionStorage.removeItem(storage(session)); }
async function verified<T extends { sha256: string; tenant_id: string; list_id: string }>(value: T, session: ListRetentionSession, list: string) {
  const { sha256, ...body } = value;
  if (value.tenant_id !== session.tenant || value.list_id !== list || await canonicalHash(body) !== sha256) throw new Error("PRIVATE_LIST_PURGE_INTEGRITY_INVALID");
  return value;
}
export async function listPurgePlan(session: ListRetentionSession, list: string) {
  const value = await verified(planSchema.parse(await privateCaseRequest(session.token, `${base(list)}/plan`)), session, list);
  if (value.eligible !== !value.blockers.length || value.eligible && value.inventory_sha256 === null) throw new Error("PRIVATE_LIST_PURGE_INTEGRITY_INVALID");
  return value;
}
export async function listPurgeReceipt(session: ListRetentionSession, list: string) {
  return verified(receiptSchema.parse(await privateCaseRequest(session.token, `${base(list)}/receipt`)), session, list);
}
const command = (marker: Pick<Marker, "list" | "revision" | "plan">) => ({ expected_revision: marker.revision, confirm_list_id: marker.list, plan_sha256: marker.plan, entry_content_only_acknowledged: true });
async function checkMarker(marker: Marker) { if (await canonicalHash({ action: `purge:${marker.list}`, body: command(marker) }) !== marker.digest) throw new Error("PRIVATE_LIST_PURGE_MARKER_INVALID"); }
async function finish(raw: unknown, marker: Marker, session: ListRetentionSession, isCurrent: () => boolean) {
  const saved = await verified(receiptSchema.parse(raw), session, marker.list); current(isCurrent);
  if (saved.removed_by !== session.actor || saved.list_revision !== marker.revision || saved.plan_sha256 !== marker.plan) throw new Error("PRIVATE_LIST_PURGE_INTEGRITY_INVALID");
  const retained = await listPurgeReceipt(session, marker.list); current(isCurrent);
  if (retained.sha256 !== saved.sha256) throw new Error("PRIVATE_LIST_PURGE_READBACK_MISMATCH");
  clear(session, marker); return retained;
}
const operationPath = (marker: Marker) => `/v1/private-list-purge-operations/${marker.key}?request_sha256=${marker.digest}`;
async function submit(session: ListRetentionSession, marker: Marker, isCurrent: () => boolean) {
  await checkMarker(marker); current(isCurrent);
  try { return await finish(await privateCaseRequest(session.token, `${base(marker.list)}/purge`, command(marker), marker.key), marker, session, isCurrent); }
  catch (error) {
    current(isCurrent);
    if (error instanceof PrivateRequestError && [400, 409, 422].includes(error.status) && ["PRIVATE_LIST_PURGE_PLAN_CHANGED", "PRIVATE_LIST_PURGE_BLOCKED", "PRIVATE_LIST_PURGE_CONFIRMATION", "REQUEST_VALIDATION_FAILED"].includes(error.message)) {
      try { await privateCaseRequest(session.token, operationPath(marker)); }
      catch (lookup) { current(isCurrent); if (lookup instanceof PrivateRequestError && lookup.status === 404 && lookup.message === "PRIVATE_LIST_PURGE_NOT_FOUND") clear(session, marker); }
    }
    throw error;
  }
}
export async function purgeListEntries(session: ListRetentionSession, plan: ListPurgePlan, isCurrent: () => boolean) {
  current(isCurrent); await verified(plan, session, plan.list_id); current(isCurrent);
  if (!plan.eligible || plan.blockers.length || plan.inventory_sha256 === null) throw new Error("PRIVATE_LIST_PURGE_BLOCKED");
  const intent = { list: plan.list_id, revision: plan.list_revision, plan: plan.sha256 };
  const hash = await canonicalHash({ action: `purge:${plan.list_id}`, body: command(intent) }); current(isCurrent);
  if (pendingListPurge(session)) throw new Error("PRIVATE_LIST_PURGE_RECONCILE_REQUIRED");
  const marker = { key: crypto.randomUUID(), digest: hash, ...intent };
  sessionStorage.setItem(storage(session), JSON.stringify(marker));
  return submit(session, marker, isCurrent);
}
export async function reconcileListPurge(session: ListRetentionSession, isCurrent: () => boolean) {
  current(isCurrent); const marker = pendingListPurge(session); if (!marker) throw new Error("PRIVATE_LIST_PURGE_NOT_PENDING");
  await checkMarker(marker); current(isCurrent);
  return finish(await privateCaseRequest(session.token, operationPath(marker)), marker, session, isCurrent);
}
export async function retryListPurge(session: ListRetentionSession, isCurrent: () => boolean) {
  current(isCurrent); const marker = pendingListPurge(session); if (!marker) throw new Error("PRIVATE_LIST_PURGE_NOT_PENDING");
  return submit(session, marker, isCurrent);
}
