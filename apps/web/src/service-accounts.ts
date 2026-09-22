import { z } from "zod";
import { canonicalHash } from "./opportunities";
import { privateCaseRequest } from "./private-cases";

const id = z.string().regex(/^[A-Za-z0-9][A-Za-z0-9._:-]{0,159}$/);
export const serviceScopes = ["catalog:read", "entity:read", "geography:read", "search:read", "case:read", "case:create", "case:write", "report:read", "report:create"] as const;
export type ServiceScope = typeof serviceScopes[number];
export const serviceAccountSchema = z.strictObject({ api_client_id: id, tenant_id: id, display_name: z.string(), scopes: z.array(z.enum(serviceScopes)).min(1).max(9), created_by: id, created_at: z.string().datetime({ offset: true }), expires_at: z.string().datetime({ offset: true }), revoked_at: z.string().datetime({ offset: true }).nullable(), active: z.boolean(), usable: z.boolean(), blocked_reason: z.enum(["revoked", "expired", "issuer_authority", "tenant_inactive", "scope_drift"]).nullable() });
const receiptSchema = z.strictObject({ action: z.enum(["create", "revoke"]), account: serviceAccountSchema, replayed: z.boolean() });
export type ServiceAccount = z.infer<typeof serviceAccountSchema>;
export type ServiceCommand = { action: "create"; body: { display_name: string; scopes: ServiceScope[]; expires_in_days: number; reason: string } } | { action: "revoke"; accountId: string; body: { reason: string } };
function checkScope(account: ServiceAccount, tenant: string, accountId?: string) {
  if (account.tenant_id !== tenant || accountId && account.api_client_id !== accountId) throw new Error("SERVICE_ACCOUNT_SCOPE_MISMATCH");
  return account;
}
export async function serviceAccount(token: string, tenant: string, accountId: string) {
  id.parse(accountId);
  return checkScope(serviceAccountSchema.parse(await privateCaseRequest(token, `/v1/service-accounts/${accountId}`)), tenant, accountId);
}
export async function serviceAccounts(token: string, tenant: string, offset = 0) {
  if (!Number.isInteger(offset) || offset < 0 || offset > 100_000) throw new Error("SERVICE_ACCOUNT_PAGE_INVALID");
  return z.array(serviceAccountSchema).max(50).parse(await privateCaseRequest(token, `/v1/service-accounts?limit=50&offset=${offset}`)).map(account => checkScope(account, tenant));
}
const markerSchema = z.strictObject({ key: z.string().uuid(), sha256: z.string().regex(/^[a-f0-9]{64}$/), action: z.enum(["create", "revoke"]) });
const pendingKey = (tenant: string, actor: string) => `cpdi-service-account-operation:${tenant}:${actor}`;
export async function mutateServiceAccount(token: string, tenant: string, actor: string, command: ServiceCommand) {
  if (window.location.protocol !== "https:") throw new Error("SERVICE_ACCOUNT_HTTPS_REQUIRED");
  const sha256 = await canonicalHash(command); const key = pendingKey(tenant, actor); const prior = sessionStorage.getItem(key);
  const marker = prior ? markerSchema.parse(JSON.parse(prior)) : { key: crypto.randomUUID(), sha256, action: command.action };
  if (marker.sha256 !== sha256 || marker.action !== command.action) throw new Error("SERVICE_ACCOUNT_RECONCILE_REQUIRED");
  const path = command.action === "create" ? "/v1/service-accounts" : `/v1/service-accounts/${id.parse(command.accountId)}/revoke`;
  sessionStorage.setItem(key, JSON.stringify(marker));
  let payload: unknown;
  try { payload = await privateCaseRequest(token, path, command.body, marker.key); }
  catch (failure) {
    if (failure instanceof Error && ["REQUEST_VALIDATION_FAILED", "SERVICE_SCOPE_DENIED", "SERVICE_ACCOUNT_LIMIT"].includes(failure.message)) sessionStorage.removeItem(key);
    throw failure;
  }
  const issued = command.action === "create" ? z.strictObject({ receipt: receiptSchema, bearer_token: z.string().min(40).nullable() }).parse(payload) : { receipt: receiptSchema.parse(payload), bearer_token: null };
  if (issued.receipt.action !== command.action) throw new Error("SERVICE_ACCOUNT_RECEIPT_MISMATCH");
  const account = checkScope(issued.receipt.account, tenant, command.action === "revoke" ? command.accountId : undefined);
  if (command.action === "create" && (account.display_name !== command.body.display_name.trim() || [...account.scopes].sort().join() !== [...command.body.scopes].sort().join())) throw new Error("SERVICE_ACCOUNT_RECEIPT_MISMATCH");
  if (issued.bearer_token !== null && (issued.receipt.replayed || !issued.bearer_token.startsWith(`${account.api_client_id}.`))) throw new Error("SERVICE_ACCOUNT_SECRET_INVALID");
  const reopened = await serviceAccount(token, tenant, account.api_client_id);
  if (await canonicalHash(reopened) !== await canonicalHash(account)) throw new Error("SERVICE_ACCOUNT_READBACK_MISMATCH");
  sessionStorage.removeItem(key);
  return { account: reopened, bearer_token: issued.bearer_token, replayed: issued.receipt.replayed };
}
export async function recoverServiceAccount(token: string, tenant: string, actor: string) {
  const key = pendingKey(tenant, actor); const raw = sessionStorage.getItem(key);
  if (!raw) throw new Error("SERVICE_ACCOUNT_PENDING_REQUIRED");
  const marker = markerSchema.parse(JSON.parse(raw));
  const receipt = receiptSchema.parse(await privateCaseRequest(token, `/v1/service-account-operations/${marker.key}`));
  if (receipt.action !== marker.action || !receipt.replayed) throw new Error("SERVICE_ACCOUNT_RECEIPT_MISMATCH");
  const account = checkScope(receipt.account, tenant); const reopened = await serviceAccount(token, tenant, account.api_client_id);
  sessionStorage.removeItem(key); return reopened;
}
export function selectedServiceScopes(scopes: ServiceScope[]): ServiceScope[] {
  const values = new Set(scopes);
  if (["case:create", "case:write", "report:read", "report:create"].some(value => values.has(value as ServiceScope))) values.add("case:read");
  if (values.has("report:create")) values.add("report:read");
  return [...values].sort();
}
