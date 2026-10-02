import { z } from "zod";
import { canonicalHash, canonicalJson } from "./opportunities";
import { PrivateRequestError, privateCaseRequest } from "./private-cases";
import { readWork } from "./workflows";

const id = z.string().regex(/^[A-Za-z0-9][A-Za-z0-9._:-]{0,159}$/), hash = z.string().regex(/^[a-f0-9]{64}$/);
const selection = z.strictObject({ case_id: id, revision: z.number().int().positive(), sha256: hash });
const items = z.array(selection).min(1).max(50).refine(rows => rows.map(row => row.case_id).join("\n") === [...new Set(rows.map(row => row.case_id))].sort().join("\n"));
export const assignmentInputSchema = z.strictObject({ target_owner: id, items });
export type AssignmentInput = z.infer<typeof assignmentInputSchema>;
const confirmation = assignmentInputSchema.extend({ preview_sha256: hash });
export const assignmentPreviewSchema = z.strictObject({ schema_version: z.literal("case-assignment-preview/1"), tenant_id: id, principal_id: id, target_owner: id, target_membership_sha256: hash, items: z.array(selection.extend({ title: z.string().min(1).max(300), owner: id, decision: z.string() })).min(1).max(50), effect: z.literal("owner_only_preserve_tasks_and_decision"), sha256: hash });
export type AssignmentPreview = z.infer<typeof assignmentPreviewSchema>;
export const assignmentReceiptSchema = z.strictObject({ schema_version: z.literal("case-assignment-receipt/1"), tenant_id: id, principal_id: id, target_owner: id, target_membership_sha256: hash, operation_key_sha256: hash, request_sha256: hash, preview_sha256: hash, items: z.array(selection.extend({ previous_revision: z.number().int().positive(), previous_sha256: hash, previous_owner: id })).min(1).max(50), recorded_at: z.string().datetime({ offset: true }), sha256: hash });
export type AssignmentReceipt = z.infer<typeof assignmentReceiptSchema>;
const markerSchema = z.strictObject({ key: z.string().uuid(), digest: hash, body: confirmation });
export type AssignmentMarker = z.infer<typeof markerSchema>;
export type AssignmentScope = { tenant: string; actor: string; token: string; session?: string | undefined };
const unsigned = <T extends { sha256: string }>(value: T) => { const { sha256: _hash, ...body } = value; return body; };
const digest = (body: z.infer<typeof confirmation>) => canonicalHash({ action: "case_owner_assignment", body });
const storageKey = async (scope: AssignmentScope) => `cpdi:case-assignment:1:${await canonicalHash([scope.tenant, scope.actor, scope.token, scope.session ?? null])}`;

