import { beforeEach, expect, it, vi } from "vitest";
import { execFileSync } from "node:child_process";
import { webcrypto } from "node:crypto";
import { fileURLToPath } from "node:url";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import fixture from "../../../fixtures/geography/dane-profile-brief-pair.json";
import {
  previewProfileBrief, profileArtifactSha256, profileLimitations, profileProjections, profileScopeLabel,
  profileStateLabels, profileStatusLabels, readProfileCatalog, saveProfileBrief, validateProfileBrief,
  type ProfileBrief,
} from "../src/profile-briefs";
import { ProfileBriefDetails } from "../src/components/ProfileBriefDetails";
import { canonicalHash } from "../src/opportunities";
import { privateCaseRequest } from "../src/private-cases";
import { initialContent, reconcileWork, workPending } from "../src/workflows";

// The exact real Bogotá/Arauca capture, regenerated and compared by the Python reconciliation test.
const scope = { tenant: "test-tenant", actor: "test-actor" };
beforeEach(() => {
  vi.stubGlobal("crypto", webcrypto);
  vi.stubGlobal("window", { location: { origin: "https://app.example.test" } });
  const storage = new Map<string, string>();
  vi.stubGlobal("sessionStorage", { getItem: (key: string) => storage.get(key) ?? null, setItem: (key: string, value: string) => storage.set(key, value), removeItem: (key: string) => storage.delete(key) });
});
const copy = () => structuredClone(fixture) as unknown as ProfileBrief;
async function rehash(value: ProfileBrief) {
  const { sha256: _, ...body } = value;
  return { ...value, sha256: await canonicalHash(body) };
}

it("keeps the browser registry, limitations and labels identical to the P01 owner", () => {
  const root = fileURLToPath(new URL("../../../", import.meta.url));
  const actual = JSON.parse(execFileSync(`${root}/.venv/bin/python`, ["-c", [
    "import json; from cpdi_contracts import profile_briefs as p",
    "print(json.dumps({'projections': {k: {'scope': s.scope, 'period': s.period, 'dimension': s.dimension, 'context': s.context} for k, s in p.PROJECTIONS.items()}, 'limitations': p.PROFILE_LIMITATIONS, 'status': p.STATUS_LABELS, 'state': p.STATE_LABELS, 'artifact': p.PROFILE_ARTIFACT_SHA256}))",
  ].join("\n")], { encoding: "utf8" }));
  expect(profileProjections).toEqual(actual.projections);
  expect(Object.keys(profileProjections)).toEqual(Object.keys(actual.projections));
  expect(profileLimitations).toEqual(actual.limitations);
  expect(profileStatusLabels).toEqual(actual.status);
  expect(profileStateLabels).toEqual(actual.state);
  expect(profileArtifactSha256).toBe(actual.artifact);
});

it("verifies the real pair and renders values, absences and context without substitution", async () => {
  const brief = await validateProfileBrief(fixture, scope);
  expect(profileScopeLabel(brief)).toBe("BOGOTÁ, D.C. (11) · ARAUCA (81)");
  const html = renderToStaticMarkup(createElement(ProfileBriefDetails, { brief }));
  for (const expected of ["A menos B", "No publicado para este territorio", "Valor no disponible en la fila publicada",
    "Contexto separado; sin diferencia territorial", "BOGOTÁ, D.C. (11001)", "sin ciudad capital publicada",
    "Contexto nacional o de mercados coincidentes", "puntos porcentuales", profileLimitations[0]!]) expect(html).toContain(expected);
  expect(html).not.toContain(">null<");
  const comparable = brief.rows.find(row => row.values.some(value => value.status === "comparable"))!;
  const value = comparable.values.find(item => item.status === "comparable")!;
  expect(html).toContain(value.difference!);
});

it.each([
  ["row value", (value: ProfileBrief) => {
    const group = value.snapshots[0]!.groups[0]!, row = JSON.parse(group.rows_json.at(-1)!);
    row.current_price_cop_billions = 1.5; group.rows_json[group.rows_json.length - 1] = JSON.stringify(row, Object.keys(row).sort());
    return canonicalHash(group.rows_json).then(hash => { group.rows_sha256 = hash; });
  }],
  ["missing selected row", (value: ProfileBrief) => {
    const group = value.snapshots[0]!.groups[0]!; group.rows_json.pop();
    return canonicalHash(group.rows_json).then(hash => { group.rows_sha256 = hash; });
  }],
  ["difference", async (value: ProfileBrief) => { value.rows[0]!.values[0]!.difference = "0"; }],
  ["status", async (value: ProfileBrief) => { value.rows[0]!.values[0]!.status = "separate_context"; }],
  ["state", async (value: ProfileBrief) => { value.rows[0]!.right_state = "not_published_for_scope"; }],
  ["definition", async (value: ProfileBrief) => { value.snapshots[0]!.groups[0]!.definition_json = value.snapshots[0]!.groups[0]!.definition_json.replace("2025pr", "2025"); }],
  ["unselected row order", async (value: ProfileBrief) => { value.rows.reverse(); }],
])("refuses a rehashed pack with a changed %s", async (_name, tamper) => {
  const value = copy();
  await tamper(value);
  await expect(validateProfileBrief(await rehash(value), scope)).rejects.toThrow();
});

