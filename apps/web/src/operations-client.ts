import { privateRequestFetch } from "./customer-auth";
import { safePrivateOrigin } from "./private-cases";
import { capabilityIds } from "./source-capabilities";

// Closed allowlist for usage, support and source-operations routes; the private
// gateway re-checks the same paths and query keys before reaching the API.
const CAPABILITY = capabilityIds.join("|");
const ID = "[A-Za-z0-9][A-Za-z0-9._:-]{0,159}";
const routes: [RegExp, string[]][] = [
  [new RegExp(`^/v1/source-operations/company-directory/schema-probes(?:/${ID}(?:/reconcile)?)?$`), []],
  [/^\/v1\/source-generations$/, ["before", "limit"]],
  [/^\/v1\/source-generations\/(?:stage-retained|promotions)$/, []],
  [/^\/v1\/source-generations\/generation-[a-f0-9]{64}\/preview$/, ["action"]],
  [new RegExp(`^/v1/source-generation-operations/${ID}$`), ["request_sha256"]],
  [new RegExp(`^/v1/source-generation-operations/${ID}/reconcile$`), []],
  [/^\/v1\/usage\/summary$/, ["period"]],
  [/^\/v1\/usage\/attempts$/, ["period", "outcome", "cursor", "limit"]],
  [/^\/v1\/usage\/admission$/, ["units"]],
  [/^\/v1\/usage\/budgets$/, ["cursor", "limit"]],
  [new RegExp(`^/v1/usage/budgets/${ID}/history$`), ["before", "limit"]],
  [new RegExp(`^/v1/(?:usage|support)-operations/${ID}$`), ["request_sha256"]],
  [/^\/v1\/support\/(?:status|failures)$/, ["cursor", "limit"]],
  [/^\/v1\/support\/affected-work$/, ["capability_id", "kind", "cursor", "limit"]],
  [/^\/v1\/support\/requests$/, ["cursor", "limit"]],
  [new RegExp(`^/v1/support/requests/${ID}$`), ["revision"]],
  [new RegExp(`^/v1/support/requests/${ID}/history$`), ["before", "limit"]],
  [new RegExp(`^/v1/support/requests/${ID}/(?:respond|inform)$`), []],
  [new RegExp(`^/v1/source-operations/capabilities(?:/(?:${CAPABILITY})(?:/decisions)?)?$`), ["before", "limit"]],
  [/^\/v1\/source-operations\/meaning(?:\/(?:contract|decisions))?$/, ["mapping_id"]],
  [new RegExp(`^/v1/source-operation-receipts/${ID}$`), ["request_sha256"]],
];
const safeTrace = /^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$/;

/** A refused or failed request keeps its trace ID so support can locate the receipt. */
export class OperationsRequestError extends Error {
  constructor(readonly code: string, readonly traceId: string | null, readonly status: number, readonly details: Record<string, unknown>) { super(code); this.name = "OperationsRequestError"; }
}

export async function operationsRequest(token: string, path: string, body?: unknown, idempotency?: string): Promise<unknown> {
  if (!safePrivateOrigin(window.location.origin)) throw new Error("PRIVATE_TRANSPORT_REQUIRES_HTTPS_OR_LOOPBACK");
  const target = new URL(path, window.location.origin);
  const route = routes.find(([pattern]) => pattern.test(target.pathname));
  if (!path.startsWith("/v1/") || !route || target.origin !== window.location.origin || target.hash) throw new Error("PRIVATE_PATH_INVALID");
  const parameters = new URLSearchParams({ path: target.pathname });
  for (const [key, value] of target.searchParams) {
    if (!route[1].includes(key) || parameters.has(key) || value.length > 600) throw new Error("PRIVATE_QUERY_INVALID");
    parameters.set(key, value);
  }
  if (/[\r\n]/.test(token)) throw new Error("PRIVATE_CREDENTIAL_REQUIRED");
  if (body !== undefined && !idempotency) throw new Error("PRIVATE_IDEMPOTENCY_REQUIRED");
  const response = await privateRequestFetch(token, `/api/cpdi-private?${parameters}`, {
    method: body === undefined ? "GET" : "POST", cache: "no-store", redirect: "error",
    headers: { ...(body === undefined ? {} : { "Content-Type": "application/json", "Idempotency-Key": idempotency! }) },
    ...(body === undefined ? {} : { body: JSON.stringify(body) }), signal: AbortSignal.timeout(25_000),
  });
  const payload = await response.json();
  if (!response.ok) {
    const code = payload?.error?.code, trace = payload?.trace_id, details = payload?.error?.details;
    throw new OperationsRequestError(typeof code === "string" && /^[A-Z][A-Z_0-9]{1,80}$/.test(code) ? code : `PRIVATE_HTTP_${response.status}`, typeof trace === "string" && safeTrace.test(trace) ? trace : null, response.status, details && typeof details === "object" && !Array.isArray(details) ? details : {});
  }
  return payload;
}

