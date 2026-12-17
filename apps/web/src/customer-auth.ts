import { z } from "zod";
import { principalSchema } from "./principal-contract";

const sessionSchema = z.object({
  principal: principalSchema,
  csrf_token: z.string().min(40).max(128),
  expires_at: z.string().datetime({ offset: true }),
}).strict();
export type CustomerSession = z.infer<typeof sessionSchema>;
let csrfToken = "";
let sessionRevision = 0;
const sessionInvalidationListeners = new Set<() => void>();
const operatorInvalidationListeners = new Set<(token: string) => void>();

/** Rejection belongs only to the credential used for that request. */
export function subscribeOperatorCredentialInvalidation(token: string, listener: () => void) {
  if (!token) throw new Error("OPERATOR_CREDENTIAL_REQUIRED");
  const reject = (rejected: string) => { if (rejected === token) listener(); };
  operatorInvalidationListeners.add(reject);
  return () => { operatorInvalidationListeners.delete(reject); };
}

export function clearCustomerSession() { csrfToken = ""; sessionRevision += 1; }
export function subscribeCustomerSessionInvalidation(listener: () => void) {
  sessionInvalidationListeners.add(listener);
  return () => { sessionInvalidationListeners.delete(listener); };
}
export function invalidateCustomerSession() {
  clearCustomerSession();
  for (const listener of sessionInvalidationListeners) listener();
}
export function customerHeaders(): Record<string, string> {
  return csrfToken ? { "X-CSRF-Token": csrfToken } : {};
}

/** One credential boundary for customer JSON, file and operator requests. */
export async function privateRequestFetch(token: string, path: string, options: Omit<RequestInit, "headers" | "credentials"> & { headers?: Record<string, string> } = {}) {
  const revision = sessionRevision;
  const response = await fetch(path, {
    ...options,
    credentials: token ? "omit" : "same-origin",
    headers: { ...options.headers, ...(token ? { Authorization: `Bearer ${token}` } : customerHeaders()) },
  });
  // A late rejection from an old session must not clear a newer login. Operator
  // credential failures likewise cannot revoke the customer's browser session.
  if (!token && response.status === 401 && revision === sessionRevision) invalidateCustomerSession();
  if (token && response.status === 401) {
    for (const listener of operatorInvalidationListeners) listener(token);
  }
  return response;
}

export async function customerRequest(path: string, options: { body?: unknown; key?: string; page?: { limit: number; offset: number } } = {}): Promise<unknown> {
  if (!/^\/v1\/(?:billing\/(?:status|checkout|portal)|auth\/(?:config|plan|login|session|logout)|identity\/(?:invites(?:\/[A-Za-z0-9._:-]+\/revoke)?|members(?:\/[A-Za-z0-9._:-]+)?|organizations))$/.test(path)) throw new Error("CUSTOMER_ROUTE_INVALID");
  if (!["/v1/auth/config","/v1/auth/plan"].includes(path) && window.location.protocol !== "https:") throw new Error("CUSTOMER_HTTPS_REQUIRED");
  const parameters = new URLSearchParams({ path });
  if (options.page) {
    const { limit, offset } = options.page;
    if (!["/v1/identity/members", "/v1/identity/invites"].includes(path) || options.body !== undefined || !Number.isInteger(limit) || limit < 1 || limit > 100 || !Number.isInteger(offset) || offset < 0 || offset > 100_000) throw new Error("CUSTOMER_PAGE_INVALID");
    parameters.set("limit", String(limit)); parameters.set("offset", String(offset));
  }
  const response = await privateRequestFetch("", `/api/cpdi-private?${parameters}`, {
    method: options.body === undefined ? "GET" : "POST",
    cache: "no-store", redirect: "error",
    headers: { Accept: "application/json",
      ...(options.body === undefined ? {} : { "Content-Type": "application/json" }),
      ...(options.key ? { "Idempotency-Key": options.key } : {}),
    },
    ...(options.body === undefined ? {} : { body: JSON.stringify(options.body) }),
  });
  if (!response.ok) {
    const payload: unknown = await response.json().catch(() => null);
    const error = z.object({ error: z.object({ code: z.string().regex(/^[A-Z0-9_]+$/) }) }).safeParse(payload);
    throw new Error(error.success ? error.data.error.code : "CUSTOMER_REQUEST_FAILED");
  }
  return response.json();
}

