import { z } from "zod";
import { hash, id, key, mediaType, sha256Hex, stamp, tableSchema } from "./documents";
import { receiptSchema, requirementsSchema } from "./kyb";
import { canonicalHash } from "./opportunities";

// The counterparty portal uses only its capability cookie through a dedicated gateway.
// The link secret is read from the URL fragment, cleared at once and never stored.
export const draftSchema = z.strictObject({ values: z.record(key, z.string().max(4000)), ownership: tableSchema, ownership_as_of: z.string().regex(/^\d{4}-\d{2}-\d{2}$/).nullable() });
const portalDocumentSchema = z.strictObject({ document_id: id, requirement_key: key, media_type: mediaType, size_bytes: z.number().int().positive(), object_sha256: hash, display_name: z.string().min(1).max(200).nullable(), state: z.enum(["received", "scanning", "clean", "infected", "scan_unavailable", "removed"]), uploaded_at: stamp });
export const portalViewSchema = z.strictObject({ request_id: id, recipient_name: z.string(), recipient_organization: z.string(), template_name: z.string(), purpose: z.string(), purpose_notice: z.string(), retention_notice: z.string(), attestation_text: z.string(), requirements: requirementsSchema, status: z.enum(["open", "submitted"]), expires_at: stamp, session_expires_at: stamp, draft_version: z.number().int().nonnegative(), draft_sha256: hash, draft: draftSchema, documents: z.array(portalDocumentSchema).max(100), receipt: receiptSchema.nullable(), scanner_configured: z.boolean() });
export type PortalView = z.infer<typeof portalViewSchema>;
export type Draft = z.infer<typeof draftSchema>;
export const portalStateLabels = { received: "Recibido; pendiente de análisis antivirus", scanning: "En análisis antivirus", clean: "Aceptado por el antivirus", infected: "Bloqueado por el antivirus: retíralo y carga otro archivo", scan_unavailable: "Recibido; el análisis antivirus no está disponible todavía", removed: "Retirado" } as const;
export const portalErrors: Record<string, string> = {
  KYB_LINK_UNAVAILABLE: "Este enlace no está disponible: venció, fue revocado o la solicitud ya se envió. Pide un enlace nuevo a quien te lo compartió.",
  PORTAL_SESSION_REQUIRED: "La sesión terminó. Abre de nuevo el enlace que recibiste.",
  KYB_DRAFT_VERSION_CONFLICT: "El borrador cambió en otra ventana. Recarga la solicitud antes de continuar.",
  KYB_SUBMISSION_INCOMPLETE: "Faltan datos o documentos obligatorios. Revisa los campos marcados.",
  KYB_ALREADY_SUBMITTED: "Esta solicitud ya fue enviada; consulta el recibo.",
  KYB_DOCUMENT_SLOT_FULL: "Ya cargaste el número máximo de archivos para este documento. Retira uno antes de cargar otro.",
  KYB_MEDIA_TYPE_NOT_ACCEPTED: "Ese tipo de archivo no se acepta para este documento.",
  KYB_UPLOAD_LIMIT: "Se alcanzó el límite de cargas para esta solicitud.",
  KYB_SESSION_LIMIT: "Hay demasiadas sesiones abiertas para esta solicitud. Intenta de nuevo en unos minutos.",
  UPLOAD_TYPE_NOT_ALLOWED: "Solo se aceptan PDF, PNG o JPEG cuyo nombre y tipo coincidan con el contenido.",
  UPLOAD_TOO_LARGE: "El archivo supera el límite de 10 MB.",
  UPLOAD_EMPTY: "El archivo está vacío.",
  DOCUMENT_STORAGE_FAILED: "No se pudo guardar el archivo y no quedó registrado. Intenta de nuevo.",
  PORTAL_WRITE_OUTCOME_UNKNOWN: "No se confirmó el resultado. Recarga la solicitud para verificar si se guardó antes de repetir.",
  COUNTERPARTY_PORTAL_DISABLED: "El portal de solicitudes no está habilitado en este entorno.",
};

export function consumeRequestFragment(): string {
  const fragment = window.location.hash;
  // Clear the capability before any request so it never reaches logs, history or referrers.
  if (fragment) window.history.replaceState(null, "", window.location.pathname);
  if (!fragment) return "";
  const found = /^#request=([A-Za-z0-9_-]{43})$/.exec(fragment);
  if (!found) throw new Error("KYB_LINK_UNAVAILABLE");
  return found[1]!;
}
async function portalRequest(path: string, init: { method?: "GET" | "POST"; body?: BodyInit; json?: unknown; key?: string } = {}) {
  if (window.location.protocol !== "https:" && !["localhost", "127.0.0.1"].includes(window.location.hostname)) throw new Error("PORTAL_HTTPS_REQUIRED");
  if (!/^\/v1\/submissions\/(?:exchange|current(?:\/(?:draft|submit|close|documents(?:\/document_[A-Za-z0-9-]{1,80}\/remove)?))?)$/.test(path)) throw new Error("PORTAL_ROUTE_INVALID");
  const headers: Record<string, string> = {};
  if (init.json !== undefined) headers["Content-Type"] = "application/json";
  if (init.key) headers["Idempotency-Key"] = init.key;
  const response = await fetch(`/api/cpdi-counterparty?${new URLSearchParams({ path })}`, { method: init.method ?? "GET", credentials: "same-origin", cache: "no-store", redirect: "error", headers, body: init.json !== undefined ? JSON.stringify(init.json) : init.body ?? null, signal: AbortSignal.timeout(init.body ? 120_000 : 25_000) });
  const payload = await response.json();
  if (!response.ok) {
    const code = payload?.error?.code;
    const failure = new Error(typeof code === "string" && /^[A-Z][A-Z_0-9]{1,80}$/.test(code) ? code : `PORTAL_HTTP_${response.status}`) as Error & { details?: unknown };
    failure.details = payload?.error?.details;
    throw failure;
  }
  return payload;
}
export async function exchange(token: string) { return portalViewSchema.parse(await portalRequest("/v1/submissions/exchange", { method: "POST", json: { token } })); }
export async function current() { return portalViewSchema.parse(await portalRequest("/v1/submissions/current")); }
export async function closePortal() { await portalRequest("/v1/submissions/current/close", { method: "POST", json: {} }); }

