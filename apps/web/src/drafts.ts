import { z } from "zod";
import { canonicalHash, canonicalJson } from "./opportunities";
import { privateCaseRequest } from "./private-cases";

// Server-side recoverable drafts. Private text lives only in P05 and in React state;
// browser storage never receives it. Uncertain commands keep their key in memory.
export const DRAFT_PAYLOAD_BYTES = 49_152;
const digest = z.string().regex(/^[a-f0-9]{64}$/);
const id = z.string().regex(/^[A-Za-z0-9][A-Za-z0-9._:-]{0,159}$/);
const draftId = z.string().regex(/^draft-[a-f0-9]{40}$/);
const time = z.string().datetime({ offset: true });
export const workKinds = ["opportunity", "shortlist", "relationship", "market"] as const;
export const draftTargetSchema = z.strictObject({ kind: z.enum(["new_case", "case_revision"]), form: z.enum(["workflow", "case_note"]), case_id: id.nullable(), work_kind: z.enum(workKinds).nullable(), selection_sha256: digest.nullable() });
export type DraftTarget = z.infer<typeof draftTargetSchema>;
export const draftRecordSchema = z.strictObject({ schema_version: z.literal("workspace-draft/1"), draft_id: draftId, tenant_id: id, principal_id: id, target: draftTargetSchema, version: z.number().int().positive(), base_revision: z.number().int().positive().nullable(), payload: z.record(z.string(), z.unknown()), payload_sha256: digest, previous_sha256: digest.nullable(), updated_at: time, expires_at: time, sha256: digest });
export type DraftRecord = z.infer<typeof draftRecordSchema>;
export const draftReceiptSchema = z.strictObject({ schema_version: z.literal("workspace-draft-receipt/1"), draft_id: draftId, target: draftTargetSchema, action: z.enum(["save", "discard"]), version: z.number().int().positive(), base_revision: z.number().int().positive().nullable(), payload_sha256: digest, sha256: digest, recorded_at: time, expires_at: time.nullable() });
export type DraftReceipt = z.infer<typeof draftReceiptSchema>;
export const draftSummarySchema = z.strictObject({ draft_id: draftId, target: draftTargetSchema, label: z.string().max(300), version: z.number().int().positive(), base_revision: z.number().int().positive().nullable(), payload_sha256: digest, sha256: digest, updated_at: time, expires_at: time });
export type DraftSummary = z.infer<typeof draftSummarySchema>;
const draftPageSchema = z.strictObject({ items: z.array(draftSummarySchema).max(50), next_cursor: z.string().nullable() });
export type DraftScope = { tenant: string; actor: string };
export type DraftCommand = { action: "save"; body: { target: DraftTarget; expected_version: number; base_revision: number | null; payload: Record<string, unknown> } } | { action: "discard"; body: { expected_version: number } };
export type DraftMarker = { key: string; digest: string; draftId: string; command: DraftCommand };

export const caseTarget = (caseId: string): DraftTarget => ({ kind: "case_revision", form: "workflow", case_id: id.parse(caseId), work_kind: null, selection_sha256: null });
export const noteTarget = (): DraftTarget => ({ kind: "new_case", form: "case_note", case_id: null, work_kind: null, selection_sha256: null });
export type WorkSelection = { kind: (typeof workKinds)[number]; candidate_ids: string[]; opportunity_case_id: string | null; market_query: string; market_family: string };
export async function newWorkTarget(selection: WorkSelection): Promise<DraftTarget> {
  return { kind: "new_case", form: "workflow", case_id: null, work_kind: selection.kind, selection_sha256: await canonicalHash(selection) };
}
export async function draftIdFor(target: DraftTarget) { return `draft-${(await canonicalHash(draftTargetSchema.parse(target))).slice(0, 40)}`; }
export function payloadBytes(payload: unknown) { return new TextEncoder().encode(canonicalJson(payload)).byteLength; }

