import { PrivateWorkspaceProvider } from "../src/components/PrivateWorkspace";
// Labelled unit fixtures: never source acceptance, never written into a product DB.
import { afterEach, describe, expect, it, vi } from "vitest";
import { createHash } from "node:crypto";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { buyerResultSchema, buyerScopeSchema, canonicalHash, canonicalJson, dateLabels, endDateLabels, officialBuyerUrl, opportunityEvidencePacket, opportunityEvidenceSchema, readBuyers, saveOpportunitySchema, ScopeEpoch, validateOpportunityEvidence, verifySnapshotHashes, type BuyerSnapshot, type SaveOpportunity } from "../src/opportunities";
import { OpportunityOperation, operationStorageKey } from "../src/opportunity-operation";
import { privateCaseRequest, safePrivateOrigin } from "../src/private-cases";
import { BuyerInspectionDrawer, BuyerObservationDetail, OpportunityEvidenceView } from "../src/components/BuyerEvidence";
import { OpportunityPrivatePanel, privateOperationError } from "../src/components/OpportunityPrivatePanel";
import { BuyerResults, CustomersScreen } from "../src/screens/CustomersScreen";
vi.mock("../src/api", () => ({ api: { geographyList: vi.fn(() => { throw new Error("NO_INITIAL_QUERY_EXPECTED"); }) }, publicReadOptions: () => ({}) }));

const tenant = "unit-tenant";
const testToken = "unit-fixture-only-not-a-credential";
function sorted(value: unknown): unknown {
  if (Array.isArray(value)) return value.map(sorted);
  if (value && typeof value === "object") return Object.fromEntries(Object.entries(value).sort(([a], [b]) => a < b ? -1 : a > b ? 1 : 0).map(([key, item]) => [key, sorted(item)]));
  return value;
}
const hash = (value: unknown) => createHash("sha256").update(JSON.stringify(sorted(value)), "utf8").digest("hex");
function fixture(stage: "plans" | "processes" | "contracts" = "contracts", empty = false) {
  const dataset = { plans: "9sue-ezhx", processes: "p6dx-8zbt", contracts: "jbjy-vk9h" }[stage];
  const rows = empty ? [] : [{
    observation_id: `bo-${hash({ dataset_id: dataset, source_row_id: "unit-row-1" })}`,
    source_row_id: "unit-row-1", record_id: "Unit fixture record", buyer_name: "Unit fixture buyer", buyer_identifier: null,
    buyer_department: null, buyer_city: null, description: "Unit fixture papel & text <script>never execute</script>", classification: null,
    source_status: null, reference_date: "unit date literal", end_date: "unit end literal", source_url: "https://www.datos.gov.co/d/" + dataset,
  }];
  const payload = { schema_version: "buyer-discovery/1", scope: { stage, term: "papel", year: 2026, department: null, limit: 20 }, dataset_id: dataset, source_url: "https://www.datos.gov.co/d/" + dataset, source_revision: "unit-revision-not-source-proof", date_basis: { plans: "plan_year", processes: "first_publication", contracts: "signature" }[stage], geography_basis: stage === "plans" ? "national_only" : "buyer_registration", observed_at: "2026-09-11T00:00:00Z", query_sha256: "a".repeat(64), schema_sha256: "b".repeat(64), projection_sha256: hash(rows), rows, returned_count: rows.length, truncated: false, limitations: ["Unit fixture only; no source coverage claim."] };
  return buyerResultSchema.parse({ snapshot: { ...payload, snapshot_id: `bd-${hash(payload)}` }, cache_state: "fetched" });
}
function intent(snapshot = fixture().snapshot): SaveOpportunity {
  return saveOpportunitySchema.parse({ snapshot_id: snapshot.snapshot_id, observation_ids: [snapshot.rows[0]!.observation_id], title: "Unit private title", offering_kind: "goods", specification: "Unit private specification never in storage", note: "Unit private note" });
}
function evidence(snapshot = fixture().snapshot, request = intent(snapshot)) {
  return { case_id: "unit-case-1", tenant_id: tenant, case_version: 1, snapshot, intent: request, saved_at: "2026-09-11T00:00:00Z", evidence_sha256: hash({ snapshot, intent: request }) };
}
class MemoryStorage {
  values = new Map<string, string>();
  getItem(key: string) { return this.values.get(key) ?? null; }
  setItem(key: string, value: string) { this.values.set(key, value); }
  removeItem(key: string) { this.values.delete(key); }
}
function browser() { vi.stubGlobal("window", { location: { origin: "http://127.0.0.1:18080" } }); }
const jsonResponse = (value: unknown, status = 200) => new Response(JSON.stringify(value), { status, headers: { "Content-Type": "application/json" } });
afterEach(() => { vi.unstubAllGlobals(); vi.restoreAllMocks(); });