// Only key/digest/action markers are kept, so an interrupted write can reuse its key.
const markerSchema = z.strictObject({ key: z.string().uuid(), digest: hash, action: z.string().min(1).max(200) });
const markerName = (requestId: string) => `cpdi-portal-operation:${requestId}`;
async function withMarker<T>(requestId: string, action: string, body: unknown, run: (key: string) => Promise<T>) {
  const digest = await canonicalHash({ action, body });
  const raw = sessionStorage.getItem(markerName(requestId));
  const prior = raw ? markerSchema.parse(JSON.parse(raw)) : null;
  const marker = prior && prior.digest === digest && prior.action === action ? prior : { key: crypto.randomUUID(), digest, action };
  sessionStorage.setItem(markerName(requestId), JSON.stringify(marker));
  try { const result = await run(marker.key); sessionStorage.removeItem(markerName(requestId)); return result; }
  catch (failure) { if (!(failure instanceof Error && /OUTCOME_UNKNOWN|PORTAL_HTTP_5/.test(failure.message))) sessionStorage.removeItem(markerName(requestId)); throw failure; }
}
export async function saveDraft(view: PortalView, draft: Draft) {
  const body = { expected_version: view.draft_version, content: draftSchema.parse(draft) };
  return portalViewSchema.parse(await withMarker(view.request_id, "portal.draft", body, key => portalRequest("/v1/submissions/current/draft", { method: "POST", json: body, key })));
}
export async function uploadFile(view: PortalView, requirement: string, file: File) {
  const type = mediaType.safeParse(file.type);
  if (!type.success) throw new Error("UPLOAD_TYPE_NOT_ALLOWED");
  const identity = { request_id: view.request_id, requirement_key: requirement, sha256: await sha256Hex(await file.arrayBuffer()), size_bytes: file.size, media_type: type.data };
  return portalViewSchema.parse(await withMarker(view.request_id, "portal.upload", identity, key => { const form = new FormData(); form.append("requirement_key", requirement); form.append("file", file, file.name); return portalRequest("/v1/submissions/current/documents", { method: "POST", body: form, key }); }));
}
export async function removeFile(view: PortalView, documentId: string) {
  return portalViewSchema.parse(await withMarker(view.request_id, "portal.remove:" + documentId, {}, key => portalRequest(`/v1/submissions/current/documents/${id.parse(documentId)}/remove`, { method: "POST", json: {}, key })));
}
export async function submit(view: PortalView, signer: { signer_name: string; signer_role: string }) {
  const body = { expected_draft_version: view.draft_version, draft_sha256: view.draft_sha256, attestation: { ...signer, accepted: true as const } };
  const receipt = receiptSchema.parse(await withMarker(view.request_id, "portal.submit", body, key => portalRequest("/v1/submissions/current/submit", { method: "POST", json: body, key })));
  const { sha256, ...payload } = receipt;
  if (receipt.request_id !== view.request_id || await canonicalHash(payload) !== sha256) throw new Error("PORTAL_RECEIPT_INVALID");
  return receipt;
}
export function problemLabels(details: unknown, view: PortalView) {
  const problems = z.object({ problems: z.array(z.string()) }).safeParse(details);
  if (!problems.success) return [];
  const names = new Map<string, string>([...view.requirements.fields.map(f => [f.field_id, f.label] as const), ...view.requirements.documents.map(d => [d.document_key, d.label] as const), ["ownership", "Participaciones declaradas"]]);
  const reasons: Record<string, string> = { FIELD_REQUIRED: "es obligatorio", FIELD_TOO_LONG: "es demasiado largo", FIELD_CHOICE_INVALID: "no es una opción válida", FIELD_DATE_INVALID: "no es una fecha AAAA-MM-DD", FIELD_NUMBER_INVALID: "no es un número", FIELD_SINGLE_LINE: "debe ocupar una sola línea", FIELD_NOT_REQUESTED: "no fue solicitado", DOCUMENT_REQUIRED: "requiere un archivo", DOCUMENT_INFECTED: "tiene un archivo bloqueado por el antivirus", DOCUMENT_TOO_MANY: "tiene demasiados archivos", OWNERSHIP_REQUIRED: "requiere al menos una participación", OWNERSHIP_AS_OF_REQUIRED: "requiere la fecha de corte" };
  return problems.data.problems.map(item => { const [name, reason] = item.split(":"); return `${names.get(name!) ?? name}: ${reasons[reason!] ?? reason}`; });
}
