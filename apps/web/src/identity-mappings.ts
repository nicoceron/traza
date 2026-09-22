import { z } from "zod";
import { canonicalHash } from "./opportunities";
import { privateCaseRequest } from "./private-cases";
import { pageSchema, readWork, workSchema, type Work } from "./workflows";

const id = z.string().trim().min(1).max(160).regex(/^[A-Za-z0-9][A-Za-z0-9._:-]*$/);
const digest = z.string().regex(/^[a-f0-9]{64}$/);
const reason = z.string().trim().min(3).max(2000);
export const observationPointerSchema = z.strictObject({ case_id: id, work_revision: z.number().int().positive(), work_sha256: digest, evidence_id: id, evidence_sha256: digest });
export const createIdentitySchema = z.strictObject({ subject: observationPointerSchema, source: observationPointerSchema, purpose: reason, rationale: reason });
export const replaceIdentitySchema = createIdentitySchema.extend({ expected_revision: z.number().int().positive(), expected_sha256: digest });
export const reviewIdentitySchema = z.strictObject({ expected_revision: z.number().int().positive(), expected_sha256: digest, decision: z.enum(["accepted", "rejected", "disputed"]), rationale: reason });
const retained = z.strictObject({ pointer: observationPointerSchema, evidence: workSchema.shape.evidence.element });
export const identityMappingSchema = z.strictObject({ schema_version: z.literal("identity-mapping/1"), mapping_id: id, tenant_id: id, revision: z.number().int().positive(), subject: retained, source: retained, purpose: reason, status: z.enum(["unresolved", "accepted", "rejected", "disputed"]), rationale: reason, classification: z.literal("tenant_reviewed_assertion"), canonical_merge: z.literal(false), official_verification: z.literal(false), updated_by: id, updated_at: z.string().datetime({ offset: true }), previous_sha256: digest.nullable(), sha256: digest });
export const identityViewSchema = z.strictObject({ record: identityMappingSchema, subject_current: z.boolean(), source_current: z.boolean(), effective_state: z.enum(["unresolved", "accepted", "rejected", "disputed", "stale"]) });
const mappingPage = z.strictObject({ items: z.array(identityViewSchema).max(20), next_cursor: z.string().nullable() });
const historyPage = z.strictObject({ items: z.array(identityMappingSchema).max(20), next_cursor: z.string().nullable() });
export type IdentityMapping = z.infer<typeof identityMappingSchema>;
export type IdentityView = z.infer<typeof identityViewSchema>;
export type IdentityCommand = { action: "create"; body: z.infer<typeof createIdentitySchema> } | { action: `replace:${string}`; body: z.infer<typeof replaceIdentitySchema> } | { action: `review:${string}`; body: z.infer<typeof reviewIdentitySchema> };

