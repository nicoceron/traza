import { WorkflowWorkspace } from "./WorkflowWorkspace";
import { useQuery } from "@tanstack/react-query";
import { Download } from "lucide-react";
import { useState } from "react";
import { readSurveyBrief, type SurveyBrief } from "../survey-brief";
import { downloadJson } from "../workspace-export";
import { SurveyIndicatorEvidence } from "./SurveyExplorerIndicators";
import { Badge, CoverageNotice, EmptyState, ErrorState, LoadingState, Panel } from "./ui";

const number = (value: number) => new Intl.NumberFormat("es-CO", { maximumFractionDigits: 2 }).format(value);

export function SurveyBriefContent({ brief }: { brief: SurveyBrief }) {
  return <div className="stack">
    <div className="action-row"><Badge tone={brief.status === "published_context" ? "info" : "warning"}>{brief.items.length} estimaciones publicadas · {brief.sections.length} preguntas</Badge><button className="button button-secondary" onClick={() => downloadJson(`cpdi-digital-context-${brief.result_hash.slice(0, 12)}.json`, brief)}><Download size={16} aria-hidden="true" /> Exportar informe con fuentes</button></div>
    <p>{brief.question}</p>
    {brief.truncated ? <p role="status">Vista acotada: se muestran {brief.items.length} de {brief.total} celdas disponibles. La exportación incluye esta misma vista, no las filas omitidas.</p> : null}
    <CoverageNotice>Este informe reúne contexto de dos encuestas, no une hogares con personas. ECV describe hogares en 2025; ENTIC describe actividades de quienes ya usaron IA en 2024. No estima clientes potenciales, crecimiento ni disposición a pagar. Los filtros territoriales de arriba no alteran estos dominios publicados.</CoverageNotice>
    {brief.sections.map(part => {
      const rows = brief.items.filter(row => part.indicator_ids.includes(row.indicator_id));
      return <section key={part.section_id} aria-label={part.question}>
        <h3>{part.question}</h3><p>{part.family} · {part.period} · universo: {part.population}</p>
        {part.missing_indicator_ids.length ? <p role="status">Cobertura parcial: {part.available_count} de {part.expected_count} celdas disponibles. Las celdas ausentes no equivalen a cero.</p> : null}
        {!rows.length && part.available_count > 0 ? <p>Esta sección tiene {part.available_count} celdas verificadas, fuera del límite de esta vista.</p> : null}
        {rows.length ? <div className="table-scroll"><table className="data-table"><caption>Porcentaje publicado; dominios separados, sin sumar categorías ni inferir diferencias significativas.</caption><thead><tr><th>Indicador / actividad</th><th>Dominio publicado</th><th>Estimación</th><th>Fuente y método</th></tr></thead><tbody>{rows.map(row => <tr key={row.indicator_id}><td>{row.label}</td><td>{row.geography.label}</td><td><strong>{number(row.value)} %</strong></td><td><SurveyIndicatorEvidence row={row} /></td></tr>)}</tbody></table></div> : part.available_count === 0 ? <EmptyState title="Sin celdas verificadas para esta pregunta" detail="No se sustituyeron las cifras." /> : null}
      </section>;
    })}
    {!brief.items.length ? <EmptyState title="Este informe no tiene estimaciones disponibles" detail="La ausencia de celdas no demuestra ausencia de información en DANE." /> : null}
    <section><h3>Qué hace falta para tomar una decisión comercial</h3><ul><li>Demanda del producto concreto, precio y competencia: estas encuestas no los establecen.</li><li>Una estimación territorial compatible: no convertir un total nacional en un dato municipal.</li><li>Periodos y denominadores comparables antes de calcular una tendencia o cruzar fuentes.</li></ul></section>
    <details><summary>Límites y revisión del informe</summary><ul>{brief.limitations.map(text => <li key={text}>{text}</li>)}</ul><h4>Preguntas que el informe no resuelve</h4><ul>{brief.unanswered_questions.map(text => <li key={text}>{text}</li>)}</ul><p>Revisión del resultado: <code>{brief.result_hash}</code></p><p>Registro: <code>{brief.registry_revision}</code></p><p>La exportación es un archivo local; no crea un caso privado ni un informe guardado en el servidor.</p></details>
  </div>;
}

export function SurveyMarketBrief() {
  const [open, setOpen] = useState(false);
  const result = useQuery({
    queryKey: ["survey-market-brief", "digital-access-ai-use/1"],
    queryFn: ({ signal }) => readSurveyBrief(AbortSignal.any([signal, AbortSignal.timeout(30_000)])),
    enabled: open, retry: false, refetchOnWindowFocus: false, staleTime: 60_000,
  });
  return <Panel title="Informe de mercado · acceso digital y uso de IA" subtitle="Dos preguntas de negocio con estimaciones oficiales reutilizadas, universos separados y evidencia por celda." action={<button type="button" className="button button-primary" aria-expanded={open} onClick={() => setOpen(!open)}>{open ? "Cerrar informe digital" : "Abrir informe digital"}</button>}>
    {!open ? <p>Consulta acceso a internet de los hogares y actividades entre usuarios de IA. Incluye diferencias de universo, alcance territorial y un informe descargable con las fuentes oficiales.</p> : null}
    {result.isFetching ? <LoadingState label="Preparando informe desde anexos verificados…" /> : null}
    {open && result.isError ? <ErrorState error={new Error("No fue posible validar el informe. No se sustituyeron sus estimaciones.")} retry={() => void result.refetch()} /> : null}
    {open && result.data && !result.isFetching && !result.isError ? <><SurveyBriefContent brief={result.data} /><details className="panel"><summary>Guardar alcance, análisis e informe privado</summary><WorkflowWorkspace draft={{ kind: "market", title: "Contexto digital e IA", marketQuery: "", marketFamily: "" }} /></details></> : null}
  </Panel>;
}
