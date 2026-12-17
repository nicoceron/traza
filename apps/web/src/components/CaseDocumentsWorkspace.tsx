import { useCallback, useEffect, useRef, useState } from "react";
import { corroborationLabels, downloadDocument, extractionLabels, listDocuments, listExtractions, listOwnership, locateQuote, locateExactQuote, mutateDocument, occurrences, pendingDocumentOperation, provenanceLabels, quarantineLabels, readConfig, readDocument, readExtraction, readPage, reasonLabels, reconcileDocument, reviewLabels, uploadDocument, validateDocument, validateExtraction, validateOwnership, validateTable, type DocumentCurrent, type CorroborationLink, type DocumentConfig, type DocumentView, type ExtractionView, type OwnershipContent, type OwnershipRevision, type OwnershipSummary, type OwnershipTable, type PageText } from "../documents";
import { issuedSchema, listRequests, listTemplates, previewTemplate, readSubmission, statusLabels, validateRequest, type Receipt, type Requirements, type RequestView, type TemplateRevision } from "../kyb";
import type { Work } from "../workflows";
import { ExtractionHistory } from "./ExtractionHistory";
import { TableEditor } from "./OwnershipTableEditor";
import { Badge, CoverageNotice, EmptyState, Panel } from "./ui";

type Props = { work: Work; token: string; tenant: string; principal: string; permissions: string[]; disabled: boolean; onCaseChanged: (current?: DocumentCurrent) => Promise<void>; onEvidenceChanging?: () => void };
const can = (permissions: string[], value: string) => permissions.includes("*") || permissions.includes(value);
const errors: Record<string, string> = {
  DOCUMENT_RECONCILE_REQUIRED: "Hay una operación pendiente de comprobar. Reconcíliala antes de iniciar otra.",
  DOCUMENT_HOLD_ACTIVE: "Una retención activa preserva los documentos de este caso. Libérala en Retención e informes antes de eliminar.",
  DOCUMENT_SUBMITTED: "Un documento enviado por la contraparte solo se elimina con la retención del caso completo.",
  DOCUMENT_NOT_RELEASED: "Solo un documento limpio según el antivirus puede abrirse, extraerse o revisarse.",
  DOCUMENT_VERSION_CONFLICT: "El documento cambió. Actualiza los estados y revisa antes de repetir.",
  DOCUMENT_STORAGE_NOT_CONFIGURED: "El almacenamiento privado de documentos no está configurado en este entorno.",
  DOCUMENT_STORAGE_FAILED: "No se guardó el archivo. Conserva el original. Si el problema continúa, pide a soporte que revise la capacidad de almacenamiento.",
  CASE_DOCUMENT_LIMIT: "Este caso alcanzó el límite de 200 documentos.",
  UPLOAD_TYPE_NOT_ALLOWED: "Solo se aceptan PDF, PNG o JPEG cuyo nombre y tipo coincidan con el contenido.",
  UPLOAD_TOO_LARGE: "El archivo supera el límite de 10 MB.", UPLOAD_EMPTY: "El archivo está vacío.",
  LOCATOR_TEXT_MISMATCH: "La cita no coincide con la capa de texto en esa posición. Copia el texto exacto de la página.",
  PAGE_TEXT_UNAVAILABLE: "No hay capa de texto verificada; usa transcripción manual.",
  EXTRACTION_VERSION_CONFLICT: "El valor cambió. Actualiza los estados y vuelve a abrir la corrección.",
  EXTRACTION_UNCHANGED: "No hay cambios en el valor ni en su evidencia.",
  DOCUMENT_SCOPE_CHANGED: "La sesión cambió; vuelve a abrir el caso.",
  DOCUMENT_PENDING_CHANGED: "Hay otra operación pendiente; compruébala antes de continuar.",
  EXTRACTION_FIELD_INVALID: "Ese campo no fue parte de la solicitud del documento.",
  INDEPENDENT_REVIEW_REQUIRED: "Otro revisor debe aceptar o corroborar lo que registraste.",
  CORROBORATION_LINK_INVALID: "La evidencia de corroboración cambió o no pertenece a este caso.",
  REVIEW_STATE_UNCHANGED: "Elige un estado de revisión distinto.",
  SCANNER_NOT_CONFIGURED: "El antivirus no está configurado en este entorno.",
  COUNTERPARTY_PORTAL_DISABLED: "El portal de contrapartes no está configurado en este entorno.",
  KYB_LINK_ALREADY_ISSUED: "La solicitud ya fue emitida y su enlace se mostró una sola vez. Si se perdió, revócala y emite otra.",
  KYB_REQUEST_EMPTY: "Ningún requisito de la plantilla aplica al contexto declarado del caso.",
  KYB_TEMPLATE_EXPIRED: "Esa versión de plantilla ya no está vigente.",
  KYB_REQUEST_CLOSED: "La solicitud ya está cerrada.",
  VERSION_CONFLICT: "El caso cambió. Recarga el caso antes de emitir la solicitud.",
  OWNERSHIP_TOTAL_EXCEEDS_100: "La suma declarada para una misma base supera 100 %.", OWNERSHIP_CYCLE: "La cadena de participaciones forma un ciclo.",
  OWNERSHIP_TARGET_NOT_ENTITY: "Solo una entidad puede recibir participaciones.", OWNERSHIP_HOLDING_DUPLICATE: "Hay participaciones repetidas con la misma base.",
  OWNERSHIP_PARTY_UNKNOWN: "Una participación menciona una parte inexistente.", OWNERSHIP_CITATION_REQUIRED: "Una referencia a un registro oficial requiere la cita exacta.",
  OWNERSHIP_UNCHANGED: "No hay cambios en la declaración.",
  PRIVATE_STORAGE_FULL: "No hay espacio suficiente para guardar el documento. Contacta a soporte.",
  PERMISSION_DENIED: "Tu rol no permite esta acción.",
};
function message(failure: unknown) { const code = failure instanceof Error ? failure.message : ""; return errors[code] ?? (/^[A-Z_0-9]+$/.test(code) ? `No se completó la operación (${code}).` : "No se completó la operación. Revisa los datos e intenta de nuevo."); }
function useOperation() {
  const [busy, setBusy] = useState(false); const [error, setError] = useState(""); const [notice, setNotice] = useState("");
  const epoch = useRef(0), locked = useRef<number | null>(null);
  useEffect(() => () => { epoch.current += 1; locked.current = null; }, []);
  const run = useCallback(async (work: (current: DocumentCurrent) => Promise<void>) => {
    if (locked.current !== null) return;
    const version = epoch.current; locked.current = version;
    const current = () => epoch.current === version;
    setBusy(true); setError(""); setNotice("");
    try { await work(current); } catch (failure) { if (current()) setError(message(failure)); }
    finally { if (current()) { locked.current = null; setBusy(false); } }
  }, []);
  return { busy, error, notice, setNotice, run };
}
function Status({ error, notice, busy }: { error: string; notice: string; busy: boolean }) {
  // Move keyboard and screen-reader focus to a new failure, even when it appears above the form.
  const alert = useRef<HTMLParagraphElement>(null);
  useEffect(() => { if (error) alert.current?.focus(); }, [error]);
  return <>{error ? <p className="work-message work-error" role="alert" tabIndex={-1} ref={alert}>{error}</p> : null}{notice ? <p className="work-message" role="status">{notice}</p> : null}{busy ? <p role="status">Procesando y verificando…</p> : null}</>;
}
function Pending({ tenant, principal, token, busy, run, onDone }: { tenant: string; principal: string; token: string; busy: boolean; run: (work: (current: DocumentCurrent) => Promise<void>) => Promise<void>; onDone: (current: DocumentCurrent) => Promise<void> }) {
  const [, refresh] = useState(0);
  let marker = null;
  try { marker = pendingDocumentOperation(tenant, principal); } catch { marker = null; }
  if (!marker) return null;
  return <Panel title="Operación pendiente de comprobar"><p>Se conserva solo su clave. Una conexión interrumpida no prueba que el guardado falló; reconcilia antes de repetir.</p><button className="button button-secondary" type="button" disabled={busy} onClick={() => void run(async current => { await reconcileDocument(token, tenant, principal, current); refresh(value => value + 1); await onDone(current); })}>Reconciliar operación</button></Panel>;
}
const size = (bytes: number) => bytes >= 1048576 ? `${(bytes / 1048576).toFixed(1)} MB` : `${Math.max(1, Math.round(bytes / 1024))} KB`;
const when = (value: string | null) => value ? new Date(value).toLocaleString("es-CO") : "—";
const tone = (state: string) => state === "clean" ? "success" : state === "infected" ? "danger" : ["deleted", "deletion_pending"].includes(state) ? "neutral" : "warning";