export async function customerSession(): Promise<CustomerSession | null> {
  const revision = sessionRevision;
  try {
    const session = sessionSchema.parse(await customerRequest("/v1/auth/session"));
    if (revision !== sessionRevision && csrfToken !== session.csrf_token) return null;
    if (!session.principal.active || !session.principal.tenant_id || Date.parse(session.expires_at) <= Date.now()) throw new Error("SESSION_INVALID");
    if (csrfToken !== session.csrf_token) sessionRevision += 1;
    csrfToken = session.csrf_token;
    return session;
  } catch (error) {
    if (revision === sessionRevision) clearCustomerSession();
    if (error instanceof Error && ["SESSION_INVALID", "CUSTOMER_LOGIN_DISABLED", "BEARER_REQUIRED"].includes(error.message)) return null;
    throw error;
  }
}

export async function customerLoginEnabled(): Promise<boolean> {
  return z.object({ enabled: z.boolean() }).strict().parse(await customerRequest("/v1/auth/config")).enabled;
}

export async function startCustomerLogin(options: { inviteToken?: string; tenantId?: string; signup?: boolean } = {}) {
  const payload = z.object({ authorization_url: z.string().url() }).strict().parse(await customerRequest("/v1/auth/login", {
    body: { signup: !!options.signup, invite_token: options.inviteToken || null, tenant_id: options.tenantId || null },
  }));
  const target = new URL(payload.authorization_url);
  if (target.protocol !== "https:" || target.username || target.password) throw new Error("LOGIN_REDIRECT_INVALID");
  window.location.assign(target.href);
}

export async function signOutCustomer() {
  await customerRequest("/v1/auth/logout", { body: {} });
  clearCustomerSession();
}

export const memberSchema = z.object({
  principal_id: z.string(), tenant_id: z.string(), email: z.string(),
  role: z.enum(["workspace_admin", "analyst", "reviewer", "viewer"]),
  active: z.boolean(), version: z.number().int().positive(), joined_at: z.string(),
}).strict();
export type Member = z.infer<typeof memberSchema>;
export const inviteSchema = z.object({
  invite_id: z.string(), tenant_id: z.string(), email: z.string(),
  role: memberSchema.shape.role, created_by: z.string(), created_at: z.string(),
  expires_at: z.string(), accepted_at: z.string().nullable(), revoked_at: z.string().nullable(),
}).strict();

export async function workspaceMembers(offset = 0) {
  return z.array(memberSchema).parse(await customerRequest("/v1/identity/members", { page: { limit: 50, offset } }));
}
export async function workspaceInvites(offset = 0) {
  return z.array(inviteSchema).parse(await customerRequest("/v1/identity/invites", { page: { limit: 50, offset } }));
}
export async function inviteWorkspaceMember(email: string, role: Member["role"]) {
  return z.object({ invite: inviteSchema, token: z.string().min(40).max(128) }).strict().parse(await customerRequest("/v1/identity/invites", {
    body: { email, role, expires_in_hours: 72 }, key: crypto.randomUUID(),
  }));
}
export async function changeWorkspaceMember(member: Member, role: Member["role"], active: boolean) {
  return memberSchema.parse(await customerRequest(`/v1/identity/members/${member.principal_id}`, {
    body: { role, active, expected_version: member.version }, key: crypto.randomUUID(),
  }));
}
export async function revokeWorkspaceInvite(inviteId: string) {
  return inviteSchema.parse(await customerRequest(`/v1/identity/invites/${inviteId}/revoke`, { body: {}, key: crypto.randomUUID() }));
}