export async function validateDraft(raw: unknown, scope: DraftScope, expectedId?: string) {
  const record = draftRecordSchema.parse(raw); const { sha256, ...unsigned } = record;
  if (record.tenant_id !== scope.tenant || record.principal_id !== scope.actor || (expectedId && record.draft_id !== expectedId) || record.draft_id !== await draftIdFor(record.target) || await canonicalHash(record.payload) !== record.payload_sha256 || await canonicalHash(unsigned) !== sha256) throw new Error("DRAFT_INTEGRITY_INVALID");
  return record;
}
/** Null means no unexpired draft; a failed read is an error, never an absent draft. */
export async function readDraft(token: string, scope: DraftScope, id: string): Promise<DraftRecord | null> {
  draftId.parse(id);
  try { return await validateDraft(await privateCaseRequest(token, `/v1/drafts/${id}`), scope, id); }
  catch (error) { if (error instanceof Error && error.message === "DRAFT_NOT_FOUND") return null; throw error; }
}
export async function listDrafts(token: string, cursor: string | null = null, limit = 20) {
  return draftPageSchema.parse(await privateCaseRequest(token, `/v1/drafts?${new URLSearchParams({ limit: String(limit), ...(cursor ? { cursor } : {}) })}`));
}
// These responses prove the command did not commit; anything else stays uncertain.
const definitive = /^(?:DRAFT_VERSION_CONFLICT|DRAFT_LIMIT_REACHED|DRAFT_NOT_FOUND|DRAFT_ID_MISMATCH|DRAFT_ID_INVALID|DRAFT_BASE_REVISION_INVALID|DRAFT_OPERATION_MISMATCH|WORK_NOT_FOUND|NOT_FOUND|REQUEST_VALIDATION_FAILED|PRIVATE_BODY_BOUND|PRIVATE_QUERY_DENIED|PRIVATE_PATH_INVALID|PRIVATE_ROUTE_DENIED|PRIVATE_BEARER_REQUIRED|BEARER_REQUIRED|UNAUTHORIZED|PERMISSION_DENIED|FORBIDDEN|TENANT_SCOPE_MISMATCH)$/;
async function checked(token: string, scope: DraftScope, marker: DraftMarker, raw: unknown) {
  const receipt = draftReceiptSchema.parse(raw), { command } = marker;
  const expectedPayload = command.action === "save" ? await canonicalHash(command.body.payload) : null;
  if (receipt.draft_id !== marker.draftId || receipt.action !== command.action || (command.action === "save" ? receipt.version !== command.body.expected_version + 1 || receipt.payload_sha256 !== expectedPayload || canonicalJson(receipt.target) !== canonicalJson(command.body.target) : receipt.version !== command.body.expected_version)) throw new Error("DRAFT_RECEIPT_MISMATCH");
  const record = await readDraft(token, scope, marker.draftId);
  // Read back the retained state; a discard must not leave the discarded version readable.
  if (command.action === "save" ? record?.sha256 !== receipt.sha256 : record?.sha256 === receipt.sha256) throw new Error("DRAFT_READBACK_MISMATCH");
  return { receipt, record };
}
export async function prepareDraftCommand(draft: string, command: DraftCommand, pending: DraftMarker | null): Promise<DraftMarker> {
  draftId.parse(draft);
  if (command.action === "save" && payloadBytes(command.body.payload) > DRAFT_PAYLOAD_BYTES) throw new Error("DRAFT_TOO_LARGE");
  const value = await canonicalHash({ action: command.action, draft_id: draft, body: command.body });
  if (pending && (pending.digest !== value || pending.draftId !== draft)) throw new Error("DRAFT_RECONCILE_PENDING");
  return pending ?? { key: crypto.randomUUID(), digest: value, draftId: draft, command };
}
/** Send one prepared command; ``remember`` holds the in-memory marker until a definitive answer. */
export async function sendDraftCommand(token: string, scope: DraftScope, marker: DraftMarker, remember: (marker: DraftMarker | null) => void) {
  remember(marker);
  let raw: unknown;
  try { raw = await privateCaseRequest(token, marker.command.action === "save" ? `/v1/drafts/${marker.draftId}` : `/v1/drafts/${marker.draftId}/discard`, marker.command.body, marker.key); }
  catch (error) { if (error instanceof Error && definitive.test(error.message)) remember(null); throw error; }
  const result = await checked(token, scope, marker, raw);
  remember(null); return result;
}
/** Recover an uncertain command by its receipt; NOT_FOUND keeps the marker for an exact retry. */
export async function reconcileDraftCommand(token: string, scope: DraftScope, marker: DraftMarker, remember: (marker: DraftMarker | null) => void) {
  const raw = await privateCaseRequest(token, `/v1/draft-operations/${marker.key}?request_sha256=${marker.digest}`);
  const result = await checked(token, scope, marker, raw);
  remember(null); return result;
}
export const draftTargetLabels: Record<string, string> = { case_revision: "Edición de un caso guardado", opportunity: "Nueva oportunidad", shortlist: "Nueva lista de proveedores", relationship: "Nueva revisión de relación", market: "Nuevo informe de mercado", case_note: "Nuevo caso con nota" };
export function draftLabel(target: DraftTarget) { return target.kind === "case_revision" ? draftTargetLabels.case_revision! : target.form === "case_note" ? draftTargetLabels.case_note! : draftTargetLabels[target.work_kind ?? ""] ?? "Borrador"; }
