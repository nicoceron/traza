import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { enrichCompanyCandidate, type CompanyCandidate } from "./CompanyDiscovery";
import { companyCheckDigitLabel } from "./CompanyDiscoveryCoverage";
import { OrganizationWorkbench } from "./OrganizationWorkbench";
import { Badge, CoverageNotice, EmptyState, ErrorState, LoadingState, Panel } from "./ui";

/** A source observation is usable for independent reads without a gold identity. */
export function CompanyDiscoveryProfile({ candidate }: { candidate: CompanyCandidate }) {
  const name = candidate.name;
  const [enrich, setEnrich] = useState(false);
  const [screen, setScreen] = useState(false);
  const lookup = useQuery({
    queryKey: ["company-discovery-enrichment", candidate.candidate_id],
    queryFn: ({ signal }) => enrichCompanyCandidate(candidate.candidate_id, AbortSignal.any([signal, AbortSignal.timeout(80_000)])),
    enabled: enrich,
    retry: false,
    staleTime: 0,
    gcTime: 0,
    refetchOnWindowFocus: false,
  });
  return <section className="stack" aria-label="Perfil de observación no promovida">
    <Panel title={name} subtitle={`${candidate.identifier_scheme} ${candidate.identifier_masked} · ${companyCheckDigitLabel(candidate)}`}>
      <Badge tone="warning">Observación fuente · no promovida</Badge>
      <CoverageNotice>No es una identidad canónica. El directorio no aporta un dossier financiero ni confirma cumplimiento. Las consultas siguientes conservan su evidencia y no promueven ni fusionan la organización.</CoverageNotice>
      <div className="action-row">
        <button type="button" className="button button-primary" disabled={lookup.isFetching} onClick={() => { if (enrich) void lookup.refetch(); else setEnrich(true); }}>Consultar observaciones del candidato</button>
        <button type="button" className="button button-secondary" aria-expanded={screen} onClick={() => setScreen(!screen)}>{screen ? "Cerrar verificación independiente" : "Verificar nombre en OFAC y ONU"}</button>
      </div>
      <p>{candidate.observation_count} observaciones · años fuente: {candidate.source_years.join(", ") || "No declarados"}. {candidate.literal_name_conflict ? "La fuente registra varios nombres para este identificador; requiere revisión." : "No se infieren alias comerciales."}</p>
      {candidate.evidence_truncated ? <p>La lista de recibos de este candidato está acotada; no contiene todas sus observaciones fuente.</p> : null}
      <details><summary>Procedencia del candidato</summary><p>Fuentes: {candidate.source_ids.join(" · ")}</p><p>Identificador de observación: <code>{candidate.candidate_id}</code></p>{candidate.source_revision_ids.map(id => <p key={id}>Revisión: <code>{id}</code></p>)}{candidate.evidence_page_sha256.map(id => <p key={id}>SHA-256 de página fuente: <code>{id}</code></p>)}</details>
    </Panel>
    {lookup.isFetching ? <LoadingState label="Consultando publicación de Supersociedades…" /> : null}
    {lookup.isError ? <ErrorState error={new Error("No fue posible validar la lectura de Supersociedades. No equivale a ausencia de registros.")} retry={() => void lookup.refetch()} /> : null}
    {lookup.data && !lookup.isFetching && !lookup.isError ? <Panel title="Observaciones recuperadas para el candidato" subtitle="Consulta por el NIT validado internamente por el servidor. Los nombres fuente se conservan por separado y no se promueve una identidad canónica.">
      <Badge tone={lookup.data.truncated ? "warning" : "info"}>{lookup.data.observations.length} observaciones{lookup.data.truncated ? " · lectura parcial" : ""}</Badge>
      {lookup.data.observations.length ? <div className="table-scroll"><table className="data-table">
        <thead><tr><th>Nombre publicado</th><th>Año fuente</th><th>Departamento / municipio</th><th>CIIU literal</th></tr></thead>
        <tbody>{lookup.data.observations.map((row, index) => <tr key={index}><td>{row.name}</td><td>{row.source_year ?? "No declarado"}</td><td>{row.department_label ?? "No declarado"} · {row.municipality_label ?? "No declarado"}</td><td>{row.ciiu_literal ?? "No declarado"}</td></tr>)}</tbody>
      </table></div> : <EmptyState title="Sin observaciones en esta consulta" detail="No demuestra inexistencia de la empresa ni ausencia de actividad." />}
      <details><summary>Evidencia de la consulta · {lookup.data.cache_status === "reused" ? "publicación reutilizada" : "publicación consultada"}</summary><p><a href={lookup.data.evidence.source_url} target="_blank" rel="noreferrer">Publicación oficial</a> · recuperada {lookup.data.evidence.retrieved_at}</p><p>SHA-256 fuente: <code>{lookup.data.evidence.source_body_sha256}</code></p><p>Versión: {lookup.data.evidence.normalization_version}</p></details>
    </Panel> : null}
    {screen ? <OrganizationWorkbench key={candidate.candidate_id} initialName={name} /> : null}
  </section>;
}
