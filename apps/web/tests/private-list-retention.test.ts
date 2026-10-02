import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { canonicalHash } from "../src/opportunities";
import { privateCaseRequest } from "../src/private-cases";
import { listPurgePlan, pendingListPurge, purgeListEntries, reconcileListPurge, retryListPurge, type ListPurgePlan } from "../src/private-list-retention";

class Storage { values = new Map<string, string>(); getItem(key: string) { return this.values.get(key) ?? null; } setItem(key: string, value: string) { this.values.set(key, value); } removeItem(key: string) { this.values.delete(key); } }
const session = { token: "test-token", tenant: "tenant-test", actor: "actor-test" };
const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });
const failure = (code: string, status: number) => json({ error: { code } }, status);
async function plan(): Promise<ListPurgePlan> {
  const body = { schema_version: "private-list-purge-plan/1" as const, tenant_id: session.tenant, list_id: "plist_test", list_revision: 3, list_sha256: "a".repeat(64), content_version: 1, evaluated_on: "2026-10-02", retain_until: "2026-10-01", entry_revisions: 2, match_keys: 3, entry_payload_bytes: 1200, linked_cases: 1, case_uses: 1, active_holds: 0, inventory_sha256: "b".repeat(64), eligible: true, blockers: [], prior_receipt_sha256: null };
  return { ...body, sha256: await canonicalHash(body) };
}
async function receipt(value: ListPurgePlan) {
  const body = { schema_version: "private-list-purge-receipt/1", tenant_id: session.tenant, list_id: value.list_id, list_revision: value.list_revision, list_sha256: value.list_sha256, plan_sha256: value.sha256, inventory_sha256: value.inventory_sha256, entry_payloads_removed: 2, match_keys_removed: 3, removed_at: "2026-10-02T12:00:00Z", removed_by: session.actor, scope: "current_sqlite_entry_payloads_and_match_keys", secure_delete_enabled: true, wal_scrub_verified: false, backups_erased: false, exported_copies_recalled: false, governance_and_case_evidence_retained: true };
  return { ...body, sha256: await canonicalHash(body) };
}
beforeEach(() => { vi.stubGlobal("window", { location: { origin: "https://app.example.test" } }); vi.stubGlobal("sessionStorage", new Storage()); });
afterEach(() => { vi.restoreAllMocks(); vi.unstubAllGlobals(); });

it("checks plan integrity and exact scope without permitting extra queries or methods", async () => {
  const value = await plan(); vi.stubGlobal("fetch", vi.fn(async () => json(value)));
  expect(await listPurgePlan(session, "plist_test")).toEqual(value);
  await expect(listPurgePlan(session, "plist_other")).rejects.toThrow("INTEGRITY");
  await expect(privateCaseRequest(session.token, "/v1/private-lists/plist_test/retention/plan?revision=1")).rejects.toThrow("QUERY");
  await expect(privateCaseRequest(session.token, "/v1/private-lists/plist_test/retention/plan", {}, "key")).rejects.toThrow("QUERY");
  await expect(privateCaseRequest(session.token, "/v1/private-lists/plist_test/retention/purge")).rejects.toThrow("QUERY");
});

it("keeps content-free markers after lost replies and retries the identical request key", async () => {
  const value = await plan(), saved = await receipt(value), keys: string[] = []; let first = true;
  vi.stubGlobal("fetch", vi.fn(async (_url: string, options: RequestInit) => { if (options.method === "POST") { keys.push((options.headers as Record<string, string>)["Idempotency-Key"]!); if (first) { first = false; throw new Error("Lost response"); } } return json(saved); }));
  await expect(purgeListEntries(session, value, () => true)).rejects.toThrow("Lost");
  expect(Object.keys(pendingListPurge(session)!).sort()).toEqual(["digest", "key", "list", "plan", "revision"]);
  await expect(purgeListEntries(session, value, () => true)).rejects.toThrow("RECONCILE");
  expect(await retryListPurge(session, () => true)).toEqual(saved);
  expect(keys).toHaveLength(2); expect(keys[0]).toBe(keys[1]); expect(pendingListPurge(session)).toBeNull();
});

it("retains a pending write through permission denial and later reconciles the exact receipt", async () => {
  const value = await plan(), saved = await receipt(value);
  vi.stubGlobal("fetch", vi.fn(async () => { throw new Error("Lost response"); }));
  await expect(purgeListEntries(session, value, () => true)).rejects.toThrow();
  const pending = pendingListPurge(session);
  vi.stubGlobal("fetch", vi.fn(async () => failure("PERMISSION_DENIED", 403)));
  await expect(retryListPurge(session, () => true)).rejects.toThrow("PERMISSION");
  expect(pendingListPurge(session)).toEqual(pending);
  vi.stubGlobal("fetch", vi.fn(async () => json(saved)));
  expect(await reconcileListPurge(session, () => true)).toEqual(saved);
  expect(pendingListPurge(session)).toBeNull();
});

it("clears a correctable rejection only after exact authorized absence", async () => {
  const value = await plan(); let deny = true;
  vi.stubGlobal("fetch", vi.fn(async (_url: string, options: RequestInit) => options.method === "POST" ? failure("PRIVATE_LIST_PURGE_PLAN_CHANGED", 409) : deny ? failure("PERMISSION_DENIED", 403) : failure("PRIVATE_LIST_PURGE_NOT_FOUND", 404)));
  await expect(purgeListEntries(session, value, () => true)).rejects.toThrow("PLAN_CHANGED");
  expect(pendingListPurge(session)).not.toBeNull(); deny = false;
  await expect(retryListPurge(session, () => true)).rejects.toThrow("PLAN_CHANGED");
  expect(pendingListPurge(session)).toBeNull();
});

it("does not transmit if authority changes during the plan digest", async () => {
  const value = await plan(); let checks = 0;
  const fetch = vi.fn(); vi.stubGlobal("fetch", fetch);
  await expect(purgeListEntries(session, value, () => ++checks < 2)).rejects.toThrow("SESSION_CHANGED");
  expect(fetch).not.toHaveBeenCalled(); expect(pendingListPurge(session)).toBeNull();
});

it("keeps the marker when exact readback fails or the returned deletion claim is inflated", async () => {
  const value = await plan(), saved = await receipt(value);
  vi.stubGlobal("fetch", vi.fn(async (_url: string, options: RequestInit) => options.method === "POST" ? json(saved) : failure("PRIVATE_UPSTREAM_UNAVAILABLE", 503)));
  await expect(purgeListEntries(session, value, () => true)).rejects.toThrow("UNAVAILABLE");
  expect(pendingListPurge(session)).not.toBeNull();
  vi.stubGlobal("fetch", vi.fn(async () => json({ ...saved, backups_erased: true })));
  await expect(reconcileListPurge(session, () => true)).rejects.toThrow();
  expect(pendingListPurge(session)).not.toBeNull();
});

it("a completed old response cannot erase a replacement pending marker", async () => {
  const value = await plan(), saved = await receipt(value); let requests = 0;
  vi.stubGlobal("fetch", vi.fn(async () => {
    if (++requests === 2) { const current = pendingListPurge(session)!; sessionStorage.setItem(`cpdi-private-list-purge:${session.tenant}:${session.actor}`, JSON.stringify({ ...current, key: crypto.randomUUID() })); }
    return json(saved);
  }));
  expect(await purgeListEntries(session, value, () => true)).toEqual(saved);
  expect(pendingListPurge(session)).not.toBeNull();
});
