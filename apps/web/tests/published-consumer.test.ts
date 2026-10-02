import { beforeEach, expect, it, vi } from "vitest";
import { createHash, webcrypto } from "node:crypto";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import fixture from "../../../fixtures/surveys/published-consumer-cells.json";
import {
  catalogQuerySchema, previewPublishedBrief, publishedRecord, publishedRequestSchema,
  readPublishedCatalog, savePublishedBrief, validatePublishedBrief, validatePublishedCell, publishedLimitations,
} from "../src/published-consumer";
import { PublishedBriefDetails } from "../src/components/PublishedConsumerBrief";
import { canonicalHash } from "../src/opportunities";
import { initialContent, reconcileWork, workPending } from "../src/workflows";

const scope = { tenant: "test-tenant", actor: "test-actor" };
beforeEach(() => {
  vi.stubGlobal("crypto", webcrypto);
  vi.stubGlobal("window", { location: { origin: "https://app.example.test" } });
  const storage = new Map<string, string>();
  vi.stubGlobal("sessionStorage", { getItem: (key: string) => storage.get(key) ?? null, setItem: (key: string, value: string) => storage.set(key, value), removeItem: (key: string) => storage.delete(key) });
});

async function sourceBrief() {
  const cells = [];
  for (const row_json of fixture.cells_json) {
    const raw = JSON.parse(row_json);
    cells.push({ row_json, selection: {
      indicator_id: raw.indicator_id, row_sha256: createHash("sha256").update(row_json).digest("hex"),
      question_id: await canonicalHash([raw.family, raw.source_url, raw.source_sha256, raw.source_locator.sheet ?? raw.source_locator.worksheet, raw.question ?? raw.label]),
      period: raw.period,
      domain_id: await canonicalHash({ geography: raw.geography, geographic_scope: raw.geographic_scope ?? null }),
      cohort_id: await canonicalHash({ cohort: raw.cohort, population: raw.population, denominator: raw.denominator ? { kind: raw.denominator.kind, label: raw.denominator.label, unit: raw.denominator.unit } : null, unit: raw.unit }),
    } });
  }
  const request = { title: "Publicaciones retenidas", question: "Contexto de consumo", registry_revision: "a".repeat(64), cells: cells.map(cell => cell.selection) };
  const value = { schema_version: "published-consumer-brief/1" as const, tenant_id: scope.tenant, principal_id: scope.actor, request,
    snapshot: { registry_revision: request.registry_revision, source_revisions: fixture.inputs, cells },
    limitations: publishedLimitations };
  return { ...value, sha256: await canonicalHash(value) };
}

it("retains original cells across all nine families and renders their meaning separately", async () => {
  const value = await sourceBrief();
  const brief = await validatePublishedBrief(value, scope);
  expect(new Set(brief.snapshot.cells.map(cell => publishedRecord(cell).family)).size).toBe(9);
  expect(brief.snapshot.cells.map(cell => cell.row_json)).toEqual(fixture.cells_json);
  const html = renderToStaticMarkup(createElement(PublishedBriefDetails, { brief }));
  expect(html).toContain("No constituye una comparación");
  expect(html).toContain("minutos por participante");
  expect(html).toContain("miles de COP por hogar adquirente");
  expect(html).toContain("Cantidad del denominador no publicada");
  expect(html).toContain("sin estudio ANDA verificado");
  expect(html).toContain("No verificado; no se supone 95");
});

it.each(["row_sha256", "question_id", "domain_id", "cohort_id"])("refuses altered exact %s binding", async key => {
  const value = await sourceBrief();
  const cell = structuredClone(value.snapshot.cells[0]!);
  (cell.selection as Record<string, string>)[key] = "0".repeat(64);
  await expect(validatePublishedCell(cell)).rejects.toThrow();
});

it("rejects a rehashed returned cell that differs from the selected request", async () => {
  const value = await sourceBrief(), expected = structuredClone(value.request);
  value.snapshot.cells.pop(); value.request.cells.pop();
  const { sha256: _, ...body } = value; value.sha256 = await canonicalHash(body);
  await expect(validatePublishedBrief(value, scope, expected)).rejects.toThrow();
  await expect(validatePublishedBrief(value, { ...scope, tenant: "foreign" })).rejects.toThrow();
  expect(publishedRequestSchema.safeParse({ ...expected, cells: [...expected.cells, ...expected.cells] }).success).toBe(false);
});