export function observationPointer(work: Work, evidenceId: string) {
  const evidence = work.evidence.find(item => item.evidence_id === evidenceId && item.kind === "directory");
  if (!evidence) throw new Error("IDENTITY_DIRECTORY_OBSERVATION_REQUIRED");
  return observationPointerSchema.parse({ case_id: work.case_id, work_revision: work.revision, work_sha256: work.sha256, evidence_id: evidence.evidence_id, evidence_sha256: evidence.sha256 });
}
export async function validateIdentity(value: unknown, tenant: string) {
  const record = identityMappingSchema.parse(value);
  if (record.tenant_id !== tenant) throw new Error("IDENTITY_TENANT_MISMATCH");
  const { sha256, ...payload } = record;
  if (await canonicalHash(payload) !== sha256) throw new Error("IDENTITY_MAPPING_INTEGRITY_INVALID");
  for (const item of [record.subject, record.source]) {
    if (item.evidence.kind !== "directory" || item.pointer.evidence_id !== item.evidence.evidence_id || item.pointer.evidence_sha256 !== item.evidence.sha256 || await canonicalHash(item.evidence.payload) !== item.evidence.sha256) throw new Error("IDENTITY_OBSERVATION_BINDING_INVALID");
  }
  return record;
}
async function validateView(value: unknown, tenant: string) {
  const view = identityViewSchema.parse(value); const record = await validateIdentity(view.record, tenant);
  if (view.effective_state !== (view.subject_current && view.source_current ? record.status : "stale")) throw new Error("IDENTITY_EFFECTIVE_STATE_INVALID");
  return { ...view, record };
}
export async function readIdentity(token: string, tenant: string, mappingId: string, revision?: number) {
  id.parse(mappingId);
  const view = await validateView(await privateCaseRequest(token, `/v1/identity-mappings/${mappingId}${revision ? `?revision=${revision}` : ""}`), tenant);
  if (view.record.mapping_id !== mappingId || revision && view.record.revision !== revision) throw new Error("IDENTITY_MAPPING_SCOPE_INVALID");
  return view;
}
export async function listIdentity(token: string, tenant: string, subjectCaseId: string, cursor = "") {
  const params = new URLSearchParams({ subject_case_id: id.parse(subjectCaseId), limit: "20", ...(cursor ? { cursor } : {}) });
  const page = mappingPage.parse(await privateCaseRequest(token, `/v1/identity-mappings?${params}`));
  const items = await Promise.all(page.items.map(item => validateView(item, tenant)));
  if (items.some(item => item.record.subject.pointer.case_id !== subjectCaseId)) throw new Error("IDENTITY_SUBJECT_SCOPE_INVALID");
  return { ...page, items };
}
export async function identityConflicts(token: string, tenant: string, mappingId: string, cursor = "") {
  id.parse(mappingId); const params = new URLSearchParams({ limit: "20", ...(cursor ? { cursor } : {}) });
  const page = mappingPage.parse(await privateCaseRequest(token, `/v1/identity-mappings/${mappingId}/conflicts?${params}`));
  return { ...page, items: await Promise.all(page.items.map(item => validateView(item, tenant))) };
}
export async function identityHistory(token: string, tenant: string, mappingId: string, before = "") {
  id.parse(mappingId); const params = new URLSearchParams({ limit: "20", ...(before ? { before } : {}) });
  const page = historyPage.parse(await privateCaseRequest(token, `/v1/identity-mappings/${mappingId}/history?${params}`));
  const items = await Promise.all(page.items.map(item => validateIdentity(item, tenant)));
  if (items.some(item => item.mapping_id !== mappingId)) throw new Error("IDENTITY_MAPPING_SCOPE_INVALID");
  return { ...page, items };
}
export async function identityWorkOptions(token: string, cursor = "") {
  const params = new URLSearchParams({ limit: "20", ...(cursor ? { cursor } : {}) });
  return pageSchema.parse(await privateCaseRequest(token, `/v1/workflows?${params}`));
}
export async function currentIdentityPointers(token: string, tenant: string, record: IdentityMapping) {
  const [subject, source] = await Promise.all([readWork(token, tenant, record.subject.pointer.case_id), readWork(token, tenant, record.source.pointer.case_id)]);
  return { subject: observationPointer(subject, record.subject.pointer.evidence_id), source: observationPointer(source, record.source.pointer.evidence_id) };
}
const markerSchema = z.strictObject({ key: z.string().uuid(), digest, action: z.string().min(1).max(180) });
const storageKey = (tenant: string, actor: string) => `cpdi-identity-operation:${tenant}:${actor}`;
export function pendingIdentity(tenant: string, actor: string) { const raw = sessionStorage.getItem(storageKey(tenant, actor)); return raw ? markerSchema.parse(JSON.parse(raw)) : null; }
async function verifyCommandReceipt(record: IdentityMapping, action: string, digest: string, actor: string) {
  if (record.updated_by !== actor) throw new Error("IDENTITY_COMMAND_SCOPE_MISMATCH");
  const proposal = { subject: record.subject.pointer, source: record.source.pointer, purpose: record.purpose, rationale: record.rationale };
  let body: unknown;
  if (action === "create") {
    if (record.revision !== 1 || record.previous_sha256 !== null || record.status !== "unresolved") throw new Error("IDENTITY_COMMAND_SCOPE_MISMATCH");
    body = proposal;
  } else {
    const [operation, mappingId] = action.split(":");
    if (mappingId !== record.mapping_id || !record.previous_sha256 || record.revision < 2) throw new Error("IDENTITY_COMMAND_SCOPE_MISMATCH");
    const expected = { expected_revision: record.revision - 1, expected_sha256: record.previous_sha256 };
    if (operation === "replace" && record.status === "unresolved") body = { ...proposal, ...expected };
    else if (operation === "review" && record.status !== "unresolved") body = { ...expected, decision: record.status, rationale: record.rationale };
    else throw new Error("IDENTITY_COMMAND_SCOPE_MISMATCH");
  }
  if (await canonicalHash({ action, body }) !== digest) throw new Error("IDENTITY_COMMAND_SCOPE_MISMATCH");
}
export async function mutateIdentity(token: string, tenant: string, actor: string, input: IdentityCommand) {
  const command = { ...input, body: input.action === "create" ? createIdentitySchema.parse(input.body) : input.action.startsWith("replace:") ? replaceIdentitySchema.parse(input.body) : reviewIdentitySchema.parse(input.body) };
  const hashed = await canonicalHash(command); const key = storageKey(tenant, actor);
  let marker = pendingIdentity(tenant, actor);
  if (marker && (marker.digest !== hashed || marker.action !== command.action)) throw new Error("IDENTITY_RECONCILE_REQUIRED");
  if (!marker) { marker = { key: crypto.randomUUID(), digest: hashed, action: command.action }; sessionStorage.setItem(key, JSON.stringify(marker)); }
  const [operation, mappingId] = command.action.split(":");
  if (mappingId) id.parse(mappingId);
  const path = operation === "create" ? "/v1/identity-mappings" : `/v1/identity-mappings/${mappingId}/${operation === "replace" ? "observations" : "review"}`;
  let saved: IdentityMapping;
  try { saved = await validateIdentity(await privateCaseRequest(token, path, command.body, marker.key), tenant); }
  catch (failure) {
    if (failure instanceof Error && /^(?:IDENTITY_(?:VERSION_CONFLICT|MAPPING_EXISTS|WORK_HASH_MISMATCH|EVIDENCE_MISMATCH|OBSERVATION_STALE|SUBJECT_INVALID|SOURCE_PROVENANCE_REQUIRED|DISTINCT_OBSERVATIONS_REQUIRED|MAPPING_SCOPE_INVALID|MAPPING_TOO_LARGE)|REQUEST_VALIDATION_FAILED)$/.test(failure.message)) sessionStorage.removeItem(key);
    throw failure;
  }
  await verifyCommandReceipt(saved, marker.action, marker.digest, actor);
  const reopened = await readIdentity(token, tenant, saved.mapping_id, saved.revision);
  if (reopened.record.sha256 !== saved.sha256) throw new Error("IDENTITY_READBACK_MISMATCH");
  sessionStorage.removeItem(key); return reopened;
}
export async function reconcileIdentity(token: string, tenant: string, actor: string) {
  const marker = pendingIdentity(tenant, actor); if (!marker) throw new Error("IDENTITY_PENDING_REQUIRED");
  const saved = await validateIdentity(await privateCaseRequest(token, `/v1/identity-mapping-operations/${marker.key}?request_sha256=${marker.digest}`), tenant);
  await verifyCommandReceipt(saved, marker.action, marker.digest, actor);
  const reopened = await readIdentity(token, tenant, saved.mapping_id, saved.revision);
  if (saved.sha256 !== reopened.record.sha256) throw new Error("IDENTITY_READBACK_MISMATCH");
  sessionStorage.removeItem(storageKey(tenant, actor)); return reopened;
}
