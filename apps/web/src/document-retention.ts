import { z } from "zod";
import { canonicalHash } from "./opportunities";
import { privateCaseRequest } from "./private-cases";
import { documentViewSchema, hash, id, stamp, validateDocument, mutateDocument, reconcileDocument, pendingDocumentOperation, type DocumentCurrent, type DocumentView } from "./documents";

export const retentionPlanSchema = z.strictObject({ schema_version: z.literal("submitted-document-retention/1"), tenant_id: id, case_id: id, document_id: id, document_revision: z.number().int().positive(), document_sha256: hash, object_sha256: hash, object_size_bytes: z.number().int().positive(), lifecycle_version: z.number().int().nonnegative(), retain_until: stamp.nullable(), submission_id: id.nullable(), submission_sha256: hash.nullable(), content_rows: z.number().int().nonnegative(), content_bytes: z.number().int().nonnegative(), extraction_revisions: z.number().int().nonnegative(), document_revisions: z.number().int().positive(), active_holds: z.number().int().nonnegative(), content_inventory_sha256: hash.nullable(), linkage_sha256: hash.nullable(), eligible: z.boolean(), blockers: z.array(z.string()).max(12), sha256: hash });
export type DocumentRetentionPlan = z.infer<typeof retentionPlanSchema>;
const pageSchema = z.strictObject({ items: z.array(documentViewSchema).max(50), next_cursor: id.nullable() });
export type RetentionScope = { tenant: string; actor: string; caseId: string };
function active(current: DocumentCurrent) { if (!current()) throw new Error("DOCUMENT_SCOPE_CHANGED"); }
async function metadata(raw: unknown, scope: RetentionScope, documentId?: string) {
  const value = await validateDocument(raw, scope.tenant);
  if (value.document.case_id !== scope.caseId || documentId && value.document.document_id !== documentId || value.display_name !== null || value.content_available) throw new Error("DOCUMENT_SCOPE_MISMATCH");
  return value;
}
export async function retentionDocuments(token: string, scope: RetentionScope, after: string | undefined, current: DocumentCurrent) {
  active(current);
  const query = new URLSearchParams({ limit: "20", ...(after ? { after: id.parse(after) } : {}) });
  const page = pageSchema.parse(await privateCaseRequest(token, `/v1/lifecycle/cases/${id.parse(scope.caseId)}/documents?${query}`));
  const items = await Promise.all(page.items.map(item => metadata(item, scope)));
  if (items.some((item, index) => !item.document.request_id || after && item.document.document_id <= after || index > 0 && items[index - 1]!.document.document_id >= item.document.document_id) || page.next_cursor !== null && page.next_cursor !== items.at(-1)?.document.document_id) throw new Error("DOCUMENT_SCOPE_MISMATCH");
  active(current); return { ...page, items };
}
export async function readRetentionMetadata(token: string, scope: RetentionScope, documentId: string, current: DocumentCurrent) {
  active(current);
  const value = await metadata(await privateCaseRequest(token, `/v1/lifecycle/documents/${id.parse(documentId)}`), scope, documentId);
  active(current); return value;
}
export async function previewDocumentRetention(token: string, scope: RetentionScope, documentId: string, current: DocumentCurrent) {
  active(current);
  const value = retentionPlanSchema.parse(await privateCaseRequest(token, `/v1/lifecycle/documents/${id.parse(documentId)}/retention-plan`));
  const { sha256, ...body } = value;
  if (value.tenant_id !== scope.tenant || value.case_id !== scope.caseId || value.document_id !== documentId || value.eligible !== (value.blockers.length === 0) || await canonicalHash(body) !== sha256) throw new Error("DOCUMENT_RETENTION_INTEGRITY");
  active(current); return value;
}
export async function retireSubmittedDocument(token: string, scope: RetentionScope, preview: DocumentRetentionPlan, confirmation: string, reason: string, current: DocumentCurrent) {
  active(current);
  if (!preview.eligible || preview.tenant_id !== scope.tenant || preview.case_id !== scope.caseId || confirmation !== preview.document_id || reason.trim().length < 10) throw new Error("DOCUMENT_RETENTION_CONFIRMATION");
  return await mutateDocument(token, scope.tenant, scope.actor, { action: `document.retention:${preview.document_id}`, body: { expected_revision: preview.document_revision, plan_sha256: preview.sha256, confirm_document_id: confirmation, reason } }, raw => metadata(raw, scope, preview.document_id), current) as DocumentView;
}
export async function recoverDocumentRetention(token: string, scope: RetentionScope, current: DocumentCurrent) {
  active(current);
  const marker = pendingDocumentOperation(scope.tenant, scope.actor);
  if (!marker?.action.startsWith("document.retention:")) throw new Error("DOCUMENT_RECONCILE_REQUIRED");
  const documentId = id.parse(marker.action.slice("document.retention:".length));
  // Resolve current case authority before the shared helper can clear the exact marker.
  await readRetentionMetadata(token, scope, documentId, current);
  const value = await reconcileDocument(token, scope.tenant, scope.actor, current);
  active(current); return metadata(value.result, scope, documentId);
}
export const retentionBlockers: Record<string, string> = { CASE_ACCESS_NOT_RESTRICTED: "Restringe primero el acceso al caso.", RETENTION_DEADLINE_NOT_SET: "Define una fecha de fin de retención.", RETENTION_NOT_DUE: "La fecha de retención todavía no se ha cumplido.", ACTIVE_HOLD: "Existe una conservación activa.", DOCUMENT_ALREADY_REMOVED: "Este documento ya tiene una eliminación admitida.", DOCUMENT_RETENTION_INVENTORY_LIMIT: "El inventario supera el límite de revisión; requiere revisión operativa.", SUBMITTED_DOCUMENT_REQUIRED: "El archivo no está vinculado a una entrega confirmada de la contraparte." };
