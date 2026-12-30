import { useEffect, useRef, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Download, Play, X } from "lucide-react";
import { currentDecisionYear, decisionRead, type DecisionCatalog } from "../decision-read";
import { missionTemplates, planDecisionMission, runDecisionMission, type DecisionBrief, type MissionProgress, type MissionRequest } from "../decision-mission";
import { downloadJson } from "../workspace-export";
import { formatNumber } from "../ui-model";
import { DecisionTerritoryComparison } from "./DecisionTerritoryComparison";
import { Badge, CoverageNotice, EmptyState, ErrorState, Panel } from "./ui";

const statusLabels = { ready_for_review: "Lecturas completas · revisar", partial: "Resultado parcial", unavailable: "Sin resultado disponible", cancelled: "Ejecución cancelada" };
const cacheLabels = { fetched: "Fuente consultada", reused: "Evidencia reutilizada", stale: "Copia anterior" };
const contextLabels = { aligned_context: "Periodos compatibles", partial_context: "Contexto parcial", no_matching_periods: "Sin periodos compatibles", unavailable: "No disponible" };
const metricLabels: Record<string, string> = { "profile-dane-department-gdp-v2": "PIB departamental", "profile-dane-department-population-v2": "Población proyectada", "profile-dane-department-poverty-v1": "Pobreza monetaria" };

