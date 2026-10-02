import { beforeEach, expect, it, vi } from "vitest";
import { webcrypto } from "node:crypto";
import raw from "../../../fixtures/geography/city-brief.json";
import { cityBriefReview, cityBriefSelector, previewCityBrief, saveCityBrief, validateCityBrief } from "../src/geo-briefs";
import { canonicalHash } from "../src/opportunities";
import { initialContent, reconcileWork, workPending } from "../src/workflows";

const scope = { tenant: "test-tenant", actor: "test-actor" };
beforeEach(() => {
  vi.stubGlobal("crypto", webcrypto); vi.stubGlobal("window", { location: { origin: "https://app.example.test" } });
  const storage = new Map<string, string>(); vi.stubGlobal("sessionStorage", { getItem: (k: string) => storage.get(k) ?? null, setItem: (k: string, v: string) => storage.set(k, v), removeItem: (k: string) => storage.delete(k) });
});
it("verifies actual retained P14 bytes and keeps absent data separate from zero", async () => {
  const brief = await validateCityBrief(raw, scope);
  expect(brief.comparison.find(row => row.name === "persons")).toMatchObject({ left: "120.0", right: "300.0", difference: "180.0", unit: "personas", status: "comparable" });
  expect(cityBriefSelector(JSON.parse(brief.snapshots[0]!.selection_json), "Lugar A")).toEqual(brief.request.selections[0]);
  await expect(validateCityBrief(raw, { ...scope, actor: "other" })).rejects.toThrow("GEO_BRIEF_INTEGRITY_INVALID");
  await expect(validateCityBrief(raw, scope, { ...brief.request, question: "Different intent" })).rejects.toThrow("GEO_BRIEF_INTEGRITY_INVALID");
  const tampered = structuredClone(raw); tampered.snapshots[0]!.selection_json = tampered.snapshots[0]!.selection_json.replace('120.0', '999.0');
  const { sha256: _, ...body } = tampered; tampered.sha256 = await canonicalHash(body);
  await expect(validateCityBrief(tampered, scope)).rejects.toThrow("GEO_BRIEF_BINDING_INVALID");
});
it("suppresses a late preview after selection or current session changes", async () => {
  const brief = await validateCityBrief(raw, scope); let current = true;
  let release!: (response: Response) => void;
  vi.stubGlobal("fetch", vi.fn(() => new Promise<Response>(resolve => { release = resolve; })));
  const pending = previewCityBrief("isolated", scope, brief.request, () => current);
  current = false; release(Response.json(raw));
  await expect(pending).rejects.toThrow("WORK_SCOPE_CHANGED");
});
it("never posts a save if authority changes during verification", async () => {
  const brief = await validateCityBrief(raw, scope); let current = true;
  const fetch = vi.fn(); vi.stubGlobal("fetch", fetch);
  const pending = saveCityBrief("isolated", scope, brief, () => current); current = false;
  await expect(pending).rejects.toThrow("WORK_SCOPE_CHANGED"); expect(fetch).not.toHaveBeenCalled(); expect(workPending(scope)).toBeNull();
});
it("recovers an uncertain case save by the original operation and exact revision", async () => {
  const brief = await validateCityBrief(raw, scope);
  const content = initialContent(scope.actor); content.scope.question = brief.request.question; content.scope.geography = "Bogotá";
  const evidence = { evidence_id: `geo-brief-${brief.sha256}`, kind: "market", source_identity: "geo:city-brief/1", source_revision: brief.sha256, observed_at: "2026-10-02T12:00:00Z", complete: true, payload: brief, sha256: await canonicalHash(brief) };
  const value = { case_id: "isolated-city-case", tenant_id: scope.tenant, kind: "market", revision: 1, title: brief.request.title, content, evidence: [evidence], updated_by: scope.actor, updated_at: "2026-10-02T12:00:00Z", decision_by: null, decision_at: null, previous_sha256: null, reopened_reason: null };
  const work = { ...value, sha256: await canonicalHash(value) };
  const fetch = vi.fn(async (_url: string, init: RequestInit) => { if (init.method === "POST") throw new Error("lost accepted reply"); return Response.json(work); }); vi.stubGlobal("fetch", fetch);
  await expect(saveCityBrief("isolated", scope, brief, () => true)).rejects.toThrow();
  const marker = workPending(scope)!; expect(marker).not.toBeNull();
  const reopened = await reconcileWork("isolated", scope); expect(reopened.sha256).toBe(work.sha256);
  expect(String(fetch.mock.calls[1]![0])).toContain(encodeURIComponent(`/v1/workflow-operations/${marker.key}`));
  expect(String(fetch.mock.calls[2]![0])).toContain("revision=1"); expect(workPending(scope)).toBeNull();
});

it.each([true, false])("retired pre-admission source clears only after authorized operation absence: %s", async authorized => {
  const brief = await validateCityBrief(raw, scope);
  const fetch = vi.fn(async (_url: string, init: RequestInit) => init.method === "POST" ? Response.json({ error: { code: "GEO_REVISION_UNAVAILABLE", message: "Retired" } }, { status: 404 }) : Response.json({ error: { code: authorized ? "WORK_OPERATION_NOT_FOUND" : "PERMISSION_DENIED", message: "No current receipt" } }, { status: authorized ? 404 : 403 })); vi.stubGlobal("fetch", fetch);
  await expect(saveCityBrief("isolated", scope, brief, () => true)).rejects.toThrow("GEO_REVISION_UNAVAILABLE");
  expect(Boolean(workPending(scope))).toBe(!authorized); expect(fetch).toHaveBeenCalledTimes(2);
});

it.each(["PERMISSION_DENIED", "CAPABILITY_WITHDRAWN"])("a fresh %s refusal cannot leave a reviewed preview or saved link current", async code => {
  vi.stubGlobal("fetch", vi.fn(async () => Response.json(raw)));
  const brief = await previewCityBrief("isolated", scope, raw.request, () => true);
  const initial = { preview: null, savedCase: "old-case" };
  let state = cityBriefReview(initial, { type: "preview", key: "current-selection", brief });
  expect(state.preview?.brief.sha256).toBe(brief.sha256);
  // This is the panel's synchronous admission transition, before any async I/O.
  state = cityBriefReview(state, { type: "verify" });
  expect(state).toEqual({ preview: null, savedCase: "" });
  vi.stubGlobal("fetch", vi.fn(async () => Response.json({ error: { code, message: "Current access refused" } }, { status: code === "PERMISSION_DENIED" ? 403 : 503 })));
  await expect(saveCityBrief("isolated", scope, brief, () => true)).rejects.toThrow(code);
  expect(state).toEqual({ preview: null, savedCase: "" });
  const marker = workPending(scope);
  expect(marker).not.toBeNull();
  await expect(reconcileWork("isolated", scope)).rejects.toThrow(code);
  expect(workPending(scope)).toEqual(marker);
});