it("rejects late previews and prevents a save after session replacement during hashing", async () => {
  const value = await sourceBrief(); let current = true;
  let release!: (value: Response) => void;
  vi.stubGlobal("fetch", vi.fn(() => new Promise<Response>(resolve => { release = resolve; })));
  const pending = previewPublishedBrief("isolated", scope, value.request, () => current);
  current = false; release(Response.json(value));
  await expect(pending).rejects.toThrow("PUBLISHED_REQUEST_SUPERSEDED");
  current = true; const fetch = vi.fn(); vi.stubGlobal("fetch", fetch);
  const saving = savePublishedBrief("isolated", scope, value, () => current); current = false;
  await expect(saving).rejects.toThrow(); expect(fetch).not.toHaveBeenCalled(); expect(workPending(scope)).toBeNull();
});

it.each([401, 403, 503])("retains an uncertain save after current %s refusal", async status => {
  const value = await sourceBrief();
  vi.stubGlobal("fetch", vi.fn(async () => { throw new Error("accepted reply lost"); }));
  await expect(savePublishedBrief("isolated", scope, value, () => true)).rejects.toThrow();
  const marker = workPending(scope); expect(marker).not.toBeNull();
  vi.stubGlobal("fetch", vi.fn(async () => Response.json({ error: { code: "PERMISSION_DENIED", message: "Current refusal" } }, { status })));
  await expect(reconcileWork("isolated", scope)).rejects.toThrow(); expect(workPending(scope)).toEqual(marker);
});

it("reconciles the exact accepted case with no catalog or source reread", async () => {
  const brief = await sourceBrief(), content = initialContent(scope.actor);
  const evidence = { evidence_id: "published-test", kind: "survey", source_identity: "dane:published-consumer-brief/1", source_revision: brief.sha256, observed_at: "2026-10-02T12:00:00Z", complete: true, payload: brief, sha256: await canonicalHash(brief) };
  const value = { case_id: "published-case", tenant_id: scope.tenant, kind: "market", revision: 1, title: brief.request.title, content, evidence: [evidence], updated_by: scope.actor, updated_at: "2026-10-02T12:00:00Z", decision_by: null, decision_at: null, previous_sha256: null, reopened_reason: null };
  const work = { ...value, sha256: await canonicalHash(value) };
  const fetch = vi.fn(async (_url: string, init: RequestInit) => { if (init.method === "POST") throw new Error("lost accepted reply"); return Response.json(work); });
  vi.stubGlobal("fetch", fetch);
  await expect(savePublishedBrief("isolated", scope, brief, () => true)).rejects.toThrow();
  expect((await reconcileWork("isolated", scope)).sha256).toBe(work.sha256);
  expect(fetch).toHaveBeenCalledTimes(3);
  expect(String(fetch.mock.calls[2]![0])).toContain("revision=1"); expect(workPending(scope)).toBeNull();
});

it("catalog response must bind the exact selected query, even when rehashed", async () => {
  const source = await sourceBrief();
  const request = catalogQuerySchema.parse({ family: "ECC" });
  const value = { schema_version: "published-consumer-catalog/1", request: { ...request, family: "ENUT" }, registry_revision: source.request.registry_revision, source_revisions: fixture.inputs,
    families: ["ECC", "ENUT", "ENLEC", "ENPH", "ENTIC Hogares", "ECV", "EGIT", "EMICRON", "Multipurpose"].map(family => ({ family, count: 1 })), questions: [], periods: [], domains: [], cohorts: [], items: [], total: 0, status: "no_matching_estimates", limitations: [] };
  vi.stubGlobal("fetch", vi.fn(async () => Response.json({ ...value, sha256: await canonicalHash(value) })));
  await expect(readPublishedCatalog("isolated", request, () => true)).rejects.toThrow("PUBLISHED_CATALOG_BINDING_INVALID");
});