export async function readAssignmentMarker(scope: AssignmentScope) {
  const raw = sessionStorage.getItem(await storageKey(scope));
  if (raw === null) return null;
  const marker = markerSchema.parse(JSON.parse(raw));
  if (marker.digest !== await digest(marker.body)) throw new Error("ASSIGNMENT_MARKER_INVALID");
  return marker;
}
async function remember(scope: AssignmentScope, marker: AssignmentMarker | null, expected?: AssignmentMarker) {
  const key = await storageKey(scope), raw = sessionStorage.getItem(key);
  const prior = raw === null ? null : markerSchema.parse(JSON.parse(raw));
  if (prior && prior.digest !== await digest(prior.body)) throw new Error("ASSIGNMENT_MARKER_INVALID");
  if (marker && prior && canonicalJson(prior) !== canonicalJson(marker)) throw new Error("ASSIGNMENT_PENDING");
  if (!marker && prior && (!expected || canonicalJson(prior) !== canonicalJson(expected))) throw new Error("ASSIGNMENT_PENDING_CHANGED");
  // Compare once more after async hashing; never overwrite or clear a concurrently changed intent.
  if (sessionStorage.getItem(key) !== raw) throw new Error("ASSIGNMENT_PENDING_CHANGED");
  if (marker) sessionStorage.setItem(key, JSON.stringify(marker));
  else sessionStorage.removeItem(key);
}
export async function previewAssignment(scope: AssignmentScope, input: AssignmentInput) {
  const body = assignmentInputSchema.parse(input);
  const value = assignmentPreviewSchema.parse(await privateCaseRequest(scope.token, "/v1/case-assignments/preview", body, crypto.randomUUID()));
  if (value.tenant_id !== scope.tenant || value.principal_id !== scope.actor || value.target_owner !== body.target_owner || canonicalJson(value.items.map(({ case_id, revision, sha256 }) => ({ case_id, revision, sha256 }))) !== canonicalJson(body.items) || await canonicalHash(unsigned(value)) !== value.sha256) throw new Error("ASSIGNMENT_PREVIEW_INVALID");
  return value;
}
export async function prepareAssignment(scope: AssignmentScope, preview: AssignmentPreview) {
  if (await readAssignmentMarker(scope)) throw new Error("ASSIGNMENT_PENDING");
  if (preview.tenant_id !== scope.tenant || preview.principal_id !== scope.actor || await canonicalHash(unsigned(preview)) !== preview.sha256) throw new Error("ASSIGNMENT_PREVIEW_INVALID");
  const body = confirmation.parse({ target_owner: preview.target_owner, items: preview.items.map(({ case_id, revision, sha256 }) => ({ case_id, revision, sha256 })), preview_sha256: preview.sha256 });
  return { key: crypto.randomUUID(), digest: await digest(body), body };
}
async function checked(scope: AssignmentScope, marker: AssignmentMarker, raw: unknown) {
  const receipt = assignmentReceiptSchema.parse(raw);
  if (receipt.tenant_id !== scope.tenant || receipt.principal_id !== scope.actor || receipt.target_owner !== marker.body.target_owner || receipt.request_sha256 !== marker.digest || receipt.operation_key_sha256 !== await canonicalHash(marker.key) || receipt.preview_sha256 !== marker.body.preview_sha256 || receipt.items.length !== marker.body.items.length || await canonicalHash(unsigned(receipt)) !== receipt.sha256) throw new Error("ASSIGNMENT_RECEIPT_INVALID");
  for (let index = 0; index < receipt.items.length; index++) {
    const item = receipt.items[index]!, requested = marker.body.items[index]!;
    if (item.case_id !== requested.case_id || item.previous_revision !== requested.revision || item.previous_sha256 !== requested.sha256 || item.revision !== requested.revision + 1) throw new Error("ASSIGNMENT_RECEIPT_INVALID");
  }
  for (let index = 0; index < receipt.items.length; index += 5) await Promise.all(receipt.items.slice(index, index + 5).map(async item => {
    const work = await readWork(scope.token, scope.tenant, item.case_id, item.revision);
    if (work.sha256 !== item.sha256 || work.previous_sha256 !== item.previous_sha256 || work.content.owner !== receipt.target_owner) throw new Error("ASSIGNMENT_READBACK_INVALID");
  }));
  return receipt;
}
export async function reconcileAssignment(scope: AssignmentScope, marker: AssignmentMarker) {
  const raw = await privateCaseRequest(scope.token, `/v1/case-assignment-operations/${marker.key}?request_sha256=${marker.digest}`);
  const receipt = await checked(scope, marker, raw);
  await remember(scope, null, marker);
  return receipt;
}
const definitive = /^(ASSIGNMENT_CASE_CHANGED|ASSIGNMENT_PREVIEW_CHANGED|ASSIGNMENT_MEMBER_UNAVAILABLE|ASSIGNMENT_WORKFLOW_REQUIRED|WORK_OWNER_INVALID|REQUEST_VALIDATION_FAILED)$/;
export async function sendAssignment(scope: AssignmentScope, marker: AssignmentMarker, active: () => boolean = () => true) {
  if (marker.digest !== await digest(confirmation.parse(marker.body))) throw new Error("ASSIGNMENT_MARKER_INVALID");
  if (!active()) throw new Error("ASSIGNMENT_SCOPE_CHANGED");
  await remember(scope, marker);
  if (!active()) throw new Error("ASSIGNMENT_SCOPE_CHANGED");
  let failure: unknown;
  try { await privateCaseRequest(scope.token, "/v1/case-assignments", marker.body, marker.key); }
  catch (error) { failure = error; }
  try { return await reconcileAssignment(scope, marker); }
  catch (error) {
    // Only a definite pre-commit refusal plus an authorized missing receipt releases the command.
    if (error instanceof PrivateRequestError && error.status === 404 && error.message === "ASSIGNMENT_OPERATION_NOT_FOUND" && failure instanceof PrivateRequestError && [400, 409, 422].includes(failure.status) && definitive.test(failure.message)) await remember(scope, null, marker);
    throw failure ?? error;
  }
}
