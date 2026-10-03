// Isolated unit fixtures for batch exports and portfolio watches; never product records.
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { initialContent, type Work } from "../src/workflows";
import {
  batchExportHeaders,
  batchSchema,
  downloadBatchResults,
  memberWatchContent,
  parseQuotedCsv,
  readPortfolioWatches,
  type Batch,
  type Portfolio,
} from "../src/repeated-work";

const scope = { tenant: "tenant-test", principal: "principal-test" };
const token = "isolated-test-token-not-a-secret";
const item = (row_id: string, state: Batch["items"][number]["state"], extra: Partial<Batch["items"][number]> = {}) => ({
  row_id, case_id: `case-test-${row_id}`, source_identities: [], case_revision: 1, error: null, duplicate_of: null, state,
  attempts: 0, ever_started: false, refresh_generation: 1, result_revision: null, error_code: null, lease_until: null, ...extra,
});
const batch: Batch = batchSchema.parse({
  batch_id: "batch_test", tenant_id: scope.tenant, title: "Isolated batch", policy_version: "test-v1", version: 6, state: "partial",
  created_at: "2026-10-02T00:00:00Z", updated_at: "2026-10-02T00:00:00Z",
  items: [item("1", "succeeded", { result_revision: 2, attempts: 1, ever_started: true }), item("2", "failed", { error_code: "SOURCE_UNAVAILABLE", attempts: 3 }), item("3", "cancelled")],
});
const quote = (cells: string[]) => cells.map(cell => `"${cell.replaceAll('"', '""')}"`).join(",") + "\r\n";
function csvFor(value: Batch, version = value.version) {
  return quote([...batchExportHeaders]) + value.items.map(row => quote([value.batch_id, String(version), value.state, "'=Isolated \"title\"", value.policy_version, value.updated_at, row.row_id, row.case_id, "1", "", row.state, "", String(row.attempts), "no", "1", "", row.error_code ?? "", "", ""])).join("");
}
function jsonFor(value: Batch, extra: Record<string, unknown> = {}) {
  const counts = { pending: 0, running: 0, succeeded: 0, failed: 0, cancelled: 0, duplicate: 0 };
  for (const row of value.items) counts[row.state]++;
  return JSON.stringify({ kind: "batch.results/1", batch_id: value.batch_id, tenant_id: value.tenant_id, title: value.title, policy_version: value.policy_version, version: value.version, state: value.state, created_at: value.created_at, updated_at: value.updated_at, exported_at: "2026-10-02T01:00:00Z", item_count: value.items.length, state_counts: counts, items: value.items, ...extra });
}
async function digest(text: string) {
  return Array.from(new Uint8Array(await crypto.subtle.digest("SHA-256", new TextEncoder().encode(text))), byte => byte.toString(16).padStart(2, "0")).join("");
}
async function attachment(text: string, type: string, etag?: string) {
  return new Response(text, { headers: { "content-type": type, etag: etag ?? `"${await digest(text)}"` } });
}
let clicks: string[] = [];
beforeEach(() => {
  clicks = [];
  vi.stubGlobal("window", { location: { origin: "http://127.0.0.1:18080" } });
  vi.stubGlobal("document", { createElement: () => { const anchor = { href: "", download: "", click: () => clicks.push(anchor.download) }; return anchor; } });
  vi.spyOn(URL, "createObjectURL").mockReturnValue("blob:isolated");
  vi.spyOn(URL, "revokeObjectURL").mockReturnValue(undefined);
});
afterEach(() => { vi.unstubAllGlobals(); vi.restoreAllMocks(); });

it("downloads only the verified exact version with every row of the CSV export", async () => {
  const requests: string[] = [];
  vi.stubGlobal("fetch", vi.fn(async (url: string) => { requests.push(url); return attachment(csvFor(batch), "text/csv; charset=utf-8"); }));
  await expect(downloadBatchResults(token, scope, batch, "csv")).resolves.toEqual({ filename: "lote-batch-test-v6.csv", rows: 3 });
  const query = new URL(requests[0]!, window.location.origin).searchParams;
  expect([query.get("path"), query.get("version"), query.get("format")]).toEqual(["/v1/batches/batch_test/export", "6", "csv"]);
  expect(clicks).toEqual(["lote-batch-test-v6.csv"]);
});

it("refuses tampered, re-versioned or partial attachments before saving", async () => {
  for (const [body, etag, code] of [
    [csvFor(batch), `"${"0".repeat(64)}"`, "BATCH_EXPORT_INTEGRITY_INVALID"],
    [csvFor(batch, 5), undefined, "BATCH_EXPORT_SCOPE_MISMATCH"],
    [csvFor({ ...batch, items: batch.items.slice(0, 2) }), undefined, "BATCH_EXPORT_SCOPE_MISMATCH"],
    [csvFor(batch).replace('"lote_id"', "lote_id"), undefined, "BATCH_EXPORT_INTEGRITY_INVALID"],
  ] as const) {
    vi.stubGlobal("fetch", vi.fn(async () => attachment(body, "text/csv; charset=utf-8", etag)));
    await expect(downloadBatchResults(token, scope, batch, "csv")).rejects.toThrow(code);
  }
  expect(clicks).toEqual([]);
});

