// Isolated unit fixtures; never inserted into the live workspace.
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { canonicalHash } from "../src/opportunities";
import { downloadWorkReport, initialContent, mutateWork, readCandidateReviews, readWork, reconcileWork, validateWork, workPending } from "../src/workflows";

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
  vi.stubGlobal("fetch", vi.fn(async (_url: string, init: RequestInit) => init.method === "POST" ? json({ error: { code: "REQUEST_VALIDATION_FAILED" } }, 422) : json({ error: { code: "WORK_OPERATION_NOT_FOUND" } }, 404)));
  await expect(mutateWork(token, scope, "create", "/v1/workflows", {})).rejects.toThrow("VALIDATION");
  expect(workPending(scope)).toBeNull();
});
it("rejects a report whose downloaded bytes differ from the stored hash", async () => {
  vi.stubGlobal("fetch", vi.fn(async () => new Response("tampered", { headers: { "content-type": "application/pdf" } })));
  await expect(downloadWorkReport(token, "test-report", "pdf", "a".repeat(64))).rejects.toThrow("REPORT_DOWNLOAD_HASH_MISMATCH");
});

const failure = (code: string, status: number) => json({ error: { code } }, status);
const storageKey = `cpdi.workflow.operation.v2:${JSON.stringify([scope.tenant, scope.actor])}`;
it("recovers the original lost reply after a role refusal without issuing a new command", async () => {
  const saved = await fixture(); let roleAllowsWrite = true; let responseLost = true; const keys: string[] = [];
  const fetcher = vi.fn(async (url: string, init: RequestInit) => {
    if (init.method === "POST") {
      keys.push((init.headers as Record<string, string>)["Idempotency-Key"]!);
      if (!roleAllowsWrite) return failure("PERMISSION_DENIED", 403);
      if (responseLost) { responseLost = false; throw new Error("Committed reply lost"); }
    }
    if (url.includes("workflow-operations")) expect(new URL(url, window.location.origin).searchParams.get("request_sha256")).toBe(workPending(scope)!.digest);
    return json(saved);
  });
  vi.stubGlobal("fetch", fetcher);
  await expect(mutateWork(token, scope, "create", "/v1/workflows", {})).rejects.toThrow("Committed reply lost");
  const marker = workPending(scope)!; roleAllowsWrite = false;
  await expect(mutateWork(token, scope, "create", "/v1/workflows", {})).rejects.toThrow("PERMISSION_DENIED");
  expect(workPending(scope)).toEqual(marker); expect(keys).toEqual([marker.key, marker.key]);
  expect(fetcher).toHaveBeenCalledTimes(2);
  // Retained receipt recovery needs current case-read permission, not case-write.
  await expect(reconcileWork(token, scope)).resolves.toEqual(saved);
  expect(workPending(scope)).toBeNull(); expect(keys).toHaveLength(2);
});
it.each([
  ["SESSION_INVALID", 401], ["PERMISSION_DENIED", 403], ["ROLE_PERMISSION_DENIED", 403],
  ["RATE_LIMIT_EXCEEDED", 429], ["REQUEST_VALIDATION_FAILED", 503],
])("retains uncertainty on %s (%i) without treating it as validation absence", async (code, status) => {
  const fetcher = vi.fn(async () => failure(code, status)); vi.stubGlobal("fetch", fetcher);
  await expect(mutateWork(token, scope, "create", "/v1/workflows", {})).rejects.toThrow(code);
  expect(workPending(scope)).not.toBeNull(); expect(fetcher).toHaveBeenCalledTimes(1);
});
it.each([
  ["WORK_NOT_FOUND", 404], ["PERMISSION_DENIED", 403], ["SESSION_INVALID", 401],
  ["WORK_OPERATION_NOT_FOUND", 503], ["WORK_OPERATION_CONFLICT", 409],
])("retains a validation-rejected command when recovery returns %s (%i)", async (code, status) => {
  vi.stubGlobal("fetch", vi.fn(async (_url: string, init: RequestInit) => init.method === "POST" ? failure("VERSION_CONFLICT", 409) : failure(code, status)));
  await expect(mutateWork(token, scope, "update:test-case", "/v1/workflows/test-case", {})).rejects.toThrow("VERSION_CONFLICT");
  expect(workPending(scope)).not.toBeNull();
});
it("retains validation-refused retries when their prior committed receipt exists", async () => {
  const saved = await fixture();
  vi.stubGlobal("fetch", vi.fn(async (_url: string, init: RequestInit) => init.method === "POST" ? failure("VERSION_CONFLICT", 409) : json(saved)));
  await expect(mutateWork(token, scope, "update:test-case", "/v1/workflows/test-case", {})).rejects.toThrow("VERSION_CONFLICT");
  const marker = workPending(scope)!;
  vi.stubGlobal("fetch", vi.fn(async () => json(saved)));
  await expect(reconcileWork(token, scope)).resolves.toEqual(saved);
  expect(marker).not.toBeNull(); expect(workPending(scope)).toBeNull();
});
it("preserves a missing receipt on standalone reconciliation because a lost request can still be running", async () => {
  const marker = { key: crypto.randomUUID(), digest: "a".repeat(64) };
  sessionStorage.setItem(storageKey, JSON.stringify(marker));
  vi.stubGlobal("fetch", vi.fn(async () => failure("WORK_OPERATION_NOT_FOUND", 404)));
  await expect(reconcileWork(token, scope)).rejects.toThrow("WORK_OPERATION_NOT_FOUND");
  expect(workPending(scope)).toEqual(marker);
});
it("does not send an old cookie-backed command when the session changes during hashing", async () => {
  let active = true; let complete!: (value: ArrayBuffer) => void;
  const digest = await crypto.subtle.digest("SHA-256", new TextEncoder().encode("isolated digest"));
  vi.spyOn(crypto.subtle, "digest").mockImplementationOnce(() => new Promise(resolve => { complete = resolve; }));
  const fetcher = vi.fn(); vi.stubGlobal("fetch", fetcher);
  const result = mutateWork("", scope, "create", "/v1/workflows", {}, () => active);
  active = false; complete(digest);
  await expect(result).rejects.toThrow("WORK_SCOPE_CHANGED");
  expect(fetcher).not.toHaveBeenCalled(); expect(workPending(scope)).toBeNull();
});
it("checks a concurrent pending command after hashing instead of overwriting it", async () => {
  let complete!: (value: ArrayBuffer) => void;
  const digest = await crypto.subtle.digest("SHA-256", new TextEncoder().encode("isolated digest"));
  vi.spyOn(crypto.subtle, "digest").mockImplementationOnce(() => new Promise(resolve => { complete = resolve; }));
  const fetcher = vi.fn(); vi.stubGlobal("fetch", fetcher);
  const result = mutateWork(token, scope, "create", "/v1/workflows", {});
  const other = { key: crypto.randomUUID(), digest: "b".repeat(64) };
  sessionStorage.setItem(storageKey, JSON.stringify(other)); complete(digest);
  await expect(result).rejects.toThrow("WORK_RECONCILE_PENDING_OPERATION");
  expect(fetcher).not.toHaveBeenCalled(); expect(workPending(scope)).toEqual(other);
});
it.each([false, true])("does not read back or clear after a session change following %s reconciliation", async reconcile => {
  const saved = await fixture(); let active = true;
  const marker = { key: crypto.randomUUID(), digest: await canonicalHash({ action: "create", body: {} }) };
  sessionStorage.setItem(storageKey, JSON.stringify(marker));
  const fetcher = vi.fn(async () => { active = false; return json(saved); }); vi.stubGlobal("fetch", fetcher);
  const result = reconcile ? reconcileWork(token, scope, () => active) : mutateWork(token, scope, "create", "/v1/workflows", {}, () => active);
  await expect(result).rejects.toThrow("WORK_SCOPE_CHANGED");
  expect(fetcher).toHaveBeenCalledTimes(1); expect(workPending(scope)).toEqual(marker);
});
it.each(["saved", "reconciled", "absent"])("cannot erase a newer command when an older result is %s", async outcome => {
  const saved = await fixture();
  const original = { key: crypto.randomUUID(), digest: await canonicalHash({ action: "create", body: {} }) };
  const newer = { key: crypto.randomUUID(), digest: "c".repeat(64) };
  sessionStorage.setItem(storageKey, JSON.stringify(original));
  vi.stubGlobal("fetch", vi.fn(async (url: string, init: RequestInit) => {
    if (init.method === "POST") return outcome === "absent" ? failure("REQUEST_VALIDATION_FAILED", 422) : json(saved);
    if (outcome === "reconciled" && url.includes("workflow-operations")) return json(saved);
    sessionStorage.setItem(storageKey, JSON.stringify(newer));
    return outcome === "absent" ? failure("WORK_OPERATION_NOT_FOUND", 404) : json(saved);
  }));
  const result = outcome === "reconciled" ? reconcileWork(token, scope) : mutateWork(token, scope, "create", "/v1/workflows", {});
  await expect(result).rejects.toThrow("WORK_PENDING_CHANGED"); expect(workPending(scope)).toEqual(newer);
});
it("retains the pending key if the session changes during the authorized absence lookup", async () => {
  let active = true;
  vi.stubGlobal("fetch", vi.fn(async (_url: string, init: RequestInit) => {
    if (init.method === "POST") return failure("REQUEST_VALIDATION_FAILED", 422);
    active = false; return failure("WORK_OPERATION_NOT_FOUND", 404);
  }));
  await expect(mutateWork(token, scope, "create", "/v1/workflows", {}, () => active)).rejects.toThrow("WORK_SCOPE_CHANGED");
  expect(workPending(scope)).not.toBeNull();
});

