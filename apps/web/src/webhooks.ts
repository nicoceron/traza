import { z } from "zod";
import { readChangeRevision } from "./change-inbox";
import type { RepeatScope } from "./repeated-work";
import { canonicalHash } from "./opportunities";
import { privateCaseRequest, PrivateRequestError } from "./private-cases";

const id = z.string().regex(/^[A-Za-z0-9][A-Za-z0-9._:-]{0,159}$/);
const time = z.string().datetime({ offset: true });
const eventType = z.enum(["case.revision.changed", "watch.change.detected"]);
const hash = z.string().regex(/^[a-f0-9]{64}$/);
const changeBinding = z.strictObject({ case_id: id, watch_id: id, change_id: id, version: z.number().int().positive(), change_sha256: hash, history_sha256: hash, reason: z.enum(["detected", "recurred"]), before_revision: z.number().int().positive(), after_revision: z.number().int().positive() });
const subscriptionSchema = z.strictObject({ subscription_id: id, tenant_id: id, case_id: id, endpoint_key: z.string(), title: z.string(), created_by: id, created_at: time, revoked_at: time.nullable(), event_type: eventType.default("case.revision.changed") });
const deliverySchema = z.strictObject({ delivery_id: id, subscription_id: id, tenant_id: id, case_id: id, event_id: id, revision: z.number().int(), payload_sha256: hash, event_type: eventType.default("case.revision.changed"), change: changeBinding.nullable().default(null), state: z.enum(["pending", "sending", "delivered", "dead", "cancelled"]), attempts: z.number().int().min(0).max(15), redrives: z.number().int().min(0).max(2), next_attempt_at: time, last_error: z.string().nullable(), last_http_status: z.number().nullable(), delivered_at: time.nullable() });
const attemptSchema = z.strictObject({ attempt: z.number().int(), started_at: time, completed_at: time.nullable(), outcome: z.enum(["sending", "accepted", "rejected", "unknown", "cancelled"]), http_status: z.number().nullable(), error_code: z.string().nullable(), response_sha256: z.string().nullable() });
const configurationSchema = z.strictObject({ configured: z.boolean(), endpoints: z.array(z.strictObject({ key: z.string(), host: z.string() })).max(100) });
export type WebhookEventType = z.infer<typeof eventType>;
export type WebhookSubscription = z.infer<typeof subscriptionSchema>;
export type WebhookDelivery = z.infer<typeof deliverySchema>;
export type WebhookAttempt = z.infer<typeof attemptSchema>;
export type WebhookConfiguration = z.infer<typeof configurationSchema>;
export type WebhookCommand = { action: "create"; body: { case_id: string; endpoint_key: string; title: string; acknowledged: true; event_type?: WebhookEventType } } | { action: "revoke" | "redrive"; resourceId: string; body: { reason: string } };
type RecordValue = WebhookSubscription | WebhookDelivery;
const recordId = (value: RecordValue) => "delivery_id" in value ? value.delivery_id : value.subscription_id;
const scope = <T extends RecordValue>(value: T, tenant: string, identity?: string): T => {
  if (value.tenant_id !== tenant || identity && recordId(value) !== identity) throw new Error("WEBHOOK_SCOPE_MISMATCH");
  if ("delivery_id" in value && ((value.event_type === "watch.change.detected") !== Boolean(value.change) || value.change && (value.change.case_id !== value.case_id || value.change.after_revision !== value.revision))) throw new Error("WEBHOOK_SCOPE_MISMATCH");
  return value;
};
export async function webhookConfiguration(token: string) { return configurationSchema.parse(await privateCaseRequest(token, "/v1/webhooks/config")); }
export async function webhookSubscriptions(token: string, tenant: string, after = "") {
  if (after) id.parse(after);
  return z.array(subscriptionSchema).max(50).parse(await privateCaseRequest(token, `/v1/webhooks?limit=50&after=${encodeURIComponent(after)}`)).map(value => scope(value, tenant));
}
export async function webhookDeliveries(token: string, tenant: string, after = "") {
  if (after) id.parse(after);
  return z.array(deliverySchema).max(50).parse(await privateCaseRequest(token, `/v1/webhooks/deliveries?limit=50&after=${encodeURIComponent(after)}`)).map(value => scope(value, tenant));
}
export async function webhookChangeDeliveries(token: string, tenant: string, changeId: string, caseId: string, after = "") {
  id.parse(changeId); id.parse(caseId); if (after) id.parse(after);
  const values = z.array(deliverySchema).max(50).parse(await privateCaseRequest(token, `/v1/webhooks/changes/${changeId}/deliveries?limit=50&after=${encodeURIComponent(after)}`));
  for (const value of values) {
    scope(value, tenant);
    if (!value.change || value.case_id !== caseId || value.change.change_id !== changeId || value.event_id !== `evt_${(await canonicalHash(["watch.change.detected", tenant, changeId, value.change.version, value.change.history_sha256])).slice(0, 40)}`) throw new Error("WEBHOOK_CHANGE_MISMATCH");
  }
  if (new Set(values.map(value => value.delivery_id)).size !== values.length || values.some((value, index) => value.delivery_id <= (index ? values[index - 1]!.delivery_id : after))) throw new Error("WEBHOOK_PAGE_INVALID");
  return values;
}
async function reopen(token: string, tenant: string, value: RecordValue) {
  const identity = id.parse(recordId(value));
  return "delivery_id" in value ? scope(deliverySchema.parse(await privateCaseRequest(token, `/v1/webhooks/deliveries/${identity}`)), tenant, identity) : scope(subscriptionSchema.parse(await privateCaseRequest(token, `/v1/webhooks/subscriptions/${identity}`)), tenant, identity);
}
export async function webhookAttempts(token: string, tenant: string, delivery: WebhookDelivery) {
  scope(delivery, tenant); await reopen(token, tenant, delivery);
  return z.array(attemptSchema).max(15).parse(await privateCaseRequest(token, `/v1/webhooks/deliveries/${id.parse(delivery.delivery_id)}/attempts`));
}
export async function webhookChangeAttempts(token: string, currentScope: RepeatScope, delivery: WebhookDelivery) {
  scope(delivery, currentScope.tenant);
  const change = delivery.change;
  if (!change || delivery.event_type !== "watch.change.detected") throw new Error("WEBHOOK_CHANGE_MISMATCH");
  const retained = await readChangeRevision(token, currentScope, { ...change, sha256: change.history_sha256 });
  if (retained.value.watch_id !== change.watch_id || retained.entry.event !== change.reason || retained.entry.before_revision !== change.before_revision || retained.entry.after_revision !== change.after_revision || !retained.entry.recorded_at || await canonicalHash({ type: delivery.event_type, timestamp: retained.entry.recorded_at, data: change }) !== delivery.payload_sha256) throw new Error("WEBHOOK_CHANGE_MISMATCH");
  return webhookAttempts(token, currentScope.tenant, delivery);
}
const markerSchema = z.strictObject({ key: z.string().uuid(), sha256: z.string().regex(/^[a-f0-9]{64}$/), action: z.enum(["create", "revoke", "redrive"]), resourceId: id.nullable() });
function current(active: () => boolean) { if (!active()) throw new Error("WEBHOOK_SESSION_CHANGED"); }
function clear(key: string, raw: string, active: () => boolean) { current(active); if (sessionStorage.getItem(key) === raw) sessionStorage.removeItem(key); }
const pendingKey = (tenant: string, actor: string) => `cpdi-webhook-operation:${tenant}:${actor}`;
export async function mutateWebhook(token: string, tenant: string, actor: string, command: WebhookCommand, active: () => boolean = () => true) {
  current(active);
  if (command.action === "create" && window.location.protocol !== "https:") throw new Error("WEBHOOK_SECRET_HTTPS_REQUIRED");
  const sha256 = await canonicalHash(command); current(active); const key = pendingKey(tenant, actor); const prior = sessionStorage.getItem(key);
  const marker = prior ? markerSchema.parse(JSON.parse(prior)) : { key: crypto.randomUUID(), sha256, action: command.action, resourceId: command.action === "create" ? null : id.parse(command.resourceId) };
  if (marker.sha256 !== sha256 || marker.action !== command.action) throw new Error("WEBHOOK_RECONCILE_REQUIRED");
  const path = command.action === "create" ? "/v1/webhooks" : command.action === "revoke" ? `/v1/webhooks/subscriptions/${id.parse(command.resourceId)}/revoke` : `/v1/webhooks/deliveries/${id.parse(command.resourceId)}/redrive`;
  const raw = JSON.stringify(marker); sessionStorage.setItem(key, raw);
  let payload: unknown;
  try { payload = await privateCaseRequest(token, path, command.body, marker.key); }
  catch (failure) {
    // A refusal after a lost response cannot prove no commit. Only a fresh,
    // authorized absence read paired with a pre-admission validation may clear.
    if (active() && failure instanceof PrivateRequestError && ["REQUEST_VALIDATION_FAILED", "WEBHOOK_SUBSCRIPTION_LIMIT", "WEBHOOKS_DISABLED"].includes(failure.message)) {
      try { await privateCaseRequest(token, `/v1/webhooks/operations/${marker.key}`); }
      catch (absence) { if (absence instanceof PrivateRequestError && absence.status === 404 && absence.message === "WEBHOOK_OPERATION_NOT_FOUND") clear(key, raw, active); }
    }
    throw failure;
  }
  current(active);
  const issued = command.action === "create" ? z.strictObject({ subscription: subscriptionSchema, signing_secret: z.string().regex(/^whsec_[A-Za-z0-9+/]{43}=$/) }).parse(payload) : null;
  const value = scope(issued?.subscription ?? (command.action === "redrive" ? deliverySchema : subscriptionSchema).parse(payload), tenant, command.action === "create" ? undefined : command.resourceId);
  if (command.action === "create" && (!issued || issued.subscription.case_id !== command.body.case_id || issued.subscription.endpoint_key !== command.body.endpoint_key || issued.subscription.title !== command.body.title.trim() || issued.subscription.created_by !== actor || issued.subscription.event_type !== (command.body.event_type ?? "case.revision.changed"))) throw new Error("WEBHOOK_RECEIPT_MISMATCH");
  const reopened = await reopen(token, tenant, value);
  if (command.action === "revoke" && (!("revoked_at" in reopened) || !reopened.revoked_at)) throw new Error("WEBHOOK_READBACK_MISMATCH");
  clear(key, raw, active);
  return { value: reopened, signing_secret: issued?.signing_secret ?? null };
}
export async function recoverWebhook(token: string, tenant: string, actor: string, active: () => boolean = () => true) {
  current(active); const key = pendingKey(tenant, actor); const raw = sessionStorage.getItem(key);
  if (!raw) throw new Error("WEBHOOK_PENDING_REQUIRED");
  const marker = markerSchema.parse(JSON.parse(raw));
  const value = scope((marker.action === "redrive" ? deliverySchema : subscriptionSchema).parse(await privateCaseRequest(token, `/v1/webhooks/operations/${marker.key}`)), tenant, marker.resourceId ?? undefined);
  const reopened = await reopen(token, tenant, value);
  clear(key, raw, active); return { value: reopened, action: marker.action };
}
