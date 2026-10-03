import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { Link, useBlocker } from "@tanstack/react-router";
import { listExtractions, type ExtractionView } from "../documents";
import { type Work } from "../workflows";
import { type Endpoint, type RelationshipAssertion, type RelationshipView } from "../relationship-schema";
import {
  readRelationships, recordRelationship, relationshipDateLabels, relationshipDocument,
  relationshipReviewLabels, relationshipStateLabels, relationLabels, reviewRelationship,
} from "../relationship-assertions";
import { Panel } from "./ui";
import { WorkField } from "./WorkFields";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogTitle } from "./ui/dialog";

type Current = () => boolean;
type Props = {
  work: Work; token: string; tenant: string; actor: string;
  disabled: boolean; pending: boolean; canWrite: boolean; canReview: boolean;
  operate: (action: (current: Current) => Promise<void>) => Promise<void>;
  onSaved: (work: Work) => void;
  onDraftChange: (dirty: boolean) => void;
};
const kinds = { company: "Empresa declarada", site: "Sede declarada", project: "Proyecto declarado", brand: "Marca declarada" };
const targets = { supplies_to: "company", operates_at: "site", participates_in: "project", uses_brand: "brand" } as const;

/** All representations use exactly the same finite, filtered assertion set. */
export function RelationshipViews({ rows, view, selected, select }: {
  rows: RelationshipAssertion[]; view: RelationshipView;
  selected: string; select: (id: string) => void;
}) {
  const label = (row: RelationshipAssertion, side: "source" | "target") => {
    const item = view.items.find(value => value.assertion_id === row.assertion_id);
    return item?.[side === "source" ? "source_label" : "target_label"] ?? `${side === "source" ? "Origen" : "Destino"} · referencia documental no disponible`;
  };
  const timeline = [...rows].sort((a, b) => (a.terms.valid_from ?? "9999").localeCompare(b.terms.valid_from ?? "9999") || a.assertion_id.localeCompare(b.assertion_id));
  return <>
    <div className="table-scroll" role="region" aria-label="Tabla de relaciones privadas" tabIndex={0}><table className="data-table">
      <caption>Relaciones privadas: {rows.length} afirmaciones del filtro</caption>
      <thead><tr><th>Origen → destino</th><th>Tipo</th><th>Fechas declaradas</th><th>Revisión</th></tr></thead>
      <tbody>{rows.map(row => <tr key={row.assertion_id} data-selected={selected === row.assertion_id}>
        <th scope="row"><button type="button" className="table-action" aria-pressed={selected === row.assertion_id}
          onClick={() => select(row.assertion_id)}>{label(row, "source")} → {label(row, "target")}</button></th>
        <td>{relationLabels[row.terms.relation]}</td>
        <td>{row.terms.valid_from ?? "Inicio desconocido"} — {row.terms.valid_to ?? "Fin desconocido"}</td>
        <td>{relationshipReviewLabels[row.review]}</td>
      </tr>)}</tbody>
    </table></div>
    <details><summary>Grafo dirigido equivalente · {rows.length} aristas</summary>
      <p>Cada fila dibuja su propio par. Nombres iguales no fusionan entidades; ninguna arista implica una relación transitiva.</p>
      <svg viewBox={`0 0 480 ${Math.max(70, rows.length * 72)}`} width="100%" role="group" aria-label="Grafo de afirmaciones privadas">
        {rows.map((row, index) => <g key={row.assertion_id} role="button" tabIndex={0}
          aria-label={`${label(row, "source")} ${relationLabels[row.terms.relation]} ${label(row, "target")} · ${relationshipReviewLabels[row.review]}`}
          aria-pressed={selected === row.assertion_id} onClick={() => select(row.assertion_id)}
          onKeyDown={event => { if (event.key === "Enter" || event.key === " ") { event.preventDefault(); select(row.assertion_id); } }}>
          <rect x="1" y={index * 72 + 1} width="478" height="67" rx="8" fill="transparent" stroke="currentColor" strokeWidth={selected === row.assertion_id ? 3 : 1} />
          <circle cx="30" cy={index * 72 + 25} r="7" fill="currentColor" />
          <path d={`M40 ${index * 72 + 25} H438 l-7 -5 m7 5 l-7 5`} fill="none" stroke="currentColor" />
          <circle cx="450" cy={index * 72 + 25} r="7" fill="currentColor" />
          <text x="15" y={index * 72 + 57} fill="currentColor" fontSize="12">{index + 1}. {relationLabels[row.terms.relation]} · {relationshipReviewLabels[row.review]}</text>
        </g>)}
      </svg>
    </details>
    <details><summary>Cronología equivalente</summary><ol>{timeline.map(row => <li key={row.assertion_id}>
      <button type="button" className="table-action" aria-pressed={selected === row.assertion_id}
        onClick={() => select(row.assertion_id)}>{row.terms.valid_from ?? "Inicio desconocido"}: {label(row, "source")} → {label(row, "target")}</button>
      <span> · registrado {row.updated_at} · {relationshipReviewLabels[row.review]}</span>
    </li>)}</ol></details>
  </>;
}

