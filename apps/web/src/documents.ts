import { z } from "zod";
import { privateRequestFetch } from "./customer-auth";
import { canonicalHash } from "./opportunities";
import { PrivateRequestError, privateCaseRequest, safePrivateOrigin } from "./private-cases";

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
const retentionBindingSchema = z.strictObject({ plan_sha256: hash, document_revision: z.number().int().positive(), document_sha256: hash, lifecycle_version: z.number().int().positive(), retain_until: stamp, submission_id: id, submission_sha256: hash, content_inventory_sha256: hash, linkage_sha256: hash, content_bytes_removed: z.number().int().nonnegative(), extraction_revisions_retained: z.number().int().nonnegative() });
const deletionSchema = z.strictObject({ requested_by: actor, requested_at: stamp, reason: z.string().min(10).max(2000), object_sha256: hash, object_size_bytes: z.number().int().positive(), content_rows_removed: z.number().int().nonnegative(), object_deleted: z.boolean(), object_deleted_at: stamp.nullable(), retention: retentionBindingSchema.optional() });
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
  if ((view.quote === null) !== (view.value === null)) throw new Error("DOCUMENT_INTEGRITY_INVALID");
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
export async function readExtraction(token: string, tenant: string, extractionId: string, revision?: number) {
  id.parse(extractionId);
  const item = await validateExtraction(await privateCaseRequest(token, `/v1/extractions/${extractionId}${revision ? `?revision=${revision}` : ""}`), tenant);
  if (item.extraction.extraction_id !== extractionId || revision && item.extraction.revision !== revision) throw new Error("DOCUMENT_SCOPE_MISMATCH");
  return item;
}
export async function extractionHistory(token: string, tenant: string, extraction: ExtractionView["extraction"], before?: string) {
  const query = new URLSearchParams({ limit: "20", ...(before ? { before } : {}) });
  if (before && !/^[1-9][0-9]*$/.test(before)) throw new Error("DOCUMENT_QUERY_INVALID");
  const page = extractionPageSchema.parse(await privateCaseRequest(token, `/v1/extractions/${id.parse(extraction.extraction_id)}/history?${query}`));
  const items = await Promise.all(page.items.map(item => validateExtraction(item, tenant)));
  if (items.some((item, index) => item.extraction.extraction_id !== extraction.extraction_id || item.extraction.case_id !== extraction.case_id || item.extraction.document_id !== extraction.document_id || before && item.extraction.revision >= Number(before) || index > 0 && (items[index - 1]!.extraction.revision !== item.extraction.revision + 1 || items[index - 1]!.extraction.previous_sha256 !== item.extraction.sha256))) throw new Error("DOCUMENT_SCOPE_MISMATCH");
  if (page.next_cursor !== null && page.next_cursor !== String(items.at(-1)?.extraction.revision)) throw new Error("DOCUMENT_INTEGRITY_INVALID");
  return { ...page, items };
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
  return { start: Array.from(text.slice(0, start)).length, end: Array.from(text.slice(0, start + needle.length)).length };
}
export function locateExactQuote(text: string, quote: string, occurrence = 1) {
  if (!quote || !Number.isInteger(occurrence) || occurrence < 1) return null;
  let at = -1;
  for (let found = 0; found < occurrence; found++) { at = text.indexOf(quote, at + 1); if (at < 0) return null; }
  return { start: Array.from(text.slice(0, at)).length, end: Array.from(text.slice(0, at + quote.length)).length };
}
export function occurrences(text: string, quote: string) { const needle = quote.trim(); if (!needle) return 0; let count = 0, at = -1; while ((at = text.indexOf(needle, at + 1)) >= 0) count++; return count; }

export async function sha256Hex(bytes: ArrayBuffer) { return [...new Uint8Array(await crypto.subtle.digest("SHA-256", bytes))].map(value => value.toString(16).padStart(2, "0")).join(""); }