export function DecisionMissionWorkbench() {
  const catalog = useQuery({ queryKey: ["decision-recipes"], queryFn: ({ signal }) => decisionRead<DecisionCatalog>("/v1/decisions", {}, signal), retry: false });
  const [request, setRequest] = useState<MissionRequest>({ template_id: "public-purchasing", primary: "05", secondary: "08", year: 2024 });
  const [brief, setBrief] = useState<DecisionBrief | null>(null);
  const [progress, setProgress] = useState<MissionProgress | null>(null);
  const [running, setRunning] = useState(false);
  const [error, setError] = useState("");
  const controller = useRef<AbortController | null>(null);
  const mounted = useRef(true);
  useEffect(() => { mounted.current = true; return () => { mounted.current = false; controller.current?.abort(); }; }, []);
  let plan: ReturnType<typeof planDecisionMission> | undefined;
  try { if (catalog.data) plan = planDecisionMission(request, catalog.data); } catch { /* Unsupported scope stays non-executable. */ }
  const template = missionTemplates.find(item => item.id === request.template_id)!;
  const change = (patch: Partial<MissionRequest>) => { setRequest(current => ({ ...current, ...patch })); setBrief(null); setProgress(null); setError(""); };
  const name = (code: string) => catalog.data?.departments.find(item => item.code === code)?.name ?? code;
  const title = (id: string) => catalog.data?.recipes.find(item => item.recipe_id === id)?.title ?? id;
  const run = async () => {
    if (!plan || running) return;
    const abort = new AbortController(); controller.current = abort;
    setRunning(true); setBrief(null); setError("");
    try {
      const signal = AbortSignal.any([abort.signal, AbortSignal.timeout(plan.reads.length * 55_000)]);
      const result = await runDecisionMission(request, catalog.data, signal, value => { if (mounted.current) setProgress(value); });
      if (mounted.current) setBrief(result);
    } catch { if (mounted.current) setError("No se pudo preparar el alcance revisado (MISSION_PLAN_INVALID). No se ejecutó una consulta libre."); }
    finally { if (mounted.current) setRunning(false); }
  };
  return <div className="stack">
    <Panel title="De una decisión a un informe" subtitle="Elige una pregunta soportada. La aplicación consulta, compara y reúne la evidencia; el catálogo no es el resultado.">
      {catalog.isError ? <ErrorState error={catalog.error} retry={() => void catalog.refetch()} /> : null}
      <form className="decision-controls" onSubmit={event => { event.preventDefault(); void run(); }}>
        <label>Qué necesitas evaluar<select aria-label="Qué necesitas evaluar" value={request.template_id} disabled={running} onChange={event => change({ template_id: event.target.value as MissionRequest["template_id"] })}>{missionTemplates.map(item => <option key={item.id} value={item.id}>{item.title}</option>)}</select></label>
        <label>Departamento principal<select aria-label="Departamento principal" value={request.primary} disabled={running} onChange={event => change({ primary: event.target.value, ...(event.target.value === request.secondary ? { secondary: null } : {}) })}>{catalog.data?.departments.map(item => <option key={item.code} value={item.code}>{item.name}</option>)}</select></label>
        <label>Comparador opcional<select aria-label="Comparador opcional" value={request.secondary ?? ""} disabled={running} onChange={event => change({ secondary: event.target.value || null })}><option value="">Sin comparador</option>{catalog.data?.departments.filter(item => item.code !== request.primary).map(item => <option key={item.code} value={item.code}>{item.name}</option>)}</select></label>
        <label>Año de referencia<select aria-label="Año de referencia" value={request.year} disabled={running} onChange={event => change({ year: Number(event.target.value) })}>{Array.from({ length: currentDecisionYear() - 2021 }, (_, index) => 2022 + index).map(year => <option key={year}>{year}</option>)}</select></label>
        <button className="button button-primary" disabled={running || !plan}><Play size={16} />{running ? "Preparando informe…" : "Consultar y preparar informe"}</button>
        {running ? <button type="button" className="button button-secondary" onClick={() => controller.current?.abort()}><X size={16} />Cancelar siguientes lecturas</button> : null}
      </form>
      <h3>{template.question}</h3>
      <p>Alcance: {plan?.reads.length ?? 0} lecturas secuenciales, {request.year - 1}–{request.year}, máximo dos departamentos. Se reutiliza la evidencia disponible. No hay ejecución automática al elegir filtros.</p>
      <details><summary>Qué no puede responder este informe</summary><ul>{template.unanswered.map(item => <li key={item}>{item}</li>)}</ul><p>No se infieren productos, industrias, identidades ni filtros a partir de texto libre.</p></details>
      {catalog.data && !plan ? <p role="alert">El alcance no está publicado por este servidor. No se sustituyó por otra fuente o periodo.</p> : null}
      {error ? <p role="alert">{error}</p> : null}
      {progress ? <p role="status" aria-live="polite">{progress.completed}/{progress.total} lecturas finalizadas{progress.active ? ` · ${title(progress.active.recipe_id)} · ${name(progress.active.department)}` : ""}. {running ? "Ejecución en curso." : "No hay trabajo de este informe en segundo plano en el navegador."}</p> : null}
    </Panel>
    {!brief ? <EmptyState title={running ? "Consultando el alcance seleccionado" : "Un informe, no una lista de fuentes"} detail="Recibirás observaciones, comparaciones, cobertura, errores y recibos en un solo resultado exportable. Las decisiones no soportadas permanecerán sin respuesta." /> : <>
      <Panel title={brief.plan.template.title} subtitle={`${brief.plan.request.year - 1}–${brief.plan.request.year} · ${new Date(brief.generated_at).toLocaleString("es-CO")}`} action={<Badge tone={brief.status === "ready_for_review" ? "info" : "warning"}>{statusLabels[brief.status]}</Badge>}>
        <CoverageNotice>Informe descriptivo pendiente de revisión. No es una recomendación de inversión ni un certificado de cumplimiento. «Parcial» también puede indicar valores retenidos por calidad, copia anterior o contexto incompleto.</CoverageNotice>
        <div className="action-row"><button className="button button-primary" onClick={() => downloadJson(`cpdi-${brief.plan.request.template_id}-${brief.plan.request.year}.json`, brief)}><Download size={16} />Exportar informe y evidencia</button><button className="button button-secondary" onClick={() => { setBrief(null); setProgress(null); }}>Descartar informe temporal</button></div>
        <p>El informe vive en esta pestaña hasta exportarlo. Descartarlo no elimina la evidencia retenida por el servidor. Cancelar detiene las siguientes lecturas; una carga compartida iniciada puede terminar y limpiar su espacio en hasta 45 segundos.</p>
        <div className="table-scroll"><table className="decision-table"><thead><tr><th>Lectura</th><th>Territorio</th><th>Estado / error</th><th>Reutilización</th><th>Contexto</th></tr></thead><tbody>{brief.outcomes.map(item => <tr key={`${item.recipe_id}-${item.department}`}><td>{title(item.recipe_id)}</td><td>{name(item.department)}</td><td>{item.status === "succeeded" ? "Recibida y validada" : item.status === "not_attempted" ? "No ejecutada" : "Falló"}{item.safe_code ? ` · ${item.safe_code}` : ""}</td><td>{item.result ? cacheLabels[item.result.cache_status] : "—"}</td><td>{item.result?.territory_context ? contextLabels[item.result.territory_context.status] : "No disponible"}</td></tr>)}</tbody></table></div>
      </Panel>
      <Panel title="Observaciones para orientar la revisión" subtitle="Cinco grupos de mayor volumen por lectura en el año elegido. No se suman como mercado total; los cambios requieren la misma clave y un año anterior comparable.">
        <div className="table-scroll"><table className="decision-table"><thead><tr><th>Territorio · grupo</th><th>Valor observado</th><th>Unidad</th><th>Anterior</th><th>Cambio %</th><th>Evidencia</th></tr></thead><tbody>{brief.observations.map((item, index) => <tr key={`${item.run_id}-${index}`}><td>{name(item.department)} · {item.group}</td><td>{formatNumber(item.value)}</td><td>{item.unit}</td><td>{item.prior_value === null ? "No comparable" : formatNumber(item.prior_value)}</td><td>{item.change_percent === null ? "No calculable" : formatNumber(item.change_percent)}</td><td><a href={`#mission-evidence-${item.run_id}`}>Ver recibos {item.period}</a></td></tr>)}</tbody></table></div>
        {!brief.observations.length ? <p>No hubo observaciones disponibles para este alcance. No equivale a actividad cero.</p> : null}
      </Panel>
      {brief.comparisons.map(comparison => {
        const first = brief.outcomes.find(item => item.recipe_id === comparison.recipe_id && item.department === brief.plan.request.primary)?.result;
        const second = brief.outcomes.find(item => item.recipe_id === comparison.recipe_id && item.department === brief.plan.request.secondary)?.result;
        return first && second ? <DecisionTerritoryComparison key={comparison.recipe_id} first={first} second={second} period={comparison.period} /> : null;
      })}
      <Panel title="Evidencia, contexto y límites" subtitle="Se conservan todos los resultados recibidos, sus hashes y las partes no resueltas.">
        {brief.outcomes.flatMap(item => item.result ? [item.result] : []).map(result => <details id={`mission-evidence-${result.run_id}`} key={result.run_id}><summary>{result.recipe.title} · {result.department.name} · recibos y contexto</summary>
          {result.evidence.map(receipt => <p key={receipt.year}><a href={receipt.source_url} target="_blank" rel="noreferrer">Fuente oficial · {receipt.year}</a> · {receipt.retrieved_at}<br /><code>{receipt.body_sha256}</code></p>)}
          <p>Periodos sin grupos: {result.empty_periods.join(", ") || "ninguno"}. {result.scratch_removed ? "Limpieza temporal confirmada por la lectura." : "Limpieza no confirmada."}</p>
          {result.territory_context?.metrics?.map(metric => <details key={metric.metric_version_id}><summary>{metricLabels[metric.metric_version_id] ?? metric.metric_version_id}</summary><pre>{JSON.stringify(metric.rows, null, 2)}</pre><p>Hashes del resultado, serie fuente y revisiones incluidos en la exportación.</p></details>)}
          <p>Periodos de contexto faltantes: {Object.entries(result.territory_context?.missing_periods ?? {}).filter(([, years]) => years.length).map(([metric, years]) => `${metric}: ${years.join(", ")}`).join("; ") || (result.territory_context?.status === "aligned_context" ? "ninguno" : "contexto no disponible")}.</p>
          <ul>{result.recipe.limitations.map(item => <li key={item}>{item}</li>)}{[...new Set(result.rows.flatMap(row => row.warnings))].map(item => <li key={item}>{item}</li>)}</ul>
        </details>)}
        <h3>Preguntas todavía sin respuesta</h3><ul>{brief.unanswered_questions.map(item => <li key={item}>{item}</li>)}</ul>
        <details><summary>Reglas de interpretación y retención</summary><ul>{brief.limitations.map(item => <li key={item}>{item}</li>)}</ul></details>
      </Panel>
    </>}
  </div>;
}
