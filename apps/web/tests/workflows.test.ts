// Isolated unit fixtures; never inserted into the live workspace.
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { canonicalHash } from "../src/opportunities";
import { downloadWorkReport, initialContent, mutateWork, readWork, reconcileWork, validateWork, workPending } from "../src/workflows";

class Storage {
  values = new Map<string, string>();
  getItem(key: string) { return this.values.get(key) ?? null; }
  setItem(key: string, value: string) { this.values.set(key, value); }
  removeItem(key: string) { this.values.delete(key); }
}
const scope = { tenant: "test-tenant", actor: "test-actor" };
const token = "isolated-test-token-not-a-secret";
const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });
async function fixture() {
  const record = { case_id: "test-case", tenant_id: "test-tenant", kind: "relationship", revision: 1, title: "Isolated", content: initialContent("test-actor"), evidence: [], updated_by: "test-actor", updated_at: "2026-09-12T00:00:00Z", decision_by: null, decision_at: null, previous_sha256: null, reopened_reason: null };
  return { ...record, sha256: await canonicalHash(record) };
}
beforeEach(() => { vi.stubGlobal("window", { location: { origin: "http://127.0.0.1:18080" } }); vi.stubGlobal("sessionStorage", new Storage()); });
afterEach(() => { vi.unstubAllGlobals(); vi.restoreAllMocks(); });
it("rejects altered records and cross-tenant readback", async () => {
  const work = await fixture();
  await expect(validateWork(work, "test-tenant")).resolves.toEqual(work);
  await expect(validateWork({ ...work, title: "Altered" }, "test-tenant")).rejects.toThrow("INTEGRITY");
  await expect(validateWork(work, "another-tenant")).rejects.toThrow("TENANT");
  vi.stubGlobal("fetch", vi.fn(async () => json(work)));
  await expect(readWork(token, "test-tenant", "another-case")).rejects.toThrow("SCOPE");
});
it("retains an uncertain operation key, rejects new intent and reads back before clearing", async () => {
  const work = await fixture(); const keys: string[] = []; let first = true;
  const fetcher = vi.fn(async (_url: string, init: RequestInit) => {
    expect(init.credentials).toBe("omit"); expect(init.cache).toBe("no-store");
    if (init.method === "POST") {
      keys.push((init.headers as Record<string, string>)["Idempotency-Key"]!);
      if (first) { first = false; throw new Error("Transport interrupted"); }
    }
    return json(work);
  });
  vi.stubGlobal("fetch", fetcher);
  await expect(mutateWork(token, scope, "create", "/v1/workflows", { title: "Private title" })).rejects.toThrow("Transport");
  expect(workPending(scope)).not.toBeNull();
  expect(JSON.stringify((sessionStorage as unknown as Storage).values.values().next().value)).not.toContain("Private title");
  await expect(mutateWork(token, scope, "create", "/v1/workflows", { title: "Different" })).rejects.toThrow("RECONCILE");
  expect(await mutateWork(token, scope, "create", "/v1/workflows", { title: "Private title" })).toEqual(work);
  expect(keys[0]).toBe(keys[1]); expect(workPending(scope)).toBeNull(); expect(fetcher).toHaveBeenCalledTimes(3);
});
it("keeps a marker when saved and reopened versions disagree", async () => {
  const work = await fixture(); const { sha256, ...record } = { ...work, title: "Inconsistent read" }; const changed = { ...record, sha256: await canonicalHash(record) };
  vi.stubGlobal("fetch", vi.fn(async (_url: string, init: RequestInit) => json(init.method === "POST" ? work : changed)));
  await expect(mutateWork(token, scope, "create", "/v1/workflows", {})).rejects.toThrow("READBACK");
  expect(workPending(scope)).not.toBeNull();
});
it("keeps an uncertain receipt until reconciliation verifies the identical revision hash", async () => {
  const work = await fixture();
  vi.stubGlobal("fetch", vi.fn(async () => { throw new Error("Transport interrupted"); }));
  await expect(mutateWork(token, scope, "create", "/v1/workflows", {})).rejects.toThrow("Transport");
  const marker = workPending(scope);
  const { sha256, ...record } = { ...work, title: "Different retained content" };
  const changed = { ...record, sha256: await canonicalHash(record) };
  const fetcher = vi.fn(async (url: string) => json(url.includes("workflow-operations") ? work : changed));
  vi.stubGlobal("fetch", fetcher);
  await expect(reconcileWork(token, scope)).rejects.toThrow("WORK_READBACK_MISMATCH");
  expect(workPending(scope)).toEqual(marker);
  vi.stubGlobal("fetch", vi.fn(async () => json(work)));
  await expect(reconcileWork(token, scope)).resolves.toEqual(work);
  expect(workPending(scope)).toBeNull();
});
it("isolates uncertain commands by workspace and actor without forgetting the original command", async () => {
  vi.stubGlobal("fetch", vi.fn(async () => { throw new Error("Transport interrupted"); }));
  await expect(mutateWork(token, scope, "create", "/v1/workflows", { title: "First private intent" })).rejects.toThrow("Transport");
  const original = workPending(scope);
  const otherActor = { ...scope, actor: "another-actor" };
  const otherTenant = { ...scope, tenant: "another-tenant" };
  expect(workPending(otherActor)).toBeNull();
  expect(workPending(otherTenant)).toBeNull();
  await expect(mutateWork(token, otherActor, "create", "/v1/workflows", { title: "Different intent" })).rejects.toThrow("Transport");
  expect(workPending(otherActor)?.key).not.toBe(original?.key);
  expect(workPending(scope)).toEqual(original);
  const work = await fixture();
  vi.stubGlobal("fetch", vi.fn(async () => json(work)));
  await expect(reconcileWork(token, scope)).resolves.toEqual(work);
  expect(workPending(scope)).toBeNull();
  expect(workPending(otherActor)).not.toBeNull();
  expect(JSON.stringify([...(sessionStorage as unknown as Storage).values])).not.toContain("private intent");
});
it("preserves legacy uncertain commands until the authenticated actor recovers them", async () => {
  const marker = { key: crypto.randomUUID(), digest: "a".repeat(64) };
  sessionStorage.setItem("cpdi.workflow.operation.v1", JSON.stringify(marker));
  const fetcher = vi.fn(async () => json({ error: { code: "WORK_OPERATION_CONFLICT" } }, 409));
  vi.stubGlobal("fetch", fetcher);
  await expect(mutateWork(token, scope, "create", "/v1/workflows", {})).rejects.toThrow("WORK_RECONCILE_PENDING_OPERATION");
  expect(fetcher).not.toHaveBeenCalled();
  await expect(reconcileWork(token, scope)).rejects.toThrow("WORK_OPERATION_CONFLICT");
  expect(workPending(scope)).toEqual(marker);
  const work = await fixture();
  vi.stubGlobal("fetch", vi.fn(async () => json(work)));
  await expect(reconcileWork(token, scope)).resolves.toEqual(work);
  expect(sessionStorage.getItem("cpdi.workflow.operation.v1")).toBeNull();
});
it("allows correction after a proven validation rejection", async () => {
  vi.stubGlobal("fetch", vi.fn(async () => json({ error: { code: "REQUEST_VALIDATION_FAILED" } }, 422)));
  await expect(mutateWork(token, scope, "create", "/v1/workflows", {})).rejects.toThrow("VALIDATION");
  expect(workPending(scope)).toBeNull();
});
it("rejects a report whose downloaded bytes differ from the stored hash", async () => {
  vi.stubGlobal("fetch", vi.fn(async () => new Response("tampered", { headers: { "content-type": "application/pdf" } })));
  await expect(downloadWorkReport(token, "test-report", "pdf", "a".repeat(64))).rejects.toThrow("REPORT_DOWNLOAD_HASH_MISMATCH");
});
