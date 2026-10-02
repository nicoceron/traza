import { useState } from "react";
import { Download } from "lucide-react";
import { compareDaneContext, compareTerritories, type DecisionResult } from "../decision-read";
import { downloadJson } from "../workspace-export";
import { formatNumber } from "../ui-model";
import { Badge, CoverageNotice, Panel } from "./ui";
import { DepartmentBriefPanel } from "./DepartmentBriefPanel";
import { EChart } from "./EChart";

export function DecisionTerritoryComparison({ first, second, period }: { first: DecisionResult; second: DecisionResult; period: number }) {
  const [term, setTerm] = useState("");
  let all;
  try { all = compareTerritories(first, second, period); }
  catch { return <CoverageNotice>Los resultados no comparten fuente, receta, unidades o periodo. No se generó una comparación.</CoverageNotice>; }
  const rows = all.filter(row => row.group.toLocaleLowerCase("es-CO").includes(term.toLocaleLowerCase("es-CO"))).slice(0, 25);
  const chart = [...rows].sort((a, b) => Math.max(b.left ?? -1, b.right ?? -1) - Math.max(a.left ?? -1, a.right ?? -1)).slice(0, 8).reverse();
  const context = compareDaneContext(first, second, period);
  const cell = (value: number | null) => value === null ? "Sin dato comparable" : formatNumber(value);
  const stale = first.cache_status === "stale" || second.cache_status === "stale";
  return <Panel title={`${first.department.name} frente a ${second.department.name}`} subtitle={`${period} · Misma receta y unidad. Sin puntaje de inversión ni inferencia causal.`} action={<Badge tone={stale ? "warning" : "info"}>{stale ? "Incluye una copia anterior" : "Dos territorios"}</Badge>}>
    <div className="decision-controls"><label>Filtrar comparación<input value={term} onChange={event => setTerm(event.target.value)} placeholder="Cultivo, modalidad o sector" /></label><button className="button button-secondary" onClick={() => downloadJson(`territories-${first.department.code}-${second.department.code}-${period}.json`, { comparison_version: "territory-comparison/1", period, groups: all, dane_context: context, primary: first, comparison: second, limitations: ["Independent retrieval times, not an atomic source snapshot.", "Missing groups are not zero. No causal or demand score."] })}><Download size={16} />Exportar comparación y evidencia</button></div>
    <p>{all.length} grupos; {all.filter(row => row.status !== "comparable").length} sin par completo o con clave ambigua. Las capturas tienen fechas independientes, no una instantánea atómica.</p>
    {chart.length ? <EChart label={`Comparación territorial en ${(chart[0]?.unit ?? "Unidad fuente")}`} option={{ tooltip: { trigger: "axis", renderMode: "richText" }, legend: { data: [first.department.name, second.department.name] }, grid: { left: 190, right: 30, top: 40, bottom: 35 }, xAxis: { type: "value", name: (chart[0]?.unit ?? "Unidad fuente") }, yAxis: { type: "category", data: chart.map(row => row.group), axisLabel: { width: 170, overflow: "truncate" } }, series: [{ name: first.department.name, type: "bar", data: chart.map(row => row.status === "comparable" ? row.left : null) }, { name: second.department.name, type: "bar", data: chart.map(row => row.status === "comparable" ? row.right : null) }] }} /> : null}
    <div className="table-scroll"><table className="decision-table"><thead><tr><th>Grupo</th><th>{first.department.name}</th><th>{second.department.name}</th><th>Unidad</th><th>Cobertura</th></tr></thead><tbody>{rows.map(row => <tr key={row.group}><td>{row.group}</td><td>{cell(row.left)}</td><td>{cell(row.right)}</td><td>{row.unit}</td><td>{row.status === "comparable" ? "Mismo grupo observado" : "Falta un grupo / clave ambigua"}</td></tr>)}</tbody></table></div>
    <small>Hasta 25 grupos filtrados y ocho en el gráfico; la exportación conserva todos, ambos resultados y sus recibos. No se suman grupos como un total único.</small>
    <h3>Contexto DANE del mismo año</h3>
    <div className="table-scroll"><table className="decision-table"><thead><tr><th>Indicador</th><th>{first.department.name}</th><th>{second.department.name}</th><th>Unidad</th></tr></thead><tbody>{context.map(row => <tr key={row.field}><td>{row.label}</td><td>{cell(row.left)}</td><td>{cell(row.right)}</td><td>{row.unit}</td></tr>)}</tbody></table></div>
    <p>El PIB, la pobreza y la población aportan contexto separado. No convierten producción en demanda, contratos en ventas ni modalidades de compra en irregularidades.</p>
    {[first, second].map(result => <details key={result.department.code}><summary>{result.department.name} · Recibos y cobertura</summary><p>{result.run_id} · {result.cache_status} · capturado {result.created_at}</p><p>Periodos sin datos en la receta: {result.empty_periods.join(", ") || "ninguno"}.</p><p>Periodos DANE faltantes: {Object.entries(result.territory_context?.missing_periods ?? {}).filter(([, years]) => years.length).map(([metric, years]) => `${metric}: ${years.join(", ")}`).join("; ") || (result.territory_context?.status === "aligned_context" ? "ninguno" : "contexto no disponible")}.</p>{result.evidence.map(receipt => <p key={receipt.year}><a href={receipt.source_url} target="_blank" rel="noreferrer">Fuente {receipt.year}</a> · {receipt.retrieved_at}<br /><code>{receipt.body_sha256}</code></p>)}</details>)}
    <DepartmentBriefPanel results={[first, second]} period={period} groupFilter={term} />
  </Panel>;
}
