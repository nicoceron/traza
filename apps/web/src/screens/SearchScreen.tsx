import { useState } from "react";
import { Link } from "@tanstack/react-router";
import { PageIntro, Panel } from "../components/ui";
import { PrivateWorkspaceAccess } from "../components/PrivateWorkspace";
import { groupLabels } from "../workspace-search";
import { searchGroupNote, searchRows } from "../workspace-search-results";
import { searchScopeNote, useWorkspaceSearch } from "../use-workspace-search";

export function SearchScreen() {
  const [query, setQuery] = useState("");
  const { result, state, retry } = useWorkspaceSearch(query);
  return <>
    <PageIntro eyebrow="Espacio de trabajo" title="Buscar" description="Encuentra empresas, territorios, preguntas soportadas, casos y fuentes. Cada grupo conserva su alcance y su acción." />
    <Panel title="Buscar por nombre, identificador o pregunta">
      <form className="case-search" role="search" onSubmit={event => { event.preventDefault(); retry(); }}>
        <label>Consulta<input type="search" value={query} onChange={event => setQuery(event.target.value)} minLength={2} maxLength={120} autoComplete="off" required aria-describedby="workspace-search-scope" /></label>
        <button className="button button-primary" disabled={state === "loading" || query.trim().length < 2}>Buscar</button>
      </form>
      <p id="workspace-search-scope" role="status" aria-live="polite">{searchScopeNote(query, state, result)}</p>
      <p className="search-page-limit">Hasta cinco coincidencias por grupo. Acota la consulta para encontrar otros resultados; los grupos no se ordenan entre sí.</p>
      {state === "failed" ? <button className="button button-secondary" onClick={retry}>Reintentar la búsqueda</button> : null}
    </Panel>
    {result ? <div className="search-page-groups" aria-label="Resultados por tipo">{result.groups.map(group => {
      const note = searchGroupNote(group);
      return <Panel key={group.kind} title={groupLabels[group.kind]}>
        {note ? <p className={group.status !== "ok" ? "search-page-warning" : "search-page-limit"}>{note}</p> : null}
        {group.items.length ? <ul className="search-page-results">{searchRows(group, result.query).map(row => <li key={row.key}><Link {...row.link}><strong>{row.title}</strong><span>{row.detail}</span></Link></li>)}</ul> : null}
      </Panel>;
    })}</div> : null}
    <details className="search-page-access"><summary>Acceso a casos de tu organización</summary><PrivateWorkspaceAccess /></details>
  </>;
}