const messages: Record<string, string> = {
  SOURCE_PROBE_ACTIVE: "Ya hay una verificación de metadatos en curso; no se admitió otra.",
  SOURCE_PROBE_COOLDOWN: "Espera al menos 60 segundos desde la última admisión de la plataforma.",
  SOURCE_PROBE_BUDGET: "La plataforma alcanzó el límite de 20 verificaciones de metadatos por hora.",
  SOURCE_PROBE_BOUND: "Se alcanzó el límite de recibos retenidos. Un custodio debe revisar su conservación.",
  SOURCE_MONITOR_UNAVAILABLE: "El monitor del directorio no está configurado o no está disponible.",
  SOURCE_PROBE_RECONCILE_REQUIRED: "Recupera el recibo pendiente antes de iniciar otra verificación.",
  SOURCE_PROBE_NOT_FOUND: "Todavía no hay un recibo confirmado para esta operación; conserva el marcador.",
  SOURCE_GENERATION_MEANING_REQUIRED: "Revisa y aprueba el contrato exacto del directorio en Significado antes de publicar.",
  SOURCE_GENERATION_BLOCKED: "El directorio está bloqueado o en cuarentena; resuelve su estado antes de publicar.",
  SOURCE_GENERATION_CONTRACT_CHANGED: "El código o el contrato cambió; prepara y revisa otra copia candidata.",
  SOURCE_GENERATION_PREVIEW_CHANGED: "La revisión cambió. Vuelve a revisar la generación antes de decidir.",
  SOURCE_GENERATION_VERSION_CONFLICT: "Otro operador cambió la publicación. Actualiza y revisa de nuevo.",
  SOURCE_PROMOTION_NOT_FOUND: "Aún no hay un recibo de publicación para esta operación.",
  USAGE_BUDGET_EXHAUSTED: "El presupuesto de uso no admite otra ejecución en este periodo.",
  USAGE_BUDGET_VERSION_CONFLICT: "Otro administrador cambió este presupuesto; recarga antes de guardar.",
  USAGE_BUDGET_UNCHANGED: "El límite indicado ya es el vigente.",
  USAGE_CREDENTIAL_UNKNOWN: "La cuenta de servicio no pertenece a esta organización.",
  SUPPORT_VERSION_CONFLICT: "La solicitud cambió; ábrela de nuevo antes de responder.",
  SUPPORT_REQUEST_CLOSED: "La solicitud está cerrada; crea una nueva si el problema persiste.",
  SUPPORT_FEEDBACK_MISMATCH: "La retroalimentación indicada pertenece a otro caso.",
  CAPABILITY_VERSION_CONFLICT: "El estado de la capacidad cambió; recarga antes de decidir.",
  CAPABILITY_TRANSITION_INVALID: "Esa transición no es posible desde el estado actual.",
  CAPABILITY_MEANING_REJECTED: "Un contrato de significado rechazado sigue bloqueando la capacidad.",
  CAPABILITY_GATE_FAILED: "Un control de esquema o significado está fallando; no se puede restablecer.",
  CAPABILITY_RESTORE_EVIDENCE_REQUIRED: "Restablecer requiere evidencia operativa actual del índice.",
  MEANING_CONTRACT_CHANGED: "El contrato cambió desde que lo revisaste; vuelve a revisarlo.",
  MEANING_VERSION_CONFLICT: "Otra revisión se guardó antes; recarga el contrato.",
  MEANING_DECISION_UNCHANGED: "Esa decisión ya está vigente para este contenido.",
  SOURCE_INDEX_UNAVAILABLE: "El índice operativo de fuentes no está configurado en este despliegue.",
  SOURCE_INDEX_INVALID: "El índice operativo de fuentes no superó su verificación.",
  PERMISSION_DENIED: "Tu rol no permite esta acción.",
  PRIVATE_WRITE_OUTCOME_UNKNOWN: "No se confirmó el resultado. Recupera el recibo antes de repetir la acción.",
};

/** Spanish explanation first; the technical code and trace remain available to support. */
export function describeOperationsError(error: unknown): { message: string; code: string; traceId: string | null } {
  if (error instanceof OperationsRequestError) return { message: messages[error.code] ?? (error.status >= 500 ? "El servicio no pudo completar la solicitud." : "No se pudo completar la solicitud."), code: error.code, traceId: error.traceId };
  const code = error instanceof Error && /^[A-Z][A-Z_0-9]{1,80}$/.test(error.message) ? error.message : "UNKNOWN";
  return { message: messages[code] ?? "No se pudo completar la operación.", code, traceId: null };
}
