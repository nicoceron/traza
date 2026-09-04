import type { EntityDetail, GeographyProfile, Page, Relationship } from "./models";

export type PublicInvestigationResult = { generated_at: string; company: EntityDetail; relationships: Relationship[]; complete: boolean; territory: GeographyProfile | null; pages: number };
export interface InvestigationSource {
  company(id: string, signal: AbortSignal): Promise<EntityDetail>;
  relationships(id: string, cursor: string | null, signal: AbortSignal): Promise<Page<Relationship>>;
  territory(id: string, signal: AbortSignal): Promise<GeographyProfile>;
}

/** Read-only, bounded and abortable. No persistence, source ingestion or identity inference. */
export async function runPublicInvestigation(source: InvestigationSource, entityId: string, department: string, signal: AbortSignal, onStage: (stage: number) => void): Promise<PublicInvestigationResult> {
  signal.throwIfAborted(); onStage(0);
  const company = await source.company(entityId, signal);
  signal.throwIfAborted();
  if (company.entity_id !== entityId) throw new Error("La fuente devolvió una identidad diferente de la seleccionada.");
  onStage(1);
  const relationships = new Map<string, Relationship>();
  const seenCursors = new Set<string>();
  let cursor: string | null = null, pages = 0;
  do {
    signal.throwIfAborted();
    const page = await source.relationships(entityId, cursor, signal);
    signal.throwIfAborted();
    if (page.items.length > 100) throw new Error("La respuesta excedió el límite de 100 relaciones por página.");
    for (const row of page.items) {
      if (row.source_entity_id !== entityId && row.target_entity_id !== entityId) throw new Error("La respuesta incluyó una relación ajena al sujeto.");
      relationships.set(row.relationship_id, row);
    }
    cursor = page.next_cursor ?? null; pages += 1;
    if (cursor && seenCursors.has(cursor)) throw new Error("La fuente repitió el cursor de paginación.");
    if (cursor) seenCursors.add(cursor);
  } while (cursor && pages < 5);
  onStage(2);
  const territory = department ? await source.territory(department, signal) : null;
  signal.throwIfAborted();
  if (territory && (territory.geography.geography_id !== department || territory.geography.level !== "department")) throw new Error("El perfil territorial no coincide con el alcance solicitado.");
  onStage(3);
  return { generated_at: new Date().toISOString(), company, relationships: [...relationships.values()], complete: !cursor, pages, territory };
}
