import { useEffect, useRef, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Link } from "@tanstack/react-router";
import { Download, Play, X } from "lucide-react";
import { decisionRead, decisionRows, readTerritoryPair, type DecisionCatalog, type DecisionResult } from "../decision-read";
import { DepartmentBriefPanel } from "./DepartmentBriefPanel";
import { DecisionTerritoryComparison } from "./DecisionTerritoryComparison";
import { downloadJson } from "../workspace-export";
import { formatNumber } from "../ui-model";
import { Badge, CoverageNotice, Panel } from "./ui";
import { EChart } from "./EChart";

export function DecisionWorkbench() {
  const catalog = useQuery({ queryKey: ["decision-recipes"], queryFn: ({ signal }) => decisionRead<DecisionCatalog>("/v1/decisions", {}, signal), retry: false });
  const [recipe, setRecipe] = useState("crop-supply"), [department, setDepartment] = useState("05"), [year, setYear] = useState(2024);
  const [result, setResult] = useState<DecisionResult | null>(null), [error, setError] = useState("");
  const [comparisonDepartment, setComparisonDepartment] = useState("");
  const [comparisonResult, setComparisonResult] = useState<DecisionResult | null>(null);
  const [comparisonError, setComparisonError] = useState<string | null>(null);
  const [running, setRunning] = useState(false), [term, setTerm] = useState(""), [page, setPage] = useState(0), [period, setPeriod] = useState(2024);
  const controller = useRef<AbortController | null>(null);
  useEffect(() => () => controller.current?.abort(), []);
  const run = async () => {
    const abort = new AbortController(); controller.current = abort;
    setRunning(true); setError(""); setResult(null); setComparisonResult(null); setComparisonError(null); setTerm(""); setPage(0);
    try {
      const signal = AbortSignal.any([abort.signal, AbortSignal.timeout(comparisonDepartment ? 110_000 : 55_000)]);
      const pair = comparisonDepartment
        ? await readTerritoryPair(recipe, department, comparisonDepartment, year, signal)
        : { primary: await decisionRead<DecisionResult>(`/v1/decisions/${recipe}`, { department, year: String(year) }, signal), comparison: null, comparisonError: null };
      if (!abort.signal.aborted) { setResult(pair.primary); setComparisonResult(pair.comparison); setComparisonError(pair.comparisonError); setPeriod(pair.primary.year); }
    } catch (failure) { if (!abort.signal.aborted) setError(String(failure)); }
    finally { if (!abort.signal.aborted) setRunning(false); }
  };
  const selected = catalog.data?.recipes.find(item => item.recipe_id === recipe);
  const rows = result ? decisionRows(result, period, term) : [];
  const fields = result ? [...result.recipe.dimensions, ...result.recipe.numbers, ...(result.recipe.recipe_id === "crop-supply" ? ["yield_t_ha"] : [])] : [];
  const cell = (value: unknown) => value === null || value === undefined ? "Sin dato" : typeof value === "number" ? formatNumber(value) : String(value);
  const chartMetric = result?.recipe.recipe_id === "crop-supply" ? "production_tonnes" : result?.recipe.recipe_id === "tourism-register" ? "registrations" : "contracts";
  const ranked = rows.filter(row => typeof row[chartMetric] === "number").sort((a, b) => Number(b[chartMetric]) - Number(a[chartMetric])).slice(0, 10).reverse();
  return <div className="stack">
    <CoverageNotice>Consulta cifras reales en la fuente, conserva evidencia y reutiliza resultados. No descarga tablas completas ni convierte coincidencias de nombres en relaciones.</CoverageNotice>
    {catalog.isError ? <p role="alert">{String(catalog.error)}</p> : null}
    <Panel title="Analizar datos bajo demanda" subtitle="Dos periodos, un departamento y una receta con columnas y límites explícitos.">
      <form className="decision-controls" onSubmit={event => { event.preventDefault(); void run(); }}>
        <label>Análisis<select value={recipe} disabled={running} onChange={e => { setRecipe(e.target.value); setResult(null); }}>{catalog.data?.recipes.map(r => <option key={r.recipe_id} value={r.recipe_id}>{r.title}</option>)}</select></label>
        <label>Departamento<select value={department} disabled={running} onChange={e => { setDepartment(e.target.value); if (e.target.value === comparisonDepartment) setComparisonDepartment(""); setResult(null); }}>{catalog.data?.departments.map(d => <option key={d.code} value={d.code}>{d.name}</option>)}</select></label>
        <label>Comparar con<select value={comparisonDepartment} disabled={running} onChange={e => { setComparisonDepartment(e.target.value); setResult(null); }}><option value="">Sin comparación</option>{catalog.data?.departments.filter(d => d.code !== department).map(d => <option key={d.code} value={d.code}>{d.name}</option>)}</select></label>
        <label>Año<select value={year} disabled={running} onChange={e => { setYear(Number(e.target.value)); setResult(null); }}>{(selected?.years ?? [2024]).map(y => <option key={y}>{y}</option>)}</select></label>
        <button className="button button-primary" disabled={running || !catalog.data || comparisonDepartment === department}><Play size={16} />{running ? "Consultando y validando…" : "Ejecutar análisis"}</button>
        {running ? <button type="button" className="button button-secondary" onClick={() => { controller.current?.abort(); setRunning(false); setError("Lectura cancelada. Una carga compartida ya iniciada puede terminar y limpiarse en el servidor dentro de 45 s."); }}><X size={16} />Cancelar lectura</button> : null}
      </form>
      {selected ? <ul className="decision-limits">{selected.limitations.map(l => <li key={l}>{l}</li>)}</ul> : null}
      {error ? <p role="alert">{error}</p> : null}
      {comparisonError ? <p role="alert">El primer territorio está disponible, pero la comparación quedó incompleta: {comparisonError}. No se reemplazó el segundo territorio por ceros.</p> : null}
    </Panel>
    {result ? <>
      <Panel title={`${result.recipe.title} · ${result.department.name}`} subtitle={`Periodos ${result.year - 1} y ${result.year} · ${result.rows.length} grupos observados; no son filas individuales.`} action={<Badge tone={result.cache_status === "stale" ? "warning" : "success"}>{({ fetched: "Fuente consultada", reused: "Resultado reutilizado", stale: "Copia anterior: fuente falló" })[result.cache_status]}</Badge>}>
        <div className="decision-controls"><label>Periodo<select value={period} onChange={e => { setPeriod(Number(e.target.value)); setPage(0); }}><option>{result.year}</option><option>{result.year - 1}</option></select></label><label>Filtrar grupos<input value={term} onChange={e => { setTerm(e.target.value); setPage(0); }} placeholder="Cultivo, categoría o estado" /></label><button className="button button-secondary" onClick={() => downloadJson(`${result.run_id}.json`, result)}><Download size={16} />Exportar cifras y recibos</button><button className="button button-secondary" onClick={() => { setResult(null); setComparisonResult(null); setComparisonError(null); }}>Descartar vista temporal</button></div>
        {result.empty_periods.length ? <p>Sin grupos en: {result.empty_periods.join(", ")}. No equivale a actividad cero.</p> : null}
        {ranked.length ? <EChart label={`Diez grupos observados · ${result.recipe.units[chartMetric]}`} option={{ tooltip: { trigger: "axis", renderMode: "richText" }, grid: { left: 200, right: 30, bottom: 35, top: 20 }, xAxis: { type: "value", name: result.recipe.units[chartMetric] ?? "Valor" }, yAxis: { type: "category", data: ranked.map(row => result.recipe.dimensions.filter(d => d !== "crop_code").map(d => cell(row[d])).join(" · ")), axisLabel: { width: 180, overflow: "truncate" } }, series: [{ type: "bar", data: ranked.map(row => Number(row[chartMetric])), itemStyle: { borderRadius: [0, 3, 3, 0] } }] }} /> : null}
        <div className="table-scroll"><table className="decision-table"><thead><tr>{fields.map(f => <th key={f}>{result.recipe.units[f] ?? ({ crop: "Cultivo", crop_code: "Código EVA", physical_state: "Estado físico", cycle: "Ciclo", category: "Categoría fuente", registration_status: "Estado RNT", procurement_method: "Modalidad de compra", buyer_sector: "Sector del comprador" } as Record<string, string>)[f] ?? f}</th>)}</tr></thead><tbody>{rows.slice(page * 25, (page + 1) * 25).map((row, index) => <tr key={index}>{fields.map(field => <td key={field}>{cell(row[field])}</td>)}</tr>)}</tbody></table></div>
        <div className="decision-controls"><button className="button button-secondary" disabled={!page} onClick={() => setPage(page - 1)}>Anterior</button><span>{rows.length} grupos · página {page + 1} de {Math.max(1, Math.ceil(rows.length / 25))}</span><button className="button button-secondary" disabled={(page + 1) * 25 >= rows.length} onClick={() => setPage(page + 1)}>Siguiente</button></div>
        {result.rows.some(row => row.warnings.length) ? <details><summary>Advertencias de calidad: algunos valores se muestran como «Sin dato»</summary><ul>{[...new Set(result.rows.flatMap(row => row.warnings))].map(warning => <li key={warning}>{warning}</li>)}</ul><p>Las causas pueden ser identificadores duplicados/ausentes o sumas incompletas; no se fabricaron valores.</p></details> : null}
      </Panel>
      {comparisonResult ? <DecisionTerritoryComparison first={result} second={comparisonResult} period={period} /> : null}
      {result.comparisons.length ? <Panel title="Cambios comparables" subtitle="Misma clave, estado, unidad y periodos contiguos. No infiere causalidad ni demanda."><div className="table-scroll"><table className="decision-table"><thead><tr><th>Grupo</th><th>Anterior</th><th>Actual</th><th>Cambio %</th></tr></thead><tbody>{result.comparisons.filter(row => row.change_percent !== null).sort((a, b) => Math.abs(Number(b.change_percent)) - Math.abs(Number(a.change_percent))).slice(0, 10).map((r, i) => <tr key={i}><td>{result.recipe.dimensions.map(d => cell(r[d])).join(" · ")}</td><td>{cell(r.previous)}</td><td>{cell(r.current)}</td><td>{cell(r.change_percent)}</td></tr>)}</tbody></table></div><small>Diez mayores variaciones porcentuales; bases pequeñas pueden exagerar el cambio. Comparaciones completas en la exportación.</small></Panel> : null}
      <Panel title="Contexto DANE conectado" subtitle="Cruce por código DIVIPOLA y años exactos. No se sustituye información departamental por una tasa nacional.">
        {["aligned_context", "partial_context"].includes(result.territory_context?.status ?? "") ? result.territory_context?.metrics?.map(metric => <details key={metric.metric_version_id}><summary>{({ "profile-dane-department-gdp-v2": "PIB departamental", "profile-dane-department-population-v2": "Población proyectada", "profile-dane-department-poverty-v1": "Pobreza departamental" } as Record<string, string>)[metric.metric_version_id]}</summary><div className="table-scroll"><table className="decision-table"><thead><tr>{Object.keys(metric.rows[0] ?? {}).map(k => <th key={k}>{k.replaceAll("_", " ")}</th>)}</tr></thead><tbody>{metric.rows.map((r, i) => <tr key={i}>{Object.keys(metric.rows[0] ?? {}).map(k => <td key={k}>{cell(r[k])}</td>)}</tr>)}</tbody></table></div><p>Revisiones y recibos DANE incluidos en la exportación.</p></details>) : <p>Contexto no disponible o sin periodos compatibles; no se rellenó con ceros.</p>}
        {result.territory_context?.status === "partial_context" ? <p>Contexto parcial: {Object.entries(result.territory_context.missing_periods ?? {}).filter(([, years]) => years.length).map(([metric, years]) => `${metric}: faltan ${years.join(", ")}`).join("; ")}.</p> : null}
        <Link className="button button-secondary" to="/markets" search={{ department: `geo-divipola-${result.department.code}`, municipality: undefined }}>Explorar {result.department.name}</Link><p>No se mezclan cohortes RNT, PIB nominal y producción física en un puntaje inventado.</p></Panel>
      <Panel title="Evidencia y limpieza" subtitle={result.scratch_removed ? "Archivos temporales eliminados. Evidencia y resultado retenidos para reutilización." : "Limpieza no confirmada."}>{result.evidence.map(e => <details key={e.year}><summary>{e.year} · {e.retrieved_at} · {formatNumber(e.size_bytes)} bytes</summary><a href={e.source_url} target="_blank" rel="noreferrer">Abrir fuente oficial</a><p className="mono">SHA-256 {e.body_sha256}</p><pre>{JSON.stringify(e.query, null, 2)}</pre></details>)}</Panel>
    </> : null}
    {!comparisonResult ? <DepartmentBriefPanel results={result ? [result] : []} period={period} groupFilter={term} /> : null}
  </div>;
}