it("binds the JSON export to tenant, version, rows and per-state counts", async () => {
  vi.stubGlobal("fetch", vi.fn(async () => attachment(jsonFor(batch), "application/json")));
  await expect(downloadBatchResults(token, scope, batch, "json")).resolves.toEqual({ filename: "lote-batch-test-v6.json", rows: 3 });
  for (const extra of [{ tenant_id: "tenant-other" }, { version: 7 }, { state_counts: { pending: 0, running: 0, succeeded: 3, failed: 0, cancelled: 0, duplicate: 0 } }, { items: batch.items.slice(1) }]) {
    vi.stubGlobal("fetch", vi.fn(async () => attachment(jsonFor(batch, extra), "application/json")));
    await expect(downloadBatchResults(token, scope, batch, "json")).rejects.toThrow();
  }
  expect(clicks).toEqual(["lote-batch-test-v6.json"]);
});

it("surfaces a changed batch version instead of exporting another revision", async () => {
  vi.stubGlobal("fetch", vi.fn(async () => new Response(JSON.stringify({ error: { code: "BATCH_EXPORT_VERSION_CHANGED" } }), { status: 409, headers: { "content-type": "application/json" } })));
  await expect(downloadBatchResults(token, scope, batch, "csv")).rejects.toThrow("BATCH_EXPORT_VERSION_CHANGED");
  expect(clicks).toEqual([]);
});

it("reads only fully quoted server CSV, including quotes and line breaks inside cells", () => {
  expect(parseQuotedCsv('"a","b ""c"""\r\n"line\nbreak",""\r\n')).toEqual([["a", 'b "c"'], ["line\nbreak", ""]]);
  for (const bad of ['a,"b"\r\n', '"a","b"', '"a"\n', '"a""\r\n']) expect(() => parseQuotedCsv(bad)).toThrow("BATCH_EXPORT_INTEGRITY_INVALID");
});

const portfolio: Portfolio = {
  portfolio_id: "portfolio-test", tenant_id: scope.tenant, version: 2, title: "Isolated portfolio", owner: scope.principal, updated_at: "2026-10-02T00:00:00Z",
  members: [{ case_id: "case-a", owner: scope.principal, relationship: "Proveedor", tags: [], next_review: null }, { case_id: "case-b", owner: scope.principal, relationship: "Cliente", tags: [], next_review: null }],
};
const watch = (case_id: string, tenant_id = scope.tenant) => ({
  watch_id: `watch-${case_id}`, tenant_id, version: 1, title: "Isolated watch", case_id, owner: scope.principal, policy_version: "test-v1",
  interval_hours: 24, freshness_hours: 48, enabled: true, next_due: "2026-10-02T00:00:00Z", last_attempt: null, last_success: null, last_error: null, source_revisions: {}, activity: "never_succeeded",
});
const coverage = (members: unknown[]) => new Response(JSON.stringify({ portfolio_id: portfolio.portfolio_id, tenant_id: scope.tenant, portfolio_version: 2, members }), { headers: { "content-type": "application/json" } });

it("reads portfolio watch coverage bound to each saved member and tenant", async () => {
  const requests: string[] = [];
  vi.stubGlobal("fetch", vi.fn(async (url: string, init: RequestInit) => { requests.push(`${init.method} ${url}`); return coverage([{ case_id: "case-a", watches: [watch("case-a")] }, { case_id: "case-b", watches: [] }]); }));
  const value = await readPortfolioWatches(token, scope, portfolio);
  expect(value.members.map(member => member.watches.length)).toEqual([1, 0]);
  expect(requests).toEqual([`GET /api/cpdi-private?${new URLSearchParams({ path: "/v1/portfolios/portfolio-test/watches" })}`]);
  for (const members of [[{ case_id: "case-b", watches: [watch("case-a")] }], [{ case_id: "case-a", watches: [watch("case-a", "tenant-other")] }]]) {
    vi.stubGlobal("fetch", vi.fn(async () => coverage(members)));
    await expect(readPortfolioWatches(token, scope, portfolio)).rejects.toThrow("REPEAT_SCOPE_MISMATCH");
  }
});

it("derives a watch only from a relationship case with its retained policy version", () => {
  const content = initialContent(scope.principal);
  content.scope.policy_version = "test-v1";
  const work = { case_id: "case-a", kind: "relationship", title: "Revisión ".repeat(40), content } as unknown as Work;
  const value = memberWatchContent(work, portfolio.members[0]!);
  expect(value).toMatchObject({ case_id: "case-a", owner: scope.principal, policy_version: "test-v1", interval_hours: 24, freshness_hours: 48, enabled: true });
  expect(Array.from(value.title)).toHaveLength(160);
  expect(() => memberWatchContent({ ...work, kind: "market" } as Work, portfolio.members[0]!)).toThrow("WATCH_SCOPE_INVALID");
  expect(() => memberWatchContent(work, portfolio.members[1]!)).toThrow("REPEAT_SCOPE_MISMATCH");
  const noPolicy = { ...work, content: { ...content, scope: { ...content.scope, policy_version: "" } } } as Work;
  expect(() => memberWatchContent(noPolicy, portfolio.members[0]!)).toThrow("WATCH_SCOPE_INVALID");
});
