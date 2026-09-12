import { useEffect, useRef, useState } from "react";
import { Link } from "@tanstack/react-router";
import { discoverCompanies, type CompanyCandidate, type CompanyDiscovery } from "../components/CompanyDiscovery";
import { CompanyDiscoveryCoverage } from "../components/CompanyDiscoveryCoverage";
import { WorkflowWorkspace } from "../components/WorkflowWorkspace";
import { selectSupplierForReview } from "../supplier-handoff";
import { ScopeEpoch } from "../opportunities";
import { Badge, EmptyState, LoadingState, PageIntro, Panel } from "../components/ui";

export function SuppliersScreen() {
  const [shortlist, setShortlist] = useState<CompanyCandidate[]>([]);
  const [query, setQuery] = useState("");
  const [result, setResult] = useState<CompanyDiscovery | null>(null);
  const [selected, setSelected] = useState<CompanyCandidate | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const epoch = useRef(new ScopeEpoch());
  const controller = useRef<AbortController | null>(null);
  useEffect(() => () => { epoch.current.invalidate(); controller.current?.abort(); }, []);
  const edit = (value: string) => { epoch.current.invalidate(); controller.current?.abort(); setBusy(false); setQuery(value); setResult(null); setSelected(null); setError(""); };
  const run = async () => {
    const value = query.trim(); const ticket = epoch.current.invalidate(); controller.current?.abort(); setResult(null); setSelected(null); setError("");
    if (value.length < 3 || value.length > 120) { setError("Escribe una razón social o NIT de 3–120 caracteres."); return; }
    setBusy(true); controller.current = new AbortController();
    try {
      const next = await discoverCompanies(value, AbortSignal.any([controller.current.signal, AbortSignal.timeout(30_000)]));
      if (next.query !== value) throw new Error("DIRECTORY_SCOPE_MISMATCH");
      if (epoch.current.current(ticket)) setResult(next);
    } catch { if (epoch.current.current(ticket)) setError("El directorio no devolvió una respuesta validada. No equivale a ausencia de empresas."); }
    finally { if (epoch.current.current(ticket)) setBusy(false); }
  };
  return <>
    <PageIntro eyebrow="Compras · identidad de proveedores" title="Buscar proveedores" description="Consulta por razón social o NIT. El directorio identifica observaciones corporativas, no productos, capacidad de suministro ni certificaciones." />
    <Panel title="Nombre o NIT, no producto"><form className="case-search" onSubmit={event => { event.preventDefault(); void run(); }}><label>Razón social o NIT<input value={query} onChange={event => edit(event.target.value)} minLength={3} maxLength={120} autoComplete="off" required /></label><button className="button button-primary" disabled={busy}>Buscar empresas</button></form></Panel>
    {busy ? <LoadingState label="Consultando el directorio fuente…" /> : null}{error ? <p role="alert">{error}</p> : null}
    {!result && !busy && !error ? <EmptyState title="Selecciona una identidad, después revisa la capacidad" detail="No hay proveedor ni lista preseleccionados. La búsqueda por producto o servicio no está habilitada." /> : null}
    {result ? <Panel title="Candidatos de identidad"><CompanyDiscoveryCoverage result={result} />
      {result.candidates.length ? <div className="entity-results">{result.candidates.map(candidate => <button key={candidate.candidate_id} className="entity-result" aria-pressed={candidate.candidate_id === selected?.candidate_id} onClick={() => setSelected(candidate)}><span><strong>{candidate.name}</strong><small>{candidate.identifier_scheme} {candidate.identifier_masked} · {candidate.source_ids.join(" · ")}</small></span><Badge tone="warning">Observación fuente</Badge></button>)}</div> : <EmptyState title="Sin candidatos en el alcance consultado" detail="No demuestra inexistencia ni falta de proveedores para el producto." />}
      {result.suggestions?.length ? <section><h3>Sugerencias de escritura, no identidades resueltas</h3>{result.suggestions.map(candidate => <button className="button button-secondary" key={candidate.candidate_id} onClick={() => edit(candidate.name)}>{candidate.name} · preparar nueva búsqueda</button>)}</section> : null}
    </Panel> : null}
    {selected ? <Panel title="Identidad seleccionada para revisión" subtitle={`${selected.name} · ${selected.identifier_masked}`}>
      <p>Agrega identidades explícitas a una lista privada para revisar su capacidad y comparar cotizaciones.</p>
      <button className="button button-secondary" disabled={shortlist.length >= 10 || shortlist.some(c => c.candidate_id === selected.candidate_id)} onClick={() => setShortlist(items => [...items, selected])}>Añadir a la lista de proveedores</button>
      <ul><li>Capacidad de suministro: sin evidencia aportada.</li><li>Certificado y alcance: sin evidencia aportada.</li><li>Cotización, unidades y entrega: no disponibles.</li></ul>
      <Link className="button button-primary" to="/screening" search={{ q: selected.name, entity: undefined, candidate: selected.candidate_id, tab: "overview" }} onClick={() => selectSupplierForReview(selected)}>Revisar esta identidad seleccionada</Link>
      <details><summary>Identidad de la observación y revisiones</summary><p><code>{selected.candidate_id}</code></p>{selected.source_revision_ids.map(id => <p key={id}><code>{id}</code></p>)}</details>
    </Panel> : null}
    {shortlist.length ? <Panel title={`Lista seleccionada · ${shortlist.length}/10`}><div className="action-row">{shortlist.map(item => <button className="button button-secondary" key={item.candidate_id} onClick={() => setShortlist(items => items.filter(c => c.candidate_id !== item.candidate_id))}>{item.name} · quitar</button>)}</div><WorkflowWorkspace draft={{ kind: "shortlist", candidateIds: shortlist.map(c => c.candidate_id) }} /></Panel> : null}
  </>;
}
