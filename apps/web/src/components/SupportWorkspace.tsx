import { useCallback, useEffect, useRef, useState } from "react";
import { Link, useBlocker } from "@tanstack/react-router";
import { affectedWork, categoryLabels, componentLabels, failedOperations, mutateSupport, pendingSupport, reconcileSupport, serviceStatus, stateLabels, supportHistory, supportRequest, supportRequests, traceBindingLabels, type AffectedWork, type FailedOperation, type ServiceStatus, type SupportCommand, type SupportRequest } from "../support";
import { workflowLabels, outcomeLabels } from "../usage";
import { Badge, EmptyState, LoadingState, Panel } from "./ui";
import { OperationsAccess, OperationsError, formatDate, permitted } from "./OperationsCommon";

const tones = { operational: "success", degraded: "warning", disabled: "neutral", unavailable: "danger" } as const;
const kindLabels = { case: "Casos", report: "Informes emitidos", watch: "Monitoreos activos" } as const;
type Draft = { category: keyof typeof categoryLabels; summary: string; description: string; trace: string; caseId: string; feedbackId: string };
const emptyDraft: Draft = { category: "service_error", summary: "", description: "", trace: "", caseId: "", feedbackId: "" };

export function SupportWorkspace() {
  return <OperationsAccess permission="support:write" title="Soporte y estado" denial="Tu rol no permite abrir solicitudes de soporte en esta organización.">{session => <SupportContent key={`${session.tenant}:${session.actor}`} {...session} />}</OperationsAccess>;
}

function SupportContent({ token, tenant, actor, permissions }: { token: string; tenant: string; actor: string; permissions: readonly string[] }) {
  const [draft, setDraft] = useState<Draft>(emptyDraft);
  const form = useRef<HTMLFormElement>(null);
  const useTrace = (item: FailedOperation) => { setDraft(prior => ({ ...prior, trace: item.trace_id, caseId: item.case_id ?? prior.caseId, category: item.outcome === "refused" ? "usage" : "service_error" })); form.current?.querySelector<HTMLInputElement>("input[name=summary]")?.focus(); };
  return <div className="stack">
    <StatusPanel token={token} canReadCases={permitted(permissions, "case:read")} />
    <FailuresPanel token={token} onUse={useTrace} />
    <RequestsPanel token={token} tenant={tenant} actor={actor} operator={permitted(permissions, "support:triage")} draft={draft} setDraft={setDraft} form={form} />
  </div>;
}

function StatusPanel({ token, canReadCases }: { token: string; canReadCases: boolean }) {
  const [status, setStatus] = useState<ServiceStatus | null>(null), [error, setError] = useState<unknown>(null), [loading, setLoading] = useState(true);
  const load = useCallback(() => { setLoading(true); setError(null); void serviceStatus(token).then(setStatus).catch(failure => { setStatus(null); setError(failure); }).finally(() => setLoading(false)); }, [token]);
  useEffect(load, [load]);
  const stopped = status?.components.filter(item => item.status === "unavailable" && ["organization_lookup", "organization_screening", "company_directory", "buyer_discovery", "decision_reads", "survey_reads"].includes(item.key)) ?? [];
  return <Panel className="ops-panel" title="Estado del servicio" subtitle="Derivado de las comprobaciones de disponibilidad y de las decisiones de operación. No expone servidores, rutas internas ni errores técnicos detallados." action={<button className="button button-secondary" disabled={loading} onClick={load}>Actualizar estado</button>}>
    {error ? <OperationsError error={error} /> : null}
    {loading && !status ? <LoadingState label="Consultando el estado del servicio…" /> : null}
    {status ? <>
      <p role="status"><Badge tone={status.ready ? "success" : "danger"}>{status.ready ? "Servicio disponible" : "Servicio no disponible"}</Badge> Comprobado: {formatDate(status.checked_at)} · Un componente disponible no garantiza que cada fuente devuelva resultados; cada consulta informa su propio estado.</p>
      <div className="table-scroll" role="region" aria-label="Estado de los componentes" tabIndex={0}><table className="decision-table"><thead><tr><th scope="col">Componente</th><th scope="col">Estado</th><th scope="col">Detalle</th></tr></thead><tbody>{status.components.map(item => <tr key={item.key}><th scope="row">{item.label}</th><td><Badge tone={tones[item.status]}>{componentLabels[item.status]}</Badge></td><td>{item.explanation}</td></tr>)}</tbody></table></div>
      {status.unlisted_unavailable ? <p>{status.unlisted_unavailable} componente(s) interno(s) adicional(es) no disponible(s).</p> : null}
      {stopped.map(item => <AffectedPanel key={item.key} token={token} capabilityId={item.key} label={item.label} canReadCases={canReadCases} />)}
    </> : null}
  </Panel>;
}