describe("buyer contracts and literal scope (unit fixtures)", () => {
  it("validates all three exact sources with independent row/snapshot digests", async () => {
    for (const stage of ["plans", "processes", "contracts"] as const) await verifySnapshotHashes(fixture(stage).snapshot);
    expect(canonicalJson({ z: "á 😀", a: { note: "", specification: "" } })).toBe('{"a":{"note":"","specification":""},"z":"á 😀"}');
    const request = saveOpportunitySchema.parse({ ...intent(), specification: undefined, note: undefined });
    expect(request.specification).toBe(""); expect(request.note).toBe("");
    expect(await canonicalHash(request)).toBe(hash(request));
  });
  it.each(["pa", " papel", "papel  bolsa", "papel%", "papel_bolsa", "https://source.test", "papel;sql", "a\\bc", "a\nbc"])("rejects unsupported public phrase %j", term => {
    expect(buyerScopeSchema.safeParse({ ...fixture().snapshot.scope, term }).success).toBe(false);
  });
  it("rejects unset stage/year/location mismatch, foreign source, date basis and count drift", () => {
    for (const scope of [{ stage: "" }, { year: 2021 }, { year: "2026" }, { stage: "plans", department: "05" }, { department: "" }, { note: "private" }]) expect(buyerScopeSchema.safeParse({ ...fixture().snapshot.scope, ...scope }).success).toBe(false);
    for (const delta of [{ dataset_id: "p6dx-8zbt" }, { date_basis: "plan_year" }, { geography_basis: "national_only" }, { returned_count: 20 }, { truncated: true }, { observed_at: "2026-09-11" }, { secret_extra: true }]) expect(buyerResultSchema.safeParse({ ...fixture(), snapshot: { ...fixture().snapshot, ...delta } }).success).toBe(false);
  });
  it("rejects tampered hashes, duplicate rows, wrong IDs and dangerous source URLs", async () => {
    const snapshot = fixture().snapshot;
    await expect(verifySnapshotHashes({ ...snapshot, projection_sha256: "c".repeat(64) })).rejects.toThrow("HASH_MISMATCH");
    await expect(verifySnapshotHashes({ ...snapshot, snapshot_id: `bd-${"c".repeat(64)}` })).rejects.toThrow("HASH_MISMATCH");
    expect(buyerResultSchema.safeParse({ ...fixture(), snapshot: { ...snapshot, returned_count: 2, rows: [snapshot.rows[0], snapshot.rows[0]] } }).success).toBe(false);
    const wrongRow = { ...snapshot.rows[0]!, observation_id: `bo-${"d".repeat(64)}` };
    const { snapshot_id, ...payload } = { ...snapshot, rows: [wrongRow], projection_sha256: hash([wrongRow]) };
    await expect(verifySnapshotHashes({ ...payload, snapshot_id: `bd-${hash(payload)}` } as BuyerSnapshot)).rejects.toThrow("OBSERVATION_ID");
    for (const url of ["javascript:alert(1)", "https://www.datos.gov.co.attacker.test/", "https://user:pass@www.datos.gov.co/", "http://www.datos.gov.co/", "https://community.secop.gov.co:444/"]) expect(officialBuyerUrl(url)).toBe(false);
  });
  it("sends only public scope and rejects even a valid response for another year", async () => {
    const result = fixture();
    const fetcher = vi.fn(async (url: string, init: RequestInit) => {
      const params = new URL(url, "http://localhost").searchParams;
      expect([...params.keys()].sort()).toEqual(["buyer_channel", "limit", "path", "stage", "term", "year"]);
      expect(init.credentials).toBe("omit"); expect(init.body).toBeUndefined();
      return jsonResponse(result);
    });
    vi.stubGlobal("fetch", fetcher);
    expect(await readBuyers(result.snapshot.scope, new AbortController().signal)).toEqual(result);
    await expect(readBuyers({ ...result.snapshot.scope, year: 2025 }, new AbortController().signal)).rejects.toThrow("SCOPE_MISMATCH");
  });
  it("ignores delayed completion after edits or unmount even when transport ignores abort", async () => {
    const epoch = new ScopeEpoch(); const first = epoch.invalidate();
    let finish!: () => void; const delayed = new Promise<void>(resolve => { finish = resolve; });
    const outputs: string[] = []; const work = delayed.then(() => { if (epoch.current(first)) outputs.push("stale"); });
    epoch.invalidate(); finish(); await work; expect(outputs).toEqual([]);
    const current = epoch.invalidate(); expect(epoch.current(current)).toBe(true); epoch.invalidate(); expect(epoch.current(current)).toBe(false);
  });
});

