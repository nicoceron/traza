import { useId, useLayoutEffect, useRef, useState } from "react";
import { Link } from "@tanstack/react-router";
import {
  catalogQuerySchema, publishedFamilies, publishedRecord, publishedRequestSchema,
  previewPublishedBrief, readPublishedCatalog, savePublishedBrief, validatePublishedBrief,
  type CatalogQuery, type PublishedBrief, type PublishedCatalog, type PublishedCell,
} from "../published-consumer";
import type { PublishedFamily } from "../published-families";
import { reconcileWork, workPending } from "../workflows";
import { PrivateWorkspaceAccess, usePrivateWorkspace } from "./PrivateWorkspace";
import { SurveyIndicatorTable } from "./SurveyExplorerIndicators";
import { SurveyMarketBrief } from "./SurveyMarketBrief";
import { Panel } from "./ui";

export function PublishedBriefDetails({ brief }: { brief: PublishedBrief }) {
  return <section>
    <h3>{brief.request.title}</h3>
    <p>{brief.request.question}</p>
    <p>Selección de {brief.snapshot.cells.length} celdas independientes. No constituye una comparación ni un total combinado.</p>
    <SurveyIndicatorTable rows={brief.snapshot.cells.map(publishedRecord)} numbered />
    <ul>{brief.limitations.map(item => <li key={item}>{item}</li>)}</ul>
    <details><summary>Revisiones y evidencia completa</summary>
      <p className="hash-text">Registro: {brief.snapshot.registry_revision}</p>
      {Object.entries(brief.snapshot.source_revisions).map(([name, sha]) => <p className="hash-text" key={name}>{name}: {sha}</p>)}
      <p className="hash-text">Vista revisada: {brief.sha256}</p>
    </details>
  </section>;
}

export function SavedPublishedBrief({ payload, tenant }: { payload: Record<string, unknown>; tenant: string }) {
  const key = JSON.stringify([tenant, payload]);
  const [state, setState] = useState<{ key: string; brief: PublishedBrief | null } | null>(null);
  useLayoutEffect(() => {
    let current = true;
    setState(null);
    void validatePublishedBrief(payload, { tenant, actor: String(payload.principal_id ?? "") })
      .then(brief => { if (current) setState({ key, brief }); })
      .catch(() => { if (current) setState({ key, brief: null }); });
    return () => { current = false; };
  }, [key, tenant]);
  if (state?.key !== key) return <p role="status">Verificando las celdas conservadas…</p>;
  return state.brief ? <PublishedBriefDetails brief={state.brief} />
    : <p role="alert">No fue posible verificar esta selección; no se muestran valores sustitutos.</p>;
}

export function PublishedConsumerPanel({ initialFamily }: { initialFamily?: PublishedFamily }) {
  const { session } = usePrivateWorkspace();
  return <Panel title="Preguntas publicadas sobre consumo y condiciones de vida"
    subtitle="Cultura, lectura, tiempo, gasto, vivienda, acceso digital, turismo y micronegocios; solo celdas materializadas y verificadas.">
    <p>Elige una familia y las observaciones que responden a tu pregunta. Cada celda conserva su propia población, dominio, periodo y denominador. Puedes guardar hasta 20 sin sumarlas ni presentarlas como comparables.</p>
    <PrivateWorkspaceAccess />
    {initialFamily ? <p role="status">Familia preseleccionada desde el resumen de respuestas: {initialFamily}. Revisa cada celda antes de guardarla.</p> : null}
    {session ? <Actions key={JSON.stringify([session.token, session.expiresAt, session.principal, initialFamily ?? null])}
      initialFamily={initialFamily} token={session.token} tenant={session.principal.tenant_id!} actor={session.principal.principal_id}
      allowed={["case:create", "entity:read"].every(permission => session.principal.permissions.includes(permission) || session.principal.permissions.includes("*"))} /> : null}
    <details><summary>Consultar el informe digital anterior</summary><SurveyMarketBrief /></details>
  </Panel>;
}

