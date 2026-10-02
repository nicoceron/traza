import { z } from "zod";
import { canonicalHash } from "./opportunities";
import { privateCaseRequest, PrivateRequestError } from "./private-cases";
import { changeSchema, repeatPageSchema, repeatRead, type RepeatScope } from "./repeated-work";

const hash = z.string().regex(/^[a-f0-9]{64}$/), text = z.string();
export const changeHistorySchema = z.strictObject({
  tenant_id: text, change_id: text, case_id: text, version: z.number().int().positive(),
  event: z.enum(["legacy_baseline", "detected", "reviewed", "recurred"]),
  principal_id: text.nullable(), recorded_at: text.nullable(),
  state: z.enum(["open", "acknowledged"]), owner: text, receipt: text.nullable(),
  acknowledged_by: text.nullable(), acknowledged_at: text.nullable(),
  before_revision: z.number().int().positive(), after_revision: z.number().int().positive(),
  change_sha256: hash, sha256: hash,
});
export type ChangeHistoryEntry = z.infer<typeof changeHistorySchema>;
const revisionSchema = z.strictObject({ entry: changeHistorySchema, value: changeSchema });
export type ChangeRevision = z.infer<typeof revisionSchema>;
export type ChangeFilters = { state: "all" | "open" | "acknowledged"; owner: string; case_id: string };
export const defaultChangeFilters: ChangeFilters = { state: "open", owner: "", case_id: "" };
export function changeInboxPath(filters: ChangeFilters, cursor?: string, limit = 20) {
  const query = new URLSearchParams({ ...filters, limit: String(limit), ...(cursor ? { cursor } : {}) });
  return `/v1/changes?${query}`;
}
export function readChangeInbox(token: string, scope: RepeatScope, filters: ChangeFilters, cursor?: string, limit = 20) {
  return repeatRead(token, scope, changeInboxPath(filters, cursor, limit), repeatPageSchema(changeSchema));
}
async function verifyEntry(value: ChangeHistoryEntry, scope: RepeatScope, change: string, caseId: string) {
  const { sha256, ...body } = value;
  if (value.tenant_id !== scope.tenant || value.change_id !== change || value.case_id !== caseId ||
      await canonicalHash(body) !== sha256 ||
      (value.event === "legacy_baseline" ? value.principal_id !== null || value.recorded_at !== null : !value.principal_id || !value.recorded_at)) throw new Error("CHANGE_HISTORY_INVALID");
  return value;
}
export async function readChangeHistory(token: string, scope: RepeatScope, change: string, caseId: string, cursor?: string) {
  const query = new URLSearchParams({ limit: "10", ...(cursor ? { cursor } : {}) });
  const value = repeatPageSchema(changeHistorySchema).parse(await privateCaseRequest(token, `/v1/changes/${encodeURIComponent(change)}/history?${query}`));
  await Promise.all(value.items.map(item => verifyEntry(item, scope, change, caseId)));
  if (new Set(value.items.map(item => item.version)).size !== value.items.length || value.items.some((item, i) => i > 0 && item.version >= value.items[i - 1]!.version)) throw new Error("CHANGE_HISTORY_INVALID");
  return value;
}
export async function readChangeRevision(token: string, scope: RepeatScope, expected: Pick<ChangeHistoryEntry, "change_id" | "case_id" | "version" | "sha256" | "change_sha256">) {
  const result = revisionSchema.parse(await privateCaseRequest(token, `/v1/changes/${encodeURIComponent(expected.change_id)}/history/${expected.version}`));
  await verifyEntry(result.entry, scope, expected.change_id, expected.case_id);
  if (result.entry.sha256 !== expected.sha256 || result.value.version !== expected.version ||
      result.value.change_id !== expected.change_id || result.value.case_id !== expected.case_id ||
      await canonicalHash(result.value) !== expected.change_sha256) throw new Error("CHANGE_HISTORY_INVALID");
  return result;
}

/** Resolve current authorized state, then verify its exact retained version. */
export async function readChangeDetail(token: string, scope: RepeatScope, changeId: string) {
  const value = await repeatRead(token, scope, `/v1/changes/${encodeURIComponent(changeId)}`, changeSchema);
  if (value.change_id !== changeId || value.before.case_id !== value.case_id || value.after.case_id !== value.case_id) throw new Error("CHANGE_HISTORY_INVALID");
  const retained = revisionSchema.parse(await privateCaseRequest(token, `/v1/changes/${encodeURIComponent(changeId)}/history/${value.version}`));
  await verifyEntry(retained.entry, scope, changeId, value.case_id);
  if (retained.entry.version !== value.version || await canonicalHash(value) !== retained.entry.change_sha256 || await canonicalHash(retained.value) !== retained.entry.change_sha256) throw new Error("CHANGE_HISTORY_INVALID");
  return value;
}
export function changeAccessFailure(error: unknown) {
  return error instanceof PrivateRequestError && [401, 403, 404].includes(error.status);
}