function evidenceLinks(work: Work, documents: DocumentView[], extractions: ExtractionView[], requests: RequestView[], exclude?: string) {
  const links: { label: string; link: CorroborationLink }[] = work.evidence.map(e => ({ label: `Evidencia del caso · ${e.kind} · ${e.source_identity}`, link: { kind: "case_evidence", reference_id: e.evidence_id, reference_sha256: e.sha256 } }));
  documents.filter(d => d.document.quarantine === "clean" && d.document.document_id !== exclude).forEach(d => links.push({ label: `Documento · ${d.display_name ?? d.document.document_id}`, link: { kind: "document", reference_id: d.document.document_id, reference_sha256: d.document.object.sha256 } }));
  extractions.filter(x => x.extraction.extraction_id !== exclude).forEach(x => links.push({ label: `Valor registrado · ${x.extraction.label}`, link: { kind: "extraction", reference_id: x.extraction.extraction_id, reference_sha256: x.extraction.sha256 } }));
  requests.filter(r => r.request.receipt_id && r.request.submission_sha256).forEach(r => links.push({ label: `Envío · ${r.request.recipient.organization} · ${r.request.receipt_id}`, link: { kind: "submission", reference_id: r.request.receipt_id!, reference_sha256: r.request.submission_sha256! } }));
  return links;
}
function ReviewForm({ onSubmit, options, busy, subject }: { onSubmit: (value: { review: keyof typeof reviewLabels; corroboration: keyof typeof corroborationLabels; links: CorroborationLink[]; rationale: string }) => void; options: { label: string; link: CorroborationLink }[]; busy: boolean; subject: string }) {
  const [reviewState, setReview] = useState<keyof typeof reviewLabels>("accepted"); const [state, setState] = useState<keyof typeof corroborationLabels>("not_corroborated");
  const [chosen, setChosen] = useState<string[]>([]); const [rationale, setRationale] = useState("");
  return <form className="stack" aria-label={`Revisar ${subject}`} onSubmit={event => { event.preventDefault(); onSubmit({ review: reviewState, corroboration: state, links: options.filter(o => chosen.includes(o.link.reference_id)).map(o => o.link), rationale }); }}>
    <div className="work-form-grid">
      <label>Revisión humana<select value={reviewState} onChange={e => setReview(e.target.value as typeof reviewState)}>{Object.entries(reviewLabels).filter(([k]) => k !== "unreviewed").map(([k, v]) => <option key={k} value={k}>{v}</option>)}</select></label>
      <label>Corroboración<select value={state} onChange={e => setState(e.target.value as typeof state)}>{Object.entries(corroborationLabels).map(([k, v]) => <option key={k} value={k}>{v}</option>)}</select></label>
      <label className="work-wide">Razonamiento (mínimo 10 caracteres)<textarea required minLength={10} maxLength={2000} rows={2} value={rationale} onChange={e => setRationale(e.target.value)} /></label>
    </div>
    {state !== "not_corroborated" ? <fieldset className="work-fieldset"><legend>Evidencia que corrobora o contradice (del mismo caso)</legend>{options.length ? options.map(o => <label className="work-check" key={o.link.kind + o.link.reference_id}><input type="checkbox" checked={chosen.includes(o.link.reference_id)} onChange={e => setChosen(prior => e.target.checked ? [...prior, o.link.reference_id].slice(0, 10) : prior.filter(v => v !== o.link.reference_id))} /> {o.label}</label>) : <p>No hay evidencia disponible en este caso.</p>}</fieldset> : null}
    <p>La revisión y la corroboración no cambian el origen: una declaración revisada sigue siendo una declaración.</p>
    <button className="button button-primary" disabled={busy}>Registrar revisión</button>
  </form>;
}

