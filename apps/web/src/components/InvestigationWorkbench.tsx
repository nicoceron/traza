import { useEffect, useRef, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Download, Play, Search, X } from "lucide-react";
import { api, publicReadOptions } from "../api";
import type { EntityDetail, EntitySummary, GeographyProfile, GeographyUnit, Page, Relationship } from "../models";
import { financialYearRows, formatNumber, numericChangePercent } from "../ui-model";
import { relationshipClusters } from "../product-model";
import { downloadJson } from "../workspace-export";
import { Badge, CoverageNotice, EmptyState, ErrorState, EvidenceList, Panel, Stat } from "./ui";
import { useEvidenceInspector } from "./EvidenceInspector";
import { runPublicInvestigation, type PublicInvestigationResult } from "../public-investigation";

const stages = ["Perfil e identidad", "Relaciones acotadas", "Contexto territorial", "Síntesis y recibos"];

export function InvestigationWorkbench() {
  const [input, setInput] = useState("");
  const [term, setTerm] = useState("");
  const [entityId, setEntityId] = useState("");
  const [department, setDepartment] = useState("");
  const [result, setResult] = useState<PublicInvestigationResult | null>(null);
  const [stage, setStage] = useState(-1);
  const [running, setRunning] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [cancelled, setCancelled] = useState(false);
  const controller = useRef<AbortController | null>(null);
  const inspect = useEvidenceInspector();
  useEffect(() => () => controller.current?.abort(), []);
  const entities = useQuery({ queryKey: ["investigation-entity-search", term], queryFn: () => api.entitySearch<Page<EntitySummary>>({ query: term, entity_types: ["legal_entity"], limit: 12 }, publicReadOptions("public_company_demo")), enabled: term.length >= 2 });
  const departments = useQuery({ queryKey: ["geographies", "departments"], queryFn: () => api.geographyList<Page<GeographyUnit>>({ schemes: ["DIVIPOLA"], levels: ["department"], limit: 100 }, publicReadOptions("public_territory_pilot")) });
  const selected = entities.data?.items.find(item => item.entity_id === entityId);
  const clear = () => { controller.current?.abort(); setResult(null); setStage(-1); setError(null); setCancelled(false); };
  const run = async () => {
    if (!selected || running) return;
    const abort = new AbortController(); controller.current = abort;
    setRunning(true); setCancelled(false); setError(null); setResult(null); setStage(0);
    // Abort the actual fetches, including on navigation. No synthetic progress timer.
    const options = { purposeCode: "public_company_demo", signal: AbortSignal.any([abort.signal, AbortSignal.timeout(60_000)]) };
    try {
      const report = await runPublicInvestigation({
        company: (id, signal) => api.entityGet<EntityDetail>(id, { ...options, signal }),
        relationships: (id, cursor, signal) => api.entityRelationships<Page<Relationship>>(id, { direction: "both", limit: 100, ...(cursor ? { cursor } : {}) }, { ...options, signal }),
        territory: (id, signal) => api.geographyProfile<GeographyProfile>(id, {}, { ...options, signal, purposeCode: "public_territory_pilot" }),
      }, selected.entity_id, department, options.signal, setStage);
      setResult(report);
      setStage(4);
    } catch (failure) {
      if (abort.signal.aborted) { setCancelled(true); setStage(-1); } else { setError(failure); }
    } finally { setRunning(false); }
  };
  const clusters = result ? relationshipClusters(result.relationships, result.company.entity_id) : [];
  const years = result ? financialYearRows(result.company.facts) : [];
  const revenueChange = numericChangePercent(years, "operating_revenue");
  const evidence = result ? [...result.company.evidence, ...result.company.identifiers.flatMap(item => item.evidence), ...result.company.facts.flatMap(item => item.evidence), ...result.relationships.flatMap(item => item.evidence), ...(result.territory?.metrics.flatMap(item => item.evidence) ?? [])] : [];
  return <div className="stack">
    <CoverageNotice>Consulta guiada de fuentes conectadas. El expediente es temporal en esta pestaña: expórtalo antes de descartarlo. No hay caso compartido, agente autónomo ni monitoreo en segundo plano.</CoverageNotice>
    <div className="case-workbench">
      <Panel title="Alcance de la investigación" subtitle="Elige explícitamente la organización; no se resuelve identidad por similitud de nombre.">
        <form className="case-search" onSubmit={event => { event.preventDefault(); clear(); setEntityId(""); setTerm(input.trim()); }}>
          <label>Empresa o NIT<input minLength={2} maxLength={160} required value={input} disabled={running} onChange={event => setInput(event.target.value)} placeholder="Ej. DISTRACOM" /></label>
          <button className="button button-secondary" disabled={running || input.trim().length < 2}><Search size={15} />Buscar organización</button>
        </form>
        {entities.isFetching ? <p className="muted" role="status">Buscando organizaciones…</p> : null}
        {entities.isError ? <ErrorState error={entities.error} /> : null}
        {entities.data && !entities.data.items.length ? <p className="muted">Sin coincidencias en el índice conectado; no prueba inexistencia.</p> : null}
        {entities.data?.items.length ? <label className="case-field">Organización a consultar<select value={entityId} disabled={running} onChange={event => { clear(); setEntityId(event.target.value); }}><option value="">Seleccionar identidad</option>{entities.data.items.map(item => <option key={item.entity_id} value={item.entity_id}>{item.preferred_name} · {item.identifiers.map(id => id.value_masked).join(" / ")}</option>)}</select></label> : null}
        <label className="case-field">Contexto territorial (opcional)<select value={department} disabled={running} onChange={event => { clear(); setDepartment(event.target.value); }}><option value="">Sin contexto territorial</option>{departments.data?.items.map(item => <option key={item.geography_id} value={item.geography_id}>{item.name}</option>)}</select></label>
        {departments.isError ? <ErrorState error={departments.error} retry={() => void departments.refetch()} /> : null}
        <p className="case-scope-note">Máximo: un perfil, 500 relaciones y un territorio. El territorio es contexto elegido por ti, no un domicilio empresarial inferido.</p>
        <div className="action-row"><button className="button button-primary" disabled={!selected || running} onClick={() => void run()}><Play size={15} />Consultar evidencia</button>{running ? <button className="button button-secondary" onClick={() => controller.current?.abort()}><X size={15} />Cancelar</button> : null}</div>
        <ol className="case-stages" aria-label="Etapas de consulta">{stages.map((label, index) => <li key={label} data-state={stage > index ? "complete" : running && stage === index ? "active" : "pending"}><span>{stage > index ? "✓" : index + 1}</span>{label}</li>)}</ol>
        <p className="muted" role="status">{running ? `En curso: ${stages[stage]}` : cancelled ? "Consulta cancelada; no se produjo un resultado." : result ? "Consulta terminada; revisión humana pendiente." : "Listo para consultar."}</p>
      </Panel>
      <div className="stack">
        {error ? <ErrorState error={error} retry={() => void run()} /> : null}
        {!result ? <Panel title="Expediente de trabajo" subtitle="Las observaciones aparecerán después de consultar las fuentes."><EmptyState title={running ? "Recuperando evidencia del alcance seleccionado" : "Define el sujeto para empezar"} detail="Se conservarán la procedencia, los límites de la ventana y las familias no consultadas. No se descargan todos los datasets." /></Panel> : <>
          <Panel title={result.company.preferred_name} subtitle={`Consulta pública · ${new Date(result.generated_at).toLocaleString("es-CO")}`} action={<Badge tone="warning">Revisión pendiente</Badge>}>
            <div className="network-summary"><Stat label="Historia financiera" value={`${years.length} años`} /><Stat label="Relaciones" value={formatNumber(result.relationships.length)} note={result.complete ? "Ventana promovida recorrida" : "Límite alcanzado; mínimo observado"} /><Stat label="Contrapartes" value={clusters.length} /></div>
            <div className="case-findings">
              <button onClick={() => inspect({ title: "Evolución de ingresos", evidence: result.company.facts.filter(fact => fact.fact_type === "operating_revenue").flatMap(fact => fact.evidence) })}><strong>{revenueChange === null ? "Cambio de ingresos no calculable" : `${revenueChange.toFixed(1)}% de cambio de ingresos`}</strong><span>Primera vs. última observación financiera · {years[0]?.year ?? "—"}–{years.at(-1)?.year ?? "—"} · inspeccionar hechos</span></button>
              <button onClick={() => inspect({ title: "Relaciones contractuales observadas", evidence: result.relationships.flatMap(item => item.evidence) })}><strong>{clusters[0] ? `${clusters[0].relationshipCount} relaciones con la contraparte más frecuente` : "Sin relaciones observadas"}</strong><span>Frecuencia de registros, no monto contratado ni señal de culpabilidad · inspeccionar recibos</span></button>
            </div>
            {result.territory ? <p className="case-scope-note">Contexto seleccionado: {result.territory.geography.name} · {result.territory.metrics.length} grupos de indicadores disponibles. No se atribuyen a la empresa ni se convierten automáticamente en una oportunidad.</p> : null}
          </Panel>
          <Panel title="Contrapartes prioritarias" subtitle="20 con mayor frecuencia dentro de la ventana; el export incluye las relaciones recuperadas."><div className="table-scroll"><table className="data-table"><thead><tr><th>Contraparte</th><th>Relaciones</th><th>Evidencia</th></tr></thead><tbody>{clusters.slice(0, 20).map(item => <tr key={item.counterpartyId}><td>{item.counterpartyName}</td><td>{item.relationshipCount}</td><td><button className="table-action" onClick={() => inspect({ title: item.counterpartyName, evidence: result.relationships.filter(row => row.source_entity_id === item.counterpartyId || row.target_entity_id === item.counterpartyId).flatMap(row => row.evidence) })}>Inspeccionar</button></td></tr>)}</tbody></table></div></Panel>
          <CoverageNotice>Listas restrictivas, PEP, procesos judiciales y medios adversos no fueron consultados. Este expediente no es un certificado de cumplimiento.</CoverageNotice>
          <div className="action-row"><button className="button button-primary" onClick={() => downloadJson("cpdi-expediente-publico.json", { contract: "cpdi-public-investigation-v1", ...result, evidence: [...new Map(evidence.map(item => [item.evidence_id, item])).values()], conclusion: "review_required", limits: { max_relationships: 500, max_profiles: 1, max_territories: 1 }, unqueried: ["sanctions", "pep", "judicial", "adverse_media"], territory_basis: "user_selected_context_not_identity_join", retention: "browser_memory_only_unless_exported" })}><Download size={16} />Exportar expediente y evidencia</button><button className="button button-secondary" onClick={clear}>Descartar expediente temporal</button></div>
          <EvidenceList evidence={evidence} title="Recibos del expediente" limit={8} />
        </>}
      </div>
    </div>
  </div>;
}
