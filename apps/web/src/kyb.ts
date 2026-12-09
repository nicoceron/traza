import { z } from "zod";
import { hash, id, key, mediaType, stamp, tableSchema } from "./documents";
import { canonicalHash } from "./opportunities";
import { privateCaseRequest } from "./private-cases";

// Versioned KYB templates, frozen requests and attested submissions. A request link is
// shown once to the issuer; Traza does not send e-mail and never reports a delivery.
const label = z.string().trim().min(1).max(200);
export const conditionSchema = z.strictObject({ field: z.enum(["relationship", "jurisdiction", "activity"]), operator: z.enum(["equals", "in"]), values: z.array(z.string().trim().min(1).max(300)).min(1).max(20) });
export const fieldKind = z.enum(["text", "long_text", "date", "number", "choice", "identifier"]);
export const templateFieldSchema = z.strictObject({ field_id: key, label, help: z.string().trim().max(500), kind: fieldKind, required: z.boolean(), choices: z.array(label).max(30), max_length: z.number().int().min(1).max(4000), when: z.array(conditionSchema).max(5) });
export const templateDocumentSchema = z.strictObject({ document_key: key, label, description: z.string().trim().max(500), required: z.boolean(), accepted_media_types: z.array(mediaType).min(1).max(3), max_files: z.number().int().min(1).max(5), when: z.array(conditionSchema).max(5) });
export const templateContentSchema = z.strictObject({ name: z.string().trim().min(3).max(200), purpose_notice: z.string().trim().min(20).max(4000), retention_notice: z.string().trim().min(20).max(2000), attestation_text: z.string().trim().min(20).max(2000), fields: z.array(templateFieldSchema).max(40), documents: z.array(templateDocumentSchema).max(20), request_ownership: z.boolean(), request_validity_days: z.number().int().min(1).max(30), valid_until: z.string().regex(/^\d{4}-\d{2}-\d{2}$/).nullable(), change_reason: z.string().trim().min(10).max(2000) });
export const templateRevisionSchema = z.strictObject({ schema_version: z.literal("kyb-template/1"), tenant_id: id, template_id: id, revision: z.number().int().positive(), status: z.enum(["draft", "published"]), content: templateContentSchema, updated_by: id, updated_at: stamp, previous_sha256: hash.nullable(), sha256: hash });
const templatePageSchema = z.strictObject({ items: z.array(templateRevisionSchema).max(50), next_cursor: z.string().nullable() });
const resolvedFieldSchema = templateFieldSchema.omit({ when: true });
const resolvedDocumentSchema = templateDocumentSchema.omit({ when: true });
export const requirementsSchema = z.strictObject({ fields: z.array(resolvedFieldSchema).max(40), documents: z.array(resolvedDocumentSchema).max(20), request_ownership: z.boolean(), excluded_field_ids: z.array(key), excluded_document_keys: z.array(key) });
export const contextSchema = z.strictObject({ relationship: z.string().max(300), jurisdiction: z.string().min(2).max(100), activity: z.string().max(300) });
export const recipientSchema = z.strictObject({ name: z.string().trim().min(2).max(200), organization: z.string().trim().min(2).max(200), email: z.string().trim().max(254).regex(/^[^@\s<>]{1,64}@[^@\s<>]{1,189}\.[^@\s<>]{2,63}$/).nullable() });
export const requestRevisionSchema = z.strictObject({ schema_version: z.literal("kyb-request/1"), tenant_id: id, request_id: id, revision: z.number().int().positive(), case_id: id, case_revision: z.number().int().positive(), task_id: id, template_id: id, template_revision: z.number().int().positive(), template_sha256: hash, template_name: z.string().min(3).max(200), purpose_notice: z.string(), retention_notice: z.string(), attestation_text: z.string(), context: contextSchema, requirements: requirementsSchema, recipient: recipientSchema, purpose: z.string().min(10).max(1000), delivery: z.literal("manual_capability_link"), email_delivery: z.literal("not_configured"), status: z.enum(["issued", "opened", "submitted", "revoked"]), expires_at: stamp, issued_by: id, issued_at: stamp, first_opened_at: stamp.nullable(), last_opened_at: stamp.nullable(), open_count: z.number().int().nonnegative(), submitted_at: stamp.nullable(), receipt_id: id.nullable(), submission_sha256: hash.nullable(), revoked_by: id.nullable(), revoked_at: stamp.nullable(), revocation_reason: z.string().max(2000), updated_by: z.string().min(1).max(200), updated_at: stamp, previous_sha256: hash.nullable(), sha256: hash });
export const requestViewSchema = z.strictObject({ request: requestRevisionSchema, effective_status: z.enum(["issued", "opened", "submitted", "revoked", "expired"]) });
const requestPageSchema = z.strictObject({ items: z.array(requestViewSchema).max(50), next_cursor: z.string().nullable() });
export const receiptSchema = z.strictObject({ schema_version: z.literal("kyb-submission/1"), receipt_id: id, tenant_id: id, request_id: id, case_id: id, request_sha256: hash, template_sha256: hash, provenance: z.literal("counterparty_declaration"), values: z.record(key, z.string().max(4000)), documents: z.array(z.strictObject({ requirement_key: key, document_id: id, object_sha256: hash, media_type: mediaType, size_bytes: z.number().int().positive() })).max(100), ownership: tableSchema.nullable(), ownership_as_of: z.string().nullable(), signer_name: z.string().min(3).max(200), signer_role: z.string().min(2).max(200), attestation_sha256: hash, draft_sha256: hash, submitted_at: stamp, sha256: hash });
export type TemplateContent = z.infer<typeof templateContentSchema>;
export type TemplateRevision = z.infer<typeof templateRevisionSchema>;
export type TemplateField = z.infer<typeof templateFieldSchema>;
export type TemplateDocument = z.infer<typeof templateDocumentSchema>;
export type Condition = z.infer<typeof conditionSchema>;
export type Requirements = z.infer<typeof requirementsSchema>;
export type RequestView = z.infer<typeof requestViewSchema>;
export type Receipt = z.infer<typeof receiptSchema>;

