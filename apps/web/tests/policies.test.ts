import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { canonicalHash } from "../src/opportunities";
import { mutatePolicy, pendingPolicy, policyContentSchema, readPolicy, reconcilePolicy, validatePolicy } from "../src/policies";

class Storage { values = new Map<string, string>(); getItem(key: string) { return this.values.get(key) ?? null; } setItem(key: string, value: string) { this.values.set(key, value); } removeItem(key: string) { this.values.delete(key); } }
const body = policyContentSchema.parse({ name: "Isolated test policy", purpose: "Test only", jurisdiction: "Colombia", subject_type: "legal_entity", change_reason: "Isolated test", independent_reviewer: true, review_role: "reviewer", priority_rule: "mandatory_gaps_then_candidate_findings_then_routine/1", checks: [{ check_id: "source-OFAC_SDN", source_id: "OFAC_SDN", label: "Test source", requirement: "required", collection: "existing_reader", freshness_hours: 24, rationale: "Test only" }] });
async function fixture() { const value = { schema_version: "review-policy/1", policy_id: "policy-test", tenant_id: "tenant-test", revision: 1, status: "draft", content: body, updated_by: "actor-test", updated_at: "2026-09-22T00:00:00Z", previous_sha256: null }; return { ...value, sha256: await canonicalHash(value) }; }
const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });
beforeEach(() => { vi.stubGlobal("window", { location: { origin: "https://app.example.test" } }); vi.stubGlobal("sessionStorage", new Storage()); });
afterEach(() => { vi.restoreAllMocks(); vi.unstubAllGlobals(); });

it("checks full hashes, tenant and exact revision on read", async () => {
  const record = await fixture();
  await expect(validatePolicy(record, "tenant-test")).resolves.toEqual(record);
  await expect(validatePolicy({ ...record, status: "published" }, "tenant-test")).rejects.toThrow("INTEGRITY");
  await expect(validatePolicy(record, "tenant-other")).rejects.toThrow("TENANT");
  vi.stubGlobal("fetch", vi.fn(async () => json(record)));
  await expect(readPolicy("operator-token", "tenant-test", "policy-test", 2, true)).rejects.toThrow("SCOPE");
});

it("uses the same operation key after unknown transport and preserves no private draft text", async () => {
  const record = await fixture(); const keys: string[] = []; let first = true;
  vi.stubGlobal("fetch", vi.fn(async (_url: string, options: RequestInit) => {
    expect(options.credentials).toBe("omit");
    if (options.method === "POST") { keys.push((options.headers as Record<string, string>)["Idempotency-Key"]!); expect(JSON.parse(String(options.body))).toEqual(body); if (first) { first = false; throw new Error("Transport interrupted"); } }
    return json(record);
  }));
  await expect(mutatePolicy("operator-token", "tenant-test", "actor-test", { action: "create", body })).rejects.toThrow("Transport");
  expect(pendingPolicy("tenant-test", "actor-test")).not.toBeNull();
  expect(JSON.stringify([...(sessionStorage as unknown as Storage).values.values()])).not.toContain(body.name);
  await expect(mutatePolicy("operator-token", "tenant-test", "actor-test", { action: "create", body: { ...body, name: "Different intent" } })).rejects.toThrow("RECONCILE");
  expect(await mutatePolicy("operator-token", "tenant-test", "actor-test", { action: "create", body })).toEqual(record);
  expect(keys[0]).toBe(keys[1]); expect(pendingPolicy("tenant-test", "actor-test")).toBeNull();
});

it("reconciles a lost save using a marker and immutable readback", async () => {
  const record = await fixture();
  vi.stubGlobal("fetch", vi.fn(async () => { throw new Error("Connection lost"); }));
  await expect(mutatePolicy("operator-token", "tenant-test", "actor-test", { action: "create", body })).rejects.toThrow();
  vi.stubGlobal("fetch", vi.fn(async () => json(record)));
  await expect(reconcilePolicy("operator-token", "tenant-test", "actor-test")).resolves.toEqual(record);
  expect(pendingPolicy("tenant-test", "actor-test")).toBeNull();
});

it("clears a marker only after a definite version rejection", async () => {
  vi.stubGlobal("fetch", vi.fn(async () => json({ error: { code: "POLICY_VERSION_CONFLICT" } }, 409)));
  await expect(mutatePolicy("operator-token", "tenant-test", "actor-test", { action: "create", body })).rejects.toThrow("VERSION");
  expect(pendingPolicy("tenant-test", "actor-test")).toBeNull();
});
