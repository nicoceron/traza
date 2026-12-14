import { useSubscription } from "./Subscription";
import { useEffect, useRef, useState } from "react";
import { Link, useNavigate } from "@tanstack/react-router";
import { caseLink, defaultLibraryFilters, dispositions, libraryFiltersSchema, readLibrary, type LibraryFilters, type LibraryItem, type LibraryPage } from "../case-library";
import { caseIdPattern } from "../case-links";
import { draftLabel, listDrafts, prepareDraftCommand, sendDraftCommand, type DraftSummary } from "../drafts";
import { kindLabels, labels } from "../workflows";
import { usePrivateWorkspace } from "./PrivateWorkspace";
import { Badge, EmptyState, Panel } from "./ui";
import { CaseAssignmentPanel } from "./CaseAssignmentPanel";

const decisionLabels: Record<string, string> = { pending: "Pendiente", needs_information: "Requiere información", conditionally_approved: "Aprobado con condiciones", approved: "Aprobado bajo política", declined: "Declinado", expired: "Vencido" };
const failures: Record<string, string> = {
  REVIEW_QUEUE_INDEX_PENDING: "La biblioteca completa todavía se está indexando. Se mostrará cuando termine la indexación verificada; no se muestran resultados parciales.",
  CASE_LIBRARY_CURSOR_INVALID: "La página consultada venció o cambió el alcance. Consulta de nuevo desde el inicio.",
  CURSOR_SCOPE_MISMATCH: "La página pertenece a otros filtros. Consulta de nuevo desde el inicio.",
  CASE_LIBRARY_QUERY_INVALID: "Revisa los filtros: el rango de fechas o una combinación no es válida.",
};
const when = (value: string) => new Date(value).toLocaleString("es-CO", { dateStyle: "medium", timeStyle: "short" });

