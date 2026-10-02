import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { clearCustomerSession, customerHeaders, customerRequest, customerSession, signOutCustomer, startCustomerLogin, workspaceMembers } from "../src/customer-auth";

const session = { principal: { principal_id: "test-member", tenant_id: "test-tenant", roles: ["analyst"], permissions: ["case:read"], active: true }, csrf_token: "isolated-csrf-".repeat(4), expires_at: "2099-01-01T00:00:00Z" };
const json = (value: unknown, status = 200) => new Response(JSON.stringify(value), { status, headers: { "Content-Type": "application/json" } });
beforeEach(() => { vi.stubGlobal("window", { location: { protocol: "https:" } }); });
afterEach(() => { clearCustomerSession(); vi.unstubAllGlobals(); vi.restoreAllMocks(); });

it("uses HttpOnly session cookies and an in-memory CSRF token without a bearer", async () => {
  const fetcher = vi.fn(async () => json(session)); vi.stubGlobal("fetch", fetcher);
  expect(await customerSession()).toEqual(session);
  expect(customerHeaders()).toEqual({ "X-CSRF-Token": session.csrf_token });
  await customerRequest("/v1/identity/invites", { body: { email: "isolated@example.test" }, key: "operation" });
  const init = fetcher.mock.calls.at(-1)![1] as RequestInit;
  expect(init.credentials).toBe("same-origin"); expect(init.cache).toBe("no-store");
  expect(init.headers).not.toHaveProperty("Authorization");
  expect(init.headers).toHaveProperty("X-CSRF-Token", session.csrf_token);
  await signOutCustomer(); expect(customerHeaders()).toEqual({});
});

it("clears stale credentials after revocation and handles an unavailable login", async () => {
  vi.stubGlobal("fetch", vi.fn().mockResolvedValueOnce(json(session)).mockResolvedValueOnce(json({ error: { code: "SESSION_INVALID" } }, 401)).mockResolvedValueOnce(json({ error: { code: "CUSTOMER_LOGIN_DISABLED" } }, 401)));
  await customerSession(); expect(await customerSession()).toBeNull();
  expect(customerHeaders()).toEqual({}); expect(await customerSession()).toBeNull();
});

it("never navigates to an insecure login target or transmits an invitation in the URL", async () => {
  const assign = vi.fn(); vi.stubGlobal("window", { location: { protocol: "https:", assign } });
  const fetcher = vi.fn(async () => json({ authorization_url: "http://unsafe.example.test/login" }));
  vi.stubGlobal("fetch", fetcher);
  await expect(startCustomerLogin({ inviteToken: "isolated-invite" })).rejects.toThrow("LOGIN_REDIRECT_INVALID");
  expect(assign).not.toHaveBeenCalled();
  expect(fetcher.mock.calls[0]![0]).not.toContain("isolated-invite");
  await expect(customerRequest("https://evil.example.test")).rejects.toThrow("CUSTOMER_ROUTE_INVALID");
});

it("does not claim logout succeeded when the server could not revoke the session", async () => {
  vi.stubGlobal("fetch", vi.fn().mockResolvedValueOnce(json(session)).mockRejectedValueOnce(new Error("Network unavailable")));
  await customerSession(); await expect(signOutCustomer()).rejects.toThrow("Network unavailable");
  expect(customerHeaders()).toHaveProperty("X-CSRF-Token", session.csrf_token);
});

it("does not transmit invitation secrets over an insecure web origin", async () => {
  const fetcher = vi.fn(); vi.stubGlobal("fetch", fetcher);
  vi.stubGlobal("window", { location: { protocol: "http:" } });
  await expect(startCustomerLogin({ inviteToken: "isolated-invitation" })).rejects.toThrow("CUSTOMER_HTTPS_REQUIRED");
  expect(fetcher).not.toHaveBeenCalled();
});

