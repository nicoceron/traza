import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { canonicalHash } from "../src/opportunities";
import { pendingDirectoryProbe, recoverDirectoryProbe, startDirectoryProbe, verifyDirectoryProbe } from "../src/directory-schema-probe";

const session = { token: "isolated-token", tenant: "isolated-tenant", actor: "isolated-steward" };
const json = (value: unknown, status = 200) => new Response(JSON.stringify(value), { status, headers: { "Content-Type": "application/json" } });
const error = (code: string, status: number) => json({ error: { code }, trace_id: "isolated-trace" }, status);
beforeEach(() => { const values = new Map<string, string>(); vi.stubGlobal("sessionStorage", { getItem: (key: string) => values.get(key) ?? null, setItem: (key: string, value: string) => values.set(key, value), removeItem: (key: string) => values.delete(key) }); vi.stubGlobal("window", { location: { origin: "https://isolated.test" } }); });
afterEach(() => { vi.restoreAllMocks(); vi.unstubAllGlobals(); });
async function receipt(key: string, state: "verified" | "failed" | "interrupted" | "running" = "verified", changes = {}) {
  const binding = { capability_id: "company_directory", source_id: "www.datos.gov.co:6cat-2gcs", producer_version: "supersoc-company-directory/1", expected_schema_sha256: "a".repeat(64) };
  const raw = { ...binding, schema_version: "directory-schema-probe-admission/1", operation_key_sha256: await canonicalHash(key), request_sha256: await canonicalHash({ binding, incident_snapshot_sha256: null }), tenant_id: session.tenant, principal_id: session.actor, incident_snapshot_sha256: null, admitted_at: "2026-10-02T12:00:00Z", lease_expires_at: "2026-10-02T12:01:00Z", ...changes };
  const admission = { ...raw, sha256: await canonicalHash(raw) };
  const result = { schema_version: "directory-schema-probe-result/1", admission_sha256: admission.sha256, state, proof: state === "verified" ? { ...binding, response_sha256: "b".repeat(64), observed_at: "2026-10-02T12:00:10Z" } : null, incident: null, error_code: ["failed", "interrupted"].includes(state) ? "SOURCE_PROBE_FETCH_FAILED" : null, completed_at: "2026-10-02T12:00:11Z" };
  return { admission, result: state === "running" ? null : { ...result, sha256: await canonicalHash(result) }, lease_expired: false };
}
it("recovers a lost reply with the same key and verifies exact terminal readback", async () => {
  let saved: unknown;
  vi.stubGlobal("fetch", vi.fn(async () => { saved = await receipt(pendingDirectoryProbe(session)!.key); throw new TypeError("lost reply"); }));
  await expect(startDirectoryProbe(session, () => true)).rejects.toThrow("lost reply");
  const original = pendingDirectoryProbe(session)!;
  expect(pendingDirectoryProbe({ ...session, actor: "other" })).toBeNull();
  const fetcher = vi.fn(async (url, init) => { expect(new URL(url, "https://isolated.test").searchParams.get("path")).toContain(original.key); if (init.method === "POST") expect(init.headers["Idempotency-Key"]).toBe(original.key); return json(saved); }); vi.stubGlobal("fetch", fetcher);
  await expect(recoverDirectoryProbe(session, () => true)).resolves.toMatchObject({ result: { state: "verified" } });
  expect(pendingDirectoryProbe(session)).toBeNull(); expect(fetcher).toHaveBeenCalledTimes(2);
});
it("keeps running operations until an authorized terminal receipt exists", async () => {
  vi.stubGlobal("fetch", vi.fn(async () => json(await receipt(pendingDirectoryProbe(session)!.key, "running"))));
  const running = await startDirectoryProbe(session, () => true);
  expect(running.result).toBeNull(); expect(pendingDirectoryProbe(session)).not.toBeNull();
  await expect(startDirectoryProbe(session, () => true)).rejects.toThrow("SOURCE_PROBE_RECONCILE_REQUIRED");
  vi.stubGlobal("fetch", vi.fn(async () => json(await receipt(pendingDirectoryProbe(session)!.key, "interrupted"))));
  await recoverDirectoryProbe(session, () => true); expect(pendingDirectoryProbe(session)).toBeNull();
});
it.each(["SOURCE_PROBE_COOLDOWN", "SOURCE_PROBE_ACTIVE", "SOURCE_MONITOR_UNAVAILABLE"])("clears %s only after authorized operation 404", async code => {
  const fetcher = vi.fn().mockResolvedValueOnce(error(code, 429)).mockResolvedValueOnce(error("SOURCE_PROBE_NOT_FOUND", 404)); vi.stubGlobal("fetch", fetcher);
  await expect(startDirectoryProbe(session, () => true)).rejects.toThrow(code); expect(pendingDirectoryProbe(session)).toBeNull();
  fetcher.mockResolvedValueOnce(error(code, 429)).mockResolvedValueOnce(error("PERMISSION_DENIED", 403));
  await expect(startDirectoryProbe(session, () => true)).rejects.toThrow(code); expect(pendingDirectoryProbe(session)).not.toBeNull();
});
it.each([401, 403, 429, 500, 503])("retains uncertain or authority refusal status %s", async status => {
  vi.stubGlobal("fetch", vi.fn(async () => error("PRIVATE_WRITE_OUTCOME_UNKNOWN", status)));
  await expect(startDirectoryProbe(session, () => true)).rejects.toThrow(); expect(pendingDirectoryProbe(session)).not.toBeNull();
});
it("refuses actor/key/intent changes and corrupted hashes", async () => {
  const key = crypto.randomUUID();
  await expect(verifyDirectoryProbe(await receipt(key, "verified", { principal_id: "another" }), session, key)).rejects.toThrow("SOURCE_PROBE_RECEIPT_INVALID");
  await expect(verifyDirectoryProbe(await receipt(key), session, crypto.randomUUID())).rejects.toThrow("SOURCE_PROBE_RECEIPT_INVALID");
  await expect(verifyDirectoryProbe(await receipt(key, "verified", { incident_snapshot_sha256: "d".repeat(64) }), session, key)).rejects.toThrow("SOURCE_PROBE_RECEIPT_INVALID");
  const wrong = await receipt(key); wrong.result!.proof!.response_sha256 = "f".repeat(64);
  await expect(verifyDirectoryProbe(wrong, session, key)).rejects.toThrow("SOURCE_PROBE_RECEIPT_INVALID");
});
it("stale responses retain markers and do not read under a new session", async () => {
  let active = true;
  const fetcher = vi.fn(async () => { const saved = await receipt(pendingDirectoryProbe(session)!.key); active = false; return json(saved); }); vi.stubGlobal("fetch", fetcher);
  await expect(startDirectoryProbe(session, () => active)).rejects.toThrow("SOURCE_PROBE_SESSION_CHANGED");
  expect(fetcher).toHaveBeenCalledTimes(1); expect(pendingDirectoryProbe(session)).not.toBeNull();
});
it("concurrent intents cannot overwrite markers and late completion cannot remove a replacement", async () => {
  const fetcher = vi.fn(async () => { throw new TypeError("offline"); }); vi.stubGlobal("fetch", fetcher);
  await Promise.allSettled([startDirectoryProbe(session, () => true), startDirectoryProbe(session, () => true)]);
  expect(fetcher).toHaveBeenCalledTimes(1);
  const original = pendingDirectoryProbe(session)!, replacement = { key: crypto.randomUUID() };
  vi.stubGlobal("fetch", vi.fn(async (_url, init) => { const saved = await receipt(original.key); if (init.method === "GET") sessionStorage.setItem(`cpdi-directory-schema:${session.tenant}:${session.actor}`, JSON.stringify(replacement)); return json(saved); }));
  await recoverDirectoryProbe(session, () => true); expect(pendingDirectoryProbe(session)).toEqual(replacement);
});
