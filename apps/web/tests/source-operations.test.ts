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

it("pins restore intent and preserves an uncertain original after a failed retry probe", async () => {
  const command = { expected_revision: null, action: "restore" as const, reason: "Reviewed isolated schema proof", customer_message: "Esquema verificado de nuevo.", incident_snapshot_sha256: "a".repeat(64) };
  vi.stubGlobal("fetch", vi.fn(async () => { throw new Error("Transport failure"); }));
  await expect(decideCapability("test-token", "steward-test", "buyer_discovery", command)).rejects.toThrow("Transport");
  expect(pendingSourceOperation("steward-test")?.digest).toBe(await canonicalHash({ action: "capability", subject: "buyer_discovery", body: command }));
  await expect(decideCapability("test-token", "steward-test", "buyer_discovery", { ...command, incident_snapshot_sha256: "b".repeat(64) })).rejects.toThrow("SOURCE_OPERATION_RECONCILE_REQUIRED");
  vi.stubGlobal("fetch", vi.fn(async () => json({ error: { code: "CAPABILITY_SCHEMA_PROBE_FAILED" } }, 503)));
  await expect(decideCapability("test-token", "steward-test", "buyer_discovery", command)).rejects.toThrow("CAPABILITY_SCHEMA_PROBE_FAILED");
  expect(pendingSourceOperation("steward-test")).not.toBeNull();
  await expect(decideCapability("test-token", "fresh-steward", "buyer_discovery", command)).rejects.toThrow("CAPABILITY_SCHEMA_PROBE_FAILED");
  expect(pendingSourceOperation("fresh-steward")).toBeNull();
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

it("binds upstream observations to the runtime source through list and detail requests", async () => {
  const value = await refreshOperations();
  const old = value.detail.runtime.geo_refresh!.attempts[0];
  const source = "https://source.example.test/FeatureServer/0";
  const expected = { required_fields: ["COUNT", "ID"], geometry_type: "esriGeometryPolygon" };
  const observation = { schema_version: "city-geo-source-structure/1", run_id: old.run_id, layer_id: old.layer_id,
    spec_sha256: old.spec_sha256, source_url: source, source_layer_id: 0, expected,
    expected_schema_sha256: await canonicalHash(expected), observed_schema_sha256: "d".repeat(64),
    observed_geometry: "esriGeometryPolygon", missing_fields: ["COUNT"], response_sha256: "e".repeat(64),
    response_bytes: 100, observed_at: old.started_at, code: "GEO_SOURCE_SCHEMA_CHANGED" };
  const { sha256: _oldHash, ...body } = { ...old, code: observation.code, source_observation: observation };
  const detail = { ...value.detail, runtime: { ...value.detail.runtime,
    sources: [{ source_identity: source, role: "primary", version: null }],
    geo_refresh: { accepted: old.prior, attempts: [{ ...body, sha256: await canonicalHash(body) }] } } };
  const page = { ...value.page, items: value.page.items.map(row => row.binding.capability_id === detail.binding.capability_id ? { ...row, runtime: detail.runtime } : row) };
  vi.stubGlobal("fetch", vi.fn(async (url: string) => json(new URL(url, "https://app.example.test").searchParams.get("path") === "/v1/source-operations/capabilities" ? page : detail)));
  await expect(capabilityPage("token")).resolves.toEqual(page);
  await expect(capabilityDetail("token", "geo:bogota-buildings")).resolves.toEqual(detail);
  detail.runtime.sources[0].source_identity = "https://another.example.test/FeatureServer/0";
  await expect(capabilityPage("token")).rejects.toThrow("GEO_REFRESH_OBSERVATION_INVALID");
  await expect(capabilityDetail("token", "geo:bogota-buildings")).rejects.toThrow("GEO_REFRESH_OBSERVATION_INVALID");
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


const capabilityCommand = { expected_revision: null, action: "quarantine" as const, reason: "Isolated schema change under review", customer_message: "Verificación en mantenimiento." };
async function meaningCommand() { return { mapping_id: "isolated/1", contract_sha256: await canonicalHash(raw), expected_revision: null, decision: "reject" as const, rationale: "Universe not documented for this partition", evidence_checked: ["universe" as const] }; }
const operationPath = (url: string) => new URL(url, "https://app.example.test").searchParams.get("path")!;
async function capabilityReadback(saved: Awaited<ReturnType<typeof decision>>) {
  const base = await incidentDetail();
  return { ...base, binding: { ...base.binding, capability_id: saved.capability_id }, serving: { ...base.serving, capability_id: saved.capability_id }, impact: { ...base.impact, capability_id: saved.capability_id }, decisions: [saved], schema_incidents: [], schema_incident_snapshot_sha256: null };
}

it.each([[401, "UNAUTHORIZED"], [403, "PERMISSION_DENIED"], [401, "REQUEST_VALIDATION_FAILED"], [403, "CAPABILITY_VERSION_CONFLICT"]] as const)("keeps even a fresh marker after access refusal: %s", async (status, code) => {
  vi.stubGlobal("fetch", vi.fn(async () => json({ error: { code } }, status)));
  await expect(decideCapability("token", "steward-test", "organization_screening", capabilityCommand)).rejects.toThrow(code);
  expect(pendingSourceOperation("steward-test")?.action).toBe("capability");
});

it.each([[401, "UNAUTHORIZED"], [403, "PERMISSION_DENIED"]] as const)("retains a lost accepted operation through revoked retry and recovery access: %s", async (status, code) => {
  const saved = await decision();
  vi.stubGlobal("fetch", vi.fn(async () => { throw new Error("Accepted response lost"); }));
  await expect(decideCapability("old-token", "steward-test", "organization_screening", capabilityCommand)).rejects.toThrow("lost");
  const original = pendingSourceOperation("steward-test")!;
  vi.stubGlobal("fetch", vi.fn(async (_url: string, options: RequestInit) => {
    if (options.method === "POST") expect((options.headers as Record<string, string>)["Idempotency-Key"]).toBe(original.key);
    return json({ error: { code } }, status);
  }));
  await expect(decideCapability("old-token", "steward-test", "organization_screening", capabilityCommand)).rejects.toThrow(code);
  await expect(reconcileSourceOperation("old-token", "steward-test")).rejects.toThrow(code);
  expect(pendingSourceOperation("steward-test")).toEqual(original);
  vi.stubGlobal("fetch", vi.fn(async (url: string) => {
    const query = new URL(url, "https://app.example.test").searchParams;
    expect(query.get("path")).toBe(`/v1/source-operation-receipts/${original.key}`);
    expect(query.get("request_sha256")).toBe(original.digest);
    return json(saved);
  }));
  expect(await reconcileSourceOperation("renewed-token", "steward-test")).toEqual(saved);
  expect(pendingSourceOperation("steward-test")).toBeNull();
});

it.each(["capability", "meaning"] as const)("a late %s readback cannot erase a newer uncertain command", async action => {
  const saved = action === "capability" ? await decision() : await meaning();
  const readback = action === "capability" ? await capabilityReadback(saved as Awaited<ReturnType<typeof decision>>) : await detail([saved]);
  const meaningInput = await meaningCommand();
  let complete!: (response: Response) => void; let posts = 0;
  vi.stubGlobal("fetch", vi.fn(async (url: string, options: RequestInit) => {
    if (options.method === "POST") {
      if (++posts === 1) return new Promise<Response>(resolve => { complete = resolve; });
      throw new Error("New command reply lost");
    }
    return json(operationPath(url).startsWith("/v1/source-operation-receipts/") ? saved : readback);
  }));
  const old = action === "capability" ? decideCapability("token", "steward-test", "organization_screening", capabilityCommand) : decideMeaning("token", "steward-test", meaningInput);
  await vi.waitFor(() => expect(posts).toBe(1));
  await reconcileSourceOperation("token", "steward-test");
  const next = action === "capability" ? decideMeaning("token", "steward-test", meaningInput) : decideCapability("token", "steward-test", "organization_screening", capabilityCommand);
  await expect(next).rejects.toThrow("New command reply lost");
  const newer = pendingSourceOperation("steward-test")!;
  complete(json(saved)); expect(await old).toEqual(saved);
  expect(pendingSourceOperation("steward-test")).toEqual(newer);
});

it("a delayed reconciliation cannot clear a new command started after another exact recovery", async () => {
  const saved = await decision();
  vi.stubGlobal("fetch", vi.fn(async () => { throw new Error("Lost reply"); }));
  await expect(decideCapability("token", "steward-test", "organization_screening", capabilityCommand)).rejects.toThrow("Lost reply");
  let finish!: (response: Response) => void; let reads = 0;
  vi.stubGlobal("fetch", vi.fn(async (_url: string, options: RequestInit) => {
    if (options.method === "POST") throw new Error("New uncertain command");
    if (++reads === 1) return new Promise<Response>(resolve => { finish = resolve; });
    return json(saved);
  }));
  const old = reconcileSourceOperation("token", "steward-test");
  await vi.waitFor(() => expect(reads).toBe(1));
  await reconcileSourceOperation("token", "steward-test");
  await expect(decideMeaning("token", "steward-test", await meaningCommand())).rejects.toThrow("New uncertain command");
  const newer = pendingSourceOperation("steward-test");
  finish(json(saved)); await old;
  expect(pendingSourceOperation("steward-test")).toEqual(newer);
});

it.each(["key", "digest", "subject", "action"] as const)("a late first-attempt refusal cannot clear a marker with changed %s", async field => {
  let finish!: (response: Response) => void;
  vi.stubGlobal("fetch", vi.fn(() => new Promise<Response>(resolve => { finish = resolve; })));
  const request = decideCapability("token", "steward-test", "organization_screening", capabilityCommand);
  await vi.waitFor(() => expect(pendingSourceOperation("steward-test")).not.toBeNull());
  const changed = { ...pendingSourceOperation("steward-test")!, [field]: { key: crypto.randomUUID(), digest: "f".repeat(64), subject: "company_directory", action: "meaning" }[field] };
  sessionStorage.setItem("cpdi-source-operation:steward-test", JSON.stringify(changed));
  finish(json({ error: { code: "CAPABILITY_VERSION_CONFLICT" } }, 409));
  await expect(request).rejects.toThrow("CAPABILITY_VERSION_CONFLICT");
  expect(pendingSourceOperation("steward-test")).toEqual(changed);
});

it.each(["capability", "meaning"] as const)("a replaced editor during %s hashing makes no request or marker", async action => {
  let current = true; const input = await meaningCommand();
  const digest = crypto.subtle.digest.bind(crypto.subtle);
  vi.spyOn(crypto.subtle, "digest").mockImplementationOnce(async (...args) => { const value = await digest(...args); current = false; return value; });
  const fetch = vi.fn(); vi.stubGlobal("fetch", fetch);
  const request = action === "capability" ? decideCapability("token", "steward-test", "organization_screening", capabilityCommand, () => current) : decideMeaning("token", "steward-test", input, () => current);
  await expect(request).rejects.toThrow("SOURCE_OPERATION_SCOPE_CHANGED");
  expect(fetch).not.toHaveBeenCalled(); expect(pendingSourceOperation("steward-test")).toBeNull();
});

it.each(["capability", "meaning"] as const)("a replaced editor during %s readback leaves the original marker recoverable", async action => {
  let current = true; const saved = action === "capability" ? await decision() : await meaning();
  const readback = action === "capability" ? await capabilityReadback(saved as Awaited<ReturnType<typeof decision>>) : await detail([saved]);
  vi.stubGlobal("fetch", vi.fn(async (_url: string, options: RequestInit) => { if (options.method === "POST") return json(saved); current = false; return json(readback); }));
  const input = await meaningCommand();
  const request = action === "capability" ? decideCapability("token", "steward-test", "organization_screening", capabilityCommand, () => current) : decideMeaning("token", "steward-test", input, () => current);
  await expect(request).rejects.toThrow("SOURCE_OPERATION_SCOPE_CHANGED");
  expect(pendingSourceOperation("steward-test")?.action).toBe(action);
});

it("keeps a recovery marker if the session changes before the receipt returns", async () => {
  let current = true;
  vi.stubGlobal("fetch", vi.fn(async () => { throw new Error("Lost reply"); }));
  await expect(decideCapability("token", "steward-test", "organization_screening", capabilityCommand)).rejects.toThrow("Lost reply");
  const original = pendingSourceOperation("steward-test"); const saved = await decision();
  vi.stubGlobal("fetch", vi.fn(async () => { current = false; return json(saved); }));
  await expect(reconcileSourceOperation("token", "steward-test", () => current)).rejects.toThrow("SOURCE_OPERATION_SCOPE_CHANGED");
  expect(pendingSourceOperation("steward-test")).toEqual(original);
});

it("retains an uncertain marker after not-found and blocks a different action even at the same digest", async () => {
  vi.stubGlobal("fetch", vi.fn(async () => { throw new Error("Lost reply"); }));
  await expect(decideCapability("token", "steward-test", "organization_screening", capabilityCommand)).rejects.toThrow("Lost reply");
  const original = pendingSourceOperation("steward-test")!;
  vi.stubGlobal("fetch", vi.fn(async () => json({ error: { code: "SOURCE_OPERATION_NOT_FOUND" } }, 404)));
  await expect(reconcileSourceOperation("token", "steward-test")).rejects.toThrow("SOURCE_OPERATION_NOT_FOUND");
  expect(pendingSourceOperation("steward-test")).toEqual(original);
  const changed = { ...original, action: "meaning" };
  sessionStorage.setItem("cpdi-source-operation:steward-test", JSON.stringify(changed));
  const fetch = vi.fn(); vi.stubGlobal("fetch", fetch);
  await expect(decideCapability("token", "steward-test", "organization_screening", capabilityCommand)).rejects.toThrow("SOURCE_OPERATION_RECONCILE_REQUIRED");
  expect(fetch).not.toHaveBeenCalled(); expect(pendingSourceOperation("steward-test")).toEqual(changed);
});
