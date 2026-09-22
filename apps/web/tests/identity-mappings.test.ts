import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { canonicalHash } from "../src/opportunities";
import { mutateIdentity, pendingIdentity, readIdentity, reconcileIdentity, validateIdentity, type IdentityCommand } from "../src/identity-mappings";

class Storage { values = new Map<string, string>(); getItem(key: string) { return this.values.get(key) ?? null; } setItem(key: string, value: string) { this.values.set(key, value); } removeItem(key: string) { this.values.delete(key); } }
const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });
async function fixture() {
  const observation = async (suffix: string) => { const payload = { candidate_id: `candidate-${suffix}`, revision_id: "test-r1", name: `Private test company ${suffix}`, identifier_scheme: "NIT_CO_BASE", source_ids: ["test-only:source"], evidence_page_sha256: ["e".repeat(64)] }; const sha256 = await canonicalHash(payload); return { pointer: { case_id: `case-${suffix}`, work_revision: 1, work_sha256: "f".repeat(64), evidence_id: `source-${suffix}`, evidence_sha256: sha256 }, evidence: { evidence_id: `source-${suffix}`, kind: "directory" as const, source_identity: `candidate-${suffix}`, source_revision: "test-r1", observed_at: "2026-09-22T00:00:00Z", complete: true, payload, sha256 } }; };
  const value = { schema_version: "identity-mapping/1" as const, mapping_id: "mapping-test", tenant_id: "tenant-test", revision: 1, subject: await observation("a"), source: await observation("b"), purpose: "Private test purpose", status: "unresolved" as const, rationale: "Private test reasoning", classification: "tenant_reviewed_assertion" as const, canonical_merge: false as const, official_verification: false as const, updated_by: "actor-test", updated_at: "2026-09-22T00:00:00Z", previous_sha256: null };
  const record = { ...value, sha256: await canonicalHash(value) }; return { record, subject_current: true, source_current: true, effective_state: "unresolved" as const };
}
const command = (view: Awaited<ReturnType<typeof fixture>>): IdentityCommand => ({ action: "create", body: { subject: view.record.subject.pointer, source: view.record.source.pointer, purpose: view.record.purpose, rationale: view.record.rationale } });
beforeEach(() => { vi.stubGlobal("window", { location: { origin: "https://app.example.test" } }); vi.stubGlobal("sessionStorage", new Storage()); });
afterEach(() => { vi.restoreAllMocks(); vi.unstubAllGlobals(); });

it("validates tenant, immutable hash, source pointer and assertion classification", async () => {
  const view = await fixture(); await expect(validateIdentity(view.record, "tenant-test")).resolves.toEqual(view.record);
  await expect(validateIdentity(view.record, "other-tenant")).rejects.toThrow("TENANT");
  await expect(validateIdentity({ ...view.record, status: "accepted" }, "tenant-test")).rejects.toThrow("INTEGRITY");
  await expect(validateIdentity({ ...view.record, official_verification: true }, "tenant-test")).rejects.toThrow();
  const { sha256: _, ...payload } = view.record; payload.source.pointer.evidence_sha256 = "0".repeat(64);
  await expect(validateIdentity({ ...payload, sha256: await canonicalHash(payload) }, "tenant-test")).rejects.toThrow("BINDING");
});

it("checks exact revision and current-state consistency before displaying a mapping", async () => {
  const view = await fixture(); vi.stubGlobal("fetch", vi.fn(async () => json(view)));
  await expect(readIdentity("test-token", "tenant-test", "mapping-test", 2)).rejects.toThrow("SCOPE");
  vi.stubGlobal("fetch", vi.fn(async () => json({ ...view, source_current: false })));
  await expect(readIdentity("test-token", "tenant-test", "mapping-test")).rejects.toThrow("EFFECTIVE_STATE");
});

