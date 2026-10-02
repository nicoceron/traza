// Isolated fixtures; no customer workspace or live source access.
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { assignmentInputSchema, prepareAssignment, previewAssignment, readAssignmentMarker, reconcileAssignment, sendAssignment, type AssignmentPreview } from "../src/case-assignment";
import { AssignmentReview, AssignmentResult } from "../src/components/CaseAssignmentPanel";
import { canonicalHash } from "../src/opportunities";
import { initialContent, validateWork } from "../src/workflows";

class Storage {
  values = new Map<string, string>();
  getItem(key: string) { return this.values.get(key) ?? null; }
  setItem(key: string, value: string) { this.values.set(key, value); }
  removeItem(key: string) { this.values.delete(key); }
}
const scope = { tenant: "tenant-test", actor: "actor-test", token: "isolated-operator-token" };
const id = "case-test", owner = "member-test", at = "2026-10-02T12:00:00Z";
const route = (url: string) => new URL(url, "https://app.example.test").searchParams.get("path")!;
const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });
const failure = (code: string, status = 409) => json({ error: { code } }, status);
const hashed = async <T extends object>(raw: T) => ({ ...raw, sha256: await canonicalHash(raw) });
async function fixture() {
  const prior = await hashed({ case_id: id, tenant_id: scope.tenant, kind: "relationship", revision: 1, title: "Private review title", content: initialContent(scope.actor), evidence: [], updated_by: scope.actor, updated_at: at, decision_by: null, decision_at: null, previous_sha256: null, reopened_reason: null });
  const { sha256: _priorHash, ...priorBody } = prior;
  const saved = await validateWork(await hashed({ ...priorBody, revision: 2, content: { ...prior.content, owner }, previous_sha256: prior.sha256 }), scope.tenant);
  const input = { target_owner: owner, items: [{ case_id: id, revision: 1, sha256: prior.sha256 }] };
  const preview = await hashed({ schema_version: "case-assignment-preview/1" as const, tenant_id: scope.tenant, principal_id: scope.actor, target_owner: owner, target_membership_sha256: "b".repeat(64), items: [{ ...input.items[0]!, title: prior.title, owner: scope.actor, decision: "pending" }], effect: "owner_only_preserve_tasks_and_decision" as const });
  const marker = await prepareAssignment(scope, preview);
  const receipt = await hashed({ schema_version: "case-assignment-receipt/1" as const, tenant_id: scope.tenant, principal_id: scope.actor, target_owner: owner, target_membership_sha256: preview.target_membership_sha256, operation_key_sha256: await canonicalHash(marker.key), request_sha256: marker.digest, preview_sha256: preview.sha256, items: [{ case_id: id, revision: 2, sha256: saved.sha256, previous_revision: 1, previous_sha256: prior.sha256, previous_owner: scope.actor }], recorded_at: at });
  return { input, preview, marker, saved, receipt };
}
async function uncertain(marker: Awaited<ReturnType<typeof fixture>>["marker"]) {
  vi.stubGlobal("fetch", vi.fn(async (_url: string, options: RequestInit) => options.method === "POST" ? Promise.reject(new Error("Lost response")) : failure("ASSIGNMENT_OPERATION_NOT_FOUND", 404)));
  await expect(sendAssignment(scope, marker)).rejects.toThrow("Lost response");
  expect(await readAssignmentMarker(scope)).toEqual(marker);
}
beforeEach(() => { vi.stubGlobal("window", { location: { origin: "https://app.example.test" } }); vi.stubGlobal("sessionStorage", new Storage()); });
afterEach(() => { vi.unstubAllGlobals(); vi.restoreAllMocks(); });

it("previews one finite sorted set with current scope and the full hash verified", async () => {
  const { input, preview } = await fixture();
  const fetcher = vi.fn(async (url: string, options: RequestInit) => {
    expect(route(url)).toBe("/v1/case-assignments/preview"); expect(options.method).toBe("POST");
    expect(JSON.parse(String(options.body))).toEqual(input); expect((options.headers as Record<string, string>)["Idempotency-Key"]).toBeTruthy();
    return json(preview);
  }); vi.stubGlobal("fetch", fetcher);
  expect(await previewAssignment(scope, input)).toEqual(preview);
  expect(assignmentInputSchema.safeParse({ ...input, items: [] }).success).toBe(false);
  expect(assignmentInputSchema.safeParse({ ...input, items: [...input.items, ...input.items] }).success).toBe(false);
  expect(assignmentInputSchema.safeParse({ ...input, all_matching: true }).success).toBe(false);
  vi.stubGlobal("fetch", vi.fn(async () => json({ ...preview, principal_id: "other-actor" })));
  await expect(previewAssignment(scope, input)).rejects.toThrow("ASSIGNMENT_PREVIEW_INVALID");
});

it("only persists command identifiers, revisions and hashes under actor/token/session scope", async () => {
  const { marker, preview } = await fixture(); await uncertain(marker);
  const storage = sessionStorage as unknown as Storage;
  const bytes = JSON.stringify([...storage.values.entries()]);
  expect(bytes).not.toContain("Private review title"); expect(bytes).not.toContain(scope.token);
  expect(await readAssignmentMarker({ ...scope, actor: "other-actor" })).toBeNull();
  expect(await readAssignmentMarker({ ...scope, tenant: "other-tenant" })).toBeNull();
  expect(await readAssignmentMarker({ ...scope, token: "rotated-token" })).toBeNull();
  expect(await readAssignmentMarker({ ...scope, session: "another-session" })).toBeNull();
  await expect(prepareAssignment(scope, preview)).rejects.toThrow("ASSIGNMENT_PENDING");
  await expect(sendAssignment(scope, { ...marker, key: crypto.randomUUID() })).rejects.toThrow("ASSIGNMENT_PENDING");
});

