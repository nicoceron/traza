// Isolated unit fixtures; never inserted into the live workspace.
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { canonicalHash } from "../src/opportunities";
import { caseTarget, draftIdFor, newWorkTarget, prepareDraftCommand, readDraft, reconcileDraftCommand, sendDraftCommand, validateDraft, type DraftMarker, type DraftTarget } from "../src/drafts";

class Storage { values = new Map<string, string>(); getItem(key: string) { return this.values.get(key) ?? null; } setItem(key: string, value: string) { this.values.set(key, value); } removeItem(key: string) { this.values.delete(key); } }
const scope = { tenant: "tenant-test", actor: "actor-test" };
const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });
async function record(target: DraftTarget, payload: Record<string, unknown>, version = 1) {
  const raw = { schema_version: "workspace-draft/1", draft_id: await draftIdFor(target), tenant_id: scope.tenant, principal_id: scope.actor, target, version, base_revision: target.kind === "case_revision" ? 2 : null, payload, payload_sha256: await canonicalHash(payload), previous_sha256: null, updated_at: "2026-09-30T10:00:00Z", expires_at: "2026-10-07T10:00:00Z" };
  return { ...raw, sha256: await canonicalHash(raw) };
}
async function receipt(value: Awaited<ReturnType<typeof record>>, action: "save" | "discard" = "save") {
  return { schema_version: "workspace-draft-receipt/1", draft_id: value.draft_id, target: value.target, action, version: value.version, base_revision: value.base_revision, payload_sha256: value.payload_sha256, sha256: value.sha256, recorded_at: value.updated_at, expires_at: action === "save" ? value.expires_at : null };
}
beforeEach(() => { vi.stubGlobal("window", { location: { origin: "https://workspace.test" } }); vi.stubGlobal("sessionStorage", new Storage()); });
afterEach(() => { vi.unstubAllGlobals(); vi.restoreAllMocks(); });

it("derives the same per-target identity as the server contract and binds new-case selections", async () => {
  const target = caseTarget("case-test");
  expect(await draftIdFor(target)).toBe(`draft-${(await canonicalHash({ kind: "case_revision", form: "workflow", case_id: "case-test", work_kind: null, selection_sha256: null })).slice(0, 40)}`);
  const selection = { kind: "shortlist" as const, candidate_ids: ["company-candidate-" + "a".repeat(64)], opportunity_case_id: null, market_query: "", market_family: "" };
  expect((await newWorkTarget(selection)).selection_sha256).toBe(await canonicalHash(selection));
  expect(() => caseTarget("bad id")).toThrow();
});

it("rejects altered, foreign or misbound drafts and treats absence separately from failure", async () => {
  const target = caseTarget("case-test"); const value = await record(target, { title: "Private", content: { note: "Unsaved private text" } });
  await expect(validateDraft(value, scope)).resolves.toEqual(value);
  await expect(validateDraft({ ...value, payload: { title: "Changed", content: {} } }, scope)).rejects.toThrow("INTEGRITY");
  await expect(validateDraft(value, { ...scope, actor: "other" })).rejects.toThrow("INTEGRITY");
  vi.stubGlobal("fetch", vi.fn(async () => json({ error: { code: "DRAFT_NOT_FOUND" } }, 404)));
  await expect(readDraft("", scope, value.draft_id)).resolves.toBeNull();
  vi.stubGlobal("fetch", vi.fn(async () => json({ error: { code: "PRIVATE_UPSTREAM_UNAVAILABLE" } }, 503)));
  await expect(readDraft("", scope, value.draft_id)).rejects.toThrow("PRIVATE_UPSTREAM_UNAVAILABLE");
});

