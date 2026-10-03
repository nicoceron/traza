// Isolated protocol fixtures only; no customer case or source is created.
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { canonicalHash } from "../src/opportunities";
import { changeEscalation, readEscalationBasis, requestEscalation } from "../src/review-escalations";
import { privateCaseRequest } from "../src/private-cases";
import { initialContent, reconcileWork, validateWork, workPending, type Work } from "../src/workflows";

class Storage { values = new Map<string, string>(); getItem(key: string) { return this.values.get(key) ?? null; } setItem(key: string, value: string) { this.values.set(key, value); } removeItem(key: string) { this.values.delete(key); } }
const scope = { tenant: "test-tenant", actor: "test-actor" }, token = "isolated-test-token";
const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });
beforeEach(() => { vi.stubGlobal("window", { location: { origin: "http://127.0.0.1:18080" } }); vi.stubGlobal("sessionStorage", new Storage()); });
afterEach(() => { vi.unstubAllGlobals(); vi.restoreAllMocks(); });
async function signed(record: Omit<Work, "sha256">) { return validateWork({ ...record, sha256: await canonicalHash(record) }, scope.tenant); }
async function fixture() {
  const content = initialContent(scope.actor);
  content.checks = [{ check_id: "source-check", label: "Isolated check", required: true, execution: "not_requested", identity: "unresolved", outcome: "unavailable", provenance: "customer_record", processing: "analyst_inference", review: "unreviewed", evidence_ids: [], receipt: "", rationale: "", valid_until: null }];
  const policy = { policy_id: "test-policy", revision: 2, sha256: "a".repeat(64) };
  const evidence: Work["evidence"] = [];
  for (const [kind, payload] of [["directory", { name: "Isolated source subject" }], ["policy", policy]] as const) evidence.push({ evidence_id: kind, kind, source_identity: kind, source_revision: "r1", observed_at: "2026-10-02T12:00:00Z", complete: true, payload, sha256: await canonicalHash(payload) });
  const base = await signed({ case_id: "test-case", tenant_id: scope.tenant, kind: "relationship", revision: 2, title: "Isolated", content, evidence, updated_by: scope.actor, updated_at: "2026-10-02T12:00:00Z", decision_by: null, decision_at: null, previous_sha256: "b".repeat(64), reopened_reason: null });
  const next = structuredClone(base);
  const { review: _review, rationale: _rationale, receipt: _receipt, ...check } = content.checks[0]!;
  next.content.tasks = [{ task_id: "review-task", title: "Assigned review", owner: "other-reviewer", due_date: "2026-10-03", status: "open", receipt: "", evidence_ids: [], escalation: {
    schema_version: "review-escalation/1", requested_by: scope.actor, requested_at: base.updated_at, reason: "Review retained evidence", routing_reason: "", assignment_sha256: "c".repeat(64), material_changed: false, superseded_by: null, resolution: null,
    basis: { case_id: base.case_id, revision: base.revision, work_sha256: base.sha256, check_id: check.check_id, check_sha256: await canonicalHash(content.checks[0]), material_sha256: await canonicalHash({ scope: base.content.scope, policy: [policy.policy_id, policy.revision, policy.sha256], check, evidence }), policy_id: policy.policy_id, policy_revision: policy.revision, policy_sha256: policy.sha256, evidence: evidence.map(({ evidence_id, sha256, source_identity, source_revision }) => ({ evidence_id, sha256, source_identity, source_revision })) },
  } }];
  next.content.checks[0]!.review = "escalated";
  const { sha256: _, ...record } = next;
  return { base, work: await signed({ ...record, revision: 3, previous_sha256: base.sha256 }) };
}
const input = { check_id: "source-check", assignee: "other-reviewer", due_date: "2026-10-03", reason: "Review retained evidence" };
it("reads exact historical subject/policy/check/evidence hashes and rejects altered bindings", async () => {
  const { base, work } = await fixture(), entry = work.content.tasks[0]!.escalation!;
  const fetcher = vi.fn(async () => json(base)); vi.stubGlobal("fetch", fetcher);
  await expect(readEscalationBasis(token, work, entry, () => true)).resolves.toEqual(base);
  expect(fetcher.mock.calls).toHaveLength(1);
  for (const field of ["work_sha256", "check_sha256", "material_sha256", "policy_sha256"] as const) {
    const altered = structuredClone(entry); altered.basis[field] = "f".repeat(64);
    await expect(readEscalationBasis(token, work, altered, () => true)).rejects.toThrow("INTEGRITY");
  }
  const altered = structuredClone(entry); altered.basis.evidence[0]!.source_revision = "another";
  await expect(readEscalationBasis(token, work, altered, () => true)).rejects.toThrow("INTEGRITY");
});
it("stops before POST if the session changes during check hashing", async () => {
  const { base } = await fixture(); let current = true;
  const original = crypto.subtle.digest.bind(crypto.subtle);
  vi.spyOn(crypto.subtle, "digest").mockImplementation(async (...args) => { const result = await original(...args); current = false; return result; });
  const fetcher = vi.fn(); vi.stubGlobal("fetch", fetcher);
  await expect(requestEscalation(token, scope, base, input, () => current)).rejects.toThrow("WORK_SCOPE_CHANGED");
  expect(fetcher).not.toHaveBeenCalled(); expect(workPending(scope)).toBeNull();
});
it("keeps a lost request through role refusal and recovers its exact ordinary workflow receipt", async () => {
  const { base, work } = await fixture(); let refusal = false;
  const keys: string[] = [];
  vi.stubGlobal("fetch", vi.fn(async (_url: string, init: RequestInit) => {
    if (init.method === "POST") { keys.push((init.headers as Record<string, string>)["Idempotency-Key"]!); if (refusal) return json({ error: { code: "PERMISSION_DENIED" } }, 403); throw new Error("Committed reply lost"); }
    return json(work);
  }));
  await expect(requestEscalation(token, scope, base, input, () => true)).rejects.toThrow("lost");
  const marker = workPending(scope); refusal = true;
  await expect(requestEscalation(token, scope, base, input, () => true)).rejects.toThrow("PERMISSION_DENIED");
  expect(workPending(scope)).toEqual(marker); expect(keys[0]).toBe(keys[1]);
  await expect(reconcileWork(token, scope)).resolves.toEqual(work); expect(workPending(scope)).toBeNull();
});
it("a pre-admission refusal clears only after authorized exact absence", async () => {
  const { base } = await fixture(); let absent = false;
  vi.stubGlobal("fetch", vi.fn(async (_url: string, init: RequestInit) => init.method === "POST" ? json({ error: { code: "ESCALATION_REVIEWER_UNAVAILABLE" } }, 422) : json({ error: { code: absent ? "WORK_OPERATION_NOT_FOUND" : "PERMISSION_DENIED" } }, absent ? 404 : 403)));
  await expect(requestEscalation(token, scope, base, input, () => true)).rejects.toThrow("REVIEWER_UNAVAILABLE");
  expect(workPending(scope)).not.toBeNull(); absent = true;
  await expect(requestEscalation(token, scope, base, input, () => true)).rejects.toThrow("REVIEWER_UNAVAILABLE");
  expect(workPending(scope)).toBeNull();
});
it("does not send task mutation after a late historical read for an old session", async () => {
  const { base, work } = await fixture(); let current = true;
  const fetcher = vi.fn(async () => { current = false; return json(base); }); vi.stubGlobal("fetch", fetcher);
  await expect(changeEscalation(token, scope, work, "review-task", { action: "cancel", reason: "Recorded cancellation" }, () => current)).rejects.toThrow("WORK_SCOPE_CHANGED");
  expect(fetcher).toHaveBeenCalledTimes(1); expect(workPending(scope)).toBeNull();
});
it("rejects GET, extra descendants and queries for command-only private paths", async () => {
  const fetcher = vi.fn(); vi.stubGlobal("fetch", fetcher);
  for (const path of ["/v1/workflows/test-case/review-escalations", "/v1/workflows/test-case/review-escalations/review-task"]) {
    await expect(privateCaseRequest(token, path)).rejects.toThrow("PRIVATE_QUERY_INVALID");
    await expect(privateCaseRequest(token, path + "?revision=1", {}, crypto.randomUUID())).rejects.toThrow("PRIVATE_QUERY_INVALID");
  }
  await expect(privateCaseRequest(token, "/v1/workflows/test-case/review-escalations/task/extra", {}, crypto.randomUUID())).rejects.toThrow("PRIVATE_PATH_INVALID");
  expect(fetcher).not.toHaveBeenCalled();
});
