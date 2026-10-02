import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { canonicalHash } from "../src/opportunities";
import { generationPage, generationPreview, pendingGeneration, promoteGeneration, reconcileGeneration, retryGeneration, type GenerationPreview } from "../src/source-generations";

const session = { token: "isolated-token", tenant: "isolated-tenant", actor: "isolated-operator" };
const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
const error = (code: string, status: number) => json({ error: { code }, trace_id: "isolated-trace" }, status);
beforeEach(() => { const values = new Map<string, string>(); vi.stubGlobal("sessionStorage", { getItem: (key: string) => values.get(key) ?? null, setItem: (key: string, value: string) => values.set(key, value), removeItem: (key: string) => values.delete(key) }); vi.stubGlobal("window", { location: { origin: "https://isolated.test" } }); });
afterEach(() => { vi.restoreAllMocks(); vi.unstubAllGlobals(); });
async function review(): Promise<GenerationPreview> {
  const identity = { schema_version: "source-generation/1" as const, contract: { projection: "supersoc-company-directory/1" as const, source_id: "www.datos.gov.co:6cat-2gcs" as const, reader_sha256: "a".repeat(64), adapter_sha256: "b".repeat(64), meaning_contract_sha256: "c".repeat(64), rights_sha256: "d".repeat(64) }, artifact_sha256: "e".repeat(64), artifact_bytes: 1000, manifest_sha256: "f".repeat(64), source_revision: "a".repeat(64), observed_at: "2026-10-02T12:00:00Z", candidate_count: 1, retained_observations: 1 };
  const gen = { ...identity, generation_id: `generation-${await canonicalHash(identity)}`, staged_at: "2026-10-02T12:00:00Z", staged_by: session.actor };
  const raw = { schema_version: "source-promotion-preview/1" as const, generation: { ...gen, sha256: await canonicalHash(gen) }, head: { projection: "supersoc-company-directory/1" as const, version: 0, current_generation_id: null, previous_generation_id: null, receipt_sha256: null }, action: "promote" as const, authority_sha256: "b".repeat(64) };
  return { ...raw, sha256: await canonicalHash(raw) };
}
async function receipt(changes: Record<string, unknown> = {}) {
  const marker = pendingGeneration(session)!;
  const raw = { schema_version: "source-promotion/1", projection: "supersoc-company-directory/1", generation_id: marker.command.generation_id, generation_sha256: marker.command.generation_sha256, action: marker.command.action, version: 1, previous_generation_id: null, prior_previous_generation_id: null, prior_receipt_sha256: null, actor_id: session.actor, tenant_id: session.tenant, operation_key_sha256: await canonicalHash(marker.key), request_sha256: marker.digest, authority_sha256: marker.preview.authority_sha256, promoted_at: "2026-10-02T12:00:00Z", reason: marker.command.reason, ...changes };
  return { ...raw, sha256: await canonicalHash(raw) };
}
it("rejects altered retained content and preview identity despite a valid outer hash", async () => {
  const value = await review();
  value.generation.candidate_count = 2;
  vi.stubGlobal("fetch", vi.fn(async () => json({ head: value.head, items: [value.generation], next_before: null })));
  await expect(generationPage(session)).rejects.toThrow("SOURCE_GENERATION_INTEGRITY_INVALID");
  const other = await review(); const raw = { ...other, action: "rollback" }; const { sha256: _, ...content } = raw;
  vi.stubGlobal("fetch", vi.fn(async () => json({ ...content, sha256: await canonicalHash(content) })));
  await expect(generationPreview(session, other.generation.generation_id, "promote")).rejects.toThrow("SOURCE_GENERATION_PREVIEW_INVALID");
});
it("reconciles a lost committed reply using the original operation and exact immutable receipt", async () => {
  const value = await review(); let stored: unknown; let promoted = 0;
  vi.stubGlobal("fetch", vi.fn(async (_url, init) => { if (init.method === "POST") { promoted++; stored = await receipt(); throw new TypeError("lost response"); } return json(stored); }));
  await expect(promoteGeneration(session, value, "Reviewed isolated exact candidate", () => true)).rejects.toThrow("lost response");
  const original = pendingGeneration(session)!;
  expect(pendingGeneration({ ...session, tenant: "other-tenant" })).toBeNull();
  const fetcher = vi.fn(async (url, init) => { const path = new URL(url, "https://isolated.test").searchParams.get("path")!; expect(path).toContain(original.key); return json(init.method === "POST" ? { receipt: stored, audit_projection: "recorded" } : stored); }); vi.stubGlobal("fetch", fetcher);
  await expect(reconcileGeneration(session, () => true)).resolves.toMatchObject({ audit_projection: "recorded" });
  expect(promoted).toBe(1); expect(pendingGeneration(session)).toBeNull(); expect(fetcher).toHaveBeenCalledTimes(2);
});
it("retains audit-pending operations and refuses a receipt for a different actor", async () => {
  const value = await review();
  vi.stubGlobal("fetch", vi.fn(async (_url, init) => { const saved = await receipt(); return json(init.method === "POST" ? { receipt: saved, audit_projection: "pending_reconciliation" } : saved); }));
  await expect(promoteGeneration(session, value, "Reviewed isolated exact candidate", () => true)).resolves.toMatchObject({ audit_projection: "pending_reconciliation" });
  expect(pendingGeneration(session)).not.toBeNull();
  vi.stubGlobal("fetch", vi.fn(async () => json({ receipt: await receipt({ actor_id: "other-actor" }), audit_projection: "recorded" })));
  await expect(reconcileGeneration(session, () => true)).rejects.toThrow("SOURCE_PROMOTION_RECEIPT_INVALID");
  expect(pendingGeneration(session)).not.toBeNull();
});
it("clears only explicit pre-admission refusal with an authorized absent receipt", async () => {
  const value = await review(); const fetcher = vi.fn().mockResolvedValueOnce(error("SOURCE_GENERATION_VERSION_CONFLICT", 409)).mockResolvedValueOnce(error("SOURCE_PROMOTION_NOT_FOUND", 404)); vi.stubGlobal("fetch", fetcher);
  await expect(promoteGeneration(session, value, "Reviewed isolated exact candidate", () => true)).rejects.toThrow("SOURCE_GENERATION_VERSION_CONFLICT");
  expect(pendingGeneration(session)).toBeNull(); expect(fetcher).toHaveBeenCalledTimes(2);
  fetcher.mockResolvedValueOnce(error("SOURCE_GENERATION_VERSION_CONFLICT", 409)).mockResolvedValueOnce(error("PERMISSION_DENIED", 403));
  await expect(promoteGeneration(session, value, "Reviewed isolated exact candidate", () => true)).rejects.toThrow();
  expect(pendingGeneration(session)).not.toBeNull();
});
it("explicit retry retains the exact original command and key without another intent", async () => {
  const value = await review(); vi.stubGlobal("fetch", vi.fn(async () => { throw new TypeError("offline"); }));
  await expect(promoteGeneration(session, value, "Reviewed isolated exact candidate", () => true)).rejects.toThrow("offline");
  const original = pendingGeneration(session)!;
  vi.stubGlobal("fetch", vi.fn(async (_url, init) => { if (init.method === "POST") { expect(init.headers["Idempotency-Key"]).toBe(original.key); expect(JSON.parse(init.body)).toEqual(original.command); } const saved = await receipt(); return json(init.method === "POST" ? { receipt: saved, audit_projection: "recorded" } : saved); }));
  await retryGeneration(session, () => true); expect(pendingGeneration(session)).toBeNull();
});
it("does not submit after session changes while computing the review digest", async () => {
  const value = await review(); let current = true;
  const original = crypto.subtle.digest.bind(crypto.subtle);
  vi.spyOn(crypto.subtle, "digest").mockImplementation(async (...args) => { current = false; return original(...args); });
  const fetcher = vi.fn(); vi.stubGlobal("fetch", fetcher);
  await expect(promoteGeneration(session, value, "Reviewed isolated exact candidate", () => current)).rejects.toThrow("SOURCE_GENERATION_SESSION_CHANGED");
  expect(fetcher).not.toHaveBeenCalled(); expect(pendingGeneration(session)).toBeNull();
});
it("stale post-write replies keep the old actor marker and never clear recovery", async () => {
  const value = await review(); let current = true;
  vi.stubGlobal("fetch", vi.fn(async () => { const saved = await receipt(); current = false; return json({ receipt: saved, audit_projection: "recorded" }); }));
  await expect(promoteGeneration(session, value, "Reviewed isolated exact candidate", () => current)).rejects.toThrow("SOURCE_GENERATION_SESSION_CHANGED");
  expect(pendingGeneration(session)).not.toBeNull();
});
it("two concurrent admissions cannot overwrite the first durable operation marker", async () => {
  const value = await review(); const fetcher = vi.fn(async () => { throw new TypeError("offline"); }); vi.stubGlobal("fetch", fetcher);
  const outcomes = await Promise.allSettled([promoteGeneration(session, value, "First isolated publication intent", () => true), promoteGeneration(session, value, "Second isolated publication intent", () => true)]);
  expect(fetcher).toHaveBeenCalledTimes(1);
  expect(outcomes.filter(item => item.status === "rejected" && item.reason.message === "SOURCE_PROMOTION_RECONCILE_REQUIRED")).toHaveLength(1);
  expect(pendingGeneration(session)).not.toBeNull();
});
it.each(["success", "definitive-refusal"])("late %s cannot remove a newer marker", async mode => {
  const value = await review(); let replacement: ReturnType<typeof pendingGeneration>;
  const key = `cpdi-generation:${encodeURIComponent(session.tenant)}:${encodeURIComponent(session.actor)}`;
  vi.stubGlobal("fetch", vi.fn(async (_url, init) => {
    if (init.method === "POST") return mode === "success" ? json({ receipt: await receipt(), audit_projection: "recorded" }) : error("SOURCE_GENERATION_VERSION_CONFLICT", 409);
    const original = await receipt();
    replacement = { ...pendingGeneration(session)!, key: crypto.randomUUID() };
    sessionStorage.setItem(key, JSON.stringify(replacement));
    return mode === "success" ? json(original) : error("SOURCE_PROMOTION_NOT_FOUND", 404);
  }));
  await promoteGeneration(session, value, "Reviewed isolated exact candidate", () => true).catch(() => undefined);
  expect(pendingGeneration(session)).toEqual(replacement);
});
