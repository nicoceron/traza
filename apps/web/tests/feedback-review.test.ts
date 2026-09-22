import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { canonicalHash } from "../src/opportunities";
import { mutateFeedback, pendingFeedback, reconcileFeedback } from "../src/feedback";

class Storage { values = new Map<string, string>(); getItem(key: string) { return this.values.get(key) ?? null; } setItem(key: string, value: string) { this.values.set(key, value); } removeItem(key: string) { this.values.delete(key); } }
const body = { case_id: "case-test", case_revision: 1, case_sha256: "a".repeat(64), evidence_id: "evidence-test", evidence_sha256: "b".repeat(64), category: "wrong_meaning" as const, explanation: "Exact private feedback intent", expected_behavior: "Expected test behavior" };
const json = (body: unknown) => new Response(JSON.stringify(body), { headers: { "content-type": "application/json" } });
beforeEach(() => { vi.stubGlobal("window", { location: { origin: "https://app.example.test" } }); vi.stubGlobal("sessionStorage", new Storage()); });
afterEach(() => { vi.restoreAllMocks(); vi.unstubAllGlobals(); });

it("rejects unrelated same-actor receipts during recovery and preserves the pending intent", async () => {
  vi.stubGlobal("fetch", vi.fn(async () => { throw new Error("Transport lost"); }));
  await expect(mutateFeedback("test-token", "tenant-test", "actor-test", { action: "submit", body })).rejects.toThrow("Transport");
  const raw = { schema_version: "product-feedback/1", feedback_id: "different-feedback", tenant_id: "tenant-test", revision: 1, submission: { ...body, explanation: "Different feedback intent" }, status: "open", rationale: "Received for separate review", submitted_by: "actor-test", updated_by: "actor-test", updated_at: "2026-09-22T00:00:00Z", previous_sha256: null };
  const unrelated = { ...raw, sha256: await canonicalHash(raw) };
  vi.stubGlobal("fetch", vi.fn(async () => json(unrelated)));
  await expect(reconcileFeedback("test-token", "tenant-test", "actor-test")).rejects.toThrow("SCOPE");
  expect(pendingFeedback("tenant-test", "actor-test")).not.toBeNull();
});

it("binds triage recovery to the exact predecessor, state and rationale", async () => {
  const command = { action: "triage:feedback-test" as const, body: { expected_revision: 2, status: "resolved" as const, rationale: "Reviewed the exact retained evidence" } };
  vi.stubGlobal("fetch", vi.fn(async () => { throw new Error("Transport lost"); }));
  await expect(mutateFeedback("test-token", "tenant-test", "actor-test", command)).rejects.toThrow("Transport");
  const raw = { schema_version: "product-feedback/1", feedback_id: "feedback-test", tenant_id: "tenant-test", revision: 3, submission: body, status: "resolved", rationale: command.body.rationale, submitted_by: "original-submitter", updated_by: "actor-test", updated_at: "2026-09-22T00:00:00Z", previous_sha256: "c".repeat(64) };
  for (const changes of [{ revision: 4 }, { status: "declined" }, { rationale: "A different review intention" }]) {
    const changed = { ...raw, ...changes };
    vi.stubGlobal("fetch", vi.fn(async () => json({ ...changed, sha256: await canonicalHash(changed) })));
    await expect(reconcileFeedback("test-token", "tenant-test", "actor-test")).rejects.toThrow("SCOPE");
    expect(pendingFeedback("tenant-test", "actor-test")).not.toBeNull();
  }
  const saved = { ...raw, sha256: await canonicalHash(raw) };
  vi.stubGlobal("fetch", vi.fn(async () => json(saved)));
  await expect(reconcileFeedback("test-token", "tenant-test", "actor-test")).resolves.toEqual(saved);
  expect(pendingFeedback("tenant-test", "actor-test")).toBeNull();
});
