import { useMemo, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import type { EChartsOption } from "echarts";
import { Download } from "lucide-react";
import { api, publicReadOptions } from "../api";
import type { GeographyProfile, GeographyUnit } from "../models";
import { compareTerritories, comparisonMetrics } from "../territory-comparison";
import { formatNumber } from "../ui-model";
import { EChart } from "./EChart";
import { CoverageNotice, ErrorState, EvidenceList, LoadingState, Panel, Stat } from "./ui";
import { downloadJson } from "../workspace-export";

export function TerritoryComparison({ profile, departments }: { profile: GeographyProfile; departments: GeographyUnit[] }) {
  const [other, setOther] = useState("");
  const [metricId, setMetricId] = useState<string>(comparisonMetrics[0].id);
  const [period, setPeriod] = useState("");
  const counterpart = departments.find(item => item.geography_id === other);
  const query = useQuery({ queryKey: ["geography-profile", counterpart?.geography_id], queryFn: () => api.geographyProfile<GeographyProfile>(counterpart!.geography_id, {}, publicReadOptions("public_territory_pilot")), enabled: Boolean(counterpart) });
  const spec = comparisonMetrics.find(item => item.id === metricId) ?? comparisonMetrics[0];
  const comparison = useMemo(() => !query.isError && !query.isFetching && query.data ? compareTerritories(profile, query.data, spec) : null, [profile, query.data, query.isError, query.isFetching, spec]);
  const current = comparison?.rows.find(item => item.period === period) ?? comparison?.rows.at(-1);
  const option = useMemo<EChartsOption>(() => ({
    tooltip: { trigger: "axis" }, legend: { top: 0 }, grid: { left: 20, right: 25, top: 45, bottom: 30, containLabel: true },
    xAxis: { type: "category", data: comparison?.rows.map(row => row.period) ?? [] },
    yAxis: { type: "value", axisLabel: { formatter: value => new Intl.NumberFormat("es-CO", { notation: "compact" }).format(value) } },
    series: [{ name: profile.geography.name, type: "line", data: comparison?.rows.map(row => row.left) ?? [], smooth: false }, { name: counterpart?.name ?? "Contraparte", type: "line", data: comparison?.rows.map(row => row.right) ?? [], smooth: false }],
  }), [comparison, profile.geography.name, counterpart?.name]);
  return <Panel title="Comparar departamentos" subtitle="Mismo indicador, periodo, unidad y nivel geográfico. Solo se carga el segundo perfil que selecciones.">
    <div className="comparison-toolbar">
      <label>Comparar {profile.geography.name} con<select value={other} onChange={event => { setOther(event.target.value); setPeriod(""); }}><option value="">Elegir departamento</option>{departments.filter(item => item.geography_id !== profile.geography.geography_id).map(item => <option key={item.geography_id} value={item.geography_id}>{item.name}</option>)}</select></label>
      <label>Indicador comparable<select value={metricId} onChange={event => { setMetricId(event.target.value); setPeriod(""); }}>{comparisonMetrics.map(item => <option key={item.id} value={item.id}>{item.label}</option>)}</select></label>
      {comparison?.rows.length ? <label>Periodo común<select value={current?.period ?? ""} onChange={event => setPeriod(event.target.value)}>{comparison.rows.map(item => <option key={item.period}>{item.period}</option>)}</select></label> : null}
    </div>
    {!counterpart ? <p className="muted">Selecciona el departamento de referencia para iniciar la comparación.</p> : null}
    {counterpart && query.isLoading ? <LoadingState label="Consultando el segundo perfil…" /> : null}
    {query.isError ? <ErrorState error={query.error} retry={() => void query.refetch()} /> : null}
    {comparison?.reason ? <CoverageNotice>{comparison.reason}</CoverageNotice> : null}
    {comparison && current ? <div className="stack">
      <div className="network-summary"><Stat label={profile.geography.name} value={formatNumber(current.left)} note={`${current.period} · ${spec.unit}`} /><Stat label={counterpart?.name ?? "Referencia"} value={formatNumber(current.right)} note={`${current.period} · ${spec.unit}`} /><Stat label="Diferencia A − B" value={formatNumber(current.difference)} note={spec.differenceUnit} /></div>
      <EChart option={option} label={`${spec.label}: ${profile.geography.name} y ${counterpart?.name}; ${spec.unit}`} />
      <details><summary>Ver {comparison.rows.length} periodos comparables</summary><div className="table-scroll"><table className="data-table"><thead><tr><th>Periodo</th><th>{profile.geography.name}</th><th>{counterpart?.name}</th><th>Diferencia A − B</th></tr></thead><tbody>{comparison.rows.map(row => <tr key={row.period}><td>{row.period}</td><td>{formatNumber(row.left)}</td><td>{formatNumber(row.right)}</td><td>{formatNumber(row.difference)}</td></tr>)}</tbody></table></div></details>
      <CoverageNotice>Comparación descriptiva, no recomendación de inversión. Los periodos sin datos comparables se excluyen; la serie no se interpola. La diferencia se calcula antes de redondear los valores mostrados. {spec.id === "business" ? "CENU usa el periodo del producto fuente; no se infiere una fecha del registro." : ""} La exportación es un archivo local, no un caso guardado; para conservar filas exactas usa «Conservar perfil económico DANE en un caso».</CoverageNotice>
      <button className="button button-secondary button-fit" onClick={() => downloadJson("cpdi-comparacion-territorial.json", { contract: "cpdi-territory-comparison-v1", generated_at: new Date().toISOString(), left: profile.geography, right: query.data?.geography, selected_period: current.period, ...comparison, conclusion: "descriptive_review_required" })}><Download size={15} />Exportar comparación y evidencia</button>
      <EvidenceList evidence={comparison.evidence} title="Procedencia de la comparación" limit={6} />
    </div> : null}
  </Panel>;
}
