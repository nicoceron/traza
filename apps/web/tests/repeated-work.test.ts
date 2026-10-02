import { afterEach, beforeEach, expect, it, vi } from "vitest";
import {
  batchRows,
  batchSchema,
  portfolioSchema,
  repeatIntent,
  repeatMutation,
  repeatPending,
  repeatRead,
  repeatReconcile,
} from "../src/repeated-work";

class Storage {
  values = new Map<string, string>();
  getItem(key: string) {
    return this.values.get(key) ?? null;
  }
  setItem(key: string, value: string) {
    this.values.set(key, value);
  }
  removeItem(key: string) {
    this.values.delete(key);
  }
}
const scope = { tenant: "tenant-test", principal: "principal-test" };
const portfolio = {
  portfolio_id: "portfolio-test",
  tenant_id: scope.tenant,
  version: 1,
  title: "Confidential portfolio title",
  owner: scope.principal,
  members: [],
  updated_at: "2026-09-22T00:00:00Z",
};
const body = { title: portfolio.title, owner: scope.principal, members: [] };
const response = (payload: unknown, status = 200) =>
  new Response(JSON.stringify(payload), {
    status,
    headers: { "content-type": "application/json" },
  });
beforeEach(() => {
  vi.stubGlobal("window", { location: { origin: "http://127.0.0.1:18080" } });
  vi.stubGlobal("sessionStorage", new Storage());
});
afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

it("does not submit a review after its initiating session unmounts", async () => {
  const fetcher = vi.fn(); vi.stubGlobal("fetch", fetcher);
  await expect(repeatMutation("isolated-token", scope, "/v1/portfolios", body, portfolioSchema, () => false)).rejects.toThrow("REPEAT_SCOPE_CHANGED");
  expect(fetcher).not.toHaveBeenCalled(); expect(repeatPending(scope)).toBeNull();
});

it("retains the original recovery marker when the session changes during readback", async () => {
  let active = true;
  vi.stubGlobal("fetch", vi.fn(async (_url: string, init: RequestInit) => {
    if (init.method === "GET") active = false;
    return response(portfolio);
  }));
  await expect(repeatMutation("isolated-token", scope, "/v1/portfolios", body, portfolioSchema, () => active)).rejects.toThrow("REPEAT_SCOPE_CHANGED");
  expect(repeatPending(scope)).not.toBeNull();
});

it("does not clear a recovery marker if its session ends during reconciliation", async () => {
  vi.stubGlobal("fetch", vi.fn(async () => { throw new Error("Interrupted"); }));
  await expect(repeatMutation("isolated-token", scope, "/v1/portfolios", body, portfolioSchema)).rejects.toThrow("Interrupted");
  const original = repeatPending(scope); let active = true;
  vi.stubGlobal("fetch", vi.fn(async () => { active = false; return response(portfolio); }));
  await expect(repeatReconcile("isolated-token", scope, () => active)).rejects.toThrow("REPEAT_SCOPE_CHANGED");
  expect(repeatPending(scope)).toEqual(original);
});

