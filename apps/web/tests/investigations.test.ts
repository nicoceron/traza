import { afterEach, beforeEach, expect, it, vi } from "vitest";
import fixture from "./investigations.fixture.json";
import { centKey, filterObservations, graphElements, mapDepartments, mutateInvestigation, pendingInvestigation, readObservations, readSummary, reconcileInvestigation, reconcileSelection, relationKey, timelineItems, verifyClaims, verifyInvestigation, verifyObservation, type Claim, type Observation } from "../src/investigations";

class Storage { values = new Map<string, string>(); getItem(key: string) { return this.values.get(key) ?? null; } setItem(key: string, value: string) { this.values.set(key, value); } removeItem(key: string) { this.values.delete(key); } }
const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });
const observations = fixture.observations as Observation[];
const index = new Map(observations.map(item => [item.observation_id, item]));
beforeEach(() => { vi.stubGlobal("window", { location: { origin: "https://app.example.test" } }); vi.stubGlobal("sessionStorage", new Storage()); });
afterEach(() => { vi.restoreAllMocks(); vi.unstubAllGlobals(); });

it("re-verifies Python-sealed plans, observations and summaries byte for byte", async () => {
  await expect(verifyInvestigation(fixture.investigation, "tenant-test")).resolves.toBeTruthy();
  await expect(verifyInvestigation(fixture.investigation, "tenant-other")).rejects.toThrow("SCOPE");
  const tampered = structuredClone(fixture.investigation); tampered.plan.plan.steps[0]!.parameters.department = "08";
  await expect(verifyInvestigation(tampered, "tenant-test")).rejects.toThrow("INTEGRITY");
  for (const item of observations) await expect(verifyObservation(item, "tenant-test", "run_fixture")).resolves.toEqual(item);
  const changed = { ...observations[1]!, facts: observations[1]!.facts.map(fact => fact.field === "value" ? { ...fact, value: "1" } : fact) };
  await expect(verifyObservation(changed, "tenant-test", "run_fixture")).rejects.toThrow("INTEGRITY");
  await expect(verifyObservation(observations[0], "tenant-test", "run_other")).rejects.toThrow("SCOPE");
  vi.stubGlobal("fetch", vi.fn(async () => json(fixture.summary)));
  const summary = await readSummary("test-token", "run_fixture", observations);
  expect(summary.claims.map(claim => claim.text)).toEqual(fixture.summary.claims.map(claim => claim.text));
  expect(summary.locallyRemoved).toEqual([]);
  expect(summary.unanswered.map(item => item.status)).toContain("sin_respuesta");
});

it("removes unsupported numbers, entities, dates and relations exactly like the server", () => {
  const group = observations[1]!, record = observations[2]!;
  const claim = (claim_id: string, text: string, ids = [group.observation_id], relations: string[] = []): Claim => ({ claim_id, step_id: group.step_id, text, observation_ids: ids, relations });
  expect(fixture.formatted).toBe("1\u202f234\u202f567,5");
  const good = [
    claim("number", `En «Antioquia» (2024), «Cultivo aislado · Fresco» registró ${fixture.formatted} toneladas el 2024-03-01.`),
    claim("relation", "«Entidad Aislada» figura como entidad compradora del registro «CO1.PCCNTR.FIXTURE».", [record.observation_id], [relationKey(record.relation!)]),
  ];
  const bad = [
    claim("wrong-number", "«Cultivo aislado · Fresco» registró 1\u202f234\u202f568 toneladas."),
    claim("plain-number", "«Cultivo aislado · Fresco» registró 7 toneladas."),
    claim("wrong-entity", "«Proveedor Inventado» registró la producción."),
    claim("wrong-date", "«Cultivo aislado · Fresco» el 2025-01-01."),
    claim("wrong-relation", "«Entidad Aislada» compró.", [group.observation_id], [relationKey(record.relation!)]),
    claim("missing-locator", "«Cultivo aislado · Fresco».", [`obs-${"0".repeat(40)}`]),
  ];
  const { kept, removed } = verifyClaims([...good, ...bad], index);
  expect(kept.map(item => item.claim_id)).toEqual(["number", "relation"]);
  expect(removed.map(item => item.claim_id)).toEqual(bad.map(item => item.claim_id));
  expect([centKey("1.005"), centKey("1.015"), centKey("-0.004"), centKey("12,5")]).toEqual(["100", "102", "0", "1250"]);
});

it("keeps one selection identity and clears it when filtered out of every view", () => {
  const selected = observations[1]!.observation_id;
  const all = filterObservations(observations, { query: "", stepId: "", kind: "" });
  expect(reconcileSelection(selected, all)).toBe(selected);
  const onlyAtlantico = filterObservations(observations, { query: "atlantico", stepId: "", kind: "" });
  expect(onlyAtlantico.every(item => item.geography?.code === "08")).toBe(true);
  expect(reconcileSelection(selected, onlyAtlantico)).toBeNull();
  expect(timelineItems(all).map(item => item.event_date)).toEqual(["2024-02-01", "2024-03-01"]);
  expect(mapDepartments(all).map(item => [item.code, item.observationIds.length])).toEqual([["05", 2], ["08", 2]]);
  expect(mapDepartments(onlyAtlantico).map(item => item.code)).toEqual(["08"]);
  const graph = graphElements(all, ["procurement_buyer_of_record"]);
  expect(graph.edges.map(edge => edge.observationId)).toEqual([observations[2]!.observation_id]);
  expect(graphElements(all, []).edges).toEqual([]);
});

