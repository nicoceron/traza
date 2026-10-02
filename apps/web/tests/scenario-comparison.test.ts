import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import vectors from "./scenarios.fixture.json";
import difference from "./scenario-comparison.fixture.json";
import { canonicalHash } from "../src/opportunities";
import { scenarioFormValues, scenarioFromForm, scenarioRequestSchema } from "../src/scenarios";
import { compareRetainedScenarios, previewScenarioEdit, readSelectedScenario, reviseScenario, scenarioComparisonSchema, scenarioSearch, scenarioSelector, verifyScenarioComparison } from "../src/scenario-comparison";
import { initialContent, reconcileWork, validateWork, workPending } from "../src/workflows";
import { privateCaseRequest } from "../src/private-cases";
import { ScenarioResultView, ScenarioWorkspace } from "../src/components/ScenarioWorkspace";
import { ScenarioComparisonView } from "../src/components/RetainedScenarioWorkspace";

class Storage { values = new Map<string, string>(); getItem(key: string) { return this.values.get(key) ?? null; } setItem(key: string, value: string) { this.values.set(key, value); } removeItem(key: string) { this.values.delete(key); } }
const scope = { tenant: "test-tenant", actor: "test-actor" }, token = "isolated-test-token";
const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });
beforeEach(() => { vi.stubGlobal("window", { location: { origin: "http://127.0.0.1:18080" } }); vi.stubGlobal("sessionStorage", new Storage()); });
afterEach(() => { vi.unstubAllGlobals(); vi.restoreAllMocks(); });
async function fixture() {
  const evidence = { kind: "scenario", evidence_id: `scenario-${difference.baseline.sha256}`, source_identity: "scenario:paint", source_revision: difference.baseline.input_sha256, observed_at: "2026-10-02T12:00:00Z", complete: true, payload: difference.baseline, sha256: await canonicalHash(difference.baseline) };
  const record = { case_id: "test-case", tenant_id: scope.tenant, kind: "market", revision: 1, title: "Isolated", content: initialContent(scope.actor), evidence: [evidence], updated_by: scope.actor, updated_at: "2026-10-02T12:00:00Z", decision_by: null, decision_at: null, previous_sha256: null, reopened_reason: null };
  const work = await validateWork({ ...record, sha256: await canonicalHash(record) }, scope.tenant), selector = scenarioSelector(work);
  const raw = { schema_version: "retained-scenario-comparison/1", tenant_id: scope.tenant, principal_id: scope.actor, case_id: work.case_id, baseline: selector, candidate: null, difference };
  const comparison = scenarioComparisonSchema.parse({ ...raw, sha256: await canonicalHash(raw) });
  return { work, selector, comparison, request: scenarioRequestSchema.parse(difference.candidate.request) };
}
it("hydrates every supported retained form without changing decimals, references, taxes or sensitivity", () => {
  for (const vector of Object.values(vectors)) {
    const request = scenarioRequestSchema.parse(vector.request), form = new FormData();
    for (const [key, value] of Object.entries(scenarioFormValues(request))) for (const item of Array.isArray(value) ? value : [value]) form.append(key, item);
    expect(scenarioFromForm(form, request.template, request.template === "delivered_cost" ? request.costs.map(cost => ({ id: cost.cost_id, kind: cost.kind })) : [])).toEqual(request);
    const html = renderToStaticMarkup(createElement(ScenarioWorkspace, { initialRequest: request, calculate: async () => null }));
    expect(html).toContain('value="' + request.title + '"'); expect(html).toContain("Sin escenario calculado"); expect(html).not.toContain("Escenario guardado");
  }
});
it("all scenario result tables are named keyboard-focusable regions", () => {
  for (const vector of Object.values(vectors)) {
    const result = scenarioComparisonSchema.shape.difference.shape.baseline.parse(vector);
    const html = renderToStaticMarkup(createElement(ScenarioResultView, { result }));
    expect((html.match(/class="table-scroll"/g) ?? []).length).toBe((html.match(/tabindex="0" role="region" aria-label=/g) ?? []).length);
  }
});
it("verifies exact actor/baseline/candidate and never substitutes another retained scenario", async () => {
  const { work, selector, comparison, request } = await fixture();
  await expect(verifyScenarioComparison(comparison, scope, work, selector, request)).resolves.toEqual(comparison);
  for (const field of ["principal_id", "tenant_id", "case_id"] as const) {
    const { sha256: _, ...bad } = { ...comparison, [field]: "other" };
    await expect(verifyScenarioComparison({ ...bad, sha256: await canonicalHash(bad) }, scope, work, selector, request)).rejects.toThrow("SCOPE");
  }
  await expect(verifyScenarioComparison(comparison, scope, work, selector, { ...request, title: "Another requested scenario" })).rejects.toThrow("SCOPE");
  const html = renderToStaticMarkup(createElement(ScenarioComparisonView, { comparison })); expect(html).toContain("44 litres"); expect(html).toContain("no mide un cambio observado");
  const incompatible = structuredClone(comparison); incompatible.difference.comparable = false; incompatible.difference.delta = null; incompatible.difference.reasons = ["SCENARIO_UNIVERSE_DIFFERS"];
  const denied = renderToStaticMarkup(createElement(ScenarioComparisonView, { comparison: incompatible })); expect(denied).toContain("No se calcula una diferencia"); expect(denied).not.toContain("Diferencia calculada");
});
it("closed selections reject missing/extra context, wrong tenant performs zero reads", async () => {
  const { work, selector } = await fixture(); const selection = { ...selector, tenant: scope.tenant, case_id: work.case_id };
  expect(scenarioSearch(selection)).toEqual(selection); expect(scenarioSearch({ ...selection, extra: "x" })).toEqual({ invalid: true }); expect(scenarioSearch({ case_id: work.case_id })).toEqual({ invalid: true });
  const fetcher = vi.fn(); vi.stubGlobal("fetch", fetcher);
  await expect(readSelectedScenario(token, "other", selection, () => true)).rejects.toThrow("TENANT"); expect(fetcher).not.toHaveBeenCalled();
});
it("a stale retained read cannot initiate a comparison POST", async () => {
  const { work, selector } = await fixture(); let active = true, resolve!: (response: Response) => void;
  const fetcher = vi.fn(() => new Promise<Response>(done => { resolve = done; })); vi.stubGlobal("fetch", fetcher);
  const result = compareRetainedScenarios(token, scope, work, selector, 1, () => active); active = false; resolve(json(work));
  await expect(result).rejects.toThrow("SCOPE_CHANGED"); expect(fetcher).toHaveBeenCalledTimes(1);
});
it("a session swap during comparison hashing cannot admit a scenario write or marker", async () => {
  const { work, selector, comparison, request } = await fixture(); let active = true, resolve!: (buffer: ArrayBuffer) => void;
  const original = crypto.subtle.digest.bind(crypto.subtle); const digest = vi.spyOn(crypto.subtle, "digest").mockImplementationOnce(async (algorithm, data) => { const bytes = await original(algorithm, data); return new Promise(done => { resolve = () => done(bytes); }); });
  const fetcher = vi.fn(); vi.stubGlobal("fetch", fetcher);
  const pending = reviseScenario(token, scope, work, selector, request, comparison, () => active);
  await vi.waitFor(() => expect(resolve).toBeDefined()); active = false; resolve(new ArrayBuffer(0));
  await expect(pending).rejects.toThrow("SCOPE_CHANGED"); expect(fetcher).not.toHaveBeenCalled(); expect(workPending(scope)).toBeNull(); digest.mockRestore();
});
it("lost reply and revoked role retain the original command until exact authorized recovery", async () => {
  const { work, selector, comparison, request } = await fixture(); let denied = false;
  const fetcher = vi.fn(async () => { if (denied) return json({ error: { code: "PERMISSION_DENIED" } }, 403); throw new Error("Lost accepted reply"); }); vi.stubGlobal("fetch", fetcher);
  await expect(reviseScenario(token, scope, work, selector, request, comparison, () => true)).rejects.toThrow("Lost accepted");
  const marker = workPending(scope); expect(marker).not.toBeNull(); denied = true;
  await expect(reviseScenario(token, scope, work, selector, request, comparison, () => true)).rejects.toThrow("PERMISSION_DENIED"); expect(workPending(scope)).toEqual(marker);
  vi.stubGlobal("fetch", vi.fn(async () => json(work))); await expect(reconcileWork(token, scope)).resolves.toEqual(work); expect(workPending(scope)).toBeNull();
});
it("scenario correction refusals clear only after exact authorized absence, and routes are closed POSTs", async () => {
  const { work, selector, comparison, request } = await fixture();
  vi.stubGlobal("fetch", vi.fn(async (_url, init) => init.method === "POST" ? json({ error: { code: "SCENARIO_PREVIEW_CHANGED" } }, 409) : json({ error: { code: "WORK_OPERATION_NOT_FOUND" } }, 404)));
  await expect(reviseScenario(token, scope, work, selector, request, comparison, () => true)).rejects.toThrow("PREVIEW_CHANGED"); expect(workPending(scope)).toBeNull();
  const fetcher = vi.fn(); vi.stubGlobal("fetch", fetcher);
  await expect(privateCaseRequest(token, "/v1/workflows/case/scenario-preview")).rejects.toThrow("QUERY");
  await expect(privateCaseRequest(token, "/v1/workflows/case/scenario-preview?revision=1", {})).rejects.toThrow("QUERY"); expect(fetcher).not.toHaveBeenCalled();
});

