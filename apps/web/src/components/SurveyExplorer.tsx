import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { readSurveys, surveyRecordLabel, type SurveyStudy } from "../survey";
import { SurveyExplorerDetail } from "./SurveyExplorerDetail";
import { Badge, CoverageNotice, EmptyState, ErrorState, LoadingState, Panel } from "./ui";

export function SurveyExplorer() {
  const [draft, setDraft] = useState("");
  const [filters, setFilters] = useState({ query: "", family: "", offset: 0 });
  const [selected, setSelected] = useState<SurveyStudy | null>(null);
  const result = useQuery({
    queryKey: ["survey-discovery", filters],
    queryFn: ({ signal }) => readSurveys(filters.query, filters.family, filters.offset, AbortSignal.any([signal, AbortSignal.timeout(30_000)])),
    retry: false,
    refetchOnWindowFocus: false,
    staleTime: 60_000,
  });
  return <section className="stack" aria-label="Explorador de encuestas">
    <Panel title="Encuestas y hábitos de consumo" subtitle="Busca familias, estudios y variables reales del registro. Los resultados publicados conservan su periodo, universo y dominio geográfico.">
      <form className="search-form" onSubmit={event => { event.preventDefault(); setFilters({ ...filters, query: draft.trim(), offset: 0 }); setSelected(null); }}>
        <label><span className="sr-only">Buscar familia, estudio o variable</span><input aria-label="Buscar familia, estudio o variable" value={draft} maxLength={120} onChange={event => setDraft(event.target.value)} placeholder="Familia, estudio o variable" /></label>
        <button className="button button-primary" type="submit">Buscar encuestas</button>
      </form>
      <div className="table-toolbar">
        <label>Familia<select aria-label="Familia de encuesta" value={filters.family} onChange={event => { setFilters({ query: filters.query, family: event.target.value, offset: 0 }); setSelected(null); }}><option value="">Todas las familias</option>{[...new Set([...(result.data?.families ?? []), ...(filters.family ? [filters.family] : [])])].map(family => <option key={family} value={family}>{family}</option>)}</select></label>
        {result.data && !result.isFetching && !result.isError ? <Badge tone="info">{result.data.total} registros coincidentes · estudios y publicaciones</Badge> : null}
      </div>
      <CoverageNotice>Este explorador tiene cobertura propia. Seleccionar un departamento o municipio arriba no convierte los resultados de una encuesta en estimaciones de ese territorio. ANDA también registra estudios de otros productores.</CoverageNotice>
      {result.isFetching ? <LoadingState label="Consultando estudios y variables del registro…" /> : null}
      {result.isError ? <ErrorState error={new Error("No fue posible validar el registro de encuestas. No se sustituyeron los resultados.")} retry={() => void result.refetch()} /> : null}
      {result.data && !result.isFetching && !result.isError ? <>
        {result.data.items.length ? <div className="entity-results" aria-label="Estudios y publicaciones encontrados">{result.data.items.map(study => <button type="button" key={study.study_id} aria-pressed={selected?.study_id === study.study_id} className={`entity-result ${selected?.study_id === study.study_id ? "entity-result-active" : ""}`} onClick={() => setSelected(study)}><span><strong>{study.title}</strong><small>{study.family ?? "Familia no clasificada"} · {surveyRecordLabel(study)} · {study.variable_count} definiciones observadas</small></span><Badge tone={study.indicator_count ? "info" : "warning"}>{study.indicator_count ? `${study.indicator_count} indicadores registrados` : "Sin indicadores registrados"}</Badge></button>)}</div> : <EmptyState title="Sin registros coincidentes" detail="Prueba otra variable o familia. Esta búsqueda no demuestra ausencia de información en DANE." />}
        <div className="pagination-controls"><span>{result.data.items.length ? `${result.data.offset + 1}–${result.data.offset + result.data.items.length}` : "0"} de {result.data.total} registros</span><div className="action-row"><button className="button button-secondary" disabled={!filters.offset} onClick={() => { setFilters({ ...filters, offset: Math.max(0, filters.offset - 20) }); setSelected(null); }}>Registros anteriores</button><button className="button button-secondary" disabled={result.data.offset + result.data.limit >= result.data.total} onClick={() => { setFilters({ ...filters, offset: filters.offset + 20 }); setSelected(null); }}>Más registros</button></div></div>
        <details><summary>Revisión del registro</summary><code>{result.data.registry_revision}</code>{result.data.anda_study_count !== undefined ? <p>{result.data.anda_study_count} estudios ANDA en el registro completo; las publicaciones oficiales sin vínculo ANDA son registros aparte.</p> : null}<p>Metadatos de descubrimiento; no es una aprobación estadística de todos los estudios.</p></details>
      </> : null}
    </Panel>
    {selected ? <SurveyExplorerDetail key={selected.study_id} studyId={selected.study_id} /> : null}
  </section>;
}
