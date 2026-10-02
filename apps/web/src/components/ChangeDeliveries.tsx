import { useEffect, useRef, useState } from "react";
import { Link } from "@tanstack/react-router";
import { changeAccessFailure } from "../change-inbox";
import type { RepeatScope } from "../repeated-work";
import { webhookChangeAttempts, webhookChangeDeliveries, type WebhookAttempt, type WebhookDelivery } from "../webhooks";
import { Panel } from "./ui";

const labels = { pending: "Pendiente de entrega", sending: "Intento en curso", delivered: "HTTP aceptado por el receptor", dead: "Intentos agotados", cancelled: "Cancelada" };
export function ChangeDeliveries({ token, scope, changeId, caseId, manager, onUnavailable }: { token: string; scope: RepeatScope; changeId: string; caseId: string; manager: boolean; onUnavailable: (error: unknown) => void }) {
  const [items, setItems] = useState<WebhookDelivery[] | null>(null), [error, setError] = useState(false), [busy, setBusy] = useState(false);
  const [selected, setSelected] = useState<WebhookDelivery | null>(null), [attempts, setAttempts] = useState<WebhookAttempt[] | null>(null);
  const [cursor, setCursor] = useState("");
  const alive = useRef(true), locked = useRef(false);
  useEffect(() => { alive.current = true; return () => { alive.current = false; }; }, []);
  async function run(action: () => Promise<void>) {
    if (locked.current) return;
    locked.current = true; setBusy(true); setError(false); setAttempts(null); setSelected(null);
    try { await action(); }
    catch (failure) { if (alive.current) { setItems(null); setError(true); if (changeAccessFailure(failure)) onUnavailable(failure); } }
    finally { locked.current = false; if (alive.current) setBusy(false); }
  }
  async function load(after = "") {
    setItems(null);
    await run(async () => { const values = await webhookChangeDeliveries(token, scope.tenant, changeId, caseId, after); if (alive.current) { setItems(values); setCursor(after); } });
  }
  return <Panel className="min-w-0 [overflow-wrap:anywhere]" title="Entregas del cambio">
    <p>Las entregas enlazan una versión detectada o recurrente con su huella conservada. Una revisión interna o una reapertura manual no envía otra notificación.</p>
    {!manager ? <p>Consultar recibos externos requiere permiso de administración de webhooks. Esto no indica que existan entregas.</p> : <>
      <p>La cola requiere una suscripción previa a cambios significativos y un programador habilitado. HTTP aceptado confirma recepción, no procesamiento final.</p>
      <div className="action-row"><button className="button button-secondary" disabled={busy} onClick={() => void load()}>Consultar entregas de este cambio</button><Link to="/integrations">Administrar suscripciones</Link></div>
      {busy ? <p role="status">Verificando recibos y autorización actual…</p> : null}
      {error ? <p role="alert">No se pudieron verificar los recibos. Un fallo no significa que no haya entregas.</p> : null}
      {items && !items.length ? <p>No hay entregas de cambios significativos en esta página. No se generan eventos anteriores a una suscripción.</p> : null}
      {items?.length ? <ul className="stack">{items.map(item => <li key={item.delivery_id}><strong>Versión {item.change!.version} · {item.change!.reason === "recurred" ? "Recurrencia" : "Detección"}</strong><p>{labels[item.state]} · intentos {item.attempts}/15 · revisiones del caso {item.change!.before_revision} → {item.change!.after_revision}</p><p>Evento <code>{item.event_id}</code></p><details><summary>Identificadores y huellas de la entrega</summary><p>Entrega <code>{item.delivery_id}</code> · suscripción <code>{item.subscription_id}</code></p><p>Cambio <code>{item.change!.change_sha256}</code></p><p>Historial <code>{item.change!.history_sha256}</code></p><p>Mensaje <code>{item.payload_sha256}</code></p></details><button className="button button-secondary" disabled={busy} onClick={() => void run(async () => { const values = await webhookChangeAttempts(token, scope, item); if (alive.current) { setSelected(item); setAttempts(values); } })}>Verificar versión {item.change!.version} e intentos</button></li>)}</ul> : null}
      {cursor ? <button className="button button-secondary" disabled={busy} onClick={() => void load()}>Primera página de entregas</button> : null}
      {items?.length === 50 ? <button className="button button-secondary" disabled={busy} onClick={() => void load(items.at(-1)!.delivery_id)}>Siguiente página de entregas</button> : null}
      {selected && attempts ? <section aria-label="Intentos de la versión verificada"><h4>Versión {selected.change!.version} y mensaje verificados</h4>{!attempts.length ? <p>No se han iniciado intentos para esta entrega.</p> : <ol>{attempts.map(attempt => <li key={attempt.attempt}>Intento {attempt.attempt} · {attempt.outcome === "accepted" ? "HTTP aceptado" : attempt.outcome === "unknown" ? "Resultado desconocido" : attempt.outcome === "sending" ? "En curso" : attempt.outcome === "cancelled" ? "Cancelado" : "HTTP rechazado"}{attempt.http_status ? ` · HTTP ${attempt.http_status}` : ""}{attempt.error_code ? ` · ${attempt.error_code}` : ""}</li>)}</ol>}</section> : null}
    </>}
  </Panel>;
}
