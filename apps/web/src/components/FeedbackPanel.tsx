import { useCallback, useEffect, useRef, useState } from "react";
import { useBlocker } from "@tanstack/react-router";
import { feedbackCategories, feedbackHistory, feedbackStatuses, listFeedback, mutateFeedback, pendingFeedback, readFeedback, reconcileFeedback, type Feedback, type FeedbackCommand } from "../feedback";
import type { Work } from "../workflows";
import { EmptyState, ErrorState, Panel } from "./ui";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogTitle } from "./ui/dialog";

/** Bound to the saved revision, never the editor's uncommitted content. */
export function FeedbackPanel({ work, token, tenant, actor, permissions, disabled = false, onDirtyChange }: { work: Work; token: string; tenant: string; actor: string; permissions: string[]; disabled?: boolean; onDirtyChange?: (dirty: boolean) => void }) {
  const [items, setItems] = useState<Feedback[]>([]), [cursor, setCursor] = useState<string | null>(null);
  const [evidenceId, setEvidenceId] = useState("");
  const [category, setCategory] = useState<Feedback["submission"]["category"]>("wrong_subject");
  const [explanation, setExplanation] = useState(""), [expected, setExpected] = useState("");
  const [selected, setSelected] = useState<Feedback | null>(null), [status, setStatus] = useState<Feedback["status"]>("in_review"), [rationale, setRationale] = useState("");
  const [history, setHistory] = useState<Feedback[]>([]), [before, setBefore] = useState<string | null>(null);
  const [pending, setPending] = useState(() => pendingFeedback(tenant, actor)), [busy, setBusy] = useState(false), [error, setError] = useState<Error | null>(null);
  const retryCommand = useRef<FeedbackCommand | null>(null);
  const locked = useRef(false);
  const submitCommand = (command: FeedbackCommand) => { retryCommand.current = command; return mutateFeedback(token, tenant, actor, command); };
  const canSubmit = permissions.includes("*") || permissions.includes("case:write"), canReview = permissions.includes("*") || permissions.includes("quality:review");
  useEffect(() => { let active = true; void listFeedback(token, tenant, work.case_id).then(page => { if (active) { setItems(page.items); setCursor(page.next_cursor); } }).catch(failure => { if (active) setError(failure instanceof Error ? failure : new Error("No se pudo consultar la retroalimentación.")); }); return () => { active = false; }; }, [token, tenant, work.case_id]);
  const dirty = Boolean(explanation || expected || rationale);
  const navigationPending = useRef(false);
  navigationPending.current = dirty || busy || Boolean(pending);
  const shouldBlockNavigation = useCallback(() => navigationPending.current, []);
  const blocker = useBlocker({ shouldBlockFn: shouldBlockNavigation, enableBeforeUnload: shouldBlockNavigation, withResolver: true });
  useEffect(() => { onDirtyChange?.(dirty || busy || Boolean(pending)); }, [onDirtyChange, dirty, busy, pending]);
  useEffect(() => () => { onDirtyChange?.(false); }, [onDirtyChange]);
  async function run(action: () => Promise<void>) { if (locked.current || disabled) return; locked.current = true; setBusy(true); setError(null); try { await action(); } catch (failure) { setError(failure instanceof Error ? failure : new Error("No se pudo completar la operación.")); } finally { locked.current = false; setBusy(false); setPending(pendingFeedback(tenant, actor)); } }
  function accept(saved: Feedback) { retryCommand.current = null; setSelected(saved); setHistory([]); setBefore(null); setRationale(""); if (saved.submission.case_id === work.case_id) setItems(prior => [saved, ...prior.filter(item => item.feedback_id !== saved.feedback_id)]); }
  return <Panel title="Reportar un problema con la evidencia" subtitle={`Se conserva el caso y la evidencia exactos de la revisión ${work.revision}.`}>
    <p>La retroalimentación es privada. Atenderla no modifica una fuente, aprueba una identidad ni cambia la decisión del caso. Describe el problema sin añadir credenciales o datos personales innecesarios.</p>
    <Dialog open={blocker.status === "blocked"} onOpenChange={open => { if (!open && blocker.status === "blocked") blocker.reset(); }}>
      <DialogContent showCloseButton={false}>
        <DialogTitle>Hay retroalimentación pendiente</DialogTitle>
        <DialogDescription>{busy ? "Espera a que termine la operación antes de salir." : pending ? "Salir descarta el texto y el reintento que permanecen en memoria. La clave pendiente se conserva para recuperar el recibo; salir no cancela ni confirma el guardado." : "Si sales, se descartará el texto de retroalimentación que aún no has enviado."}</DialogDescription>
        <DialogFooter><button type="button" className="button button-secondary" autoFocus onClick={() => { if (blocker.status === "blocked") blocker.reset(); }}>Permanecer en el caso</button><button type="button" className="button button-primary" disabled={busy} onClick={() => {
          if (locked.current || blocker.status !== "blocked") return;
          setExplanation(""); setExpected(""); setRationale(""); retryCommand.current = null;
          blocker.proceed();
        }}>Descartar texto y salir</button></DialogFooter>
      </DialogContent>
    </Dialog>
    {error ? <ErrorState error={error} /> : null}
    {pending ? <section role="status"><p>Hay un resultado pendiente de comprobar. Recupera su recibo o reintenta exactamente la misma operación con su clave original.</p><button className="button button-secondary" disabled={busy || disabled} onClick={() => void run(async () => { accept(await reconcileFeedback(token, tenant, actor)); setExplanation(""); setExpected(""); })}>Recuperar recibo de retroalimentación</button>{retryCommand.current ? <button className="button button-secondary" disabled={busy || disabled} onClick={() => { const command = retryCommand.current; if (command) void run(async () => { accept(await submitCommand(command)); setExplanation(""); setExpected(""); }); }}>Reintentar la misma operación</button> : null}</section> : null}
    {canSubmit && work.evidence.length ? <form className="stack" onSubmit={event => { event.preventDefault(); void run(async () => {
      const evidence = work.evidence.find(item => item.evidence_id === evidenceId); if (!evidence) throw new Error("Selecciona la evidencia guardada.");
      accept(await submitCommand({ action: "submit", body: { case_id: work.case_id, case_revision: work.revision, case_sha256: work.sha256, evidence_id: evidence.evidence_id, evidence_sha256: evidence.sha256, category, explanation, expected_behavior: expected } }));
      setExplanation(""); setExpected("");
    }); }}><fieldset disabled={busy || disabled || Boolean(pending)} className="work-form-grid">
      <label className="work-field">Evidencia afectada<select required value={evidenceId} onChange={event => setEvidenceId(event.target.value)}><option value="">Selecciona una observación</option>{work.evidence.map(item => <option key={item.evidence_id} value={item.evidence_id}>{item.source_identity} · {item.source_revision}</option>)}</select></label>
      <label className="work-field">Problema<select value={category} onChange={event => setCategory(event.target.value as typeof category)}>{Object.entries(feedbackCategories).map(([key, label]) => <option key={key} value={key}>{label}</option>)}</select></label>
      <label className="work-field">Qué observaste<textarea required minLength={3} maxLength={2000} value={explanation} onChange={event => setExplanation(event.target.value)} /></label>
      <label className="work-field">Qué esperabas encontrar<textarea required minLength={3} maxLength={2000} value={expected} onChange={event => setExpected(event.target.value)} /></label>
      <button className="button button-primary" type="submit">Conservar retroalimentación</button>
    </fieldset></form> : null}
    {items.length ? <ul>{items.map(item => <li key={item.feedback_id}><button className="button button-secondary" disabled={busy || dirty} onClick={() => void run(async () => accept(await readFeedback(token, tenant, item.feedback_id)))}>{feedbackCategories[item.submission.category]} · {feedbackStatuses[item.status]} · revisión de caso {item.submission.case_revision}</button></li>)}</ul> : <EmptyState title="Sin retroalimentación guardada" detail="Las observaciones que envíes conservarán el vínculo a esta evidencia y su revisión." />}
    {cursor ? <button className="button button-secondary" disabled={busy} onClick={() => void run(async () => { const page = await listFeedback(token, tenant, work.case_id, cursor); setItems(prior => [...prior, ...page.items]); setCursor(page.next_cursor); })}>Más observaciones</button> : null}
    {selected ? <section className="stack" aria-label="Revisión de retroalimentación"><h3>{feedbackCategories[selected.submission.category]} · {feedbackStatuses[selected.status]}</h3><p>{selected.submission.explanation}</p><p>Resultado esperado: {selected.submission.expected_behavior}</p><p>Respuesta: {selected.rationale}</p><p>Registrada por {selected.submitted_by}; última revisión por {selected.updated_by} · {new Date(selected.updated_at).toLocaleString("es-CO")}</p>
      <details><summary>Evidencia y versión conservadas</summary><p>Caso: {selected.submission.case_id} · revisión {selected.submission.case_revision}</p><p>Evidencia: {selected.submission.evidence_id}</p><code>{selected.submission.evidence_sha256}</code><p>Integridad del recibo:</p><code>{selected.sha256}</code></details>
      {canReview ? <form onSubmit={event => { event.preventDefault(); void run(async () => accept(await submitCommand({ action: `triage:${selected.feedback_id}`, body: { expected_revision: selected.revision, status, rationale } }))); }}><fieldset disabled={busy || disabled || Boolean(pending)} className="work-form-grid"><label className="work-field">Nuevo estado<select value={status} onChange={event => setStatus(event.target.value as typeof status)}>{Object.entries(feedbackStatuses).map(([key, label]) => <option key={key} value={key}>{label}</option>)}</select></label><label className="work-field">Razón y acción tomada<textarea required minLength={3} maxLength={2000} value={rationale} onChange={event => setRationale(event.target.value)} /></label><button className="button button-primary" disabled={status === selected.status} type="submit">Guardar revisión de retroalimentación</button></fieldset></form> : null}
      <button className="button button-secondary" disabled={busy} onClick={() => void run(async () => { const page = await feedbackHistory(token, tenant, selected.feedback_id); setHistory(page.items); setBefore(page.next_cursor); })}>Ver historial</button>
      {history.length ? <ol>{history.map(item => <li key={item.revision}>Revisión {item.revision} · {feedbackStatuses[item.status]} · {item.rationale} · {item.updated_by} · {new Date(item.updated_at).toLocaleString("es-CO")}</li>)}</ol> : null}
      {before ? <button className="button button-secondary" disabled={busy} onClick={() => void run(async () => { const page = await feedbackHistory(token, tenant, selected.feedback_id, before); setHistory(prior => [...prior, ...page.items]); setBefore(page.next_cursor); })}>Historial anterior</button> : null}
    </section> : null}
    {dirty ? <><p role="status">El texto aún no enviado permanece en esta pantalla; no se guarda en el navegador.</p><button className="button button-secondary" disabled={busy || Boolean(pending)} onClick={() => { setExplanation(""); setExpected(""); setRationale(""); }}>Descartar texto sin enviar</button></> : null}
  </Panel>;
}
