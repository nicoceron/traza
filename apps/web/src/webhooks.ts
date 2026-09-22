import { z } from "zod";
import { canonicalHash } from "./opportunities";
import { privateCaseRequest } from "./private-cases";

const id = z.string().regex(/^[A-Za-z0-9][A-Za-z0-9._:-]{0,159}$/);
const time = z.string().datetime({ offset: true });
const subscriptionSchema = z.strictObject({ subscription_id: id, tenant_id: id, case_id: id, endpoint_key: z.string(), title: z.string(), created_by: id, created_at: time, revoked_at: time.nullable(), event_type: z.literal("case.revision.changed") });
const deliverySchema = z.strictObject({ delivery_id: id, subscription_id: id, tenant_id: id, case_id: id, event_id: id, revision: z.number().int(), payload_sha256: z.string().regex(/^[a-f0-9]{64}$/), state: z.enum(["pending", "sending", "delivered", "dead", "cancelled"]), attempts: z.number().int().min(0).max(15), redrives: z.number().int().min(0).max(2), next_attempt_at: time, last_error: z.string().nullable(), last_http_status: z.number().nullable(), delivered_at: time.nullable() });
const attemptSchema = z.strictObject({ attempt: z.number().int(), started_at: time, completed_at: time.nullable(), outcome: z.enum(["sending", "accepted", "rejected", "unknown", "cancelled"]), http_status: z.number().nullable(), error_code: z.string().nullable(), response_sha256: z.string().nullable() });
const configurationSchema = z.strictObject({ configured: z.boolean(), endpoints: z.array(z.strictObject({ key: z.string(), host: z.string() })).max(100) });
export type WebhookSubscription = z.infer<typeof subscriptionSchema>;
export type WebhookDelivery = z.infer<typeof deliverySchema>;
export type WebhookAttempt = z.infer<typeof attemptSchema>;
export type WebhookConfiguration = z.infer<typeof configurationSchema>;
export type WebhookCommand = { action: "create"; body: { case_id: string; endpoint_key: string; title: string; acknowledged: true } } | { action: "revoke" | "redrive"; resourceId: string; body: { reason: string } };
type RecordValue = WebhookSubscription | WebhookDelivery;
const recordId = (value: RecordValue) => "delivery_id" in value ? value.delivery_id : value.subscription_id;
const scope = <T extends RecordValue>(value: T, tenant: string, identity?: string): T => {
  if (value.tenant_id !== tenant || identity && recordId(value) !== identity) throw new Error("WEBHOOK_SCOPE_MISMATCH");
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
async function reopen(token: string, tenant: string, value: RecordValue) {
  const identity = id.parse(recordId(value));
  return "delivery_id" in value ? scope(deliverySchema.parse(await privateCaseRequest(token, `/v1/webhooks/deliveries/${identity}`)), tenant, identity) : scope(subscriptionSchema.parse(await privateCaseRequest(token, `/v1/webhooks/subscriptions/${identity}`)), tenant, identity);
}
export async function webhookAttempts(token: string, tenant: string, delivery: WebhookDelivery) {
  scope(delivery, tenant); await reopen(token, tenant, delivery);
  return z.array(attemptSchema).max(15).parse(await privateCaseRequest(token, `/v1/webhooks/deliveries/${id.parse(delivery.delivery_id)}/attempts`));
}
const markerSchema = z.strictObject({ key: z.string().uuid(), sha256: z.string().regex(/^[a-f0-9]{64}$/), action: z.enum(["create", "revoke", "redrive"]), resourceId: id.nullable() });
const pendingKey = (tenant: string, actor: string) => `cpdi-webhook-operation:${tenant}:${actor}`;
export async function mutateWebhook(token: string, tenant: string, actor: string, command: WebhookCommand) {
  if (command.action === "create" && window.location.protocol !== "https:") throw new Error("WEBHOOK_SECRET_HTTPS_REQUIRED");
  const sha256 = await canonicalHash(command); const key = pendingKey(tenant, actor); const prior = sessionStorage.getItem(key);
  const marker = prior ? markerSchema.parse(JSON.parse(prior)) : { key: crypto.randomUUID(), sha256, action: command.action, resourceId: command.action === "create" ? null : id.parse(command.resourceId) };
  if (marker.sha256 !== sha256 || marker.action !== command.action) throw new Error("WEBHOOK_RECONCILE_REQUIRED");
  const path = command.action === "create" ? "/v1/webhooks" : command.action === "revoke" ? `/v1/webhooks/subscriptions/${id.parse(command.resourceId)}/revoke` : `/v1/webhooks/deliveries/${id.parse(command.resourceId)}/redrive`;
  sessionStorage.setItem(key, JSON.stringify(marker));
  let payload: unknown;
  try { payload = await privateCaseRequest(token, path, command.body, marker.key); }
  catch (failure) {
    if (failure instanceof Error && ["REQUEST_VALIDATION_FAILED", "WEBHOOK_SUBSCRIPTION_LIMIT", "WEBHOOKS_DISABLED"].includes(failure.message)) sessionStorage.removeItem(key);
    throw failure;
  }
  const issued = command.action === "create" ? z.strictObject({ subscription: subscriptionSchema, signing_secret: z.string().regex(/^whsec_[A-Za-z0-9+/]{43}=$/) }).parse(payload) : null;
  const value = scope(issued?.subscription ?? (command.action === "redrive" ? deliverySchema : subscriptionSchema).parse(payload), tenant, command.action === "create" ? undefined : command.resourceId);
  if (command.action === "create" && (!issued || issued.subscription.case_id !== command.body.case_id || issued.subscription.endpoint_key !== command.body.endpoint_key || issued.subscription.title !== command.body.title.trim() || issued.subscription.created_by !== actor)) throw new Error("WEBHOOK_RECEIPT_MISMATCH");
  const reopened = await reopen(token, tenant, value);
  if (command.action === "revoke" && (!("revoked_at" in reopened) || !reopened.revoked_at)) throw new Error("WEBHOOK_READBACK_MISMATCH");
  sessionStorage.removeItem(key);
  return { value: reopened, signing_secret: issued?.signing_secret ?? null };
}
export async function recoverWebhook(token: string, tenant: string, actor: string) {
  const key = pendingKey(tenant, actor); const raw = sessionStorage.getItem(key);
  if (!raw) throw new Error("WEBHOOK_PENDING_REQUIRED");
  const marker = markerSchema.parse(JSON.parse(raw));
  const value = scope((marker.action === "redrive" ? deliverySchema : subscriptionSchema).parse(await privateCaseRequest(token, `/v1/webhooks/operations/${marker.key}`)), tenant, marker.resourceId ?? undefined);
  const reopened = await reopen(token, tenant, value);
  sessionStorage.removeItem(key); return { value: reopened, action: marker.action };
}
