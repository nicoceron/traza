import { useCallback, useEffect, useMemo, useState } from "react";
import type { Relationship } from "../models";
import { companyRelationshipView, emptyRelationshipSelection, graphCounterparties, relationshipInspection, type RelationshipSelection, type RelationshipSort } from "../company-relationships";
import { counterpartyId, formatNumber, humanizeStatus } from "../ui-model";
import { useEvidenceInspectorControls } from "./EvidenceInspector";
import { RelationshipGraph } from "./RelationshipGraph";
import { Badge, EmptyState, Panel } from "./ui";

export function useCompanyRelationships(subject: string, rows: Relationship[]) {
  const [state, setState] = useState(() => emptyRelationshipSelection(subject));
  const { open, replace } = useEvidenceInspectorControls();
  const scope = `company-relationships:${subject}`;
  const model = useMemo(() => companyRelationshipView(subject, rows, state), [subject, rows, state]);
  useEffect(() => { setState(emptyRelationshipSelection(subject)); return () => replace(scope, null); }, [subject, scope, replace]);
  useEffect(() => {
    // Refresh only an already-open owned inspector. Closing it does not reopen it.
    replace(scope, model.selected ? { ...relationshipInspection(subject, model.relationships, model.selected), scopeKey: scope } : null);
    if (state.subject === subject && state.selected && !model.selected) setState(prior => ({ ...prior, selected: null }));
  }, [model, scope, subject, replace, state.subject, state.selected]);
  const select = useCallback((id: string) => {
    const selected = model.clusters.find(item => item.counterpartyId === id);
    if (!selected) return;
    setState(prior => ({ ...(prior.subject === subject ? prior : emptyRelationshipSelection(subject)), selected: id }));
    open({ ...relationshipInspection(subject, model.relationships, selected), scopeKey: scope });
  }, [model.clusters, model.relationships, subject, scope, open]);
  const update = (patch: Partial<Pick<RelationshipSelection, "filter" | "sort">>) => {
    const next = { ...model.current, ...patch };
    const visible = companyRelationshipView(subject, rows, next).selected;
    setState({ ...next, selected: visible?.counterpartyId ?? null });
    if (!visible) replace(scope, null);
  };
  const clear = () => { setState({ ...model.current, selected: null }); replace(scope, null); };
  return { ...model, select, update, clear };
}
export type CompanyRelationshipView = ReturnType<typeof useCompanyRelationships>;

