import { beforeEach, expect, it, vi } from "vitest";
import { webcrypto } from "node:crypto";
import raw from "../../../fixtures/geography/department-brief.json";
import { departmentBriefSelector, previewDepartmentBrief, saveDepartmentBrief, validateDepartmentBrief } from "../src/territory-briefs";
import { canonicalHash } from "../src/opportunities";
import { initialContent, reconcileWork, workPending } from "../src/workflows";
import { parseDecisionResult } from "../src/decision-read";

const scope = { tenant: "test-tenant", actor: "test-actor" };
beforeEach(() => {
  vi.stubGlobal("crypto", webcrypto); vi.stubGlobal("window", { location: { origin: "https://app.example.test" } });
  const storage = new Map<string, string>(); vi.stubGlobal("sessionStorage", { getItem: (k: string) => storage.get(k) ?? null, setItem: (k: string, v: string) => storage.set(k, v), removeItem: (k: string) => storage.delete(k) });
});
it("verifies actual retained P03 result bytes and refuses unbound legacy reads", async () => {
  const brief = await validateDepartmentBrief(raw, scope);
  expect(brief.rows[0]).toMatchObject({ left: "30.0", right: "30.0", difference: "0.0", unit: "toneladas" });
  const record = JSON.parse(brief.snapshots[0]!.result_json);
  const legacy = parseDecisionResult({ ...record, served_at: record.created_at, cache_status: "reused", upstream_error: null });
  expect(() => departmentBriefSelector(legacy, "Territorio A")).toThrow();
  expect(departmentBriefSelector({ ...legacy, retained_result_sha256: brief.request.selections[0]!.retained_result_sha256 }, "Territorio A")).toEqual(brief.request.selections[0]);
  await expect(validateDepartmentBrief(raw, { ...scope, actor: "other" })).rejects.toThrow("TERRITORY_BRIEF_INTEGRITY_INVALID");
  await expect(validateDepartmentBrief(raw, scope, { ...brief.request, period: 2023 })).rejects.toThrow("TERRITORY_BRIEF_INTEGRITY_INVALID");
  const corrupted = structuredClone(raw); corrupted.snapshots[0]!.result_json = corrupted.snapshots[0]!.result_json.replace('30.0', '999.0');
  const { sha256: _, ...body } = corrupted; corrupted.sha256 = await canonicalHash(body);
  await expect(validateDepartmentBrief(corrupted, scope)).rejects.toThrow("TERRITORY_BRIEF_BINDING_INVALID");
});
it("suppresses a late preview after scope changes and a token change during save verification", async () => {
  const brief = await validateDepartmentBrief(raw, scope); let current = true;
  let release!: (response: Response) => void;
  const fetch = vi.fn(() => new Promise<Response>(resolve => { release = resolve; })); vi.stubGlobal("fetch", fetch);
  const pending = previewDepartmentBrief("old", scope, brief.request, () => current); current = false; release(Response.json(raw));
  await expect(pending).rejects.toThrow("WORK_SCOPE_CHANGED");
  current = true; fetch.mockClear(); const save = saveDepartmentBrief("old", scope, brief, () => current); current = false;
  await expect(save).rejects.toThrow("WORK_SCOPE_CHANGED"); expect(fetch).not.toHaveBeenCalled(); expect(workPending(scope)).toBeNull();
});
it("recovers lost acceptance with the original operation and exact saved revision", async () => {
  const brief = await validateDepartmentBrief(raw, scope), content = initialContent(scope.actor);
  content.scope.question = brief.request.question;
  const value = { case_id: "isolated-department-case", tenant_id: scope.tenant, kind: "market", revision: 1, title: brief.request.title, content, evidence: [{ evidence_id: `territory-brief-${brief.sha256}`, kind: "market", source_identity: "decision:department-brief/1", source_revision: brief.sha256, observed_at: "2026-10-02T12:00:00Z", complete: true, payload: brief, sha256: await canonicalHash(brief) }], updated_by: scope.actor, updated_at: "2026-10-02T12:00:00Z", decision_by: null, decision_at: null, previous_sha256: null, reopened_reason: null };
  const work = { ...value, sha256: await canonicalHash(value) };
  const fetch = vi.fn(async (_url: string, init: RequestInit) => { if (init.method === "POST") throw new Error("lost response"); return Response.json(work); }); vi.stubGlobal("fetch", fetch);
  await expect(saveDepartmentBrief("isolated", scope, brief, () => true)).rejects.toThrow(); const marker = workPending(scope)!;
  expect((await reconcileWork("isolated", scope)).sha256).toBe(work.sha256);
  expect(String(fetch.mock.calls[1]![0])).toContain(encodeURIComponent(`/v1/workflow-operations/${marker.key}`)); expect(String(fetch.mock.calls[2]![0])).toContain("revision=1"); expect(workPending(scope)).toBeNull();
});
it.each([true, false])("missing retained object clears only after authorized operation absence: %s", async absent => {
  const brief = await validateDepartmentBrief(raw, scope);
  vi.stubGlobal("fetch", vi.fn(async (_url: string, init: RequestInit) => init.method === "POST" ? Response.json({ error: { code: "DECISION_RESULT_UNAVAILABLE", message: "Missing retained object" } }, { status: 404 }) : Response.json({ error: { code: absent ? "WORK_OPERATION_NOT_FOUND" : "PERMISSION_DENIED", message: "No current receipt" } }, { status: absent ? 404 : 403 })));
  await expect(saveDepartmentBrief("isolated", scope, brief, () => true)).rejects.toThrow("DECISION_RESULT_UNAVAILABLE"); expect(Boolean(workPending(scope))).toBe(!absent);
});
