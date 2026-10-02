// Isolated client fixtures: no customer data or real provider requests.
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { ScreeningOutcome } from "../src/components/ScreeningPanel";
import { UsageAdmission } from "../src/components/BatchAdmission";
import { canonicalHash } from "../src/opportunities";
import { privateCaseRequest } from "../src/private-cases";
import { executeScreening, pendingScreening, prepareScreening, reconcileScreening, screeningSources, type ScreeningOperation } from "../src/screening";
import { initialContent, validateWork, type Work } from "../src/workflows";

class Storage {
  values = new Map<string, string>();
  getItem(key: string) { return this.values.get(key) ?? null; }
  setItem(key: string, value: string) { this.values.set(key, value); }
  removeItem(key: string) { this.values.delete(key); }
}
const scope = { tenant: "tenant-test", actor: "actor-test", caseId: "case-test" };
const token = "isolated-operator-token", current = () => true;
const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });
const failure = (code: string, status = 409) => json({ error: { code } }, status);
const route = (url: string) => new URL(url, "https://app.example.test").searchParams.get("path")!;
async function hashed<T extends object>(raw: T) { return { ...raw, sha256: await canonicalHash(raw) }; }
async function work(revision = 1, title = "Isolated case"): Promise<Work> {
  return validateWork(await hashed({ case_id: scope.caseId, tenant_id: scope.tenant, kind: "relationship", revision, title, content: initialContent(scope.actor), evidence: [], updated_by: scope.actor, updated_at: "2026-10-02T12:00:00Z", decision_by: null, decision_at: null, previous_sha256: revision > 1 ? "b".repeat(64) : null, reopened_reason: null }), scope.tenant);
}
const refusal = { code: "USAGE_BUDGET_EXHAUSTED", budget_id: "budget:workspace:workspace:billable_units", scope: "workspace", credential_id: null, metric: "billable_units", period: "2026-10", limit: 0, consumed: 0, reserved: 0, required: 1 };
async function admission(admitted = true) {
  const budget = await hashed({ schema_version: "usage-budget/1", budget_id: refusal.budget_id, tenant_id: scope.tenant, revision: 1, scope: "workspace", credential_id: null, metric: "billable_units", period: "calendar_month", limit: admitted ? 10 : 0, reason: "Isolated testing allowance", updated_by: scope.actor, updated_at: "2026-10-02T12:00:00Z", previous_sha256: null });
  return { period: "2026-10", units: 1, admitted, refusal: admitted ? null : refusal, budgets: [{ budget, period: "2026-10", consumed: 0, reserved: 0, remaining: admitted ? 10 : 0, state: admitted ? "within_budget" : "exhausted" }] };
}
async function preview(value: Work, admitted = true) {
  const response = await admission(admitted);
  vi.stubGlobal("fetch", vi.fn(async (url: string) => { expect(route(url)).toBe("/v1/usage/admission"); return json(response); }));
  return prepareScreening(token, scope, value, current);
}
async function receipt(state: ScreeningOperation["state"], saved: Work | null = null, overrides = {}) {
  const marker = pendingScreening(scope)!;
  const keyHash = await canonicalHash(marker.key);
  const unknown = ["failed", "cancelled", "interrupted"].includes(state);
  const usage = state === "running" ? null : await hashed({ schema_version: "usage-attempt/1", attempt_id: "attempt-test", tenant_id: scope.tenant, logical_key: `screening:${keyHash}`, attempt_number: 1, workflow: "interactive_screening", resource_id: scope.caseId, case_id: scope.caseId, case_revision: saved?.revision ?? 1, outcome: state, units: Number(state === "completed"), already_billed: false, source_calls: unknown ? null : state === "refused" || state === "reused" ? 0 : 1, sources: [], principal_id: scope.actor, initiator: "member", credential_id: null, trace_id: "trace-test", error_code: unknown ? "SCREENING_OPERATION_FAILED" : null, refusal: state === "refused" ? refusal : null, period: "2026-10", occurred_at: "2026-10-02T12:00:00Z", ...overrides });
  return { schema_version: "screening-operation/1", operation_key_sha256: keyHash, request_sha256: marker.digest, case_id: scope.caseId, expected_revision: 1, state, lease_expires_at: state === "running" ? "2026-10-02T12:05:00Z" : null, lease_expired: false, work_revision: saved?.revision ?? null, work_sha256: saved?.sha256 ?? null, usage };
}
async function uncertain(value: Work) {
  const checked = await preview(value);
  vi.stubGlobal("fetch", vi.fn(async (_url: string, options: RequestInit) => options.method === "POST" ? Promise.reject(new Error("Connection lost")) : failure("SCREENING_OPERATION_NOT_FOUND", 404)));
  await expect(executeScreening(token, scope, value, checked, current)).rejects.toThrow("Connection lost");
  return pendingScreening(scope)!;
}
beforeEach(() => { vi.stubGlobal("window", { location: { origin: "https://app.example.test" } }); vi.stubGlobal("sessionStorage", new Storage()); });
afterEach(() => { vi.unstubAllGlobals(); vi.restoreAllMocks(); });

