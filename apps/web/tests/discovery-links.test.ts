// Real TanStack Router resolution in memory with the production discovery validators.
// Candidate identifiers and names below are isolated fixtures, not registry records.
import { createMemoryHistory, createRootRoute, createRoute, createRouter } from "@tanstack/react-router";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { companyDiscoverySchema, type CompanyDiscovery } from "../src/components/CompanyDiscovery";
import { discoveryAnswers, screeningSearch, selectedCandidate, supplierReviewSearch, suppliersSearch } from "../src/discovery-links";

const first = `company-candidate-${"a".repeat(64)}`, second = `company-candidate-${"b".repeat(64)}`;
beforeEach(() => { vi.stubGlobal("window", { addEventListener() {}, removeEventListener() {}, scrollTo() {}, location: { origin: "http://localhost", href: "http://localhost/" }, history: {} }); });
afterEach(() => { vi.unstubAllGlobals(); });
function router(entry: string) {
  const root = createRootRoute();
  const screening = createRoute({ getParentRoute: () => root, path: "/screening", validateSearch: screeningSearch });
  const suppliers = createRoute({ getParentRoute: () => root, path: "/suppliers", validateSearch: suppliersSearch });
  return createRouter({ routeTree: root.addChildren([screening, suppliers]), history: createMemoryHistory({ initialEntries: [entry] }), isServer: false });
}
const validated = (instance: ReturnType<typeof router>) => instance.state.matches.at(-1)!.search as Record<string, unknown>;
const candidate = (candidate_id: string, name = "Isolated Fixture S.A.S.") => ({
  candidate_id, name, identifier_masked: "******123", identifier_scheme: "NIT_CO_BASE", check_digit: null,
  check_digit_status: "not_declared_by_source", source_ids: ["source-a"], source_years: [2024], source_revision_ids: ["c".repeat(64)],
  evidence_page_sha256: ["d".repeat(64)], observation_count: 1, literal_name_conflict: true, match_method: "exact_name", identity_status: "source_observation_not_canonical",
});
const result = (query: string, kind: "name" | "nit" = "name"): CompanyDiscovery => companyDiscoverySchema.parse({
  version: "company-discovery/1", query, kind, candidates: [candidate(first), candidate(second)], suggestions: [], partial: false, truncated: false, ambiguous: true,
  coverage: { source_ids: ["source-a"], scope: "supersoc_largest_companies_publication_only", all_companies: false, source_rows: 2, retained_observations: 2, candidate_count: 2, excluded_rows: 0, publication_scan_complete: true, blocked_sources: {} },
  freshness: { observed_at: "2026-09-08T00:00:00Z", age_seconds: 0, status: "fresh", revision_id: "e".repeat(64) }, warnings: [], auto_merge: false,
});

it("keeps the exact selected observation through reload of a shared screening link", async () => {
  const instance = router(`/screening?q=Isolated%20Fixture&candidate=${second}&tab=evidence&tenant=foreign`);
  await instance.load();
  // The router passes unknown raw keys through; the screen reads only validated ones.
  expect(validated(instance)).toMatchObject({ q: "Isolated Fixture", candidate: second, tab: "evidence" });
  expect(validated(instance).entity).toBeUndefined();
  // Two observations share the literal name; only the carried identifier is selected.
  const value = result("Isolated Fixture");
  expect(selectedCandidate(value, validated(instance).candidate as string)?.candidate_id).toBe(second);
  expect(selectedCandidate(value, `company-candidate-${"f".repeat(64)}`)).toBeNull();
  expect(selectedCandidate(undefined, second)).toBeNull();
});

it("restores each prior selection on back and forward", async () => {
  const instance = router("/suppliers?q=Isolated%20Fixture");
  await instance.load();
  await instance.navigate({ to: "/suppliers", search: { q: "Isolated Fixture", candidate: first } });
  await instance.navigate({ to: "/suppliers", search: { q: "Isolated Fixture", candidate: second } });
  await instance.navigate({ to: "/screening", search: supplierReviewSearch("Isolated Fixture", candidate(second) as never) });
  expect(validated(instance)).toEqual({ q: "Isolated Fixture", candidate: second, entity: undefined, tab: "overview" });
  instance.history.back();
  await new Promise(resolve => setTimeout(resolve, 0));
  await instance.load();
  expect(validated(instance)).toEqual({ q: "Isolated Fixture", candidate: second });
  instance.history.back();
  await new Promise(resolve => setTimeout(resolve, 0));
  await instance.load();
  expect(validated(instance)).toEqual({ q: "Isolated Fixture", candidate: first });
  instance.history.forward();
  await new Promise(resolve => setTimeout(resolve, 0));
  await instance.load();
  expect(validated(instance)).toEqual({ q: "Isolated Fixture", candidate: second });
});

it("closes the schema: malformed, orphaned or competing selections are dropped", () => {
  expect(screeningSearch({ q: "Isolated Fixture", candidate: "company-candidate-xyz" })).toEqual({ q: "Isolated Fixture", entity: undefined, tab: "overview" });
  expect(screeningSearch({ q: "ab", candidate: first })).toEqual({ q: "ab", entity: undefined, tab: "overview" });
  expect(screeningSearch({ q: "Isolated Fixture", candidate: first, entity: "entity-one" })).toEqual({ q: "Isolated Fixture", entity: "entity-one", tab: "overview" });
  expect(suppliersSearch({ candidate: first })).toEqual({});
  expect(suppliersSearch({ q: "  Isolated Fixture  ", candidate: [first], extra: "x" })).toEqual({ q: "Isolated Fixture" });
  expect(suppliersSearch({ q: "x".repeat(121), candidate: first })).toEqual({});
  // A hand-typed NIT is JSON-parsed by the router; its exact digits are kept.
  expect(suppliersSearch({ q: 890000123, candidate: first })).toEqual({ q: "890000123", candidate: first });
  expect(suppliersSearch({ q: 8.9e8 + 0.5 })).toEqual({});
});

it("accepts a directory answer only for the exact requested query", () => {
  expect(discoveryAnswers(result("Isolated Fixture"), "  Isolated Fixture ")).toBe(true);
  expect(discoveryAnswers(result("Isolated Fixtures"), "Isolated Fixture")).toBe(false);
  expect(discoveryAnswers(result("******123", "nit"), "890.000.123-4")).toBe(true);
  expect(discoveryAnswers(result("******123", "nit"), "NIT 890000123")).toBe(true);
  expect(discoveryAnswers(result("******999", "nit"), "890000123")).toBe(false);
  expect(discoveryAnswers(result("******123", "nit"), "123")).toBe(false);
});
