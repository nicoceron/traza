import { afterEach, expect, it, vi } from "vitest";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { canonicalHash } from "../src/opportunities";
import { changeInboxPath, defaultChangeFilters, readChangeHistory, readChangeRevision, type ChangeHistoryEntry } from "../src/change-inbox";
import { ChangeHistoryRecord } from "../src/components/ChangeHistory";
import { privateCaseRequest } from "../src/private-cases";

const scope = { tenant: "tenant-test", principal: "actor-test" }, at = "2026-10-02T12:00:00Z";
const observation = { case_id: "case-test", case_revision: 1, observed_at: at, policy_version: "test-v1", collections: [], shared_reuse: false, source_calls: 0, source_cost: "0", cost_currency: "USD" as const };
const change = { change_id: "change-test", watch_id: "watch-test", case_id: "case-test", owner: "actor-test", version: 2, kind: "evidence" as const, before: observation, after: observation, added: ["source:record"], changed: [], removed: [], unknown: [], state: "acknowledged" as const, receipt: "Historical private review", acknowledged_by: "actor-test", acknowledged_at: at, created_at: at };
async function entry(patch = {}) {
  const value = { tenant_id: scope.tenant, change_id: change.change_id, case_id: change.case_id, version: 2, event: "reviewed", principal_id: scope.principal, recorded_at: at, state: change.state, owner: change.owner, receipt: change.receipt, acknowledged_by: change.acknowledged_by, acknowledged_at: at, before_revision: 1, after_revision: 1, change_sha256: await canonicalHash(change), ...patch };
  return { ...value, sha256: await canonicalHash(value) } as ChangeHistoryEntry;
}
function respond(payload: unknown) {
  vi.stubGlobal("window", { location: { origin: "https://app.example.test" } });
  const fetch = vi.fn(async () => Response.json(payload)); vi.stubGlobal("fetch", fetch); return fetch;
}
afterEach(() => vi.unstubAllGlobals());

it("sends filters before pagination and preserves the exact cursor", () => {
  const url = new URL(changeInboxPath({ ...defaultChangeFilters, owner: "member:a", case_id: "case:one" }, "encoded-cut", 5), "https://app.example.test");
  expect(Object.fromEntries(url.searchParams)).toEqual({ state: "open", owner: "member:a", case_id: "case:one", limit: "5", cursor: "encoded-cut" });
});

it("verifies historical entry and exact retained snapshot without local storage", async () => {
  const retained = await entry(); respond({ items: [retained], next_cursor: null });
  expect((await readChangeHistory("isolated-token", scope, change.change_id, change.case_id)).items).toEqual([retained]);
  respond({ entry: retained, value: change });
  expect((await readChangeRevision("isolated-token", scope, retained)).value).toEqual(change);
});

it.each(["tenant", "case", "change", "hash", "baseline"])("refuses misbound %s history", async field => {
  const retained = await entry(field === "tenant" ? { tenant_id: "other-tenant" } : field === "case" ? { case_id: "other-case" } : field === "change" ? { change_id: "other-change" } : field === "baseline" ? { event: "legacy_baseline" } : {});
  respond({ items: [{ ...retained, ...(field === "hash" ? { receipt: "tampered" } : {}) }], next_cursor: null });
  await expect(readChangeHistory("isolated-token", scope, change.change_id, change.case_id)).rejects.toThrow("CHANGE_HISTORY_INVALID");
});

it("refuses substituted historical version or changed evidence", async () => {
  const retained = await entry();
  for (const value of [{ ...change, version: 3 }, { ...change, receipt: "Changed acknowledgement" }, { ...change, removed: ["invented-removal"] }]) {
    respond({ entry: retained, value });
    await expect(readChangeRevision("isolated-token", scope, retained)).rejects.toThrow("CHANGE_HISTORY_INVALID");
  }
});

it("discloses legacy gaps and distinguishes retained acknowledgement from current acceptance", async () => {
  const baseline = await entry({ event: "legacy_baseline", recorded_at: null, principal_id: null });
  const html = renderToStaticMarkup(createElement(ChangeHistoryRecord, { value: baseline }));
  expect(html).toContain("No se reconstruyen revisiones anteriores");
  expect(html).toContain("Constancia histórica"); expect(html).toContain("no acepta una reaparición posterior");
});

it("limits private history gateway to reads with closed query fields", async () => {
  const fetch = respond({});
  await privateCaseRequest("isolated-token", "/v1/changes/change-test/history?limit=10");
  await expect(privateCaseRequest("isolated-token", "/v1/changes/change-test/history", {}, crypto.randomUUID())).rejects.toThrow("PRIVATE_PATH_INVALID");
  await expect(privateCaseRequest("isolated-token", "/v1/changes/change-test/history/2?limit=10")).rejects.toThrow("PRIVATE_QUERY_INVALID");
  await expect(privateCaseRequest("isolated-token", "/v1/changes?state=open&state=all")).rejects.toThrow("PRIVATE_QUERY_INVALID");
  expect(fetch).toHaveBeenCalledTimes(1);
});
