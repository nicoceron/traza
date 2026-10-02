import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { mutateWebhook, recoverWebhook, webhookDeliveries, webhookSubscriptions } from "../src/webhooks";
const subscription = { subscription_id: "hook-fixture", tenant_id: "tenant-test", case_id: "case-test", endpoint_key: "receiver", title: "Revision integration", created_by: "actor", created_at: "2026-09-01T00:00:00Z", revoked_at: null, event_type: "case.revision.changed" };
const secret = "whsec_" + "a".repeat(43) + "=";
const create = { action: "create" as const, body: { case_id: "case-test", endpoint_key: "receiver", title: "Revision integration", acknowledged: true as const } };
const json = (value: unknown, status = 200) => new Response(JSON.stringify(value), { status, headers: { "Content-Type": "application/json" } });
beforeEach(() => { const store = new Map<string,string>(); vi.stubGlobal("sessionStorage", { getItem: (key:string) => store.get(key) ?? null, setItem: (key:string,value:string) => store.set(key,value), removeItem: (key:string) => store.delete(key) }); vi.stubGlobal("window", { location: { origin: "https://workspace.test", protocol: "https:" } }); });
afterEach(() => { vi.unstubAllGlobals(); vi.restoreAllMocks(); });
it("returns a once-only secret after exact subscription readback without storing it", async () => {
  const request = vi.fn().mockResolvedValueOnce(json({ subscription, signing_secret: secret })).mockResolvedValueOnce(json(subscription)); vi.stubGlobal("fetch", request);
  const result = await mutateWebhook("", "tenant-test", "actor", create);
  expect(result.signing_secret).toBe(secret); expect(sessionStorage.getItem("cpdi-webhook-operation:tenant-test:actor")).toBeNull();
  expect(new URL(request.mock.calls[1]![0], "https://workspace.test").searchParams.get("path")).toBe("/v1/webhooks/subscriptions/hook-fixture");
});
it("holds one key after a lost response and reconciles the committed record without a new secret", async () => {
  const request = vi.fn().mockRejectedValueOnce(new Error("network")).mockResolvedValueOnce(json({ error: { code: "WEBHOOK_SECRET_ALREADY_ISSUED" } }, 409)).mockResolvedValueOnce(json(subscription)).mockResolvedValueOnce(json(subscription)); vi.stubGlobal("fetch", request);
  await expect(mutateWebhook("", "tenant-test", "actor", create)).rejects.toThrow("network");
  const marker = sessionStorage.getItem("cpdi-webhook-operation:tenant-test:actor")!; expect(marker).not.toContain(secret); expect(marker).not.toContain("case-test");
  await expect(mutateWebhook("", "tenant-test", "actor", { ...create, body: { ...create.body, title: "Different title" } })).rejects.toThrow("WEBHOOK_RECONCILE_REQUIRED");
  await expect(mutateWebhook("", "tenant-test", "actor", create)).rejects.toThrow("WEBHOOK_SECRET_ALREADY_ISSUED");
  expect(request.mock.calls[0]![1].headers["Idempotency-Key"]).toBe(request.mock.calls[1]![1].headers["Idempotency-Key"]);
  expect((await recoverWebhook("", "tenant-test", "actor")).value).toEqual(subscription);
});
it("retains an ambiguous marker when operation lookup is absent or readback has the wrong identity", async () => {
  vi.stubGlobal("fetch", vi.fn().mockRejectedValueOnce(new Error("network")).mockResolvedValueOnce(json({ error: { code: "NOT_FOUND" } }, 404)).mockResolvedValueOnce(json(subscription)).mockResolvedValueOnce(json({ ...subscription, subscription_id: "another-hook" })));
  await expect(mutateWebhook("", "tenant-test", "actor", create)).rejects.toThrow();
  await expect(recoverWebhook("", "tenant-test", "actor")).rejects.toThrow("NOT_FOUND");
  await expect(recoverWebhook("", "tenant-test", "actor")).rejects.toThrow("WEBHOOK_SCOPE_MISMATCH");
  expect(sessionStorage.getItem("cpdi-webhook-operation:tenant-test:actor")).not.toBeNull();
});
it("rejects cross-tenant records and bounds pages", async () => {
  vi.stubGlobal("fetch", vi.fn().mockResolvedValueOnce(json([{ ...subscription, tenant_id: "other" }])).mockResolvedValueOnce(json(Array.from({length:51}, () => subscription))));
  await expect(webhookSubscriptions("", "tenant-test")).rejects.toThrow("WEBHOOK_SCOPE_MISMATCH");
  await expect(webhookSubscriptions("", "tenant-test")).rejects.toThrow();
  await expect(webhookDeliveries("", "tenant-test", "bad/path")).rejects.toThrow();
});
it("requires HTTPS before creating a signing secret", async () => {
  const request = vi.fn(); vi.stubGlobal("fetch", request); vi.stubGlobal("window", { location: { protocol: "http:" } });
  await expect(mutateWebhook("", "tenant-test", "actor", create)).rejects.toThrow("WEBHOOK_SECRET_HTTPS_REQUIRED"); expect(request).not.toHaveBeenCalled();
});