export function RelationshipWorkspace({ view, subjectId, subjectName, mode }: { view: CompanyRelationshipView; subjectId: string; subjectName: string; mode: "table" | "network" }) {
  const [page, setPage] = useState(0), [timelinePage, setTimelinePage] = useState(0);
  const membership = view.clusters.map(item => item.counterpartyId).join("\n");
  useEffect(() => { setPage(0); setTimelinePage(0); }, [membership]);
  useEffect(() => { setTimelinePage(0); }, [view.selected?.counterpartyId]);
  const currentPage = Math.min(page, Math.max(0, Math.ceil(view.clusters.length / 20) - 1));
  const visible = view.clusters.slice(currentPage * 20, (currentPage + 1) * 20);
  const graphItems = graphCounterparties(view.clusters, view.selected?.counterpartyId ?? null);
  const timeline = view.selected ? view.timeline.filter(row => counterpartyId(row, subjectId) === view.selected!.counterpartyId) : view.timeline;
  const currentTimeline = Math.min(timelinePage, Math.max(0, Math.ceil(timeline.length / 30) - 1));
  return <div className="stack">
    <Panel title={mode === "table" ? "Actividad de contratación pública" : "Relaciones observadas"} subtitle="Tabla, red, cronología e inspector comparten filtro y selección sobre la misma ventana promovida. No representa toda la historia contractual.">
      <div className="table-toolbar relationship-toolbar">
        <label>Filtrar contraparte<input aria-label="Filtrar contraparte" value={view.current.filter} onChange={event => view.update({ filter: event.target.value })} /></label>
        <label>Orden<select aria-label="Ordenar contrapartes" value={view.current.sort} onChange={event => view.update({ sort: event.target.value as RelationshipSort })}><option value="count">Más relaciones</option><option value="name">Nombre A–Z</option><option value="recent">Más reciente</option></select></label>
        <Badge tone="info">{view.clusters.length} contrapartes · {view.relationships.length} relaciones filtradas</Badge>
      </div>
      {view.selected ? <div className="action-row" role="status"><strong>Seleccionada: {view.selected.counterpartyName}</strong><button className="button button-secondary" onClick={() => view.select(view.selected!.counterpartyId)}>Ver evidencia</button><button className="button button-secondary" onClick={view.clear}>Quitar selección</button></div> : null}
      {!view.clusters.length ? <EmptyState title="Sin contrapartes coincidentes" detail="Cambia el filtro o revisa la cobertura de la ventana promovida." /> : mode === "network" ? <div className="network-workbench">
        <RelationshipGraph relationships={view.relationships} subjectEntityId={subjectId} subjectName={subjectName} selectedCounterparty={view.selected?.counterpartyId ?? null} counterparties={graphItems} onSelectCounterparty={view.select} />
        <div className="network-index" aria-label="Contrapartes de la red">{graphItems.map(item => <button type="button" key={item.counterpartyId} aria-pressed={view.selected?.counterpartyId === item.counterpartyId} onClick={() => view.select(item.counterpartyId)}><strong>{item.counterpartyName}</strong><span>{item.relationshipCount} relaciones · inspeccionar</span></button>)}</div>
      </div> : <>
        <div className="table-scroll"><table className="data-table"><thead><tr><th scope="col">Contraparte</th><th scope="col">Relaciones</th><th scope="col">Desde</th><th scope="col">Hasta</th><th scope="col">Recibos</th><th scope="col">Revisión</th></tr></thead><tbody>{visible.map(item => <tr key={item.counterpartyId} data-selected={view.selected?.counterpartyId === item.counterpartyId}>
          <th scope="row"><button className="table-action" aria-pressed={view.selected?.counterpartyId === item.counterpartyId} onClick={() => view.select(item.counterpartyId)}>{item.counterpartyName}</button></th><td>{formatNumber(item.relationshipCount)}</td><td>{item.earliestDate?.slice(0, 10) ?? "Sin fecha"}</td><td>{item.latestDate?.slice(0, 10) ?? "Sin fecha"}</td><td>{item.evidenceCount}</td><td>{humanizeStatus(item.reviewStatuses.join(", "))}</td>
        </tr>)}</tbody></table></div>
        <div className="pagination-controls"><span>Página {currentPage + 1} de {Math.max(1, Math.ceil(view.clusters.length / 20))}</span><div className="action-row"><button className="button button-secondary" disabled={currentPage === 0} onClick={() => setPage(currentPage - 1)}>Anterior</button><button className="button button-secondary" disabled={(currentPage + 1) * 20 >= view.clusters.length} onClick={() => setPage(currentPage + 1)}>Siguiente</button></div></div>
      </>}
      <p className="muted">Frecuencia y fechas describen relaciones fuente; no prueban propiedad ni control. Las observaciones sin fecha permanecen explícitas. No se infieren ubicaciones para dibujar un mapa.</p>
    </Panel>
    <Panel title="Cronología de relaciones" subtitle={view.selected ? `Relaciones de ${view.selected.counterpartyName}; cada fila abre la misma selección y sus recibos.` : "Relaciones del filtro, ordenadas por fecha de inicio; las observaciones sin fecha aparecen al final."}>
      {timeline.length ? <><ol className="relationship-timeline">{timeline.slice(currentTimeline * 30, (currentTimeline + 1) * 30).map(row => {
        const id = counterpartyId(row, subjectId), cluster = view.clusters.find(item => item.counterpartyId === id)!;
        return <li key={row.relationship_id}><button className="table-action" aria-pressed={view.selected?.counterpartyId === id} onClick={() => { setTimelinePage(0); view.select(id); }}>{cluster.counterpartyName}</button><span>{row.valid_from?.slice(0, 10) ?? "Inicio no reportado"} → {row.valid_to?.slice(0, 10) ?? "Fin no reportado"} · {humanizeStatus(row.relationship_type)} · {row.evidence.length} recibos</span></li>;
      })}</ol><div className="pagination-controls"><span>{timeline.length} relaciones · página {currentTimeline + 1} de {Math.ceil(timeline.length / 30)}</span><div className="action-row"><button className="button button-secondary" disabled={currentTimeline === 0} onClick={() => setTimelinePage(currentTimeline - 1)}>Relaciones anteriores</button><button className="button button-secondary" disabled={(currentTimeline + 1) * 30 >= timeline.length} onClick={() => setTimelinePage(currentTimeline + 1)}>Más relaciones</button></div></div></> : <p>No hay relaciones en esta selección.</p>}
    </Panel>
  </div>;
}
