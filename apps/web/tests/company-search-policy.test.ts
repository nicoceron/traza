// Isolated contract controls, never product records or live acceptance data.
import { describe, expect, it } from "vitest";
import { companyDiscoverySchema } from "../src/components/CompanyDiscovery";
import { CompanyDiscoveryCoverage, companySourceStatusLabel } from "../src/components/CompanyDiscoveryCoverage";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";

const candidate = {
  candidate_id: `company-candidate-${"a".repeat(64)}`, name: "Isolated fixture",
  identifier_masked: "******000", identifier_scheme: "NIT_CO_BASE", check_digit: null,
  check_digit_status: "not_declared_by_source", source_ids: ["source-a"], source_years: [],
  source_revision_ids: ["a".repeat(64)], evidence_page_sha256: ["b".repeat(64)],
  observation_count: 1, literal_name_conflict: false, match_method: "exact_name",
  identity_status: "source_observation_not_canonical",
};
const result = {
  version: "company-discovery/1", query: "Isolated fixture", kind: "name",
  candidates: [candidate], suggestions: [], partial: true, truncated: false, ambiguous: false,
  search: { policy: "bounded-company-name/1", candidate_pool_per_source: 200, suggestions_complete: false },
  coverage: {
    source_ids: ["source-a"], scope: "retained_corporate_source_observations", all_companies: false,
    source_rows: 1, retained_observations: 1, candidate_count: 1, excluded_rows: 0,
    publication_scan_complete: false, blocked_sources: { "source-b": "DIRECTORY_QUERY_TIMEOUT" },
    per_source: [
      { source_id: "source-a", status: "loaded", scope: "reviewed_company_forms_only", candidate_count: 1 },
      { source_id: "source-b", status: "unavailable", scope: "reviewed_company_forms_only", reasons: ["DIRECTORY_QUERY_TIMEOUT"] },
    ],
  },
  freshness: { observed_at: "2026-09-08T00:00:00Z", age_seconds: 0, status: "fresh", revision_id: "c".repeat(64) },
  warnings: [], auto_merge: false,
};

describe("general company search contract", () => {
  it("keeps successful source results and visibly distinguishes an unavailable source", () => {
    const parsed = companyDiscoverySchema.parse(result);
    const html = renderToStaticMarkup(createElement(CompanyDiscoveryCoverage, { result: parsed }));
    expect(html).toContain("Búsqueda parcial");
    expect(html).toContain("no equivale a cero resultados");
    expect(companySourceStatusLabel("not_loaded")).not.toEqual(companySourceStatusLabel("unavailable"));
  });
  it("accepts bounded suggestions only outside the candidate list", () => {
    const suggestion = { ...candidate, match_method: "typo_suggestion", match_details: { kind: "one_edit_suggestion", token_edits: 1, extra_tokens: 0 }, match_rank: [1, 0] };
    expect(companyDiscoverySchema.safeParse({ ...result, candidates: [], suggestions: [suggestion] }).success).toBe(true);
    expect(companyDiscoverySchema.safeParse({ ...result, candidates: [suggestion] }).success).toBe(false);
    expect(companyDiscoverySchema.safeParse({ ...result, suggestions: [candidate] }).success).toBe(false);
    expect(companyDiscoverySchema.safeParse({ ...result, suggestions: Array(6).fill(suggestion) }).success).toBe(false);
  });
  it("rejects candidates and suggestions from a source that did not successfully answer", () => {
    const fromFailed = { ...candidate, source_ids: ["source-b"] };
    expect(companyDiscoverySchema.safeParse({ ...result, candidates: [fromFailed] }).success).toBe(false);
    expect(companyDiscoverySchema.safeParse({ ...result, candidates: [], suggestions: [{ ...fromFailed, match_method: "typo_suggestion" }] }).success).toBe(false);
  });
});