it("requires a fresh admitted preview bound to this actor, case, revision and hash before execution", async () => {
  const value = await work(), refused = await preview(value, false);
  expect(refused.admission.refusal?.limit).toBe(0);
  const fetcher = vi.fn(); vi.stubGlobal("fetch", fetcher);
  await expect(executeScreening(token, scope, value, refused, current)).rejects.toThrow("SCREENING_ADMISSION_REQUIRED");
  const admitted = { ...refused, admission: { ...refused.admission, admitted: true, refusal: null } };
  for (const checked of [{ ...admitted, checkedAt: Date.now() - 61_000 }, { ...admitted, sha256: "a".repeat(64) }, { ...admitted, revision: 2 }, { ...admitted, scope: JSON.stringify([scope.tenant, "different-actor", scope.caseId]) }]) {
    await expect(executeScreening(token, scope, value, checked, current)).rejects.toThrow("SCREENING_ADMISSION_REQUIRED");
  }
  expect(fetcher).not.toHaveBeenCalled(); expect(pendingScreening(scope)).toBeNull();
});

it("retains uncertain writes, rejects new intent and retries the same key before exact immutable readback", async () => {
  const value = await work(), marker = await uncertain(value), saved = await work(2);
  expect(Object.keys(JSON.parse([...(sessionStorage as unknown as Storage).values.values()][0]!)).sort()).toEqual(["digest", "key"]);
  await expect(executeScreening(token, scope, saved, null, current)).rejects.toThrow("SCREENING_RECONCILE_REQUIRED");
  const operation = await receipt("completed", saved), calls: string[] = [];
  vi.stubGlobal("fetch", vi.fn(async (url: string, options: RequestInit) => {
    calls.push(route(url));
    expect(options.cache).toBe("no-store"); expect(options.credentials).toBe("omit");
    if (options.method === "POST") { expect((options.headers as Record<string, string>)["Idempotency-Key"]).toBe(marker.key); expect(JSON.parse(String(options.body))).toEqual({ expected_revision: 1 }); return json(saved); }
    if (route(url).includes("screening-operations")) return json(operation);
    expect(new URL(url, "https://app.example.test").searchParams.get("revision")).toBe("2");
    expect(pendingScreening(scope)).toEqual(marker); return json(saved);
  }));
  await expect(executeScreening(token, scope, value, null, current)).resolves.toMatchObject({ work: saved, operation: { state: "completed" } });
  expect(calls).toHaveLength(3); expect(pendingScreening(scope)).toBeNull();
});

it("retains receipt on foreign actor, changed digest or mismatched work readback", async () => {
  const value = await work(), marker = await uncertain(value), saved = await work(2), changed = await work(2, "Changed record");
  for (const operation of [await receipt("completed", saved, { principal_id: "different-actor" }), { ...await receipt("completed", saved), request_sha256: "a".repeat(64) }]) {
    vi.stubGlobal("fetch", vi.fn(async () => json(operation)));
    await expect(reconcileScreening(token, scope, current)).rejects.toThrow(/MISMATCH/);
    expect(pendingScreening(scope)).toEqual(marker);
  }
  const operation = await receipt("completed", saved);
  vi.stubGlobal("fetch", vi.fn(async (url: string) => json(route(url).includes("screening-operations") ? operation : changed)));
  await expect(reconcileScreening(token, scope, current)).rejects.toThrow("SCREENING_WORK_READBACK_MISMATCH");
  expect(pendingScreening(scope)).toEqual(marker);
  vi.stubGlobal("fetch", vi.fn(async (url: string) => json(route(url).includes("screening-operations") ? operation : saved)));
  await expect(reconcileScreening(token, scope, current)).resolves.toMatchObject({ work: saved });
  expect(pendingScreening(scope)).toBeNull();
});

