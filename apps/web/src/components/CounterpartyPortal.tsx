import { useEffect, useRef, useState } from "react";
import { closePortal, consumeRequestFragment, current, exchange, portalErrors, portalStateLabels, problemLabels, removeFile, saveDraft, submit, uploadFile, type Draft, type PortalView } from "../counterparty";
import type { Receipt } from "../kyb";
import { TableEditor } from "./OwnershipTableEditor";
import { Badge, Panel } from "./ui";

const mediaLabels = { "application/pdf": "PDF", "image/png": "PNG", "image/jpeg": "JPEG" } as const;
const accept = { "application/pdf": ".pdf,application/pdf", "image/png": ".png,image/png", "image/jpeg": ".jpg,.jpeg,image/jpeg" } as const;
const when = (value: string) => new Date(value).toLocaleString("es-CO");

export function CounterpartyPortal() {
  const [view, setView] = useState<PortalView | null>(null); const [draft, setDraft] = useState<Draft | null>(null);
  const [state, setState] = useState<"loading" | "ready" | "unavailable">("loading"); const [busy, setBusy] = useState(false);
  const [error, setError] = useState(""); const [problems, setProblems] = useState<string[]>([]); const [notice, setNotice] = useState("");
  const [signer, setSigner] = useState({ signer_name: "", signer_role: "" }); const [attested, setAttested] = useState(false);
  const [receipt, setReceipt] = useState<Receipt | null>(null); const [dirty, setDirty] = useState(false);
  const started = useRef(false); const alive = useRef(true); const alertRef = useRef<HTMLParagraphElement>(null);
  useEffect(() => { if (error) alertRef.current?.focus(); }, [error]);
  const accepted = (next: PortalView) => { setView(next); setDraft(structuredClone(next.draft)); setDirty(false); setReceipt(next.receipt); setState("ready"); };
  useEffect(() => {
    alive.current = true;
    if (!started.current) { started.current = true;
      let secret = "";
      try { secret = consumeRequestFragment(); } catch { setState("unavailable"); setError(portalErrors.KYB_LINK_UNAVAILABLE!); return; }
      void (secret ? exchange(secret) : current()).then(next => { if (alive.current) accepted(next); }).catch(failure => { if (!alive.current) return; setState("unavailable"); setError(portalErrors[failure instanceof Error ? failure.message : ""] ?? portalErrors.KYB_LINK_UNAVAILABLE!); });
    }
    return () => { alive.current = false; };
  }, []);
  useEffect(() => { if (!dirty) return; const warn = (event: BeforeUnloadEvent) => { event.preventDefault(); }; window.addEventListener("beforeunload", warn); return () => window.removeEventListener("beforeunload", warn); }, [dirty]);
  async function run(work: () => Promise<void>) {
    setBusy(true); setError(""); setNotice(""); setProblems([]);
    try { await work(); }
    catch (failure) {
      if (!alive.current) return;
      const code = failure instanceof Error ? failure.message : "";
      setError(portalErrors[code] ?? "No se pudo completar la acción. Intenta de nuevo.");
      if (view && code === "KYB_SUBMISSION_INCOMPLETE") setProblems(problemLabels((failure as Error & { details?: unknown }).details, view));
      if (code === "KYB_LINK_UNAVAILABLE" || code === "PORTAL_SESSION_REQUIRED") setState("unavailable");
    } finally { if (alive.current) setBusy(false); }
  }
  if (state === "loading") return <Panel title="Solicitud de información"><p role="status">Verificando el enlace…</p></Panel>;
  if (state === "unavailable" || !view || !draft) return <Panel title="Solicitud no disponible"><p role="alert">{error || portalErrors.KYB_LINK_UNAVAILABLE}</p></Panel>;
  const submitted = view.status === "submitted";
  const writable = !submitted && !busy;
  const pendingScan = view.documents.some(d => ["received", "scanning", "scan_unavailable"].includes(d.state));
  return <div className="stack portal">
    <Panel title={view.template_name} subtitle={`Para ${view.recipient_name} · ${view.recipient_organization} · vence ${when(view.expires_at)}`}>
      <h3>Propósito</h3><p>{view.purpose}</p><p className="portal-notice">{view.purpose_notice}</p>
      <h3>Conservación y uso</h3><p className="portal-notice">{view.retention_notice}</p>
      <p>Tu sesión de trabajo termina a las {new Date(view.session_expires_at).toLocaleTimeString("es-CO")}; guarda el borrador con frecuencia. Puedes volver a abrir el enlace mientras esté vigente.</p>
    </Panel>
    {error ? <p className="work-message work-error" role="alert" tabIndex={-1} ref={alertRef}>{error}</p> : null}
    {problems.length ? <ul className="work-message work-error" aria-label="Datos faltantes">{problems.map(item => <li key={item}>{item}</li>)}</ul> : null}
    {notice ? <p className="work-message" role="status">{notice}</p> : null}
    {busy ? <p role="status">Guardando…</p> : null}
    {receipt ? <Panel title="Recibo de envío"><p>Enviado el {when(receipt.submitted_at)} por {receipt.signer_name} ({receipt.signer_role}).</p><p>Número de recibo: <strong>{receipt.receipt_id}</strong></p><p>Huella del envío: <code className="hash-text">{receipt.sha256}</code></p><p>Documentos incluidos: {receipt.documents.length}. Guarda este número como constancia. La organización que te envió la solicitud revisará la información; lo enviado es tu declaración.</p><button type="button" className="button button-secondary" onClick={() => void run(async () => { await closePortal(); setNotice("Sesión cerrada."); setState("unavailable"); setError("Cerraste la sesión. El recibo quedó registrado."); })}>Cerrar sesión</button></Panel> : null}
    {!submitted ? <>
      {view.requirements.fields.length ? <Panel title="Información solicitada"><form className="work-form-grid" onSubmit={e => { e.preventDefault(); void run(async () => { accepted(await saveDraft(view, draft)); setNotice("Borrador guardado."); }); }}>
        {view.requirements.fields.map(field => { const value = draft.values[field.field_id] ?? ""; const change = (next: string) => { setDraft({ ...draft, values: { ...draft.values, [field.field_id]: next } }); setDirty(true); }; const label = `${field.label}${field.required ? " (obligatorio)" : " (opcional)"}`;
          return <label key={field.field_id} className={field.kind === "long_text" ? "work-wide" : undefined}>{label}{field.help ? <small>{field.help}</small> : null}
            {field.kind === "long_text" ? <textarea rows={3} maxLength={field.max_length} value={value} disabled={!writable} onChange={e => change(e.target.value)} />
              : field.kind === "choice" ? <select value={value} disabled={!writable} onChange={e => change(e.target.value)}><option value="">Elige una opción</option>{field.choices.map(choice => <option key={choice} value={choice}>{choice}</option>)}</select>
              : <input type={field.kind === "date" ? "date" : "text"} inputMode={field.kind === "number" ? "decimal" : undefined} maxLength={field.max_length} value={value} disabled={!writable} onChange={e => change(e.target.value)} />}
          </label>; })}
        <div className="work-wide action-row"><button className="button button-primary" disabled={!writable || !dirty}>Guardar borrador</button>{dirty ? <span>Hay cambios sin guardar.</span> : null}</div>
      </form></Panel> : null}
      {view.requirements.request_ownership ? <Panel title="Participaciones en la organización" subtitle="Declara quién tiene participación directa o indirecta, con porcentaje, base y fecha de corte.">
        <label className="work-field">Fecha de corte<input type="date" value={draft.ownership_as_of ?? ""} disabled={!writable} onChange={e => { setDraft({ ...draft, ownership_as_of: e.target.value || null }); setDirty(true); }} /></label>
        <fieldset className="work-fieldset" disabled={!writable}><TableEditor table={draft.ownership} onChange={table => { setDraft({ ...draft, ownership: table }); setDirty(true); }} /></fieldset>
        <button type="button" className="button button-primary" disabled={!writable || !dirty} onClick={() => void run(async () => { accepted(await saveDraft(view, draft)); setNotice("Borrador guardado."); })}>Guardar borrador</button>
      </Panel> : null}
      {view.requirements.documents.length ? <Panel title="Documentos solicitados" subtitle="PDF, PNG o JPEG · máximo 10 MB por archivo">
        {!view.scanner_configured ? <p className="work-message">Los archivos se reciben en cuarentena. El análisis antivirus de la organización solicitante no está disponible en este momento; tus archivos permanecerán sin abrir hasta que se analicen.</p> : null}
        {view.requirements.documents.map(requirement => { const files = view.documents.filter(d => d.requirement_key === requirement.document_key && d.state !== "removed"); return <div className="work-supplier" key={requirement.document_key}>
          <p><strong>{requirement.label}</strong>{requirement.required ? " (obligatorio)" : " (opcional)"} · {requirement.accepted_media_types.map(t => mediaLabels[t]).join(", ")} · hasta {requirement.max_files} archivo(s)</p>
          {requirement.description ? <p>{requirement.description}</p> : null}
          <ul>{files.map(file => <li key={file.document_id}>{file.display_name ?? "archivo"} · {Math.max(1, Math.round(file.size_bytes / 1024))} KB · <Badge tone={file.state === "clean" ? "success" : file.state === "infected" ? "danger" : "warning"}>{portalStateLabels[file.state]}</Badge> <button type="button" className="button button-secondary" disabled={!writable} onClick={() => void run(async () => { accepted(await removeFile(view, file.document_id)); setNotice("Archivo retirado."); })}>Retirar</button></li>)}</ul>
          {files.length < requirement.max_files ? <form className="case-search" onSubmit={e => { e.preventDefault(); const input = e.currentTarget.elements.namedItem("file") as HTMLInputElement; const file = input.files?.[0]; if (!file) return; void run(async () => { accepted(await uploadFile(view, requirement.document_key, file)); input.value = ""; setNotice("Archivo recibido y en cuarentena para análisis."); }); }}><label>Archivo para {requirement.label}<input name="file" type="file" required disabled={!writable} accept={requirement.accepted_media_types.map(t => accept[t]).join(",")} /></label><button className="button button-secondary" disabled={!writable}>Cargar archivo</button></form> : null}
        </div>; })}
        {pendingScan ? <button type="button" className="button button-secondary" disabled={busy} onClick={() => void run(async () => accepted(await current()))}>Actualizar estado de los archivos</button> : null}
      </Panel> : null}
      <Panel title="Declaración y envío">
        <p className="portal-notice">{view.attestation_text}</p>
        <form className="work-form-grid" onSubmit={e => { e.preventDefault(); if (dirty) { setError("Guarda el borrador antes de enviar."); return; } void run(async () => { const value = await submit(view, signer); setReceipt(value); accepted(await current()); setNotice("Envío registrado. Guarda tu número de recibo."); }); }}>
          <label>Nombre de quien declara<input required minLength={3} maxLength={200} value={signer.signer_name} disabled={!writable} onChange={e => setSigner({ ...signer, signer_name: e.target.value })} /></label>
          <label>Cargo<input required minLength={2} maxLength={200} value={signer.signer_role} disabled={!writable} onChange={e => setSigner({ ...signer, signer_role: e.target.value })} /></label>
          <label className="work-check work-wide"><input type="checkbox" checked={attested} disabled={!writable} onChange={e => setAttested(e.target.checked)} /> Acepto la declaración anterior</label>
          <div className="work-wide"><button className="button button-primary" disabled={!writable || !attested || dirty}>Enviar solicitud</button> {dirty ? <span>Guarda el borrador antes de enviar.</span> : null}</div>
        </form>
      </Panel>
    </> : null}
  </div>;
}
