import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { canonicalHash } from "../src/opportunities";
import { initialContent } from "../src/workflows";
import { privateCaseRequest } from "../src/private-cases";
import { HomeUnfinishedContent, visibleRunLoad, type RunLoad } from "../src/components/HomeUnfinished";
import { OccurrenceContent, readRepeatedSelection } from "../src/components/RepeatedSelection";
import { readUnfinished, readOccurrence, readCaseReport, workSearch, reportSearch, type UnfinishedPage } from "../src/unfinished-work";
vi.mock("@tanstack/react-router", () => ({ Link: ({ children, to, search, params }: { children: string; to: string; search?: Record<string, string>; params?: Record<string, string> }) => createElement("a", { href: `${to.replace("$caseId", params?.caseId ?? "")}?${new URLSearchParams(search)}` }, children) }));
vi.mock("../src/components/RepeatedWorkWorkspace", () => ({ RepeatedWorkWorkspace: () => null }));
const scope = { tenant: "tenant-test", actor: "actor-test" };
const time = "2026-10-02T12:00:00Z";
const row = { kind: "batch" as const, resource_id: "batch-test", tenant_id: scope.tenant, title: "Retained batch", state: "queued" as const, created_at: time, updated_at: time, owner_id: null, owner_basis: "not_recorded" as const, version: 1 };
const page: UnfinishedPage = { items: [row], next_cursor: null, as_of: time, readable_kinds: ["batch"] };
const occurrence = { tenant_id: scope.tenant, dispatch_id: "dispatch-test", watch_id: "watch-test", case_id: "case-test", title: "Historic watch", state: "cancelled" as const, created_by: scope.actor, owner_id: scope.actor, due_at: time, created_at: time, completed_at: time, attempt: 1, lease_until: null, configuration_current: false, error_code: "WATCH_CONFIGURATION_CHANGED" };
const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });
beforeEach(() => { vi.stubGlobal("window", { location: { origin: "http://127.0.0.1:18080" } }); });
afterEach(() => { vi.unstubAllGlobals(); vi.restoreAllMocks(); });
it("keeps bounded server paging and rejects duplicate, tenant or category substitution", async () => {
  const fetcher = vi.fn(async () => json(page)); vi.stubGlobal("fetch", fetcher);
  await expect(readUnfinished("token", scope, "batch", "opaque-cursor", 1)).resolves.toEqual(page);
  const query = new URL(fetcher.mock.calls[0]![0] as unknown as string, window.location.origin).searchParams;
  expect(query.get("kind")).toBe("batch"); expect(query.get("cursor")).toBe("opaque-cursor"); expect(query.get("limit")).toBe("1");
  for (const bad of [{ ...page, items: [row, row] }, { ...page, items: [{ ...row, tenant_id: "other" }] }, { ...page, readable_kinds: ["investigation"] }]) {
    vi.stubGlobal("fetch", vi.fn(async () => json(bad)));
    await expect(readUnfinished("token", scope)).rejects.toThrow("RUN_PAGE_SCOPE");
  }
});
it("does not turn current auth failure into an empty page", async () => {
  vi.stubGlobal("fetch", vi.fn(async () => json({ error: { code: "PERMISSION_DENIED" } }, 403)));
  await expect(readUnfinished("token", scope)).rejects.toMatchObject({ status: 403 });
});
it("hides old rows synchronously on token, actor, filter, cursor and refresh changes", () => {
  const original = ["token-one", scope.tenant, scope.actor, "batch", "cursor", 0];
  const request = JSON.stringify(original), result = { request, load: { state: "ready", page } as RunLoad };
  expect(visibleRunLoad(result, request).state).toBe("ready");
  for (const index of [0, 1, 2, 3, 4, 5]) {
    const next = [...original]; next[index] = "changed";
    expect(visibleRunLoad(result, JSON.stringify(next))).toEqual({ state: "loading" });
  }
});
it("shows exact types and unknown ownership without totals or resumability promises", () => {
  const html = renderToStaticMarkup(createElement(HomeUnfinishedContent, { load: { state: "ready", page }, canRead: true, kind: "", first: true, onKind() {}, onRefresh() {}, onNext() {}, onFirst() {} }));
  expect(html).toContain("Responsable único no registrado"); expect(html).toContain("batch=batch-test"); expect(html).toContain("tenant=tenant-test"); expect(html).toContain("no inicia ni reanuda");
  const failed = renderToStaticMarkup(createElement(HomeUnfinishedContent, { load: { state: "failed" }, canRead: true, kind: "", first: true, onKind() {}, onRefresh() {}, onNext() {}, onFirst() {} }));
  expect(failed).not.toContain(row.title); expect(failed).toContain("No se pudo verificar");
});
it("validates closed deep selections without replacing malformed addresses with default data", () => {
  expect(workSearch({ tab: "batches", tenant: scope.tenant, batch: row.resource_id })).toMatchObject({ batch: row.resource_id });
  expect(workSearch({ tab: "changes" })).toEqual({ tab: "changes" });
  for (const raw of [{ tab: "batches", batch: "batch-test" }, { tab: "watches", tenant: scope.tenant, dispatch: "d" }, { tab: "batches", tenant: scope.tenant, batch: "b", watch: "w" }, { tab: "changes", tenant: scope.tenant, batch: "b" }]) expect(workSearch(raw)).toEqual({ invalid: true });
  expect(reportSearch({ report: "r" })).toEqual({ invalid: true });
  expect(reportSearch({ tenant: "t", report: "r" })).toEqual({ tenant: "t", report: "r" });
});
it("reads exact terminal watch occurrence and rejects another watch or tenant", async () => {
  vi.stubGlobal("fetch", vi.fn(async () => json(occurrence)));
  await expect(readOccurrence("token", scope.tenant, "watch-test", "dispatch-test")).resolves.toEqual(occurrence);
  await expect(readOccurrence("token", scope.tenant, "another-watch", "dispatch-test")).rejects.toThrow("RUN_SCOPE");
  await expect(readOccurrence("token", "other-tenant", "watch-test", "dispatch-test")).rejects.toThrow("RUN_SCOPE");
  const html = renderToStaticMarkup(createElement(OccurrenceContent, { value: occurrence }));
  expect(html).toContain("Cancelada"); expect(html).toContain("dispatch-test"); expect(html).toContain("configuración actual cambió"); expect(html).toContain("No reanudan esta ocurrencia histórica");
});
it("wrong tenant selection makes no request, and a late read cannot start occurrence lookup", async () => {
  const fetcher = vi.fn(); vi.stubGlobal("fetch", fetcher);
  const selection = { tab: "watches" as const, tenant: "other", watch: "watch-test", dispatch: "dispatch-test" };
  await expect(readRepeatedSelection("token", { tenant: scope.tenant, principal: scope.actor }, selection, () => true)).rejects.toThrow("RUN_SCOPE");
  expect(fetcher).not.toHaveBeenCalled();
  const watch = { watch_id: "watch-test", tenant_id: scope.tenant, version: 1, title: "Retained watch", case_id: "case-test", owner: scope.actor, policy_version: "v1", interval_hours: 1, freshness_hours: 2, enabled: true, next_due: time, last_attempt: null, last_success: null, last_error: null, source_revisions: {}, activity: "never_succeeded" };
  let settle!: (value: Response) => void, current = true;
  const late = vi.fn(() => new Promise<Response>(resolve => { settle = resolve; })); vi.stubGlobal("fetch", late);
  const pending = readRepeatedSelection("token", { tenant: scope.tenant, principal: scope.actor }, { ...selection, tenant: scope.tenant }, () => current);
  current = false; settle(json(watch));
  await expect(pending).rejects.toThrow("RUN_SCOPE_CHANGED"); expect(late).toHaveBeenCalledTimes(1);
});
it("binds report identity to exact authorized retained work and suppresses stale follow-up reads", async () => {
  const record = { case_id: "case-test", tenant_id: scope.tenant, kind: "relationship", revision: 2, title: "Retained report input", content: initialContent(scope.actor), evidence: [], updated_by: scope.actor, updated_at: time, decision_by: null, decision_at: null, previous_sha256: null, reopened_reason: null };
  const work = { ...record, sha256: await canonicalHash(record) };
  const result = { tenant_id: scope.tenant, case_id: "case-test", revision: 2, work_sha256: work.sha256, state: { tenant_id: scope.tenant, report_id: "report-test", version: 1, template_code: "case_workflow_v1", status: "running" } };
  const paths: string[] = [];
  vi.stubGlobal("fetch", vi.fn(async (url: string) => { paths.push(decodeURIComponent(url)); return json(paths.length % 2 ? result : work); }));
  await expect(readCaseReport("token", scope.tenant, "case-test", "report-test")).resolves.toMatchObject({ work });
  expect(paths[1]).toContain("revision=2");
  paths.length = 0;
  await expect(readCaseReport("token", scope.tenant, "case-test", "report-test", () => false)).rejects.toThrow("RUN_SCOPE_CHANGED");
  expect(paths).toHaveLength(1);
  vi.stubGlobal("fetch", vi.fn(async (url: string) => json(url.includes("reports") ? { ...result, work_sha256: "0".repeat(64) } : work)));
  await expect(readCaseReport("token", scope.tenant, "case-test", "report-test")).rejects.toThrow("RUN_REPORT_INTEGRITY");
});
it("keeps new routes read-only and rejects unknown or repeated query keys before transport", async () => {
  const fetcher = vi.fn(); vi.stubGlobal("fetch", fetcher);
  for (const path of ["/v1/unfinished-work?kind=batch&kind=watch", "/v1/unfinished-work?tenant=other", "/v1/watches/w/occurrences/d?state=running", "/v1/workflows/c/reports/r?revision=2"]) await expect(privateCaseRequest("token", path)).rejects.toThrow("PRIVATE_QUERY_INVALID");
  for (const path of ["/v1/unfinished-work", "/v1/watches/w/occurrences/d", "/v1/workflows/c/reports/r"]) await expect(privateCaseRequest("token", path, {}, "test-command")).rejects.toThrow("PRIVATE_PATH_INVALID");
  expect(fetcher).not.toHaveBeenCalled();
});
