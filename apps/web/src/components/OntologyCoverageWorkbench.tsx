import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { z } from "zod";
import { publicJsonRead } from "../public-json";
import { CoverageNotice, ErrorState, Panel, Stat } from "./ui";
import { formatNumber } from "../ui-model";
import { foundationSchema, fieldEvidenceLabels } from "../source-foundation";
import { SourceResourceWorkbench } from "./SourceResourceWorkbench";
import { sourceSemanticsSchema, sourceSemanticsLabels } from "../source-semantics";

const rowSchema = z.object({ source_identity: z.string(), title_untrusted: z.string(), inspection_status: z.string(), historical_evidence_status: z.string().nullable(), workflow_status: z.string(), semantic_candidates: z.number(), proposed_joins: z.number(), mapping_ids: z.array(z.string()), historical_candidates_auto_usable: z.literal(false), review_required: z.literal(true) });
const pageSchema = z.object({ items: z.array(rowSchema), total: z.number(), next_offset: z.number().nullable() });
export const mappingSchema = z.object({ mapping_id: z.string(), grain: z.string(), statistical_scope: z.string().optional(), serving_scope: z.string().optional(), warnings: z.array(z.string()).optional(), provider_caveats: z.array(z.string()).optional(), derivation_method: z.string().optional(), whole_resource_usable: z.literal(false).optional(), current_source_verified: z.literal(false).optional(), fields: z.array(z.object({ source: z.string(), target: z.string(), rule: z.string(), unit: z.string().nullable().optional(), measure_identity: z.string().nullable().optional(), source_layer: z.enum(["normalized_public_aggregate_not_raw_workbook_column"]).optional() })) });
const summarySchema = z.object({ records: z.number(), inspection_statuses: z.record(z.string(), z.number()), workflow_statuses: z.record(z.string(), z.number()), fresh_endpoint_audit: z.literal(false), resource_index_available: z.boolean().optional(), source_foundation: z.union([foundationSchema, z.object({ available: z.literal(false), first_layer_complete: z.literal(false) })]).optional(), ontology: z.object({ concepts: z.array(z.object({ id: z.string(), meaning: z.string() })), mappings: z.array(mappingSchema), source_extensions: z.array(mappingSchema), source_semantic_contracts: z.array(sourceSemanticsSchema).default([]), unresolved: z.array(z.string()) }) });
const labels: Record<string, string> = { needs_review: "Necesita revisión semántica", not_profiled: "Sin perfil en esta auditoría", executable_projection: "Proyección ejecutable acotada", historical_sample_profile: "Muestra histórica inspeccionada" };
export function OntologyCoverageWorkbench() {
  const [query, setQuery] = useState(""), [input, setInput] = useState(""), [status, setStatus] = useState("all"), [offset, setOffset] = useState(0);
  const summary = useQuery({ queryKey: ["ontology-summary"], retry: false, queryFn: async ({ signal }) => summarySchema.parse(await publicJsonRead("/v1/ontology", {}, signal)) });
  const page = useQuery({ queryKey: ["ontology-datasets", query, status, offset], retry: false, queryFn: async ({ signal }) => pageSchema.parse(await publicJsonRead("/v1/ontology/datasets", { query, status, offset: String(offset), limit: "25" }, signal)) });
  return <div className="stack source-coverage">
    {summary.data?.source_foundation?.available ? <Panel title="Cobertura verificada de las fuentes" subtitle="Resultados de las lecturas y sus límites, separados del inventario histórico.">
      <div className="stat-grid">
        <Stat label="Entradas del registro actual" value={formatNumber(summary.data.source_foundation.current_inventory_records)} />
        <Stat label="Objetos de fuente con procedencia" value={formatNumber(summary.data.source_foundation.known_resource_records)} note="Incluye distribuciones, miembros, servicios y localizadores; no es un conteo de datasets." />
        <Stat label="Columnas con propietario exacto" value={formatNumber(summary.data.source_foundation.exact_api_field_ownerships)} />
        <Stat label="Datasets en recuperación inspeccionados" value={formatNumber(summary.data.source_foundation.missing_field_recovery.resources_profiled)} />
      </div>
      <h3>{summary.data.source_foundation.current_field_recovery ? "Resultado actualizado con la evidencia recuperada" : "Resultado histórico de los lotes; no incluye recuperación posterior"}</h3>
      <div className="table-scroll" role="region" tabIndex={0} aria-label="Resultados de recuperación"><table className="decision-table"><thead><tr><th>Resultado de recuperación</th><th>Campos</th></tr></thead><tbody>
        {Object.entries(summary.data.source_foundation.current_field_recovery?.field_statuses ?? summary.data.source_foundation.missing_field_recovery.field_statuses).map(([key, value]) => <tr key={key}><td>{fieldEvidenceLabels[key] ?? key}</td><td>{formatNumber(value)}</td></tr>)}
      </tbody></table></div>
      {summary.data.source_foundation.current_field_recovery ? <details><summary>Historial de los lotes y correcciones posteriores</summary>
        <p>{summary.data.source_foundation.current_field_recovery.corrected_fields} campos actualizados con evidencia posterior. Esto no aprueba sus significados ni garantiza la revisión actual de la fuente.</p>
        <ul>{Object.entries(summary.data.source_foundation.current_field_recovery.historical_field_statuses).map(([key,value]) => <li key={key}>{fieldEvidenceLabels[key] ?? key}: {formatNumber(value)} en los lotes originales.</li>)}</ul>
      </details> : null}
      <p>Una consulta sin valores no nulos describe su alcance y fecha; no prueba ausencia histórica. Las columnas retiradas y lecturas fallidas se conservan explícitamente.</p>
      {summary.data.source_foundation.source_evidence_enrichments["terminal-recovery"] ? <TerminalRecovery counts={summary.data.source_foundation.source_evidence_enrichments["terminal-recovery"].counts} /> : null}
      <p>{summary.data.source_foundation.first_layer_complete ? "La revisión integral satisface el contrato de esta versión." : "Contabilización verificada. La aprobación integral de significados, unidades, granularidad y conexiones sigue pendiente; las proyecciones ejecutables tienen un alcance independiente."}</p>
      <details><summary>Evidencia adicional incorporada</summary><ul>{Object.entries(summary.data.source_foundation.source_evidence_enrichments).map(([key, item]) => <li key={key}>{key} · <code>{item.manifest_sha256}</code></li>)}</ul></details>
    </Panel> : null}
    {summary.data?.resource_index_available ? <SourceResourceWorkbench /> : summary.data ? <CoverageNotice>El índice detallado de archivos y servicios no está cargado. Puedes consultar los conjuntos de datos y sus fuentes en el catálogo.</CoverageNotice> : null}
    <Panel title="Conexiones y ontología" subtitle="Inventario completo, evidencia de inspección y mapeos ejecutables son capas distintas.">
      <CoverageNotice>Esta reconciliación conserva los perfiles históricos; no es una nueva inspección de todas las filas. Los candidatos y enlaces propuestos no se aprueban automáticamente.</CoverageNotice>
      {summary.isError ? <ErrorState error={summary.error} /> : null}
      {summary.data ? <>
        <div className="stat-grid"><Stat label="Recursos reconciliados" value={formatNumber(summary.data.records)} /><Stat label="Perfiles históricos" value={formatNumber(summary.data.inspection_statuses.historical_sample_profile ?? 0)} /><Stat label="Sin perfil en esta auditoría" value={formatNumber(summary.data.inspection_statuses.not_profiled ?? 0)} /><Stat label="Con mapeo ejecutable en esta capa" value={formatNumber(summary.data.workflow_statuses.executable_projection ?? 0)} /></div>
        <p>Los recursos externos incluyen páginas, catálogos y servicios: no todos son tablas distintas. La falta de perfil aquí no significa que nunca se hayan inspeccionado en otra auditoría.</p>
        <details><summary>Conceptos y reglas de conexión</summary><ul>{summary.data.ontology.concepts.map(item => <li key={item.id}><strong>{item.id}</strong>: {item.meaning}</li>)}</ul></details>
        <p>{summary.data.ontology.mappings.length + summary.data.ontology.source_extensions.length} contratos de proyección del producto, incluidas las extensiones de DANE y listas. No es un conteo de datasets íntegramente aprobados.</p>
        {[...summary.data.ontology.mappings, ...summary.data.ontology.source_extensions].map(mapping => <ProjectionMapping key={mapping.mapping_id} mapping={mapping} />)}
        {summary.data.ontology.source_semantic_contracts.length ? <section>
          <h3>Reglas semánticas de fuente y conexiones evaluadas</h3>
          <p>{summary.data.ontology.source_semantic_contracts.length} contratos adicionales de fuente: muestran qué se puede interpretar y qué sigue bloqueado. No son nuevos flujos de cliente habilitados ni aprobación completa de los datasets.</p>
          {summary.data.ontology.source_semantic_contracts.map(mapping => <div key={mapping.mapping_id}>
            <p><strong>{sourceSemanticsLabels[mapping.status]}</strong> · <code>{mapping.source_identity}</code></p>
            <ProjectionMapping mapping={mapping} />
          </div>)}
        </section> : null}
        <details><summary>Trabajo semántico pendiente</summary><ul>{summary.data.ontology.unresolved.map(item => <li key={item}>{item}</li>)}</ul></details>
      </> : null}
    </Panel>
    <Panel title="Cola completa de revisión" subtitle="Busca por fuente o identidad. El título es información del publicador, no prueba de significado.">
      <form className="case-search" onSubmit={event => { event.preventDefault(); setQuery(input.trim()); setOffset(0); }}>
        <label>Filtrar inventario<input aria-label="Filtrar inventario ontológico" maxLength={160} value={input} onChange={event => setInput(event.target.value)} /></label>
        <label>Estado de conexión<select aria-label="Estado de conexión" value={status} onChange={event => { setStatus(event.target.value); setOffset(0); }}><option value="all">Todos</option>{["not_profiled", "needs_review", "executable_projection"].map(value => <option key={value} value={value}>{labels[value]}</option>)}</select></label>
        <button className="button button-secondary">Filtrar</button>
      </form>
      {page.isError ? <ErrorState error={page.error} /> : null}
      {page.data ? <><p>{formatNumber(page.data.total)} recursos · página {offset / 25 + 1}</p><div className="table-scroll" role="region" tabIndex={0} aria-label="Recursos por revisar"><table className="decision-table"><thead><tr><th>Fuente</th><th>Inspección</th><th>Conexión</th><th>Candidatos / enlaces</th></tr></thead><tbody>{page.data.items.map(row => <tr key={row.source_identity}><td>{row.title_untrusted}<br /><small>{row.source_identity}</small></td><td>{labels[row.inspection_status] ?? row.inspection_status} · {row.historical_evidence_status ?? "—"}</td><td>{labels[row.workflow_status]}<br />{row.mapping_ids.join(", ")}</td><td>{row.semantic_candidates} / {row.proposed_joins} · revisión pendiente</td></tr>)}</tbody></table></div><div className="action-row"><button className="button button-secondary" disabled={offset === 0 || page.isFetching} onClick={() => setOffset(Math.max(0, offset - 25))}>Anterior</button><button className="button button-secondary" disabled={page.data.next_offset === null || page.isFetching} onClick={() => setOffset(page.data!.next_offset!)}>Siguiente</button></div></> : null}
    </Panel>
  </div>;
}

