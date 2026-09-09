import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { z } from "zod";
import { publicJsonRead } from "../public-json";
import { formatNumber } from "../ui-model";
import { Badge, ErrorState, Panel } from "./ui";
import { sourceSemanticsSchema, sourceSemanticsLabels } from "../source-semantics";

const count = z.number().int().nonnegative();
export const resourcePageSchema = z.object({
  items: z.array(z.object({
    source_identity: z.string(), title_untrusted: z.string(), resource_kind: z.string(), disposition: z.string(),
    current_inventory_present: z.boolean(), access_status: z.enum(["tested_data", "tested_capability", "tested_error", "declared_only", "not_attempted", "unknown"]),
    canonical_locator: z.string().nullable(), source_system_id: z.string(), family: z.string(),
    declared_endpoint_count: count, tested_endpoint_count: count,
    schema_coverage: z.object({ declared_field_count: count, bound_field_count: count, profile_evidence_field_count: count, unknown_field_count: count,
      row_count_observation: z.object({ row_count: count, observed_at: z.string(), source_native_receipt_verified: z.literal(true), scope: z.literal("at_source_query_time_only") }).optional(),
    }),
    semantic_gaps: z.array(z.string()), existing_projection_ids: z.array(z.string()),
    source_semantic_contracts: z.array(sourceSemanticsSchema).default([]),
    next_action: z.object({ action: z.string(), protocol: z.string(), reason: z.string(), bounded: z.literal(true) }),
  })).max(100), total: count, next_offset: count.nullable(),
  version: z.string().regex(/^[a-f0-9]{64}$/),
  filters: z.object({ kinds: z.array(z.string()), access_statuses: z.array(z.string()) }),
  semantic_approval_from_accounting: z.literal(false),
});
const accessLabels: Record<string, string> = {
  tested_data: "Datos observados en un alcance", tested_capability: "Servicio o metadatos observados", tested_error: "Acceso con error",
  declared_only: "Solo acceso declarado", not_attempted: "Sin intento en esta evidencia", unknown: "Acceso sin resolver",
};
function publicLocator(value: string | null) {
  if (!value) return null;
  try { const url = new URL(value); return ["https:", "http:"].includes(url.protocol) && !url.username && !url.password ? value : null; }
  catch { return null; }
}

export function SourceResourceWorkbench() {
  const [input, setInput] = useState(""), [query, setQuery] = useState("");
  const [kind, setKind] = useState("all"), [access, setAccess] = useState("all");
  const [offsets, setOffsets] = useState([0]);
  const offset = offsets.at(-1)!;
  const page = useQuery({ queryKey: ["source-resources", query, kind, access, offset], retry: false,
    queryFn: async ({ signal }) => resourcePageSchema.parse(await publicJsonRead("/v1/ontology/resources", { query, kind, access_status: access, offset: String(offset), limit: "25" }, signal)) });
  return <Panel title="Cada recurso y su estado real" subtitle="Incluye datasets, archivos, servicios y localizadores. Una respuesta de metadatos no demuestra acceso a los datos ni valida una conexión.">
    <form className="case-search" onSubmit={event => { event.preventDefault(); setQuery(input.trim()); setOffsets([0]); }}>
      <label>Buscar fuente o identificador<input aria-label="Buscar recurso de fuente" maxLength={160} value={input} onChange={event => setInput(event.target.value)} /></label>
      <label>Tipo de recurso<select aria-label="Tipo de recurso de fuente" value={kind} onChange={event => { setKind(event.target.value); setOffsets([0]); }}><option value="all">Todos</option>{page.data?.filters.kinds.map(item => <option key={item} value={item}>{item}</option>)}</select></label>
      <label>Evidencia de acceso<select aria-label="Evidencia de acceso de fuente" value={access} onChange={event => { setAccess(event.target.value); setOffsets([0]); }}><option value="all">Todas</option>{Object.entries(accessLabels).map(([key, label]) => <option key={key} value={key}>{label}</option>)}</select></label>
      <button className="button button-secondary">Buscar recursos</button>
    </form>
    {page.isError ? <ErrorState error={page.error} /> : null}
    {page.isPending ? <p role="status">Leyendo el índice de evidencia…</p> : null}
    {page.data ? <>
      <p>{formatNumber(page.data.total)} objetos de fuente · página {offsets.length}. No es un conteo de datasets utilizables.</p>
      <div className="table-scroll"><table className="decision-table"><thead><tr><th>Recurso y procedencia</th><th>Acceso y estructura</th><th>Significado y siguiente paso</th></tr></thead><tbody>{page.data.items.map(row => <tr key={row.source_identity}>
        <td>{row.title_untrusted || row.source_identity}<br /><small>{row.source_identity}</small><p>{row.resource_kind} · {row.family}</p><Badge>{row.current_inventory_present ? "Registro actual" : "Evidencia adicional vinculada"}</Badge>{publicLocator(row.canonical_locator) ? <p><a href={publicLocator(row.canonical_locator)!} target="_blank" rel="noreferrer">Localizador publicado</a></p> : null}</td>
        <td><Badge tone={row.access_status === "tested_data" ? "info" : "warning"}>{accessLabels[row.access_status]}</Badge><p>{row.schema_coverage.declared_field_count} campos declarados · {row.schema_coverage.bound_field_count} vinculados · {row.schema_coverage.profile_evidence_field_count} con evidencia de perfil</p><p>{row.tested_endpoint_count} accesos probados / {row.declared_endpoint_count} declarados</p>{row.schema_coverage.row_count_observation ? <p>{formatNumber(row.schema_coverage.row_count_observation.row_count)} filas · total nativo observado {row.schema_coverage.row_count_observation.observed_at.slice(0, 10)}. No implica descarga ni validación semántica.</p> : null}</td>
        <td><p>{row.existing_projection_ids.length ? `Proyecciones acotadas: ${row.existing_projection_ids.join(" · ")}` : "Sin proyección ejecutable en esta capa"}</p>
          {row.source_semantic_contracts.map(contract => <details key={contract.mapping_id}><summary>{sourceSemanticsLabels[contract.status]} · {contract.mapping_id}</summary><p>{contract.grain}</p><ul>{contract.fields.map(field => <li key={field.source}><code>{field.source}</code> → {field.target}{field.unit ? ` · ${field.unit}` : ""}: {field.rule}</li>)}</ul><ul>{contract.warnings.map(warning => <li key={warning}>{warning}</li>)}</ul><p>Regla de fuente; no habilita por sí sola un flujo de cliente.</p></details>)}
          <details><summary>{row.semantic_gaps.length} límites o revisiones pendientes</summary><ul>{row.semantic_gaps.map(item => <li key={item}>{item}</li>)}</ul><p>{row.next_action.action} · {row.next_action.protocol}</p><p>{row.next_action.reason}</p></details></td>
      </tr>)}</tbody></table></div>
      <div className="action-row"><button className="button button-secondary" disabled={offsets.length === 1 || page.isFetching} onClick={() => setOffsets(offsets.slice(0, -1))}>Recursos anteriores</button><button className="button button-secondary" disabled={page.data.next_offset === null || page.isFetching} onClick={() => setOffsets([...offsets, page.data!.next_offset!])}>Recursos siguientes</button></div>
      <details><summary>Versión del índice verificado</summary><code>{page.data.version}</code><p>El servidor consulta un índice local de solo lectura. No carga el grafo completo ni descarga estas fuentes al abrir la página.</p></details>
    </> : null}
  </Panel>;
}