it("paginates workspace members through a bounded exact query without broadening other routes", async () => {
  const fetcher = vi.fn(async () => json([])); vi.stubGlobal("fetch", fetcher);
  await workspaceMembers(50);
  const url = new URL(fetcher.mock.calls[0]![0] as string, "https://workspace.test");
  expect(url.searchParams.get("path")).toBe("/v1/identity/members");
  expect(url.searchParams.get("limit")).toBe("50"); expect(url.searchParams.get("offset")).toBe("50");
  await expect(customerRequest("/v1/auth/session", { page: { limit: 50, offset: 0 } })).rejects.toThrow("CUSTOMER_PAGE_INVALID");
  await expect(workspaceMembers(-1)).rejects.toThrow("CUSTOMER_PAGE_INVALID");
  expect(fetcher).toHaveBeenCalledTimes(1);
});

it("invalidates all customer views on a rejected private request, including non-JSON failures", async () => {
  const { privateCaseRequest } = await import("../src/private-cases");
  const { subscribeCustomerSessionInvalidation } = await import("../src/customer-auth");
  vi.stubGlobal("window", { location: { protocol: "https:", origin: "https://workspace.test" } });
  vi.stubGlobal("fetch", vi.fn().mockResolvedValueOnce(json(session)).mockResolvedValueOnce(new Response("Unauthorized", { status: 401 })));
  const invalidated = vi.fn(), unsubscribe = subscribeCustomerSessionInvalidation(invalidated);
  try {
    await customerSession();
    await expect(privateCaseRequest("", "/v1/cases")).rejects.toThrow();
    expect(customerHeaders()).toEqual({});
    expect(invalidated).toHaveBeenCalledTimes(1);
  } finally { unsubscribe(); }
});

it("keeps customer authority on operator rejection and transient customer failures", async () => {
  const { privateRequestFetch, subscribeCustomerSessionInvalidation } = await import("../src/customer-auth");
  vi.stubGlobal("fetch", vi.fn().mockResolvedValueOnce(json(session)).mockResolvedValueOnce(json({}, 401)).mockResolvedValueOnce(json({}, 503)));
  const invalidated = vi.fn(), unsubscribe = subscribeCustomerSessionInvalidation(invalidated);
  try {
    await customerSession();
    await privateRequestFetch("operator-token", "/api/cpdi-private?path=%2Fv1%2Fme");
    await privateRequestFetch("", "/api/cpdi-private?path=%2Fv1%2Fme");
    expect(customerHeaders()).toHaveProperty("X-CSRF-Token", session.csrf_token);
    expect(invalidated).not.toHaveBeenCalled();
  } finally { unsubscribe(); }
});

it("does not let a late rejection clear a newer customer session", async () => {
  const { privateRequestFetch, subscribeCustomerSessionInvalidation } = await import("../src/customer-auth");
  let rejectOld!: (response: Response) => void;
  const newer = { ...session, csrf_token: "new-session-token-".repeat(3) };
  vi.stubGlobal("fetch", vi.fn().mockResolvedValueOnce(json(session)).mockImplementationOnce(() => new Promise<Response>(resolve => { rejectOld = resolve; })).mockResolvedValueOnce(json(newer)));
  const invalidated = vi.fn(), unsubscribe = subscribeCustomerSessionInvalidation(invalidated);
  try {
    await customerSession();
    const oldRequest = privateRequestFetch("", "/api/cpdi-private?path=%2Fv1%2Fcases");
    clearCustomerSession();
    await customerSession();
    rejectOld(json({}, 401)); await oldRequest;
    expect(customerHeaders()).toHaveProperty("X-CSRF-Token", newer.csrf_token);
    expect(invalidated).not.toHaveBeenCalled();
  } finally { unsubscribe(); }
});