export function DocumentsTab({ work, token, tenant, principal, permissions, disabled, onCaseChanged, onEvidenceChanging }: Props) {
  const { busy, error, notice, setNotice, run } = useOperation();
  const [config, setConfig] = useState<DocumentConfig | null>(null); const [documents, setDocuments] = useState<DocumentView[]>([]);
  const [extractions, setExtractions] = useState<ExtractionView[]>([]); const [requests, setRequests] = useState<RequestView[]>([]);
  const [selected, setSelected] = useState<string>(""); const [page, setPage] = useState(1); const [text, setText] = useState<PageText | null>(null);
  const [file, setFile] = useState<File | null>(null); const [origin, setOrigin] = useState<"customer_record" | "counterparty_declaration">("customer_record");
  const [loaded, setLoaded] = useState(false);
  const canWrite = can(permissions, "case:write"), canReview = can(permissions, "case:review"), canDelete = can(permissions, "case:lifecycle");
  const load = useCallback(async (current: DocumentCurrent = () => true) => {
    const [nextConfig, page, values, sent] = await Promise.all([readConfig(token), listDocuments(token, tenant, work.case_id), listExtractions(token, tenant, work.case_id), listRequests(token, tenant, work.case_id)]);
    if (!current()) return;
    setConfig(nextConfig); setDocuments(page.items); setExtractions(values); setRequests(sent); setLoaded(true);
  }, [token, tenant, work.case_id]);
  useEffect(() => { void run(load); }, [load, run]);
  const changeEvidence = (action: (current: DocumentCurrent) => Promise<void>) => {
    onEvidenceChanging?.();
    return run(async current => { await action(current); if (current()) await onCaseChanged(current); });
  };
  const current = documents.find(d => d.document.document_id === selected) ?? null;
  const doc = current?.document ?? null;
  useEffect(() => {
    if (doc?.quarantine === "clean") setNotice("El antivirus verificó el archivo. Ya puedes descargarlo.");
    if (doc?.quarantine === "infected") setNotice("El antivirus bloqueó el archivo.");
  }, [doc?.quarantine, setNotice]);
  const processing = !!doc && (["received", "scanning", "deletion_pending"].includes(doc.quarantine) ||
    ["queued", "running"].includes(doc.extraction.status));
  useEffect(() => {
    if (!processing || !selected || busy || disabled) return;
    let stopped = false;
    let timer: number;
    async function update() {
      try {
        if (document.hidden) return;
        const view = await readDocument(token, tenant, selected);
        if (stopped || view.document.case_id !== work.case_id) return;
        setDocuments(items => items.map(item =>
          item.document.document_id === selected && item.document.revision < view.document.revision ? view : item));
      } catch {
        if (!stopped) setNotice("No se pudo actualizar el documento. Usa Actualizar estados para volver a consultar.");
        stopped = true;
      } finally {
        if (!stopped) timer = window.setTimeout(update, 8000);
      }
    }
    timer = window.setTimeout(update, 8000);
    return () => { stopped = true; window.clearTimeout(timer); };
  }, [processing, selected, busy, disabled, tenant, token, work.case_id, setNotice]);
  const pages = doc?.extraction.page_count ?? 0;
  const openPage = async (number: number) => { if (!doc) return; setPage(number); setText(await readPage(token, doc, number)); };
  const replace = (view: DocumentView) => setDocuments(prior => [view, ...prior.filter(item => item.document.document_id !== view.document.document_id)].sort((a, b) => a.document.document_id.localeCompare(b.document.document_id)));
  const request = doc?.request_id ? requests.find(r => r.request.request_id === doc.request_id) : undefined;
  return <div className="stack">
    <Status error={error} notice={notice} busy={busy} />
    <Pending tenant={tenant} principal={principal} token={token} busy={busy || disabled} run={run} onDone={async current => { await load(current); if (current()) await onCaseChanged(current); }} />
    <CoverageNotice>Los documentos son registros del cliente o declaraciones de la contraparte, nunca registros oficiales. Permanecen en cuarentena hasta que un antivirus configurado los declare limpios; solo entonces pueden abrirse, extraerse o revisarse.</CoverageNotice>
    {config && !config.storage_configured ? <p className="work-message work-error" role="status">El almacenamiento privado de documentos no está configurado en este entorno; la carga está deshabilitada.</p> : null}
    {config && config.storage_configured && !config.scanner_configured ? <p className="work-message" role="status">El antivirus no está configurado. Los archivos cargados quedan en cuarentena con análisis no disponible y no pueden abrirse, extraerse ni revisarse.</p> : null}
    {canWrite && config?.storage_configured ? <Panel title="Cargar documento" subtitle="PDF, PNG o JPEG · máximo 10 MB por archivo · acceso privado">
      <form className="work-form-grid" onSubmit={e => { e.preventDefault(); if (!file) return; void run(async current => { const view = await uploadDocument(token, tenant, principal, work.case_id, origin, file, current); replace(view); setSelected(view.document.document_id); setFile(null); setNotice("Archivo recibido y en cuarentena. Consulta el estado actual debajo."); (e.target as HTMLFormElement).reset(); }); }}>
        <label>Archivo<input type="file" required accept=".pdf,.png,.jpg,.jpeg,application/pdf,image/png,image/jpeg" disabled={disabled || busy} onChange={e => setFile(e.target.files?.[0] ?? null)} /></label>
        <label>Origen declarado<select value={origin} onChange={e => setOrigin(e.target.value as typeof origin)} disabled={disabled || busy}><option value="customer_record">Registro de mi organización</option><option value="counterparty_declaration">Entregado por la contraparte (declaración)</option></select></label>
        <div className="work-wide action-row"><button className="button button-primary" disabled={disabled || busy || !file}>Cargar a cuarentena</button></div>
      </form>
    </Panel> : null}
    {processing ? <p role="status">Traza actualizará el estado del archivo automáticamente mientras esta página esté visible.</p> : null}
    <Panel title="Documentos del caso" subtitle={loaded ? `${documents.length} documento(s)` : "Cargando…"} action={<button type="button" className="button button-secondary" disabled={busy} onClick={() => void run(async current => { await load(); setText(null); setNotice("Estados de cuarentena y extracción actualizados."); })}>Actualizar estados</button>}>
      {loaded && !documents.length ? <EmptyState title="Sin documentos" detail="Carga un archivo o emite una solicitud a la contraparte desde Solicitudes." /> : null}
      <div className="work-list">{documents.map(item => <button type="button" className="work-list-item" key={item.document.document_id} aria-pressed={item.document.document_id === selected} disabled={busy} onClick={() => void run(async current => { setSelected(item.document.document_id); setText(null); setPage(1); })}>
        <span><strong>{item.display_name ?? "Contenido eliminado"}</strong><small>{provenanceLabels[item.document.provenance]} · {item.document.origin === "counterparty_submission" ? "vía solicitud" : "carga del cliente"} · {size(item.document.object.size_bytes)} · {when(item.document.uploaded_at)}</small><small>{extractionLabels[item.document.extraction.status]}</small></span>
        <Badge tone={tone(item.document.quarantine)}>{quarantineLabels[item.document.quarantine]}</Badge>
      </button>)}</div>
    </Panel>
    {doc && current ? <Panel title={current.display_name ?? "Contenido eliminado"} subtitle={`Revisión ${doc.revision} · ${provenanceLabels[doc.provenance]}${doc.request_id ? ` · solicitud ${doc.request_id}` : ""}`}><div className="stack">
      <p><Badge tone={tone(doc.quarantine)}>{quarantineLabels[doc.quarantine]}</Badge> {doc.scan?.engine ? `Motor: ${doc.scan.engine}. ` : ""}{doc.scan?.signature ? `Firma detectada: ${doc.scan.signature}. ` : ""}{doc.scan?.reason_code ? reasonLabels[doc.scan.reason_code] ?? doc.scan.reason_code : ""}</p>
      <p>{extractionLabels[doc.extraction.status]}{doc.extraction.reason_code ? ` · ${reasonLabels[doc.extraction.reason_code] ?? doc.extraction.reason_code}` : ""}{doc.extraction.page_count ? ` · ${doc.extraction.page_count} página(s), ${doc.extraction.pages_with_text} con texto` : ""}</p>
      {doc.deletion ? <p className="work-message">Contenido eliminado{doc.deletion.object_deleted ? "" : " (borrado del archivo en curso)"}. Recibo: huella {doc.deletion.object_sha256.slice(0, 16)}…, solicitado por {doc.deletion.requested_by} el {when(doc.deletion.requested_at)}. Motivo: {doc.deletion.reason}. Se retiraron {doc.deletion.content_rows_removed} textos privados.</p> : null}
      <details><summary>Integridad</summary><p>SHA-256 del archivo: <code className="hash-text">{doc.object.sha256}</code></p><p>Revisión: <code className="hash-text">{doc.sha256}</code></p></details>
      <div className="action-row">
        {doc.quarantine === "clean" ? <button type="button" className="button button-secondary" disabled={busy} onClick={() => void run(() => downloadDocument(token, doc))}>Descargar archivo verificado</button> : null}
        {doc.quarantine === "scan_unavailable" && canWrite && config?.scanner_configured ? <button type="button" className="button button-secondary" disabled={busy || disabled} onClick={() => void changeEvidence(async current => { replace(await mutateDocument(token, tenant, principal, { action: `document.rescan:${doc.document_id}`, body: { expected_revision: doc.revision } }, raw => validateDocument(raw, tenant), current) as DocumentView); setNotice("Análisis antivirus solicitado de nuevo."); })}>Solicitar nuevo análisis</button> : null}
      </div>
      {["completed", "no_text_layer"].includes(doc.extraction.status) && pages ? <section aria-label="Texto extraído"><h3>Capa de texto · página {page} de {pages}</h3>
        <div className="action-row"><button type="button" className="button button-secondary" disabled={busy || page <= 1} onClick={() => void run(() => openPage(page - 1))}>Página anterior</button><button type="button" className="button button-secondary" disabled={busy} onClick={() => void run(() => openPage(page))}>Mostrar página {page}</button><button type="button" className="button button-secondary" disabled={busy || page >= pages} onClick={() => void run(() => openPage(page + 1))}>Página siguiente</button></div>
        {text ? <PageTextView text={text} /> : null}
      </section> : null}
      {doc.quarantine === "clean" && canWrite ? <RecordValue key={`${doc.sha256}:${text?.page_number ?? 0}`} doc={current} text={text} request={request} disabled={disabled || busy} onSave={body => changeEvidence(async current => { const saved = await mutateDocument(token, tenant, principal, { action: "extraction.record", body }, raw => validateExtraction(raw, tenant), current) as ExtractionView; setExtractions(prior => [...prior, saved]); setNotice("Valor registrado con su ubicación exacta; queda sin revisar."); })} /> : null}
      <Extractions token={token} tenant={tenant} run={run} renderCorrection={item => canWrite && doc.quarantine === "clean" ? <CorrectValue key={item.extraction.sha256} item={item} token={token} tenant={tenant} principal={principal} busy={busy || disabled} request={request} run={changeEvidence} onSaved={saved => { setExtractions(prior => prior.map(value => value.extraction.extraction_id === saved.extraction.extraction_id ? saved : value)); setNotice("Corrección guardada en el mismo valor. Requiere una nueva revisión; las citas anteriores ya no respaldan una evaluación vigente."); }} /> : null} items={extractions.filter(x => x.extraction.document_id === doc.document_id)} canReview={canReview && doc.quarantine === "clean"} busy={busy} options={item => evidenceLinks(work, documents, extractions, requests, item)} onReview={(item, value) => changeEvidence(async current => { const saved = await mutateDocument(token, tenant, principal, { action: `extraction.review:${item.extraction.extraction_id}`, body: { expected_revision: item.extraction.revision, ...value } }, raw => validateExtraction(raw, tenant), current) as ExtractionView; setExtractions(prior => prior.map(x => x.extraction.extraction_id === saved.extraction.extraction_id ? saved : x)); setNotice("Revisión registrada; el origen declarado no cambia."); })} />
      {canDelete && !doc.deletion ? <DeleteDocument documentId={doc.document_id} busy={busy || disabled} onDelete={reason => changeEvidence(async current => { replace(await mutateDocument(token, tenant, principal, { action: `document.delete:${doc.document_id}`, body: { expected_revision: doc.revision, reason, confirm_document_id: doc.document_id } }, raw => validateDocument(raw, tenant), current) as DocumentView); setText(null); await load(); setNotice("Contenido eliminado. Se conserva el recibo con huella, actor, motivo y fecha."); })} /> : null}
    </div></Panel> : null}
  </div>;
}

