import { useEffect, useRef, useState } from "react";
import { z } from "zod";
import { privateCaseRequest } from "../private-cases";
import { readRetainedReport, derivativeSchema, type RetainedView } from "../report-views";
import { canonicalHash, canonicalJson } from "../opportunities";
import { Panel } from "./ui";
import { DocumentRetentionPanel } from "./DocumentRetentionPanel";
import { ReportRetentionPanel } from "./ReportRetentionPanel";
import { PrivateWorkspaceAccess, usePrivateWorkspace } from "./PrivateWorkspace";
import { recoverLifecyclePending, closeSharedReport, consumeShareFragment, currentSharedReport, downloadSharedReport, exchangeShare, listShares, loadLifecycle, loadRetentionPlan, mutateLifecycle, shareSchema, shareUrl, type Lifecycle, type ReportShare, type RetentionPlan, type SharedView } from "../lifecycle";

export function LifecycleWorkspace() {
  const { session } = usePrivateWorkspace();
  return <LifecycleWorkspaceBody key={JSON.stringify([session?.principal.tenant_id, session?.principal.principal_id, session?.token, session?.expiresAt, session?.principal.permissions])} />;
}

function LifecycleWorkspaceBody() {
  const { session } = usePrivateWorkspace();
  const [caseId, setCaseId] = useState(""); const [value, setValue] = useState<Lifecycle | null>(null);
  const [plan, setPlan] = useState<RetentionPlan | null>(null); const [shares, setShares] = useState<ReportShare[]>([]); const [offset, setOffset] = useState(0);
  const [reason, setReason] = useState(""); const [access, setAccess] = useState<"active" | "restricted">("active"); const [deadline, setDeadline] = useState("");
  const [reportId, setReportId] = useState(""); const [revision, setRevision] = useState(1); const [title, setTitle] = useState(""); const [audience, setAudience] = useState("");
  const [hours, setHours] = useState(24); const [kind, setKind] = useState<"pdf" | "html">("pdf"); const [ack, setAck] = useState(false); const [link, setLink] = useState("");
  const [reviewedReport, setReviewedReport] = useState<{ view: RetainedView; derivativeHash?: string } | null>(null);
  const [confirmation, setConfirmation] = useState(""); const [busy, setBusy] = useState(false); const [message, setMessage] = useState("");
  const epoch = useRef(0);
  const principal = session?.principal; const tenant = principal?.tenant_id ?? "";
  const identity = principal ? JSON.stringify([tenant, principal.principal_id, session?.token]) : "";
  const permitted = (action: string) => !!principal && (principal.permissions.includes("*") || principal.permissions.includes(action));
  useEffect(() => { epoch.current += 1; setCaseId(""); setReviewedReport(null); setAck(false); setValue(null); setPlan(null); setShares([]); setLink(""); setReason(""); setConfirmation(""); setMessage(""); setBusy(false); return () => { epoch.current += 1; }; }, [identity]);
  const run = async (work: (attempt: number) => Promise<void>) => {
    const attempt = epoch.current; setBusy(true); setMessage("");
    try { await work(attempt); } catch (error) { if (attempt === epoch.current) setMessage(error instanceof Error && /^[A-Z_0-9]+$/.test(error.message) ? `No se confirmó la operación (${error.message}). Reintenta la misma operación o consulta el estado guardado antes de continuar.` : "No se confirmó la operación. Consulta el estado guardado antes de continuar."); }
    finally { if (attempt === epoch.current) setBusy(false); }
  };
  const refresh = async (attempt: number, page = 0, selectedCase = caseId) => {
    if (!session) return;
    const key = selectedCase.trim();
    const [next, retention, shared] = await Promise.all([loadLifecycle(session.token, tenant, key), loadRetentionPlan(session.token, tenant, key), permitted("report:share") ? listShares(session.token, tenant, key, page) : Promise.resolve([])]);
    if (attempt !== epoch.current) return;
    setValue(next); setPlan(retention); setShares(shared); setOffset(page); setAccess(next.access);
    setDeadline(next.retain_until ? new Date(Date.parse(next.retain_until) - new Date(next.retain_until).getTimezoneOffset() * 60_000).toISOString().slice(0, 16) : "");
  };
  const change = async (path: string, body: unknown, attempt: number) => {
    if (!session) return;
    await mutateLifecycle(session.token, tenant, principal!.principal_id, path, body, () => attempt === epoch.current);
    await refresh(attempt); if (attempt === epoch.current) setMessage("Cambio guardado; estado consultado nuevamente.");
  };
  const base = value ? `/v1/lifecycle/cases/${value.case_id}` : "";
  return <div className="workspace-stack"><PrivateWorkspaceAccess />
    {session && permitted("case:lifecycle") ? <>
      <Panel title="Retención, conservación y acceso">
        <p>Restringir un caso impide su consulta normal y sus enlaces compartidos. Una conservación impide considerar su eliminación, pero no concede acceso. Estos controles no borran registros ni archivos.</p>
        <form className="case-search" onSubmit={event => { event.preventDefault(); void run(attempt => refresh(attempt)); }}>
          <label>Identificador del caso<input value={caseId} onChange={event => { setCaseId(event.target.value); setReviewedReport(null); setAck(false); setValue(null); setPlan(null); setShares([]); setLink(""); }} required disabled={busy} /></label>
          <button className="button button-primary" disabled={busy}>Consultar estado guardado</button>
        </form>
        {value ? <><p>Versión {value.version} · acceso {value.access === "active" ? "activo" : "restringido"}</p>
          <label>Razón del cambio o de la conservación<textarea value={reason} onChange={event => setReason(event.target.value)} minLength={10} maxLength={2000} /></label>
          <label>Acceso<select value={access} onChange={event => setAccess(event.target.value as typeof access)}><option value="active">Activo</option><option value="restricted">Restringido</option></select></label>
          <label>Fin de la retención (hora local; vacío = sin fecha)<input type="datetime-local" value={deadline} onChange={event => setDeadline(event.target.value)} /></label>
          <div className="action-row"><button className="button button-primary" disabled={busy || reason.trim().length < 10} onClick={() => void run(attempt => change(base, { expected_version: value.version, access, retain_until: deadline ? new Date(deadline).toISOString() : null, reason }, attempt))}>Guardar acceso y retención</button>
            <button className="button button-secondary" disabled={busy || reason.trim().length < 10} onClick={() => void run(attempt => change(`${base}/holds`, { expected_version: value.version, reason }, attempt))}>Añadir conservación</button></div>
          <ul>{value.holds.map(hold => <li key={hold.hold_id}>{hold.reason} · {hold.released_at ? "liberada" : "activa"}{!hold.released_at ? <button disabled={busy || reason.trim().length < 10} onClick={() => void run(attempt => change(`${base}/holds/${hold.hold_id}/release`, { expected_version: value.version, reason }, attempt))}>Liberar conservación con razón</button> : null}</li>)}</ul>
          {value.holds_history_truncated ? <p>Se muestran todas las conservaciones activas y el historial reciente; el historial anterior permanece en auditoría.</p> : null}
          <details><summary>Resolver una respuesta pendiente</summary><p>Si perdiste la respuesta, reintenta la misma operación. Si vas a preparar otra, consulta primero el estado guardado y comprueba los cambios y enlaces creados. El secreto de un enlace perdido no se puede recuperar: revócalo antes de reemitirlo.</p><button disabled={busy} onClick={() => void run(async attempt => { const recovered = await recoverLifecyclePending(session.token, tenant, principal!.principal_id, () => attempt === epoch.current); await refresh(attempt, 0, recovered.case_id); if (attempt === epoch.current) { setCaseId(recovered.case_id); setMessage("Operación encontrada y estado consultado. Si se creó un enlace y perdiste el secreto, revócalo antes de reemitirlo."); } })}>Recuperar operación guardada</button></details>
        </> : null}
      </Panel>
      {plan ? <Panel title="Plan de eliminación para revisión"><p>{plan.eligible_for_review ? "Puede revisarse un plan de eliminación." : `Bloqueos: ${plan.blockers.join(", ")}`}</p><p>El borrado físico del caso no está habilitado. Los documentos entregados y las familias de archivos de informes se revisan por separado abajo; se conservan evidencias, revisiones e historial de auditoría.</p><p>{plan.managed_objects.length} objetos de informes identificados · huella <code className="hash-text">{plan.sha256}</code></p><ul>{plan.required_follow_up.map(item => <li key={item}>{item}</li>)}</ul></Panel> : null}
      {value ? <DocumentRetentionPanel key={`${value.case_id}:${value.version}`} token={session.token} scope={{ tenant, actor: principal!.principal_id, caseId: value.case_id }} disabled={busy} /> : null}
      {value ? <ReportRetentionPanel key={`reports:${value.case_id}:${value.version}`} token={session.token} scope={{ tenant, actor: principal!.principal_id, caseId: value.case_id }} disabled={busy} /> : null}
      {value && permitted("report:share") ? <Panel title="Enlaces de informes con vencimiento">
        <p>Comparte una versión exacta de un informe original o de un extracto ya generado. Revisa los archivos y el contenido seleccionado antes de crear el enlace. El destinatario puede conservar una copia; la revocación no recupera descargas. No se comparten los archivos de entrada ni el JSON de evidencias.</p>
        <form className="case-search" onSubmit={event => { event.preventDefault(); void run(async attempt => {
          if (window.location.protocol !== "https:") throw new Error("SHARE_HTTPS_REQUIRED");
          if (!reviewedReport || reviewedReport.view.binding.report_id !== reportId || reviewedReport.view.binding.case_revision !== revision || reviewedReport.view.binding.case_id !== value.case_id) throw new Error("SHARE_REVIEW_REQUIRED");
          const created = z.strictObject({ share: shareSchema, token: z.string() }).parse(await mutateLifecycle(session.token, tenant, principal!.principal_id, `${base}/shares`, { report_id: reportId, expected_case_revision: revision, title, audience, rationale: reason, artifact_kinds: [kind], expires_in_hours: hours, full_report_acknowledged: ack, expected_report_version: reviewedReport.view.binding.report_version, ...(reviewedReport.derivativeHash ? { expected_derivative_sha256: reviewedReport.derivativeHash } : {}) }, () => attempt === epoch.current));
          if (created.share.tenant_id !== tenant || created.share.case_id !== value.case_id || created.share.report_id !== reportId || created.share.case_revision !== revision) throw new Error("LIFECYCLE_SCOPE_MISMATCH");
          if (attempt === epoch.current) setLink(shareUrl(created.token)); await refresh(attempt);
        }); }}>
          <label>Identificador del informe<input disabled={busy} value={reportId} onChange={event => { setReportId(event.target.value); setReviewedReport(null); setAck(false); }} required /></label>
          <label>Revisión del caso retenida en el informe<input disabled={busy} type="number" min={1} value={revision} onChange={event => { setRevision(Number(event.target.value)); setReviewedReport(null); setAck(false); }} required /></label>
          <button type="button" className="button button-secondary" disabled={busy || !reportId} onClick={() => void run(async attempt => {
            setReviewedReport(null); setAck(false);
            const state = z.object({ report_id: z.string(), version: z.number().int().nonnegative() }).parse(await privateCaseRequest(session.token, `/v1/reports/${reportId}`));
            if (state.report_id !== reportId) throw new Error("SHARE_REPORT_MISMATCH");
            const viewed = await readRetainedReport(session.token, { tenant, actor: principal!.principal_id, caseId: value.case_id }, { reportId, version: state.version, revision }, () => attempt === epoch.current);
            let derivativeHash: string | undefined;
            if (viewed.derivative) { const receipt = derivativeSchema.parse(await privateCaseRequest(session.token, `/v1/report-derivatives/${reportId}`)); const { sha256, ...record } = receipt; if (await canonicalHash(record) !== sha256 || canonicalJson(receipt.field_ids) !== canonicalJson(viewed.fields.map(field => field.field_id)) || receipt.parent.report_id !== viewed.parent_report_id || receipt.report_id !== reportId || receipt.parent.tenant_id !== tenant || receipt.parent.case_id !== value.case_id || receipt.parent.case_revision !== revision) throw new Error("SHARE_DERIVATIVE_MISMATCH"); derivativeHash = receipt.sha256; }
            if (attempt === epoch.current) setReviewedReport({ view: viewed, ...(derivativeHash ? { derivativeHash } : {}) });
          })}>Revisar el informe que se compartirá</button>
          {reviewedReport ? <div><p>{reviewedReport.view.derivative ? "Extracto con campos seleccionados" : "Informe original completo"} · corte {new Date(reviewedReport.view.binding.cutoff).toLocaleString()} · versión {reviewedReport.view.binding.report_version}</p><ul>{reviewedReport.view.caveats.map((text, index) => <li key={index}>{text}</li>)}</ul><details><summary>Revisar todos los campos incluidos</summary>{reviewedReport.view.fields.map(field => <div key={field.field_id}><strong>{field.label}</strong><pre className="work-json">{JSON.stringify(field.value, null, 2)}</pre></div>)}</details></div> : null}
          <label>Título para el destinatario<input value={title} maxLength={160} onChange={event => setTitle(event.target.value)} required /></label>
          <label>Destinatario o audiencia autorizada<input value={audience} minLength={3} maxLength={500} onChange={event => setAudience(event.target.value)} required /></label>
          <label>Formato<select value={kind} onChange={event => setKind(event.target.value as typeof kind)}><option value="pdf">PDF</option><option value="html">HTML</option></select></label>
          <label>Validez en horas<input type="number" min={1} max={168} value={hours} onChange={event => setHours(Number(event.target.value))} /></label>
          <label><input type="checkbox" checked={ack} onChange={event => setAck(event.target.checked)} required />Revisé y autorizo compartir todo el archivo seleccionado, incluidas sus notas y evidencias visibles. El enlace no oculta campos adicionales.</label>
          <button className="button button-primary" disabled={busy || !ack || !reviewedReport || reason.trim().length < 10}>Crear enlace con la razón indicada</button>
        </form>
        {link ? <label>Enlace secreto (se muestra una sola vez)<input readOnly value={link} onFocus={event => event.target.select()} /><button onClick={() => setLink("")}>Ocultar enlace</button></label> : null}
        <ul>{shares.map(share => <li key={share.share_id}><strong>{share.title}</strong>{share.derivative ? ` · Extracto de ${share.derivative.field_count} campos o grupos` : " · Informe original"} · {share.audience} · revisión {share.case_revision} · {share.revoked_at ? "revocado" : `vence ${new Date(share.expires_at).toLocaleString()}`}<p>{share.share_id} · informe {share.report_id}</p>{!share.revoked_at ? <button disabled={busy || reason.trim().length < 10} onClick={() => void run(attempt => change(`/v1/lifecycle/shares/${share.share_id}/revoke`, { reason }, attempt))}>Revocar con razón</button> : null}</li>)}</ul>
        <div className="action-row"><button disabled={busy || offset === 0} onClick={() => void run(attempt => refresh(attempt, Math.max(0, offset - 50)))}>Anteriores</button><button disabled={busy || shares.length < 50} onClick={() => void run(attempt => refresh(attempt, offset + 50))}>Siguientes</button></div>
      </Panel> : null}
      {permitted("membership:manage") ? <Panel title="Cerrar la organización"><p>Revoca sesiones, invitaciones pendientes, clientes API y enlaces compartidos de esta organización. El acceso privado termina. Los registros y conservaciones permanecen; no es una eliminación física.</p><label>Razón del cierre<textarea value={reason} minLength={10} maxLength={2000} onChange={event => setReason(event.target.value)} /></label><label>Escribe {tenant} para confirmar<input value={confirmation} onChange={event => setConfirmation(event.target.value)} /></label><button disabled={busy || confirmation !== tenant || reason.trim().length < 10} onClick={() => void run(async attempt => { try { await mutateLifecycle(session.token, tenant, principal!.principal_id, "/v1/lifecycle/workspace/offboard", { confirm_tenant_id: confirmation, reason }, () => attempt === epoch.current); } catch { if (attempt === epoch.current) setMessage("No se recibió confirmación del cierre. El acceso puede haber sido revocado: un operador debe verificar el estado de la organización antes de repetirlo. Los registros no se borraron."); return; } if (attempt === epoch.current) { setValue(null); setPlan(null); setShares([]); setLink(""); setMessage("Organización cerrada. Sus registros permanecen sujetos a retención y conservación."); } })}>Cerrar organización con la razón indicada</button></Panel> : null}
    </> : session ? <Panel title="Acceso restringido"><p>Se requiere un rol autorizado para administrar la retención y los enlaces de informes.</p></Panel> : null}
    {message ? <p role="status">{message}</p> : null}
  </div>;
}

