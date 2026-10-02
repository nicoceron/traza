// Isolated transport fixtures; no source queries or customer files are uploaded.
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { previewBatchFile, readBatchFile, type BatchFile } from "../src/batch-intake";
import { canonicalHash } from "../src/opportunities";
import { batchSchema, readBatchPreview, repeatMutation } from "../src/repeated-work";
import { usageAdmission } from "../src/usage";

const input: BatchFile = { csv_text: "nota\tcase_id\nprivado\tcase-a\n", delimiter: "\t", has_header: true, case_id_column: 1 };
const json = (value: unknown) => new Response(JSON.stringify(value), { headers: { "content-type": "application/json" } });
beforeEach(() => { vi.stubGlobal("window", { location: { origin: "https://app.example.test" } }); const data = new Map<string, string>(); vi.stubGlobal("sessionStorage", { getItem: (key: string) => data.get(key) ?? null, setItem: (key: string, value: string) => data.set(key, value), removeItem: (key: string) => data.delete(key) }); });
afterEach(() => { vi.restoreAllMocks(); vi.unstubAllGlobals(); });

it("reads strict UTF-8 with a bounded byte count and preserves raw tabs and final newline", async () => {
  expect(await readBatchFile(new Blob([input.csv_text]))).toEqual({ text: input.csv_text, delimiter: "\t" });
  for (const bytes of [[0xff, 0xfe, 0x61, 0], [0xc3, 0x28]]) await expect(readBatchFile(new Blob([new Uint8Array(bytes)]))).rejects.toThrow("BATCH_ENCODING_INVALID");
  await expect(readBatchFile(new Blob(["x".repeat(128 * 1024 + 1)]))).rejects.toThrow("BATCH_IMPORT_TOO_LARGE");
});

it("binds the parsed file response to the exact raw file and selected column", async () => {
  const result = { input_sha256: await canonicalHash(input), file_bytes: new TextEncoder().encode(input.csv_text).length, columns: [{ index: 0, header: "nota", samples: ["privado"] }, { index: 1, header: "case_id", samples: ["case-a"] }], case_id_column: 1, mapping_confirmed: true, rows: [{ row_id: "2", case_id: "case-a", error: null, duplicate_of: null }], blockers: [] };
  vi.stubGlobal("fetch", vi.fn(async (_url: string, options: RequestInit) => { expect(JSON.parse(String(options.body))).toEqual(input); return json(result); }));
  await expect(previewBatchFile("isolated-token", input)).resolves.toEqual(result);
  vi.stubGlobal("fetch", vi.fn(async () => json({ ...result, case_id_column: 0 })));
  await expect(previewBatchFile("isolated-token", input)).rejects.toThrow("BATCH_FILE_PREVIEW_MISMATCH");
  vi.stubGlobal("fetch", vi.fn(async () => json({ ...result, input_sha256: "a".repeat(64) })));
  await expect(previewBatchFile("isolated-token", input)).rejects.toThrow("BATCH_FILE_PREVIEW_MISMATCH");
});

it("validates scope and preview hash before the batch can be confirmed", async () => {
  const request = { title: "Isolated", policy_version: "v1", rows: [{ row_id: "2", case_id: "case-a" }], import_file: input };
  const rows = [{ row_id: "2", case_id: "case-a", source_identities: ["source-a"], case_revision: 1, error: null, duplicate_of: null }];
  const result = { input: request, rows, preview_sha256: await canonicalHash({ input: request, rows }), executable_items: 1, maximum_source_calls: 6, provider_cost: "no_paid_provider_authorized", usage_policy: "Isolated" };
  vi.stubGlobal("fetch", vi.fn(async () => json(result)));
  await expect(readBatchPreview("isolated-token", request)).resolves.toEqual(result);
  vi.stubGlobal("fetch", vi.fn(async () => json({ ...result, rows: [{ ...rows[0], case_revision: 2 }] })));
  await expect(readBatchPreview("isolated-token", request)).rejects.toThrow("BATCH_PREVIEW_MISMATCH");
});

it("preserves file bytes and tab mapping through confirm normalization", async () => {
  const saved = { batch_id: "batch-test", tenant_id: "tenant-test", title: "Isolated", policy_version: "v1", version: 1, state: "queued", items: [], created_at: "2026-10-02T12:00:00Z", updated_at: "2026-10-02T12:00:00Z" };
  const body = { input: { title: "Isolated", policy_version: "v1", rows: [{ row_id: "2", case_id: "case-a" }], import_file: input }, preview_sha256: "a".repeat(64) };
  vi.stubGlobal("fetch", vi.fn(async (_url: string, options: RequestInit) => { if (options.method === "POST") expect(JSON.parse(String(options.body))).toEqual(body); return json(saved); }));
  await expect(repeatMutation("isolated-token", { tenant: "tenant-test", principal: "actor-test" }, "/v1/batches", body, batchSchema)).resolves.toEqual(saved);
});

it("rejects admission for another unit count or an inconsistent approval", async () => {
  vi.stubGlobal("fetch", vi.fn(async () => json({ period: "2026-10", units: 2, admitted: true, refusal: null, budgets: [] })));
  await expect(usageAdmission("isolated-token", 1, "tenant-test")).rejects.toThrow("USAGE_SCOPE_MISMATCH");
  vi.stubGlobal("fetch", vi.fn(async () => json({ period: "2026-10", units: 1, admitted: false, refusal: null, budgets: [] })));
  await expect(usageAdmission("isolated-token", 1, "tenant-test")).rejects.toThrow("USAGE_SCOPE_MISMATCH");
});