function AffectedPanel({ token, capabilityId, label, canReadCases }: { token: string; capabilityId: string; label: string; canReadCases: boolean }) {
  const [items, setItems] = useState<Record<string, AffectedWork[]>>({}), [cursors, setCursors] = useState<Record<string, string | null>>({}), [error, setError] = useState<unknown>(null), [busy, setBusy] = useState(false);
  async function load(kind: AffectedWork["kind"], cursor?: string) { setBusy(true); setError(null); try { const page = await affectedWork(token, capabilityId, kind, cursor); setItems(prior => ({ ...prior, [kind]: cursor ? [...(prior[kind] ?? []), ...page.items] : page.items })); setCursors(prior => ({ ...prior, [kind]: page.next_cursor })); } catch (failure) { setError(failure); } finally { setBusy(false); } }
  return <section aria-label={`Trabajo afectado por ${label}`} className="work-readiness">
    <h3>Trabajo de tu organización que depende de «{label}»</h3>
    <p>Los casos e informes ya guardados conservan su evidencia original y siguen disponibles. Las nuevas consultas, lotes y monitoreos de esta capacidad se detienen hasta que se restablezca.</p>
    {canReadCases ? <div className="action-row">{(["case", "report", "watch"] as const).map(kind => <button key={kind} className="button button-secondary" disabled={busy} onClick={() => void load(kind)}>Ver {kindLabels[kind].toLowerCase()}</button>)}</div> : <p className="muted">Ver el trabajo afectado requiere permiso de lectura de casos.</p>}
    {error ? <OperationsError error={error} /> : null}
    {(["case", "report", "watch"] as const).filter(kind => items[kind]).map(kind => <div key={kind}><h4>{kindLabels[kind]}</h4>{items[kind]!.length ? <ul>{items[kind]!.map(item => <li key={item.item_id}><Link to="/cases" search={{ case: item.case_id }}>{kind === "report" ? `Informe ${item.item_id}` : kind === "watch" ? `Monitoreo ${item.item_id}` : `Caso ${item.case_id}`}</Link>{item.case_revision ? ` · revisión ${item.case_revision}` : ""}{item.report_status ? ` · estado del informe: ${item.report_status}` : ""}{kind === "report" ? " · Marcado como afectado: se emitió con evidencia de esta capacidad." : ""}</li>)}</ul> : <p>Sin elementos afectados de este tipo.</p>}{cursors[kind] ? <button className="button button-secondary" disabled={busy} onClick={() => void load(kind, cursors[kind]!)}>Más</button> : null}</div>)}
  </section>;
}

