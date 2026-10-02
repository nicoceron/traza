import { useEffect, useRef, useState } from "react";
import { listPurgePlan, listPurgeReceipt, pendingListPurge, purgeBlockers, purgeListEntries, reconcileListPurge, retryListPurge, type ListPurgePlan, type ListPurgeReceipt, type ListRetentionSession } from "../private-list-retention";
import { ErrorState, Panel } from "./ui";

export function PrivateListRetention({ session, list }: { session: ListRetentionSession; list: string }) {
  const [plan, setPlan] = useState<ListPurgePlan | null>(null), [receipt, setReceipt] = useState<ListPurgeReceipt | null>(null);
  const [pending, setPending] = useState(() => pendingListPurge(session)), [confirmed, setConfirmed] = useState(false), [typedId, setTypedId] = useState("");
  const [busy, setBusy] = useState(false), [error, setError] = useState<Error | null>(null);
  const mounted = useRef(true), locked = useRef(false);
  useEffect(() => { mounted.current = true; return () => { mounted.current = false; }; }, []);
  const isCurrent = () => mounted.current;
  const clearReview = () => { setPlan(null); setReceipt(null); setConfirmed(false); setTypedId(""); };
  async function operate(action: () => Promise<void>) {
    if (locked.current) return; locked.current = true; setBusy(true); setError(null);
    try { await action(); }
    catch (failure) { if (isCurrent()) { clearReview(); setError(failure instanceof Error ? failure : new Error("PRIVATE_LIST_PURGE_FAILED")); } }
    finally { locked.current = false; if (isCurrent()) { setBusy(false); setPending(pendingListPurge(session)); } }
  }
  const accept = (saved: ListPurgeReceipt) => { if (isCurrent()) { setReceipt(saved); setPlan(null); setConfirmed(false); setTypedId(""); } };
  return <Panel title="Conservación del contenido de entradas" subtitle="Solo para listas retiradas cuyo plazo terminó y sin órdenes de conservación en sus casos vinculados.">
    <p>Elimina nombres, NIT, alias, notas, referencias y claves de búsqueda de todas las versiones de las entradas en la base de datos actual. Conserva los datos de administración de la lista, hashes, recibos y evidencia ya incorporada a casos o informes. No elimina copias de seguridad ni recupera archivos descargados.</p>
    {error ? <ErrorState error={error} /> : null}
    {pending ? <div className="stack"><p role="status">Hay una eliminación pendiente de comprobar para <code className="private-list-hash">{pending.list}</code>. Una respuesta perdida no demuestra que falló.</p><div className="action-row"><button type="button" className="button button-primary" disabled={busy} onClick={() => void operate(async () => accept(await reconcileListPurge(session, isCurrent)))}>Recuperar recibo de eliminación</button><button type="button" className="button button-secondary" disabled={busy} onClick={() => void operate(async () => accept(await retryListPurge(session, isCurrent)))}>Reintentar la misma operación</button></div></div> : null}
    <button type="button" className="button button-secondary" disabled={busy || Boolean(pending)} onClick={() => void operate(async () => { clearReview(); const next = await listPurgePlan(session, list); if (!isCurrent()) return; setPlan(next); setConfirmed(false); setTypedId(""); if (next.prior_receipt_sha256) { const saved = await listPurgeReceipt(session, list); if (saved.sha256 !== next.prior_receipt_sha256) throw new Error("PRIVATE_LIST_PURGE_INTEGRITY_INVALID"); accept(saved); } })}>Revisar plan de eliminación</button>
    {plan ? <div className="stack"><dl><dt>Revisiones de entradas</dt><dd>{plan.entry_revisions}</dd><dt>Claves de búsqueda</dt><dd>{plan.match_keys}</dd><dt>Casos vinculados en el historial</dt><dd>{plan.linked_cases}</dd><dt>Órdenes de conservación activas</dt><dd>{plan.active_holds}</dd><dt>Plan verificado</dt><dd><code className="private-list-hash">{plan.sha256}</code></dd></dl>
      {plan.blockers.length ? <ul>{plan.blockers.map(blocker => <li key={blocker}>{purgeBlockers[blocker]}</li>)}</ul> : <form onSubmit={event => { event.preventDefault(); if (confirmed && typedId === list) void operate(async () => accept(await purgeListEntries(session, plan, isCurrent))); }}><fieldset className="stack" disabled={busy || Boolean(pending)}><label className="work-check"><input type="checkbox" checked={confirmed} onChange={event => setConfirmed(event.target.checked)} />Entiendo que el contenido de las entradas no podrá recuperarse desde esta aplicación y que las demás copias y evidencias conservadas requieren un proceso separado.</label><label className="work-field">Escribe el identificador <code className="private-list-hash">{list}</code><input value={typedId} autoComplete="off" onChange={event => setTypedId(event.target.value)} /></label><button type="submit" className="button button-primary" disabled={!confirmed || typedId !== list}>Eliminar contenido de entradas</button></fieldset></form>}
    </div> : null}
    {receipt ? <div role="status"><p>Contenido eliminado de {receipt.entry_payloads_removed} revisiones y {receipt.match_keys_removed} claves de búsqueda. Recibo guardado y verificado el {new Date(receipt.removed_at).toLocaleString("es-CO")}.</p><p>No acredita borrado de copias de seguridad, archivos exportados ni versiones anteriores del registro de la base de datos.</p><code className="private-list-hash">{receipt.sha256}</code></div> : null}
  </Panel>;
}