it("keeps the original marker after authorization denial or an unconfirmed validation refusal", async () => {
  vi.stubGlobal("fetch", vi.fn().mockRejectedValueOnce(new Error("lost")).mockResolvedValueOnce(json({ error: { code: "PERMISSION_DENIED" } }, 403)).mockResolvedValueOnce(json({ error: { code: "WEBHOOKS_DISABLED" } }, 503)).mockResolvedValueOnce(json({ error: { code: "PERMISSION_DENIED" } }, 403)));
  await expect(mutateWebhook("", "tenant-test", "actor", create)).rejects.toThrow();
  const raw = sessionStorage.getItem("cpdi-webhook-operation:tenant-test:actor");
  await expect(mutateWebhook("", "tenant-test", "actor", create)).rejects.toThrow("PERMISSION_DENIED");
  await expect(mutateWebhook("", "tenant-test", "actor", create)).rejects.toThrow("WEBHOOKS_DISABLED");
  expect(sessionStorage.getItem("cpdi-webhook-operation:tenant-test:actor")).toBe(raw);
});
it("clears only narrow validation followed by authorized absence", async () => {
  vi.stubGlobal("fetch", vi.fn().mockResolvedValueOnce(json({ error: { code: "REQUEST_VALIDATION_FAILED" } }, 422)).mockResolvedValueOnce(json({ error: { code: "WEBHOOK_OPERATION_NOT_FOUND" } }, 404)));
  await expect(mutateWebhook("", "tenant-test", "actor", create)).rejects.toThrow("REQUEST_VALIDATION_FAILED");
  expect(sessionStorage.getItem("cpdi-webhook-operation:tenant-test:actor")).toBeNull();
});
it("never clears a replacement marker after late success or crosses an inactive session", async () => {
  const key = "cpdi-webhook-operation:tenant-test:actor";
  const replacement = JSON.stringify({ key: crypto.randomUUID(), sha256: "b".repeat(64), action: "revoke", resourceId: "hook-other" });
  vi.stubGlobal("fetch", vi.fn().mockResolvedValueOnce(json({ subscription, signing_secret: secret })).mockImplementationOnce(async () => { sessionStorage.setItem(key, replacement); return json(subscription); }));
  await mutateWebhook("", "tenant-test", "actor", create);
  expect(sessionStorage.getItem(key)).toBe(replacement);
  sessionStorage.removeItem(key);
  let active = true;
  vi.stubGlobal("fetch", vi.fn().mockResolvedValueOnce(json({ subscription, signing_secret: secret })).mockImplementationOnce(async () => { active = false; return json(subscription); }));
  await expect(mutateWebhook("", "tenant-test", "actor", create, () => active)).rejects.toThrow("WEBHOOK_SESSION_CHANGED");
  expect(sessionStorage.getItem(key)).not.toBeNull();
});
it("requires explicit requested event type to match the creation receipt", async () => {
  vi.stubGlobal("fetch", vi.fn().mockResolvedValueOnce(json({ subscription, signing_secret: secret })));
  await expect(mutateWebhook("", "tenant-test", "actor", { ...create, body: { ...create.body, event_type: "watch.change.detected" } })).rejects.toThrow("WEBHOOK_RECEIPT_MISMATCH");
});
it("reconciles a contract-valid retained legacy receipt with omitted default event type", async () => {
  const { event_type: _ignored, ...oldReceipt } = subscription;
  vi.stubGlobal("fetch", vi.fn().mockRejectedValueOnce(new Error("lost")).mockResolvedValueOnce(json(oldReceipt)).mockResolvedValueOnce(json(subscription)));
  await expect(mutateWebhook("", "tenant-test", "actor", create)).rejects.toThrow("lost");
  expect((await recoverWebhook("", "tenant-test", "actor")).value).toEqual(subscription);
});
it("retains a prior key when lookup404 could be revoked case access rather than operation absence", async () => {
  vi.stubGlobal("fetch", vi.fn().mockRejectedValueOnce(new Error("lost")).mockResolvedValueOnce(json({ error: { code: "REQUEST_VALIDATION_FAILED" } }, 422)).mockResolvedValueOnce(json({ error: { code: "NOT_FOUND" } }, 404)));
  await expect(mutateWebhook("", "tenant-test", "actor", create)).rejects.toThrow();
  const original = sessionStorage.getItem("cpdi-webhook-operation:tenant-test:actor");
  await expect(mutateWebhook("", "tenant-test", "actor", create)).rejects.toThrow("REQUEST_VALIDATION_FAILED");
  expect(sessionStorage.getItem("cpdi-webhook-operation:tenant-test:actor")).toBe(original);
});