it("cannot clear an operation or deliver private results after actor/session/request scope changes", async () => {
  const value = await work(), marker = await uncertain(value), operation = await receipt("failed");
  let active = true;
  vi.stubGlobal("fetch", vi.fn(async () => { active = false; return json(operation); }));
  await expect(reconcileScreening(token, scope, () => active)).rejects.toThrow("SCREENING_SCOPE_CHANGED");
  expect(pendingScreening(scope)).toEqual(marker);
  for (const changed of [{ ...scope, actor: "another-actor" }, { ...scope, tenant: "another-tenant" }, { ...scope, caseId: "another-case" }]) expect(pendingScreening(changed)).toBeNull();
  active = true;
  const response = await admission();
  vi.stubGlobal("fetch", vi.fn(async () => { active = false; return json(response); }));
  await expect(prepareScreening(token, scope, value, () => active)).rejects.toThrow("SCREENING_SCOPE_CHANGED");
});

it("does not clear a newer marker when an older response arrives", async () => {
  const value = await work(), original = await uncertain(value), operation = await receipt("failed"), newer = { ...original, key: crypto.randomUUID() };
  vi.stubGlobal("fetch", vi.fn(async () => { const storage = sessionStorage as unknown as Storage; storage.setItem([...storage.values.keys()][0]!, JSON.stringify(newer)); return json(operation); }));
  await expect(reconcileScreening(token, scope, current)).rejects.toThrow("SCREENING_PENDING_CHANGED");
  expect(pendingScreening(scope)).toEqual(newer);
});

it("shows a persisted refusal after changed server quotas without treating it as execution success", async () => {
  const value = await work(), checked = await preview(value);
  let posts = 0;
  vi.stubGlobal("fetch", vi.fn(async (_url: string, options: RequestInit) => {
    if (options.method === "POST") { posts++; return failure("USAGE_BUDGET_EXHAUSTED", 422); }
    return json(await receipt("refused"));
  }));
  const result = await executeScreening(token, scope, value, checked, current);
  expect(result.work).toBeNull(); expect(result.operation.usage).toMatchObject({ outcome: "refused", units: 0, source_calls: 0, refusal: { limit: 0 } });
  expect(pendingScreening(scope)).toBeNull(); expect(posts).toBe(1);
  const html = renderToStaticMarkup(createElement(ScreeningOutcome, { result }));
  expect(html).toContain("Rechazada por presupuesto"); expect(html).toContain("Cuota insuficiente"); expect(html).not.toContain("guardada y verificada");
  await expect(executeScreening(token, scope, value, null, current)).rejects.toThrow("SCREENING_ADMISSION_REQUIRED");
});

it.each(["running", "failed", "cancelled", "interrupted"] as const)("renders %s without implying completed work or known zero source calls", async state => {
  const value = await work(); await uncertain(value);
  const operation = await receipt(state) as ScreeningOperation;
  const html = renderToStaticMarkup(createElement(ScreeningOutcome, { result: { operation, work: null } }));
  expect(html).not.toContain("Completada"); expect(html).not.toContain("guardada y verificada");
  if (state === "running") { expect(html).toContain("Pendiente"); expect(html).not.toContain("Unidades:"); }
  else { expect(html).toContain("Unidades: 0"); expect(html).toContain("desconocidas"); }
});

it("renders actual admission limits and reservations with no monetary estimate", async () => {
  const value = await work(), checked = await preview(value, false);
  const html = renderToStaticMarkup(createElement(UsageAdmission, { value: checked.admission, kind: "screening" }));
  expect(html).toContain("unidad lógica solicitada para este caso"); expect(html).toContain("Cuota insuficiente");
  expect(html).toContain("Reservadas"); expect(html).toContain("Precio monetario no configurado");
  expect(html).not.toContain("revisiones independientes");
});