it("preview and retained comparison forward normal idempotency headers through the private boundary", async () => {
  const { work, selector, comparison, request } = await fixture();
  const fetcher = vi.fn(async (_url, init) => {
    expect(init.headers["Idempotency-Key"]).toMatch(/^[a-f0-9-]{36}$/);
    expect(init.method).toBe("POST");
    return json(comparison);
  }); vi.stubGlobal("fetch", fetcher);
  await expect(previewScenarioEdit(token, scope, work, selector, request, new AbortController().signal, () => true)).resolves.toEqual(comparison);
  const {sha256: _, ...raw} = {...comparison, candidate: selector, difference: {...comparison.difference, candidate: comparison.difference.baseline, delta: "0", changed_fields: [], review_input_keys: []}};
  const retained = {...raw, sha256: await canonicalHash(raw)};
  fetcher.mockImplementation(async (_url, init) => init.method === "GET" ? json(work) : json(retained));
  await expect(compareRetainedScenarios(token, scope, work, selector, 1, () => true)).resolves.toEqual(retained);
  expect(fetcher.mock.calls[2]?.[1].headers["Idempotency-Key"]).toMatch(/^[a-f0-9-]{36}$/);
});

it("does not trust a rehashed outer comparison over altered retained result bytes", async () => {
  const {work, selector, comparison, request} = await fixture();
  const alteredBaseline = structuredClone(comparison);
  alteredBaseline.difference.baseline.result = "999";
  const {sha256: _baseline, ...baselineBody} = alteredBaseline;
  await expect(verifyScenarioComparison({...baselineBody, sha256: await canonicalHash(baselineBody)}, scope, work, selector, request)).rejects.toThrow();
  const alteredCandidate = structuredClone(comparison.difference.baseline);
  alteredCandidate.result = "999";
  const {sha256: _candidate, ...candidateBody} = alteredCandidate;
  alteredCandidate.sha256 = await canonicalHash(candidateBody);
  const {sha256: _outer, ...outer} = {...comparison, candidate: selector, difference: {...comparison.difference, candidate: alteredCandidate}};
  await expect(verifyScenarioComparison({...outer, sha256: await canonicalHash(outer)}, scope, work, selector, {work, selector})).rejects.toThrow("COMPARISON_SCOPE");
});