// One uncertain write per actor is remembered by key/digest/action only, never content.
const markerSchema = z.strictObject({ key: z.string().uuid(), digest: hash, action: z.string().min(1).max(200) });
const markerKey = (tenant: string, actor: string) => `cpdi-document-operation:${tenant}:${actor}`;
export type DocumentCommand = { action: string; body: unknown };
export function pendingDocumentOperation(tenant: string, actor: string) { const raw = sessionStorage.getItem(markerKey(tenant, actor)); return raw ? markerSchema.parse(JSON.parse(raw)) : null; }
export function pendingDocumentEvidence(tenant: string, actor: string) {
  try { const marker = pendingDocumentOperation(tenant, actor); return Boolean(marker && /^(?:extraction\.|document\.(?:delete|rescan|retention):)/.test(marker.action)); }
  catch { return true; }
}
type Marker = z.infer<typeof markerSchema>;
export type DocumentCurrent = () => boolean;
function assertCurrent(current: DocumentCurrent) { if (!current()) throw new Error("DOCUMENT_SCOPE_CHANGED"); }
function sameMarker(tenant: string, actor: string, marker: Marker) {
  return sessionStorage.getItem(markerKey(tenant, actor)) === JSON.stringify(marker);
}
function forget(tenant: string, actor: string, marker: Marker, current: DocumentCurrent) {
  assertCurrent(current);
  if (!sameMarker(tenant, actor, marker)) throw new Error("DOCUMENT_PENDING_CHANGED");
  sessionStorage.removeItem(markerKey(tenant, actor));
}
async function begin(tenant: string, actor: string, command: DocumentCommand, current: DocumentCurrent) {
  assertCurrent(current);
  const digest = await canonicalHash(command);
  assertCurrent(current);
  const pending = pendingDocumentOperation(tenant, actor);
  if (pending && (pending.digest !== digest || pending.action !== command.action)) throw new Error("DOCUMENT_RECONCILE_REQUIRED");
  const marker = pending ?? { key: crypto.randomUUID(), digest, action: command.action };
  sessionStorage.setItem(markerKey(tenant, actor), JSON.stringify(marker));
  return marker;
}
function operationPath(marker: Marker) { return `/v1/${marker.action.startsWith("document.retention:") ? "lifecycle/" : ""}document-operations/${marker.key}?request_sha256=${marker.digest}`; }
async function retainedOperation(token: string, tenant: string, marker: Marker, current: DocumentCurrent) {
  assertCurrent(current);
  const operation = operationSchema.parse(await privateCaseRequest(token, operationPath(marker)));
  assertCurrent(current);
  const [action, target] = marker.action.split(":", 2);
  // IDs themselves may contain colons, so preserve the complete suffix.
  const targetId = target === undefined ? undefined : marker.action.slice(action!.length + 1);
  const receiptAction = ({ "ownership.create": "ownership.recorded", "ownership.revise": "ownership.revised", "ownership.review": "ownership.reviewed" } as Record<string, string>)[action!] ?? action;
  if (operation.action !== receiptAction || targetId && operation.resource_id !== targetId) throw new Error("DOCUMENT_SCOPE_MISMATCH");
  const kind = action!.startsWith("document.") ? "document" : action!.startsWith("extraction.") ? "extraction" : action!.startsWith("ownership.") ? "ownership" : action!.startsWith("template.") ? "kyb_template" : action!.startsWith("kyb.request.") ? "kyb_request" : null;
  if (kind !== operation.resource_type) throw new Error("DOCUMENT_SCOPE_MISMATCH");
  const resource = operation.resource_id, revision = operation.revision;
  let result: unknown, record: { sha256: string };
  if (kind === "document") {
    if (action === "document.retention") {
      const value = await validateDocument(await privateCaseRequest(token, `/v1/lifecycle/documents/${id.parse(resource)}?revision=${revision}`), tenant);
      if (value.document.document_id !== resource || value.document.revision !== revision || !value.document.deletion?.retention || value.display_name !== null || value.content_available) throw new Error("DOCUMENT_SCOPE_MISMATCH");
      result = value;
    } else result = await readDocument(token, tenant, resource, revision);
    record = (result as DocumentView).document;
  } else if (kind === "extraction") {
    result = await readExtraction(token, tenant, resource, revision); record = (result as ExtractionView).extraction;
  } else if (kind === "ownership") {
    const value = await validateOwnership(await privateCaseRequest(token, `/v1/ownership/${resource}?revision=${revision}`), tenant);
    if (value.declaration_id !== resource || value.revision !== revision) throw new Error("DOCUMENT_SCOPE_MISMATCH");
    result = record = value;
  } else {
    const { validateTemplate, validateRequest } = await import("./kyb");
    assertCurrent(current);
    if (kind === "kyb_template") {
      const value = await validateTemplate(await privateCaseRequest(token, `/v1/kyb/templates/${resource}?revision=${revision}&published_only=false`), tenant);
      if (value.template_id !== resource || value.revision !== revision) throw new Error("DOCUMENT_SCOPE_MISMATCH");
      result = record = value;
    } else {
      const value = await validateRequest(await privateCaseRequest(token, `/v1/kyb/requests/${resource}?revision=${revision}`), tenant);
      if (value.request.request_id !== resource || value.request.revision !== revision) throw new Error("DOCUMENT_SCOPE_MISMATCH");
      result = value; record = value.request;
    }
  }
  assertCurrent(current);
  return { operation, result, record };
}
// These pre-admission errors alone prove nothing about an earlier uncertain attempt.
// Clear only after the original actor can query the exact key and get an actual 404.
const preAdmission = new Set(["DOCUMENT_RETENTION_CONFIRMATION", "DOCUMENT_RETENTION_PLAN_CHANGED", "DOCUMENT_RETENTION_BLOCKED", "REQUEST_VALIDATION_FAILED", "DOCUMENT_VERSION_CONFLICT", "EXTRACTION_VERSION_CONFLICT", "EXTRACTION_SOURCE_INVALID", "EXTRACTION_UNCHANGED", "EXTRACTION_FIELD_INVALID", "LOCATOR_TEXT_MISMATCH", "PAGE_NOT_FOUND", "PAGE_TEXT_UNAVAILABLE", "DOCUMENT_NOT_RELEASED", "REVIEW_STATE_UNCHANGED", "INDEPENDENT_REVIEW_REQUIRED", "CORROBORATION_LINK_INVALID", "OWNERSHIP_UNCHANGED", "VERSION_CONFLICT", "CASE_DOCUMENT_LIMIT", "UPLOAD_TYPE_NOT_ALLOWED", "UPLOAD_TOO_LARGE", "UPLOAD_EMPTY", "DOCUMENT_HOLD_ACTIVE", "DOCUMENT_SUBMITTED", "SCANNER_NOT_CONFIGURED", "COUNTERPARTY_PORTAL_DISABLED", "KYB_REQUEST_EMPTY", "KYB_TEMPLATE_EXPIRED", "KYB_REQUEST_CLOSED", "KYB_TEMPLATE_VERSION_CONFLICT", "KYB_TEMPLATE_PREVIEW_MISMATCH", "KYB_TEMPLATE_DRAFT_REQUIRED", "KYB_TEMPLATE_SELECTION_MISMATCH", "OWNERSHIP_TOTAL_EXCEEDS_100", "OWNERSHIP_CYCLE", "OWNERSHIP_TARGET_NOT_ENTITY", "OWNERSHIP_HOLDING_DUPLICATE", "OWNERSHIP_PARTY_UNKNOWN", "OWNERSHIP_CITATION_REQUIRED", "OWNERSHIP_VERSION_CONFLICT"]);
async function refused(token: string, tenant: string, actor: string, marker: Marker, current: DocumentCurrent, failure: unknown) {
  if (!(failure instanceof PrivateRequestError) || !preAdmission.has(failure.message)) return;
  assertCurrent(current);
  try { await privateCaseRequest(token, operationPath(marker)); }
  catch (lookup) {
    assertCurrent(current);
    if (lookup instanceof PrivateRequestError && lookup.status === 404 && lookup.message === "DOCUMENT_OPERATION_NOT_FOUND") forget(tenant, actor, marker, current);
  }
}
async function settle<T>(token: string, tenant: string, actor: string, marker: Marker, current: DocumentCurrent, attempt: () => Promise<T>) {
  try {
    assertCurrent(current);
    if (!sameMarker(tenant, actor, marker)) throw new Error("DOCUMENT_PENDING_CHANGED");
    const posted = await attempt();
    assertCurrent(current);
    const retained = await retainedOperation(token, tenant, marker, current);
    const raw = posted as Record<string, unknown>;
    const record = raw[retained.operation.resource_type === "kyb_request" ? "request" : retained.operation.resource_type] ?? raw;
    if (await canonicalHash(record) !== await canonicalHash(retained.record)) {
      // The operation receipt pins the withdrawal. A synchronous purge can
      // already have committed the next revision when the POST returns.
      if (!marker.action.startsWith("document.delete:")) throw new Error("DOCUMENT_INTEGRITY_INVALID");
      const pending = (retained.result as DocumentView).document;
      const final = (await validateDocument(posted, tenant)).document;
      if (pending.quarantine !== "deletion_pending" || final.quarantine !== "deleted" ||
          final.document_id !== pending.document_id || final.case_id !== pending.case_id ||
          final.revision !== pending.revision + 1 || final.previous_sha256 !== pending.sha256 ||
          !final.deletion?.object_deleted || final.object.sha256 !== pending.object.sha256) {
        throw new Error("DOCUMENT_INTEGRITY_INVALID");
      }
      assertCurrent(current);
      const confirmed = await readDocument(token, tenant, final.document_id, final.revision);
      if (confirmed.document.sha256 !== final.sha256 || confirmed.content_available || confirmed.display_name !== null) {
        throw new Error("DOCUMENT_INTEGRITY_INVALID");
      }
      assertCurrent(current);
      forget(tenant, actor, marker, current);
      return confirmed as T;
    }
    assertCurrent(current);
    forget(tenant, actor, marker, current);
    // The issuer's one-time link is intentionally never retained/reconstructed.
    return marker.action === "kyb.request.create" ? posted : retained.result as T;
  } catch (failure) { await refused(token, tenant, actor, marker, current, failure); throw failure; }
}
export function commandPath(action: string) {
  const retention = /^document\.retention:(.+)$/.exec(action); if (retention) return `/v1/lifecycle/documents/${id.parse(retention[1])}/retire`;
  const document = /^document\.(rescan|delete):(.+)$/.exec(action); if (document) return `/v1/documents/${id.parse(document[2])}/${document[1]}`;
  const ownership = /^ownership\.(revise|review):(.+)$/.exec(action); if (ownership) return `/v1/ownership/${id.parse(ownership[2])}/${ownership[1]}`;
  const extraction = /^extraction\.(review|correct):(.+)$/.exec(action); if (extraction) return `/v1/extractions/${id.parse(extraction[2])}/${extraction[1]}`;
  const template = /^template\.(draft|publish):(.+)$/.exec(action); if (template) return `/v1/kyb/templates/${id.parse(template[2])}/${template[1]}`;
  const revoke = /^kyb\.request\.revoke:(.+)$/.exec(action); if (revoke) return `/v1/kyb/requests/${id.parse(revoke[1])}/revoke`;
  const fixed: Record<string, string> = { "extraction.record": "/v1/extractions", "ownership.create": "/v1/ownership", "template.create": "/v1/kyb/templates", "kyb.request.create": "/v1/kyb/requests" };
  if (fixed[action]) return fixed[action];
  throw new Error("DOCUMENT_COMMAND_INVALID");
}
export async function mutateDocument(token: string, tenant: string, actor: string, command: DocumentCommand, validate: (raw: unknown) => Promise<unknown>, current: DocumentCurrent = () => true) {
  const path = commandPath(command.action);
  const marker = await begin(tenant, actor, command, current);
  return settle(token, tenant, actor, marker, current, async () => validate(await privateCaseRequest(token, path, command.body, marker.key)));
}
export async function uploadDocument(token: string, tenant: string, actor: string, caseId: string, origin: z.infer<typeof provenance>, file: File, current: DocumentCurrent = () => true) {
  assertCurrent(current);
  id.parse(caseId);
  if (!safePrivateOrigin(window.location.origin)) throw new Error("PRIVATE_TRANSPORT_REQUIRES_HTTPS_OR_LOOPBACK");
  const media = mediaType.safeParse(file.type);
  if (!media.success) throw new Error("UPLOAD_TYPE_NOT_ALLOWED");
  const body = { case_id: caseId, provenance: origin, sha256: await sha256Hex(await file.arrayBuffer()), size_bytes: file.size, media_type: media.data };
  const marker = await begin(tenant, actor, { action: "document.upload", body }, current);
  return settle(token, tenant, actor, marker, current, async () => {
    const form = new FormData(); form.append("case_id", caseId); form.append("provenance", origin); form.append("file", file, file.name);
    const response = await privateRequestFetch(token, `/api/cpdi-private?${new URLSearchParams({ path: "/v1/documents" })}`, { method: "POST", cache: "no-store", redirect: "error", headers: { "Idempotency-Key": marker.key }, body: form, signal: AbortSignal.timeout(120_000) });
    const payload = await response.json();
    if (!response.ok) { const found = payload?.error?.code; throw new PrivateRequestError(typeof found === "string" && /^[A-Z][A-Z_0-9]{1,80}$/.test(found) ? found : `PRIVATE_HTTP_${response.status}`, response.status); }
    const view = await validateDocument(payload, tenant);
    if (view.document.case_id !== caseId || view.document.object.sha256 !== body.sha256) throw new Error("DOCUMENT_SCOPE_MISMATCH");
    return view;
  });
}
export async function downloadDocument(token: string, document: DocumentRevision) {
  if (document.quarantine !== "clean") throw new Error("DOCUMENT_NOT_RELEASED");
  const response = await privateRequestFetch(token, `/api/cpdi-private?${new URLSearchParams({ path: `/v1/documents/${document.document_id}/content` })}`, { cache: "no-store", redirect: "error", signal: AbortSignal.timeout(60_000) });
  if (!response.ok) throw new Error("DOCUMENT_DOWNLOAD_UNAVAILABLE");
  const bytes = await response.arrayBuffer();
  if (bytes.byteLength !== document.object.size_bytes || await sha256Hex(bytes) !== document.object.sha256) throw new Error("DOCUMENT_INTEGRITY_INVALID");
  const url = URL.createObjectURL(new Blob([bytes], { type: document.media_type }));
  const anchor = window.document.createElement("a"); anchor.href = url; anchor.download = `documento-${document.document_id}.${{ "application/pdf": "pdf", "image/png": "png", "image/jpeg": "jpg" }[document.media_type]}`; anchor.click();
  setTimeout(() => URL.revokeObjectURL(url), 10_000);
}
export async function reconcileDocument(token: string, tenant: string, actor: string, current: DocumentCurrent = () => true) {
  assertCurrent(current);
  const marker = pendingDocumentOperation(tenant, actor); if (!marker) throw new Error("DOCUMENT_PENDING_REQUIRED");
  const retained = await retainedOperation(token, tenant, marker, current);
  forget(tenant, actor, marker, current);
  return { operation: retained.operation, action: marker.action, result: retained.result };
}
