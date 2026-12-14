import { useSearch } from "@tanstack/react-router";
import { useEffect, useRef, useState } from "react";
import { Panel } from "./ui";
import { PrivateWorkspaceAccess, usePrivateWorkspace } from "./PrivateWorkspace";
import { mutateWebhook, recoverWebhook, webhookAttempts, webhookConfiguration, webhookDeliveries, webhookSubscriptions, type WebhookAttempt, type WebhookConfiguration, type WebhookDelivery, type WebhookSubscription, type WebhookEventType } from "../webhooks";

const states = { pending: "Pendiente de entrega", sending: "Intento en curso", delivered: "Aceptada por el receptor", dead: "Agotada: requiere revisión", cancelled: "Cancelada" };
export function WebhookWorkspace() {
  const { session } = usePrivateWorkspace();
  if (!session) return <PrivateWorkspaceAccess />;
  return <WebhookWorkspaceSession key={JSON.stringify([session.principal.tenant_id, session.principal.principal_id, session.token, session.expiresAt])} />;
}
function WebhookWorkspaceSession() {
  const { session } = usePrivateWorkspace(); const principal = session?.principal; const tenant = principal?.tenant_id ?? "";
  const query = useSearch({ from: "/integrations" });
  const initialCase = query.tenant === tenant ? query.caseId ?? "" : "";
  const manager = !!principal && (principal.permissions.includes("*") || principal.permissions.includes("webhook:manage"));
  const [configuration, setConfiguration] = useState<WebhookConfiguration | null>(null); const [subscriptions, setSubscriptions] = useState<WebhookSubscription[]>([]); const [deliveries, setDeliveries] = useState<WebhookDelivery[]>([]);
  const [eventType, setEventType] = useState<WebhookEventType>("case.revision.changed");
  const [loaded, setLoaded] = useState(false); const [caseId, setCaseId] = useState(""); const [endpoint, setEndpoint] = useState(""); const [title, setTitle] = useState(""); const [acknowledged, setAcknowledged] = useState(false); const [reason, setReason] = useState("");
  const [secret, setSecret] = useState(""); const [attempts, setAttempts] = useState<WebhookAttempt[]>([]); const [attemptId, setAttemptId] = useState(""); const [message, setMessage] = useState(""); const [busy, setBusy] = useState(false);
  const locked = useRef(false);
  const epoch = useRef(0); const identity = principal ? `${tenant}:${principal.principal_id}` : "";
  useEffect(() => { epoch.current += 1; setConfiguration(null); setSubscriptions([]); setDeliveries([]); setLoaded(false); setCaseId(initialCase); setEndpoint(""); setTitle(""); setAcknowledged(false); setReason(""); setSecret(""); setAttempts([]); setAttemptId(""); setMessage(""); setBusy(false); return () => { epoch.current += 1; }; }, [identity, initialCase]);
  const refresh = async (version: number) => { if (!session) return; const [config, subs, events] = await Promise.all([webhookConfiguration(session.token), webhookSubscriptions(session.token, tenant), webhookDeliveries(session.token, tenant)]); if (version === epoch.current) { setConfiguration(config); setSubscriptions(subs); setDeliveries(events); setLoaded(true); setEndpoint(current => config.endpoints.some(value => value.key === current) ? current : config.endpoints[0]?.key ?? ""); } };
  const run = async (action: (version: number) => Promise<void>) => { if (locked.current) return; locked.current = true; const version = epoch.current; setBusy(true); setMessage(""); try { await action(version); } catch (error) { if (version === epoch.current) { setSecret(""); setSubscriptions([]); setDeliveries([]); setAttempts([]); setAttemptId(""); setLoaded(false); setConfiguration(null); setMessage(error instanceof Error && /^[A-Z_0-9]+$/.test(error.message) ? `No se confirmó la operación (${error.message}). Si hubo una escritura, conserva la solicitud y recupera su resultado antes de cambiarla.` : "No se confirmó la operación. Consulta el resultado guardado antes de repetir una escritura."); } } finally { locked.current = false; if (version === epoch.current) setBusy(false); } };
  useEffect(() => {
    if (!session || !manager) return;
    const version = epoch.current;
    if (!loaded && !busy && !message) void run(refresh);
    if (!loaded || busy || deliveries.length >= 50) return;
    const timer = window.setInterval(async () => {
      if (document.hidden || locked.current || version !== epoch.current) return;
      try {
        const events = await webhookDeliveries(session.token, tenant);
        if (!locked.current && version === epoch.current) setDeliveries(events);
      } catch {
        if (version === epoch.current) setMessage("No se pudo actualizar la lista. Vuelve a consultar las entregas.");
      }
    }, 20000);
    return () => window.clearInterval(timer);
  }, [identity, initialCase, manager, loaded, busy, message, deliveries.length]);
  if (!session) return <PrivateWorkspaceAccess />;
  if (!manager) return <Panel title="Webhooks firmados"><p>Esta integración requiere permiso de administración de webhooks de la organización.</p></Panel>;
  return <Panel title="Webhooks firmados por caso">
    <p>Envía eventos futuros de un caso a un receptor aprobado. Elige todas sus revisiones guardadas o solo cambios significativos detectados por una vigilancia. El mensaje contiene el identificador del caso, la revisión y su huella; no contiene notas, documentos ni nombres. El receptor debe validar la firma y descartar eventos repetidos.</p>
    <div className="action-row"><button disabled={busy} onClick={() => void run(refresh)}>Consultar configuración y entregas</button><button disabled={busy} onClick={() => void run(async version => { const recovered = await recoverWebhook(session.token, tenant, principal!.principal_id, () => version === epoch.current); if (version !== epoch.current) return; setMessage(recovered.action === "create" ? `Suscripción guardada: ${"subscription_id" in recovered.value ? recovered.value.subscription_id : ""}. El secreto no puede recuperarse. Si se perdió, revoca la suscripción y crea otra.` : "Operación guardada recuperada y consultada nuevamente."); await refresh(version); })}>Recuperar operación pendiente</button></div>
    {!configuration ? <p>Consulta la configuración para ver los receptores habilitados.</p> : !configuration.configured || !configuration.endpoints.length ? <p>No hay un receptor habilitado para esta organización. Un operador debe configurar una dirección HTTPS aprobada y la clave de cifrado. Las entregas externas permanecen deshabilitadas hasta entonces.</p> : <form className="case-search" onSubmit={event => { event.preventDefault(); void run(async version => { const result = await mutateWebhook(session.token, tenant, principal!.principal_id, { action: "create", body: { case_id: caseId.trim(), endpoint_key: endpoint, title, acknowledged: true, ...(eventType === "watch.change.detected" ? { event_type: eventType } : {}) } }, () => version === epoch.current); if (version !== epoch.current) return; setAcknowledged(false); setSecret(endpoint === "traza" ? "" : result.signing_secret ?? ""); setMessage(endpoint === "traza" ? "Entregas automáticas activadas. Traza gestiona la firma y registra cada recibo." : "Suscripción creada. Guarda el secreto en el gestor seguro del receptor."); await refresh(version); }); }}>
      <label>Identificador del caso<input value={caseId} required maxLength={160} onChange={event => { setCaseId(event.target.value); setAcknowledged(false); }} /></label>
      <label>Nombre de la suscripción<input value={title} required maxLength={160} onChange={event => setTitle(event.target.value)} /></label>
      <label>Evento<select value={eventType} onChange={event => { setEventType(event.target.value as WebhookEventType); setAcknowledged(false); }}><option value="case.revision.changed">Todas las revisiones guardadas del caso</option><option value="watch.change.detected">Solo cambios significativos de vigilancia</option></select></label>
      {eventType === "watch.change.detected" ? <p>Incluye cambio, vigilancia, versión, huellas y revisiones comparadas. No notifica revisiones internas, actualizaciones sin cambios ni ausencias desconocidas. No envía eventos anteriores.</p> : null}
      <label>Receptor aprobado<select value={endpoint} onChange={event => { setEndpoint(event.target.value); setAcknowledged(false); }}>{configuration.endpoints.map(value => <option key={value.key} value={value.key}>{value.key} · {value.host}</option>)}</select></label>
      {endpoint === "traza" ? <p>El receptor de Traza verifica la firma y guarda un recibo por evento. Solo se enviarán cambios futuros. Puedes revocar el permiso en Suscripciones.</p> : null}
      <label><input type="checkbox" required checked={acknowledged} onChange={event => setAcknowledged(event.target.checked)} />Autorizo el envío de los identificadores y revisiones de este caso al receptor seleccionado.</label>
      <button className="button button-primary" disabled={busy || !acknowledged}>{endpoint === "traza" ? "Activar entregas automáticas" : "Crear suscripción y secreto"}</button>
    </form>}
    {secret ? <div><label>Secreto de firma, disponible solo ahora<input type="password" value={secret} readOnly autoComplete="off" onFocus={event => event.target.select()} /></label><p>Guárdalo antes de abandonar esta pantalla. No se conserva en el almacenamiento del navegador.</p><button onClick={() => setSecret("")}>Ocultar y descartar secreto</button></div> : null}
    <label>Razón para revocar o reintentar una entrega agotada<textarea value={reason} minLength={10} maxLength={1000} onChange={event => setReason(event.target.value)} /></label>
    <h3>Suscripciones</h3>{loaded && !subscriptions.length ? <p>No hay suscripciones en esta página.</p> : null}
    <ul>{subscriptions.map(value => <li key={value.subscription_id}><strong>{value.title}</strong> · {value.revoked_at ? "Revocada" : "Registrada"}<p>{value.subscription_id} · caso {value.case_id} · receptor {value.endpoint_key} · {value.event_type === "watch.change.detected" ? "Cambios significativos de vigilancia" : "Todas las revisiones del caso"}</p>{!value.revoked_at ? <button disabled={busy || reason.trim().length < 10} onClick={() => void run(async version => { await mutateWebhook(session.token, tenant, principal!.principal_id, { action: "revoke", resourceId: value.subscription_id, body: { reason } }, () => version === epoch.current); if (version === epoch.current) { setSecret(""); setMessage("Suscripción revocada. Un envío ya iniciado puede terminar; su resultado queda registrado."); } await refresh(version); })}>Revocar</button> : null}</li>)}</ul>
    <button disabled={busy || subscriptions.length < 50} onClick={() => void run(async version => { const values = await webhookSubscriptions(session.token, tenant, subscriptions.at(-1)!.subscription_id); if (version === epoch.current) setSubscriptions(values); })}>Siguientes suscripciones</button>
    <h3>Entregas y recibos</h3><p>Los estados corresponden a intentos guardados. Una respuesta HTTP aceptada confirma recepción, no el procesamiento final del receptor. Hay cinco intentos automáticos por ciclo y un máximo de dos reintentos manuales del ciclo.</p>
    {loaded && !deliveries.length ? <p>No hay entregas visibles en esta página. Solo los eventos seleccionados posteriores a la suscripción generan entregas.</p> : null}
    <ul>{deliveries.map(value => <li key={value.delivery_id}><strong>{states[value.state]}</strong><p>{value.delivery_id} · evento {value.event_id} · caso {value.case_id} · revisión del caso {value.revision}{value.change ? ` · cambio ${value.change.change_id} · versión ${value.change.version}` : ""} · intentos {value.attempts}/15 · ciclos adicionales {value.redrives}/2</p>{value.state === "pending" ? <p>Elegible desde {new Date(value.next_attempt_at).toLocaleString()}.</p> : null}{value.last_error ? <p>Resultado: {value.last_error}{value.last_http_status ? ` · HTTP ${value.last_http_status}` : ""}</p> : null}<button disabled={busy} onClick={() => void run(async version => { const values = await webhookAttempts(session.token, tenant, value); if (version === epoch.current) { setAttempts(values); setAttemptId(value.delivery_id); } })}>Ver intentos</button>{value.state === "dead" && value.redrives < 2 ? <button disabled={busy || reason.trim().length < 10} onClick={() => void run(async version => { await mutateWebhook(session.token, tenant, principal!.principal_id, { action: "redrive", resourceId: value.delivery_id, body: { reason } }, () => version === epoch.current); if (version === epoch.current) setMessage("Ciclo adicional guardado. La entrega conserva el mismo identificador de evento."); await refresh(version); })}>Reintentar ciclo con la razón indicada</button> : null}</li>)}</ul>
    <button disabled={busy || deliveries.length < 50} onClick={() => void run(async version => { const values = await webhookDeliveries(session.token, tenant, deliveries.at(-1)!.delivery_id); if (version === epoch.current) setDeliveries(values); })}>Siguientes entregas</button>
    {attemptId ? <div><h3>Intentos de {attemptId}</h3>{!attempts.length ? <p>Aún no se ha iniciado ningún intento.</p> : <ol>{attempts.map(value => <li key={value.attempt}>Intento {value.attempt}: {value.outcome} · {new Date(value.started_at).toLocaleString()}{value.http_status ? ` · HTTP ${value.http_status}` : ""}{value.error_code ? ` · ${value.error_code}` : ""}</li>)}</ol>}</div> : null}
    {message ? <p role="status">{message}</p> : null}
  </Panel>;
}
