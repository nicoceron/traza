import type { Relationship } from "./models";
import { relationshipClusters, type RelationshipCluster } from "./product-model";
import { counterpartyId } from "./ui-model";

export type RelationshipSort = "count" | "name" | "recent";
export type RelationshipSelection = { subject: string; filter: string; sort: RelationshipSort; selected: string | null };
export const emptyRelationshipSelection = (subject: string): RelationshipSelection => ({ subject, filter: "", sort: "count", selected: null });

/** One filtered observation set owns every view; a hidden selection cannot survive. */
export function companyRelationshipView(subject: string, rows: Relationship[], state: RelationshipSelection) {
  const current = state.subject === subject ? state : emptyRelationshipSelection(subject);
  const own = rows.filter(row => row.source_entity_id === subject || row.target_entity_id === subject);
  const clusters = relationshipClusters(own, subject).filter(item => item.counterpartyName.toLocaleLowerCase("es").includes(current.filter.trim().toLocaleLowerCase("es"))).sort((a, b) => {
    const order = current.sort === "name" ? a.counterpartyName.localeCompare(b.counterpartyName, "es") : current.sort === "recent" ? (b.latestDate ?? "").localeCompare(a.latestDate ?? "") : b.relationshipCount - a.relationshipCount;
    return order || a.counterpartyId.localeCompare(b.counterpartyId);
  });
  const ids = new Set(clusters.map(item => item.counterpartyId));
  const relationships = own.filter(row => ids.has(counterpartyId(row, subject)));
  const selected = clusters.find(item => item.counterpartyId === current.selected) ?? null;
  const timeline = [...relationships].sort((a, b) => (b.valid_from ?? "").localeCompare(a.valid_from ?? "") || a.relationship_id.localeCompare(b.relationship_id));
  return { current, clusters, relationships, selected, timeline };
}

/** The selected counterpart stays visible even if outside the graph's bounded top set. */
export function graphCounterparties(clusters: RelationshipCluster[], selected: string | null, limit = 80) {
  const bounded = clusters.slice(0, limit);
  const chosen = clusters.find(item => item.counterpartyId === selected);
  return chosen && !bounded.some(item => item.counterpartyId === chosen.counterpartyId) ? [...bounded.slice(0, limit - 1), chosen] : bounded;
}

export function relationshipInspection(subject: string, rows: Relationship[], selected: RelationshipCluster) {
  const related = rows.filter(row => counterpartyId(row, subject) === selected.counterpartyId);
  return {
    title: selected.counterpartyName,
    evidence: related.flatMap(row => row.evidence),
    details: [
      ["Relaciones observadas", String(related.length)],
      ["Revisión", selected.reviewStatuses.join(", ") || "No reportada"],
      ["Periodo observado", `${selected.earliestDate?.slice(0, 10) ?? "—"} → ${selected.latestDate?.slice(0, 10) ?? "—"}`],
      ["Interpretación", "Actividad contractual; no prueba propiedad, control ni una conducta ilícita."],
    ] as Array<[string, string]>,
  };
}
