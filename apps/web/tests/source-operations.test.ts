import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { canonicalHash } from "../src/opportunities";
import { readCurrentSource, capabilityPage, capabilityDetail, decideCapability, decideMeaning, meaningDetail, pendingSourceOperation, reconcileSourceOperation } from "../src/source-operations";

import { capabilityIds } from "../src/source-capabilities";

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

async function incidentDetail() {
  const observation = { capability_id: "buyer_discovery", source_id: "9sue-ezhx", producer_version: "buyer-discovery/1", expected_schema_sha256: "a".repeat(64), category: "required_metadata_schema", code: "BUYER_SCHEMA_CHANGED", observation_id: "isolated:before", observed_schema_sha256: "b".repeat(64), response_sha256: "c".repeat(64), observed_at: "2026-10-02T12:00:00Z" };
  const receipt = { incident_id: "source-incident-isolated", first_observation: observation, recorded_at: observation.observed_at };
  const incidents = [{ incident: { ...receipt, sha256: await canonicalHash(receipt) }, latest_observation: { ...observation, observation_id: "isolated:after" } }];
  return { binding: { capability_id: "buyer_discovery", label: "Compras públicas", description: "Esquema revisado", operations: [], evidence_kinds: [], surfaces: [], watches_depend: false }, serving: { capability_id: "buyer_discovery", state: "quarantined", since: observation.observed_at, customer_message: "En revisión", decision_revision: null, blocking_contracts: [] }, runtime: null, runtime_error: null, semantic_gate: gate, decisions: [], schema_incidents: incidents, schema_incident_snapshot_sha256: await canonicalHash(incidents), impact: { capability_id: "buyer_discovery", surfaces: [], evidence_kinds: [], watches_depend: false, unaffected_capabilities: [], tenant_work: "requires_case_read", tenant_cases: null, tenant_reports: null, tenant_watches: null, tenant_counts_capped: false, tenant_sample: [] } };
}

it("verifies the exact incident receipt and observation snapshot before review", async () => {
  const value = await incidentDetail();
  vi.stubGlobal("fetch", vi.fn(async () => json(value)));
  await expect(capabilityDetail("test-token", "buyer_discovery")).resolves.toEqual(value);
  value.schema_incidents[0].incident.first_observation.response_sha256 = "d".repeat(64);
  value.schema_incident_snapshot_sha256 = await canonicalHash(value.schema_incidents);
  await expect(capabilityDetail("test-token", "buyer_discovery")).rejects.toThrow("SOURCE_INCIDENT_INTEGRITY_INVALID");
});

it("rejects latest observations from a different schema even with a matching outer snapshot", async () => {
  const value = await incidentDetail();
  value.schema_incidents[0].latest_observation.expected_schema_sha256 = "e".repeat(64);
  value.schema_incident_snapshot_sha256 = await canonicalHash(value.schema_incidents);
  vi.stubGlobal("fetch", vi.fn(async () => json(value)));
  await expect(capabilityDetail("test-token", "buyer_discovery")).rejects.toThrow("SOURCE_INCIDENT_INTEGRITY_INVALID");
});

it("rejects a changed observation snapshot and duplicate incidents", async () => {
  const value = await incidentDetail();
  value.schema_incidents[0].latest_observation.observation_id = "isolated:concurrent";
  vi.stubGlobal("fetch", vi.fn(async () => json(value)));
  await expect(capabilityDetail("test-token", "buyer_discovery")).rejects.toThrow("SOURCE_INCIDENT_INTEGRITY_INVALID");
  value.schema_incidents.push(value.schema_incidents[0]);
  value.schema_incident_snapshot_sha256 = await canonicalHash(value.schema_incidents);
  await expect(capabilityDetail("test-token", "buyer_discovery")).rejects.toThrow("SOURCE_INCIDENT_INTEGRITY_INVALID");
});

it("pins restore intent to reviewed incidents and permits a fresh attempt after a failed probe", async () => {
  const command = { expected_revision: null, action: "restore" as const, reason: "Reviewed isolated schema proof", customer_message: "Esquema verificado de nuevo.", incident_snapshot_sha256: "a".repeat(64) };
  vi.stubGlobal("fetch", vi.fn(async () => { throw new Error("Transport failure"); }));
  await expect(decideCapability("test-token", "steward-test", "buyer_discovery", command)).rejects.toThrow("Transport");
  expect(pendingSourceOperation("steward-test")?.digest).toBe(await canonicalHash({ action: "capability", subject: "buyer_discovery", body: command }));
  await expect(decideCapability("test-token", "steward-test", "buyer_discovery", { ...command, incident_snapshot_sha256: "b".repeat(64) })).rejects.toThrow("SOURCE_OPERATION_RECONCILE_REQUIRED");
  vi.stubGlobal("fetch", vi.fn(async () => json({ error: { code: "CAPABILITY_SCHEMA_PROBE_FAILED" } }, 503)));
  await expect(decideCapability("test-token", "steward-test", "buyer_discovery", command)).rejects.toThrow("CAPABILITY_SCHEMA_PROBE_FAILED");
  expect(pendingSourceOperation("steward-test")).toBeNull();
});