describe("atomic private opportunity protocol (unit fixtures, no server writes)", () => {
  it("requires 1–10 distinct selected observations and verifies tenant, intent and exact evidence", async () => {
    const request = intent();
    expect(saveOpportunitySchema.safeParse({ ...request, observation_ids: [] }).success).toBe(false);
    expect(saveOpportunitySchema.safeParse({ ...request, observation_ids: Array(11).fill(request.observation_ids[0]) }).success).toBe(false);
    expect(saveOpportunitySchema.safeParse({ ...request, title: "   " }).success).toBe(false);
    await expect(validateOpportunityEvidence(evidence(), "other-tenant")).rejects.toThrow("TENANT_SCOPE");
    await expect(validateOpportunityEvidence(evidence(), tenant, "d".repeat(64))).rejects.toThrow("REQUEST_MISMATCH");
    await expect(validateOpportunityEvidence({ ...evidence(), evidence_sha256: "e".repeat(64) }, tenant)).rejects.toThrow("EVIDENCE_HASH");
    expect(opportunityEvidenceSchema.safeParse({ ...evidence(), intent: { ...request, snapshot_id: `bd-${"e".repeat(64)}` } }).success).toBe(false);
    expect(await validateOpportunityEvidence(evidence(), tenant, hash(request))).toEqual(evidence());
  });
  it("stores no private text/token; ambiguous writes reuse the exact key and original request", async () => {
    browser(); const storage = new MemoryStorage(); const operation = new OpportunityOperation(storage); const request = intent();
    let fail = true; const keys: string[] = [];
    vi.stubGlobal("fetch", vi.fn(async (_url: string, init: RequestInit) => {
      if (init.method === "POST") { keys.push((init.headers as Record<string, string>)["Idempotency-Key"]!); expect(JSON.parse(String(init.body))).toEqual(request); if (fail) throw new Error("UNIT_LOST_RESPONSE"); }
      return jsonResponse(evidence());
    }));
    await expect(operation.save(testToken, tenant, request)).rejects.toThrow();
    const raw = storage.getItem(operationStorageKey)!; expect(Object.keys(JSON.parse(raw)).sort()).toEqual(["digest", "key"]);
    for (const secret of [request.specification, request.note, request.title, testToken, tenant]) expect(raw).not.toContain(secret);
    fail = false; await operation.save(testToken, tenant); expect(keys).toHaveLength(2); expect(keys[0]).toBe(keys[1]); expect(operation.marker()).toBeNull();
  });
  it("reload 404 retains marker, then operation GET and exact case GET reconcile without POST", async () => {
    browser(); const storage = new MemoryStorage(); const operation = new OpportunityOperation(storage); await operation.prepare(intent(), tenant);
    const raw = storage.getItem(operationStorageKey); const reloaded = new OpportunityOperation(storage); let found = false;
    vi.stubGlobal("fetch", vi.fn(async (url: string, init: RequestInit) => {
      expect(init.method).toBe("GET"); const params = new URL(url, "http://localhost").searchParams;
      expect(params.get("path")).not.toContain("?");
      if (params.get("path")?.startsWith("/v1/case-operations/")) expect(params.get("request_sha256")).toBe(hash(intent()));
      return found ? jsonResponse(evidence()) : jsonResponse({ error: { code: "NOT_FOUND" } }, 404);
    }));
    await expect(reloaded.reconcile(testToken, tenant)).rejects.toThrow("NOT_FOUND"); expect(storage.getItem(operationStorageKey)).toBe(raw);
    await expect(reloaded.save(testToken, tenant)).rejects.toThrow("REENTER_EXACT");
    await expect(reloaded.prepare({ ...intent(), note: "changed" }, tenant)).rejects.toThrow("REQUEST_MISMATCH");
    found = true; expect((await reloaded.reconcile(testToken, tenant)).case_id).toBe("unit-case-1"); expect(reloaded.marker()).toBeNull();
  });
  it("failed readback retains case ID; retry performs GET, not another POST", async () => {
    browser(); const operation = new OpportunityOperation(new MemoryStorage()); let failRead = true; let posts = 0;
    vi.stubGlobal("fetch", vi.fn(async (_url: string, init: RequestInit) => { if (init.method === "POST") posts++; else if (failRead) throw new Error("UNIT_READBACK_FAILED"); return jsonResponse(evidence()); }));
    await expect(operation.save(testToken, tenant, intent())).rejects.toThrow(); expect(operation.marker()?.caseId).toBe("unit-case-1");
    failRead = false; await operation.save(testToken, tenant); expect(posts).toBe(1);
  });
  it("storage failures/corruption, cross-tenant memory and concurrent saves fail closed", async () => {
    browser(); const fetcher = vi.fn(); vi.stubGlobal("fetch", fetcher);
    const badStorage = { getItem: () => null, removeItem: () => {}, setItem: () => { throw new Error("STORAGE_BLOCKED"); } };
    await expect(new OpportunityOperation(badStorage).save(testToken, tenant, intent())).rejects.toThrow("STORAGE_BLOCKED"); expect(fetcher).not.toHaveBeenCalled();
    const storage = new MemoryStorage(); storage.setItem(operationStorageKey, '{"title":"forbidden"}'); expect(() => new OpportunityOperation(storage).marker()).toThrow("MARKER_INVALID");
    const op = new OpportunityOperation(new MemoryStorage()); await op.prepare(intent(), tenant); await expect(op.save(testToken, "other-tenant")).rejects.toThrow("REENTER_EXACT");
    let finish!: (value: Response) => void; vi.stubGlobal("fetch", vi.fn(() => new Promise<Response>(resolve => { finish = resolve; })));
    const running = op.save(testToken, tenant); await expect(op.save(testToken, tenant)).rejects.toThrow("OPERATION_RUNNING");
    // Wait only for the bounded unit microtask performing the local hash.
    await vi.waitFor(() => expect(finish).toBeDefined()); finish(jsonResponse({ error: { code: "UNIT_REJECTED" } }, 400)); await expect(running).rejects.toThrow("UNIT_REJECTED"); expect(op.marker()).not.toBeNull();
  });
  it("never sends credentials to an insecure LAN or foreign path", async () => {
    for (const origin of ["http://192.168.1.10", "http://example.test"]) expect(safePrivateOrigin(origin)).toBe(false);
    for (const origin of ["https://cpdi.test", "http://127.0.0.1:18080", "http://localhost:18080"]) expect(safePrivateOrigin(origin)).toBe(true);
    const fetcher = vi.fn(); vi.stubGlobal("fetch", fetcher); vi.stubGlobal("window", { location: { origin: "http://192.168.1.10" } });
    await expect(privateCaseRequest(testToken, "/v1/me")).rejects.toThrow("TRANSPORT"); browser();
    await expect(privateCaseRequest(testToken, "https://foreign.test/v1/me")).rejects.toThrow("PATH_INVALID");
    await expect(privateCaseRequest(testToken, "/v1/cases/from-opportunity", {})).rejects.toThrow("IDEMPOTENCY"); expect(fetcher).not.toHaveBeenCalled();
  });
});