function ProjectionMapping({ mapping }: { mapping: z.infer<typeof mappingSchema> }) {
  const warnings = [...new Set([...(mapping.warnings ?? []), ...(mapping.provider_caveats ?? [])])];
  return <details><summary>{mapping.mapping_id}</summary>
    <p>Grano: {mapping.grain}</p>
    {mapping.statistical_scope ? <p>Alcance estadístico: {mapping.statistical_scope} · vista donde se presenta: {mapping.serving_scope}</p> : null}
    {mapping.derivation_method ? <p>Método: {mapping.derivation_method}</p> : null}
    {warnings.length ? <ul>{warnings.map(warning => <li key={warning}>{warning}</li>)}</ul> : null}
    <div className="table-scroll" role="region" tabIndex={0} aria-label="Campos y capas de la fuente"><table className="decision-table"><thead><tr><th>Campo y capa</th><th>Concepto / unidad</th><th>Regla</th></tr></thead><tbody>
      {mapping.fields.map(field => <tr key={field.source}><td>{field.source}{field.source_layer ? <p>Agregado normalizado; no columna original del archivo.</p> : null}</td><td>{field.target}{field.unit ? <p>{field.unit}</p> : null}{field.measure_identity ? <small>{field.measure_identity}</small> : null}</td><td>{field.rule}</td></tr>)}
    </tbody></table></div>
  </details>;
}