it.each(["cancelled", "interrupted"] as const)("reconciles a running operation to %s without launching another source request", async state => {
  const value = await work(); await uncertain(value);
  const running = await receipt("running"), terminal = await receipt(state), calls: string[] = [];
  vi.stubGlobal("fetch", vi.fn(async (url: string, options: RequestInit) => {
    calls.push(route(url));
    if (options.method === "POST") { expect(JSON.parse(String(options.body))).toMatchObject({ action: state === "cancelled" ? "cancel" : "reconcile" }); return json(terminal); }
    return json(running);
  }));
  const result = await reconcileScreening(token, scope, current, state === "cancelled" ? "cancel" : "reconcile");
  expect(result.operation.state).toBe(state); expect(result.operation.usage).toMatchObject({ units: 0, source_calls: null });
  expect(calls).toHaveLength(2); expect(calls.every(path => path.startsWith("/v1/screening-operations/"))).toBe(true); expect(pendingScreening(scope)).toBeNull();
});

it("keeps a running operation pending until an authorized terminal receipt exists", async () => {
  const value = await work(), checked = await preview(value);
  vi.stubGlobal("fetch", vi.fn(async (_url: string, options: RequestInit) => options.method === "POST" ? failure("SCREENING_OPERATION_RUNNING") : json(await receipt("running"))));
  const result = await executeScreening(token, scope, value, checked, current);
  expect(result).toMatchObject({ operation: { state: "running", usage: null }, work: null }); expect(pendingScreening(scope)).not.toBeNull();
});

it.each(["partial", "reused"] as const)("verifies the %s receipt and immutable result without charging a completed unit", async state => {
  const value = await work(), saved = await work(2); await uncertain(value);
  const operation = await receipt(state, saved);
  vi.stubGlobal("fetch", vi.fn(async (url: string) => json(route(url).includes("screening-operations") ? operation : saved)));
  const result = await reconcileScreening(token, scope, current);
  expect(result.operation.usage).toMatchObject({ outcome: state, units: 0 }); expect(result.work).toEqual(saved);
  expect(pendingScreening(scope)).toBeNull();
});

it("rejects correctly hashed receipts with contradictory accounting instead of presenting a false result", async () => {
  const value = await work(), saved = await work(2), marker = await uncertain(value);
  for (const operation of [await receipt("failed", null, { source_calls: 0 }), await receipt("partial", saved, { units: 1 }), await receipt("completed", saved, { case_revision: 1 }), await receipt("refused", null, { refusal: null })]) {
    vi.stubGlobal("fetch", vi.fn(async () => json(operation)));
    await expect(reconcileScreening(token, scope, current)).rejects.toThrow("SCREENING_USAGE_MISMATCH");
    expect(pendingScreening(scope)).toEqual(marker);
  }
});

it("keeps legacy workflow recovery as a prerequisite for a new screening operation", async () => {
  const value = await work(), checked = await preview(value), legacy = { key: crypto.randomUUID(), digest: "a".repeat(64) };
  sessionStorage.setItem("cpdi.workflow.operation.v1", JSON.stringify(legacy));
  const fetcher = vi.fn(); vi.stubGlobal("fetch", fetcher);
  await expect(executeScreening(token, scope, value, checked, current)).rejects.toThrow("WORK_RECONCILE_PENDING_OPERATION");
  expect(fetcher).not.toHaveBeenCalled(); expect(pendingScreening(scope)).toBeNull();
  expect(JSON.parse(sessionStorage.getItem("cpdi.workflow.operation.v1")!)).toEqual(legacy);
});

it.each(["VERSION_CONFLICT", "WORK_SCREENING_SCOPE_INVALID", "WORK_POLICY_NO_AUTOMATIC_CHECKS", "WORK_POLICY_SOURCE_SCOPE_INVALID", "REQUEST_VALIDATION_FAILED"])("clears %s only with an authorized operation-not-found read", async code => {
  const value = await work(), checked = await preview(value);
  vi.stubGlobal("fetch", vi.fn(async (_url: string, options: RequestInit) => options.method === "POST" ? failure(code) : failure("SCREENING_OPERATION_NOT_FOUND", 404)));
  await expect(executeScreening(token, scope, value, checked, current)).rejects.toThrow(code); expect(pendingScreening(scope)).toBeNull();
});

