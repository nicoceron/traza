import { beforeEach, expect, it, vi } from "vitest";
import { webcrypto } from "node:crypto";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import raw from "../../../fixtures/surveys/enut-care-comparable.json";
import expanded from "../../../fixtures/surveys/enut-care-eight-regions.json";
import { consumerCareRecords, previewConsumerCareBrief, saveConsumerCareBrief, validateConsumerCareBrief } from "../src/consumer-briefs";
import { ConsumerCareDetails } from "../src/components/ConsumerCareBrief";
import { canonicalHash } from "../src/opportunities";
import { initialContent, reconcileWork, workPending } from "../src/workflows";

const scope = { tenant: "test-tenant", actor: "test-actor" };
beforeEach(() => {
  vi.stubGlobal("crypto", webcrypto); vi.stubGlobal("window", { location: { origin: "https://app.example.test" } });
  const storage = new Map<string, string>(); vi.stubGlobal("sessionStorage", { getItem: (k: string) => storage.get(k) ?? null, setItem: (k: string, v: string) => storage.set(k, v), removeItem: (k: string) => storage.delete(k) });
});

it("keeps exact ENUT annexes, unknown participants and original participant hh:mm separate", async () => {
  const brief = await validateConsumerCareBrief(raw, scope), other = await validateConsumerCareBrief(expanded, scope);
  expect(consumerCareRecords(brief).map(row => row.value)).toEqual([10.2, 7.9, 12.4, 97, 89, 102]);
  expect(consumerCareRecords(other)[0]!.denominator.published_value).toBe(45274.338);
  const html = renderToStaticMarkup(createElement(ConsumerCareDetails, { brief }));
  expect(html).toContain("1:37 hh:mm"); expect(html).toContain("97 minutos por participante y día");
  expect(html).toContain("Número de participantes no publicado; no calculado");
  expect(html).toContain("Intervalo publicado del 95%"); expect(html).toContain(brief.annex_label);
  expect(html).not.toContain("97 %");
  await expect(validateConsumerCareBrief(raw, { ...scope, tenant: "other" })).rejects.toThrow("CONSUMER_BRIEF_INTEGRITY_INVALID");
  await expect(validateConsumerCareBrief(raw, scope, { ...brief.request, annex: other.request.annex })).rejects.toThrow("CONSUMER_BRIEF_INTEGRITY_INVALID");
});

it("rejects altered cell bytes even if the enclosing preview was rehashed", async () => {
  const value = structuredClone(raw); value.snapshot.cells_json[0] = value.snapshot.cells_json[0]!.replace('10.2', '10.3');
  const { sha256: _, ...body } = value; value.sha256 = await canonicalHash(body);
  await expect(validateConsumerCareBrief(value, scope)).rejects.toThrow("CONSUMER_BRIEF_INTEGRITY_INVALID");
});

it.each(["denominator", "scope", "duration", "coverage"])("rejects a rehashed inconsistent %s", async change => {
  const value = structuredClone(raw), rows = value.snapshot.cells_json;
  if (change === "coverage") rows.pop();
  else {
    const row = JSON.parse(rows[3]!);
    if (change === "denominator") row.denominator.published_value = 100;
    if (change === "scope") row.geographic_scope = "eight_regions_2024_2025";
    if (change === "duration") row.published_value = "1:38";
    rows[3] = JSON.stringify(row);
  }
  value.snapshot.cells_sha256 = await canonicalHash(rows);
  const { sha256: _, ...body } = value; value.sha256 = await canonicalHash(body);
  await expect(validateConsumerCareBrief(value, scope)).rejects.toThrow();
});

it("rejects late previews and never admits a save after the current session changes", async () => {
  const brief = await validateConsumerCareBrief(raw, scope); let current = true;
  let release!: (response: Response) => void;
  vi.stubGlobal("fetch", vi.fn(() => new Promise<Response>(resolve => { release = resolve; })));
  const pending = previewConsumerCareBrief("isolated", scope, brief.request, () => current);
  current = false; release(Response.json(raw)); await expect(pending).rejects.toThrow("WORK_SCOPE_CHANGED");
  current = true; const fetch = vi.fn(); vi.stubGlobal("fetch", fetch);
  const save = saveConsumerCareBrief("isolated", scope, brief, () => current); current = false;
  await expect(save).rejects.toThrow("WORK_SCOPE_CHANGED"); expect(fetch).not.toHaveBeenCalled(); expect(workPending(scope)).toBeNull();
});

it("reconciles a lost accepted reply without rereading a source or substituting the head", async () => {
  const brief = await validateConsumerCareBrief(raw, scope), content = initialContent(scope.actor);
  content.scope.question = brief.request.question; content.scope.geography = brief.annex_label;
  const evidence = { evidence_id: `consumer-brief-${brief.sha256}`, kind: "survey", source_identity: "dane:consumer-care-brief/1", source_revision: brief.sha256, observed_at: "2026-10-02T12:00:00Z", complete: true, payload: brief, sha256: await canonicalHash(brief) };
  const value = { case_id: "isolated-consumer-case", tenant_id: scope.tenant, kind: "market", revision: 1, title: brief.request.title, content, evidence: [evidence], updated_by: scope.actor, updated_at: "2026-10-02T12:00:00Z", decision_by: null, decision_at: null, previous_sha256: null, reopened_reason: null };
  const work = { ...value, sha256: await canonicalHash(value) };
  const fetch = vi.fn(async (_url: string, init: RequestInit) => { if (init.method === "POST") throw new Error("lost accepted reply"); return Response.json(work); }); vi.stubGlobal("fetch", fetch);
  await expect(saveConsumerCareBrief("isolated", scope, brief, () => true)).rejects.toThrow();
  const marker = workPending(scope)!; expect(marker).not.toBeNull();
  const recovered = await reconcileWork("isolated", scope); expect(recovered.sha256).toBe(work.sha256);
  expect(String(fetch.mock.calls[1]![0])).toContain(encodeURIComponent(`/v1/workflow-operations/${marker.key}`));
  expect(String(fetch.mock.calls[2]![0])).toContain("revision=1"); expect(workPending(scope)).toBeNull();
  expect(fetch).toHaveBeenCalledTimes(3);
});

it.each([401, 403, 503])("retains the same uncertain marker after current %s refusal", async status => {
  const brief = await validateConsumerCareBrief(raw, scope);
  vi.stubGlobal("fetch", vi.fn(async () => { throw new Error("lost reply"); }));
  await expect(saveConsumerCareBrief("isolated", scope, brief, () => true)).rejects.toThrow();
  const original = workPending(scope);
  vi.stubGlobal("fetch", vi.fn(async () => Response.json({ error: { code: status === 503 ? "CAPABILITY_WITHDRAWN" : "PERMISSION_DENIED", message: "Current refusal" } }, { status })));
  await expect(reconcileWork("isolated", scope)).rejects.toThrow(); expect(workPending(scope)).toEqual(original);
});