/** Untrusted extracted text is rendered only as a React text node: never markup or links. */
export function PageTextView({ text }: { text: PageText }) {
  return <><p>Texto extraído de un archivo externo: se muestra solo como texto no confiable y nunca se ejecuta ni se entrega a herramientas automáticas.{text.truncated ? " La página superó el límite y se truncó." : ""}</p><pre className="document-page-text" tabIndex={0} aria-label={`Texto de la página ${text.page_number}`}>{text.text ?? "(Texto no disponible)"}{text.text === "" ? "(Página sin texto)" : null}</pre></>;
}

function RecordValue({ doc, text, request, disabled, onSave, correction }: { doc: DocumentView; text: PageText | null; request?: RequestView | undefined; disabled: boolean; onSave: (body: unknown, reason?: string) => void; correction?: ExtractionView }) {
  const layered = doc.document.extraction.status === "completed" && text?.text;
  const [method, setMethod] = useState<"text_layer_span" | "manual_transcription">(correction?.extraction.locator.method === "manual_transcription" ? "manual_transcription" : layered ? "text_layer_span" : "manual_transcription");
  const [quote, setQuote] = useState(correction?.quote ?? ""); const [label, setLabel] = useState(correction?.extraction.label ?? ""); const [value, setValue] = useState(correction?.value ?? "");
  const [reason, setReason] = useState("");
  const [kind, setKind] = useState<"text" | "date" | "number" | "identifier" | "percentage">(correction?.extraction.value_kind ?? "text"); const [field, setField] = useState(correction?.extraction.request_field_id ?? ""); const [occurrence, setOccurrence] = useState(() => { if (!correction || !text?.text || correction.extraction.locator.start === null || !correction.quote) return 1; const prefix = Array.from(text.text).slice(0, correction.extraction.locator.start).join(""); return prefix.split(correction.quote).length; }); const [manualPage, setManualPage] = useState(correction?.extraction.locator.page_number ?? 1);
  const span = method === "text_layer_span" && text?.text ? (correction ? locateExactQuote : locateQuote)(text.text, quote, occurrence) : null;
  const count = text?.text ? correction && quote ? text.text.split(quote).length - 1 : occurrences(text.text, quote) : 0;
  return <form className="stack" aria-label={correction ? "Corregir valor con ubicación" : "Registrar valor con ubicación"} onSubmit={e => { e.preventDefault(); if (method === "text_layer_span" && !span) return; onSave({ document_id: doc.document.document_id, document_revision: doc.document.revision, document_sha256: doc.document.sha256, page_number: method === "text_layer_span" ? text!.page_number : manualPage, method, start: span?.start ?? null, end: span?.end ?? null, quote: correction ? quote : quote.trim(), label: label.trim(), value: value.trim(), value_kind: kind, request_field_id: field || null }, correction ? reason.trim() : undefined); }}>
    <h3>{correction ? "Corregir el valor y su evidencia" : "Registrar un valor con su evidencia exacta"}</h3>
    <div className="work-form-grid">
      <label>Método<select value={method} onChange={e => setMethod(e.target.value as typeof method)}>{layered ? <option value="text_layer_span">Cita exacta de la capa de texto (página {text!.page_number})</option> : null}<option value="manual_transcription">Transcripción manual (sin verificación automática)</option></select></label>
      {method === "manual_transcription" ? <label>Página<input type="number" min={1} max={doc.document.extraction.page_count ?? (doc.document.media_type === "application/pdf" ? 200 : 1)} value={manualPage} onChange={e => setManualPage(Number(e.target.value) || 1)} /></label> : null}
      <label className="work-wide">{method === "text_layer_span" ? "Texto exacto de la página" : "Texto transcrito del documento"}<textarea required maxLength={2000} rows={2} value={quote} onChange={e => { setQuote(e.target.value); setOccurrence(1); }} /></label>
      {method === "text_layer_span" && quote.trim() ? <p className="work-wide" role="status">{span ? `Encontrado en la página ${text!.page_number}, caracteres ${span.start}–${span.end}${count > 1 ? ` (aparición ${occurrence} de ${count})` : ""}.` : "Ese texto no aparece exactamente en la página abierta."}</p> : null}
      {method === "text_layer_span" && count > 1 ? <label>Aparición<select value={occurrence} onChange={e => setOccurrence(Number(e.target.value))}>{Array.from({ length: Math.min(count, 50) }, (_, i) => <option key={i} value={i + 1}>{i + 1}</option>)}</select></label> : null}
      <label>Etiqueta del valor<input required maxLength={200} value={label} onChange={e => setLabel(e.target.value)} /></label>
      <label>Valor<input required maxLength={1000} value={value} onChange={e => setValue(e.target.value)} /></label>
      <label>Tipo<select value={kind} onChange={e => setKind(e.target.value as typeof kind)}><option value="text">Texto</option><option value="date">Fecha</option><option value="number">Número</option><option value="identifier">Identificador</option><option value="percentage">Porcentaje</option></select></label>
      {request ? <label>Campo solicitado<select value={field} onChange={e => setField(e.target.value)}><option value="">Sin vincular</option>{request.request.requirements.fields.map(f => <option key={f.field_id} value={f.field_id}>{f.label}</option>)}</select></label> : null}
    </div>
    {correction ? <label>Motivo de la corrección<textarea required minLength={10} maxLength={2000} value={reason} onChange={event => setReason(event.target.value)} /></label> : null}
    <button className="button button-primary" disabled={disabled || (method === "text_layer_span" && !span) || Boolean(correction && reason.trim().length < 10)}>{correction ? "Guardar corrección sin revisar" : "Registrar valor sin revisar"}</button>
  </form>;
}

