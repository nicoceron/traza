// Isolated contract fixtures; no real company, case or territory is asserted.
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { searchLink, searchWorkspace } from "../src/workspace-search";
import { caseLink, libraryQuery, readLibrary, defaultLibraryFilters } from "../src/case-library";

const empty = (kind: string, extra = {}) => ({ kind, status: "ok", limit: 5, truncated: false, safe_code: null, items: [], ...extra });
const unavailable = (kind: string, extra = {}) => ({ kind, status: "unavailable", limit: 5, truncated: false, safe_code: "SEARCH_GROUP_DEADLINE", items: [], ...extra });
const privateResult = (query = "isolated") => ({ schema_version: "workspace-search/1", query, scope: "private", deadline_ms: 4000, groups: [unavailable("companies", { partial: false }), empty("territories"), empty("questions"), { ...empty("cases"), items: [{ case_id: "case-test", title: "Isolated case", kind: "shortlist", status: "draft", revision: 2, owner: "actor", updated_at: "2026-09-30T00:00:00Z" }] }, empty("sources")] });
const json = (value: unknown) => new Response(JSON.stringify(value), { headers: { "content-type": "application/json" } });
beforeEach(() => { vi.stubGlobal("window", { location: { origin: "https://workspace.test" } }); });
afterEach(() => { vi.unstubAllGlobals(); vi.restoreAllMocks(); });

it("routes private and public users to their own gateways and keeps failed groups distinct from empty", async () => {
  const fetch = vi.fn().mockResolvedValueOnce(json(privateResult())).mockResolvedValueOnce(json({ ...privateResult(), scope: "public", groups: privateResult().groups.filter(group => group.kind !== "cases") }));
  vi.stubGlobal("fetch", fetch);
  const result = await searchWorkspace(" isolated ", { token: "" });
  expect(result.groups[0]).toMatchObject({ status: "unavailable", items: [] });
  expect(new URL(fetch.mock.calls[0]![0], "https://workspace.test").pathname).toBe("/api/cpdi-private");
  const open = await searchWorkspace("isolated", null);
  expect(open.groups.map(group => group.kind)).toEqual(["companies", "territories", "questions", "sources"]);
  expect(String(fetch.mock.calls[1]![0])).toContain("/api/cpdi-public?");
  expect(String(fetch.mock.calls[1]![0])).toContain("path=%2Fv1%2Fsearch%2Fpublic");
});

it("rejects late or foreign-scope responses, hidden items in failed groups and group reordering", async () => {
  const cases = [
    privateResult("other query"),
    { ...privateResult(), scope: "public" },
    { ...privateResult(), groups: [...privateResult().groups].reverse() },
    { ...privateResult(), groups: [{ ...unavailable("companies", { partial: false }), items: [{ candidate_id: "company-candidate-" + "a".repeat(64), name: "Hidden", identifier_masked: "******123", source_ids: ["test"], match_method: "exact_name", identity_status: "source_observation_not_canonical" }] }, ...privateResult().groups.slice(1)] },
  ];
  for (const value of cases) {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(json(value)));
    await expect(searchWorkspace("isolated", { token: "" })).rejects.toThrow();
  }
  await expect(searchWorkspace("x", null)).rejects.toThrow("SEARCH_QUERY_INVALID");
});

it("builds deep links from public identifiers or the tenant's own case path only", () => {
  expect(searchLink({ kind: "cases", item: { case_id: "case-test", title: "Private title", kind: "shortlist", status: "draft", revision: 1, owner: "actor", updated_at: "2026-09-30T00:00:00Z" } }, "private text")).toEqual({ to: "/cases/$caseId/shortlist", params: { caseId: "case-test" } });
  expect(searchLink({ kind: "territories", item: { geography_id: "geo-municipality", scheme: "DIVIPOLA", level: "municipality", code: "05001", name: "Isolated", parent_geography_id: "geo-department", geography_version_id: "v1" } }, "x")).toEqual({ to: "/markets", search: { department: "geo-department", municipality: "geo-municipality" } });
  expect(caseLink({ kind: "opportunity", case_id: "case-test" }).to).toBe("/cases/$caseId/opportunity");
});

it("serializes only applied library filters and rejects duplicate rows", async () => {
  const query = libraryQuery({ ...defaultLibraryFilters, assignee: "actor", freshness: "stale" }, "opaque");
  expect(Object.fromEntries(query)).toEqual({ assignee: "actor", freshness: "stale", limit: "20", cursor: "opaque" });
  expect(() => libraryQuery({ ...defaultLibraryFilters, kind: "case", owner: "actor" }, null)).toThrow();
  const item = { case_id: "case-test", title: "Isolated", kind: "case", status: "open", revision: null, work_sha256: null, owner: null, disposition: null, decided_by: null, subjects: [], subject_count: 0, missing_required: 0, stale_required: 0, unreviewed_checks: 0, candidate_findings: 0, open_tasks: 0, assigned_to_me: false, has_opportunity_evidence: false, updated_at: "2026-09-30T00:00:00Z" };
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue(json({ items: [item, item], next_cursor: null, as_of: "2026-09-30T00:00:00Z", projection_watermark: 1, order: "updated_desc_case_id/1" })));
  await expect(readLibrary("", defaultLibraryFilters)).rejects.toThrow("LIBRARY_DUPLICATE_ITEM");
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue(json({ items: [{ ...item, revision: 2 }], next_cursor: null, as_of: "2026-09-30T00:00:00Z", projection_watermark: 1, order: "updated_desc_case_id/1" })));
  await expect(readLibrary("", defaultLibraryFilters)).rejects.toThrow();
});
