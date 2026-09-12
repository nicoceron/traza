import type { CompanyCandidate } from "./components/CompanyDiscovery";
let selected: CompanyCandidate | null = null;
export function selectSupplierForReview(candidate: CompanyCandidate) { selected = candidate; }
export function supplierForReview(candidateId: string | undefined, name: string) {
  return selected && selected.candidate_id === candidateId && selected.name === name ? selected : null;
}