it("retains opaque recovery marker, normalizes input and retries with the original key", async () => {
  const view = await fixture(); const request = command(view); request.body.rationale = `  ${view.record.rationale}  `;
  const keys: string[] = []; let first = true;
  vi.stubGlobal("fetch", vi.fn(async (_url: string, options: RequestInit) => {
    if (options.method === "POST") { keys.push((options.headers as Record<string, string>)["Idempotency-Key"]!); expect(JSON.parse(String(options.body)).rationale).toBe(view.record.rationale); if (first) { first = false; throw new Error("Lost connection"); } return json(view.record); }
    return json(view);
  }));
  await expect(mutateIdentity("test-token", "tenant-test", "actor-test", request)).rejects.toThrow("Lost");
  expect(JSON.stringify([...(sessionStorage as unknown as Storage).values.values()])).not.toContain("Private test");
  await expect(mutateIdentity("test-token", "tenant-test", "actor-test", { ...request, body: { ...request.body, rationale: "Changed private reasoning" } } as IdentityCommand)).rejects.toThrow("RECONCILE");
  expect(await mutateIdentity("test-token", "tenant-test", "actor-test", request)).toEqual(view);
  expect(keys[0]).toBe(keys[1]); expect(pendingIdentity("tenant-test", "actor-test")).toBeNull();
});

it("reconciles a lost decision through actor-bound receipt and immutable readback", async () => {
  const view = await fixture(); vi.stubGlobal("fetch", vi.fn(async () => { throw new Error("Connection lost"); }));
  await expect(mutateIdentity("test-token", "tenant-test", "actor-test", command(view))).rejects.toThrow();
  vi.stubGlobal("fetch", vi.fn(async (url: string) => json(String(url).includes("identity-mapping-operations") ? view.record : view)));
  await expect(reconcileIdentity("test-token", "tenant-test", "actor-test")).resolves.toEqual(view);
  expect(pendingIdentity("tenant-test", "actor-test")).toBeNull();
});

it("clears known version failures but preserves unknown operation outcomes", async () => {
  const view = await fixture(); vi.stubGlobal("fetch", vi.fn(async () => json({ error: { code: "IDENTITY_VERSION_CONFLICT" } }, 409)));
  await expect(mutateIdentity("test-token", "tenant-test", "actor-test", command(view))).rejects.toThrow("VERSION");
  expect(pendingIdentity("tenant-test", "actor-test")).toBeNull();
});

it("rejects a hash-valid unrelated recovery receipt by the same actor", async () => {
  const view = await fixture();
  vi.stubGlobal("fetch", vi.fn(async () => { throw new Error("Connection lost"); }));
  await expect(mutateIdentity("test-token", "tenant-test", "actor-test", command(view))).rejects.toThrow();
  const { sha256: _, ...payload } = view.record; payload.rationale = "A different decision rationale";
  const unrelated = { ...view, record: { ...payload, sha256: await canonicalHash(payload) } };
  vi.stubGlobal("fetch", vi.fn(async (url: string) => json(String(url).includes("identity-mapping-operations") ? unrelated.record : unrelated)));
  await expect(reconcileIdentity("test-token", "tenant-test", "actor-test")).rejects.toThrow("COMMAND_SCOPE");
  expect(pendingIdentity("tenant-test", "actor-test")).not.toBeNull();
});

it("binds a reviewed record to the expected predecessor hash and exact decision", async () => {
  const before = await fixture(); const { sha256: priorHash, ...payload } = before.record;
  const after = { ...payload, revision: 2, previous_sha256: priorHash, status: "accepted" as const, rationale: "Reviewed this exact source binding" };
  const record = { ...after, sha256: await canonicalHash(after) }; const view = { ...before, record, effective_state: "accepted" };
  vi.stubGlobal("fetch", vi.fn(async (_url: string, options: RequestInit) => json(options.method === "POST" ? record : view)));
  await expect(mutateIdentity("test-token", "tenant-test", "actor-test", { action: "review:mapping-test", body: { expected_revision: 1, expected_sha256: priorHash, decision: "accepted", rationale: after.rationale } })).resolves.toEqual(view);
});
