import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { canonicalHash } from "../src/opportunities";
import { mutateList, normalizeCommand, pendingList, readCsvFile, reconcileList, searchEntries, validateList, type ListCommand } from "../src/private-lists";
import { privateCaseRequest } from "../src/private-cases";

class Storage { values = new Map<string, string>(); getItem(key: string) { return this.values.get(key) ?? null; } setItem(key: string, value: string) { this.values.set(key, value); } removeItem(key: string) { this.values.delete(key); } }
const metadata = { name: "Lista aislada de prueba", purpose_code: "supplier_exclusion" as const, legal_basis: "Base legal aislada de prueba", owner_id: "actor-test", review_cadence_days: 90, retain_until: "2027-12-31" };
async function revision(changes = {}) { const raw = { schema_version: "private-list/1", tenant_id: "tenant-test", list_id: "plist_test", revision: 1, status: "active", metadata, content_version: 0, manifest_sha256: null, active_entries: 0, reviewed_at: "2026-09-30T00:00:00Z", review_due_on: "2026-12-29", change: "created", reason: "Lista aislada", updated_by: "actor-test", updated_at: "2026-09-30T00:00:00Z", previous_sha256: null, ...changes }; return { ...raw, sha256: await canonicalHash(raw) }; }
const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });
beforeEach(() => { vi.stubGlobal("window", { location: { origin: "https://app.example.test" } }); vi.stubGlobal("sessionStorage", new Storage()); });
afterEach(() => { vi.restoreAllMocks(); vi.unstubAllGlobals(); });

it("rejects a changed digest or another tenant", async () => {
  const value = await revision();
  await expect(validateList(value, "tenant-test")).resolves.toEqual(value);
  await expect(validateList({ ...value, active_entries: 3 }, "tenant-test")).rejects.toThrow("INTEGRITY");
  await expect(validateList(value, "tenant-other")).rejects.toThrow("INTEGRITY");
});

it("normalizes exactly like the P01 command so an interrupted write reconciles", async () => {
  // Digests pinned from the Python contract (see apps/api/tests/test_private_list_routes.py).
  const edit = normalizeCommand({ action: "edit:plist_00000001", body: { expected_version: 1, action: "upsert", entry_id: null, entry: { identifier: " 900.123.456 ", primary_name: "  Cafe" + String.fromCharCode(0x301) + "  Ábaco ", aliases: [" A1 "], category: "Fraude", private_note: "", source_reference: "", valid_until: "" }, reason: "  línea uno  \r\n  línea dos " } });
  expect(await canonicalHash(edit)).toBe("74a135507e17b45f99367edfc4ce924109e9b99e06c976830a68a23ce25ad892");
  const create = normalizeCommand({ action: "create", body: { metadata: { ...metadata, name: "  Lista   de  prueba ", owner_id: "admin-a", legal_basis: " Base legal\r\n  de prueba aislada " }, reason: " Motivo " } });
  expect(await canonicalHash(create)).toBe("99179f833dc22e0bbe386db40da60345efe5407c564cc46235e521363e082ffd");
  const command = normalizeCommand({ action: "import:plist_test", body: { expected_version: 0, csv_text: "  nombre\n Empresa \n", delimiter: ",", has_header: true, mapping: ["primary_name"], mode: "append", default_category: "  General  ", skip_invalid_rows: false, preview_sha256: "a".repeat(64), reason: "Carga" } }) as Extract<ListCommand, { action: `import:${string}` }>;
  expect(command.body.csv_text).toBe("  nombre\n Empresa \n");
  expect(command.body.default_category).toBe("General");
});

it("keeps only an operation marker after unknown transport and reuses its key", async () => {
  const value = await revision(), keys: string[] = []; let failed = false;
  vi.stubGlobal("fetch", vi.fn(async (_url: string, options: RequestInit) => {
    if (options.method === "POST") { keys.push((options.headers as Record<string, string>)["Idempotency-Key"]!); if (!failed) { failed = true; throw new Error("Transport failure"); } return json({ list: value, version: null }, 201); }
    return json(value);
  }));
  const command: ListCommand = { action: "create", body: { metadata, reason: "Lista aislada" } };
  await expect(mutateList("test-token", "tenant-test", "actor-test", command)).rejects.toThrow("Transport");
  expect(JSON.stringify([...(sessionStorage as unknown as Storage).values.values()])).not.toContain(metadata.legal_basis);
  await expect(mutateList("test-token", "tenant-test", "actor-test", { action: "create", body: { metadata: { ...metadata, name: "Otra intención" }, reason: "Lista aislada" } })).rejects.toThrow("RECONCILE");
  await expect(mutateList("test-token", "tenant-test", "actor-test", command)).resolves.toEqual({ list: value, version: null });
  expect(keys[0]).toBe(keys[1]); expect(pendingList("tenant-test", "actor-test")).toBeNull();
});

