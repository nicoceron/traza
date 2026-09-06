import { useEffect, useRef, useState } from "react";
import { casePageSchema, caseSchema, principalSchema, privateCaseRequest, safePrivateOrigin, type CaseSummary, type SavedCase } from "../private-cases";
import type { CaseDraft } from "../organization";
import { CoverageNotice, Panel } from "./ui";

type PendingSave = { key: string; title: string; body: string; caseId?: string };
export function SavedCasesWorkbench({ draft }: { draft?: CaseDraft | undefined }) {
  const [credential, setCredential] = useState("");
  const token = useRef("");
  const [tenant, setTenant] = useState("");
  const [canWrite, setCanWrite] = useState(false);
  const [cases, setCases] = useState<CaseSummary[]>([]);
  const [current, setCurrent] = useState<SavedCase | null>(null);
  const [title, setTitle] = useState("");
  const [body, setBody] = useState("");
  const [pending, setPending] = useState<PendingSave | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");
  const epoch = useRef(0);
  const busyRef = useRef(false);
  useEffect(() => () => { epoch.current++; token.current = ""; }, []);
  const safe = safePrivateOrigin(window.location.origin);
  const operate = async (work: (session: number) => Promise<void>) => {
    if (busyRef.current) return;
    busyRef.current = true;
    const session = epoch.current; setBusy(true); setError(""); setMessage("");
    try { await work(session); } catch (failure) { if (session === epoch.current) setError(failure instanceof Error ? failure.message : "PRIVATE_OPERATION_FAILED"); }
    finally { busyRef.current = false; if (session === epoch.current) setBusy(false); }
  };
  const connect = () => operate(async session => {
    const candidate = credential.trim();
    const identity = principalSchema.parse(await privateCaseRequest(candidate, "/v1/me"));
    if (!identity.tenant_id || !identity.active) throw new Error("TENANT_REQUIRED");
    const page = casePageSchema.parse(await privateCaseRequest(candidate, "/v1/cases"));
    if (session !== epoch.current) return;
    token.current = candidate; setCredential(""); setTenant(identity.tenant_id); setCases(page.items);
    setCanWrite(identity.permissions.includes("*") || ["case:create", "case:write"].every(permission => identity.permissions.includes(permission)));
  });
  const open = (id: string) => operate(async session => {
    const result = caseSchema.parse(await privateCaseRequest(token.current, `/v1/cases/${id}`));
    if (session === epoch.current) { if (result.tenant_id !== tenant) throw new Error("TENANT_SCOPE_MISMATCH"); setCurrent(result); }
  });
  const save = () => operate(async session => {
    const operation = pending ?? { key: crypto.randomUUID(), title: title.trim(), body: body.trim() };
    if (!operation.title || !operation.body || operation.body.length > 50_000) throw new Error("CASE_TITLE_AND_NOTE_REQUIRED");
    if (new TextEncoder().encode(JSON.stringify({ body: operation.body, evidence: [] })).byteLength > 60_000) throw new Error("CASE_NOTE_BYTE_BOUND");
    setPending(operation);
    const created = caseSchema.parse(await privateCaseRequest(token.current, "/v1/cases", {
      title: operation.title, description: "Expediente privado; evidencia y conclusiones pendientes de revisión.", purpose_code: "organization_due_diligence", classification: "standard",
    }, operation.key));
    if (session !== epoch.current) return;
    if (created.tenant_id !== tenant) throw new Error("TENANT_SCOPE_MISMATCH");
    operation.caseId = created.case_id; setPending({ ...operation });
    const savedNote = await privateCaseRequest(token.current, `/v1/cases/${created.case_id}/notes`, { body: operation.body, evidence: [] }, `${operation.key}:note`) as { note_id?: string };
    if (session !== epoch.current) return;
    const reopened = caseSchema.parse(await privateCaseRequest(token.current, `/v1/cases/${created.case_id}`));
    if (reopened.tenant_id !== tenant || !reopened.recent_notes.some(note => note.note_id === savedNote.note_id && note.body === operation.body)) throw new Error("CASE_PERSISTENCE_NOT_VERIFIED");
    const page = casePageSchema.parse(await privateCaseRequest(token.current, "/v1/cases"));
    if (session !== epoch.current) return;
    setCurrent(reopened); setCases(page.items); setPending(null); setMessage("Caso y nota guardados; lectura posterior verificada.");
  });
  return <Panel title="Casos guardados" subtitle="Espacio privado del cliente. La consulta pública no obtiene permisos de escritura.">
    {!safe ? <CoverageNotice>Abre esta pantalla por HTTPS o por el túnel local 127.0.0.1 antes de usar credenciales. No se enviarán por HTTP a una IP de la LAN.</CoverageNotice> : null}
    {!tenant ? <form className="case-search" onSubmit={event => { event.preventDefault(); void connect(); }}>
      <label>Credencial de analista<input aria-label="Credencial de analista" type="password" autoComplete="off" value={credential} onChange={event => setCredential(event.target.value)} disabled={!safe || busy} required /></label>
      <button className="button button-secondary" disabled={!safe || busy}>Abrir mi espacio privado</button>
      <p>Usa una credencial de cliente emitida por CPDI. Permanece solo en memoria hasta salir; no se guarda en localStorage. SSO e invitaciones siguen pendientes.</p>
    </form> : <>
      <p>Cliente: {tenant}. {canWrite ? "Analista con permiso de guardar." : "Acceso de lectura."}</p>
      <button className="button button-secondary" disabled={busy} onClick={() => { epoch.current++; token.current = ""; setTenant(""); setCases([]); setCurrent(null); setTitle(""); setBody(""); setPending(null); setMessage(""); setError(""); }}>Cerrar espacio privado</button>
      {cases.length ? <ul>{cases.map(item => <li key={item.case_id}><button className="button button-secondary" disabled={busy} onClick={() => void open(item.case_id)}>{item.title} · {item.status}</button></li>)}</ul> : <p>No hay casos en esta página del cliente.</p>}
      <p>Se muestran hasta 50 casos recientes; no es un contador global.</p>
      {canWrite ? <form className="stack case-editor" onSubmit={event => { event.preventDefault(); void save(); }}>
        {draft ? <button type="button" className="button button-secondary" disabled={busy || Boolean(pending)} onClick={() => { setTitle(draft.title); setBody(draft.body); }}>Usar consulta como borrador</button> : null}
        <label>Título del caso<input aria-label="Título del caso" required maxLength={300} value={title} disabled={busy || Boolean(pending)} onChange={event => setTitle(event.target.value)} /></label>
        <label>Nota y evidencia para revisión<textarea aria-label="Nota y evidencia para revisión" required rows={8} maxLength={50_000} value={body} disabled={busy || Boolean(pending)} onChange={event => setBody(event.target.value)} /></label>
        <p>La nota se guarda como contenido aportado por el analista; no se convierte en una identidad, relación o conclusión certificada.</p>
        <button className="button button-primary" disabled={busy}>{pending ? "Reconciliar guardado con la misma clave" : "Guardar caso y verificar"}</button>
        {pending ? <p role="status">Operación pendiente {pending.caseId ? `en ${pending.caseId}` : "de confirmar"}. No cambies el contenido ni recargues: el reintento conserva la clave original. Si cierras esta pantalla, revisa los casos guardados antes de crear otro.</p> : null}
      </form> : null}
      {current ? <section><h3>{current.title}</h3><p>{current.case_id} · versión {current.version}</p>{current.recent_notes.map(note => <details key={note.note_id}><summary>Nota · {note.created_at}</summary><pre className="case-note-receipt">{note.body}</pre></details>)}</section> : null}
    </>}
    {error ? <p role="alert">{error}</p> : null}{message ? <p role="status">{message}</p> : null}
  </Panel>;
}