function CorrectValue({ item, token, tenant, principal, busy, request, run, onSaved }: { item: ExtractionView; token: string; tenant: string; principal: string; busy: boolean; request?: RequestView | undefined; run: (work: (current: DocumentCurrent) => Promise<void>) => Promise<void>; onSaved: (saved: ExtractionView) => void }) {
  const [prepared, setPrepared] = useState<{ value: ExtractionView; document: DocumentView; page: PageText | null } | null>(null);
  function prepare() {
    setPrepared(null);
    void run(async current => {
      const value = await readExtraction(token, tenant, item.extraction.extraction_id);
      if (!current()) return;
      const document = await readDocument(token, tenant, value.extraction.document_id);
      if (!current()) return;
      if (document.document.case_id !== item.extraction.case_id || value.extraction.case_id !== item.extraction.case_id) throw new Error("DOCUMENT_SCOPE_MISMATCH");
      if (document.document.quarantine !== "clean" || value.quote === null) throw new Error("DOCUMENT_NOT_RELEASED");
      const page = document.document.extraction.status === "completed" ? await readPage(token, document.document, value.extraction.locator.page_number) : null;
      if (current()) setPrepared({ value, document, page });
    });
  }
  return <div className="stack">
    <button type="button" className="button button-secondary" disabled={busy} onClick={prepare}>Corregir valor</button>
    {prepared ? <section aria-label="Corrección del valor">
      <p>Revisión {prepared.value.extraction.revision} · se conserva el historial y el origen. La corrección retira la revisión y corroboración previas y requiere una nueva revisión independiente.</p>
      <code className="hash-text">{prepared.value.extraction.sha256}</code>
      {prepared.page ? <><PageTextView text={prepared.page} /><label>Página de evidencia<select disabled={busy} value={prepared.page.page_number} onChange={event => { const number = Number(event.target.value), snapshot = prepared; setPrepared(null); void run(async current => { const page = await readPage(token, snapshot.document.document, number); if (current()) setPrepared({ ...snapshot, page }); }); }}>{Array.from({ length: prepared.page.page_count }, (_, index) => <option key={index} value={index + 1}>{index + 1}</option>)}</select></label></> : null}
      <RecordValue key={`${prepared.value.extraction.sha256}:${prepared.page?.page_number}`} correction={prepared.value} doc={prepared.document} text={prepared.page} request={request} disabled={busy} onSave={(replacement, reason) => {
        const snapshot = prepared; setPrepared(null);
        void run(async current => {
          const saved = await mutateDocument(token, tenant, principal, { action: `extraction.correct:${snapshot.value.extraction.extraction_id}`, body: { expected_revision: snapshot.value.extraction.revision, expected_sha256: snapshot.value.extraction.sha256, replacement, reason } }, raw => validateExtraction(raw, tenant), current) as ExtractionView;
          if (current()) onSaved(saved);
        });
      }} />
      <button type="button" className="button button-secondary" disabled={busy} onClick={() => setPrepared(null)}>Cancelar corrección</button>
    </section> : null}
  </div>;
}

function Extractions({ items, canReview, busy, options, onReview, token, tenant, run, renderCorrection }: { token: string; tenant: string; run: (work: (current: DocumentCurrent) => Promise<void>) => Promise<void>; renderCorrection: (item: ExtractionView) => React.ReactNode; items: ExtractionView[]; canReview: boolean; busy: boolean; options: (exclude: string) => { label: string; link: CorroborationLink }[]; onReview: (item: ExtractionView, value: { review: keyof typeof reviewLabels; corroboration: keyof typeof corroborationLabels; links: CorroborationLink[]; rationale: string }) => void }) {
  if (!items.length) return <p>Sin valores registrados para este documento.</p>;
  return <section aria-label="Valores registrados"><h3>Valores registrados</h3>{items.map(item => { const x = item.extraction; return <div className="work-supplier" key={x.extraction_id}>
    <p><strong>{x.label}:</strong> {item.value ?? "Contenido eliminado"}</p>
    <dl className="document-dimensions"><div><dt>Origen</dt><dd>{provenanceLabels[x.provenance]}</dd></div><div><dt>Procesamiento</dt><dd>{x.processing === "extracted_value" ? "Cita exacta de la capa de texto" : "Transcripción manual"}</dd></div><div><dt>Revisión</dt><dd>{reviewLabels[x.review]}</dd></div><div><dt>Corroboración</dt><dd>{corroborationLabels[x.corroboration]}</dd></div></dl>
    <p>Evidencia: página {x.locator.page_number}{x.locator.start !== null ? `, caracteres ${x.locator.start}–${x.locator.end}` : ""} · cita: <q className="document-quote">{item.quote ?? "contenido eliminado"}</q></p>
    {x.rationale ? <p>Razonamiento: {x.rationale} · {x.updated_by} · {when(x.updated_at)}</p> : null}
    <ExtractionHistory key={x.sha256} item={item} token={token} tenant={tenant} busy={busy} run={run} />
    {renderCorrection(item)}
    {canReview && item.quote !== null ? <details><summary>Revisar este valor</summary><ReviewForm subject={x.label} busy={busy} options={options(x.extraction_id)} onSubmit={value => onReview(item, value)} /></details> : null}
  </div>; })}</section>;
}

function DeleteDocument({ documentId, busy, onDelete }: { documentId: string; busy: boolean; onDelete: (reason: string) => void }) {
  const [reason, setReason] = useState(""); const [confirm, setConfirm] = useState(false);
  return <details className="work-supplier"><summary>Eliminar contenido de este documento</summary><form className="stack" onSubmit={e => { e.preventDefault(); if (confirm) onDelete(reason); }}>
    <p>Se borra el archivo almacenado, su nombre, el texto extraído y las citas y valores registrados. Se conserva un recibo inmutable con la huella, el actor, el motivo y la fecha. Una retención activa impide la eliminación. Las copias descargadas no se pueden recuperar.</p>
    <label className="work-field">Motivo (mínimo 10 caracteres)<textarea required minLength={10} maxLength={2000} rows={2} value={reason} onChange={e => setReason(e.target.value)} /></label>
    <label className="work-check"><input type="checkbox" checked={confirm} onChange={e => setConfirm(e.target.checked)} /> Confirmo eliminar el contenido de {documentId}</label>
    <button className="button button-secondary" disabled={busy || !confirm || reason.trim().length < 10}>Eliminar contenido</button>
  </form></details>;
}

