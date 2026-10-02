import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { afterEach, expect, it, vi } from "vitest";
import { canonicalHash } from "../src/opportunities";
import { webhookChangeAttempts, webhookChangeDeliveries } from "../src/webhooks";
import { ChangeDeliveries } from "../src/components/ChangeDeliveries";
import { privateCaseRequest } from "../src/private-cases";
vi.mock("@tanstack/react-router", () => ({ Link: ({ children }: { children: unknown }) => children }));
const scope = { tenant: "tenant-test", principal: "actor-test" }, at = "2026-10-02T12:00:00Z";
async function fixture() {
  const observation = { case_id: "case-test", case_revision: 1, observed_at: at, policy_version: "test-v1", collections: [], shared_reuse: false, source_calls: 0, source_cost: "0", cost_currency: "USD" };
  const value = { change_id: "change-test", watch_id: "watch-test", case_id: "case-test", owner: "actor-test", version: 1, kind: "evidence", before: observation, after: observation, added: ["private:evidence"], changed: [], removed: [], unknown: [], state: "open", receipt: null, acknowledged_by: null, acknowledged_at: null, created_at: at };
  const entryBody = { tenant_id: scope.tenant, change_id: value.change_id, case_id: value.case_id, version: 1, event: "detected", principal_id: scope.principal, recorded_at: at, state: value.state, owner: value.owner, receipt: null, acknowledged_by: null, acknowledged_at: null, before_revision: 1, after_revision: 1, change_sha256: await canonicalHash(value) };
  const entry = { ...entryBody, sha256: await canonicalHash(entryBody) };
  const change = { case_id: value.case_id, watch_id: value.watch_id, change_id: value.change_id, version: 1, change_sha256: entry.change_sha256, history_sha256: entry.sha256, reason: "detected" as const, before_revision: 1, after_revision: 1 };
  const delivery = { delivery_id: "delivery-test", subscription_id: "hook-test", tenant_id: scope.tenant, case_id: value.case_id, event_id: `evt_${(await canonicalHash(["watch.change.detected", scope.tenant, value.change_id, 1, entry.sha256])).slice(0, 40)}`, revision: 1, event_type: "watch.change.detected" as const, change, payload_sha256: await canonicalHash({ type: "watch.change.detected", timestamp: at, data: change }), state: "pending" as const, attempts: 0, redrives: 0, next_attempt_at: at, last_error: null, last_http_status: null, delivered_at: null };
  return { value, entry, delivery };
}
function requests(...values: unknown[]) {
  vi.stubGlobal("window", { location: { origin: "https://app.test" } });
  const fetch = vi.fn(); values.forEach(value => fetch.mockResolvedValueOnce(Response.json(value))); vi.stubGlobal("fetch", fetch); return fetch;
}
afterEach(() => vi.unstubAllGlobals());
it("reads finite current-authorized delivery pages then verifies retained version and exact message before attempts", async () => {
  const data = await fixture(); const fetch = requests([data.delivery], { entry: data.entry, value: data.value }, data.delivery, []);
  expect(await webhookChangeDeliveries("", scope.tenant, data.value.change_id, data.value.case_id)).toEqual([data.delivery]);
  expect(await webhookChangeAttempts("", scope, data.delivery)).toEqual([]);
  expect(fetch).toHaveBeenCalledTimes(4);
});
it.each(["tenant", "case", "change", "event", "duplicate"])("rejects substituted %s page binding", async field => {
  const { delivery } = await fixture(); const altered = { ...delivery, ...(field === "tenant" ? { tenant_id: "other" } : field === "case" ? { case_id: "other" } : field === "event" ? { event_id: "evt_other" } : field === "change" ? { change: { ...delivery.change, change_id: "other" } } : {}) };
  requests(field === "duplicate" ? [delivery, delivery] : [altered]);
  await expect(webhookChangeDeliveries("", scope.tenant, "change-test", "case-test")).rejects.toThrow();
});
it.each(["history", "payload", "watch"])("rejects substituted %s before requesting delivery attempts", async field => {
  const { delivery, value, entry } = await fixture(); const fetch = requests({ entry, value });
  const bad = field === "history" ? { ...delivery, change: { ...delivery.change, history_sha256: "a".repeat(64) } } : field === "watch" ? { ...delivery, change: { ...delivery.change, watch_id: "other" } } : { ...delivery, payload_sha256: "a".repeat(64) };
  await expect(webhookChangeAttempts("", scope, bad)).rejects.toThrow(); expect(fetch).toHaveBeenCalledTimes(1);
});
it("limits delivery pages to read requests and closed queries", async () => {
  const fetch = requests([]);
  await privateCaseRequest("", "/v1/webhooks/changes/change-test/deliveries?limit=50&after=");
  await expect(privateCaseRequest("", "/v1/webhooks/changes/change-test/deliveries?revision=1")).rejects.toThrow("PRIVATE_QUERY_INVALID");
  await expect(privateCaseRequest("", "/v1/webhooks/changes/change-test/deliveries", {}, crypto.randomUUID())).rejects.toThrow("PRIVATE_PATH_INVALID");
  expect(fetch).toHaveBeenCalledTimes(1);
});
it("distinguishes permission absence from empty delivery evidence", () => {
  const html = renderToStaticMarkup(createElement(ChangeDeliveries, { token: "", scope, changeId: "change-test", caseId: "case-test", manager: false, onUnavailable() {} }));
  expect(html).toContain("Esto no indica que existan entregas");
  expect(html).not.toContain("No hay entregas");
});