export const statusLabels = { issued: "Enlace emitido; aún no abierto", opened: "Abierto por el destinatario", submitted: "Enviado con recibo", revoked: "Revocado", expired: "Vencido sin envío" } as const;
export const fieldKindLabels = { text: "Texto corto", long_text: "Texto largo", date: "Fecha", number: "Número", choice: "Opción de lista", identifier: "Identificador" } as const;
export const conditionFieldLabels = { relationship: "Relación declarada", jurisdiction: "Jurisdicción", activity: "Actividad" } as const;

async function hashed<T extends { sha256: string; tenant_id: string }>(value: T, tenant: string) {
  const { sha256, ...payload } = value;
  if (value.tenant_id !== tenant || await canonicalHash(payload) !== sha256) throw new Error("KYB_INTEGRITY_INVALID");
  return value;
}
export const validateTemplate = (raw: unknown, tenant: string) => hashed(templateRevisionSchema.parse(raw), tenant);
export async function validateRequest(raw: unknown, tenant: string) { const view = requestViewSchema.parse(raw); await hashed(view.request, tenant); return view; }
export const validateReceipt = (raw: unknown, tenant: string) => hashed(receiptSchema.parse(raw), tenant);

export function freshTemplate(): TemplateContent {
  return { name: "", purpose_notice: "", retention_notice: "", attestation_text: "Declaro que la información y los documentos entregados son veraces, completos y corresponden a la organización que represento.", fields: [], documents: [], request_ownership: false, request_validity_days: 14, valid_until: null, change_reason: "" };
}
export function freshField(index: number): TemplateField { return { field_id: `campo_${index + 1}`, label: "", help: "", kind: "text", required: true, choices: [], max_length: 500, when: [] }; }
export function freshDocument(index: number): TemplateDocument { return { document_key: `documento_${index + 1}`, label: "", description: "", required: true, accepted_media_types: ["application/pdf"], max_files: 1, when: [] }; }

export async function listTemplates(token: string, tenant: string, manager: boolean) {
  const page = templatePageSchema.parse(await privateCaseRequest(token, `/v1/kyb/templates?${new URLSearchParams({ published_only: String(!manager), limit: "50" })}`));
  return Promise.all(page.items.map(item => validateTemplate(item, tenant)));
}
export async function readTemplate(token: string, tenant: string, templateId: string, revision: number, manager: boolean) {
  id.parse(templateId);
  const value = await validateTemplate(await privateCaseRequest(token, `/v1/kyb/templates/${templateId}?${new URLSearchParams({ revision: String(revision), published_only: String(!manager) })}`), tenant);
  if (value.template_id !== templateId || value.revision !== revision) throw new Error("KYB_SCOPE_MISMATCH");
  return value;
}
export async function templateHistory(token: string, tenant: string, templateId: string) {
  id.parse(templateId);
  const page = templatePageSchema.parse(await privateCaseRequest(token, `/v1/kyb/templates/${templateId}/history?limit=50`));
  const items = await Promise.all(page.items.map(item => validateTemplate(item, tenant)));
  if (items.some(item => item.template_id !== templateId)) throw new Error("KYB_SCOPE_MISMATCH");
  return items;
}
export async function previewTemplate(token: string, content: TemplateContent, context: z.infer<typeof contextSchema>) {
  return requirementsSchema.parse(await privateCaseRequest(token, "/v1/kyb/templates/preview", { content: templateContentSchema.parse(content), context: contextSchema.parse(context) }, crypto.randomUUID()));
}
export async function listRequests(token: string, tenant: string, caseId: string) {
  id.parse(caseId);
  const page = requestPageSchema.parse(await privateCaseRequest(token, `/v1/kyb/requests?${new URLSearchParams({ case_id: caseId, limit: "50" })}`));
  const items = await Promise.all(page.items.map(item => validateRequest(item, tenant)));
  if (items.some(item => item.request.case_id !== caseId)) throw new Error("KYB_SCOPE_MISMATCH");
  return items;
}
export async function readSubmission(token: string, tenant: string, request: RequestView["request"]) {
  const receipt = await validateReceipt(await privateCaseRequest(token, `/v1/kyb/requests/${request.request_id}/submission`), tenant);
  if (receipt.request_id !== request.request_id || receipt.receipt_id !== request.receipt_id || receipt.sha256 !== request.submission_sha256) throw new Error("KYB_SCOPE_MISMATCH");
  return receipt;
}
export const issuedSchema = z.strictObject({ request: requestRevisionSchema, link: z.string().url(), case_revision: z.number().int().positive() });
export function parseConditions(text: string) { return text.split(/[\n,;]/).map(value => value.trim()).filter(Boolean); }
