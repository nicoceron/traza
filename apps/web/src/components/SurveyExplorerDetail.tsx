import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { readSurvey, surveyRecordLabel } from "../survey";
import { SurveyExplorerIndicators } from "./SurveyExplorerIndicators";
import { Badge, CoverageNotice, EmptyState, ErrorState, LoadingState, Panel } from "./ui";

export function SurveyExplorerDetail({ studyId }: { studyId: string }) {
  const [draft, setDraft] = useState("");
  const [filters, setFilters] = useState({ query: "", offset: 0 });
  const result = useQuery({
    queryKey: ["survey-detail", studyId, filters],
    queryFn: ({ signal }) => readSurvey(studyId, filters.query, filters.offset, AbortSignal.any([signal, AbortSignal.timeout(30_000)])),
    retry: false,
    refetchOnWindowFocus: false,
    staleTime: 60_000,
  });
  const data = result.data;
  const publication = data?.study.record_type === "official_publication";
  return <section className="stack" aria-label={`Registro ${studyId}`}>
    {result.isFetching ? <LoadingState label="Consultando metadatos y variables del estudio…" /> : null}
    {result.isError ? <ErrorState error={new Error("No se pudo validar el detalle del estudio. No se sustituyeron los metadatos.")} retry={() => void result.refetch()} /> : null}
    {data && !result.isFetching && !result.isError ? <>
      <Panel title={data.study.title} subtitle={`${data.study.family ?? "Familia no clasificada"} · ${surveyRecordLabel(data.study)}`}>
        <div className="tag-row"><Badge tone="info">{data.study.variable_count} definiciones observadas</Badge><Badge tone="warning">Metadatos · semántica no aprobada globalmente</Badge></div>
        <p>Las definiciones pueden variar entre etiquetas y formatos; este conteo no representa códigos únicos ni personas.</p>
        <p><a href={data.study.study_url} target="_blank" rel="noreferrer">{publication ? "Publicación y metodología oficial DANE" : "Estudio, cuestionarios y metodología en ANDA"}</a></p>
        {publication ? <CoverageNotice>Esta publicación tiene identidad propia. No se verificó un estudio ANDA correspondiente y no se le asigna la identidad de otra edición.</CoverageNotice> : null}
        <dl><dt>Unidad de observación declarada</dt><dd>{data.study.observation_unit_claim ?? "No declarada en el registro"}</dd><dt>Universo declarado</dt><dd>{data.study.universe_claim ?? "No declarado en el registro"}</dd><dt>Cobertura geográfica declarada</dt><dd>{data.study.geography_claim?.geog_coverage ?? "No declarada en el registro"}</dd><dt>Unidad geográfica declarada</dt><dd>{data.study.geography_claim?.geog_unit ?? "No declarada en el registro"}</dd><dt>Acceso registrado</dt><dd>{data.study.access_status ?? "Sin estado recibido"}</dd><dt>Observación de la fuente</dt><dd>{data.study.source_observed_at ?? "Fecha no recibida"}</dd></dl>
        <details><summary>Limitaciones y revisión del registro</summary><ul>{data.study.unresolved?.map(item => <li key={item}>{item}</li>)}</ul><code>{data.registry_revision}</code></details>
        {data.study.wave_claims ? <details><summary>Edición y periodos declarados por la fuente</summary><p>{data.study.wave_claims.idno ?? "Sin identificador de edición"} · {data.study.wave_claims.title ?? "Sin título de edición"}</p><p>Recolección: {data.study.wave_claims.collection_dates.map(item => `${item.start ?? "Inicio no declarado"} → ${item.end ?? "Fin no declarado"}${item.cycle ? ` · ${item.cycle}` : ""}`).join("; ") || "No declarada"}</p><p>Referencia: {data.study.wave_claims.reference_periods.map(item => `${item.start ?? "Inicio no declarado"} → ${item.end ?? "Fin no declarado"}${item.cycle ? ` · ${item.cycle}` : ""}`).join("; ") || "No declarada"}</p><p>Se conservan las declaraciones de la fuente sin resolver silenciosamente discrepancias entre el título y las fechas.</p></details> : null}
      </Panel>
    </> : null}
    <SurveyExplorerIndicators key={studyId} studyId={studyId} />
    {publication ? <EmptyState title="Sin diccionario ANDA enlazado" detail="Consulta las estimaciones y su evidencia oficial. La ausencia de vínculo ANDA no convierte la publicación en otro estudio ni invalida por sí sola sus estadísticas publicadas." /> : <Panel title="Variables y preguntas" subtitle="Códigos y etiquetas fuente por módulo, no porcentajes de población ni significados aprobados.">
      <form className="search-form" onSubmit={event => { event.preventDefault(); setFilters({ query: draft.trim(), offset: 0 }); }}><label><span className="sr-only">Buscar variable en este estudio</span><input aria-label="Buscar variable en este estudio" value={draft} maxLength={120} onChange={event => setDraft(event.target.value)} placeholder="Código o texto de la pregunta" /></label><button type="submit" className="button button-primary">Buscar variable</button></form>
      <CoverageNotice>Un código presente sin etiqueta conserva su significado como desconocido. Los módulos, unidades, saltos, ponderaciones y dominios requieren revisión antes de calcular estimaciones.</CoverageNotice>
      {data && !result.isFetching && !result.isError ? <>
        {data.variables.length ? <div className="table-scroll"><table className="data-table"><thead><tr><th>Módulo fuente</th><th>Código</th><th>Etiqueta de la pregunta</th></tr></thead><tbody>{data.variables.map((variable, index) => <tr key={`${variable.module_id}:${variable.definition_id}:${index}`}><td>{variable.module ?? "Nombre no disponible"}</td><td><code>{variable.code ?? "Código no disponible"}</code></td><td>{variable.label ?? "Sin etiqueta · significado sin determinar"}</td></tr>)}</tbody></table></div> : <EmptyState title="Sin variables coincidentes" detail="La ausencia de etiquetas o resultados no prueba que el estudio no contenga esa información." />}
        <div className="pagination-controls"><span>{data.variables.length ? `${data.offset + 1}–${data.offset + data.variables.length}` : "0"} de {data.total} apariciones en módulos · no personas</span><div className="action-row"><button type="button" className="button button-secondary" disabled={!filters.offset} onClick={() => setFilters({ ...filters, offset: Math.max(0, filters.offset - 100) })}>Variables anteriores</button><button type="button" className="button button-secondary" disabled={data.offset + data.limit >= data.total} onClick={() => setFilters({ ...filters, offset: filters.offset + 100 })}>Más variables</button></div></div>
      </> : null}
    </Panel>}
  </section>;
}
