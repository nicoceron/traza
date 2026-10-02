import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import fixture from "./investigations.fixture.json";
import { HomeInvestigationContent, type HomeInvestigationLoad } from "../src/components/HomeInvestigations";
import { InvestigationRunView } from "../src/components/InvestigationRunView";
import { investigationAccessFailure, investigationLink, investigationRetry, listInvestigations, readInvestigationRun, type CapabilityCatalog, type Investigation } from "../src/investigations";
import { PrivateRequestError } from "../src/private-cases";

vi.mock("@tanstack/react-router", () => ({ Link: ({ children, search }: { children: unknown; search: unknown }) => createElement("a", { href: `/investigations?${new URLSearchParams(search as Record<string, string>)}` }, children as string) }));
vi.mock("../src/components/InvestigationEvidence", () => ({ InvestigationEvidence: () => "private evidence content" }));
const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });
const summary = { run_id: fixture.run.run_id, plan_version: 1, state: "cancelled" as const, created_by: "actor-one", created_at: fixture.run.created_at, updated_at: fixture.run.updated_at };
const item = { investigation_id: fixture.investigation.investigation_id, title: "Private saved investigation", created_by: "actor-one", created_at: fixture.investigation.created_at, latest_plan_version: 1, latest_run: summary };
const render = (load: HomeInvestigationLoad, canRead = true, first = true) => renderToStaticMarkup(createElement(HomeInvestigationContent, { load, canRead, first, onRefresh() {}, onNext() {}, onFirst() {} }));
beforeEach(() => { vi.stubGlobal("window", { location: { origin: "https://app.example.test" } }); });
afterEach(() => { vi.restoreAllMocks(); vi.unstubAllGlobals(); });

it("shows persisted execution state and stable opaque links without promising a global queue", () => {
  const html = render({ state: "ready", page: { items: [item], next_cursor: "next-page" } });
  expect(html).toContain("Cancelada"); expect(html).toContain("actualizada");
  expect(html).toContain("no es una cola global"); expect(html).toContain("Siguientes investigaciones");
  expect(html).toContain("run=run_fixture"); expect(html).not.toContain("Reanudar ahora");
  expect(investigationLink(item.investigation_id, summary.run_id).search).toEqual({ q: "", tab: "investigation", investigation: item.investigation_id, run: summary.run_id });
  expect(() => investigationLink("bad/id")).toThrow();
});
it("distinguishes an approved unexecuted plan from a completed run", () => {
  const html = render({ state: "ready", page: { items: [{ ...item, latest_run: null }], next_cursor: null } });
  expect(html).toContain("Plan sin ejecutar"); expect(html).not.toContain("run="); expect(html).not.toContain("Completada");
});
it("keeps loading, unavailable, empty, later-page empty and permission states truthful", () => {
  expect(render({ state: "loading" })).toContain("Consultando investigaciones guardadas");
  expect(render({ state: "failed" })).toContain("esto no significa que no haya trabajo guardado");
  expect(render({ state: "ready", page: { items: [], next_cursor: null } })).toContain("No hay investigaciones guardadas accesibles");
  expect(render({ state: "ready", page: { items: [], next_cursor: null } }, true, false)).toContain("No hay más investigaciones accesibles en esta página");
  expect(render({ state: "ready", page: { items: [item], next_cursor: null } }, false)).not.toContain(item.title);
});
it("uses a finite five-item authorized page and forwards only the opaque cursor", async () => {
  const calls: string[] = [];
  vi.stubGlobal("fetch", vi.fn(async (url: string) => { calls.push(url); return json({ items: [item], next_cursor: "opaque" }); }));
  await expect(listInvestigations("test-token", "cursor-one", 5)).resolves.toMatchObject({ next_cursor: "opaque" });
  const query = new URL(calls[0]!, "https://test.invalid").searchParams;
  expect(query.get("limit")).toBe("5"); expect(query.get("cursor")).toBe("cursor-one");
  await expect(listInvestigations("test-token", null, 0)).rejects.toThrow("PAGE_LIMIT");
  expect(calls).toHaveLength(1);
  vi.stubGlobal("fetch", vi.fn(async () => json({ items: [item, item], next_cursor: null })));
  await expect(listInvestigations("test-token", null, 5)).rejects.toThrow("PAGE_INVALID");
});
it.each([401, 403, 404])("does not convert revoked or missing access %s to empty or retry cached data", async status => {
  const failure = new PrivateRequestError("ACCESS_GONE", status);
  expect(investigationAccessFailure(failure)).toBe(true); expect(investigationRetry(0, failure)).toBe(false);
  vi.stubGlobal("fetch", vi.fn(async () => json({ error: { code: "ACCESS_GONE" } }, status)));
  await expect(listInvestigations("test-token", null, 5)).rejects.toMatchObject({ status });
});
it("reopens a run only under its exact investigation and approved plan", async () => {
  const investigation = fixture.investigation as Investigation;
  vi.stubGlobal("fetch", vi.fn(async () => json(fixture.run)));
  await expect(readInvestigationRun("test-token", "tenant-test", "run_fixture", investigation)).resolves.toMatchObject({ run_id: "run_fixture" });
  vi.stubGlobal("fetch", vi.fn(async () => json({ ...fixture.run, investigation_id: "another" })));
  await expect(readInvestigationRun("test-token", "tenant-test", "run_fixture", investigation)).rejects.toThrow("SCOPE");
  vi.stubGlobal("fetch", vi.fn(async () => json({ ...fixture.run, plan_sha256: "0".repeat(64) })));
  await expect(readInvestigationRun("test-token", "tenant-test", "run_fixture", investigation)).rejects.toThrow("INTEGRITY");
});
it("a new session cannot render another session's cached run; authorization failure hides old state", () => {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const key = ["investigation-run", "session-old", "tenant-test", "run_fixture"];
  client.setQueryData(key, fixture.run);
  const props = { queryScope: "session-new", token: "test-token", tenant: "tenant-test", canRun: false, investigation: fixture.investigation as Investigation, runId: "run_fixture", catalog: { relation_types: [] } as unknown as CapabilityCatalog, busy: false, command: async () => undefined, onStateChange() {}, onUnavailable() {} };
  const view = () => renderToStaticMarkup(createElement(QueryClientProvider, { client }, createElement(InvestigationRunView, props)));
  expect(view()).toContain("Leyendo el estado persistido"); expect(view()).not.toContain("private evidence content");
  props.queryScope = "session-old";
  client.getQueryCache().find({ queryKey: key })!.setState({ status: "error", error: new PrivateRequestError("ACCESS_GONE", 403) });
  expect(view()).not.toContain("Ejecución · plan"); expect(view()).not.toContain("private evidence content");
  client.clear();
});

it("reopens an older run against its retained plan version after a newer plan exists", async () => {
  const current = structuredClone(fixture.investigation) as Investigation;
  current.plan.version = 2; current.plan.sha256 = "2".repeat(64); current.latest_plan_version = 2;
  const paths: string[] = [];
  vi.stubGlobal("fetch", vi.fn(async (url: string) => { paths.push(decodeURIComponent(url)); return json(paths.length === 1 ? fixture.run : fixture.investigation); }));
  await expect(readInvestigationRun("test-token", "tenant-test", "run_fixture", current)).resolves.toMatchObject({ plan_version: 1, plan_sha256: fixture.run.plan_sha256 });
  expect(paths[1]).toContain("version=1");
});