describe("commercial display boundaries (SSR unit fixtures, not browser acceptance)", () => {
  it("inspection action identifies the record and controls a focus-return sheet, not inline detail", () => {
    const result = fixture(); const row = result.snapshot.rows[0]!;
    const html = renderToStaticMarkup(createElement(BuyerResults, { result, selected: [], onSelect: () => {}, onInspect: () => {} }));
    expect(html).toContain('aria-haspopup="dialog"'); expect(html).toContain(`aria-label="Inspeccionar ${row.record_id}"`); expect(html).toContain("buyer-row-actions");
    const onClose = vi.fn(), returnFocus = vi.fn();
    const drawer = BuyerInspectionDrawer({ snapshot: result.snapshot, row, onClose, returnFocus });
    expect(drawer.props.open).toBe(true);
    drawer.props.onOpenChange(false); expect(onClose).toHaveBeenCalledOnce();
    const prevented = vi.fn(); drawer.props.children.props.onCloseAutoFocus({ preventDefault: prevented });
    expect(prevented).toHaveBeenCalledOnce(); expect(returnFocus).toHaveBeenCalledOnce();
    const closed = BuyerInspectionDrawer({ snapshot: result.snapshot, row: null, onClose, returnFocus }); expect(closed.props.open).toBe(false);
    // Radix portal focus-trap/Escape behavior still requires actual browser acceptance.
  });
  it("exports only a verified UTF-8 evidence DTO; roundtrip preserves hashes/private text and no credentials", async () => {
    const snapshot = fixture().snapshot;
    const request = { ...intent(snapshot), specification: "Unit specification á ñ 😀", note: "Unit private note" };
    const original = evidence(snapshot, request);
    const packet = await opportunityEvidencePacket(original);
    expect(packet.filename).toBe("cpdi-opportunity-evidence-unit-case-1-v1.json");
    expect(packet.contentType).toBe("application/json;charset=utf-8");
    const decoded = JSON.parse(new TextDecoder().decode(new TextEncoder().encode(packet.text)));
    expect(decoded).toEqual(original); expect(decoded.evidence_sha256).toBe(hash({ snapshot, intent: request }));
    for (const secret of [testToken, "Authorization", "Bearer ", "credential", "operation_key"]) expect(packet.text).not.toContain(secret);
    await expect(validateOpportunityEvidence(decoded, tenant)).resolves.toEqual(original);
    await expect(opportunityEvidencePacket({ ...original, evidence_sha256: "a".repeat(64) })).rejects.toThrow("EVIDENCE_HASH");
  });
  it("initial customer screen contains no query/selection/default year and sends no request", () => {
    const fetcher = vi.fn(); vi.stubGlobal("fetch", fetcher);
    const html = renderToStaticMarkup(createElement(QueryClientProvider, { client: new QueryClient() }, createElement(PrivateWorkspaceProvider, { children: createElement(CustomersScreen) })));
    expect(fetcher).not.toHaveBeenCalled(); expect(html).toContain("Define tu primera búsqueda"); expect(html).not.toContain("DISTRACOM"); expect(html).not.toContain('value="2026" selected'); expect(html).toContain("Especificación PRIVADA"); expect(html).toContain("Frase pública");
  });
  it("zero results are truthful, source literals escaped, no money or open-deadline inference", () => {
    const html = renderToStaticMarkup(createElement(BuyerResults, { result: fixture("plans", true), selected: [], onSelect: () => {}, onInspect: () => {} }));
    expect(html).toContain("Sin observaciones para este alcance"); expect(html).toContain("No es un total nacional");
    for (const stage of ["plans", "processes", "contracts"] as const) {
      const data = fixture(stage).snapshot;
      const detail = renderToStaticMarkup(createElement(BuyerObservationDetail, { row: data.rows[0]!, snapshot: data }));
      expect(detail).toContain(endDateLabels[stage]); expect(detail).not.toContain("<script>"); expect(detail).toContain("&lt;script&gt;"); expect(detail).toContain("No publicado");
    }
    expect(dateLabels.plan_year).toBe("Año del plan");
  });
  it("requires private auth and never renders success from pending/404 state", () => {
    const html = renderToStaticMarkup(createElement(QueryClientProvider, { client: new QueryClient() }, createElement(PrivateWorkspaceProvider, { children: createElement(OpportunityPrivatePanel) })));
    expect(html).toContain('type="password"'); expect(html).not.toContain("Lectura posterior verificada");
    expect(privateOperationError(new Error("NOT_FOUND"))).toContain("POST demorado"); expect(privateOperationError(new Error("FORBIDDEN"))).toContain("no autorizada");
    const saved = renderToStaticMarkup(createElement(OpportunityEvidenceView, { evidence: evidence() })); expect(saved).toContain("no decisión de cumplimiento"); expect(saved).toContain("se gestionan en el flujo privado del caso");
  });
});


