import { lazy, Suspense, useEffect, useMemo, useState } from "react";
import { ExternalLink } from "lucide-react";
import { displayFact, emptyFilter, filterObservations, graphElements, kindLabels, mapDepartments, reconcileSelection, timelineItems, type EvidenceFilter, type Observation, type StepProgress } from "../investigations";
import { officialUrl } from "./EvidenceInspector";
import { Badge, EmptyState, Panel } from "./ui";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "./ui/tabs";

const EvidenceMap = lazy(() => import("./InvestigationEvidenceMap").then(module => ({ default: module.InvestigationEvidenceMap })));
const EvidenceGraph = lazy(() => import("./InvestigationEvidenceGraph").then(module => ({ default: module.InvestigationEvidenceGraph })));

/**
 * S26 evidence views. Table, timeline, map and graph share one selected observation
 * identity and one filter; filtering the selection out clears it in every view.
 */
export function InvestigationEvidence({ observations, steps, reviewedRelations, selectedId, onSelect, checked, onCheck, attached }: {
  observations: Observation[]; steps: StepProgress[]; reviewedRelations: readonly string[]; selectedId: string | null; onSelect: (id: string | null) => void;
  checked: Set<string>; onCheck: (id: string, on: boolean) => void; attached: Map<string, string>;
}) {
  const [filter, setFilter] = useState<EvidenceFilter>(emptyFilter);
  const [view, setView] = useState("table");
  const visible = useMemo(() => filterObservations(observations, filter), [observations, filter]);
  const timeline = useMemo(() => timelineItems(visible), [visible]);
  const departments = useMemo(() => mapDepartments(visible), [visible]);
  const graph = useMemo(() => graphElements(visible, reviewedRelations), [visible, reviewedRelations]);
  useEffect(() => { const next = reconcileSelection(selectedId, visible); if (next !== selectedId) onSelect(next); }, [visible, selectedId, onSelect]);
  const selected = visible.find(item => item.observation_id === selectedId) ?? null;
  const kinds = [...new Set(observations.map(item => item.kind))];
  const stepTitle = (id: string) => steps.find(step => step.step_id === id)?.title ?? id;
  const pick = (id: string) => onSelect(id === selectedId ? null : id);
  const selectDepartment = (code: string) => { const first = departments.find(item => item.code === code)?.observationIds[0]; if (first) onSelect(first); };
  return <div className="investigation-evidence">
    <Panel title="Evidencia retenida" subtitle={`${visible.length} de ${observations.length} observaciones inmutables. Una misma selección se refleja en tabla, línea de tiempo, mapa y relaciones.`}>
      <form className="work-form-grid investigation-filters" onSubmit={event => event.preventDefault()} aria-label="Filtros compartidos de evidencia">
        <label>Buscar en la evidencia<input value={filter.query} maxLength={120} onChange={event => setFilter({ ...filter, query: event.target.value })} placeholder="Nombre, grupo, territorio…" /></label>
        <label>Paso<select value={filter.stepId} onChange={event => setFilter({ ...filter, stepId: event.target.value })}><option value="">Todos los pasos</option>{steps.map(step => <option key={step.step_id} value={step.step_id}>{step.title}</option>)}</select></label>
        <label>Tipo<select value={filter.kind} onChange={event => setFilter({ ...filter, kind: event.target.value })}><option value="">Todos los tipos</option>{kinds.map(kind => <option key={kind} value={kind}>{kindLabels[kind]}</option>)}</select></label>
        {filter.query || filter.stepId || filter.kind ? <button type="button" className="button button-secondary" onClick={() => setFilter(emptyFilter)}>Quitar filtros</button> : null}
      </form>
      <p role="status" className="muted">{selected ? `Seleccionada: ${selected.label} (${kindLabels[selected.kind]}).` : "Sin observación seleccionada."}</p>
      <Tabs value={view} onValueChange={setView} className="workspace-tabs">
        <TabsList className="workspace-tablist" aria-label="Vistas de evidencia"><TabsTrigger value="table">Tabla ({visible.length})</TabsTrigger><TabsTrigger value="timeline">Línea de tiempo ({timeline.length})</TabsTrigger><TabsTrigger value="map">Mapa ({departments.length})</TabsTrigger><TabsTrigger value="graph">Relaciones ({graph.edges.length})</TabsTrigger></TabsList>
        <TabsContent value="table">
          {visible.length ? <div className="table-scroll"><table className="data-table investigation-table"><caption className="sr-only">Observaciones retenidas; selecciona una fila para inspeccionarla</caption><thead><tr><th>Adjuntar</th><th>Observación</th><th>Tipo</th><th>Paso</th><th>Fuente y revisión</th><th>Ver</th></tr></thead><tbody>
            {visible.map(item => <tr key={item.observation_id} aria-selected={item.observation_id === selectedId} data-selected={item.observation_id === selectedId || undefined}>
              <td><input type="checkbox" aria-label={`Seleccionar ${item.label} para adjuntar`} checked={checked.has(item.observation_id)} onChange={event => onCheck(item.observation_id, event.target.checked)} />{attached.has(item.observation_id) ? <small><br />En caso {attached.get(item.observation_id)}</small> : null}</td>
              <td><strong>{item.label}</strong>{item.entity ? <small><br />{item.entity.label}{item.entity.identifier ? ` · ${item.entity.identifier}` : ""}</small> : null}</td>
              <td>{kindLabels[item.kind]}{item.processing === "deterministic_calculation" ? <><br /><Badge tone="info">Cálculo</Badge></> : null}</td>
              <td>{stepTitle(item.step_id)}</td>
              <td>{item.locator.source_id}<small><br />{item.locator.source_revision.slice(0, 40)}</small></td>
              <td><button type="button" className="table-action" aria-pressed={item.observation_id === selectedId} onClick={() => pick(item.observation_id)}>{item.observation_id === selectedId ? "Seleccionada" : "Inspeccionar"}</button></td>
            </tr>)}
          </tbody></table></div> : <EmptyState title="Ninguna observación coincide con los filtros" detail="Quitar filtros no consulta fuentes de nuevo; solo muestra la evidencia ya retenida." />}
        </TabsContent>
        <TabsContent value="timeline">
          {timeline.length ? <ol className="investigation-timeline">{timeline.map(item => <li key={item.observation_id} data-selected={item.observation_id === selectedId || undefined}><time dateTime={item.event_date!}>{item.event_date}</time><button type="button" className="table-action" aria-pressed={item.observation_id === selectedId} onClick={() => pick(item.observation_id)}>{item.label}</button><small>{item.entity?.label ?? kindLabels[item.kind]} · fecha publicada por la fuente</small></li>)}</ol> : <EmptyState title="Sin fechas exactas en la evidencia visible" detail="Solo se ubican en la línea de tiempo las fechas publicadas por la fuente; no se infieren fechas ausentes." />}
        </TabsContent>
        <TabsContent value="map">
          {departments.length ? <>
            {view === "map" ? <Suspense fallback={<p role="status">Cargando mapa…</p>}><EvidenceMap departments={departments} selectedCode={selected?.geography?.code ?? null} onSelect={selectDepartment} /></Suspense> : null}
            <ul className="investigation-map-list" aria-label="Departamentos con evidencia">{departments.map(item => <li key={item.code}><button type="button" className="table-action" aria-pressed={selected?.geography?.code === item.code} onClick={() => selectDepartment(item.code)}>{item.name} ({item.code})</button> · {item.observationIds.length} observaciones · {item.basis}</li>)}</ul>
          </> : <EmptyState title="Sin geometría válida en la evidencia visible" detail="Solo se dibujan observaciones con un código DIVIPOLA exacto de departamento; no se geocodifican nombres ni direcciones." />}
        </TabsContent>
        <TabsContent value="graph">
          {graph.edges.length ? <>
            {view === "graph" ? <Suspense fallback={<p role="status">Cargando relaciones…</p>}><EvidenceGraph elements={graph} selectedId={selectedId} onSelect={pick} /></Suspense> : null}
            <div className="table-scroll"><table className="data-table"><caption className="sr-only">Relaciones revisadas equivalentes al grafo</caption><thead><tr><th>Origen</th><th>Relación</th><th>Destino</th><th>Ver</th></tr></thead><tbody>{graph.edges.map(edge => { const item = visible.find(value => value.observation_id === edge.observationId)!; return <tr key={edge.id} data-selected={edge.observationId === selectedId || undefined}><td>{item.relation!.source_label}</td><td>Compradora que publica el registro</td><td>{item.relation!.target_label}</td><td><button type="button" className="table-action" aria-pressed={edge.observationId === selectedId} onClick={() => pick(edge.observationId)}>Inspeccionar</button></td></tr>; })}</tbody></table></div>
          </> : <EmptyState title="Sin relaciones revisadas en la evidencia visible" detail="Solo se dibujan relaciones de tipos revisados (entidad compradora que publica un registro SECOP). Una coincidencia por nombre en una lista nunca es una arista." />}
        </TabsContent>
      </Tabs>
    </Panel>
    <ObservationDetail observation={selected} onClear={() => onSelect(null)} />
  </div>;
}

