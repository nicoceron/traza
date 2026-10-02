import { useEffect, useRef, useState } from "react";
import { changeAccessFailure, readChangeHistory, readChangeRevision, type ChangeHistoryEntry, type ChangeRevision } from "../change-inbox";
import { repeatLabels, type RepeatScope } from "../repeated-work";

const events = { legacy_baseline: "Punto de partida heredado", detected: "Cambio detectado", reviewed: "Revisión o asignación registrada", recurred: "Reaparición automática" };
export function ChangeHistoryRecord({ value }: { value: ChangeHistoryEntry }) {
  return <><strong>Versión {value.version} · {events[value.event]}</strong><p>{repeatLabels[value.state]} · responsable {value.owner}</p>
    {value.event === "legacy_baseline" ? <p>Solo se conservó este estado al incorporar el historial. No se reconstruyen revisiones anteriores ni su autor o fecha.</p> : <p>{value.principal_id} · {value.recorded_at}</p>}
    {value.receipt ? <p>Constancia histórica: {value.receipt}</p> : null}
    {value.acknowledged_by ? <p>Reconocimiento de esta versión: {value.acknowledged_by} · {value.acknowledged_at}</p> : null}
    <p>Evidencia de caso: revisiones {value.before_revision} → {value.after_revision}. Este registro histórico no acepta una reaparición posterior.</p>
  </>;
}
/** Parent key includes change version and session; late requests cannot replace a new selection. */
export function ChangeHistory({ token, scope, changeId, caseId, onUnavailable }: { token: string; scope: RepeatScope; changeId: string; caseId: string; onUnavailable?: (error: unknown) => void }) {
  const [items, setItems] = useState<ChangeHistoryEntry[]>([]), [cursor, setCursor] = useState<string | null>(null);
  const [selected, setSelected] = useState<ChangeRevision | null>(null), [busy, setBusy] = useState(false), [error, setError] = useState("");
  const alive = useRef(true), locked = useRef(false);
  const load = async (after?: string) => {
    if (locked.current) return;
    locked.current = true; setBusy(true); setError("");
    try {
      const page = await readChangeHistory(token, scope, changeId, caseId, after);
      if (alive.current) { setItems(old => after ? [...old, ...page.items] : page.items); setCursor(page.next_cursor); }
    } catch (failure) { if (alive.current) { setError("No se pudo verificar el historial. No se interpreta como ausencia de revisiones."); if (changeAccessFailure(failure)) { setItems([]); setSelected(null); onUnavailable?.(failure); } } }
    finally { locked.current = false; if (alive.current) setBusy(false); }
  };
  useEffect(() => { alive.current = true; void load(); return () => { alive.current = false; }; }, []);
  const choose = async (entry: ChangeHistoryEntry) => {
    if (locked.current) return;
    locked.current = true; setBusy(true); setError(""); setSelected(null);
    try { const result = await readChangeRevision(token, scope, entry); if (alive.current) setSelected(result); }
    catch (failure) { if (alive.current) { setError("No se pudo verificar esa versión histórica."); if (changeAccessFailure(failure)) { setItems([]); setSelected(null); onUnavailable?.(failure); } } }
    finally { locked.current = false; if (alive.current) setBusy(false); }
  };
  return <section className="stack min-w-0 [overflow-wrap:anywhere]" aria-label="Historial de revisión del cambio"><h3>Historial de revisión</h3>
    <p>Estados conservados; reconocer o reabrir solo modifica la versión actual. El historial conserva las constancias anteriores.</p>
    {items.map(item => <article key={item.version}><ChangeHistoryRecord value={item} /><button className="button button-secondary" disabled={busy} onClick={() => void choose(item)}>Ver evidencia de versión {item.version}</button></article>)}
    {busy ? <p role="status">Consultando historial…</p> : null}
    {error ? <p role="alert">{error} <button className="button button-secondary" disabled={busy} onClick={() => void load()}>Reintentar historial</button></p> : null}
    {cursor ? <button className="button button-secondary" disabled={busy} onClick={() => void load(cursor)}>Ver revisiones anteriores</button> : null}
    {selected ? <details open><summary>Evidencia conservada de versión {selected.entry.version}</summary><p>Huella verificada: <code className="break-all">{selected.entry.change_sha256}</code></p><pre className="work-json">{JSON.stringify({ before: selected.value.before, after: selected.value.after, added: selected.value.added, changed: selected.value.changed, removed: selected.value.removed, unknown: selected.value.unknown }, null, 2)}</pre></details> : null}
  </section>;
}
