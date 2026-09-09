import type { CompanyCandidate, CompanyDiscovery } from "./CompanyDiscovery";
import { Badge } from "./ui";

export function companyCheckDigitLabel(candidate: CompanyCandidate): string {
  return candidate.check_digit_status === "source_declared_checksum_valid"
    ? `DV ${candidate.check_digit} declarado por la fuente · checksum válido, no verificación RUT`
    : "Dígito de verificación no declarado por la fuente";
}

export function companyCoverageScopeLabel(scope: string): string {
  const labels: Record<string, string> = {
    supersoc_largest_companies_publication_only: "Supersociedades · publicación de empresas más grandes",
    retained_corporate_source_observations: "Observaciones corporativas de las fuentes cargadas",
    reviewed_company_forms_only: "Solo formas societarias revisadas · no todo RUES",
  };
  return labels[scope] ?? scope;
}

export function companySourceStatusLabel(status: "loaded" | "not_loaded" | "unavailable"): string {
  return status === "loaded" ? "Cargada" : status === "unavailable" ? "No disponible en esta consulta · no equivale a cero resultados" : "No cargada · no participa en resultados";
}

export function CompanyDiscoveryCoverage({ result }: { result: CompanyDiscovery }) {
  return <>
    {result.partial ? <p role="status">Búsqueda parcial: una fuente no pudo responder. Se conservan los resultados de las fuentes disponibles; un error no significa que la empresa no exista.</p> : null}
    <p>{companyCoverageScopeLabel(result.coverage.scope)}. No es un registro completo de todas las empresas. {result.candidates.length} candidatos recibidos{result.truncated ? " · acota la búsqueda para ver los restantes" : ""}.</p>
    {result.coverage.per_source?.length ? <div className="table-scroll"><table className="data-table">
      <thead><tr><th>Fuente y alcance</th><th>Estado en el directorio</th><th>Candidatos retenidos</th><th>Fecha y vigencia</th></tr></thead>
      <tbody>{result.coverage.per_source.map(source => {
        const freshness = result.freshness.per_source?.find(item => item.source_id === source.source_id);
        return <tr key={source.source_id}><td><strong>{source.source_id}</strong><p>{companyCoverageScopeLabel(source.scope)}</p>{source.reasons?.length ? <ul>{source.reasons.map((reason, index) => <li key={index}>{reason}</li>)}</ul> : null}</td><td><Badge tone={source.status === "loaded" ? "info" : "warning"}>{companySourceStatusLabel(source.status)}</Badge>{source.status === "loaded" ? <p>{source.publication_scan_complete === true ? "Lectura de la publicación completa en su alcance declarado" : source.filtered_scan_complete === true ? "Filtro aprobado leído completo; no toda la publicación" : "No se recibió confirmación de lectura completa"}</p> : null}</td><td>{source.status === "loaded" ? source.candidate_count ?? "Conteo no recibido" : "No aplica"}</td><td>{source.status === "not_loaded" ? "Sin captura cargada" : freshness ? <><p>{freshness.observed_at}</p><Badge tone={freshness.status === "stale" ? "warning" : "info"}>{freshness.status === "stale" ? "Captura desactualizada" : "Dentro de su vigencia"}</Badge></> : "Vigencia por fuente no recibida"}</td></tr>;
      })}</tbody>
    </table></div> : null}
    <p>Captura de referencia del directorio: {result.freshness.observed_at} · <Badge tone={result.freshness.status === "stale" ? "warning" : "info"}>{result.freshness.status === "stale" ? "Desactualizada" : "Dentro de su vigencia"}</Badge></p>
    {!result.coverage.publication_scan_complete ? <p>La cobertura combinada no incluye la totalidad de las publicaciones. Consulta el filtro y el estado de cada fuente.</p> : null}
    <details><summary>Cobertura y evidencia del directorio</summary><p>{result.coverage.candidate_count} candidatos retenidos · {result.coverage.source_rows} filas fuente. No son conteos de empresas únicas de Colombia; no se fusionan identidades entre fuentes.</p><p>Revisión de referencia: <code>{result.freshness.revision_id}</code></p>{result.freshness.per_source?.map(source => <p key={source.source_id}>{source.source_id}: <code>{source.revision_id}</code></p>)}<ul>{Object.entries(result.coverage.blocked_sources).map(([source, reason]) => <li key={source}>{source}: {reason}</li>)}{result.warnings.map((warning, index) => <li key={index}>{warning}</li>)}</ul></details>
  </>;
}