function ObservationDetail({ observation, onClear }: { observation: Observation | null; onClear: () => void }) {
  if (!observation) return <Panel title="Inspector de evidencia"><EmptyState title="Selecciona una observación" detail="El inspector muestra el valor exacto, la fuente, la revisión, el localizador y los límites." /></Panel>;
  const url = officialUrl(observation.locator.source_url);
  return <Panel title={observation.label} subtitle={`${kindLabels[observation.kind]} · ${observation.processing === "deterministic_calculation" ? "cálculo determinista sobre observaciones retenidas" : "observación original de la fuente"}`} action={<button type="button" className="button button-secondary" onClick={onClear}>Quitar selección</button>}>
    <dl className="detail-grid">{observation.facts.map(fact => <div key={fact.field}><dt>{fact.label}</dt><dd>{displayFact(fact)}</dd></div>)}</dl>
    {observation.geography ? <p>Territorio: {observation.geography.name} ({observation.geography.code}) · {observation.geography.basis}</p> : null}
    {observation.relation ? <p>Relación revisada: {observation.relation.source_label} → {observation.relation.target_label}. No prueba adjudicación, pago ni vigencia.</p> : null}
    <h3>Localizador exacto</h3>
    <dl className="detail-grid"><div><dt>Fuente</dt><dd>{observation.locator.source_id}</dd></div><div><dt>Revisión</dt><dd><code>{observation.locator.source_revision}</code></dd></div><div><dt>Registro</dt><dd><code>{observation.locator.record}</code></dd></div><div><dt>Leída</dt><dd>{new Date(observation.locator.retrieved_at).toLocaleString("es-CO")}</dd></div></dl>
    {url ? <a className="button button-secondary" href={url} target="_blank" rel="noreferrer">Abrir fuente oficial <ExternalLink size={14} /></a> : <p className="muted">Sin enlace público permitido; se conserva el localizador textual.</p>}
    {observation.limitations.length ? <details><summary>Límites de interpretación</summary><ul>{observation.limitations.map(item => <li key={item}>{item}</li>)}</ul></details> : null}
    <details><summary>Integridad</summary><p>Observación <code>{observation.observation_id}</code></p><p>SHA-256 <code>{observation.sha256}</code></p>{observation.locator.content_sha256 ? <p>Contenido fuente <code>{observation.locator.content_sha256}</code></p> : null}{observation.derived_from.length ? <p>Derivada de: {observation.derived_from.join(", ")}</p> : null}</details>
  </Panel>;
}
