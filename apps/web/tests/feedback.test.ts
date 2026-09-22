import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { canonicalHash } from "../src/opportunities";
import { listFeedback, mutateFeedback, pendingFeedback, reconcileFeedback, validateFeedback } from "../src/feedback";
class Storage { values = new Map<string, string>(); getItem(key: string) { return this.values.get(key) ?? null; } setItem(key: string, value: string) { this.values.set(key, value); } removeItem(key: string) { this.values.delete(key); } }
const body = { case_id: "case-test", case_revision: 1, case_sha256: "a".repeat(64), evidence_id: "evidence-test", evidence_sha256: "b".repeat(64), category: "wrong_meaning" as const, explanation: "Private test feedback text", expected_behavior: "Keep the source unchanged" };
async function fixture(changes = {}) { const raw = { schema_version: "product-feedback/1", feedback_id: "feedback-test", tenant_id: "tenant-test", revision: 1, submission: body, status: "open", rationale: "Received for separate review", submitted_by: "actor-test", updated_by: "actor-test", updated_at: "2026-09-22T00:00:00Z", previous_sha256: null, ...changes }; return { ...raw, sha256: await canonicalHash(raw) }; }
const json = (body: unknown) => new Response(JSON.stringify(body), { headers: { "content-type": "application/json" } });
beforeEach(() => { vi.stubGlobal("window", { location: { origin: "https://app.example.test" } }); vi.stubGlobal("sessionStorage", new Storage()); });
afterEach(() => { vi.restoreAllMocks(); vi.unstubAllGlobals(); });
it("rejects a changed digest, wrong tenant and other case list", async () => {
  const value = await fixture();
  await expect(validateFeedback({ ...value, status: "resolved" }, "tenant-test")).rejects.toThrow("INTEGRITY");
  await expect(validateFeedback(value, "tenant-other")).rejects.toThrow("INTEGRITY");
  vi.stubGlobal("fetch", vi.fn(async () => json({ items: [value], next_cursor: null })));
  await expect(listFeedback("test-token", "tenant-test", "other-case")).rejects.toThrow("SCOPE");
});
it("retains only operation metadata after unknown transport and reuses the same key", async () => {
  const value = await fixture(), keys: string[] = []; let failed = false;
  vi.stubGlobal("fetch", vi.fn(async (_url: string, options: RequestInit) => { if (options.method === "POST") { keys.push((options.headers as Record<string, string>)["Idempotency-Key"]!); if (!failed) { failed = true; throw new Error("Transport failure"); } } return json(value); }));
  await expect(mutateFeedback("test-token", "tenant-test", "actor-test", { action: "submit", body })).rejects.toThrow("Transport");
  expect(JSON.stringify([...(sessionStorage as unknown as Storage).values.values()])).not.toContain(body.explanation);
  await expect(mutateFeedback("test-token", "tenant-test", "actor-test", { action: "submit", body: { ...body, explanation: "Changed intention" } })).rejects.toThrow("RECONCILE");
  await expect(mutateFeedback("test-token", "tenant-test", "actor-test", { action: "submit", body })).resolves.toEqual(value);
  expect(keys[0]).toBe(keys[1]); expect(pendingFeedback("tenant-test", "actor-test")).toBeNull();
});
it("does not clear uncertainty for a hash-valid but unrelated save or failed readback", async () => {
  const unrelated = await fixture({ submission: { ...body, case_id: "other-case" } });
  vi.stubGlobal("fetch", vi.fn(async () => json(unrelated)));
  await expect(mutateFeedback("test-token", "tenant-test", "actor-test", { action: "submit", body })).rejects.toThrow("SCOPE");
  expect(pendingFeedback("tenant-test", "actor-test")).not.toBeNull();
  const value = await fixture(); let calls = 0;
  vi.stubGlobal("fetch", vi.fn(async () => { if (++calls === 2) throw new Error("Readback unavailable"); return json(value); }));
  await expect(reconcileFeedback("test-token", "tenant-test", "actor-test")).rejects.toThrow("Readback");
  expect(pendingFeedback("tenant-test", "actor-test")).not.toBeNull();
  vi.stubGlobal("fetch", vi.fn(async () => json(value)));
  await expect(reconcileFeedback("test-token", "tenant-test", "actor-test")).resolves.toEqual(value);
  expect(pendingFeedback("tenant-test", "actor-test")).toBeNull();
});
