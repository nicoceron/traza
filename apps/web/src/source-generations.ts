import { z } from "zod";
import { canonicalHash } from "./opportunities";
import { operationsRequest, OperationsRequestError } from "./operations-client";

const hash = z.string().regex(/^[a-f0-9]{64}$/), generationId = z.string().regex(/^generation-[a-f0-9]{64}$/);
const projection = z.literal("supersoc-company-directory/1"), timestamp = z.string().datetime({ offset: true });
const contract = z.strictObject({ projection, source_id: z.literal("www.datos.gov.co:6cat-2gcs"), reader_sha256: hash, adapter_sha256: hash, meaning_contract_sha256: hash, rights_sha256: hash });
const generation = z.strictObject({ schema_version: z.literal("source-generation/1"), generation_id: generationId, contract, artifact_sha256: hash, artifact_bytes: z.number().int().positive().max(100_000_000), manifest_sha256: hash, source_revision: hash, observed_at: timestamp, candidate_count: z.number().int().positive().max(250_000), retained_observations: z.number().int().positive().max(250_000), staged_at: timestamp, staged_by: z.string().min(1).max(200), sha256: hash });
const head = z.strictObject({ projection, version: z.number().int().nonnegative(), current_generation_id: generationId.nullable(), previous_generation_id: generationId.nullable(), receipt_sha256: hash.nullable() });
const page = z.strictObject({ head, items: z.array(generation).max(50), next_before: generationId.nullable() });
const preview = z.strictObject({ schema_version: z.literal("source-promotion-preview/1"), generation, head, action: z.enum(["promote", "rollback"]), authority_sha256: hash, sha256: hash });
const command = z.strictObject({ generation_id: generationId, generation_sha256: hash, expected_version: z.number().int().nonnegative(), expected_current_generation_id: generationId.nullable(), action: z.enum(["promote", "rollback"]), preview_sha256: hash, reason: z.string().trim().min(10).max(2000) });
const receipt = z.strictObject({ schema_version: z.literal("source-promotion/1"), projection, generation_id: generationId, generation_sha256: hash, action: z.enum(["promote", "rollback"]), version: z.number().int().positive(), previous_generation_id: generationId.nullable(), prior_previous_generation_id: generationId.nullable(), prior_receipt_sha256: hash.nullable(), actor_id: z.string().min(1).max(200), tenant_id: z.string().min(1).max(200), operation_key_sha256: hash, request_sha256: hash, authority_sha256: hash, promoted_at: timestamp, reason: z.string().min(10).max(2000), sha256: hash });
const result = z.strictObject({ receipt, audit_projection: z.enum(["recorded", "pending_reconciliation"]) });
const marker = z.strictObject({ key: z.string().uuid(), digest: hash, preview, command });
export type GenerationPage = z.infer<typeof page>;
export type GenerationPreview = z.infer<typeof preview>;
export type GenerationSession = { token: string; tenant: string; actor: string };
export type GenerationResult = z.infer<typeof result>;
const storage = (session: GenerationSession) => `cpdi-generation:${encodeURIComponent(session.tenant)}:${encodeURIComponent(session.actor)}`;
const clearMarker = (session: GenerationSession, current: z.infer<typeof marker>) => { if (sessionStorage.getItem(storage(session)) === JSON.stringify(current)) sessionStorage.removeItem(storage(session)); };
const active = (isCurrent: () => boolean) => { if (!isCurrent()) throw new Error("SOURCE_GENERATION_SESSION_CHANGED"); };
async function hashed(value: { sha256: string }) {
  const { sha256, ...body } = value;
  if (await canonicalHash(body) !== sha256) throw new Error("SOURCE_GENERATION_INTEGRITY_INVALID");
}
async function verifyGeneration(value: z.infer<typeof generation>) {
  await hashed(value);
  const { sha256: _hash, staged_at: _at, staged_by: _by, generation_id, ...identity } = value;
  if (generation_id !== `generation-${await canonicalHash(identity)}`) throw new Error("SOURCE_GENERATION_INTEGRITY_INVALID");
}
function verifyHead(value: z.infer<typeof head>) {
  if ((value.version === 0) !== (value.current_generation_id === null && value.receipt_sha256 === null)
    || (value.version === 0 && value.previous_generation_id !== null)) throw new Error("SOURCE_GENERATION_HEAD_INVALID");
}
export async function generationPage(session: GenerationSession, before?: string) {
  const value = page.parse(await operationsRequest(session.token, `/v1/source-generations${before ? `?before=${generationId.parse(before)}` : ""}`));
  verifyHead(value.head); await Promise.all(value.items.map(verifyGeneration));
  if (new Set(value.items.map(item => item.generation_id)).size !== value.items.length) throw new Error("SOURCE_GENERATION_INTEGRITY_INVALID");
  return value;
}
export async function stageRetainedGeneration(session: GenerationSession, isCurrent: () => boolean) {
  active(isCurrent);
  const value = generation.parse(await operationsRequest(session.token, "/v1/source-generations/stage-retained", {}, crypto.randomUUID()));
  await verifyGeneration(value); active(isCurrent); return value;
}
export async function generationPreview(session: GenerationSession, id: string, action: "promote" | "rollback") {
  const value = preview.parse(await operationsRequest(session.token, `/v1/source-generations/${generationId.parse(id)}/preview?action=${action}`));
  await hashed(value); await verifyGeneration(value.generation); verifyHead(value.head);
  if (value.generation.generation_id !== id || value.action !== action || value.head.current_generation_id === id || (action === "rollback" && value.head.previous_generation_id !== id)) throw new Error("SOURCE_GENERATION_PREVIEW_INVALID");
  return value;
}
export function pendingGeneration(session: GenerationSession) {
  const raw = sessionStorage.getItem(storage(session));
  return raw ? marker.parse(JSON.parse(raw)) : null;
}
async function verifiedReceipt(raw: unknown, current: z.infer<typeof marker>, session: GenerationSession) {
  const value = receipt.parse(raw); await hashed(value);
  if (value.actor_id !== session.actor || value.tenant_id !== session.tenant || value.operation_key_sha256 !== await canonicalHash(current.key)
    || value.request_sha256 !== current.digest || value.generation_id !== current.command.generation_id
    || value.generation_sha256 !== current.command.generation_sha256 || value.version !== current.command.expected_version + 1
    || value.previous_generation_id !== current.command.expected_current_generation_id || value.action !== current.command.action
    || value.authority_sha256 !== current.preview.authority_sha256 || value.reason !== current.command.reason
    || value.prior_receipt_sha256 !== current.preview.head.receipt_sha256 || value.prior_previous_generation_id !== current.preview.head.previous_generation_id) throw new Error("SOURCE_PROMOTION_RECEIPT_INVALID");
  return value;
}
async function verifyMarker(current: z.infer<typeof marker>) {
  await hashed(current.preview); await verifyGeneration(current.preview.generation); verifyHead(current.preview.head);
  if (current.digest !== await canonicalHash({ projection: "supersoc-company-directory/1", command: current.command })
    || current.command.preview_sha256 !== current.preview.sha256 || current.command.generation_id !== current.preview.generation.generation_id
    || current.command.generation_sha256 !== current.preview.generation.sha256 || current.command.expected_version !== current.preview.head.version
    || current.command.expected_current_generation_id !== current.preview.head.current_generation_id || current.command.action !== current.preview.action) throw new Error("SOURCE_PROMOTION_MARKER_INVALID");
}
const definitive = new Set(["SOURCE_GENERATION_VERSION_CONFLICT", "SOURCE_GENERATION_ALREADY_CURRENT", "SOURCE_GENERATION_ROLLBACK_CONFLICT", "SOURCE_GENERATION_PREVIEW_CHANGED", "SOURCE_GENERATION_CONTRACT_CHANGED", "SOURCE_GENERATION_MEANING_REQUIRED", "SOURCE_GENERATION_BLOCKED", "SOURCE_GENERATION_SCHEMA_CHANGED", "SOURCE_GENERATION_FILE_INVALID", "SOURCE_GENERATION_NOT_FOUND", "REQUEST_VALIDATION_FAILED"]);
async function finish(raw: unknown, current: z.infer<typeof marker>, session: GenerationSession, isCurrent: () => boolean) {
  const value = result.parse(raw); await verifiedReceipt(value.receipt, current, session); active(isCurrent);
  // Exact immutable catalog receipt readback, even if a later promotion has changed the head.
  const readback = await operationsRequest(session.token, `/v1/source-generation-operations/${current.key}?request_sha256=${current.digest}`);
  const saved = await verifiedReceipt(readback, current, session); active(isCurrent);
  if (saved.sha256 !== value.receipt.sha256) throw new Error("SOURCE_PROMOTION_RECEIPT_INVALID");
  if (value.audit_projection === "recorded") clearMarker(session, current);
  return value;
}
export async function promoteGeneration(session: GenerationSession, review: GenerationPreview, reason: string, isCurrent: () => boolean) {
  active(isCurrent);
  if (pendingGeneration(session)) throw new Error("SOURCE_PROMOTION_RECONCILE_REQUIRED");
  const body = command.parse({ generation_id: review.generation.generation_id, generation_sha256: review.generation.sha256, expected_version: review.head.version, expected_current_generation_id: review.head.current_generation_id, action: review.action, preview_sha256: review.sha256, reason });
  const current = marker.parse({ key: crypto.randomUUID(), digest: await canonicalHash({ projection: "supersoc-company-directory/1", command: body }), preview: review, command: body });
  await verifyMarker(current); active(isCurrent);
  if (pendingGeneration(session)) throw new Error("SOURCE_PROMOTION_RECONCILE_REQUIRED");
  sessionStorage.setItem(storage(session), JSON.stringify(current));
  return submitPromotion(session, current, isCurrent);
}
async function submitPromotion(session: GenerationSession, current: z.infer<typeof marker>, isCurrent: () => boolean) {
  active(isCurrent);
  try { return await finish(await operationsRequest(session.token, "/v1/source-generations/promotions", current.command, current.key), current, session, isCurrent); }
  catch (error) {
    active(isCurrent);
    if (error instanceof OperationsRequestError && definitive.has(error.code)) {
      try { await operationsRequest(session.token, `/v1/source-generation-operations/${current.key}?request_sha256=${current.digest}`); }
      catch (lookup) { active(isCurrent); if (lookup instanceof OperationsRequestError && lookup.status === 404 && lookup.code === "SOURCE_PROMOTION_NOT_FOUND") clearMarker(session, current); }
    }
    throw error;
  }
}
export async function reconcileGeneration(session: GenerationSession, isCurrent: () => boolean) {
  active(isCurrent); const current = pendingGeneration(session);
  if (!current) throw new Error("SOURCE_PROMOTION_NOT_PENDING");
  await verifyMarker(current); active(isCurrent);
  // Reconciliation only projects an already committed catalog receipt; never promotes.
  return finish(await operationsRequest(session.token, `/v1/source-generation-operations/${current.key}/reconcile`, { request_sha256: current.digest }, crypto.randomUUID()), current, session, isCurrent);
}

/** Explicit same-intent retry for an absent/uncertain receipt. Never allocates a new key. */
export async function retryGeneration(session: GenerationSession, isCurrent: () => boolean) {
  active(isCurrent); const current = pendingGeneration(session);
  if (!current) throw new Error("SOURCE_PROMOTION_NOT_PENDING");
  await verifyMarker(current); active(isCurrent);
  return submitPromotion(session, current, isCurrent);
}