it("refuses private and household channels before a public network request", async () => {
  const fetcher = vi.fn(); vi.stubGlobal("fetch", fetcher);
  for (const channel of ["private_businesses", "households"] as const) {
    await expect(readBuyers(fixture().snapshot.scope, new AbortController().signal, channel)).rejects.toThrow("BUYER_CHANNEL_UNSUPPORTED");
  }
  expect(fetcher).not.toHaveBeenCalled();
});

it.each(["goods", "service", "mixed"] as const)("retains %s buyer intent through private evidence and qualification", async offering_kind => {
  const { opportunityInitialContent } = await import("../src/workflows");
  const context = { schema_version: "buyer-intent/1", buyer_channel: "public_institutions", buyer_industry: { status: "declared", scheme: "CIIU", version: "isolated-test", code: "0000" } };
  const request = saveOpportunitySchema.parse({ ...intent(), offering_kind, specification: "Private ".repeat(625), commercial_context: context });
  const saved = evidence(fixture().snapshot, request);
  const verified = await validateOpportunityEvidence(saved, tenant, hash(request));
  expect(verified.intent.commercial_context).toEqual(context);
  const seeded = opportunityInitialContent(verified, "test-actor");
  expect(seeded.scope.offering_kind).toBe(offering_kind);
  expect(seeded.owner).toBe("test-actor");
  expect(seeded.scope.as_of).toBe(saved.snapshot.observed_at.slice(0, 10));
  expect(seeded.scope.specification).toBe(request.specification);
  expect(seeded.scope.commercial_context).toEqual(context);
  expect(JSON.parse((await opportunityEvidencePacket(verified)).text).intent.commercial_context).toEqual(context);
  expect(saveOpportunitySchema.safeParse({ ...request, commercial_context: { ...context, buyer_channel: "households" } }).success).toBe(false);
  expect(saveOpportunitySchema.parse(intent())).not.toHaveProperty("commercial_context");
});