/** S27: server-filtered complete library with a snapshot-bound cursor and no private query in the URL. */
export function CaseLibrary() {
  const { session } = usePrivateWorkspace();
  if (!session) return null;
  return <CaseLibraryContent key={JSON.stringify([session.principal.tenant_id, session.principal.principal_id, session.token, session.expiresAt])} />;
}
function CaseLibraryContent() {
  const { session, canEdit } = useSubscription();
  const navigate = useNavigate();
  const principal = session?.principal.principal_id ?? "", tenant = session?.principal.tenant_id ?? "";
  const [filters, setFilters] = useState<LibraryFilters>({ ...defaultLibraryFilters });
  const [applied, setApplied] = useState<LibraryFilters>({ ...defaultLibraryFilters });
  const [page, setPage] = useState<LibraryPage | null>(null);
  const [cursors, setCursors] = useState<(string | null)[]>([null]);
  const [busy, setBusy] = useState(false), [error, setError] = useState(""), [openId, setOpenId] = useState("");
  const [selected, setSelected] = useState<string[]>([]);
  const epoch = useRef(0);
  const load = async (selected: LibraryFilters, history: (string | null)[]) => {
    if (!session) return;
    const valid = libraryFiltersSchema.safeParse(selected);
    if (!valid.success) { setError(failures.CASE_LIBRARY_QUERY_INVALID!); return; }
    const attempt = ++epoch.current; setBusy(true); setError(""); setSelected([]);
    try {
      const result = await readLibrary(session.token, selected, history.at(-1) ?? null);
      if (attempt === epoch.current) { setPage(result); setApplied(selected); setCursors(history); }
    } catch (failure) {
      if (attempt === epoch.current) { const code = failure instanceof Error ? failure.message : ""; setError(failures[code] ?? "No se pudo consultar la biblioteca. Un error no significa que no existan casos."); }
    } finally { if (attempt === epoch.current) setBusy(false); }
  };
  useEffect(() => { epoch.current++; setPage(null); setCursors([null]); setFilters({ ...defaultLibraryFilters }); setApplied({ ...defaultLibraryFilters }); setError(""); if (session) void load({ ...defaultLibraryFilters }, [null]); return () => { epoch.current++; }; }, [principal, tenant]); // Reload per actor.
  if (!session) return null;
  const dirty = JSON.stringify(filters) !== JSON.stringify(applied);
  const set = <K extends keyof LibraryFilters>(key: K, value: LibraryFilters[K]) => setFilters(prior => ({ ...prior, [key]: value }));
  const quick = (value: Partial<LibraryFilters>) => { const next = { ...defaultLibraryFilters, ...value }; setFilters(next); void load(next, [null]); };
  const unfiltered = JSON.stringify(applied) === JSON.stringify(defaultLibraryFilters);
  return <Panel title="Biblioteca de casos" subtitle="Todos los casos que tu acceso permite consultar, filtrados y ordenados en el servidor antes de paginar.">
    <div className="action-row" role="group" aria-label="Consultas rápidas">
      <button type="button" className="button button-secondary" disabled={busy} onClick={() => quick({ assignee: principal })}>Con tareas asignadas a mí</button>
      <button type="button" className="button button-secondary" disabled={busy} onClick={() => quick({ owner: principal })}>A mi cargo</button>
      <button type="button" className="button button-secondary" disabled={busy} onClick={() => quick({ freshness: "missing" })}>Falta evidencia obligatoria</button>
      <button type="button" className="button button-secondary" disabled={busy} onClick={() => quick({})}>Toda la biblioteca</button>
    </div>
    <form className="library-filters" onSubmit={event => { event.preventDefault(); void load({ ...filters }, [null]); }}>
      <label>Asunto o sujeto<input value={filters.query} maxLength={120} onChange={event => set("query", event.target.value)} placeholder="Título o razón social seleccionada" /></label>
      <label>Tipo<select value={filters.kind} onChange={event => set("kind", event.target.value as LibraryFilters["kind"])}><option value="">Todos</option>{Object.entries(kindLabels).map(([key, label]) => <option key={key} value={key}>{label}</option>)}<option value="case">Caso sin flujo de trabajo</option></select></label>
      <label>Responsable<input value={filters.owner} maxLength={160} onChange={event => set("owner", event.target.value.trim())} placeholder="Identificador exacto" /></label>
      <label>Tarea asignada a<input value={filters.assignee} maxLength={160} onChange={event => set("assignee", event.target.value.trim())} placeholder="Identificador exacto" /></label>
      <label>Decisión registrada por<input value={filters.reviewer} maxLength={160} onChange={event => set("reviewer", event.target.value.trim())} placeholder="Identificador exacto" /></label>
      <label>Revisión de verificaciones<select value={filters.review} onChange={event => set("review", event.target.value as LibraryFilters["review"])}><option value="">Cualquier estado</option><option value="unreviewed">Con verificaciones sin revisar</option><option value="escalated">Con verificaciones escaladas</option><option value="needs_information">Con verificaciones que requieren información</option><option value="complete">Todas las verificaciones revisadas</option></select></label>
      <label>Decisión de negocio<select value={filters.disposition} onChange={event => set("disposition", event.target.value as LibraryFilters["disposition"])}><option value="">Todas</option>{dispositions.map(value => <option key={value} value={value}>{decisionLabels[value]}</option>)}</select></label>
      <label>Evidencia obligatoria<select value={filters.freshness} onChange={event => set("freshness", event.target.value as LibraryFilters["freshness"])}><option value="all">Cualquier estado</option><option value="missing">Falta evidencia</option><option value="stale">Evidencia vencida</option><option value="current">Sin faltantes ni vencimientos detectados</option></select></label>
      <label>Actualizado desde<input type="date" value={filters.updated_from} onChange={event => set("updated_from", event.target.value)} /></label>
      <label>Actualizado hasta<input type="date" value={filters.updated_to} onChange={event => set("updated_to", event.target.value)} /></label>
      <div className="library-filter-actions"><button className="button button-primary" disabled={busy}>Consultar desde el inicio</button><button type="button" className="button button-secondary" disabled={busy} onClick={() => quick({})}>Limpiar filtros</button></div>
    </form>
    <p className="muted">Los filtros de responsable, asignación, decisión y evidencia se aplican a casos con flujo de trabajo; los filtros no se guardan en la dirección para no compartir texto privado.</p>
    {dirty ? <p role="status">Los filtros cambiaron. Consulta desde el inicio para ver los casos correspondientes.</p> : null}
    {busy ? <p role="status">Consultando la biblioteca…</p> : null}
    {error ? <p role="alert" className="work-message work-error">{error}</p> : null}
    {page && !dirty ? page.items.length ? <>
      <p>Casos en esta página: {page.items.length} · corte {when(page.as_of)} · el recuento de la página no es un total de la organización.</p>
      <LibraryTable items={page.items} principal={principal} selected={selected} disabled={busy || !canEdit} toggle={id => setSelected(prior => prior.includes(id) ? prior.filter(value => value !== id) : [...prior, id])} />
      <div className="action-row"><button type="button" className="button button-secondary" disabled={busy || cursors.length < 2} onClick={() => void load(applied, cursors.slice(0, -1))}>Página anterior</button><button type="button" className="button button-secondary" disabled={busy || !page.next_cursor} onClick={() => void load(applied, [...cursors, page.next_cursor])}>Página siguiente</button></div>
    </> : unfiltered ? <EmptyState title="Tu espacio aún no tiene casos" detail="Crea el primero desde Encontrar clientes, Buscar proveedores o Revisar relación. No se agregan ejemplos." /> : <EmptyState title="Ningún caso coincide con estos filtros" detail="Amplía el rango o limpia los filtros; la consulta cubre toda la biblioteca autorizada." /> : null}
    {canEdit && (session.principal.permissions.includes("*") || session.principal.permissions.includes("case:write")) ? <CaseAssignmentPanel scope={{ tenant, actor: principal, token: session.token, session: session.expiresAt }} items={!dirty && !busy ? (page?.items ?? []).filter(item => selected.includes(item.case_id) && item.revision !== null && item.work_sha256 !== null).map(item => ({ case_id: item.case_id, revision: item.revision!, sha256: item.work_sha256! })).sort((a, b) => a.case_id < b.case_id ? -1 : a.case_id > b.case_id ? 1 : 0) : []} onCommitted={() => void load(applied, [null])} /> : null}
    <form className="case-search" onSubmit={event => { event.preventDefault(); const value = openId.trim(); if (caseIdPattern.test(value)) void navigate({ to: "/cases/$caseId", params: { caseId: value } }); else setError("El identificador del caso no es válido."); }}><label>Abrir caso por identificador<input value={openId} maxLength={160} onChange={event => setOpenId(event.target.value)} /></label><button className="button button-secondary">Abrir</button></form>
  </Panel>;
}

