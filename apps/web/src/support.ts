import { z } from "zod";
import { capabilitySchema } from "./source-capabilities";
import { canonicalHash } from "./opportunities";
import { operationsRequest } from "./operations-client";

const id = z.string().min(1).max(160).regex(/^[A-Za-z0-9][A-Za-z0-9._:-]*$/);
const trace = z.string().regex(/^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$/);
const hash = z.string().regex(/^[a-f0-9]{64}$/);
const datetime = z.string().datetime({ offset: true });
const message = z.string().trim().min(3).max(4000);
const state = z.enum(["open", "in_progress", "waiting_on_customer", "resolved", "closed"]);
export const submissionSchema = z.strictObject({ category: z.enum(["service_error", "data_question", "access", "usage", "other"]), summary: z.string().trim().min(3).max(200), description: z.string().trim().min(10).max(4000), trace_id: trace.nullable(), case_id: id.nullable(), feedback_id: id.nullable() });
export const requestSchema = z.strictObject({ schema_version: z.literal("support-request/1"), request_id: id, tenant_id: id, revision: z.number().int().positive(), submission: submissionSchema, trace_binding: z.strictObject({ trace_id: trace, status: z.enum(["workspace_record", "reported_only"]), record_kinds: z.array(z.enum(["usage_attempt", "request_failure", "audit_event"])).max(3) }).nullable(), case_binding: z.strictObject({ case_id: id, revision: z.number().int().positive().nullable(), sha256: hash.nullable() }).nullable(), feedback_binding: z.strictObject({ feedback_id: id, revision: z.number().int().positive(), sha256: hash }).nullable(), status: state, entry: z.strictObject({ kind: z.enum(["submission", "operator_response", "requester_information"]), author_id: id, message }), submitted_by: id, updated_by: id, updated_at: datetime, previous_sha256: hash.nullable(), sha256: hash });
const requestPageSchema = z.strictObject({ items: z.array(requestSchema).max(50), next_cursor: z.string().nullable() });
export const failureSchema = z.strictObject({ source: z.enum(["request", "run_attempt"]), trace_id: trace, occurred_at: datetime, operation: z.string().min(1).max(200), status_code: z.number().int().min(400).max(599).nullable(), outcome: z.enum(["failed", "partial", "cancelled", "interrupted", "refused"]).nullable(), error_code: z.string().regex(/^[A-Z][A-Z0-9_]{1,119}$/).nullable(), case_id: id.nullable(), principal_id: id });
const failurePageSchema = z.strictObject({ items: z.array(failureSchema).max(50), next_cursor: z.string().nullable() });
export const statusSchema = z.strictObject({ schema_version: z.literal("service-status/1"), ready: z.boolean(), checked_at: datetime, components: z.array(z.strictObject({ key: z.union([z.string().regex(/^[a-z][a-z0-9_]{1,63}$/), capabilitySchema]), label: z.string().min(3).max(120), status: z.enum(["operational", "degraded", "disabled", "unavailable"]), checked_at: datetime, explanation: z.string().min(3).max(300) })).max(40), unlisted_unavailable: z.number().int().min(0).max(100) });
const serving = z.enum(["active", "quarantined", "withdrawn", "blocked_by_meaning_review"]);
export const affectedSchema = z.strictObject({ kind: z.enum(["case", "report", "watch"]), item_id: id, case_id: id, case_revision: z.number().int().positive().nullable(), capability_id: capabilitySchema, serving_state: serving, report_status: z.string().max(40).nullable(), since: datetime.nullable() });
const affectedPageSchema = z.strictObject({ items: z.array(affectedSchema).max(50), next_cursor: z.string().nullable() });
export type SupportRequest = z.infer<typeof requestSchema>;
export type FailedOperation = z.infer<typeof failureSchema>;
export type ServiceStatus = z.infer<typeof statusSchema>;
export type AffectedWork = z.infer<typeof affectedSchema>;
export type SupportCommand = { action: "submit"; body: z.infer<typeof submissionSchema> } | { action: `respond:${string}`; body: { expected_revision: number; status: z.infer<typeof state>; message: string } } | { action: `inform:${string}`; body: { expected_revision: number; message: string } };

export const categoryLabels = { service_error: "Error del servicio", data_question: "Duda sobre datos o evidencia", access: "Acceso o permisos", usage: "Uso y presupuesto", other: "Otro" } as const;
export const stateLabels = { open: "Abierta", in_progress: "En atención", waiting_on_customer: "Esperando tu respuesta", resolved: "Resuelta", closed: "Cerrada" } as const;
export const componentLabels = { operational: "Disponible", degraded: "Con limitaciones", disabled: "No habilitado", unavailable: "No disponible" } as const;
export const traceBindingLabels = { workspace_record: "Coincide con un registro de tu organización", reported_only: "Registrada como la informaste; no hay un registro retenido con ese identificador" } as const;

