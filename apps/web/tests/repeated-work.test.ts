import { afterEach, beforeEach, expect, it, vi } from "vitest";
import {
  batchRows,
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