function FailuresPanel({ token, onUse }: { token: string; onUse: (item: FailedOperation) => void }) {
  const [items, setItems] = useState<FailedOperation[]>([]), [cursor, setCursor] = useState<string | null>(null), [error, setError] = useState<unknown>(null), [loading, setLoading] = useState(true);
  const load = useCallback(async (next?: string) => { setLoading(true); setError(null); try { const page = await failedOperations(token, next); setItems(prior => next ? [...prior, ...page.items] : page.items); setCursor(page.next_cursor); } catch (failure) { setError(failure); } finally { setLoading(false); } }, [token]);
  useEffect(() => { void load(); }, [load]);
  const label = (item: FailedOperation) => item.source === "run_attempt" ? `${workflowLabels[item.operation as keyof typeof workflowLabels] ?? item.operation} · ${item.outcome ? outcomeLabels[item.outcome] : ""}` : `Solicitud ${item.operation} · HTTP ${item.status_code}`;
  return <Panel className="ops-panel" title="Operaciones fallidas recientes" subtitle="Recibos retenidos de errores del servidor y de ejecuciones no exitosas. Solo se conserva la operación, el código y la traza; nunca el contenido enviado.">
    {error ? <OperationsError error={error} /> : null}
    {loading && !items.length ? <LoadingState label="Leyendo recibos de fallos…" /> : null}
    {items.length ? <div className="table-scroll" role="region" aria-label="Errores registrados" tabIndex={0}><table className="decision-table"><thead><tr><th scope="col">Fecha</th><th scope="col">Operación</th><th scope="col">Código</th><th scope="col">Traza</th><th scope="col"><span className="sr-only">Acción</span></th></tr></thead><tbody>{items.map(item => <tr key={`${item.source}:${item.trace_id}:${item.occurred_at}`}><td>{formatDate(item.occurred_at)}</td><td>{label(item)}{item.case_id ? <><br /><small>Caso {item.case_id}</small></> : null}</td><td><code>{item.error_code ?? "—"}</code></td><td className="ops-trace"><code>{item.trace_id}</code></td><td><button className="button button-secondary" onClick={() => onUse(item)}>Usar en una solicitud</button></td></tr>)}</tbody></table></div> : loading ? null : <EmptyState title="Sin fallos retenidos" detail="No hay recibos de errores del servidor ni de ejecuciones no exitosas para tu usuario." />}
    {cursor ? <button className="button button-secondary" disabled={loading} onClick={() => void load(cursor)}>Fallos anteriores</button> : null}
  </Panel>;
}