it("rejects only the matching operator view before parsing a non-JSON401", async () => {
  const { privateCaseRequest } = await import("../src/private-cases");
  const { subscribeOperatorCredentialInvalidation } = await import("../src/customer-auth");
  vi.stubGlobal("window", { location: { protocol: "https:", origin: "https://workspace.test" } });
  vi.stubGlobal("fetch", vi.fn().mockResolvedValueOnce(json(session)).mockResolvedValueOnce(new Response("Unauthorized", { status: 401 })));
  const matching = vi.fn(), other = vi.fn();
  const stopMatching = subscribeOperatorCredentialInvalidation("operator-a", matching);
  const stopOther = subscribeOperatorCredentialInvalidation("operator-b", other);
  const storage = { removeItem: vi.fn(), clear: vi.fn(), setItem: vi.fn() };
  vi.stubGlobal("sessionStorage", storage);
  try {
    await customerSession();
    await expect(privateCaseRequest("operator-a", "/v1/cases")).rejects.toThrow();
    expect(matching).toHaveBeenCalledTimes(1);
    expect(other).not.toHaveBeenCalled();
    expect(customerHeaders()).toHaveProperty("X-CSRF-Token", session.csrf_token);
    expect(storage.removeItem).not.toHaveBeenCalled();
    expect(storage.clear).not.toHaveBeenCalled();
    expect(storage.setItem).not.toHaveBeenCalled();
  } finally { stopMatching(); stopOther(); }
});

it("does not invalidate replacement operator authority when an old request finishes late", async () => {
  const { privateRequestFetch, subscribeOperatorCredentialInvalidation } = await import("../src/customer-auth");
  let finish!: (response: Response) => void;
  vi.stubGlobal("fetch", vi.fn(() => new Promise<Response>(resolve => { finish = resolve; })));
  const old = vi.fn(), current = vi.fn();
  const stopOld = subscribeOperatorCredentialInvalidation("old-operator", old);
  const request = privateRequestFetch("old-operator", "/api/cpdi-private?path=%2Fv1%2Fcases");
  stopOld();
  const stopCurrent = subscribeOperatorCredentialInvalidation("current-operator", current);
  try {
    finish(json({}, 401)); await request;
    expect(old).not.toHaveBeenCalled(); expect(current).not.toHaveBeenCalled();
  } finally { stopCurrent(); }
});

it("does not treat permission, network or service failures as revoked operator credentials", async () => {
  const { privateRequestFetch, subscribeOperatorCredentialInvalidation } = await import("../src/customer-auth");
  vi.stubGlobal("fetch", vi.fn().mockResolvedValueOnce(json({}, 403)).mockResolvedValueOnce(json({}, 503)).mockRejectedValueOnce(new Error("Network failure")));
  const invalidated = vi.fn(), stop = subscribeOperatorCredentialInvalidation("operator-a", invalidated);
  try {
    await privateRequestFetch("operator-a", "/api/cpdi-private?path=%2Fv1%2Fcases");
    await privateRequestFetch("operator-a", "/api/cpdi-private?path=%2Fv1%2Fcases");
    await expect(privateRequestFetch("operator-a", "/api/cpdi-private?path=%2Fv1%2Fcases")).rejects.toThrow("Network failure");
    expect(invalidated).not.toHaveBeenCalled();
    expect(() => subscribeOperatorCredentialInvalidation("", invalidated)).toThrow("OPERATOR_CREDENTIAL_REQUIRED");
  } finally { stop(); }
});

it("does not restore a session from an initial read that finishes after logout", async () => {
  let finish!: (response: Response) => void;
  vi.stubGlobal("fetch", vi.fn(() => new Promise<Response>(resolve => { finish = resolve; })));
  const pending = customerSession();
  clearCustomerSession();
  finish(json(session));
  expect(await pending).toBeNull();
  expect(customerHeaders()).toEqual({});
});

it("allows concurrent reads of the same session during React strict initialization", async () => {
  vi.stubGlobal("fetch", vi.fn().mockImplementation(async () => json(session)));
  expect(await Promise.all([customerSession(), customerSession()])).toEqual([session, session]);
  expect(customerHeaders()).toHaveProperty("X-CSRF-Token", session.csrf_token);
});