function LibraryTable({ items, principal, selected, disabled, toggle }: { items: LibraryItem[]; principal: string; selected: string[]; disabled: boolean; toggle: (id: string) => void }) {
  return <div className="table-scroll library-table" role="region" aria-label="Casos de esta página" tabIndex={0}>
    <table className="data-table">
      <thead><tr><th scope="col">Seleccionar</th><th scope="col">Caso</th><th scope="col">Tipo y estado</th><th scope="col">Responsable</th><th scope="col">Decisión</th><th scope="col">Evidencia obligatoria</th><th scope="col">Tareas</th><th scope="col">Actualizado</th></tr></thead>
      <tbody>{items.map(item => <tr key={item.case_id}>
        <td><input type="checkbox" aria-label={`Seleccionar ${item.title}`} disabled={disabled || item.kind === "case"} checked={selected.includes(item.case_id)} onChange={() => toggle(item.case_id)} />{item.kind === "case" ? <small>Sin flujo; no admite asignación conjunta</small> : null}</td>
        <th scope="row"><Link {...caseLink(item)}>{item.title}</Link>{item.subjects.length ? <small>{item.subjects.join(" · ")}{item.subject_count > item.subjects.length ? ` · y ${item.subject_count - item.subjects.length} más` : ""}</small> : null}</th>
        <td>{item.kind === "case" ? item.has_opportunity_evidence ? "Evidencia de oportunidad sin calificación" : "Caso sin flujo de trabajo" : kindLabels[item.kind]}<small>{labels[item.status] ?? item.status}{item.revision ? ` · revisión ${item.revision}` : ""}</small></td>
        <td>{item.owner ? <>{item.owner}{item.owner === principal ? <Badge tone="info">A tu cargo</Badge> : null}</> : "Sin dato"}</td>
        <td>{item.disposition ? decisionLabels[item.disposition] : "Sin dato"}{item.decided_by ? <small>Registrada por {item.decided_by}</small> : null}{item.unreviewed_checks ? <small>{item.unreviewed_checks} verificaciones sin revisar</small> : null}{item.candidate_findings ? <small>{item.candidate_findings} coincidencias candidatas</small> : null}</td>
        <td>{item.kind === "case" ? "No aplica" : item.missing_required || item.stale_required ? <Badge tone="warning">{[item.missing_required ? `${item.missing_required} faltantes` : "", item.stale_required ? `${item.stale_required} vencidas` : ""].filter(Boolean).join(" · ")}</Badge> : "Sin faltantes detectados"}</td>
        <td>{item.open_tasks ? `${item.open_tasks} abiertas` : "Ninguna abierta"}{item.assigned_to_me ? <Badge tone="info">Asignada a ti</Badge> : null}</td>
        <td>{when(item.updated_at)}</td>
      </tr>)}</tbody>
    </table>
  </div>;
}

