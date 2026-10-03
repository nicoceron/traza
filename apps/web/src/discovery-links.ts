import type { CompanyCandidate, CompanyDiscovery } from "./components/CompanyDiscovery";

// Company discovery continuity: the selected source observation is carried by
// its opaque candidate identifier together with the exact bounded query that
// returned it. Reload, back/forward and shared links resolve that identifier
// against the same query's validated result; nothing is selected by name.
export const companyCandidatePattern = /^company-candidate-[a-f0-9]{64}$/;
export const screeningTabs = ["overview", "financials", "procurement", "network", "screening", "evidence", "dossier"] as const;
export type ScreeningTab = typeof screeningTabs[number];
export type ScreeningSearch = { q: string; candidate?: string; entity: string | undefined; tab: ScreeningTab };
export type SuppliersSearch = { q?: string; candidate?: string };

// A hand-typed `?q=890900608` arrives JSON-parsed as a number; keep its exact digits.
function searchText(value: unknown, limit: number) {
  if (typeof value === "string") return value.slice(0, limit);
  return typeof value === "number" && Number.isSafeInteger(value) && value >= 0 ? String(value) : "";
}

/** The directory accepts 3–120 characters; shorter or longer text never selects a candidate. */
export function directoryQuery(value: unknown): string | null {
  const query = searchText(value, 1000).trim();
  return query.length >= 3 && query.length <= 120 ? query : null;
}
function candidateFor(raw: Record<string, unknown>, query: string | null) {
  return query && typeof raw.candidate === "string" && companyCandidatePattern.test(raw.candidate) ? raw.candidate : undefined;
}

export function screeningSearch(raw: Record<string, unknown>): ScreeningSearch {
  const q = searchText(raw.q, 160);
  const entity = typeof raw.entity === "string" ? raw.entity.slice(0, 300) : undefined;
  // A promoted entity and a directory observation are different identities; never both.
  const candidate = entity ? undefined : candidateFor(raw, directoryQuery(q));
  const tab = screeningTabs.includes(raw.tab as ScreeningTab) ? raw.tab as ScreeningTab : "overview";
  return { q, ...(candidate ? { candidate } : {}), entity, tab };
}

export function suppliersSearch(raw: Record<string, unknown>): SuppliersSearch {
  const q = directoryQuery(raw.q);
  if (!q) return {};
  const candidate = candidateFor(raw, q);
  return { q, ...(candidate ? { candidate } : {}) };
}

/** The response must answer this exact query; an identifier query is echoed masked. */
export function discoveryAnswers(result: Pick<CompanyDiscovery, "kind" | "query">, query: string) {
  if (result.kind === "name") return result.query === query.trim();
  const digits = query.replace(/[^0-9]/g, "").slice(0, 9);
  return digits.length === 9 && result.query === `******${digits.slice(6)}`;
}

/** Resolve the carried identifier exactly; an absent observation stays unselected. */
export function selectedCandidate(result: CompanyDiscovery | undefined, candidateId: string | undefined): CompanyCandidate | null {
  if (!result || !candidateId) return null;
  return result.candidates.find(candidate => candidate.candidate_id === candidateId) ?? null;
}

/** Review link for a supplier chosen from `query`'s results (not re-searched by its name). */
export function supplierReviewSearch(query: string, candidate: CompanyCandidate): ScreeningSearch {
  return { q: query, candidate: candidate.candidate_id, entity: undefined, tab: "overview" };
}