it("keeps only an in-memory marker after an uncertain save, retries with the same key and reads back", async () => {
  const target = caseTarget("case-test"); const payload = { title: "Private", content: { note: "Unsaved private text" } };
  const saved = await record(target, payload); const keys: string[] = []; let failed = false;
  vi.stubGlobal("fetch", vi.fn(async (url: string, init: RequestInit) => {
    if (init.method === "POST") { keys.push((init.headers as Record<string, string>)["Idempotency-Key"]!); if (!failed) { failed = true; throw new Error("Transport interrupted"); } return json(await receipt(saved)); }
    return json(saved);
  }));
  let marker: DraftMarker | null = null; const remember = (value: DraftMarker | null) => { marker = value; };
  const command = { action: "save" as const, body: { target, expected_version: 0, base_revision: 2, payload } };
  const prepared = await prepareDraftCommand(saved.draft_id, command, null);
  await expect(sendDraftCommand("", scope, prepared, remember)).rejects.toThrow("Transport");
  expect(marker).not.toBeNull();
  expect(JSON.stringify([...(sessionStorage as unknown as Storage).values.values()])).not.toContain("Unsaved private text");
  await expect(prepareDraftCommand(saved.draft_id, { ...command, body: { ...command.body, payload: { title: "Other", content: {} } } }, marker)).rejects.toThrow("RECONCILE");
  const again = await prepareDraftCommand(saved.draft_id, command, marker);
  expect((await sendDraftCommand("", scope, again, remember)).record?.sha256).toBe(saved.sha256);
  expect(keys[0]).toBe(keys[1]); expect(marker).toBeNull();
});

it("clears the marker only for definitive rejections and verifies a reconciled receipt", async () => {
  const target = caseTarget("case-test"); const payload = { title: "Private", content: {} }; const saved = await record(target, payload);
  const command = { action: "save" as const, body: { target, expected_version: 0, base_revision: 2, payload } };
  let marker: DraftMarker | null = null; const remember = (value: DraftMarker | null) => { marker = value; };
  vi.stubGlobal("fetch", vi.fn(async () => json({ error: { code: "DRAFT_VERSION_CONFLICT" } }, 409)));
  await expect(sendDraftCommand("", scope, await prepareDraftCommand(saved.draft_id, command, null), remember)).rejects.toThrow("CONFLICT");
  expect(marker).toBeNull();
  vi.stubGlobal("fetch", vi.fn(async () => json({ error: { code: "PRIVATE_WRITE_OUTCOME_UNKNOWN" } }, 503)));
  const prepared = await prepareDraftCommand(saved.draft_id, command, null);
  await expect(sendDraftCommand("", scope, prepared, remember)).rejects.toThrow("UNKNOWN");
  expect(marker).not.toBeNull();
  vi.stubGlobal("fetch", vi.fn(async (url: string) => json(String(url).includes("draft-operations") ? { ...(await receipt(saved)), payload_sha256: "0".repeat(64) } : saved)));
  await expect(reconcileDraftCommand("", scope, prepared, remember)).rejects.toThrow("RECEIPT_MISMATCH");
  expect(marker).not.toBeNull();
  vi.stubGlobal("fetch", vi.fn(async (url: string) => json(String(url).includes("draft-operations") ? await receipt(saved) : saved)));
  await expect(reconcileDraftCommand("", scope, prepared, remember)).resolves.toMatchObject({ receipt: { version: 1 } });
  expect(marker).toBeNull();
  await expect(prepareDraftCommand(saved.draft_id, { action: "save", body: { ...command.body, payload: { title: "Large", content: { note: "x".repeat(50_000) } } } }, null)).rejects.toThrow("DRAFT_TOO_LARGE");
});

it("does not accept a discard whose version is still readable", async () => {
  const target = caseTarget("case-test"); const saved = await record(target, { title: "Private", content: {} });
  vi.stubGlobal("fetch", vi.fn(async (_url: string, init: RequestInit) => json(init.method === "POST" ? await receipt(saved, "discard") : saved)));
  let marker: DraftMarker | null = null;
  await expect(sendDraftCommand("", scope, await prepareDraftCommand(saved.draft_id, { action: "discard", body: { expected_version: 1 } }, null), value => { marker = value; })).rejects.toThrow("READBACK");
  expect(marker).not.toBeNull();
});