it("pages retained observations with verification and keeps only operation markers", async () => {
  vi.stubGlobal("fetch", vi.fn(async (url: string) => json(new URL(url, "https://x.test").searchParams.get("path")!.endsWith("/observations") && url.includes("cursor") ? { items: observations.slice(2), next_cursor: null } : { items: observations.slice(0, 2), next_cursor: "010000010002" })));
  await expect(readObservations("test-token", "tenant-test", "run_fixture")).resolves.toHaveLength(observations.length);
  const run = fixture.run, keys: string[] = []; let failed = false;
  vi.stubGlobal("fetch", vi.fn(async (_url: string, options: RequestInit) => {
    if (options.method === "POST") { keys.push((options.headers as Record<string, string>)["Idempotency-Key"]!); if (!failed) { failed = true; throw new Error("Transport failure"); } }
    return json(run);
  }));
  const command = { action: "cancel:run_fixture" as const, body: { expected_control_version: 1 } };
  await expect(mutateInvestigation("test-token", "tenant-test", "actor-test", command)).rejects.toThrow("Transport");
  const stored = [...(sessionStorage as unknown as Storage).values.values()].join("");
  expect(stored).not.toContain("Compara"); expect(JSON.parse(stored)).toEqual({ key: keys[0], digest: expect.any(String), action: "cancel:run_fixture" });
  await expect(mutateInvestigation("test-token", "tenant-test", "actor-test", { ...command, body: { expected_control_version: 2 } })).rejects.toThrow("RECONCILE");
  await expect(mutateInvestigation("test-token", "tenant-test", "actor-test", command)).resolves.toEqual({ run });
  expect(keys[0]).toBe(keys[1]); expect(pendingInvestigation("tenant-test", "actor-test")).toBeNull();
});

it("clears a marker only on a definitive refusal and reconciles through the receipt reader", async () => {
  vi.stubGlobal("fetch", vi.fn(async () => json({ error: { code: "INVESTIGATION_RUN_CONFLICT" } }, 409)));
  await expect(mutateInvestigation("test-token", "tenant-test", "actor-test", { action: "resume:run_fixture", body: { expected_control_version: 1 } })).rejects.toThrow("INVESTIGATION_RUN_CONFLICT");
  expect(pendingInvestigation("tenant-test", "actor-test")).toBeNull();
  vi.stubGlobal("fetch", vi.fn(async () => { throw new Error("Gateway unavailable"); }));
  await expect(mutateInvestigation("test-token", "tenant-test", "actor-test", { action: "resume:run_fixture", body: { expected_control_version: 1 } })).rejects.toThrow("Gateway");
  const marker = pendingInvestigation("tenant-test", "actor-test")!;
  const urls: string[] = [];
  vi.stubGlobal("fetch", vi.fn(async (url: string) => { urls.push(decodeURIComponent(url)); return urls.length === 1 ? json({ action: "resume", investigation: null, run: fixture.run, attachment: null }) : json(fixture.run); }));
  await expect(reconcileInvestigation("test-token", "tenant-test", "actor-test")).resolves.toMatchObject({ run: fixture.run });
  expect(urls[0]).toContain(`/v1/investigation-operations/${marker.key}`); expect(urls[0]).toContain(marker.digest);
  expect(pendingInvestigation("tenant-test", "actor-test")).toBeNull();
});

it("keeps the recovery marker when a session ends during mutation or reconciliation", async () => {
  let active = true;
  vi.stubGlobal("fetch", vi.fn(async (_url: string, options: RequestInit) => { if (options.method === "POST") active = false; return json(fixture.run); }));
  const command = { action: "cancel:run_fixture" as const, body: { expected_control_version: 1 } };
  await expect(mutateInvestigation("test-token", "tenant-test", "actor-test", command, () => active)).rejects.toThrow("SESSION_CHANGED");
  const retained = pendingInvestigation("tenant-test", "actor-test"); expect(retained).toBeTruthy();
  active = true;
  vi.stubGlobal("fetch", vi.fn(async (url: string) => {
    if (url.includes("investigation-operations")) return json({ action: "cancel", investigation: null, run: fixture.run, attachment: null });
    active = false; return json(fixture.run);
  }));
  await expect(reconcileInvestigation("test-token", "tenant-test", "actor-test", () => active)).rejects.toThrow("SESSION_CHANGED");
  expect(pendingInvestigation("tenant-test", "actor-test")).toEqual(retained);
});
it("an old successful response cannot remove a replacement operation marker", async () => {
  const replacement = { key: crypto.randomUUID(), digest: "a".repeat(64), action: "resume:run_fixture" };
  vi.stubGlobal("fetch", vi.fn(async (_url: string, options: RequestInit) => {
    if (options.method !== "POST") sessionStorage.setItem("cpdi-investigation-operation:tenant-test:actor-test", JSON.stringify(replacement));
    return json(fixture.run);
  }));
  await mutateInvestigation("test-token", "tenant-test", "actor-test", { action: "cancel:run_fixture", body: { expected_control_version: 1 } });
  expect(pendingInvestigation("tenant-test", "actor-test")).toEqual(replacement);
});

it.each(["PERMISSION_DENIED", "ROLE_PERMISSION_DENIED"])("retains an uncertain operation when current authorization refuses %s", async code => {
  const command = { action: "cancel:run_fixture" as const, body: { expected_control_version: 1 } };
  vi.stubGlobal("fetch", vi.fn(async () => { throw new Error("Response lost"); }));
  await expect(mutateInvestigation("test-token", "tenant-test", "actor-test", command)).rejects.toThrow("Response lost");
  const marker = pendingInvestigation("tenant-test", "actor-test");
  vi.stubGlobal("fetch", vi.fn(async () => json({ error: { code } }, 403)));
  await expect(mutateInvestigation("test-token", "tenant-test", "actor-test", command)).rejects.toThrow(code);
  expect(pendingInvestigation("tenant-test", "actor-test")).toEqual(marker);
});