function TerminalRecovery({ counts }: { counts: Record<string, unknown> }) {
  const parsed = z.object({
    exact_total_counts_recovered: z.number().int().nonnegative(),
    field_non_null_counts_recovered: z.number().int().nonnegative(),
    siep_identity_verified_data_observed: z.number().int().nonnegative(),
    siep_exact_bounded_queries_recovered: z.number().int().nonnegative(),
  }).safeParse(counts);
  if (!parsed.success) return <p>La evidencia de recuperación adicional requiere revisión de su contrato.</p>;
  const result = parsed.data;
  return <div>
    <h3>Recuperación adicional, sin borrar los intentos anteriores</h3>
    <div className="stat-grid">
      <Stat label="Conteos totales recuperados" value={String(result.exact_total_counts_recovered)} />
      <Stat label="Conteos de presencia de campo" value={String(result.field_non_null_counts_recovered)} note="No equivalen a una muestra de sus valores." />
      <Stat label="Flujos SIEP con datos identificados" value={String(result.siep_identity_verified_data_observed)} note="La identificación y la consulta acotada completa se verifican por separado." />
      <Stat label="Consultas SIEP acotadas completas" value={String(result.siep_exact_bounded_queries_recovered)} />
    </div>
    <p>El conteo prueba presencia a la fecha de consulta, no significado, unidades o distribución de valores. Los datos SIEP identificados al llegar al límite de filas no son una consulta completa ni justifican una unión automática.</p>
  </div>;
}
