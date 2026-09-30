import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { canonicalHash } from "../src/opportunities";
import { decideCapability, decideMeaning, meaningDetail, pendingSourceOperation, reconcileSourceOperation } from "../src/source-operations";

class Storage { values = new Map<string, string>(); getItem(key: string) { return this.values.get(key) ?? null; } setItem(key: string, value: string) { this.values.set(key, value); } removeItem(key: string) { this.values.delete(key); } }
const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });
const gate = { gate: "semantic", state: "passed", code: "STEWARD_APPROVED", detail: "Aprobado." };
async function decision(changes = {}) { const raw = { schema_version: "capability-decision/1", capability_id: "organization_screening", revision: 1, action: "quarantine", state: "quarantined", reason: "Isolated schema change under review", customer_message: "Verificación en mantenimiento.", gate_snapshot: [gate], index_sha256: "e".repeat(64), decided_by: "steward-test", decided_by_tenant: "tenant-test", decided_at: "2026-09-30T12:00:00Z", previous_sha256: null, ...changes }; return { ...raw, sha256: await canonicalHash(raw) }; }
const facets = { grain: "isolated grain", units: [], universe: [], crosswalk: [], partition: [], time_basis: [], evidence: [], warnings: [] };
const raw = { mapping_id: "isolated/1", grain: "isolated grain" };
async function meaning(changes = {}) { const value = { schema_version: "meaning-decision/1", mapping_id: "isolated/1", revision: 1, decision: "reject", contract_sha256: await canonicalHash(raw), rationale: "Universe not documented for this partition", evidence_checked: ["partition", "universe"], affected_capabilities: ["organization_screening"], scope_statement: "Decisión sobre el contenido exacto.", decided_by: "steward-test", decided_by_tenant: "tenant-test", decided_at: "2026-09-30T12:00:00Z", previous_sha256: null, ...changes }; return { ...value, sha256: await canonicalHash(value) }; }
async function detail(history: unknown[]) { const sha = await canonicalHash(raw); return { contract: { mapping_id: "isolated/1", kind: "source_extension", source_identity: "test-only", status: "isolated", contract_sha256: sha, facets, used_by: ["organization_screening"] }, decision: history[0] ?? null, decision_state: history.length ? "rejected" : "undecided", raw_contract: raw, history, impact: { mapping_id: "isolated/1", used_by: ["organization_screening"], reject_blocks: ["organization_screening"], serving: [], tenant_work: "requires_case_read", tenant_cases: null, tenant_reports: null, tenant_watches: null, tenant_counts_capped: false } }; }
beforeEach(() => { vi.stubGlobal("window", { location: { origin: "https://app.example.test" } }); vi.stubGlobal("sessionStorage", new Storage()); });
afterEach(() => { vi.restoreAllMocks(); vi.unstubAllGlobals(); });

it("binds a capability decision digest to its subject and reconciles it by receipt", async () => {
  const saved = await decision();
  vi.stubGlobal("fetch", vi.fn(async () => { throw new Error("Transport failure"); }));
  const command = { expected_revision: null, action: "quarantine" as const, reason: "Isolated schema change under review", customer_message: "Verificación en mantenimiento." };
  await expect(decideCapability("test-token", "steward-test", "organization_screening", command)).rejects.toThrow("Transport");
  const marker = pendingSourceOperation("steward-test")!;
  expect(marker.digest).toBe(await canonicalHash({ action: "capability", subject: "organization_screening", body: command }));
  await expect(decideCapability("test-token", "steward-test", "company_directory", command)).rejects.toThrow("SOURCE_OPERATION_RECONCILE_REQUIRED");
  vi.stubGlobal("fetch", vi.fn(async (url: string) => { expect(new URL(url, "https://app.example.test").searchParams.get("request_sha256")).toBe(marker.digest); return json(saved); }));
  await expect(reconcileSourceOperation("test-token", "steward-test")).resolves.toEqual(saved);
  expect(pendingSourceOperation("steward-test")).toBeNull();
});

it("sorts reviewed facets into the digest and requires exact readback", async () => {
  const saved = await meaning();
  vi.stubGlobal("fetch", vi.fn(async (_url: string, options: RequestInit) => json(options.method === "POST" ? saved : await detail([saved]))));
  const result = await decideMeaning("test-token", "steward-test", { mapping_id: "isolated/1", contract_sha256: await canonicalHash(raw), expected_revision: null, decision: "reject", rationale: "Universe not documented for this partition", evidence_checked: ["universe", "partition", "universe"] });
  expect(result).toEqual(saved); expect(pendingSourceOperation("steward-test")).toBeNull();
  vi.stubGlobal("fetch", vi.fn(async () => json({ ...(await detail([])), raw_contract: { ...raw, grain: "changed" } })));
  await expect(meaningDetail("test-token", "isolated/1")).rejects.toThrow("MEANING_CONTRACT_INTEGRITY_INVALID");
});

it("drops the marker only for definite refusals, not for uncertain outcomes", async () => {
  vi.stubGlobal("fetch", vi.fn(async () => json({ contract_version: "1.0", trace_id: "trace-x", error: { code: "CAPABILITY_TRANSITION_INVALID", safe_message: "x", retryable: false, field: null, details: {} } }, 409)));
  const command = { expected_revision: 1, action: "restore" as const, reason: "Restore after isolated fix", customer_message: "La verificación volvió a operar." };
  await expect(decideCapability("test-token", "steward-test", "organization_screening", command)).rejects.toThrow("CAPABILITY_TRANSITION_INVALID");
  expect(pendingSourceOperation("steward-test")).toBeNull();
  vi.stubGlobal("fetch", vi.fn(async () => json({ error: { code: "PRIVATE_WRITE_OUTCOME_UNKNOWN" } }, 503)));
  await expect(decideCapability("test-token", "steward-test", "organization_screening", command)).rejects.toThrow("PRIVATE_WRITE_OUTCOME_UNKNOWN");
  expect(pendingSourceOperation("steward-test")).not.toBeNull();
});
