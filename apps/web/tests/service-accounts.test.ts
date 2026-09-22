import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { mutateServiceAccount, recoverServiceAccount, selectedServiceScopes, serviceAccounts } from "../src/service-accounts";
const account = { api_client_id: "client-test", tenant_id: "tenant-test", display_name: "Case integration", scopes: ["case:read"], created_by: "actor", created_at: "2026-09-01T00:00:00Z", expires_at: "2026-09-02T00:00:00Z", revoked_at: null, active: true, usable: true, blocked_reason: null };
const secret = `client-test.${"s".repeat(43)}`;
const create = { action: "create" as const, body: { display_name: "Case integration", scopes: ["case:read" as const], expires_in_days: 1, reason: "Read approved case status" } };
const json = (value: unknown, status = 200) => new Response(JSON.stringify(value), { status, headers: { "Content-Type": "application/json" } });
beforeEach(() => { const store = new Map<string,string>(); vi.stubGlobal("sessionStorage", { getItem: (key:string) => store.get(key) ?? null, setItem: (key:string,value:string) => store.set(key,value), removeItem: (key:string) => store.delete(key) }); vi.stubGlobal("window", { location: { origin: "https://workspace.test", protocol: "https:" } }); });
afterEach(() => { vi.unstubAllGlobals(); vi.restoreAllMocks(); });
it("requires exact readback before returning once-only credential and never stores it", async () => {
  const request = vi.fn().mockResolvedValueOnce(json({ receipt: { action: "create", account, replayed: false }, bearer_token: secret })).mockResolvedValueOnce(json(account)); vi.stubGlobal("fetch", request);
  const result = await mutateServiceAccount("", "tenant-test", "actor", create);
  expect(result.bearer_token).toBe(secret); expect(sessionStorage.getItem("cpdi-service-account-operation:tenant-test:actor")).toBeNull();
  expect(request.mock.calls[0]![1].headers).not.toHaveProperty("Authorization");
  expect(new URL(request.mock.calls[1]![0], "https://workspace.test").searchParams.get("path")).toBe("/v1/service-accounts/client-test");
});
it("retries lost responses with one key and handles metadata-only replay without a new secret", async () => {
  const request = vi.fn().mockRejectedValueOnce(new Error("network")).mockResolvedValueOnce(json({ receipt: { action: "create", account, replayed: true }, bearer_token: null })).mockResolvedValueOnce(json(account)); vi.stubGlobal("fetch", request);
  await expect(mutateServiceAccount("", "tenant-test", "actor", create)).rejects.toThrow("network");
  await expect(mutateServiceAccount("", "tenant-test", "actor", { ...create, body: { ...create.body, display_name: "Different system" } })).rejects.toThrow("SERVICE_ACCOUNT_RECONCILE_REQUIRED");
  expect((await mutateServiceAccount("", "tenant-test", "actor", create)).bearer_token).toBeNull();
  expect(request.mock.calls[0]![1].headers["Idempotency-Key"]).toBe(request.mock.calls[1]![1].headers["Idempotency-Key"]);
});
it("keeps pending marker on invalid success or absent committed operation", async () => {
  vi.stubGlobal("fetch", vi.fn().mockResolvedValueOnce(json({ unexpected: true })).mockResolvedValueOnce(json({ error: { code: "NOT_FOUND" } }, 404)));
  await expect(mutateServiceAccount("", "tenant-test", "actor", create)).rejects.toThrow();
  await expect(recoverServiceAccount("", "tenant-test", "actor")).rejects.toThrow("NOT_FOUND");
  expect(sessionStorage.getItem("cpdi-service-account-operation:tenant-test:actor")).not.toBeNull();
});
it("recovers committed account metadata and rejects a response belonging to another tenant", async () => {
  const request = vi.fn().mockRejectedValueOnce(new Error("network")).mockResolvedValueOnce(json({ action: "create", account, replayed: true })).mockResolvedValueOnce(json(account)).mockResolvedValueOnce(json([{ ...account, tenant_id: "other" }])); vi.stubGlobal("fetch", request);
  await expect(mutateServiceAccount("", "tenant-test", "actor", create)).rejects.toThrow();
  expect(await recoverServiceAccount("", "tenant-test", "actor")).toEqual(account);
  await expect(serviceAccounts("", "tenant-test")).rejects.toThrow("SERVICE_ACCOUNT_SCOPE_MISMATCH");
});
it("does not issue over HTTP and includes write/read prerequisites explicitly", async () => {
  const request = vi.fn(); vi.stubGlobal("fetch", request); vi.stubGlobal("window", { location: { protocol: "http:" } });
  await expect(mutateServiceAccount("", "tenant-test", "actor", create)).rejects.toThrow("SERVICE_ACCOUNT_HTTPS_REQUIRED"); expect(request).not.toHaveBeenCalled();
  expect(selectedServiceScopes(["report:create"])).toEqual(["case:read", "report:create", "report:read"]);
  expect(selectedServiceScopes(["case:write"])).toEqual(["case:read", "case:write"]);
});
