import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { canonicalHash } from "../src/opportunities";
import { OperationsRequestError, describeOperationsError, operationsRequest } from "../src/operations-client";
import { currentPeriod, pendingBudget, reconcileBudget, setBudget, shiftPeriod, usageAttempts, verifyAttempt } from "../src/usage";

class Storage { values = new Map<string, string>(); getItem(key: string) { return this.values.get(key) ?? null; } setItem(key: string, value: string) { this.values.set(key, value); } removeItem(key: string) { this.values.delete(key); } }
const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });
const command = { expected_revision: null, scope: "workspace" as const, credential_id: null, metric: "billable_units" as const, limit: 5, reason: "Isolated pilot allowance" };
async function budget(changes = {}) { const raw = { schema_version: "usage-budget/1", budget_id: "budget:workspace:workspace:billable_units", tenant_id: "tenant-test", revision: 1, scope: "workspace", credential_id: null, metric: "billable_units", period: "calendar_month", limit: 5, reason: "Isolated pilot allowance", updated_by: "actor-test", updated_at: "2026-09-30T12:00:00Z", previous_sha256: null, ...changes }; return { ...raw, sha256: await canonicalHash(raw) }; }
async function attempt(changes = {}) { const raw = { schema_version: "usage-attempt/1", attempt_id: "attempt-test", tenant_id: "tenant-test", logical_key: "repeat:batch-test:1", attempt_number: 1, workflow: "batch_refresh", resource_id: "batch-test", case_id: "case-test", case_revision: 1, outcome: "failed", units: 0, already_billed: false, source_calls: null, sources: [], principal_id: "actor-test", initiator: "member", credential_id: null, trace_id: "trace-test", error_code: "SOURCE_REFRESH_FAILED", refusal: null, period: "2026-09", occurred_at: "2026-09-30T12:00:00Z", ...changes }; return { ...raw, sha256: await canonicalHash(raw) }; }
beforeEach(() => { vi.stubGlobal("window", { location: { origin: "https://app.example.test" } }); vi.stubGlobal("sessionStorage", new Storage()); });
afterEach(() => { vi.restoreAllMocks(); vi.unstubAllGlobals(); });

it("keeps only the operation marker after an uncertain budget write and reuses its key", async () => {
  const saved = await budget(), keys: string[] = []; let failed = false;
  vi.stubGlobal("fetch", vi.fn(async (url: string, options: RequestInit) => {
    if (options.method === "POST") { keys.push((options.headers as Record<string, string>)["Idempotency-Key"]!); if (!failed) { failed = true; throw new Error("Transport failure"); } }
    expect(new URL(url, "https://app.example.test").searchParams.get("path")).toMatch(/^\/v1\/usage\/budgets/);
    return json(options.method === "POST" ? saved : { items: [saved], next_cursor: null });
  }));
  await expect(setBudget("test-token", "tenant-test", "actor-test", command)).rejects.toThrow("Transport");
  expect(JSON.stringify([...(sessionStorage as unknown as Storage).values.values()])).not.toContain(command.reason);
  await expect(setBudget("test-token", "tenant-test", "actor-test", { ...command, limit: 9 })).rejects.toThrow("USAGE_RECONCILE_REQUIRED");
  await expect(setBudget("test-token", "tenant-test", "actor-test", command)).resolves.toEqual(saved);
  expect(keys[0]).toBe(keys[1]); expect(pendingBudget("tenant-test", "actor-test")).toBeNull();
});

it("reconciles only the exact committed digest and rejects tampered or foreign receipts", async () => {
  const saved = await budget();
  vi.stubGlobal("fetch", vi.fn(async () => { throw new Error("Transport failure"); }));
  await expect(setBudget("test-token", "tenant-test", "actor-test", command)).rejects.toThrow();
  const marker = pendingBudget("tenant-test", "actor-test")!;
  expect(marker.digest).toBe(await canonicalHash({ action: "set_budget", body: command }));
  vi.stubGlobal("fetch", vi.fn(async () => json({ ...saved, limit: 50 })));
  await expect(reconcileBudget("test-token", "tenant-test", "actor-test")).rejects.toThrow("INTEGRITY");
  vi.stubGlobal("fetch", vi.fn(async (url: string) => json(new URL(url, "https://app.example.test").searchParams.get("path")!.includes("operations") ? saved : { items: [saved], next_cursor: null })));
  await expect(reconcileBudget("test-token", "tenant-test", "actor-test")).resolves.toEqual(saved);
  expect(pendingBudget("tenant-test", "actor-test")).toBeNull();
});

it("verifies attempt receipts and binds pages to the requested month", async () => {
  const value = await attempt();
  await expect(verifyAttempt({ ...value, units: 1 }, "tenant-test")).rejects.toThrow("INTEGRITY");
  await expect(verifyAttempt(value, "tenant-other")).rejects.toThrow("INTEGRITY");
  vi.stubGlobal("fetch", vi.fn(async () => json({ items: [value], next_cursor: null })));
  await expect(usageAttempts("test-token", "tenant-test", "2026-08")).rejects.toThrow("USAGE_SCOPE_MISMATCH");
  await expect(usageAttempts("test-token", "tenant-test", "2026-09")).resolves.toMatchObject({ items: [value] });
});

it("keeps the refusal trace and reason for support without guessing a message", async () => {
  vi.stubGlobal("fetch", vi.fn(async () => json({ contract_version: "1.0", trace_id: "trace-refused", error: { code: "USAGE_BUDGET_EXHAUSTED", safe_message: "x", retryable: false, field: null, details: { limit: 0 } } }, 422)));
  const failure = await operationsRequest("test-token", "/v1/usage/summary").catch(error => error);
  expect(failure).toBeInstanceOf(OperationsRequestError);
  expect([failure.code, failure.traceId, failure.details.limit]).toEqual(["USAGE_BUDGET_EXHAUSTED", "trace-refused", 0]);
  expect(describeOperationsError(failure).message).toContain("presupuesto");
  await expect(operationsRequest("test-token", "/v1/usage/summary?unbounded=1")).rejects.toThrow("PRIVATE_QUERY_INVALID");
  await expect(operationsRequest("test-token", "/v1/cases")).rejects.toThrow("PRIVATE_PATH_INVALID");
});

it("uses Bogotá calendar months", () => {
  expect(currentPeriod(new Date("2026-10-01T03:00:00Z"))).toBe("2026-09");
  expect(shiftPeriod("2026-01", -1)).toBe("2025-12");
  expect(shiftPeriod("2025-12", 1)).toBe("2026-01");
});