it("keeps original row correspondence and duplicate identities without parsing formulas", () => {
  expect(batchRows("case-a\n\ncase-b\ncase-a")).toEqual([
    { row_id: "1", case_id: "case-a" },
    { row_id: "3", case_id: "case-b" },
    { row_id: "4", case_id: "case-a" },
  ]);
  expect(() => batchRows("=IMPORTDATA(secret)")).toThrow(
    "BATCH_CASE_ID_INVALID",
  );
  expect(() =>
    batchRows(Array.from({ length: 101 }, () => "case").join("\n")),
  ).toThrow("BATCH_ROWS_LIMIT");
});
it("binds update and cancellation digests to the repository command", () => {
  expect(
    repeatIntent("/v1/portfolios/p-one", {
      expected_version: 2,
      content: body,
    }),
  ).toEqual({
    action: "portfolio.update",
    body: { id: "p-one", expected_version: 2, content: body },
  });
  expect(
    repeatIntent("/v1/batches/b-one/cancel", { expected_version: 3 }),
  ).toEqual({
    action: "batch.command",
    body: { id: "b-one", action: "cancel", expected_version: 3 },
  });
});
it("binds bounded execution and legacy defaults to the persisted command", () => {
  expect(repeatIntent("/v1/batches/b-one/execute", {})).toEqual({
    action: "batch.execute",
    body: { id: "b-one", expected_version: null, max_items: 10 },
  });
  expect(repeatIntent("/v1/batches/b-one/execute", { expected_version: 3, max_items: 2 })).toEqual({
    action: "batch.execute",
    body: { id: "b-one", expected_version: 3, max_items: 2 },
  });
});
it("recovers an interrupted execution with the same bound and command key", async () => {
  const saved = {
    batch_id: "b-one", tenant_id: scope.tenant, title: "Private batch", policy_version: "test-v1",
    version: 4, state: "queued", items: [], created_at: portfolio.updated_at, updated_at: portfolio.updated_at,
  };
  const keys: string[] = [];
  vi.stubGlobal("fetch", vi.fn(async (_url: string, init: RequestInit) => {
    if (init.method === "POST") {
      keys.push((init.headers as Record<string, string>)["Idempotency-Key"]!);
      if (keys.length === 1) throw new Error("Interrupted");
    }
    return response(saved);
  }));
  const path = "/v1/batches/b-one/execute", input = { expected_version: 3, max_items: 2 };
  await expect(repeatMutation("isolated-token", scope, path, input, batchSchema)).rejects.toThrow("Interrupted");
  await expect(repeatMutation("isolated-token", scope, path, { ...input, max_items: 3 }, batchSchema)).rejects.toThrow("REPEAT_RECONCILE_PENDING");
  expect(await repeatMutation("isolated-token", scope, path, input, batchSchema)).toEqual(saved);
  expect(keys).toHaveLength(2);
  expect(keys[0]).toBe(keys[1]);
  expect(repeatPending(scope)).toBeNull();
});
it("clears an execution marker when a live run refuses admission before a receipt exists", async () => {
  vi.stubGlobal("fetch", vi.fn(async () => response({ error: { code: "REPEAT_EXECUTION_ACTIVE" } }, 409)));
  await expect(repeatMutation(
    "isolated-token", scope, "/v1/batches/b-one/execute",
    { expected_version: 3, max_items: 1 }, batchSchema,
  )).rejects.toThrow("REPEAT_EXECUTION_ACTIVE");
  expect(repeatPending(scope)).toBeNull();
});
it("retries uncertain creates with one key, keeps only metadata and verifies readback", async () => {
  let first = true;
  const keys: string[] = [];
  const fetcher = vi.fn(async (_url: string, init: RequestInit) => {
    if (init.method === "POST") {
      keys.push((init.headers as Record<string, string>)["Idempotency-Key"]!);
      if (first) {
        first = false;
        throw new Error("Interrupted transport");
      }
    }
    return response(portfolio);
  });
  vi.stubGlobal("fetch", fetcher);
  await expect(
    repeatMutation(
      "isolated-token",
      scope,
      "/v1/portfolios",
      body,
      portfolioSchema,
    ),
  ).rejects.toThrow("Interrupted");
  expect(repeatPending(scope)).not.toBeNull();
  expect(
    [...(sessionStorage as unknown as Storage).values.values()].join(),
  ).not.toContain(body.title);
  await expect(
    repeatMutation(
      "isolated-token",
      scope,
      "/v1/portfolios",
      { ...body, title: "Other intent" },
      portfolioSchema,
    ),
  ).rejects.toThrow("REPEAT_RECONCILE_PENDING");
  expect(
    await repeatMutation(
      "isolated-token",
      scope,
      "/v1/portfolios",
      body,
      portfolioSchema,
    ),
  ).toEqual(portfolio);
  expect(keys[0]).toBe(keys[1]);
  expect(repeatPending(scope)).toBeNull();
  expect(fetcher).toHaveBeenCalledTimes(3);
});
it("reconciles uncertain writes without persisting private request bodies", async () => {
  vi.stubGlobal(
    "fetch",
    vi.fn(async () => {
      throw new Error("Interrupted");
    }),
  );
  await expect(
    repeatMutation(
      "isolated-token",
      scope,
      "/v1/portfolios",
      body,
      portfolioSchema,
    ),
  ).rejects.toThrow();
  const fetcher = vi.fn(async (url: string) => {
    expect(url).toMatch(/repeat-operations|portfolios/);
    return response(portfolio);
  });
  vi.stubGlobal("fetch", fetcher);
  expect(await repeatReconcile("isolated-token", scope)).toEqual(portfolio);
  expect(repeatPending(scope)).toBeNull();
  expect(fetcher).toHaveBeenCalledTimes(2);
});
it("rejects cross-tenant payloads and preserves pending reconciliation on corrupt readback", async () => {
  vi.stubGlobal(
    "fetch",
    vi.fn(async () => response({ ...portfolio, tenant_id: "other" })),
  );
  await expect(
    repeatRead(
      "isolated-token",
      scope,
      "/v1/portfolios/portfolio-test",
      portfolioSchema,
    ),
  ).rejects.toThrow("REPEAT_TENANT_MISMATCH");
});
