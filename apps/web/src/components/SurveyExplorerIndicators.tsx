import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { readSurveyIndicators, submitSurveyIndicatorSearch, surveyUnitLabel, type SurveyIndicator } from "../survey";
import { Badge, CoverageNotice, EmptyState, ErrorState, LoadingState, Panel } from "./ui";

const number = (value: number) => new Intl.NumberFormat("es-CO", { maximumFractionDigits: 10 }).format(value);

export function SurveyIndicatorEvidence({ row }: { row: SurveyIndicator }) {
  const interval = row.confidence_interval;
  const cultural = "method" in row;
  const locator = row.source_locator;
  const sheet = "sheet" in locator ? locator.sheet : locator.worksheet;
  const caveats = cultural ? row.caveats : row.limitations;
  return <details>
    <summary>Contexto, incertidumbre y evidencia</summary>
    <p>Universo: {row.population}</p>
    {row.unbound_anda || row.record_type === "official_publication" ? <p>Publicación oficial DANE con identidad propia; sin estudio ANDA verificado para esta edición.</p> : null}
    <p>Dominio publicado: {row.geography.label} · nivel {row.geography.level}. Código: {row.geography.code ?? "No enlazado a un código geográfico"}.</p>
    {cultural ? <p>Alcance geográfico de la estimación: <code>{row.geographic_scope}</code>. Los totales de dominios distintos no son intercambiables.</p> : null}
    <p>Periodo: {row.period}{cultural ? ` · referencia: ${row.reference_period ?? "No declarada en el resultado"}` : ` · edición: ${row.vintage}`}</p>
    {row.cohort ? <p>Grupo fuente: {Object.entries(row.cohort).map(([key, value]) => `${key}: ${value ?? "No declarado"}`).join(" · ")}</p> : null}
    {cultural ? <>
      <p>Denominador: {row.denominator.label} ({row.denominator.kind})</p>
      <p>{row.denominator.published_value == null
        ? "Cantidad del denominador no publicada en esta celda; no se calcula a partir del porcentaje."
        : `Cantidad publicada: ${number(row.denominator.published_value)} ${row.denominator.unit === "thousand_persons" ? "miles de personas" : row.denominator.unit ?? "unidad no declarada"}; celda ${row.denominator.source_cell ?? "no declarada"}.`}</p>
    </> : <p>Denominador/universo: {row.population}. Cantidad del denominador no publicada en esta celda; no se calcula.</p>}
    {cultural ? <p>Valor publicado original: <strong>{String(row.published_value)}</strong>.</p> : null}
    <p>Valor numérico de la proyección: {String(row.value)} · unidad de la proyección: <code>{row.unit}</code>.</p>
    {interval ? <>
      <p>Intervalo recibido: {interval.lower !== null && interval.upper !== null ? `${number(interval.lower)}–${number(interval.upper)} ${surveyUnitLabel(row.unit)}` : "Extremos no recibidos; no se calcularon"}.</p>
      <p>Nivel de confianza: {interval.level === null ? "No verificado; no se supone 95 %" : `${number(interval.level * 100)} %`}{interval.half_width != null ? ` · semiancho publicado: ${number(interval.half_width)} ${surveyUnitLabel(row.unit)}` : ""}.</p>
      {interval.method ? <p>Método del intervalo: {interval.method}</p> : null}
    </> : <p>Intervalo de confianza no disponible. No se calculó ni se imputó.</p>}
    {cultural ? <>
      <p>Coeficiente de variación: {row.coefficient_of_variation_percent === null ? "No publicado en el resultado" : `${number(row.coefficient_of_variation_percent)} %`}.</p>
      {row.transformation ? <p>Transformación declarada: {row.transformation}</p> : null}
    </> : <>
      <p>Margen publicado: {row.uncertainty.margin === null ? "No recibido" : number(row.uncertainty.margin)} · nivel: {row.uncertainty.level === null ? "No verificado" : `${number(row.uncertainty.level * 100)} %`}.</p>
      <p>Coeficiente de variación literal: {row.uncertainty.coefficient_of_variation_as_published ?? "No recibido"}.</p>
      <p>Celdas de incertidumbre: {Object.entries(row.uncertainty.source_cells).map(([key, cell]) => `${key}: ${cell}`).join(" · ") || "No recibidas"}</p>
    </>}
    <ul>{caveats.map((caveat, index) => <li key={index}>{caveat}</li>)}</ul>
    <p><a href={row.source_url} target="_blank" rel="noreferrer">Anexo oficial DANE</a> · hoja {sheet}, celda {locator.cell}</p>
    <p>Celdas de contexto: {("supporting_cells" in locator ? locator.supporting_cells : locator.context_cells).join(", ") || "No recibidas"}</p>
    {"notes" in locator && locator.notes.length ? <p>Celdas de notas: {locator.notes.join(", ")}</p> : null}
    <p>SHA-256 de la fuente: <code>{row.source_sha256}</code></p>
    <p>Indicador: <code>{row.indicator_id}</code></p>
  </details>;
}