function RequestsPanel({ token, tenant, actor, operator, draft, setDraft, form }: { token: string; tenant: string; actor: string; operator: boolean; draft: Draft; setDraft: (update: (prior: Draft) => Draft) => void; form: React.RefObject<HTMLFormElement | null> }) {
  const [items, setItems] = useState<SupportRequest[]>([]), [cursor, setCursor] = useState<string | null>(null), [selected, setSelected] = useState<SupportRequest | null>(null), [history, setHistory] = useState<SupportRequest[]>([]);
  const [reply, setReply] = useState(""), [status, setStatus] = useState<SupportRequest["status"]>("in_progress");
  const [pending, setPending] = useState(() => pendingSupport(tenant, actor)), [busy, setBusy] = useState(false), [error, setError] = useState<unknown>(null), [message, setMessage] = useState("");
  const retry = useRef<SupportCommand | null>(null), locked = useRef(false);
  const dirty = Boolean(draft.summary || draft.description || reply);
  const unsaved = useRef(false);
  unsaved.current = dirty || busy;
  // Leaving discards in-memory text only; a pending key stays recoverable.
  useBlocker({ shouldBlockFn: () => unsaved.current && !window.confirm("Hay texto de soporte sin enviar. ¿Salir y descartarlo?"), enableBeforeUnload: () => unsaved.current });
  const load = useCallback(async (next = "") => { const page = await supportRequests(token, tenant, next); setItems(prior => next ? [...prior, ...page.items] : page.items); setCursor(page.next_cursor); }, [token, tenant]);
  useEffect(() => { void load().catch(setError); }, [load]);
  async function run(action: () => Promise<void>) { if (locked.current) return; locked.current = true; setBusy(true); setError(null); setMessage(""); try { await action(); } catch (failure) { setError(failure); } finally { locked.current = false; setBusy(false); setPending(pendingSupport(tenant, actor)); } }
  async function send(command: SupportCommand) { retry.current = command; const saved = await mutateSupport(token, tenant, actor, command); retry.current = null; return saved; }
  async function open(value: SupportRequest) { setSelected(value); setReply(""); setHistory((await supportHistory(token, tenant, value.request_id)).items); }
  function accept(saved: SupportRequest) { setItems(prior => [saved, ...prior.filter(item => item.request_id !== saved.request_id)]); void open(saved); }
  return <Panel className="ops-panel" title="Solicitudes de soporte" subtitle="Privadas de tu organización. Responder una solicitud no modifica casos, evidencia, fuentes ni decisiones.">
    <p>Para reportar un problema con una evidencia concreta de un caso usa «Reportar un problema con la evidencia» dentro del caso; esa retroalimentación queda ligada a la evidencia exacta y puedes indicar su identificador aquí.</p>
    {error ? <OperationsError error={error} /> : null}
    {pending ? <div role="status" className="work-message"><p>Hay una solicitud sin confirmar. Recupera su recibo o reintenta exactamente la misma operación.</p><div className="action-row"><button className="button button-secondary" disabled={busy} onClick={() => void run(async () => { const saved = await reconcileSupport(token, tenant, actor); setDraft(() => emptyDraft); setReply(""); accept(saved); setMessage("Recibo recuperado."); })}>Recuperar recibo</button>{retry.current ? <button className="button button-secondary" disabled={busy} onClick={() => { const command = retry.current; if (command) void run(async () => { accept(await send(command)); setDraft(() => emptyDraft); setReply(""); }); }}>Reintentar la misma operación</button> : null}</div></div> : null}
    <form ref={form} onSubmit={event => { event.preventDefault(); void run(async () => { const saved = await send({ action: "submit", body: { category: draft.category, summary: draft.summary.trim(), description: draft.description.trim(), trace_id: draft.trace.trim() || null, case_id: draft.caseId.trim() || null, feedback_id: draft.feedbackId.trim() || null } }); setDraft(() => emptyDraft); accept(saved); setMessage("Solicitud registrada y releída."); }); }}><fieldset className="work-fieldset work-form-grid" disabled={busy || Boolean(pending)}>
      <legend className="sr-only">Nueva solicitud</legend>
      <label>Tipo<select value={draft.category} onChange={event => setDraft(prior => ({ ...prior, category: event.target.value as Draft["category"] }))}>{Object.entries(categoryLabels).map(([key, label]) => <option key={key} value={key}>{label}</option>)}</select></label>
      <label>Resumen<input name="summary" required minLength={3} maxLength={200} value={draft.summary} onChange={event => setDraft(prior => ({ ...prior, summary: event.target.value }))} /></label>
      <label className="work-wide">Qué ocurrió y qué esperabas<textarea required minLength={10} maxLength={4000} value={draft.description} onChange={event => setDraft(prior => ({ ...prior, description: event.target.value }))} /></label>
      <label>Traza del error (opcional)<input value={draft.trace} maxLength={128} pattern="[A-Za-z0-9][A-Za-z0-9._:-]*" onChange={event => setDraft(prior => ({ ...prior, trace: event.target.value }))} /></label>
      <label>Caso relacionado (opcional)<input value={draft.caseId} maxLength={160} pattern="[A-Za-z0-9][A-Za-z0-9._:-]*" onChange={event => setDraft(prior => ({ ...prior, caseId: event.target.value }))} /></label>
      <label>Retroalimentación de evidencia (opcional)<input value={draft.feedbackId} maxLength={160} pattern="[A-Za-z0-9][A-Za-z0-9._:-]*" disabled={!draft.caseId} onChange={event => setDraft(prior => ({ ...prior, feedbackId: event.target.value }))} /></label>
      <p className="work-wide muted">Indica al menos una traza o un caso. No incluyas contraseñas, credenciales ni datos personales innecesarios.</p>
      <button className="button button-primary" type="submit" disabled={!draft.trace.trim() && !draft.caseId.trim()}>Enviar solicitud</button>
    </fieldset></form>
    {message ? <p role="status">{message}</p> : null}
    {items.length ? <ul className="work-list">{items.map(item => <li key={item.request_id}><button className="work-list-item" disabled={busy} onClick={() => void run(async () => open(await supportRequest(token, tenant, item.request_id)))}><span>{item.submission.summary}<small>{categoryLabels[item.submission.category]} · {formatDate(item.updated_at)}</small></span><Badge tone={item.status === "resolved" || item.status === "closed" ? "success" : item.status === "waiting_on_customer" ? "warning" : "info"}>{stateLabels[item.status]}</Badge></button></li>)}</ul> : <EmptyState title="Sin solicitudes" detail={operator ? "Nadie ha abierto solicitudes en esta organización." : "No has abierto solicitudes de soporte."} />}
    {cursor ? <button className="button button-secondary" disabled={busy} onClick={() => void run(() => load(cursor))}>Más solicitudes</button> : null}
    {selected ? <section aria-label="Detalle de la solicitud" className="work-readiness">
      <h3>{selected.submission.summary} · {stateLabels[selected.status]}</h3>
      {selected.trace_binding ? <p>Traza <code>{selected.trace_binding.trace_id}</code>: {traceBindingLabels[selected.trace_binding.status]}.</p> : null}
      {selected.case_binding ? <p>Caso <Link to="/cases" search={{ case: selected.case_binding.case_id }}>{selected.case_binding.case_id}</Link>{selected.case_binding.revision ? ` · revisión ${selected.case_binding.revision} al enviar` : ""}.</p> : null}
      {selected.feedback_binding ? <p>Retroalimentación {selected.feedback_binding.feedback_id} · revisión {selected.feedback_binding.revision}.</p> : null}
      <ol>{history.map(item => <li key={item.revision}><strong>{item.entry.kind === "submission" ? "Solicitud" : item.entry.kind === "operator_response" ? "Respuesta del operador" : "Información añadida"}</strong> · {item.entry.author_id} · {formatDate(item.updated_at)} · {stateLabels[item.status]}<p>{item.entry.message}</p></li>)}</ol>
      {operator ? <form onSubmit={event => { event.preventDefault(); void run(async () => { const saved = await send({ action: `respond:${selected.request_id}`, body: { expected_revision: selected.revision, status, message: reply } }); setReply(""); accept(saved); }); }}><fieldset className="work-fieldset work-form-grid" disabled={busy || Boolean(pending)}><legend className="sr-only">Responder como operador</legend><label>Nuevo estado<select value={status} onChange={event => setStatus(event.target.value as SupportRequest["status"])}>{Object.entries(stateLabels).map(([key, label]) => <option key={key} value={key}>{label}</option>)}</select></label><label className="work-wide">Respuesta<textarea required minLength={3} maxLength={4000} value={reply} onChange={event => setReply(event.target.value)} /></label><button className="button button-primary" type="submit">Guardar respuesta</button></fieldset></form>
        : selected.submitted_by === actor && selected.status !== "closed" ? <form onSubmit={event => { event.preventDefault(); void run(async () => { const saved = await send({ action: `inform:${selected.request_id}`, body: { expected_revision: selected.revision, message: reply } }); setReply(""); accept(saved); }); }}><fieldset className="work-fieldset work-form-grid" disabled={busy || Boolean(pending)}><legend className="sr-only">Añadir información</legend><label className="work-wide">Información adicional<textarea required minLength={3} maxLength={4000} value={reply} onChange={event => setReply(event.target.value)} /></label><button className="button button-primary" type="submit">Añadir información</button></fieldset></form> : null}
    </section> : null}
    {dirty ? <p role="status" className="muted">El texto sin enviar permanece solo en esta pantalla; no se guarda en el navegador.</p> : null}
  </Panel>;
}