async function geoIncidentDetail(changes: Record<string, unknown> = {}) {
  const capability = "geo:bogota-census-2018";
  const revision = "20261002T120000Z-0123456789ab";
  const previous = await incidentDetail();
  const observation = {
    capability_id: capability, source_id: `${capability}:${revision}`, producer_version: "retained-city-geo/1",
    expected_schema_sha256: "a".repeat(64), manifest_sha256: "b".repeat(64), revision_id: revision,
    category: "retained_artifact_integrity", code: "GEO_ARTIFACT_DIGEST_MISMATCH",
    observation_id: "isolated:geo-before", observed_at: "2026-10-02T12:00:00Z",
    evidence: { layer_id: "bogota-census-2018", revision_id: revision, spec_sha256: "a".repeat(64),
      manifest_sha256: "b".repeat(64), artifact: "features.parquet", expected_sha256: "c".repeat(64),
      observed_sha256: "d".repeat(64), bytes: 100 }, ...changes,
  };
  const receipt = { incident_id: "source-incident-geo-isolated", first_observation: observation, recorded_at: observation.observed_at };
  const incidents = [{ incident: { ...receipt, sha256: await canonicalHash(receipt) }, latest_observation: observation }];
  return { ...previous, binding: { ...previous.binding, capability_id: capability }, serving: { ...previous.serving, capability_id: capability },
    impact: { ...previous.impact, capability_id: capability }, schema_incidents: incidents,
    schema_incident_snapshot_sha256: await canonicalHash(incidents) };
}

it("verifies the closed retained-file mismatch receipt and exact observation snapshot", async () => {
  const value = await geoIncidentDetail();
  vi.stubGlobal("fetch", vi.fn(async () => json(value)));
  await expect(capabilityDetail("test-token", "geo:bogota-census-2018")).resolves.toEqual(value);
  value.schema_incidents[0].latest_observation = { ...value.schema_incidents[0].latest_observation,
    evidence: { ...value.schema_incidents[0].latest_observation.evidence, observed_sha256: "e".repeat(64) } };
  value.schema_incident_snapshot_sha256 = await canonicalHash(value.schema_incidents);
  await expect(capabilityDetail("test-token", "geo:bogota-census-2018")).rejects.toThrow("SOURCE_INCIDENT_INTEGRITY_INVALID");
});

it.each(["layer_id", "revision_id", "spec_sha256", "manifest_sha256", "artifact", "observed_sha256"])("rejects misbound or non-mismatch geographic evidence: %s", async field => {
  const value = await geoIncidentDetail();
  const evidence = value.schema_incidents[0].incident.first_observation.evidence;
  const wrong = { layer_id: "bogota-buildings", revision_id: "20261003T120000Z-0123456789ab", spec_sha256: "e".repeat(64), manifest_sha256: "e".repeat(64), artifact: "../arbitrary", observed_sha256: evidence.expected_sha256 }[field];
  const changed = await geoIncidentDetail({ evidence: { ...evidence, [field]: wrong } });
  vi.stubGlobal("fetch", vi.fn(async () => json(changed)));
  await expect(capabilityDetail("test-token", "geo:bogota-census-2018")).rejects.toThrow();
});


async function refreshOperations() {
  const body = { schema_version: "city-geo-refresh/1", run_id: "geo-bogota-buildings-123456789abc", layer_id: "bogota-buildings",
    spec_sha256: "a".repeat(64), started_at: "2026-10-02T12:00:00Z", recorded_at: "2026-10-02T12:01:00Z", phase: "interrupted",
    prior: { layer_id: "bogota-buildings", revision_id: "20261001T120000Z-123456789abc", manifest_sha256: "b".repeat(64) },
    candidate: null, previous_sha256: "c".repeat(64), code: "GEO_SOURCE_HTTP_INVALID" };
  const attempt = { ...body, sha256: await canonicalHash(body) };
  const base = await incidentDetail();
  const items = capabilityIds.map(capability_id => ({
    binding: { ...base.binding, capability_id }, serving: { ...base.serving, capability_id }, semantic_gate: gate, runtime_error: null,
    runtime: { capability_id, configured: true, sources: [], budgets: [], runs: [], run_store_shared_with: [], contracts: [], gates: [],
      observed_at: body.recorded_at, index_sha256: "e".repeat(64), ...(capability_id === "geo:bogota-buildings" ? { geo_refresh: { accepted: attempt.prior, attempts: [attempt] } } : {}) },
  }));
  const selected = items.find(item => item.binding.capability_id === "geo:bogota-buildings")!;
  return { page: { items, index_available: true, generated_at: body.recorded_at },
    detail: { ...base, ...selected, impact: { ...base.impact, capability_id: selected.binding.capability_id }, schema_incidents: [], schema_incident_snapshot_sha256: null } };
}