export function SurveyIndicatorTable({ rows, selected, onSelect, numbered = false }: {
  rows: SurveyIndicator[];
  numbered?: boolean;
  selected?: ReadonlySet<string>;
  onSelect?: (row: SurveyIndicator, index: number, checked: boolean) => void;
}) {
  return <div className="table-scroll"><table className="data-table">
    <thead><tr>
      {numbered ? <th>Celda</th> : null}
      {onSelect ? <th>Seleccionar celda</th> : null}
      <th>Indicador y universo</th><th>Estimación / unidad</th>
      <th>Periodo</th><th>Dominio publicado</th><th>Evidencia</th>
    </tr></thead>
    <tbody>{rows.map((row, index) => <tr key={row.indicator_id}>
      {numbered ? <td>{index + 1}</td> : null}
      {onSelect ? <td><input type="checkbox" aria-label={`Seleccionar ${row.label}`}
        checked={selected?.has(row.indicator_id) ?? false}
        onChange={event => onSelect(row, index, event.target.checked)} /></td> : null}
      <td><strong>{row.label}</strong><p>{row.population}</p>
        {row.cohort ? <p>{Object.values(row.cohort).filter(value => value != null).join(" · ")}</p> : null}
        {"denominator" in row ? <p>Denominador: {row.denominator.label}</p> : null}
      </td>
      <td>{number(row.value)} {surveyUnitLabel(row.unit)}
        {"transformation" in row && row.transformation ? <p>Publicado: {String(row.published_value)} · transformación documentada en evidencia</p> : null}
      </td>
      <td>{row.period}{"historical" in row && row.historical ? <Badge tone="warning">Histórico</Badge> : null}</td>
      <td>{row.geography.label}<p>{row.geography.level}</p>
        {"geographic_scope" in row ? <p>Alcance: <code>{row.geographic_scope}</code></p> : null}
      </td>
      <td><SurveyIndicatorEvidence row={row} /></td>
    </tr>)}</tbody>
  </table></div>;
}

export function SurveyExplorerIndicators({ studyId }: { studyId: string }) {
  const [draft, setDraft] = useState("");
  const [filters, setFilters] = useState({ query: "", offset: 0 });
  const { query, offset } = filters;
  const setOffset = (next: number) => setFilters(previous => ({ ...previous, offset: next }));
  const result = useQuery({
    queryKey: ["survey-indicators", studyId, query, offset],
    queryFn: ({ signal }) => readSurveyIndicators(studyId, offset, AbortSignal.any([signal, AbortSignal.timeout(30_000)]), query),
    retry: false, refetchOnWindowFocus: false, staleTime: 60_000,
  });
  const data = result.data;
  return <Panel title="Estimaciones oficiales publicadas" subtitle="Valores de anexos verificados; no porcentajes calculados sobre vistas previas de microdatos.">
    <form className="search-form" onSubmit={event => { event.preventDefault(); const next = submitSurveyIndicatorSearch(draft); setFilters(next); if (next.query === query && offset === 0) void result.refetch(); }}>
      <label><span className="sr-only">Buscar estimaciones publicadas en este estudio</span><input aria-label="Buscar estimaciones publicadas en este estudio" value={draft} maxLength={120} onChange={event => setDraft(event.target.value)} placeholder="Actividad, tema o población" /></label>
      <button type="submit" className="button button-primary">Buscar estimaciones</button>
      {query || draft ? <button type="button" className="button button-secondary" onClick={() => { setDraft(""); setFilters(submitSurveyIndicatorSearch("")); }}>Ver todas las estimaciones</button> : null}
    </form>
    <p>Busca en las etiquetas, temas y poblaciones de todas las estimaciones publicadas de este estudio, no solo en la página visible.</p>
    {result.isFetching ? <LoadingState label="Consultando estimaciones publicadas…" /> : null}
    {result.isError ? <ErrorState error={new Error("No fue posible validar las estimaciones de esta edición. No se muestran valores sustitutos.")} retry={() => void result.refetch()} /> : null}
    {data && !result.isFetching && !result.isError ? <>
      {data.status === "no_matching_estimates" ? <EmptyState title="No hay estimaciones que coincidan con esta búsqueda" detail="Cambia los términos o borra el filtro. Este registro tiene otras estimaciones publicadas." /> : data.status === "not_materialized" ? <EmptyState title="Sin estimaciones materializadas para esta edición" detail="Puedes explorar las variables y la metodología. No se han calculado porcentajes ni extrapolado resultados de otra encuesta." /> : <>
        <Badge tone="info">{data.total} estimaciones publicadas{query ? ` coincidentes con «${query}»` : " en el alcance verificado"}</Badge>
        <CoverageNotice>El periodo y el universo de cada fila mandan: una estimación histórica no describe el año actual y una media de participantes no es una media de toda la población.</CoverageNotice>
        <SurveyIndicatorTable rows={data.items} />
        <div className="pagination-controls"><span>{data.items.length ? `${data.offset + 1}–${data.offset + data.items.length}` : "0"} de {data.total}</span><div className="action-row"><button type="button" className="button button-secondary" disabled={!offset} onClick={() => setOffset(Math.max(0, offset - 100))}>Indicadores anteriores</button><button type="button" className="button button-secondary" disabled={offset + data.limit >= data.total} onClick={() => setOffset(offset + 100)}>Más indicadores</button></div></div>
      </>}
      <details><summary>Alcance y revisiones de las estimaciones</summary><ul>{data.limitations.map((item, index) => <li key={index}>{item}</li>)}</ul>{Object.entries(data.source_revisions ?? {}).map(([source, revision]) => <p key={source}>{source}: <code>{revision}</code></p>)}</details>
    </> : null}
  </Panel>;
}