export function RequestsTab({ work, token, tenant, principal, permissions, disabled, onCaseChanged }: Props) {
  const { busy, error, notice, setNotice, run } = useOperation();
  const [config, setConfig] = useState<DocumentConfig | null>(null); const [templates, setTemplates] = useState<TemplateRevision[]>([]); const [requests, setRequests] = useState<RequestView[]>([]);
  const [templateId, setTemplateId] = useState(""); const [preview, setPreview] = useState<Requirements | null>(null);
  const [recipient, setRecipient] = useState({ name: "", organization: "", email: "" }); const [purpose, setPurpose] = useState(""); const [days, setDays] = useState(14); const [confirmed, setConfirmed] = useState(false);
  const [link, setLink] = useState(""); const [receipts, setReceipts] = useState<Record<string, Receipt>>({}); const [revoking, setRevoking] = useState<Record<string, string>>({});
  const canRequest = can(permissions, "kyb:request");
  const load = useCallback(async (current: DocumentCurrent = () => true) => { const [nextConfig, published, sent] = await Promise.all([readConfig(token), listTemplates(token, tenant, false), listRequests(token, tenant, work.case_id)]); if (!current()) return; setConfig(nextConfig); setTemplates(published); setRequests(sent); }, [token, tenant, work.case_id]);
  useEffect(() => { void run(load); }, [load, run]);
  const template = templates.find(t => t.template_id === templateId) ?? null;
  const context = { relationship: work.content.scope.relationship, jurisdiction: work.content.scope.jurisdiction, activity: work.content.scope.activity };
  return <div className="stack">
    <Status error={error} notice={notice} busy={busy} />
    <Pending tenant={tenant} principal={principal} token={token} busy={busy || disabled} run={run} onDone={async current => { await load(current); if (current()) await onCaseChanged(current); }} />
    <CoverageNotice>Envío por correo no configurado. Traza genera un enlace con vencimiento que se muestra una sola vez; entrégalo tú al destinatario autorizado por un canal aprobado. Lo que la contraparte envía queda como declaración, no como registro oficial.</CoverageNotice>
    {config && !config.portal_configured ? <p className="work-message work-error" role="status">El portal de contrapartes no está configurado en este entorno; no se pueden emitir solicitudes.</p> : null}
    {link ? <Panel title="Enlace de la solicitud (se muestra una sola vez)"><label className="work-field">Enlace para el destinatario<input readOnly value={link} onFocus={e => e.target.select()} /></label><div className="action-row"><button type="button" className="button button-primary" onClick={() => void navigator.clipboard?.writeText(link).then(() => setNotice("Enlace copiado. Entrégalo por un canal autorizado.")).catch(() => setNotice("Copia el enlace manualmente."))}>Copiar enlace</button><button type="button" className="button button-secondary" onClick={() => setLink("")}>Ya lo guardé; ocultar</button></div><p>Si se pierde, revoca la solicitud y emite una nueva. El enlace deja de funcionar al vencer, al revocarse o después del envío.</p></Panel> : null}
    {canRequest && config?.portal_configured && config.storage_configured ? <Panel title="Nueva solicitud a la contraparte" subtitle="Los requisitos se fijan según el contexto declarado del caso y la versión publicada de la plantilla.">
      {templates.length ? <form className="stack" onSubmit={e => { e.preventDefault(); if (!template || !confirmed) return; void run(async current => {
        const body = { case_id: work.case_id, expected_case_revision: work.revision, template_id: template.template_id, template_revision: template.revision, template_sha256: template.sha256, recipient: { name: recipient.name.trim(), organization: recipient.organization.trim(), email: recipient.email.trim() || null }, purpose: purpose.trim(), expires_in_days: days };
        const issued = issuedSchema.parse(await mutateDocument(token, tenant, principal, { action: "kyb.request.create", body }, async raw => raw, current));
        await validateRequest({ request: issued.request, effective_status: "issued" }, tenant);
        setLink(issued.link); setConfirmed(false); setPreview(null); setRequests(await listRequests(token, tenant, work.case_id)); if (current()) await onCaseChanged(current);
        setNotice(`Solicitud emitida. Se añadió la tarea vinculada ${issued.request.task_id} al caso (revisión ${issued.case_revision}).`);
      }); }}>
        <div className="work-form-grid">
          <label>Plantilla publicada<select required value={templateId} onChange={e => { setTemplateId(e.target.value); setPreview(null); const chosen = templates.find(t => t.template_id === e.target.value); if (chosen) setDays(chosen.content.request_validity_days); }}><option value="">Elige una plantilla</option>{templates.map(t => <option key={t.template_id} value={t.template_id}>{t.content.name} · versión {t.revision}</option>)}</select></label>
          <label>Vigencia del enlace (días)<input type="number" min={1} max={30} required value={days} onChange={e => setDays(Number(e.target.value) || 1)} /></label>
          <label>Nombre del destinatario autorizado<input required minLength={2} maxLength={200} value={recipient.name} onChange={e => setRecipient({ ...recipient, name: e.target.value })} /></label>
          <label>Organización del destinatario<input required minLength={2} maxLength={200} value={recipient.organization} onChange={e => setRecipient({ ...recipient, organization: e.target.value })} /></label>
          <label>Correo del destinatario (solo referencia; no se envía correo)<input type="email" maxLength={254} value={recipient.email} onChange={e => setRecipient({ ...recipient, email: e.target.value })} /></label>
          <label className="work-wide">Propósito específico de esta solicitud<textarea required minLength={10} maxLength={1000} rows={2} value={purpose} onChange={e => setPurpose(e.target.value)} /></label>
        </div>
        {template ? <button type="button" className="button button-secondary" disabled={busy} onClick={() => void run(async current => setPreview(await previewTemplate(token, template.content, context)))}>Ver requisitos para este caso</button> : null}
        {preview ? <section aria-label="Requisitos que se solicitarán"><h3>Se solicitará</h3><p>Contexto declarado del caso: relación «{context.relationship || "sin declarar"}», jurisdicción «{context.jurisdiction}», actividad «{context.activity || "sin declarar"}».</p><ul>{preview.fields.map(f => <li key={f.field_id}>{f.label}{f.required ? " (obligatorio)" : " (opcional)"}</li>)}{preview.documents.map(d => <li key={d.document_key}>Documento: {d.label}{d.required ? " (obligatorio)" : " (opcional)"}</li>)}{preview.request_ownership ? <li>Participaciones declaradas y fecha de corte</li> : null}</ul>{preview.excluded_field_ids.length || preview.excluded_document_keys.length ? <p>No aplican por el contexto: {[...preview.excluded_field_ids, ...preview.excluded_document_keys].join(", ")}.</p> : null}</section> : null}
        <label className="work-check"><input type="checkbox" checked={confirmed} onChange={e => setConfirmed(e.target.checked)} /> Confirmo que el destinatario está autorizado y que el propósito es correcto.</label>
        <button className="button button-primary" disabled={busy || disabled || !confirmed || !template}>Emitir enlace de solicitud</button>
      </form> : <EmptyState title="Sin plantillas publicadas" detail="Un administrador debe publicar una plantilla KYB en Plantillas KYB." />}
    </Panel> : null}
    <Panel title="Solicitudes de este caso">
      {requests.length ? requests.map(item => { const r = item.request; const receipt = receipts[r.request_id]; return <div className="work-supplier" key={r.request_id}>
        <p><strong>{r.template_name}</strong> · {r.recipient.name} ({r.recipient.organization}) <Badge tone={item.effective_status === "submitted" ? "success" : item.effective_status === "opened" || item.effective_status === "issued" ? "info" : "neutral"}>{statusLabels[item.effective_status]}</Badge></p>
        <p>Emitida {when(r.issued_at)} por {r.issued_by} · vence {when(r.expires_at)} · aperturas: {r.open_count}{r.first_opened_at ? ` (primera ${when(r.first_opened_at)})` : ""}{r.submitted_at ? ` · enviada ${when(r.submitted_at)} · recibo ${r.receipt_id}` : ""}{r.revoked_at ? ` · revocada ${when(r.revoked_at)}: ${r.revocation_reason}` : ""}</p>
        <p>Tarea vinculada: {r.task_id}. {r.receipt_id ? `Ciérrala en Tareas citando el recibo ${r.receipt_id}.` : "Solo se cierra con el recibo de envío de la contraparte."} Correo: no configurado.</p>
        <div className="action-row">
          {r.receipt_id ? <button type="button" className="button button-secondary" disabled={busy} onClick={() => void run(async current => { const value = await readSubmission(token, tenant, r); setReceipts(prior => ({ ...prior, [r.request_id]: value })); })}>Ver envío recibido</button> : null}
        </div>
        {canRequest && ["issued", "opened"].includes(item.effective_status) ? <form className="case-search" onSubmit={e => { e.preventDefault(); void run(async current => { await mutateDocument(token, tenant, principal, { action: `kyb.request.revoke:${r.request_id}`, body: { expected_revision: r.revision, reason: (revoking[r.request_id] ?? "").trim() } }, raw => validateRequest(raw, tenant), current); setRequests(await listRequests(token, tenant, work.case_id)); setNotice("Solicitud revocada. El enlace dejó de funcionar y los archivos no enviados se retiran."); }); }}><label>Motivo de revocación<input required minLength={10} maxLength={2000} value={revoking[r.request_id] ?? ""} onChange={e => setRevoking(prior => ({ ...prior, [r.request_id]: e.target.value }))} /></label><button className="button button-secondary" disabled={busy}>Revocar enlace</button></form> : null}
        {receipt ? <section aria-label="Envío recibido"><h3>Envío {receipt.receipt_id}</h3><p>Declaración de la contraparte firmada por {receipt.signer_name} ({receipt.signer_role}) el {when(receipt.submitted_at)} · huella {receipt.sha256.slice(0, 16)}…</p><dl className="document-dimensions">{Object.entries(receipt.values).map(([field, value]) => <div key={field}><dt>{r.requirements.fields.find(f => f.field_id === field)?.label ?? field}</dt><dd>{value}</dd></div>)}</dl><p>Documentos: {receipt.documents.length ? receipt.documents.map(d => `${r.requirements.documents.find(x => x.document_key === d.requirement_key)?.label ?? d.requirement_key} (${d.document_id})`).join(", ") : "ninguno"}.</p>{receipt.ownership ? <p>Incluye {receipt.ownership.holdings.length} participación(es) declaradas con corte {receipt.ownership_as_of}. Regístralas en Propiedad para revisarlas.</p> : null}</section> : null}
      </div>; }) : <EmptyState title="Sin solicitudes" detail="Emite una solicitud cuando necesites documentos o datos declarados por la contraparte." />}
    </Panel>
  </div>;
}