export function PrivateRelationships({ work, token, tenant, actor, disabled, pending, canWrite, canReview, operate, onSaved, onDraftChange }: Props) {
  const records = work.content.relationship_assertions ?? [];
  const lifetime = useRef(0);
  const [view, setView] = useState<RelationshipView | null>(null);
  const [error, setError] = useState("");
  const [retry, setRetry] = useState(0);
  const [filter, setFilter] = useState("all");
  const [selected, setSelected] = useState("");
  const [extracts, setExtracts] = useState<ExtractionView[] | null>(null);
  const [newId] = useState(() => crypto.randomUUID());
  const resend = useRef<((current: Current) => Promise<Work>) | null>(null);
  const [editing, setEditing] = useState("new");
  const [relation, setRelation] = useState<keyof typeof relationLabels>("operates_at");
  const [source, setSource] = useState("");
  const [target, setTarget] = useState("");
  const [support, setSupport] = useState<string[]>([]);
  const [asOf, setAsOf] = useState(work.content.scope.as_of);
  const [start, setStart] = useState("");
  const [end, setEnd] = useState("");
  const [reason, setReason] = useState("");
  const [review, setReview] = useState<"accepted" | "rejected" | "disputed" | "withdrawn">(canReview ? "accepted" : "withdrawn");
  const [reviewReason, setReviewReason] = useState("");
  const localLock = useRef(false);
  const draftChanged = Boolean(source || target || support.length || reason || reviewReason || start || end || asOf !== work.content.scope.as_of);
  const blocker = useBlocker({
    shouldBlockFn: () => draftChanged || pending || localLock.current,
    enableBeforeUnload: () => draftChanged || pending || localLock.current,
    withResolver: true,
  });
  useLayoutEffect(() => { onDraftChange(draftChanged); }, [onDraftChange, draftChanged]);
  useLayoutEffect(() => () => onDraftChange(false), [onDraftChange]);
  const discardDraft = () => {
    setSource(""); setTarget(""); setSupport([]); setReason(""); setReviewReason("");
    setStart(""); setEnd(""); setAsOf(work.content.scope.as_of);
    onDraftChange(false);
  };
  useLayoutEffect(() => { lifetime.current += 1; return () => { lifetime.current += 1; }; }, []);
  useEffect(() => {
    let active = true;
    const epoch = lifetime.current;
    const current = () => active && epoch === lifetime.current;
    setView(null); setError(""); setSelected("");
    void readRelationships(token, work, current).then(value => { if (current()) setView(value); })
      .catch(error => { if (current()) { setView(null); setExtracts(null); setError(error instanceof Error ? error.message : "RELATIONSHIP_READ_FAILED"); } });
    return () => { active = false; };
  }, [token, work, retry]);
  const run = (action: (current: Current) => Promise<void>) => {
    if (disabled || localLock.current) return;
    localLock.current = true;
    const epoch = lifetime.current;
    void operate(async parentCurrent => {
      const current = () => epoch === lifetime.current && parentCurrent();
      try { if (current()) await action(current); }
      finally { if (epoch === lifetime.current) localLock.current = false; }
    }).finally(() => { if (epoch === lifetime.current) localLock.current = false; });
  };
  const commit = async (action: (current: Current) => Promise<Work>, current: Current) => {
    setView(null);
    setExtracts(null);
    setError("");
    try {
      saved(await action(current), current);
    } catch (error) {
      if (current()) setError(error instanceof Error ? error.message : "RELATIONSHIP_SAVE_UNCERTAIN");
      throw error;
    }
  };
  const saved = (next: Work, current: Current) => { if (current()) { resend.current = null; setView(null); setExtracts(null); onDraftChange(false); onSaved(next); } };
  const rows = records.filter(item => filter === "all" || item.review === filter);
  const chosen = rows.find(item => item.assertion_id === selected);
  const interpretation = chosen && view?.items.find(item => item.assertion_id === chosen.assertion_id);
  const directory = work.evidence.filter(item => item.kind === "directory" && item.complete);
  const docOptions = (extracts ?? []).filter(item => item.value !== null && item.quote?.includes(item.value) && !["rejected", "needs_information"].includes(item.extraction.review));
  const selectedExtract = (id: string) => {
    const item = docOptions.find(item => item.extraction.extraction_id === id);
    if (!item) throw new Error("RELATIONSHIP_ENDPOINT_TEXT_REQUIRED");
    return item;
  };
  const endpoint = async (value: string, kind: "company" | "site" | "project" | "brand", current: Current): Promise<Endpoint> => {
    if (value.startsWith("dir:")) {
      const item = directory.find(item => item.evidence_id === value.slice(4));
      if (!item || kind !== "company") throw new Error("RELATIONSHIP_ENDPOINT_TEXT_REQUIRED");
      return { kind: "directory", evidence_id: item.evidence_id, evidence_sha256: item.sha256 };
    }
    return { kind: "document", entity_kind: kind, citation: await relationshipDocument(token, work, selectedExtract(value.slice(4)), current) };
  };
  const options = (company: boolean) => <>
    <option value="">Selecciona evidencia exacta</option>
    {company ? directory.map(item => <option key={item.evidence_id} value={`dir:${item.evidence_id}`}>{String(item.payload.name ?? item.source_identity)} · observación del directorio</option>) : null}
    {docOptions.map(item => <option key={item.extraction.extraction_id} value={`doc:${item.extraction.extraction_id}`}>{item.value} · página {item.extraction.locator.page_number} · {item.extraction.processing === "analyst_transcription" ? "transcripción manual" : "texto extraído"}</option>)}
  </>;
  return <Panel title="Relaciones privadas declaradas" subtitle="Máximo 20 afirmaciones del caso. Revisión humana independiente; no verifica identidad, propiedad, licencias ni aprobación comercial.">
    <Dialog open={blocker.status === "blocked"} onOpenChange={open => { if (!open && blocker.status === "blocked") blocker.reset(); }}>
      <DialogContent showCloseButton={false}>
        <DialogTitle>Hay una declaración privada pendiente</DialogTitle>
        <DialogDescription>{localLock.current ? "Espera a que termine la operación." : pending ? "Salir descarta el texto en memoria. La clave incierta permanece para recuperar el recibo; salir no cancela ni confirma el guardado." : "Si sales, se descartará el texto y la selección que aún no has enviado."}</DialogDescription>
        <DialogFooter>
          <button type="button" className="button button-secondary" autoFocus onClick={() => { if (blocker.status === "blocked") blocker.reset(); }}>Permanecer</button>
          <button type="button" className="button button-primary" disabled={localLock.current} onClick={() => {
            if (localLock.current || blocker.status !== "blocked") return;
            discardDraft(); resend.current = null; blocker.proceed();
          }}>Descartar texto y salir</button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
    {draftChanged ? <p role="status">Hay texto sin enviar, conservado solo en esta pantalla. <button type="button" disabled={disabled || pending} onClick={discardDraft}>Descartar edición sin enviar</button></p> : null}
    <Link to="/cases/$caseId" params={{ caseId: work.case_id }} search={{ tenant, tab: "relationships" }}>Dirección estable de esta sección</Link>
    {pending ? <p role="status">Hay un guardado incierto. Usa la reconciliación del caso; conserva la misma clave. {resend.current ? <button type="button" disabled={disabled} onClick={() => run(async current => { const action = resend.current; if (action) await commit(action, current); })}>Reenviar exactamente el mismo comando</button> : "Después de recargar, solo se recupera el recibo original; no se inventa un cuerpo nuevo."}</p> : null}
    {error ? <><p role="alert">No se pudo verificar el acceso y respaldo ({error}). Se ocultan las etiquetas y citas privadas.</p><button type="button" disabled={pending} onClick={() => setRetry(value => value + 1)}>Volver a comprobar</button></> : !view || pending ? <p role="status">{pending ? "Respaldo oculto hasta reconciliar el guardado pendiente." : "Comprobando revisión y respaldo actual…"}</p> : <>
      <label>Filtrar revisión<select value={filter} onChange={event => { setFilter(event.target.value); setSelected(""); }}>
        <option value="all">Todas</option>{Object.entries(relationshipReviewLabels).map(([key, label]) => <option key={key} value={key}>{label}</option>)}
      </select></label>
      {rows.length ? <RelationshipViews rows={rows} view={view} selected={chosen?.assertion_id ?? ""} select={setSelected} /> : <p>No hay afirmaciones en esta selección. No prueba ausencia de relaciones.</p>}
      {chosen && interpretation ? <section className="work-supplier" aria-label="Inspector de relación seleccionada">
        <h3>{relationLabels[chosen.terms.relation]} · {relationshipReviewLabels[chosen.review]}</h3>
        <p>{relationshipStateLabels[interpretation.evidence_state]} · {relationshipDateLabels[interpretation.date_coverage]}</p>
        <p>Según el analista al {chosen.terms.as_of}: {chosen.rationale}</p>
        <p>{chosen.review_reason || "Todavía no hay revisión independiente."} · {chosen.reviewed_by ?? chosen.updated_by}</p>
        <p>Los límites vacíos son desconocidos. Participación no implica adjudicación; uso de marca no implica propiedad o licencia; operar una sede no implica ser su dueño.</p>
        {[chosen.source, chosen.target].map((endpoint, index) => <details key={index}><summary>{index ? "Destino" : "Origen"} · referencia exacta</summary>
          <p>{index ? interpretation.target_label : interpretation.source_label}</p><pre className="work-json">{JSON.stringify(endpoint, null, 2)}</pre>
        </details>)}
        {chosen.citations.map((citation, index) => <details key={index}><summary>Respaldo {index + 1} · página {citation.locator?.page_number} · {citation.processing}</summary>
          {interpretation.quotes[index] !== undefined ? <blockquote className="buyer-literal">{interpretation.quotes[index]}</blockquote> : <p>Texto no disponible para interpretación actual.</p>}
          <pre className="work-json">{JSON.stringify(citation, null, 2)}</pre>
        </details>)}
        {canWrite && chosen.review !== "withdrawn" ? <form onSubmit={event => { event.preventDefault(); run(async current => {
            const action = (guard: Current) => reviewRelationship(token, { tenant, actor }, work, chosen.assertion_id, review, reviewReason, guard);
            resend.current = action; await commit(action, current);
          }); }}>
          <fieldset disabled={disabled || pending}><label>Acción<select value={review} onChange={event => setReview(event.target.value as typeof review)}>
            {canReview ? <><option value="accepted">Aceptar como afirmación humana</option><option value="rejected">Rechazar</option><option value="disputed">Disputar</option></> : null}
            <option value="withdrawn">Retirar de uso sin borrar historia</option>
          </select></label><WorkField label="Motivo de revisión (mínimo 10 caracteres)" value={reviewReason} onChange={setReviewReason} required multiline maxLength={2000} />
          <button type="submit" disabled={reviewReason.trim().length < 10 || !canReview && review !== "withdrawn" || review === "accepted" && (chosen.material_authors.includes(actor) || interpretation.evidence_state !== "current")} className="button button-primary">Guardar revisión y comprobar recibo</button></fieldset>
        </form> : null}
      </section> : null}
      {canWrite ? <details><summary>Proponer o reemplazar una afirmación</summary>
        <p>Primero registra y revisa extractos en Documentos. Se conservan referencias, no copias del texto documental. La razón es una nota privada independiente que sí se conserva. Reemplazar reabre la revisión y la decisión.</p>
        <button type="button" disabled={disabled || pending} onClick={() => run(async current => { setExtracts(null); const values = await listExtractions(token, tenant, work.case_id); if (current()) setExtracts(values); })}>Consultar hasta 50 extractos actuales</button>
        {extracts && !extracts.length ? <p>No hay extractos visibles. No se inventan sedes, proyectos ni marcas.</p> : null}
        <form onSubmit={event => { event.preventDefault(); run(async current => {
          const left = await endpoint(source, "company", current);
          const right = await endpoint(target, targets[relation], current);
          const citations = [];
          for (const id of support) citations.push(await relationshipDocument(token, work, selectedExtract(id), current));
          if (!current()) return;
          const old = records.find(item => item.assertion_id === editing);
          const body = {
            expected_revision: work.revision, expected_sha256: work.sha256,
            assertion_id: old?.assertion_id ?? newId, prior_sha256: old?.sha256 ?? null,
            terms: { source: left, target: right, relation, as_of: asOf, valid_from: start || null, valid_to: end || null, date_basis: "reviewer_declared" },
            citations, rationale: reason,
          };
          const action = (guard: Current) => recordRelationship(token, { tenant, actor }, work, body, guard);
          resend.current = action;
          await commit(action, current);
        }); }}><fieldset disabled={disabled || pending} className="work-fieldset">
          <label>Afirmación<select value={editing} onChange={event => setEditing(event.target.value)}><option value="new">Nueva afirmación</option>{records.map(item => <option key={item.assertion_id} value={item.assertion_id}>{item.assertion_id} · reemplazar versión {item.version}</option>)}</select></label>
          <label>Tipo dirigido<select value={relation} onChange={event => { setRelation(event.target.value as typeof relation); setTarget(""); }}>{Object.entries(relationLabels).map(([key, label]) => <option key={key} value={key}>{label}</option>)}</select></label>
          <label>Origen: empresa<select required value={source} onChange={event => setSource(event.target.value)}>{options(true)}</select></label>
          <label>Destino: {kinds[targets[relation]]}<select required value={target} onChange={event => setTarget(event.target.value)}>{options(targets[relation] === "company")}</select></label>
          <WorkField label="Declaración al" type="date" value={asOf} onChange={setAsOf} required />
          <WorkField label="Inicio declarado (vacío = desconocido)" type="date" value={start} onChange={setStart} />
          <WorkField label="Fin declarado (vacío = desconocido)" type="date" value={end} onChange={setEnd} />
          <fieldset><legend>Uno a cuatro extractos que sustentan la relación dirigida</legend>{docOptions.map(item => <label key={item.extraction.extraction_id}>
            <input type="checkbox" checked={support.includes(item.extraction.extraction_id)} disabled={support.length >= 4 && !support.includes(item.extraction.extraction_id)} onChange={event => setSupport(value => event.target.checked ? [...value, item.extraction.extraction_id] : value.filter(id => id !== item.extraction.extraction_id))} />
            {item.extraction.label} · página {item.extraction.locator.page_number} · revisión {item.extraction.revision}
          </label>)}</fieldset>
          <WorkField label="Razón y límites (mínimo 10 caracteres; nota privada conservada)" value={reason} onChange={setReason} multiline required maxLength={2000} />
          <button type="submit" className="button button-primary" disabled={!support.length || !source || !target || reason.trim().length < 10 || editing === "new" && records.length >= 20}>Guardar propuesta y comprobar recibo</button>
        </fieldset></form>
      </details> : null}
    </>}
  </Panel>;
}
