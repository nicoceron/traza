import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { z } from "zod";
import { publicJsonRead } from "../public-json";
import { CoverageNotice, ErrorState, Panel, Stat } from "./ui";
import { formatNumber } from "../ui-model";

const rowSchema = z.object({ source_identity: z.string(), title_untrusted: z.string(), inspection_status: z.string(), historical_evidence_status: z.string().nullable(), workflow_status: z.string(), semantic_candidates: z.number(), proposed_joins: z.number(), mapping_ids: z.array(z.string()), historical_candidates_auto_usable: z.literal(false), review_required: z.literal(true) });
const pageSchema = z.object({ items: z.array(rowSchema), total: z.number(), next_offset: z.number().nullable() });
const mappingSchema = z.object({ mapping_id: z.string(), grain: z.string(), fields: z.array(z.object({ source: z.string(), target: z.string(), rule: z.string() })) });
const summarySchema = z.object({ records: z.number(), inspection_statuses: z.record(z.string(), z.number()), workflow_statuses: z.record(z.string(), z.number()), fresh_endpoint_audit: z.literal(false), ontology: z.object({ concepts: z.array(z.object({ id: z.string(), meaning: z.string() })), mappings: z.array(mappingSchema), source_extensions: z.array(mappingSchema), unresolved: z.array(z.string()) }) });
const labels: Record<string, string> = { needs_review: "Necesita revisión semántica", not_profiled: "Sin perfil en esta auditoría", executable_projection: "Proyección ejecutable acotada", historical_sample_profile: "Muestra histórica inspeccionada" };
export function OntologyCoverageWorkbench() {
  const [query, setQuery] = useState(""), [input, setInput] = useState(""), [status, setStatus] = useState("all"), [offset, setOffset] = useState(0);
  const summary = useQuery({ queryKey: ["ontology-summary"], retry: false, queryFn: async ({ signal }) => summarySchema.parse(await publicJsonRead("/v1/ontology", {}, signal)) });
  const page = useQuery({ queryKey: ["ontology-datasets", query, status, offset], retry: false, queryFn: async ({ signal }) => pageSchema.parse(await publicJsonRead("/v1/ontology/datasets", { query, status, offset: String(offset), limit: "25" }, signal)) });
  return <div className="stack">
    <Panel title="Conexiones y ontología" subtitle="Inventario completo, evidencia de inspección y mapeos ejecutables son capas distintas.">
      <CoverageNotice>Esta reconciliación conserva los perfiles históricos; no es una nueva inspección de todas las filas. Los candidatos y enlaces propuestos no se aprueban automáticamente.</CoverageNotice>
      {summary.isError ? <ErrorState error={summary.error} /> : null}
      {summary.data ? <>
        <div className="stat-grid"><Stat label="Recursos reconciliados" value={formatNumber(summary.data.records)} /><Stat label="Perfiles históricos" value={formatNumber(summary.data.inspection_statuses.historical_sample_profile ?? 0)} /><Stat label="Sin perfil en esta auditoría" value={formatNumber(summary.data.inspection_statuses.not_profiled ?? 0)} /><Stat label="Con mapeo ejecutable en esta capa" value={formatNumber(summary.data.workflow_statuses.executable_projection ?? 0)} /></div>
        <p>Los recursos externos incluyen páginas, catálogos y servicios: no todos son tablas distintas. La falta de perfil aquí no significa que nunca se hayan inspeccionado en otra auditoría.</p>
        <details><summary>Conceptos y reglas de conexión</summary><ul>{summary.data.ontology.concepts.map(item => <li key={item.id}><strong>{item.id}</strong>: {item.meaning}</li>)}</ul></details>
        {[...summary.data.ontology.mappings, ...summary.data.ontology.source_extensions].map(mapping => <details key={mapping.mapping_id}><summary>{mapping.mapping_id}</summary><p>Grano: {mapping.grain}</p><div className="table-scroll"><table className="decision-table"><thead><tr><th>Campo fuente</th><th>Concepto</th><th>Regla</th></tr></thead><tbody>{mapping.fields.map(field => <tr key={field.source}><td>{field.source}</td><td>{field.target}</td><td>{field.rule}</td></tr>)}</tbody></table></div></details>)}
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
      {page.data ? <><p>{formatNumber(page.data.total)} recursos · página {offset / 25 + 1}</p><div className="table-scroll"><table className="decision-table"><thead><tr><th>Fuente</th><th>Inspección</th><th>Conexión</th><th>Candidatos / enlaces</th></tr></thead><tbody>{page.data.items.map(row => <tr key={row.source_identity}><td>{row.title_untrusted}<br /><small>{row.source_identity}</small></td><td>{labels[row.inspection_status] ?? row.inspection_status} · {row.historical_evidence_status ?? "—"}</td><td>{labels[row.workflow_status]}<br />{row.mapping_ids.join(", ")}</td><td>{row.semantic_candidates} / {row.proposed_joins} · revisión pendiente</td></tr>)}</tbody></table></div><div className="action-row"><button className="button button-secondary" disabled={offset === 0 || page.isFetching} onClick={() => setOffset(Math.max(0, offset - 25))}>Anterior</button><button className="button button-secondary" disabled={page.data.next_offset === null || page.isFetching} onClick={() => setOffset(page.data!.next_offset!)}>Siguiente</button></div></> : null}
    </Panel>
  </div>;
}
