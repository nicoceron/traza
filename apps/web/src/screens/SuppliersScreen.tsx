import { activity } from "../measurement";
import { useEffect, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { getRouteApi, Link } from "@tanstack/react-router";
import { discoverCompanies, type CompanyCandidate } from "../components/CompanyDiscovery";
import { CompanyDiscoveryCoverage } from "../components/CompanyDiscoveryCoverage";
import { WorkflowWorkspace } from "../components/WorkflowWorkspace";
import { directoryQuery, selectedCandidate, supplierReviewSearch } from "../discovery-links";
import { Badge, CoverageNotice, EmptyState, LoadingState, PageIntro, Panel } from "../components/ui";

const route = getRouteApi("/suppliers");

export function SuppliersScreen() {
  const search = route.useSearch();
  const navigate = route.useNavigate();
  const [shortlist, setShortlist] = useState<CompanyCandidate[]>([]);
  // The executed query and the selected observation live in the URL; the input is a draft.
  const [query, setQuery] = useState(search.q ?? "");
  const [error, setError] = useState("");
  // Back/forward and shared links replace the executed query; the draft follows it.
  useEffect(() => { setQuery(search.q ?? ""); setError(""); }, [search.q]);
  const directory = useQuery({
    queryKey: ["company-directory", search.q],
    queryFn: ({ signal }) => discoverCompanies(search.q!, AbortSignal.any([signal, AbortSignal.timeout(30_000)])),
    enabled: Boolean(search.q),
    retry: false,
    refetchOnWindowFocus: false,
    staleTime: 60_000,
  });
  const edited = query.trim() !== (search.q ?? "");
  const result = !edited && !directory.isFetching && !directory.isError ? directory.data ?? null : null;
  const selected = selectedCandidate(result ?? undefined, search.candidate);
  const run = () => {
    const value = directoryQuery(query);
    setError("");
    if (!value) { setError("Escribe una razón social o NIT de 3–120 caracteres."); return; }
    activity("supplier_submit");
    setQuery(value);
    if (value === search.q) void directory.refetch();
    else void navigate({ search: { q: value } });
  };
  const choose = (candidate: CompanyCandidate) => { if (search.q) void navigate({ search: { q: search.q, candidate: candidate.candidate_id } }); };
  return <>
    <PageIntro eyebrow="Compras · identidad de proveedores" title="Buscar proveedores" description="Consulta por razón social o NIT. El directorio identifica observaciones corporativas, no productos, capacidad de suministro ni certificaciones." />
    <Panel title="Nombre o NIT, no producto"><form className="case-search" onSubmit={event => { event.preventDefault(); run(); }}><label>Razón social o NIT<input value={query} onChange={event => { setQuery(event.target.value); setError(""); }} minLength={3} maxLength={120} autoComplete="off" required /></label><button className="button button-primary" disabled={directory.isFetching}>Buscar empresas</button></form></Panel>
    {directory.isFetching ? <LoadingState label="Consultando el directorio fuente…" /> : null}{error ? <p role="alert">{error}</p> : null}
    {!edited && directory.isError ? <p role="alert">El directorio no devolvió una respuesta validada. No equivale a ausencia de empresas.</p> : null}
    {edited && search.q ? <p role="status">La consulta cambió. Busca de nuevo para ver candidatos de esta consulta; los resultados anteriores no se aplican.</p> : null}
    {!search.q && !error ? <EmptyState title="Selecciona una identidad, después revisa la capacidad" detail="No hay proveedor ni lista preseleccionados. La búsqueda por producto o servicio no está habilitada." /> : null}
    {result && search.candidate && !selected ? <CoverageNotice>La observación seleccionada ya no aparece entre los candidatos de esta búsqueda. Elige de nuevo; no se selecciona otra por nombre.</CoverageNotice> : null}
    {result ? <Panel title="Candidatos de identidad"><CompanyDiscoveryCoverage result={result} />
      {result.candidates.length ? <div className="entity-results">{result.candidates.map(candidate => <button type="button" key={candidate.candidate_id} className="entity-result" aria-pressed={candidate.candidate_id === selected?.candidate_id} onClick={() => choose(candidate)}><span><strong>{candidate.name}</strong><small>{candidate.identifier_scheme} {candidate.identifier_masked} · {candidate.source_ids.join(" · ")}</small></span><Badge tone="warning">Observación fuente</Badge></button>)}</div> : <EmptyState title="Sin candidatos en el alcance consultado" detail="No demuestra inexistencia ni falta de proveedores para el producto." />}
      {result.suggestions?.length ? <section><h3>Sugerencias de escritura, no identidades resueltas</h3>{result.suggestions.map(candidate => <button type="button" className="button button-secondary" key={candidate.candidate_id} onClick={() => { setQuery(candidate.name); setError(""); }}>{candidate.name} · preparar nueva búsqueda</button>)}</section> : null}
    </Panel> : null}
    {selected && search.q ? <Panel title="Identidad seleccionada para revisión" subtitle={`${selected.name} · ${selected.identifier_masked}`}>
      <p>Agrega identidades explícitas a una lista privada para revisar su capacidad y comparar cotizaciones.</p>
      <button type="button" className="button button-secondary" disabled={shortlist.length >= 10 || shortlist.some(c => c.candidate_id === selected.candidate_id)} onClick={() => setShortlist(items => [...items, selected])}>Añadir a la lista de proveedores</button>
      <ul><li>Capacidad de suministro: sin evidencia aportada.</li><li>Certificado y alcance: sin evidencia aportada.</li><li>Cotización, unidades y entrega: no disponibles.</li></ul>
      <Link className="button button-primary" to="/screening" search={supplierReviewSearch(search.q, selected)}>Revisar esta identidad seleccionada</Link>
      <details><summary>Identidad de la observación y revisiones</summary><p><code>{selected.candidate_id}</code></p>{selected.source_revision_ids.map(id => <p key={id}><code>{id}</code></p>)}</details>
    </Panel> : null}
    {shortlist.length ? <Panel title={`Lista seleccionada · ${shortlist.length}/10`}><div className="action-row">{shortlist.map(item => <button type="button" className="button button-secondary" key={item.candidate_id} onClick={() => setShortlist(items => items.filter(c => c.candidate_id !== item.candidate_id))}>{item.name} · quitar</button>)}</div><WorkflowWorkspace draft={{ kind: "shortlist", candidateIds: shortlist.map(c => c.candidate_id) }} /></Panel> : null}
  </>;
}