it("reconciles with an immutable readback and keeps the marker when readback fails", async () => {
  const value = await revision();
  vi.stubGlobal("fetch", vi.fn(async () => { throw new Error("Connection lost"); }));
  await expect(mutateList("test-token", "tenant-test", "actor-test", { action: "create", body: { metadata, reason: "Lista aislada" } })).rejects.toThrow();
  let calls = 0;
  vi.stubGlobal("fetch", vi.fn(async () => (++calls === 2 ? json({ error: { code: "PRIVATE_UPSTREAM_UNAVAILABLE" } }, 503) : json(calls === 1 ? { list: value, version: null } : value))));
  await expect(reconcileList("test-token", "tenant-test", "actor-test")).rejects.toThrow("UNAVAILABLE");
  expect(pendingList("tenant-test", "actor-test")).not.toBeNull();
  vi.stubGlobal("fetch", vi.fn(async (url: string) => json(url.includes("private-list-operations") ? { list: value, version: null } : value)));
  await expect(reconcileList("test-token", "tenant-test", "actor-test")).resolves.toEqual({ list: value, version: null });
  expect(pendingList("tenant-test", "actor-test")).toBeNull();
});

it("never puts search text or list content in a URL", async () => {
  const urls: string[] = [], bodies: string[] = [];
  vi.stubGlobal("fetch", vi.fn(async (url: string, options: RequestInit) => { urls.push(url); bodies.push(String(options.body)); return json({ list_id: "plist_test", version: 0, items: [], next_cursor: null }); }));
  await searchEntries("test-token", "tenant-test", "plist_test", "Empresa Confidencial");
  expect(urls.join()).not.toContain("Confidencial");
  expect(bodies[0]).toContain("Empresa Confidencial");
  await expect(privateCaseRequest("test-token", "/v1/private-lists/plist_test?query=Empresa")).rejects.toThrow("PRIVATE_QUERY_INVALID");
  await expect(privateCaseRequest("test-token", "/v1/private-lists/other-id")).rejects.toThrow("PRIVATE_PATH_INVALID");
});

it("reads files strictly as UTF-8 and rejects UTF-16 or undecodable bytes", async () => {
  const utf8 = await readCsvFile(new Blob([new Uint8Array([0xef, 0xbb, 0xbf]), "nit;nombre\n900123456;Compañía\n"]));
  expect(utf8).toEqual({ text: "nit;nombre\n900123456;Compañía\n", delimiter: ";" });
  await expect(readCsvFile(new Blob([new Uint8Array([0xff, 0xfe, 0x6e, 0x00])]))).rejects.toThrow("ENCODING");
  await expect(readCsvFile(new Blob([new Uint8Array([0x6e, 0xc3, 0x28])]))).rejects.toThrow("ENCODING");
  await expect(readCsvFile(new Blob([new Uint8Array(512 * 1024 + 1)]))).rejects.toThrow("TOO_LARGE");
});

it("preserves uncertain list writes through permission changes and releases only exact authorized absence", async () => {
  const command: ListCommand = { action: "create", body: { metadata, reason: "Lista aislada" } };
  vi.stubGlobal("fetch", vi.fn(async () => { throw new Error("Lost reply"); }));
  await expect(mutateList("test-token", "tenant-test", "actor-test", command)).rejects.toThrow();
  const marker = pendingList("tenant-test", "actor-test");
  vi.stubGlobal("fetch", vi.fn(async () => json({ error: { code: "PERMISSION_DENIED" } }, 403)));
  await expect(mutateList("test-token", "tenant-test", "actor-test", command)).rejects.toThrow("PERMISSION");
  expect(pendingList("tenant-test", "actor-test")).toEqual(marker);
  let absent = false;
  vi.stubGlobal("fetch", vi.fn(async (_url: string, options: RequestInit) => options.method === "POST" ? json({ error: { code: "PRIVATE_LIST_OWNER_INVALID" } }, 400) : json({ error: { code: absent ? "PRIVATE_LIST_OPERATION_NOT_FOUND" : "PERMISSION_DENIED" } }, absent ? 404 : 403)));
  await expect(mutateList("test-token", "tenant-test", "actor-test", command)).rejects.toThrow("OWNER");
  expect(pendingList("tenant-test", "actor-test")).toEqual(marker); absent = true;
  await expect(mutateList("test-token", "tenant-test", "actor-test", command)).rejects.toThrow("OWNER");
  expect(pendingList("tenant-test", "actor-test")).toBeNull();
});

it("does not post a list command after the session changes during its digest", async () => {
  let checks = 0; const fetch = vi.fn(); vi.stubGlobal("fetch", fetch);
  await expect(mutateList("test-token", "tenant-test", "actor-test", { action: "create", body: { metadata, reason: "Lista aislada" } }, () => ++checks < 2)).rejects.toThrow("SESSION_CHANGED");
  expect(fetch).not.toHaveBeenCalled(); expect(pendingList("tenant-test", "actor-test")).toBeNull();
});

it("a completed list response preserves a replacement marker", async () => {
  const value = await revision(); let calls = 0;
  vi.stubGlobal("fetch", vi.fn(async () => { if (++calls === 1) return json({ list: value, version: null }); const old = pendingList("tenant-test", "actor-test")!; sessionStorage.setItem("cpdi-private-list-operation:tenant-test:actor-test", JSON.stringify({ ...old, key: crypto.randomUUID() })); return json(value); }));
  await mutateList("test-token", "tenant-test", "actor-test", { action: "create", body: { metadata, reason: "Lista aislada" } });
  expect(pendingList("tenant-test", "actor-test")).not.toBeNull();
});