it.each([false, true])("retains the exact marker if the session changes during immutable readback (recovery=%s)", async reconcile => {
  const saved = await fixture(); let active = true;
  const marker = { key: crypto.randomUUID(), digest: await canonicalHash({ action: "create", body: {} }) };
  sessionStorage.setItem(storageKey, JSON.stringify(marker));
  const fetcher = vi.fn(async (url: string, init: RequestInit) => {
    if (init.method !== "POST" && !url.includes("workflow-operations")) active = false;
    return json(saved);
  });
  vi.stubGlobal("fetch", fetcher);
  const result = reconcile ? reconcileWork(token, scope, () => active) : mutateWork(token, scope, "create", "/v1/workflows", {}, () => active);
  await expect(result).rejects.toThrow("WORK_SCOPE_CHANGED");
  expect(fetcher).toHaveBeenCalledTimes(2); expect(workPending(scope)).toEqual(marker);
});
it("finds reviews only by the exact selected directory observation", async () => {
  const candidate = `company-candidate-${"c".repeat(64)}`;
  const summary = { case_id: "test-case", kind: "relationship", title: "Isolated", revision: 2, owner: "test-actor", status: "pending", updated_at: "2026-09-12T00:00:00Z", updated_by: "test-actor" };
  const fetcher = vi.fn(async (_url: string) => json({ items: [summary], next_cursor: null }));
  vi.stubGlobal("fetch", fetcher);
  await expect(readCandidateReviews(token, candidate)).resolves.toEqual([summary]);
  const proxied = new URL(String(fetcher.mock.calls[0]![0]), "http://127.0.0.1:18080").searchParams;
  expect(Object.fromEntries(proxied)).toEqual({ path: "/v1/workflows", kind: "relationship", candidate_id: candidate, limit: "20" });
  await expect(readCandidateReviews(token, "Isolated company name")).rejects.toThrow("COMPANY_CANDIDATE_ID_INVALID");
  vi.stubGlobal("fetch", vi.fn(async () => json({ items: [{ ...summary, kind: "shortlist" }], next_cursor: null })));
  await expect(readCandidateReviews(token, candidate)).rejects.toThrow("WORK_SCOPE_MISMATCH");
});