it.each([["UNAUTHORIZED", 401], ["PERMISSION_DENIED", 403], ["RATE_LIMITED", 429], ["INTERNAL_ERROR", 500], ["ORG_READS_DISABLED", 503]])("retains %s even when receipt lookup has no record", async (code, status) => {
  const value = await work(), checked = await preview(value);
  vi.stubGlobal("fetch", vi.fn(async (_url: string, options: RequestInit) => options.method === "POST" ? failure(String(code), Number(status)) : failure("SCREENING_OPERATION_NOT_FOUND", 404)));
  await expect(executeScreening(token, scope, value, checked, current)).rejects.toThrow(String(code)); expect(pendingScreening(scope)).not.toBeNull();
});

it("resolves a post-admission version failure through its persisted terminal receipt", async () => {
  const value = await work(), checked = await preview(value);
  vi.stubGlobal("fetch", vi.fn(async (_url: string, options: RequestInit) => options.method === "POST" ? failure("VERSION_CONFLICT") : json(await receipt("failed"))));
  const result = await executeScreening(token, scope, value, checked, current);
  expect(result.operation.state).toBe("failed"); expect(result.work).toBeNull(); expect(pendingScreening(scope)).toBeNull();
});

it("does not mistake an unavailable operation read for authorized absence", async () => {
  const value = await work(), checked = await preview(value);
  vi.stubGlobal("fetch", vi.fn(async (_url: string, options: RequestInit) => options.method === "POST" ? failure("VERSION_CONFLICT") : failure("SCREENING_OPERATION_NOT_FOUND", 500)));
  await expect(executeScreening(token, scope, value, checked, current)).rejects.toThrow("VERSION_CONFLICT");
  expect(pendingScreening(scope)).not.toBeNull();
});

it("respects the exact pinned policy source scope, including policies with no automatic checks", async () => {
  const value = await work(); expect(await screeningSources(value)).toEqual(["OFAC_SDN", "UN_SECURITY_COUNCIL"]);
  const policy = await hashed({ schema_version: "review-policy/1", policy_id: "policy-test", tenant_id: scope.tenant, revision: 1, status: "published", content: { name: "Isolated policy", purpose: "Test only", jurisdiction: "Colombia", subject_type: "legal_entity", change_reason: "Isolated test", independent_reviewer: true, review_role: "reviewer", priority_rule: "mandatory_gaps_then_candidate_findings_then_routine/1", checks: [{ check_id: "source-UN", source_id: "UN_SECURITY_COUNCIL", label: "UN test source", requirement: "required", collection: "existing_reader", freshness_hours: 24, rationale: "Test only" }] }, updated_by: scope.actor, updated_at: "2026-10-02T00:00:00Z", previous_sha256: null });
  const withPolicy = { ...value, evidence: [{ evidence_id: "policy-test", kind: "policy", payload: policy } as unknown as Work["evidence"][number]] };
  expect(await screeningSources(withPolicy)).toEqual(["UN_SECURITY_COUNCIL"]);
  const { sha256, ...raw } = policy;
  const excluded = await hashed({ ...raw, content: { ...raw.content, checks: raw.content.checks.map(check => ({ ...check, requirement: "not_applicable" })) } });
  await expect(screeningSources({ ...withPolicy, evidence: [{ ...withPolicy.evidence[0]!, payload: excluded }] })).rejects.toThrow("WORK_POLICY_NO_AUTOMATIC_CHECKS");
});

it("allows only the exact private screening receipt methods and digest query", async () => {
  const path = `/v1/screening-operations/${crypto.randomUUID()}`, fetcher = vi.fn(async () => json({})); vi.stubGlobal("fetch", fetcher);
  for (const invalid of [path, `${path}?request_sha256=short`, `${path}?request_sha256=${"a".repeat(64)}&tenant_id=other`, `${path}/reconcile?request_sha256=${"a".repeat(64)}`]) await expect(privateCaseRequest(token, invalid)).rejects.toThrow("PRIVATE_QUERY_INVALID");
  await expect(privateCaseRequest(token, `${path}?request_sha256=${"a".repeat(64)}`, {})).rejects.toThrow("PRIVATE_QUERY_INVALID");
  expect(fetcher).not.toHaveBeenCalled();
});
