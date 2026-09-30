import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { canonicalHash } from "../src/opportunities";
import { mutateSupport, pendingSupport, reconcileSupport, serviceStatus, verifyRequest } from "../src/support";

class Storage { values = new Map<string, string>(); getItem(key: string) { return this.values.get(key) ?? null; } setItem(key: string, value: string) { this.values.set(key, value); } removeItem(key: string) { this.values.delete(key); } }
const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });
const submission = { category: "service_error" as const, summary: "Fallo aislado", description: "Private isolated support description", trace_id: "trace-test", case_id: null, feedback_id: null };
async function request(changes = {}) { const raw = { schema_version: "support-request/1", request_id: "support-test", tenant_id: "tenant-test", revision: 1, submission, trace_binding: { trace_id: "trace-test", status: "reported_only", record_kinds: [] }, case_binding: null, feedback_binding: null, status: "open", entry: { kind: "submission", author_id: "actor-test", message: submission.description }, submitted_by: "actor-test", updated_by: "actor-test", updated_at: "2026-09-30T12:00:00Z", previous_sha256: null, ...changes }; return { ...raw, sha256: await canonicalHash(raw) }; }
beforeEach(() => { vi.stubGlobal("window", { location: { origin: "https://app.example.test" } }); vi.stubGlobal("sessionStorage", new Storage()); });
afterEach(() => { vi.restoreAllMocks(); vi.unstubAllGlobals(); });

it("never stores private text, reuses the key and reads back the exact revision", async () => {
  const saved = await request(), keys: string[] = []; let failed = false;
  vi.stubGlobal("fetch", vi.fn(async (_url: string, options: RequestInit) => { if (options.method === "POST") { keys.push((options.headers as Record<string, string>)["Idempotency-Key"]!); if (!failed) { failed = true; throw new Error("Transport failure"); } } return json(saved); }));
  await expect(mutateSupport("test-token", "tenant-test", "actor-test", { action: "submit", body: submission })).rejects.toThrow("Transport");
  expect(JSON.stringify([...(sessionStorage as unknown as Storage).values.values()])).not.toContain(submission.description);
  await expect(mutateSupport("test-token", "tenant-test", "actor-test", { action: "submit", body: { ...submission, summary: "Otro" } })).rejects.toThrow("SUPPORT_RECONCILE_REQUIRED");
  await expect(mutateSupport("test-token", "tenant-test", "actor-test", { action: "submit", body: submission })).resolves.toEqual(saved);
  expect(keys[0]).toBe(keys[1]); expect(pendingSupport("tenant-test", "actor-test")).toBeNull();
});

it("rejects a valid-looking save for another request and keeps the marker for recovery", async () => {
  const other = await request({ entry: { kind: "submission", author_id: "actor-test", message: "Different private text" } });
  vi.stubGlobal("fetch", vi.fn(async () => json(other)));
  await expect(mutateSupport("test-token", "tenant-test", "actor-test", { action: "submit", body: submission })).rejects.toThrow("SUPPORT_SCOPE_MISMATCH");
  expect(pendingSupport("tenant-test", "actor-test")).not.toBeNull();
  const saved = await request();
  vi.stubGlobal("fetch", vi.fn(async () => json(saved)));
  await expect(reconcileSupport("test-token", "tenant-test", "actor-test")).resolves.toEqual(saved);
  await expect(verifyRequest({ ...saved, status: "closed" }, "tenant-test")).rejects.toThrow("INTEGRITY");
});

it("accepts only the customer-safe status contract", async () => {
  const status = { schema_version: "service-status/1", ready: true, checked_at: "2026-09-30T12:00:00Z", components: [{ key: "company_directory", label: "Directorio de empresas", status: "operational", checked_at: "2026-09-30T12:00:00Z", explanation: "Disponible." }], unlisted_unavailable: 0 };
  vi.stubGlobal("fetch", vi.fn(async () => json(status)));
  await expect(serviceStatus("test-token")).resolves.toEqual(status);
  vi.stubGlobal("fetch", vi.fn(async () => json({ ...status, host: "internal.example" })));
  await expect(serviceStatus("test-token")).rejects.toThrow();
});
