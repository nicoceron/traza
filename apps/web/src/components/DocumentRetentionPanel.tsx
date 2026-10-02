import { useEffect, useRef, useState } from "react";
import { pendingDocumentOperation, type DocumentCurrent, type DocumentView } from "../documents";
import { previewDocumentRetention, readRetentionMetadata, recoverDocumentRetention, retentionBlockers, retentionDocuments, retireSubmittedDocument, type DocumentRetentionPlan, type RetentionScope } from "../document-retention";
import { Panel } from "./ui";

export function DocumentRetentionPanel({ token, scope, disabled = false }: { token: string; scope: RetentionScope; disabled?: boolean }) {
  const [items, setItems] = useState<DocumentView[] | null>(null), [next, setNext] = useState<string | null>(null);
  const [preview, setPreview] = useState<DocumentRetentionPlan | null>(null), [accepted, setAccepted] = useState<DocumentView | null>(null), [latest, setLatest] = useState<DocumentView | null>(null);
  const [confirmation, setConfirmation] = useState(""), [reason, setReason] = useState(""), [message, setMessage] = useState(""), [busy, setBusy] = useState(false);
  const hasPending = () => { try { return Boolean(pendingDocumentOperation(scope.tenant, scope.actor)); } catch { return true; } };
  const [pending, setPending] = useState(hasPending);
  const epoch = useRef(0), locked = useRef(false);
  useEffect(() => { epoch.current += 1; locked.current = false; return () => { epoch.current += 1; }; }, []);
  const run = async (work: (current: DocumentCurrent) => Promise<void>) => {
    if (locked.current || disabled) return;
    locked.current = true; const attempt = epoch.current; const current = () => epoch.current === attempt;
    setBusy(true); setMessage(""); setPreview(null); setAccepted(null); setLatest(null); setConfirmation(""); setReason("");
    try { await work(current); }
    catch (error) { if (current()) { setItems(null); setNext(null); setPreview(null); setAccepted(null); setLatest(null); setMessage(error instanceof Error && error.message === "DOCUMENT_RETENTION_PLAN_CHANGED" && !hasPending() ? "El plan cambió y esta operación no fue admitida. Consulta los documentos y revisa un nuevo plan antes de confirmar." : error instanceof Error ? `No se confirmó el estado (${error.message}). Consulta el recibo original antes de preparar otra eliminación.` : "No se confirmó el estado. Recupera el recibo original."); } }
    finally { if (current()) { locked.current = false; setBusy(false); setPending(hasPending()); } }
  };
  const load = (after?: string) => run(async current => { const page = await retentionDocuments(token, scope, after, current); if (current()) { setItems(page.items); setNext(page.next_cursor); } });
  const show = async (value: DocumentView, current: DocumentCurrent) => {
    const now = await readRetentionMetadata(token, scope, value.document.document_id, current);
    if (current()) { setAccepted(value); setLatest(now); setMessage("Recibo original verificado y estado actual consultado."); }
  };
  return <Panel title="Retención de documentos entregados">
    <p>Elimina un archivo entregado cuando el caso esté restringido, su retención haya vencido y no tenga conservaciones activas. Se retiran el nombre y todos los textos y valores extraídos administrados de ese archivo. Permanecen los hashes y las revisiones de entrega, caso e informes, incluidas sus citas. Esto no borra copias descargadas, respaldos ni archivos externos. Una vez admitida, la eliminación no puede cancelarse con una conservación posterior.</p>
    <div className="action-row"><button disabled={busy || disabled} onClick={() => void load()}>Consultar documentos del caso</button>{pending ? <button disabled={busy || disabled} onClick={() => void run(async current => show(await recoverDocumentRetention(token, scope, current), current))}>Recuperar eliminación pendiente</button> : null}</div>
    {pending ? <p role="status">Existe una operación documental pendiente para este actor. Su clave original se conserva; no prepares otra eliminación hasta resolverla.</p> : null}
    {items?.length === 0 ? <p>No hay documentos de solicitudes de contraparte en esta página.</p> : null}
    {items ? <ul>{items.map(item => <li key={item.document.document_id}><code className="hash-text">{item.document.document_id}</code> · revisión {item.document.revision} · {item.document.object.size_bytes} bytes · {item.document.quarantine === "deleted" ? "archivo eliminado" : item.document.quarantine === "deletion_pending" ? "eliminación pendiente" : "archivo retenido"}<button disabled={busy || disabled || pending} onClick={() => void run(async current => { const value = await previewDocumentRetention(token, scope, item.document.document_id, current); if (current()) setPreview(value); })}>Revisar retención de este documento</button>{item.document.deletion ? <button disabled={busy || disabled} onClick={() => void run(async current => { const value = await readRetentionMetadata(token, scope, item.document.document_id, current); if (current()) setLatest(value); })}>Ver estado de eliminación</button> : null}</li>)}</ul> : null}
    {next ? <button disabled={busy || disabled} onClick={() => void load(next)}>Siguiente página de documentos</button> : null}
    {preview ? <div><p>Documento <code className="hash-text">{preview.document_id}</code> · revisión {preview.document_revision} · acceso/retención versión {preview.lifecycle_version} · {preview.object_size_bytes} bytes de archivo · {preview.content_rows} textos privados ({preview.content_bytes} bytes) · {preview.extraction_revisions} revisiones de extracción conservan sus hashes.</p><p>Retención hasta {preview.retain_until ?? "sin fecha"}. Huella del plan: <code className="hash-text">{preview.sha256}</code></p><ul>{preview.blockers.map(blocker => <li key={blocker}>{retentionBlockers[blocker] ?? blocker}</li>)}</ul>{preview.eligible ? <form onSubmit={event => { event.preventDefault(); const selected = preview; const confirmed = confirmation; const why = reason; void run(async current => show(await retireSubmittedDocument(token, scope, selected, confirmed, why, current), current)); }}><label>Escribe el identificador del documento<input value={confirmation} disabled={busy || disabled} onChange={event => setConfirmation(event.target.value)} required /></label><label>Razón de la eliminación<textarea value={reason} minLength={10} maxLength={2000} disabled={busy || disabled} onChange={event => setReason(event.target.value)} required /></label><button disabled={busy || disabled || pending || confirmation !== preview.document_id || reason.trim().length < 10}>Confirmar eliminación de este documento</button></form> : null}</div> : null}
    {accepted ? <p>Admisión retenida: revisión {accepted.document.revision} · huella <code className="hash-text">{accepted.document.sha256}</code>. Texto privado retirado: {accepted.document.deletion?.content_rows_removed} registros.</p> : null}
    {latest?.document.deletion ? <div><p>Documento <code className="hash-text">{latest.document.document_id}</code> · revisión actual {latest.document.revision} · huella <code className="hash-text">{latest.document.sha256}</code></p><p role="status">{latest.document.deletion.object_deleted ? "El almacenamiento confirmó la eliminación del archivo administrado." : "El texto privado fue retirado; la eliminación del archivo sigue pendiente. No se afirma que sus bytes hayan desaparecido."}</p><button disabled={busy || disabled} onClick={() => void run(async current => { const value = await readRetentionMetadata(token, scope, latest.document.document_id, current); if (current()) setLatest(value); })}>Volver a consultar la eliminación</button></div> : null}
    {message ? <p role="status">{message}</p> : null}
  </Panel>;
}