it("verifies refresh receipts through the actual capability list request", async () => {
  const value = await refreshOperations();
  vi.stubGlobal("fetch", vi.fn(async () => json(value.page)));
  await expect(capabilityPage("test-token")).resolves.toEqual(value.page);
  value.detail.runtime.geo_refresh!.attempts[0].code = "ALTERED_FAILURE";
  await expect(capabilityPage("test-token")).rejects.toThrow("GEO_REFRESH_RECEIPT_INVALID");
});

it.each(["runtime", "serving"] as const)("rejects cross-row %s binding in list and detail fetches", async field => {
  const value = await refreshOperations();
  value.detail[field].capability_id = "geo:bogota-crashes";
  vi.stubGlobal("fetch", vi.fn(async (url: string) => json(new URL(url, "https://app.example.test").searchParams.get("path") === "/v1/source-operations/capabilities" ? value.page : value.detail)));
  await expect(capabilityPage("test-token")).rejects.toThrow("SOURCE_OPERATIONS_SCOPE_MISMATCH");
  await expect(capabilityDetail("test-token", "geo:bogota-buildings")).rejects.toThrow("SOURCE_OPERATIONS_SCOPE_MISMATCH");
});

it("rejects a correctly hashed receipt for another layer and a wrong detail URL binding", async () => {
  const value = await refreshOperations();
  const attempt = value.detail.runtime.geo_refresh!.attempts[0];
  const { sha256: _ignored, ...body } = { ...attempt, layer_id: "bogota-crashes", run_id: "geo-bogota-crashes-123456789abc", prior: null };
  value.detail.runtime.geo_refresh!.attempts = [{ ...body, prior: attempt.prior, sha256: await canonicalHash({ ...body, prior: attempt.prior }) }];
  vi.stubGlobal("fetch", vi.fn(async (url: string) => json(new URL(url, "https://app.example.test").searchParams.get("path") === "/v1/source-operations/capabilities" ? value.page : value.detail)));
  await expect(capabilityPage("test-token")).rejects.toThrow("GEO_REFRESH_RECEIPT_INVALID");
  await expect(capabilityDetail("test-token", "geo:bogota-census-2018")).rejects.toThrow("SOURCE_OPERATIONS_SCOPE_MISMATCH");
});


it("clears successful reads on revalidation denial and ignores late success after retry", async () => {
  const value = await refreshOperations();
  const epoch = { current: 0 };
  let rendered: unknown = null;
  let failure: unknown = null;
  const view = { pending: () => { rendered = null; failure = null; }, ready: (page: unknown) => { rendered = page; }, failed: (error: unknown) => { failure = error; } };
  vi.stubGlobal("fetch", vi.fn(async () => json(value.page)));
  await readCurrentSource(epoch, () => capabilityPage("test-token"), view);
  expect(rendered).toEqual(value.page);
  vi.stubGlobal("fetch", vi.fn(async () => json({ error: { code: "PERMISSION_DENIED" } }, 403)));
  await expect(readCurrentSource(epoch, () => capabilityPage("test-token"), view)).rejects.toThrow("PERMISSION_DENIED");
  expect(rendered).toBeNull(); expect(failure).not.toBeNull();
  let delayed!: (value: unknown) => void;
  const late = readCurrentSource(epoch, () => new Promise(resolve => { delayed = resolve; }), view);
  await readCurrentSource(epoch, async () => "fresh retry", view);
  delayed(value.page);
  expect(await late).toBe(false);
  expect(rendered).toBe("fresh retry"); expect(failure).toBeNull();
  const abandoned = readCurrentSource(epoch, () => new Promise(resolve => { delayed = resolve; }), view);
  epoch.current += 1;
  delayed(value.page);
  expect(await abandoned).toBe(false); expect(rendered).toBeNull();
});
