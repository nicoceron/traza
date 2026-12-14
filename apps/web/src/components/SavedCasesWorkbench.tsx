import { useSubscription } from "./Subscription";
import { PrivateWorkspaceAccess, usePrivateWorkspace } from "./PrivateWorkspace";
import { useEffect, useMemo, useRef, useState } from "react";
import { Link } from "@tanstack/react-router";
import { z } from "zod";
import { caseSchema, privateCaseRequest, safePrivateOrigin, type SavedCase } from "../private-cases";
import { noteTarget, type DraftRecord } from "../drafts";
import type { CaseDraft } from "../organization";
import { CoverageNotice, Panel } from "./ui";
import { DraftRecoveryPanel, UnsavedChangesGuard, useServerDraft } from "./DraftRecovery";

type PendingSave = { key: string; title: string; body: string; caseId?: string };
const noteDraftSchema = z.strictObject({ title: z.string().max(300), body: z.string().max(50_000) });
export function SavedCasesWorkbench({ draft }: { draft?: CaseDraft | undefined }) {
  const workspace = usePrivateWorkspace();
  const token = useRef(workspace.session?.token ?? "");
  const tenant = workspace.session?.principal.tenant_id ?? "", actor = workspace.session?.principal.principal_id ?? "";
  const permissions = workspace.session?.principal.permissions ?? [];
  const { canEdit } = useSubscription();
  const canWrite = canEdit && (permissions.includes("*") || ["case:create", "case:write"].every(permission => permissions.includes(permission)));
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
  // The unsent note is recoverable only through the actor's server draft, never browser storage.
  const target = useMemo(() => noteTarget(), []);
  const payload = useMemo(() => ({ title, body }), [title, body]);
  const sync = useServerDraft({ token: workspace.session?.token ?? "", scope: { tenant, actor }, target: tenant && canWrite ? target : null, payload, dirty: Boolean(title.trim() || body.trim()) && !pending, baseRevision: null, enabled: Boolean(tenant) && canWrite });
  const operate = async (work: (session: number) => Promise<void>) => {
    if (busyRef.current) return;
    busyRef.current = true;
    const session = epoch.current; setBusy(true); setError(""); setMessage("");
    try { await work(session); } catch (failure) { if (session === epoch.current) setError(failure instanceof Error ? failure.message : "PRIVATE_OPERATION_FAILED"); }
    finally { if (session === epoch.current) { busyRef.current = false; setBusy(false); } }
  };
  useEffect(() => {
    ++epoch.current;
    token.current = workspace.session?.token ?? "";
    busyRef.current = false; setBusy(false); setCurrent(null);
    setTitle(""); setBody(""); setPending(null); setMessage(""); setError("");
  }, [workspace.session, tenant]);
  const restore = (record: DraftRecord) => {
    const parsed = noteDraftSchema.safeParse(record.payload);
    if (!parsed.success) { setError("El borrador no coincide con este formulario. Descártalo para continuar."); return; }
    setTitle(parsed.data.title); setBody(parsed.data.body); setMessage("Borrador restaurado. Revisa el texto antes de guardar.");
  };
  const save = () => operate(async session => {
    if (sync.existing) throw new Error("DRAFT_PENDING_DECISION");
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
    const cleared = await sync.discard();
    setCurrent(reopened); setPending(null); setTitle(""); setBody(""); setMessage(`Caso y nota guardados; lectura posterior verificada.${cleared ? "" : " El borrador anterior no se pudo descartar; descártalo desde la biblioteca."}`);
  });
  return <Panel title="Caso con nota del analista" subtitle="Espacio privado del cliente. La consulta pública no obtiene permisos de escritura.">
    {!safe ? <CoverageNotice>Abre esta pantalla por HTTPS o por el túnel local 127.0.0.1 antes de usar credenciales. No se enviarán por HTTP a una IP de la LAN.</CoverageNotice> : null}
    <PrivateWorkspaceAccess />
    {tenant ? <>
      <p>Cliente: {tenant}. {canWrite ? "Analista con permiso de guardar." : "Acceso de lectura."} <Link to="/cases">Buscar en la biblioteca completa de casos</Link>.</p>
      {canWrite ? <UnsavedChangesGuard dirty={Boolean(title.trim() || body.trim()) && !pending} sync={sync} busy={busy} subject="la nota" /> : null}
      {canWrite ? <form className="stack case-editor" onSubmit={event => { event.preventDefault(); void save(); }}>
        <DraftRecoveryPanel sync={sync} currentRevision={null} onRestore={restore} disabled={busy} />
        {draft ? <button type="button" className="button button-secondary" disabled={busy || Boolean(pending) || Boolean(sync.existing)} onClick={() => { setTitle(draft.title); setBody(draft.body); }}>Usar consulta como borrador</button> : null}
        <label>Título del caso<input aria-label="Título del caso" required maxLength={300} value={title} disabled={busy || Boolean(pending) || Boolean(sync.existing)} onChange={event => setTitle(event.target.value)} /></label>
        <label>Nota y evidencia para revisión<textarea aria-label="Nota y evidencia para revisión" required rows={8} maxLength={50_000} value={body} disabled={busy || Boolean(pending) || Boolean(sync.existing)} onChange={event => setBody(event.target.value)} /></label>
        <p>La nota se guarda como contenido aportado por el analista; no se convierte en una identidad, relación o conclusión certificada. Mientras escribes se conserva un borrador privado en el servidor durante 7 días.</p>
        <button className="button button-primary" disabled={busy || Boolean(sync.existing)}>{pending ? "Reconciliar guardado con la misma clave" : "Guardar caso y verificar"}</button>
        {pending ? <p role="status">Operación pendiente {pending.caseId ? `en ${pending.caseId}` : "de confirmar"}. No cambies el contenido ni recargues: el reintento conserva la clave original. Si cierras esta pantalla, revisa la biblioteca de casos antes de crear otro.</p> : null}
      </form> : null}
      {current ? <section><h3><Link to="/cases/$caseId" params={{ caseId: current.case_id }}>{current.title}</Link></h3><p>{current.case_id} · versión {current.version}</p>{current.recent_notes.map(note => <details key={note.note_id}><summary>Nota · {note.created_at}</summary><pre className="case-note-receipt">{note.body}</pre></details>)}</section> : null}
    </> : null}
    {error ? <p role="alert">{error === "DRAFT_PENDING_DECISION" ? "Restaura o descarta el borrador recuperable antes de guardar." : error}</p> : null}{message ? <p role="status">{message}</p> : null}
  </Panel>;
}