const freshTable = (): OwnershipTable => ({ parties: [], holdings: [] });
export function OwnershipTab({ work, token, tenant, principal, permissions, disabled }: Props) {
  const { busy, error, notice, setNotice, run } = useOperation();
  const [items, setItems] = useState<OwnershipRevision[]>([]); const [documents, setDocuments] = useState<DocumentView[]>([]); const [requests, setRequests] = useState<RequestView[]>([]); const [extractions, setExtractions] = useState<ExtractionView[]>([]);
  const [editing, setEditing] = useState<OwnershipRevision | "new" | null>(null); const [content, setContent] = useState<OwnershipContent | null>(null); const [check, setCheck] = useState<OwnershipSummary | null>(null);
  const canWrite = can(permissions, "case:write"), canReview = can(permissions, "case:review");
  const load = useCallback(async (current: DocumentCurrent = () => true) => { const [owned, docs, sent, values] = await Promise.all([listOwnership(token, tenant, work.case_id), listDocuments(token, tenant, work.case_id), listRequests(token, tenant, work.case_id), listExtractions(token, tenant, work.case_id)]); if (!current()) return; setItems(owned); setDocuments(docs.items); setRequests(sent); setExtractions(values); }, [token, tenant, work.case_id]);
  useEffect(() => { void run(load); }, [load, run]);
  const start = (value: OwnershipRevision | "new", initial?: OwnershipContent) => { setEditing(value); setCheck(null); setContent(initial ?? (value === "new" ? { subject_name: work.title, as_of: new Date().toISOString().slice(0, 10), provenance: "customer_record", source: { kind: "citation_only", reference_id: null, reference_sha256: null, citation: "" }, table: freshTable(), notes: "" } : structuredClone(value.content))); };
  const fromSubmission = (request: RequestView) => run(async current => { const receipt = await readSubmission(token, tenant, request.request); if (!receipt.ownership) throw new Error("OWNERSHIP_TABLE_EMPTY"); start("new", { subject_name: request.request.recipient.organization, as_of: receipt.ownership_as_of ?? new Date().toISOString().slice(0, 10), provenance: "counterparty_declaration", source: { kind: "submission", reference_id: receipt.receipt_id, reference_sha256: receipt.sha256, citation: "" }, table: receipt.ownership, notes: "" }); });
  const sources = [
    ...requests.filter(r => r.request.receipt_id).map(r => ({ kind: "submission" as const, id: r.request.receipt_id!, sha: r.request.submission_sha256!, label: `Envío ${r.request.receipt_id} · ${r.request.recipient.organization}` })),
    ...documents.filter(d => d.document.quarantine === "clean").map(d => ({ kind: "document" as const, id: d.document.document_id, sha: d.document.object.sha256, label: `Documento ${d.display_name ?? d.document.document_id}` })),
    ...work.evidence.map(e => ({ kind: "case_evidence" as const, id: e.evidence_id, sha: e.sha256, label: `Evidencia ${e.kind} · ${e.source_identity}` })),
  ];
  return <div className="stack">
    <Status error={error} notice={notice} busy={busy} />
    <Pending tenant={tenant} principal={principal} token={token} busy={busy || disabled} run={run} onDone={load} />
    <CoverageNotice>Propiedad declarada: registra lo que declara la contraparte, un registro del cliente o una referencia citada a un registro oficial. Traza no tiene acceso al RUB ni a registros privados; un beneficiario final declarado no es un hecho verificado de un registro público.</CoverageNotice>
    <Panel title="Declaraciones de propiedad" action={canWrite ? <div className="action-row"><button type="button" className="button button-secondary" disabled={busy || disabled} onClick={() => start("new")}>Nueva declaración</button>{requests.filter(r => r.request.receipt_id && r.request.requirements.request_ownership).map(r => <button type="button" key={r.request.request_id} className="button button-secondary" disabled={busy || disabled} onClick={() => void fromSubmission(r)}>Registrar desde el envío {r.request.receipt_id}</button>)}</div> : undefined}>
      {items.length ? items.map(item => <OwnershipCard key={item.declaration_id} item={item} busy={busy} canWrite={canWrite && !disabled} canReview={canReview && !disabled} options={evidenceLinks(work, documents, extractions, requests)} onEdit={() => start(item)} onReview={value => run(async current => { const saved = await mutateDocument(token, tenant, principal, { action: `ownership.review:${item.declaration_id}`, body: { expected_revision: item.revision, ...value } }, raw => validateOwnership(raw, tenant), current) as OwnershipRevision; setItems(prior => prior.map(x => x.declaration_id === saved.declaration_id ? saved : x)); setNotice("Revisión registrada; la declaración conserva su origen."); })} />) : <EmptyState title="Sin declaraciones" detail="Registra participaciones con fecha de corte y fuente. Los faltantes se muestran como no declarados, no como cero." />}
    </Panel>
    {editing && content ? <Panel title={editing === "new" ? "Nueva declaración de propiedad" : `Revisar contenido · revisión ${editing.revision}`} subtitle="Cambiar el contenido reinicia la revisión humana.">
      <form className="stack" onSubmit={e => { e.preventDefault(); void run(async current => { const body = editing === "new" ? { action: "ownership.create", body: { case_id: work.case_id, content } } : { action: `ownership.revise:${editing.declaration_id}`, body: { expected_revision: editing.revision, content } }; const saved = await mutateDocument(token, tenant, principal, body, raw => validateOwnership(raw, tenant), current) as OwnershipRevision; setItems(prior => [saved, ...prior.filter(x => x.declaration_id !== saved.declaration_id)]); setEditing(null); setNotice("Declaración guardada sin revisar."); }); }}>
        <div className="work-form-grid">
          <label>Sujeto declarado<input required maxLength={300} value={content.subject_name} onChange={e => setContent({ ...content, subject_name: e.target.value })} /></label>
          <label>Fecha de corte<input type="date" required value={content.as_of} onChange={e => setContent({ ...content, as_of: e.target.value })} /></label>
          <label>Origen<select value={content.provenance} onChange={e => setContent({ ...content, provenance: e.target.value as OwnershipContent["provenance"] })}>{Object.entries(provenanceLabels).map(([k, v]) => <option key={k} value={k}>{v}</option>)}</select></label>
          <label>Fuente<select value={content.source.kind === "citation_only" ? "" : `${content.source.kind}:${content.source.reference_id}`} onChange={e => { const found = sources.find(s => `${s.kind}:${s.id}` === e.target.value); setContent({ ...content, source: found ? { kind: found.kind, reference_id: found.id, reference_sha256: found.sha, citation: content.source.citation } : { kind: "citation_only", reference_id: null, reference_sha256: null, citation: content.source.citation } }); }}><option value="">Solo cita textual</option>{sources.map(s => <option key={`${s.kind}:${s.id}`} value={`${s.kind}:${s.id}`}>{s.label}</option>)}</select></label>
          <label className="work-wide">Cita (obligatoria para referencias a registros oficiales; p. ej., documento, emisor y fecha)<input maxLength={500} value={content.source.citation} onChange={e => setContent({ ...content, source: { ...content.source, citation: e.target.value } })} /></label>
        </div>
        <TableEditor table={content.table} onChange={table => { setContent({ ...content, table }); setCheck(null); }} />
        <label className="work-field">Notas<textarea maxLength={2000} rows={2} value={content.notes} onChange={e => setContent({ ...content, notes: e.target.value })} /></label>
        <div className="action-row"><button type="button" className="button button-secondary" disabled={busy} onClick={() => void run(async current => setCheck(await validateTable(token, content.table)))}>Validar totales y cadenas</button><button className="button button-primary" disabled={busy}>Guardar declaración</button><button type="button" className="button button-secondary" onClick={() => setEditing(null)}>Cancelar</button></div>
        {check ? <SummaryView summary={check} table={content.table} /> : null}
      </form>
    </Panel> : null}
  </div>;
}
const sourceLabels = { submission: "Envío de la contraparte", document: "Documento del caso", case_evidence: "Evidencia del caso", citation_only: "Cita" } as const;
const basis = (directness: string, measure: string) => `${directness === "direct" ? "Directa" : "Indirecta"} · ${measure === "economic" ? "económica" : "voto"}`;
function SummaryView({ summary, table }: { summary: OwnershipSummary; table: OwnershipTable }) {
  const name = (party: string | null) => party === null ? "Sujeto declarado" : table.parties.find(p => p.party_id === party)?.name ?? party;
  return <section aria-label="Totales declarados"><div className="table-scroll"><table className="document-table"><caption>Totales por base declarada</caption><thead><tr><th scope="col">Participación en</th><th scope="col">Base</th><th scope="col">Declarado</th><th scope="col">No declarado</th></tr></thead><tbody>{summary.totals.map(t => <tr key={`${t.target}:${t.directness}:${t.measure}`}><td>{name(t.target)}</td><td>{basis(t.directness, t.measure)}</td><td>{t.declared} %</td><td>{t.undeclared} %</td></tr>)}</tbody></table></div>
    {summary.chain_gaps.length ? <p>Cadenas incompletas: {summary.chain_gaps.map(g => `${name(g.party_id)} (${g.reason === "declared_incomplete" ? "declarada incompleta" : "marcada completa sin titulares declarados"})`).join("; ")}.</p> : <p>Sin cadenas marcadas como incompletas.</p>}
    {summary.effective.length ? <p>Participación indirecta calculada a partir de la cadena directa declarada (no verificada): {summary.effective.map(e => `${name(e.party_id)} ${e.percentage} % (${e.measure === "economic" ? "económica" : "voto"})`).join("; ")}.</p> : null}
  </section>;
}
function OwnershipCard({ item, busy, canWrite, canReview, options, onEdit, onReview }: { item: OwnershipRevision; busy: boolean; canWrite: boolean; canReview: boolean; options: { label: string; link: CorroborationLink }[]; onEdit: () => void; onReview: (value: { review: keyof typeof reviewLabels; corroboration: keyof typeof corroborationLabels; links: CorroborationLink[]; rationale: string }) => void }) {
  const table = item.content.table;
  const name = (party: string | null) => party === null ? item.content.subject_name : table.parties.find(p => p.party_id === party)?.name ?? party;
  return <div className="work-supplier">
    <p><strong>{item.content.subject_name}</strong> · corte {item.content.as_of} · revisión {item.revision}</p>
    <dl className="document-dimensions"><div><dt>Origen</dt><dd>{provenanceLabels[item.content.provenance]}</dd></div><div><dt>Fuente</dt><dd>{item.content.source.kind === "citation_only" ? `Cita: ${item.content.source.citation}` : `${sourceLabels[item.content.source.kind]} ${item.content.source.reference_id}`}{item.content.source.kind !== "citation_only" && item.content.source.citation ? ` · ${item.content.source.citation}` : ""}</dd></div><div><dt>Revisión</dt><dd>{reviewLabels[item.review]}</dd></div><div><dt>Corroboración</dt><dd>{corroborationLabels[item.corroboration]}</dd></div></dl>
    <div className="table-scroll"><table className="document-table"><caption>Participaciones declaradas (cadena)</caption><thead><tr><th scope="col">Titular</th><th scope="col">Tipo e identificador</th><th scope="col">Participa en</th><th scope="col">Base</th><th scope="col">%</th></tr></thead><tbody>{table.holdings.map((h, index) => { const party = table.parties.find(p => p.party_id === h.holder); return <tr key={index}><td>{party?.name ?? h.holder}</td><td>{party?.kind === "entity" ? "Entidad" : "Persona natural"}{party?.identifier_scheme ? ` · ${party.identifier_scheme.toUpperCase()} ${party.identifier_value}` : ""}{party?.kind === "entity" && party.chain_complete === false ? " · cadena incompleta" : ""}</td><td>{name(h.target)}</td><td>{basis(h.directness, h.measure)}</td><td>{h.percentage}</td></tr>; })}</tbody></table></div>
    <SummaryView summary={item.summary} table={table} />
    {item.rationale ? <p>Razonamiento de revisión: {item.rationale} · {item.updated_by}</p> : null}
    <div className="action-row">{canWrite ? <button type="button" className="button button-secondary" disabled={busy} onClick={onEdit}>Editar contenido (reinicia revisión)</button> : null}</div>
    {canReview ? <details><summary>Revisar declaración</summary><ReviewForm subject={item.content.subject_name} busy={busy} options={options} onSubmit={onReview} /></details> : null}
  </div>;
}