export async function verifyRequest(raw: unknown, tenant: string) {
  const value = requestSchema.parse(raw); const { sha256, ...payload } = value;
  if (value.tenant_id !== tenant || await canonicalHash(payload) !== sha256) throw new Error("SUPPORT_INTEGRITY_INVALID");
  return value;
}
export async function serviceStatus(token: string) { return statusSchema.parse(await operationsRequest(token, "/v1/support/status")); }
export async function failedOperations(token: string, cursor?: string) {
  return failurePageSchema.parse(await operationsRequest(token, `/v1/support/failures?${new URLSearchParams({ limit: "20", ...(cursor ? { cursor } : {}) })}`));
}
export async function affectedWork(token: string, capabilityId: string, kind: AffectedWork["kind"], cursor?: string) {
  const page = affectedPageSchema.parse(await operationsRequest(token, `/v1/support/affected-work?${new URLSearchParams({ capability_id: capabilitySchema.parse(capabilityId), kind, limit: "20", ...(cursor ? { cursor } : {}) })}`));
  if (page.items.some(item => item.capability_id !== capabilityId || item.kind !== kind)) throw new Error("SUPPORT_SCOPE_MISMATCH");
  return page;
}
export async function supportRequests(token: string, tenant: string, cursor = "") {
  const page = requestPageSchema.parse(await operationsRequest(token, `/v1/support/requests?${new URLSearchParams({ cursor, limit: "20" })}`));
  return { ...page, items: await Promise.all(page.items.map(item => verifyRequest(item, tenant))) };
}
export async function supportRequest(token: string, tenant: string, requestId: string, revision?: number) {
  id.parse(requestId);
  const value = await verifyRequest(await operationsRequest(token, `/v1/support/requests/${requestId}${revision ? `?revision=${revision}` : ""}`), tenant);
  if (value.request_id !== requestId || revision && value.revision !== revision) throw new Error("SUPPORT_SCOPE_MISMATCH");
  return value;
}
export async function supportHistory(token: string, tenant: string, requestId: string, before?: string) {
  id.parse(requestId);
  const page = requestPageSchema.parse(await operationsRequest(token, `/v1/support/requests/${requestId}/history?${new URLSearchParams({ limit: "20", ...(before ? { before } : {}) })}`));
  const items = await Promise.all(page.items.map(item => verifyRequest(item, tenant)));
  if (items.some(item => item.request_id !== requestId)) throw new Error("SUPPORT_SCOPE_MISMATCH");
  return { ...page, items };
}

const storageKey = (tenant: string, actor: string) => `cpdi-support-operation:${tenant}:${actor}`;
const markerSchema = z.strictObject({ key: z.string().uuid(), digest: hash, action: z.string().min(1).max(200) });
export function pendingSupport(tenant: string, actor: string) { const raw = sessionStorage.getItem(storageKey(tenant, actor)); return raw ? markerSchema.parse(JSON.parse(raw)) : null; }
function normalized(input: SupportCommand): SupportCommand {
  if (input.action === "submit") return { action: "submit", body: submissionSchema.parse(input.body) };
  return { ...input, body: { ...input.body, message: input.body.message.trim() } } as SupportCommand;
}
function expected(command: SupportCommand, saved: SupportRequest, actor: string) {
  if (saved.updated_by !== actor) return false;
  if (command.action === "submit") return saved.revision === 1 && saved.entry.kind === "submission" && saved.entry.message === command.body.description;
  const target = command.action.slice(command.action.indexOf(":") + 1), body = command.body;
  return saved.request_id === target && saved.revision === body.expected_revision + 1 && saved.entry.message === body.message && (!command.action.startsWith("respond:") || saved.status === (body as { status: string }).status);
}
/** Private text lives only in memory; session storage keeps the key, digest and action. */
export async function mutateSupport(token: string, tenant: string, actor: string, input: SupportCommand) {
  const command = normalized(input), digest = await canonicalHash(command), key = storageKey(tenant, actor);
  const pending = pendingSupport(tenant, actor);
  if (pending && (pending.digest !== digest || pending.action !== command.action)) throw new Error("SUPPORT_RECONCILE_REQUIRED");
  const marker = pending ?? { key: crypto.randomUUID(), digest, action: command.action };
  const target = command.action === "submit" ? null : id.parse(command.action.slice(command.action.indexOf(":") + 1));
  const path = command.action === "submit" ? "/v1/support/requests" : `/v1/support/requests/${target}/${command.action.startsWith("respond:") ? "respond" : "inform"}`;
  sessionStorage.setItem(key, JSON.stringify(marker));
  let saved: SupportRequest;
  try { saved = await verifyRequest(await operationsRequest(token, path, command.body, marker.key), tenant); }
  catch (error) {
    if (error instanceof Error && /^(?:SUPPORT_VERSION_CONFLICT|SUPPORT_REQUEST_CLOSED|SUPPORT_FEEDBACK_MISMATCH|SUPPORT_REQUESTER_ONLY|REQUEST_VALIDATION_FAILED|PERMISSION_DENIED|NOT_FOUND|SUPPORT_REQUEST_NOT_FOUND)$/.test(error.message)) sessionStorage.removeItem(key);
    throw error;
  }
  if (!expected(command, saved, actor)) throw new Error("SUPPORT_SCOPE_MISMATCH");
  const reopened = await supportRequest(token, tenant, saved.request_id, saved.revision);
  if (reopened.sha256 !== saved.sha256) throw new Error("SUPPORT_READBACK_MISMATCH");
  sessionStorage.removeItem(key); return reopened;
}
export async function reconcileSupport(token: string, tenant: string, actor: string) {
  const pending = pendingSupport(tenant, actor); if (!pending) throw new Error("SUPPORT_PENDING_REQUIRED");
  const saved = await verifyRequest(await operationsRequest(token, `/v1/support-operations/${pending.key}?request_sha256=${pending.digest}`), tenant);
  if (saved.updated_by !== actor || (pending.action === "submit") !== (saved.revision === 1) || pending.action !== "submit" && !pending.action.endsWith(`:${saved.request_id}`)) throw new Error("SUPPORT_SCOPE_MISMATCH");
  const reopened = await supportRequest(token, tenant, saved.request_id, saved.revision);
  if (reopened.sha256 !== saved.sha256) throw new Error("SUPPORT_READBACK_MISMATCH");
  sessionStorage.removeItem(storageKey(tenant, actor)); return reopened;
}