it("retries precisely the retained command and clears only after exact receipt and work readback", async () => {
  const { marker, receipt, saved } = await fixture(); await uncertain(marker);
  const calls: string[] = [];
  vi.stubGlobal("fetch", vi.fn(async (url: string, options: RequestInit) => {
    calls.push(route(url));
    if (options.method === "POST") { expect(JSON.parse(String(options.body))).toEqual(marker.body); expect((options.headers as Record<string, string>)["Idempotency-Key"]).toBe(marker.key); return json(receipt); }
    if (route(url).startsWith("/v1/case-assignment-operations/")) return json(receipt);
    expect(new URL(url, "https://app.example.test").searchParams.get("revision")).toBe("2");
    expect(await readAssignmentMarker(scope)).toEqual(marker); return json(saved);
  }));
  expect(await sendAssignment(scope, marker)).toEqual(receipt);
  expect(calls).toHaveLength(3); expect(await readAssignmentMarker(scope)).toBeNull();
});

it.each(["actor", "digest", "case", "result_hash", "work_hash"])("does not release an uncertain command on wrong %s binding", async field => {
  const { marker, receipt, saved } = await fixture(); await uncertain(marker);
  const { sha256: _hash, ...raw } = receipt;
  const wrong = await hashed({ ...raw, ...(field === "actor" ? { principal_id: "other-actor" } : field === "digest" ? { request_sha256: "a".repeat(64) } : {}), items: receipt.items.map(item => ({ ...item, ...(field === "case" ? { case_id: "other-case" } : field === "result_hash" ? { sha256: "a".repeat(64) } : {}) })) });
  vi.stubGlobal("fetch", vi.fn(async (url: string) => json(route(url).startsWith("/v1/case-assignment-operations/") ? wrong : field === "work_hash" ? { ...saved, sha256: "a".repeat(64) } : saved)));
  await expect(reconcileAssignment(scope, marker)).rejects.toThrow(); expect(await readAssignmentMarker(scope)).toEqual(marker);
});

it.each([401, 403, 429, 500, 503])("keeps command on %s even if operation is missing", async status => {
  const { marker } = await fixture();
  vi.stubGlobal("fetch", vi.fn(async (_url: string, options: RequestInit) => options.method === "POST" ? failure("ASSIGNMENT_CASE_CHANGED", status) : failure("ASSIGNMENT_OPERATION_NOT_FOUND", 404)));
  await expect(sendAssignment(scope, marker)).rejects.toThrow(); expect(await readAssignmentMarker(scope)).toEqual(marker);
});

it("clears a proven precommit conflict only with an authorized missing receipt", async () => {
  const { marker } = await fixture();
  for (const status of [401, 403, 500]) {
    vi.stubGlobal("fetch", vi.fn(async (_url: string, options: RequestInit) => options.method === "POST" ? failure("ASSIGNMENT_CASE_CHANGED") : failure("ASSIGNMENT_OPERATION_NOT_FOUND", status)));
    await expect(sendAssignment(scope, marker)).rejects.toThrow(); expect(await readAssignmentMarker(scope)).toEqual(marker);
  }
  vi.stubGlobal("fetch", vi.fn(async (_url: string, options: RequestInit) => options.method === "POST" ? failure("ASSIGNMENT_CASE_CHANGED") : failure("ASSIGNMENT_OPERATION_NOT_FOUND", 404)));
  await expect(sendAssignment(scope, marker)).rejects.toThrow("ASSIGNMENT_CASE_CHANGED"); expect(await readAssignmentMarker(scope)).toBeNull();
});

it("never posts when the captured actor/session is no longer current", async () => {
  const { marker } = await fixture(); const fetcher = vi.fn(); vi.stubGlobal("fetch", fetcher);
  await expect(sendAssignment(scope, marker, () => false)).rejects.toThrow("ASSIGNMENT_SCOPE_CHANGED");
  expect(fetcher).not.toHaveBeenCalled(); expect(await readAssignmentMarker(scope)).toBeNull();
});

it("displays finite review, preserved tasks and decisions, exact hashes and verified receipt", async () => {
  const { preview, receipt } = await fixture();
  const review = renderToStaticMarkup(createElement(AssignmentReview, { value: preview as AssignmentPreview }));
  expect(review).toContain("exactamente 1 casos"); expect(review).toContain("todos juntos o ninguno");
  expect(review).toContain("Se conservan las tareas"); expect(review).toContain(preview.items[0]!.sha256);
  expect(renderToStaticMarkup(createElement(AssignmentResult, { value: receipt }))).toContain(receipt.items[0]!.sha256);
});

it("does not replace one pending command when two confirmations race in the same session", async () => {
  const { marker } = await fixture(), second = { ...marker, key: crypto.randomUUID() };
  const posted: string[] = [];
  vi.stubGlobal("fetch", vi.fn(async (_url: string, options: RequestInit) => {
    if (options.method === "POST") { posted.push((options.headers as Record<string, string>)["Idempotency-Key"]!); throw new Error("Lost response"); }
    return failure("ASSIGNMENT_OPERATION_NOT_FOUND", 404);
  }));
  const results = await Promise.allSettled([sendAssignment(scope, marker), sendAssignment(scope, second)]);
  expect(results.every(result => result.status === "rejected")).toBe(true);
  expect(posted).toHaveLength(1); expect((await readAssignmentMarker(scope))?.key).toBe(posted[0]);
});
