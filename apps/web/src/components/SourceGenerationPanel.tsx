import { useCallback, useEffect, useRef, useState } from "react";
import { generationPage, generationPreview, pendingGeneration, promoteGeneration, reconcileGeneration, retryGeneration, stageRetainedGeneration, type GenerationPage, type GenerationPreview, type GenerationSession } from "../source-generations";
import { OperationsError, formatDate, formatInteger } from "./OperationsCommon";
import { LoadingState, Panel } from "./ui";

/** Parent keys this panel by tenant, actor and token so responses never cross a session. */
export function SourceGenerationPanel({ session }: { session: GenerationSession }) {
  const [page, setPage] = useState<GenerationPage | null>(null), [review, setReview] = useState<GenerationPreview | null>(null);
  const [reason, setReason] = useState(""), [error, setError] = useState<unknown>(null), [busy, setBusy] = useState(false), [message, setMessage] = useState("");
  const [pending, setPending] = useState(() => pendingGeneration(session));
  const alive = useRef(true), locked = useRef(false), request = useRef(0);
  useEffect(() => { alive.current = true; return () => { alive.current = false; request.current += 1; }; }, []);
  const load = useCallback(async (before?: string) => {
    const sequence = ++request.current;
    const value = await generationPage(session, before);
    if (alive.current && sequence === request.current) { setPage(value); setReview(null); }
  }, [session.token, session.tenant, session.actor]); // primitive session binding
  useEffect(() => { void load().catch(error => { if (alive.current) setError(error); }); }, [load]);
  async function run(action: () => Promise<void>) {
    if (locked.current || !alive.current) return;
    locked.current = true; setBusy(true); setError(null); setMessage("");
    try { await action(); } catch (error) { if (alive.current) setError(error); }
    finally { if (alive.current) { setBusy(false); setPending(pendingGeneration(session)); } locked.current = false; }
  }
  return <Panel className="source-generation-panel" title="Generaciones del directorio de Supersociedades">
    <p>Una generación preparada no cambia los resultados. Publicar conserva la anterior y exige la aprobación vigente del contrato de significado exacto. No incluye RUES, finanzas ni una confirmación de identidad.</p>
    {error ? <OperationsError error={error} /> : null}
    {!page && !error ? <LoadingState label="Leyendo generaciones retenidas" /> : null}
    {page ? <>
      <p>Versión publicada: <strong>{page.head.version}</strong>. {page.head.current_generation_id ? "El catálogo controla la generación servida; un archivo ausente o inválido detiene esa fuente." : "Aún se usa el archivo histórico. La primera publicación activa el control por catálogo."}</p>
      <details><summary>Identidades publicadas</summary><p>Actual: <code>{page.head.current_generation_id ?? "Sin adopción"}</code></p><p>Anterior: <code>{page.head.previous_generation_id ?? "Ninguna"}</code></p></details>
      <button className="button button-secondary" disabled={busy || Boolean(pending)} onClick={() => void run(async () => { await stageRetainedGeneration(session, () => alive.current); await load(); if (alive.current) setMessage("Copia candidata retenida. La publicación no cambió."); })}>Preparar copia del archivo retenido</button>
      <p className="muted">Esta acción no consulta al proveedor. Una actualización de la fuente requiere primero el trabajo de lectura acotado del operador.</p>
      <div className="table-scroll"><table className="data-table"><caption>Copias inmutables retenidas</caption><thead><tr><th>Preparada</th><th>Observaciones</th><th>Estado</th><th>Acción</th></tr></thead><tbody>{page.items.map(item => <tr key={item.generation_id}><td>{formatDate(item.staged_at)}<details><summary>Huella y cobertura</summary><code>{item.generation_id}</code><p>Fuente observada: {formatDate(item.observed_at)} · {formatInteger(item.candidate_count)} candidatos.</p><code>{item.artifact_sha256}</code></details></td><td>{formatInteger(item.retained_observations)}</td><td>{item.generation_id === page.head.current_generation_id ? "Actual" : item.generation_id === page.head.previous_generation_id ? "Anterior" : "Retenida"}</td><td>{item.generation_id !== page.head.current_generation_id ? <button className="button button-secondary" disabled={busy || Boolean(pending)} onClick={() => void run(async () => { const sequence = ++request.current; setReview(null); const value = await generationPreview(session, item.generation_id, item.generation_id === page.head.previous_generation_id ? "rollback" : "promote"); if (alive.current && sequence === request.current) { setReview(value); setReason(""); } })}>{item.generation_id === page.head.previous_generation_id ? "Revisar reversión" : "Revisar publicación"}</button> : null}</td></tr>)}</tbody></table></div>
      <div className="actions-row"><button className="button button-secondary" disabled={busy} onClick={() => void run(() => load())}>Actualizar lista</button>{page.next_before ? <button className="button button-secondary" disabled={busy} onClick={() => void run(() => load(page.next_before!))}>Ver anteriores</button> : null}</div>
    </> : null}
    {pending ? <div role="status" className="work-message"><p>Hay una publicación sin confirmar. Recuperar verifica el recibo del catálogo y completa su registro de auditoría; no vuelve a publicar.</p><button className="button button-secondary" disabled={busy} onClick={() => void run(async () => { const value = await reconcileGeneration(session, () => alive.current); await load(); if (alive.current) setMessage(value.audit_projection === "recorded" ? `Recibo recuperado: versión ${value.receipt.version}.` : "Catálogo confirmado; auditoría pendiente de recuperación."); })}>Recuperar publicación</button><button className="button button-secondary" disabled={busy} onClick={() => void run(async () => { const value = await retryGeneration(session, () => alive.current); await load(); if (alive.current) setMessage(value.audit_projection === "recorded" ? `Misma operación confirmada: versión ${value.receipt.version}.` : "Catálogo confirmado; auditoría pendiente."); })}>Reintentar la misma operación</button><p className="muted">El reintento conserva la clave, generación, versión y razón originales. Si otro operador cambió la publicación, el servidor lo rechaza.</p></div> : null}
    {review && !pending ? <form onSubmit={event => { event.preventDefault(); void run(async () => { const value = await promoteGeneration(session, review, reason, () => alive.current); await load(); if (alive.current) setMessage(value.audit_projection === "recorded" ? `Publicación confirmada: versión ${value.receipt.version}.` : "Publicación confirmada en catálogo; auditoría pendiente de recuperación."); }); }}><fieldset className="work-fieldset work-form-grid" disabled={busy}><legend>{review.action === "rollback" ? "Revertir a la generación anterior exacta" : "Publicar la generación revisada"}</legend><p className="work-wide">Versión revisada: {review.head.version}. Observaciones: {formatInteger(review.generation.retained_observations)}. Fuente observada: {formatDate(review.generation.observed_at)}.</p><details className="work-wide"><summary>Recibo de validación</summary><code>{review.sha256}</code><p>Contrato: <code>{review.generation.contract.meaning_contract_sha256}</code></p><p>Archivo: <code>{review.generation.artifact_sha256}</code></p></details><label className="work-wide">Razón de la decisión<textarea required minLength={10} maxLength={2000} value={reason} onChange={event => setReason(event.target.value)} /></label><button className="button button-primary" type="submit">{review.action === "rollback" ? "Confirmar reversión" : "Confirmar publicación"}</button></fieldset></form> : null}
    {message ? <p role="status">{message}</p> : null}
  </Panel>;
}
