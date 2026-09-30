import { z } from "zod";
import { customerHeaders } from "./customer-auth";
import { canonicalHash } from "./opportunities";
import { privateCaseRequest, safePrivateOrigin } from "./private-cases";

// Customer documents stay quarantined until a configured scanner reports them clean.
// Every record is hash-verified here; page text and quotes are data, never markup.
export const id = z.string().min(1).max(160).regex(/^[A-Za-z0-9][A-Za-z0-9._:-]*$/);
export const key = z.string().regex(/^[a-z][a-z0-9_]{0,63}$/);
export const hash = z.string().regex(/^[a-f0-9]{64}$/);
export const stamp = z.string().datetime({ offset: true });
const actor = z.string().min(1).max(200);
const code = z.string().max(80);
export const mediaType = z.enum(["application/pdf", "image/png", "image/jpeg"]);
export const provenance = z.enum(["counterparty_declaration", "customer_record"]);
export const review = z.enum(["unreviewed", "accepted", "rejected", "needs_information"]);
export const corroboration = z.enum(["not_corroborated", "corroborated", "contradicted"]);
const storedSchema = z.strictObject({ bucket: z.string().min(1).max(128), key: z.string().regex(/^tenant-documents\//), sha256: hash, size_bytes: z.number().int().positive() });
const scanSchema = z.strictObject({ outcome: z.enum(["clean", "infected", "unavailable"]), engine: z.string().max(200), signature: z.string().max(200), reason_code: code, attempt: z.number().int().nonnegative(), scanned_at: stamp });
const summarySchema = z.strictObject({ status: z.enum(["not_started", "queued", "running", "completed", "no_text_layer", "failed", "not_applicable", "withdrawn"]), page_count: z.number().int().nonnegative().nullable(), pages_with_text: z.number().int().nonnegative(), truncated_pages: z.array(z.number().int().positive()), reason_code: code, pages_sha256: hash.nullable(), completed_at: stamp.nullable() });
const deletionSchema = z.strictObject({ requested_by: actor, requested_at: stamp, reason: z.string().min(10).max(2000), object_sha256: hash, object_size_bytes: z.number().int().positive(), content_rows_removed: z.number().int().nonnegative(), object_deleted: z.boolean(), object_deleted_at: stamp.nullable() });
export const documentRevisionSchema = z.strictObject({ schema_version: z.literal("tenant-document/1"), tenant_id: id, document_id: id, revision: z.number().int().positive(), case_id: id, case_revision: z.number().int().positive(), origin: z.enum(["customer_upload", "counterparty_submission"]), provenance, request_id: id.nullable(), requirement_key: key.nullable(), display_name_sha256: hash, media_type: mediaType, object: storedSchema, uploaded_by: actor, uploaded_at: stamp, quarantine: z.enum(["received", "scanning", "clean", "infected", "scan_unavailable", "deletion_pending", "deleted"]), scan: scanSchema.nullable(), extraction: summarySchema, deletion: deletionSchema.nullable(), updated_by: actor, updated_at: stamp, previous_sha256: hash.nullable(), sha256: hash });
export const documentViewSchema = z.strictObject({ document: documentRevisionSchema, display_name: z.string().min(1).max(200).nullable(), content_available: z.boolean() });
const documentPageSchema = z.strictObject({ items: z.array(documentViewSchema).max(50), next_cursor: z.string().nullable() });
const historySchema = z.strictObject({ items: z.array(documentRevisionSchema).max(50), next_cursor: z.string().nullable() });
export const pageTextSchema = z.strictObject({ document_id: id, object_sha256: hash, page_number: z.number().int().positive(), page_count: z.number().int().positive(), text: z.string().max(20000).nullable(), text_sha256: hash, truncated: z.boolean(), available: z.boolean() });
export const linkSchema = z.strictObject({ kind: z.enum(["case_evidence", "document", "extraction", "submission"]), reference_id: id, reference_sha256: hash });
const locatorSchema = z.strictObject({ document_id: id, object_sha256: hash, page_number: z.number().int().positive(), method: z.enum(["text_layer_span", "manual_transcription"]), start: z.number().int().nonnegative().nullable(), end: z.number().int().positive().nullable(), page_text_sha256: hash.nullable(), quote_sha256: hash });
export const valueKind = z.enum(["text", "date", "number", "identifier", "percentage"]);
export const extractionRevisionSchema = z.strictObject({ schema_version: z.literal("document-extraction/1"), tenant_id: id, extraction_id: id, revision: z.number().int().positive(), case_id: id, document_id: id, provenance, processing: z.enum(["extracted_value", "analyst_transcription"]), locator: locatorSchema, label: z.string().min(1).max(200), value_sha256: hash, value_kind: valueKind, request_field_id: key.nullable(), review, corroboration, links: z.array(linkSchema).max(10), rationale: z.string().max(2000), recorded_by: id, updated_by: id, updated_at: stamp, previous_sha256: hash.nullable(), sha256: hash });
export const extractionViewSchema = z.strictObject({ extraction: extractionRevisionSchema, quote: z.string().max(2000).nullable(), value: z.string().max(1000).nullable() });
const extractionPageSchema = z.strictObject({ items: z.array(extractionViewSchema).max(50), next_cursor: z.string().nullable() });
export const configSchema = z.strictObject({ storage_configured: z.boolean(), scanner_configured: z.boolean(), portal_configured: z.boolean(), email_delivery: z.literal("not_configured"), max_upload_bytes: z.number().int().positive(), accepted_media_types: z.array(mediaType), max_pages: z.number().int().positive() });
const operationSchema = z.strictObject({ action: z.string().min(1).max(200), resource_type: z.enum(["document", "extraction", "kyb_template", "kyb_request", "ownership"]), resource_id: id, revision: z.number().int().positive() });
const percent = z.string().regex(/^\d{1,3}(?:\.\d{1,4})?$/);
export const partySchema = z.strictObject({ party_id: key, kind: z.enum(["entity", "natural_person"]), name: z.string().trim().min(1).max(300), identifier_scheme: z.enum(["nit", "cc", "ce", "passport", "foreign_tax_id", "other"]).nullable(), identifier_value: z.string().trim().min(1).max(64).nullable(), chain_complete: z.boolean().nullable() });
export const holdingSchema = z.strictObject({ holder: key, target: key.nullable(), directness: z.enum(["direct", "indirect"]), measure: z.enum(["economic", "voting"]), percentage: percent, note: z.string().trim().max(500) });
export const tableSchema = z.strictObject({ parties: z.array(partySchema).max(100), holdings: z.array(holdingSchema).max(200) });
export const ownershipSummarySchema = z.strictObject({ totals: z.array(z.strictObject({ target: key.nullable(), directness: z.enum(["direct", "indirect"]), measure: z.enum(["economic", "voting"]), declared: percent, undeclared: percent })), chain_gaps: z.array(z.strictObject({ party_id: key, reason: z.enum(["declared_incomplete", "declared_complete_without_holders"]) })), effective: z.array(z.strictObject({ party_id: key, measure: z.enum(["economic", "voting"]), percentage: percent, basis: z.literal("product_of_declared_direct_chain") })), natural_persons: z.number().int().nonnegative(), disclosure: z.literal("declared_not_registry_verified") });
export const ownershipContentSchema = z.strictObject({ subject_name: z.string().trim().min(1).max(300), as_of: z.string().regex(/^\d{4}-\d{2}-\d{2}$/), provenance: z.enum(["counterparty_declaration", "customer_record", "official_record_reference"]), source: z.strictObject({ kind: z.enum(["submission", "document", "case_evidence", "citation_only"]), reference_id: id.nullable(), reference_sha256: hash.nullable(), citation: z.string().trim().max(500) }), table: tableSchema, notes: z.string().trim().max(2000) });
export const ownershipRevisionSchema = z.strictObject({ schema_version: z.literal("ownership-declaration/1"), tenant_id: id, declaration_id: id, revision: z.number().int().positive(), case_id: id, content: ownershipContentSchema, summary: ownershipSummarySchema, review, corroboration, links: z.array(linkSchema).max(10), rationale: z.string().max(2000), recorded_by: id, updated_by: id, updated_at: stamp, previous_sha256: hash.nullable(), sha256: hash });
const ownershipPageSchema = z.strictObject({ items: z.array(ownershipRevisionSchema).max(50), next_cursor: z.string().nullable() });

export type DocumentView = z.infer<typeof documentViewSchema>;
export type DocumentRevision = z.infer<typeof documentRevisionSchema>;
export type PageText = z.infer<typeof pageTextSchema>;
export type ExtractionView = z.infer<typeof extractionViewSchema>;
export type CorroborationLink = z.infer<typeof linkSchema>;
export type OwnershipTable = z.infer<typeof tableSchema>;
export type OwnershipContent = z.infer<typeof ownershipContentSchema>;
export type OwnershipRevision = z.infer<typeof ownershipRevisionSchema>;
export type OwnershipSummary = z.infer<typeof ownershipSummarySchema>;
export type DocumentConfig = z.infer<typeof configSchema>;

export const quarantineLabels: Record<DocumentRevision["quarantine"], string> = { received: "Recibido; en cola para análisis antivirus", scanning: "En análisis antivirus", clean: "Limpio según el antivirus", infected: "Bloqueado por el antivirus", scan_unavailable: "Análisis no disponible; permanece en cuarentena", deletion_pending: "Eliminación en curso", deleted: "Contenido eliminado" };
export const extractionLabels: Record<DocumentRevision["extraction"]["status"], string> = { not_started: "Sin extracción", queued: "Extracción de texto en cola", running: "Extrayendo capa de texto", completed: "Capa de texto extraída", no_text_layer: "Sin capa de texto; requiere transcripción manual", failed: "No se pudo extraer texto", not_applicable: "Imagen sin capa de texto; transcripción manual", withdrawn: "Texto retirado" };
export const provenanceLabels = { counterparty_declaration: "Declaración de la contraparte", customer_record: "Registro del cliente", official_record_reference: "Referencia citada a un registro oficial" } as const;
export const reviewLabels = { unreviewed: "Sin revisar", accepted: "Aceptado por revisor", rejected: "Rechazado", needs_information: "Requiere información" } as const;
export const corroborationLabels = { not_corroborated: "Sin corroborar", corroborated: "Corroborado con evidencia", contradicted: "Contradicho por evidencia" } as const;
export const reasonLabels: Record<string, string> = { SCANNER_NOT_CONFIGURED: "El antivirus no está configurado en este entorno. El archivo permanece en cuarentena y no puede abrirse ni revisarse.", SCANNER_UNREACHABLE: "El antivirus no respondió. Se reintentará automáticamente.", SCANNER_TIMEOUT: "El antivirus tardó demasiado. Se reintentará automáticamente.", SCANNER_RETRY_EXHAUSTED: "Se agotaron los reintentos del análisis. Solicita un nuevo análisis cuando el servicio esté disponible.", SCAN_LIMIT_EXCEEDED: "El archivo supera el límite configurado del antivirus.", SCANNER_ERROR: "El antivirus devolvió un error.", STORED_OBJECT_UNAVAILABLE: "El archivo almacenado no estuvo disponible para el análisis.", PDF_ENCRYPTED: "El PDF está cifrado; transcribe los valores manualmente.", PDF_PAGE_LIMIT: "El PDF supera el límite de páginas para extracción.", PDF_UNREADABLE: "El PDF no se pudo leer; transcribe los valores manualmente.", EXTRACTION_TIMEOUT: "La extracción superó el tiempo permitido.", IMAGE_NO_TEXT_LAYER: "Las imágenes no tienen capa de texto; no se aplica reconocimiento automático." };

async function verified<T extends { sha256: string }>(value: T, tenant: string & {}, tenantOf: (item: T) => string) {
  const { sha256, ...payload } = value as T & Record<string, unknown>;
  if (tenantOf(value) !== tenant || await canonicalHash(payload) !== sha256) throw new Error("DOCUMENT_INTEGRITY_INVALID");
  return value;
}
export async function validateDocument(raw: unknown, tenant: string) {
  const view = documentViewSchema.parse(raw);
  await verified(view.document, tenant, item => item.tenant_id);
  if (view.display_name !== null && await canonicalHash(view.display_name) !== view.document.display_name_sha256) throw new Error("DOCUMENT_INTEGRITY_INVALID");
  return view;
}
export async function validateExtraction(raw: unknown, tenant: string) {
  const view = extractionViewSchema.parse(raw);
  await verified(view.extraction, tenant, item => item.tenant_id);
  if (view.quote !== null && (await canonicalHash(view.quote) !== view.extraction.locator.quote_sha256 || await canonicalHash(view.value) !== view.extraction.value_sha256)) throw new Error("DOCUMENT_INTEGRITY_INVALID");
  return view;
}
export async function validateOwnership(raw: unknown, tenant: string) { return verified(ownershipRevisionSchema.parse(raw), tenant, item => item.tenant_id); }

export async function readConfig(token: string) { return configSchema.parse(await privateCaseRequest(token, "/v1/documents/config")); }
export async function listDocuments(token: string, tenant: string, caseId: string, cursor = "") {
  id.parse(caseId);
  const page = documentPageSchema.parse(await privateCaseRequest(token, `/v1/documents?${new URLSearchParams({ case_id: caseId, limit: "50", ...(cursor ? { cursor } : {}) })}`));
  const items = await Promise.all(page.items.map(item => validateDocument(item, tenant)));
  if (items.some(item => item.document.case_id !== caseId)) throw new Error("DOCUMENT_SCOPE_MISMATCH");
  return { ...page, items };
}
export async function readDocument(token: string, tenant: string, documentId: string, revision?: number) {
  id.parse(documentId);
  const view = await validateDocument(await privateCaseRequest(token, `/v1/documents/${documentId}${revision ? `?revision=${revision}` : ""}`), tenant);
  if (view.document.document_id !== documentId || (revision && view.document.revision !== revision)) throw new Error("DOCUMENT_SCOPE_MISMATCH");
  return view;
}
export async function documentHistory(token: string, tenant: string, documentId: string) {
  id.parse(documentId);
  const page = historySchema.parse(await privateCaseRequest(token, `/v1/documents/${documentId}/history?limit=50`));
  const items = await Promise.all(page.items.map(item => verified(item, tenant, value => value.tenant_id)));
  if (items.some(item => item.document_id !== documentId)) throw new Error("DOCUMENT_SCOPE_MISMATCH");
  return items;
}
export async function readPage(token: string, document: DocumentRevision, page: number) {
  const value = pageTextSchema.parse(await privateCaseRequest(token, `/v1/documents/${document.document_id}/pages/${page}`));
  if (value.document_id !== document.document_id || value.object_sha256 !== document.object.sha256 || value.page_number !== page) throw new Error("DOCUMENT_SCOPE_MISMATCH");
  if (value.text !== null && await canonicalHash(value.text) !== value.text_sha256) throw new Error("DOCUMENT_INTEGRITY_INVALID");
  return value;
}
export async function listExtractions(token: string, tenant: string, caseId: string) {
  id.parse(caseId);
  const page = extractionPageSchema.parse(await privateCaseRequest(token, `/v1/extractions?${new URLSearchParams({ case_id: caseId, limit: "50" })}`));
  const items = await Promise.all(page.items.map(item => validateExtraction(item, tenant)));
  if (items.some(item => item.extraction.case_id !== caseId)) throw new Error("DOCUMENT_SCOPE_MISMATCH");
  return items;
}
export async function listOwnership(token: string, tenant: string, caseId: string) {
  id.parse(caseId);
  const page = ownershipPageSchema.parse(await privateCaseRequest(token, `/v1/ownership?${new URLSearchParams({ case_id: caseId, limit: "50" })}`));
  const items = await Promise.all(page.items.map(item => validateOwnership(item, tenant)));
  if (items.some(item => item.case_id !== caseId)) throw new Error("DOCUMENT_SCOPE_MISMATCH");
  return items;
}
export async function validateTable(token: string, table: OwnershipTable) {
  return ownershipSummarySchema.parse(await privateCaseRequest(token, "/v1/ownership/validate", { table: tableSchema.parse(table) }, crypto.randomUUID()));
}

/** Find an exact quote inside the page text layer; returns the span the server re-verifies. */
export function locateQuote(text: string, quote: string, occurrence = 1): { start: number; end: number } | null {
  const needle = quote.trim();
  if (!needle) return null;
  let start = -1;
  for (let found = 0; found < occurrence; found++) { start = text.indexOf(needle, start + 1); if (start < 0) return null; }
  return { start, end: start + needle.length };
}
export function occurrences(text: string, quote: string) { const needle = quote.trim(); if (!needle) return 0; let count = 0, at = -1; while ((at = text.indexOf(needle, at + 1)) >= 0) count++; return count; }

export async function sha256Hex(bytes: ArrayBuffer) { return [...new Uint8Array(await crypto.subtle.digest("SHA-256", bytes))].map(value => value.toString(16).padStart(2, "0")).join(""); }

// One uncertain write per actor is remembered by key/digest/action only, never content.
const markerSchema = z.strictObject({ key: z.string().uuid(), digest: hash, action: z.string().min(1).max(200) });
const markerKey = (tenant: string, actor: string) => `cpdi-document-operation:${tenant}:${actor}`;
export type DocumentCommand = { action: string; body: unknown };
export function pendingDocumentOperation(tenant: string, actor: string) { const raw = sessionStorage.getItem(markerKey(tenant, actor)); return raw ? markerSchema.parse(JSON.parse(raw)) : null; }
export function forgetDocumentOperation(tenant: string, actor: string) { sessionStorage.removeItem(markerKey(tenant, actor)); }
// Definite server rejections clear the marker; scope or integrity doubts keep it for reconciliation.
const rejected = /^(?!DOCUMENT_(?:SCOPE_MISMATCH|INTEGRITY_INVALID|RECONCILE_REQUIRED|COMMAND_INVALID|PENDING_REQUIRED)$)(?:[A-Z_]*VERSION_CONFLICT|REQUEST_VALIDATION_FAILED|CASE_DOCUMENT_LIMIT|DOCUMENT_[A-Z_]+|EXTRACTION_[A-Z_]+|LOCATOR_[A-Z_]+|OWNERSHIP_[A-Z_]+|KYB_[A-Z_]+|CORROBORATION_[A-Z_]+|INDEPENDENT_REVIEW_REQUIRED|REVIEW_STATE_UNCHANGED|UPLOAD_[A-Z_]+|PAGE_[A-Z_]+|FORBIDDEN|PERMISSION_DENIED|COUNTERPARTY_PORTAL_DISABLED|SCANNER_NOT_CONFIGURED)$/;
export async function begin(tenant: string, actor: string, command: DocumentCommand) {
  const digest = await canonicalHash(command); const pending = pendingDocumentOperation(tenant, actor);
  if (pending && (pending.digest !== digest || pending.action !== command.action)) throw new Error("DOCUMENT_RECONCILE_REQUIRED");
  const marker = pending ?? { key: crypto.randomUUID(), digest, action: command.action };
  sessionStorage.setItem(markerKey(tenant, actor), JSON.stringify(marker));
  return marker;
}
export async function settle<T>(tenant: string, actor: string, attempt: () => Promise<T>) {
  try { const result = await attempt(); forgetDocumentOperation(tenant, actor); return result; }
  catch (failure) { if (failure instanceof Error && rejected.test(failure.message)) forgetDocumentOperation(tenant, actor); throw failure; }
}
export function commandPath(action: string) {
  const document = /^document\.(rescan|delete):(.+)$/.exec(action); if (document) return `/v1/documents/${id.parse(document[2])}/${document[1]}`;
  const ownership = /^ownership\.(revise|review):(.+)$/.exec(action); if (ownership) return `/v1/ownership/${id.parse(ownership[2])}/${ownership[1]}`;
  const review = /^extraction\.review:(.+)$/.exec(action); if (review) return `/v1/extractions/${id.parse(review[1])}/review`;
  const template = /^template\.(draft|publish):(.+)$/.exec(action); if (template) return `/v1/kyb/templates/${id.parse(template[2])}/${template[1]}`;
  const revoke = /^kyb\.request\.revoke:(.+)$/.exec(action); if (revoke) return `/v1/kyb/requests/${id.parse(revoke[1])}/revoke`;
  const fixed: Record<string, string> = { "extraction.record": "/v1/extractions", "ownership.create": "/v1/ownership", "template.create": "/v1/kyb/templates", "kyb.request.create": "/v1/kyb/requests" };
  if (fixed[action]) return fixed[action];
  throw new Error("DOCUMENT_COMMAND_INVALID");
}
export async function mutateDocument(token: string, tenant: string, actor: string, command: DocumentCommand, validate: (raw: unknown) => Promise<unknown>) {
  const marker = await begin(tenant, actor, command);
  return settle(tenant, actor, async () => validate(await privateCaseRequest(token, commandPath(command.action), command.body, marker.key)));
}
export async function uploadDocument(token: string, tenant: string, actor: string, caseId: string, origin: z.infer<typeof provenance>, file: File) {
  id.parse(caseId);
  if (!safePrivateOrigin(window.location.origin)) throw new Error("PRIVATE_TRANSPORT_REQUIRES_HTTPS_OR_LOOPBACK");
  const media = mediaType.safeParse(file.type);
  if (!media.success) throw new Error("UPLOAD_TYPE_NOT_ALLOWED");
  const body = { case_id: caseId, provenance: origin, sha256: await sha256Hex(await file.arrayBuffer()), size_bytes: file.size, media_type: media.data };
  const marker = await begin(tenant, actor, { action: "document.upload", body });
  return settle(tenant, actor, async () => {
    const form = new FormData(); form.append("case_id", caseId); form.append("provenance", origin); form.append("file", file, file.name);
    const response = await fetch(`/api/cpdi-private?${new URLSearchParams({ path: "/v1/documents" })}`, { method: "POST", credentials: token ? "omit" : "same-origin", cache: "no-store", redirect: "error", headers: { ...(token ? { Authorization: `Bearer ${token}` } : customerHeaders()), "Idempotency-Key": marker.key }, body: form, signal: AbortSignal.timeout(120_000) });
    const payload = await response.json();
    if (!response.ok) { const found = payload?.error?.code; throw new Error(typeof found === "string" && /^[A-Z][A-Z_0-9]{1,80}$/.test(found) ? found : `PRIVATE_HTTP_${response.status}`); }
    const view = await validateDocument(payload, tenant);
    if (view.document.case_id !== caseId || view.document.object.sha256 !== body.sha256) throw new Error("DOCUMENT_SCOPE_MISMATCH");
    return view;
  });
}
export async function downloadDocument(token: string, document: DocumentRevision) {
  if (document.quarantine !== "clean") throw new Error("DOCUMENT_NOT_RELEASED");
  const response = await fetch(`/api/cpdi-private?${new URLSearchParams({ path: `/v1/documents/${document.document_id}/content` })}`, { credentials: token ? "omit" : "same-origin", cache: "no-store", redirect: "error", headers: token ? { Authorization: `Bearer ${token}` } : customerHeaders(), signal: AbortSignal.timeout(60_000) });
  if (!response.ok) throw new Error("DOCUMENT_DOWNLOAD_UNAVAILABLE");
  const bytes = await response.arrayBuffer();
  if (bytes.byteLength !== document.object.size_bytes || await sha256Hex(bytes) !== document.object.sha256) throw new Error("DOCUMENT_INTEGRITY_INVALID");
  const url = URL.createObjectURL(new Blob([bytes], { type: document.media_type }));
  const anchor = window.document.createElement("a"); anchor.href = url; anchor.download = `documento-${document.document_id}.${{ "application/pdf": "pdf", "image/png": "png", "image/jpeg": "jpg" }[document.media_type]}`; anchor.click();
  setTimeout(() => URL.revokeObjectURL(url), 10_000);
}
export async function reconcileDocument(token: string, tenant: string, actor: string) {
  const marker = pendingDocumentOperation(tenant, actor); if (!marker) throw new Error("DOCUMENT_PENDING_REQUIRED");
  const operation = operationSchema.parse(await privateCaseRequest(token, `/v1/document-operations/${marker.key}?request_sha256=${marker.digest}`));
  forgetDocumentOperation(tenant, actor);
  return { operation, action: marker.action };
}