function Actions({ initialFamily, token, tenant, actor, allowed }: { initialFamily: PublishedFamily | undefined; token: string; tenant: string; actor: string; allowed: boolean }) {
  const filterId = useId();
  const [family, setFamily] = useState<string>(initialFamily ?? "");
  const [draft, setDraft] = useState("");
  // A route-selected family only opens its bounded catalog read; selection and saving stay explicit.
  const [query, setQuery] = useState<CatalogQuery | null>(() => initialFamily ? catalogQuerySchema.parse({ family: initialFamily }) : null);
  const [catalog, setCatalog] = useState<{ key: string; data: PublishedCatalog } | null>(null);
  const [loading, setLoading] = useState(false);
  const [retry, setRetry] = useState(0);
  const [basket, setBasket] = useState<{ revision: string; cells: PublishedCell[] } | null>(null);
  const [title, setTitle] = useState("");
  const [question, setQuestion] = useState("");
  const [preview, setPreview] = useState<{ key: string; brief: PublishedBrief } | null>(null);
  const [saved, setSaved] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const epoch = useRef(0);
  const locked = useRef(false);
  const requestRef = useRef("");
  const scope = { tenant, actor };
  const queryKey = JSON.stringify(query);
  const parsed = publishedRequestSchema.safeParse({ title: title.trim(), question: question.trim(), registry_revision: basket?.revision, cells: basket?.cells.map(cell => cell.selection) ?? [] });
  const request = parsed.success ? parsed.data : null;
  const requestKey = JSON.stringify(request);
  requestRef.current = requestKey;
  useLayoutEffect(() => {
    locked.current = false;
    return () => { epoch.current += 1; };
  }, []);
  useLayoutEffect(() => {
    let current = true;
    setCatalog(null);
    setPreview(null);
    setError("");
    if (!query || !allowed) { setLoading(false); return; }
    setLoading(true);
    void readPublishedCatalog(token, query, () => current).then(data => {
      if (!current) return;
      setCatalog({ key: queryKey, data });
      setBasket(previous => previous && previous.revision !== data.registry_revision ? null : previous);
    }).catch(() => {
      if (!current) return;
      setBasket(null);
      setError("No fue posible verificar el catálogo con el acceso y la fuente actuales. No se conservan cifras sustitutas.");
    }).finally(() => { if (current) setLoading(false); });
    return () => { current = false; };
  }, [queryKey, token, allowed, retry]);
  const data = catalog?.key === queryKey && !loading ? catalog.data : null;
  const reviewed = preview?.key === requestKey ? preview.brief : null;
  const selectedQuestion = data?.questions.find(item => item.id === query?.question_id);
  const selectedCohort = data?.cohorts.find(item => item.id === query?.cohort_id);

  function filter(update: Partial<CatalogQuery>) {
    if (query) setQuery({ ...query, ...update, offset: update.offset ?? 0 });
    setSaved("");
  }
  function select(cell: PublishedCell, checked: boolean) {
    if (busy || loading || !data) return;
    setError(""); setSaved(""); setPreview(null);
    setBasket(previous => {
      const cells = previous?.revision === data.registry_revision ? previous.cells : [];
      const without = cells.filter(value => value.selection.indicator_id !== cell.selection.indicator_id);
      if (checked && without.length >= 20) {
        setError("El máximo es 20 celdas. Retira una antes de añadir otra.");
        return previous;
      }
      return { revision: data.registry_revision, cells: checked ? [...without, cell] : without };
    });
  }
  async function run(action: (current: () => boolean) => Promise<void>, bound = true) {
    if (locked.current) return;
    locked.current = true; setBusy(true); setError(""); setSaved(""); setPreview(null);
    const generation = epoch.current;
    const current = () => generation === epoch.current && (!bound || requestRef.current === requestKey);
    try { await action(current); }
    catch { if (current()) setError("No se pudo verificar la operación. Conserva y reconcilia cualquier guardado pendiente antes de comenzar otro."); }
    finally { if (generation === epoch.current) { locked.current = false; setBusy(false); } }
  }

  return <>
    {!allowed ? <p>Tu acceso actual no permite preparar y guardar informes de consumo.</p> : null}
    <fieldset className="published-consumer-filters" disabled={!allowed || busy}>
      <legend>Buscar preguntas y poblaciones publicadas</legend>
      <label>Familia<select value={family} onChange={event => {
        setFamily(event.target.value); setDraft(""); setSaved("");
        setQuery(event.target.value ? catalogQuerySchema.parse({ family: event.target.value }) : null);
      }}><option value="">Selecciona una familia</option>{publishedFamilies.map(name => <option key={name}>{name}</option>)}</select></label>
      {query ? <>
        <form onSubmit={event => { event.preventDefault(); filter({ query: draft.trim(), question_id: null, period: null, domain_id: null, cohort_id: null }); }}>
          <label>Pregunta, actividad o población<input value={draft} maxLength={120} onChange={event => setDraft(event.target.value)} /></label>
          <button className="button button-secondary">Buscar celdas publicadas</button>
        </form>
        {data ? <div className="decision-controls">
          <label>Pregunta del anexo<select value={query.question_id ?? ""} aria-describedby={selectedQuestion ? `${filterId}-question` : undefined} onChange={event => filter({ question_id: event.target.value || null, period: null, domain_id: null, cohort_id: null })}>
            <option value="">Todas las preguntas publicadas coincidentes</option>{data.questions.map(item => <option key={item.id} value={item.id}>{item.label} ({item.count})</option>)}
          </select></label>
          <label>Periodo<select value={query.period ?? ""} onChange={event => filter({ period: event.target.value || null, domain_id: null, cohort_id: null })}>
            <option value="">Todos los periodos publicados coincidentes</option>{data.periods.map(item => <option key={item.id} value={item.id}>{item.label}</option>)}
          </select></label>
          <label>Dominio<select value={query.domain_id ?? ""} onChange={event => filter({ domain_id: event.target.value || null, cohort_id: null })}>
            <option value="">Todos los dominios publicados coincidentes</option>{data.domains.map(item => <option key={item.id} value={item.id}>{item.label}</option>)}
          </select></label>
          <label>Población, cohorte y medida<select value={query.cohort_id ?? ""} aria-describedby={selectedCohort ? `${filterId}-cohort` : undefined} onChange={event => filter({ cohort_id: event.target.value || null })}>
            <option value="">Todas las cohortes publicadas coincidentes</option>{data.cohorts.map(item => <option key={item.id} value={item.id}>{item.label}</option>)}
          </select></label>
        </div> : null}
        {selectedQuestion ? <p className="published-consumer-filter-context" id={`${filterId}-question`}><strong>Pregunta seleccionada: </strong>{selectedQuestion.label}</p> : null}
        {selectedCohort ? <p className="published-consumer-filter-context" id={`${filterId}-cohort`}><strong>Población, cohorte y medida seleccionadas: </strong>{selectedCohort.label}</p> : null}
      </> : null}
    </fieldset>
    {loading ? <p role="status">Verificando preguntas y celdas publicadas…</p> : null}
    {data ? <>
      <p>{data.total} celdas coincidentes. La cobertura de la familia es {data.families.find(item => item.family === family)?.count ?? 0} celdas, no preguntas únicas ni personas.</p>
      {data.status === "not_materialized" ? <p>No hay celdas materializadas para esta familia. Los metadatos no producen estimaciones.</p>
        : data.status === "no_matching_estimates" ? <p>No hay estimaciones para esta combinación. Cambia los filtros; no se extrapolan otras poblaciones.</p>
        : <fieldset disabled={busy}><SurveyIndicatorTable rows={data.items.map(publishedRecord)}
          selected={new Set(basket?.cells.map(cell => cell.selection.indicator_id))}
          onSelect={(row, index, checked) => {
            const cell = data.items[index];
            if (!cell || cell.selection.indicator_id !== row.indicator_id) return;
            select(cell, checked);
          }} /></fieldset>}
      <div className="pagination-controls">
        <button disabled={busy || !query?.offset} onClick={() => filter({ offset: Math.max(0, (query?.offset ?? 0) - 25) })}>Celdas anteriores</button>
        <span>{query ? query.offset + data.items.length : 0} de {data.total}</span>
        <button disabled={busy || !query || query.offset + query.limit >= data.total} onClick={() => query && filter({ offset: query.offset + query.limit })}>Más celdas</button>
      </div>
    </> : null}
    {basket?.cells.length ? <>
      <h3>Celdas seleccionadas · {basket.cells.length} de 20</h3>
      <p>La selección conserva grupos independientes, incluso si sus etiquetas parecen similares.</p>
      <SurveyIndicatorTable rows={basket.cells.map(publishedRecord)} numbered />
      <div className="action-row">{basket.cells.map((cell, index) => <button key={cell.selection.indicator_id} disabled={busy} onClick={() => {
        setBasket(previous => previous && ({ ...previous, cells: previous.cells.filter(item => item.selection.indicator_id !== cell.selection.indicator_id) }));
        setPreview(null); setSaved("");
      }}>Retirar celda {index + 1} · {publishedRecord(cell).family} · {publishedRecord(cell).population}</button>)}</div>
      <fieldset disabled={busy}>
        <label>Título del caso<input value={title} maxLength={200} onChange={event => { setTitle(event.target.value); setSaved(""); }} /></label>
        <label>Pregunta de tu análisis<textarea value={question} maxLength={1000} onChange={event => { setQuestion(event.target.value); setSaved(""); }} /></label>
      </fieldset>
      <button className="button button-primary" disabled={!request || busy || loading || !allowed || !!workPending(scope)} onClick={() => request && void run(async current => {
        const brief = await previewPublishedBrief(token, scope, request, current);
        if (current()) setPreview({ key: requestKey, brief });
      })}>Revisar selección exacta</button>
    </> : null}
    {reviewed ? <>
      <PublishedBriefDetails brief={reviewed} />
      <button className="button button-primary" disabled={busy || !allowed} onClick={() => void run(async current => {
        const work = await savePublishedBrief(token, scope, reviewed, current);
        if (current()) setSaved(work.case_id);
      })}>Guardar selección en un caso</button>
    </> : null}
    {workPending(scope) ? <p>Hay un guardado sin confirmar. <button disabled={busy} onClick={() => void run(async current => {
      const work = await reconcileWork(token, scope, current);
      if (current()) setSaved(work.case_id);
    }, false)}>Reconciliar guardado pendiente</button></p> : null}
    {saved ? <p role="status">Caso guardado y lectura verificada. <Link to="/cases/$caseId" params={{ caseId: saved }}>Abrir caso y preparar informe</Link></p> : null}
    {error ? <p role="alert">{error} <button disabled={busy || loading || !query} onClick={() => setRetry(value => value + 1)}>Reintentar catálogo</button></p> : null}
  </>;
}