export function SharedReportWorkspace() {
  const [token, setToken] = useState(""); const [view, setView] = useState<SharedView | null>(null); const [message, setMessage] = useState(""); const [busy, setBusy] = useState(false);
  const initialized = useRef(false); const mounted = useRef(true);
  useEffect(() => {
    mounted.current = true;
    if (!initialized.current) { initialized.current = true;
      try { const secret = consumeShareFragment(); setToken(secret); if (!secret) void currentSharedReport().then(value => { if (mounted.current) setView(value); }).catch(() => { if (mounted.current) setMessage("Abre el enlace recibido para consultar el informe."); }); }
      catch { setMessage("El enlace no es válido."); }
    }
    return () => { mounted.current = false; };
  }, []);
  const run = async (work: () => Promise<void>) => { setBusy(true); setMessage(""); try { await work(); } catch { if (mounted.current) setMessage("El enlace no está disponible, venció o fue revocado. Solicita un enlace vigente al responsable."); } finally { if (mounted.current) setBusy(false); } };
  return <Panel title="Informe compartido">
    <p>Este acceso permite descargar únicamente los formatos autorizados de una versión retenida. La sesión dura como máximo 10 minutos. Las copias descargadas no se pueden revocar.</p>
    {token ? <button className="button button-primary" disabled={busy} onClick={() => void run(async () => { const result = await exchangeShare(token); if (mounted.current) { setView(result); setToken(""); } })}>Abrir informe autorizado</button> : null}
    {view ? <><h2>{view.title}</h2>{view.derivative ? <p>Extracto de {view.derivative.field_count} campos o grupos seleccionados. Omite contenido del informe original y no lo sustituye. No permite deducir ausencia de riesgo ni aprobación.</p> : null}<p>Revisión del caso {view.case_revision} · versión del informe {view.report_version} · enlace válido hasta {new Date(view.expires_at).toLocaleString()}</p><div className="action-row">{view.artifacts.map(item => <button key={item.kind} disabled={busy} onClick={() => void run(() => downloadSharedReport(view, item.kind))}>Descargar {item.kind.toUpperCase()}</button>)}<button disabled={busy} onClick={() => void run(async () => { await closeSharedReport(); if (mounted.current) { setView(null); setMessage("Acceso cerrado."); } })}>Cerrar acceso</button></div></> : null}
    {message ? <p role="status">{message}</p> : null}
  </Panel>;
}