it("binds tenant, actor and the exact reviewed request", async () => {
  const brief = await validateProfileBrief(fixture, scope);
  await expect(validateProfileBrief(fixture, { ...scope, tenant: "foreign" })).rejects.toThrow("PROFILE_BRIEF_BINDING_INVALID");
  await expect(validateProfileBrief(fixture, { ...scope, actor: "other" })).rejects.toThrow("PROFILE_BRIEF_BINDING_INVALID");
  await expect(validateProfileBrief(fixture, scope, { ...brief.request, title: "Otro" })).rejects.toThrow("PROFILE_BRIEF_BINDING_INVALID");
  expect((await validateProfileBrief(fixture, { tenant: scope.tenant })).sha256).toBe(brief.sha256);
});

it("refuses a rehashed catalog for another territory and keeps profile routes closed", async () => {
  const catalog = structuredClone(fixture.snapshots[1]!.catalog);
  vi.stubGlobal("fetch", vi.fn(async () => Response.json(catalog)));
  await expect(readProfileCatalog("isolated", "geo-divipola-11", () => true)).rejects.toThrow("PROFILE_CATALOG_BINDING_INVALID");
  expect((await readProfileCatalog("isolated", "geo-divipola-81", () => true)).sha256).toBe(catalog.sha256);
  for (const [path, body] of [
    ["/v1/profile-briefs/catalog?geography_id=geo-divipola-05&municipality=05001", undefined],
    ["/v1/profile-briefs/catalog", undefined],
    ["/v1/profile-briefs/catalog?geography_id=geo-divipola-05", {}],
    ["/v1/profile-briefs/preview?as_of=2024-01-01", {}],
  ] as const) await expect(privateCaseRequest("isolated", path, body, "key")).rejects.toThrow("PRIVATE_QUERY_INVALID");
});

it("discards a late preview and never saves after session replacement during hashing", async () => {
  const brief = await validateProfileBrief(fixture, scope); let current = true;
  let release!: (value: Response) => void;
  vi.stubGlobal("fetch", vi.fn(() => new Promise<Response>(resolve => { release = resolve; })));
  const pending = previewProfileBrief("isolated", scope, brief.request, () => current);
  current = false; release(Response.json(fixture));
  await expect(pending).rejects.toThrow("PROFILE_SCOPE_CHANGED");
  current = true; const fetch = vi.fn(); vi.stubGlobal("fetch", fetch);
  const saving = saveProfileBrief("isolated", scope, brief, () => current); current = false;
  await expect(saving).rejects.toThrow(); expect(fetch).not.toHaveBeenCalled(); expect(workPending(scope)).toBeNull();
});

it.each([401, 403, 503])("retains an uncertain save after a current %s refusal", async status => {
  const brief = await validateProfileBrief(fixture, scope);
  vi.stubGlobal("fetch", vi.fn(async () => { throw new Error("accepted reply lost"); }));
  await expect(saveProfileBrief("isolated", scope, brief, () => true)).rejects.toThrow();
  const marker = workPending(scope); expect(marker).not.toBeNull();
  vi.stubGlobal("fetch", vi.fn(async () => Response.json({ error: { code: "CAPABILITY_WITHDRAWN", message: "Current refusal" } }, { status })));
  await expect(reconcileWork("isolated", scope)).rejects.toThrow(); expect(workPending(scope)).toEqual(marker);
});

it("posts the exact reviewed command and reconciles the accepted case without another capture", async () => {
  const brief = await validateProfileBrief(fixture, scope), content = initialContent(scope.actor);
  content.scope.question = brief.request.question; content.scope.geography = profileScopeLabel(brief);
  const evidence = { evidence_id: `profile-brief-${brief.sha256}`, kind: "market", source_identity: "dane:dane-profile-brief/1", source_revision: brief.sha256, observed_at: "2026-10-02T12:00:00Z", complete: true, payload: brief, sha256: await canonicalHash(brief) };
  const value = { case_id: "profile-case", tenant_id: scope.tenant, kind: "market", revision: 1, title: brief.request.title, content, evidence: [evidence], updated_by: scope.actor, updated_at: "2026-10-02T12:00:00Z", decision_by: null, decision_at: null, previous_sha256: null, reopened_reason: null };
  const work = { ...value, sha256: await canonicalHash(value) };
  const fetch = vi.fn(async (_url: string, init: RequestInit) => { if (init.method === "POST") throw new Error("lost accepted reply"); return Response.json(work); });
  vi.stubGlobal("fetch", fetch);
  await expect(saveProfileBrief("isolated", scope, brief, () => true)).rejects.toThrow();
  const [url, init] = fetch.mock.calls[0]!;
  expect(new URL(url, "https://app.example.test").searchParams.get("path")).toBe("/v1/profile-briefs");
  const body = JSON.parse(String(init.body));
  expect(body).toMatchObject({ kind: "market", title: brief.request.title, preview_sha256: brief.sha256, profile_brief: brief.request });
  expect(body.content.scope.geography).toBe("BOGOTÁ, D.C. (11) · ARAUCA (81)");
  expect((await reconcileWork("isolated", scope)).sha256).toBe(work.sha256);
  expect(fetch).toHaveBeenCalledTimes(3);
  expect(String(fetch.mock.calls[2]![0])).toContain("revision=1"); expect(workPending(scope)).toBeNull();
});
