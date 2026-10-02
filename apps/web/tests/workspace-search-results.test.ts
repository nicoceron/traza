import { expect, it } from "vitest";
import { searchGroupNote, searchRows } from "../src/workspace-search-results";
import type { SearchGroup } from "../src/workspace-search";

const group = { status: "ok", limit: 5, truncated: false, safe_code: null } as const;
it("keeps incomplete-directory warnings visible alongside bounded and empty matches", () => {
  const company: SearchGroup = { ...group, kind: "companies", partial: true, truncated: true, items: [{ candidate_id: "company-candidate-" + "a".repeat(64), name: "Isolated company", identifier_masked: "******123", source_ids: ["test"], match_method: "exact_name", identity_status: "source_observation_not_canonical" }] };
  expect(searchGroupNote(company)).toContain("Se muestran 1");
  expect(searchGroupNote(company)).toContain("Búsqueda parcial");
  expect(searchGroupNote({ ...company, truncated: false, items: [] })).toContain("Búsqueda parcial");
  expect(searchGroupNote({ ...group, kind: "sources", status: "unavailable", safe_code: "SOURCE_UNAVAILABLE", items: [] })).not.toContain("Sin coincidencias");
});

it("source and case deep links never copy the entered private query into the URL", () => {
  const query = "private customer query";
  const sources: SearchGroup = { ...group, kind: "sources", items: [{ asset_id: "public-asset", title: "Public catalog title", resource_kind: "table", source_system_id: "fixture", publisher_name: null, status: "available", access_class: "PUBLIC" }] };
  const cases: SearchGroup = { ...group, kind: "cases", items: [{ case_id: "case-isolated", title: "Private case title", kind: "shortlist", status: "draft", revision: 1, owner: null, updated_at: "2026-10-02T00:00:00Z" }] };
  expect(searchRows(sources, query)[0]?.link).toEqual({ to: "/sources", search: { q: "Public catalog title", asset: "public-asset" } });
  expect(searchRows(cases, query)[0]?.link).toEqual({ to: "/cases/$caseId/shortlist", params: { caseId: "case-isolated" } });
  expect(JSON.stringify([searchRows(sources, query), searchRows(cases, query)])).not.toContain(query);
});