/** The actor's own recoverable drafts; discarding is explicit and version-bound. */
export function DraftList({ limit = 20, compact = false }: { limit?: number; compact?: boolean }) {
  const { session, canEdit } = useSubscription();
  const [items, setItems] = useState<DraftSummary[] | null>(null), [error, setError] = useState(""), [busy, setBusy] = useState(false), [attempt, setAttempt] = useState(0);
  const actor = session?.principal.principal_id ?? "", tenant = session?.principal.tenant_id ?? "";
  useEffect(() => {
    let active = true; setItems(null); setError("");
    if (session) void listDrafts(session.token, null, limit).then(page => { if (active) setItems(page.items); }).catch(() => { if (active) setError("No se pudieron consultar tus borradores. Esto no significa que no existan."); });
    return () => { active = false; };
  }, [actor, tenant, limit, attempt]); // Reload per actor or retry.
  if (!session) return null;
  const discard = async (item: DraftSummary) => {
    setBusy(true); setError("");
    try { await sendDraftCommand(session.token, { tenant, actor }, await prepareDraftCommand(item.draft_id, { action: "discard", body: { expected_version: item.version } }, null), () => {}); setItems(prior => prior?.filter(value => value.draft_id !== item.draft_id) ?? null); }
    catch (failure) { setError(failure instanceof Error && failure.message === "DRAFT_VERSION_CONFLICT" ? "El borrador cambió en otra ventana; ábrelo para revisarlo antes de descartarlo." : "No se confirmó el descarte. Vuelve a intentarlo."); }
    finally { setBusy(false); }
  };
  return <section className="stack" aria-label="Borradores recuperables">
    {error ? <p role="alert">{error} <button type="button" className="button button-secondary" onClick={() => setAttempt(value => value + 1)}>Reintentar</button></p> : null}
    {items === null && !error ? <p role="status">Consultando borradores…</p> : null}
    {items?.length === 0 ? <p>{compact ? "No tienes borradores pendientes." : "No tienes borradores recuperables. Se guardan automáticamente mientras editas un caso y vencen a los 7 días."}</p> : null}
    {items?.length ? <ul className="draft-list">{items.map(item => <li key={item.draft_id}>
      <Link to="/drafts/$draftId" params={{ draftId: item.draft_id }}><strong>{item.label || draftLabel(item.target)}</strong></Link>
      <small>{draftLabel(item.target)} · guardado {when(item.updated_at)} · vence {when(item.expires_at)}</small>
      {!compact && canEdit ? <button type="button" className="button button-secondary" disabled={busy} onClick={() => void discard(item)}>Descartar</button> : null}
    </li>)}</ul> : null}
  </section>;
}
