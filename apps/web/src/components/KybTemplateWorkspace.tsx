import { useEffect, useRef, useState } from "react";
import { mutateDocument, pendingDocumentOperation, reconcileDocument } from "../documents";
import { conditionFieldLabels, fieldKindLabels, freshDocument, freshField, freshTemplate, listTemplates, parseConditions, previewTemplate, readTemplate, templateContentSchema, templateHistory, validateTemplate, type Condition, type Requirements, type TemplateContent, type TemplateRevision } from "../kyb";
import { canonicalHash } from "../opportunities";
import { PrivateWorkspaceAccess, usePrivateWorkspace } from "./PrivateWorkspace";
import { Badge, CoverageNotice, EmptyState, Panel } from "./ui";

const mediaLabels = { "application/pdf": "PDF", "image/png": "PNG", "image/jpeg": "JPEG" } as const;
const failures: Record<string, string> = { KYB_TEMPLATE_VERSION_CONFLICT: "La plantilla cambió en otra sesión. Reábrela antes de guardar.", KYB_TEMPLATE_PREVIEW_MISMATCH: "La vista previa no corresponde al borrador guardado. Guarda y vuelve a previsualizar.", KYB_TEMPLATE_DRAFT_REQUIRED: "Guarda un borrador nuevo antes de publicar.", KYB_TEMPLATE_EXPIRED: "La fecha de vigencia de esta versión ya pasó.", DOCUMENT_RECONCILE_REQUIRED: "Hay una operación pendiente. Reconcíliala primero.", REQUEST_VALIDATION_FAILED: "Revisa los campos obligatorios: nombre, avisos de 20+ caracteres, razón del cambio y al menos un requisito." };

/** Keeps the typed text so separators can be entered; the parsed list feeds the model. */
function ListInput({ label, value, limit, required = true, onChange }: { label: string; value: string[]; limit: number; required?: boolean; onChange: (value: string[]) => void }) {
  const [text, setText] = useState(value.join(", "));
  useEffect(() => { if (parseConditions(text).join("\u0000") !== value.join("\u0000")) setText(value.join(", ")); }, [value]);
  return <label className="work-wide">{label}<input required={required} value={text} onChange={e => { setText(e.target.value); onChange(parseConditions(e.target.value).slice(0, limit)); }} /></label>;
}

function ConditionsEditor({ value, onChange }: { value: Condition[]; onChange: (value: Condition[]) => void }) {
  return <fieldset className="work-fieldset"><legend>Condiciones (todas deben cumplirse; sin condiciones siempre aplica)</legend>
    {value.map((condition, index) => <div className="work-form-grid" key={index} role="group" aria-label={`Condición ${index + 1}`}>
      <label>Dato del caso<select value={condition.field} onChange={e => onChange(value.map((c, i) => i === index ? { ...c, field: e.target.value as Condition["field"] } : c))}>{Object.entries(conditionFieldLabels).map(([k, v]) => <option key={k} value={k}>{v}</option>)}</select></label>
      <label>Comparación<select value={condition.operator} onChange={e => onChange(value.map((c, i) => i === index ? { ...c, operator: e.target.value as Condition["operator"], values: e.target.value === "equals" ? c.values.slice(0, 1) : c.values } : c))}><option value="equals">Es igual a</option><option value="in">Es uno de</option></select></label>
      <ListInput label="Valores (separados por coma; se comparan sin distinguir mayúsculas)" value={condition.values} limit={condition.operator === "equals" ? 1 : 20} onChange={values => onChange(value.map((c, i) => i === index ? { ...c, values } : c))} />
      <button type="button" className="button button-secondary" onClick={() => onChange(value.filter((_, i) => i !== index))}>Quitar condición</button>
    </div>)}
    <button type="button" className="button button-secondary" disabled={value.length >= 5} onClick={() => onChange([...value, { field: "activity", operator: "in", values: [] }])}>Añadir condición</button>
  </fieldset>;
}

function TemplateStudio({ token, tenant, actor, manager }: { token: string; tenant: string; actor: string; manager: boolean }) {
  const [items, setItems] = useState<TemplateRevision[]>([]); const [selected, setSelected] = useState<TemplateRevision | null>(null);
  const [content, setContent] = useState<TemplateContent>(freshTemplate); const [dirty, setDirty] = useState(false);
  const [context, setContext] = useState({ relationship: "", jurisdiction: "Colombia", activity: "" }); const [preview, setPreview] = useState<{ requirements: Requirements; sha: string } | null>(null);
  const [history, setHistory] = useState<TemplateRevision[]>([]); const [busy, setBusy] = useState(false); const [error, setError] = useState(""); const [notice, setNotice] = useState("");
  const epoch = useRef(0);
  useEffect(() => { let alive = true; void listTemplates(token, tenant, manager).then(value => { if (alive) setItems(value); }).catch(() => { if (alive) setError("No fue posible cargar las plantillas."); }); return () => { alive = false; epoch.current += 1; }; }, [token, tenant, manager]);
  useEffect(() => { if (!dirty) return; const warn = (event: BeforeUnloadEvent) => { event.preventDefault(); }; window.addEventListener("beforeunload", warn); return () => window.removeEventListener("beforeunload", warn); }, [dirty]);
  const edit = (change: (copy: TemplateContent) => void) => { const copy = structuredClone(content); change(copy); setContent(copy); setDirty(true); setPreview(null); };
  const opened = (value: TemplateRevision) => { setSelected(value); setContent(structuredClone(value.content)); setDirty(false); setPreview(null); setHistory([]); };
  async function operate(work: () => Promise<void>) { const current = epoch.current; setBusy(true); setError(""); setNotice(""); try { await work(); } catch (failure) { if (current === epoch.current) { const code = failure instanceof Error ? failure.message : ""; setError(failures[code] ?? (/^[A-Z_0-9]+$/.test(code) ? `No se completó la operación (${code}).` : "Revisa la plantilla: hay campos incompletos o inválidos.")); } } finally { if (current === epoch.current) setBusy(false); } }
  const save = async () => {
    const version = epoch.current, current = () => epoch.current === version;
    const parsed = templateContentSchema.parse(content);
    const saved = await mutateDocument(token, tenant, actor, selected ? { action: `template.draft:${selected.template_id}`, body: { expected_revision: selected.revision, content: parsed } } : { action: "template.create", body: parsed }, raw => validateTemplate(raw, tenant), current) as TemplateRevision;
    const reopened = await readTemplate(token, tenant, saved.template_id, saved.revision, true);
    if (reopened.sha256 !== saved.sha256) throw new Error("KYB_READBACK_MISMATCH");
    if (!current()) return;
    opened(reopened); setItems(prior => [reopened, ...prior.filter(item => item.template_id !== reopened.template_id)]); setNotice(`Borrador ${reopened.revision} guardado y verificado.`);
  };
  const publish = async () => {
    const version = epoch.current, current = () => epoch.current === version;
    if (!selected || !preview || dirty || selected.status !== "draft") return;
    if (await canonicalHash(selected.content) !== preview.sha) throw new Error("KYB_TEMPLATE_PREVIEW_MISMATCH");
    const published = await mutateDocument(token, tenant, actor, { action: `template.publish:${selected.template_id}`, body: { expected_revision: selected.revision, content_sha256: preview.sha } }, raw => validateTemplate(raw, tenant), current) as TemplateRevision;
    if (!current()) return;
    opened(published); setItems(prior => [published, ...prior.filter(item => item.template_id !== published.template_id)]); setNotice(`Versión ${published.revision} publicada. Las solicitudes emitidas antes conservan su versión.`);
  };
  const pending = (() => { try { return pendingDocumentOperation(tenant, actor); } catch { return null; } })();
  return <div className="stack">
    <CoverageNotice>Una plantilla define qué se pide a una contraparte, con qué propósito y por cuánto tiempo. Publicar crea una versión inmutable; las solicitudes emitidas fijan su versión y las ediciones posteriores no reescriben lo que ya se pidió o se envió.</CoverageNotice>
    {error ? <p className="work-message work-error" role="alert">{error}</p> : null}{notice ? <p className="work-message" role="status">{notice}</p> : null}{busy ? <p role="status">Guardando y verificando…</p> : null}
    {pending ? <Panel title="Operación pendiente de comprobar"><p>Se conserva su clave. Reconcilia antes de repetir.</p><button className="button button-secondary" disabled={busy} onClick={() => void operate(async () => { const version = epoch.current; await reconcileDocument(token, tenant, actor, () => epoch.current === version); setItems(await listTemplates(token, tenant, manager)); })}>Reconciliar operación</button></Panel> : null}
    <Panel title={manager ? "Plantillas del espacio (última revisión)" : "Plantillas publicadas"}>
      {items.length ? <div className="work-list">{items.map(item => <button type="button" className="work-list-item" key={item.template_id} disabled={busy || dirty} onClick={() => void operate(async () => opened(await readTemplate(token, tenant, item.template_id, item.revision, manager)))}><span><strong>{item.content.name}</strong><small>Revisión {item.revision} · {item.updated_by} · {new Date(item.updated_at).toLocaleString("es-CO")}</small></span><Badge tone={item.status === "published" ? "success" : "info"}>{item.status === "published" ? "Publicada" : "Borrador"}</Badge></button>)}</div> : <EmptyState title="Sin plantillas" detail={manager ? "Crea una plantilla con propósito, avisos y requisitos explícitos." : "Un administrador debe publicar una plantilla antes de emitir solicitudes."} />}
      {manager ? <button type="button" className="button button-secondary" disabled={busy || dirty || Boolean(pending)} onClick={() => { setSelected(null); setContent(freshTemplate()); setPreview(null); }}>Nueva plantilla</button> : null}
    </Panel>
    {manager || selected ? <Panel title={selected ? `${selected.content.name} · revisión ${selected.revision}` : "Nueva plantilla"} subtitle={selected?.status === "published" ? "Guardar cambios crea un borrador nuevo; esta versión publicada permanece intacta." : "Borrador sin publicar; no se puede usar en solicitudes."}>
      <form className="stack" onSubmit={e => { e.preventDefault(); void operate(save); }}><fieldset className="work-fieldset stack" disabled={!manager || busy || Boolean(pending)}>
        <div className="work-form-grid">
          <label>Nombre<input required minLength={3} maxLength={200} value={content.name} onChange={e => edit(c => { c.name = e.target.value; })} /></label>
          <label>Vigencia del enlace por defecto (días)<input type="number" min={1} max={30} required value={content.request_validity_days} onChange={e => edit(c => { c.request_validity_days = Number(e.target.value) || 1; })} /></label>
          <label>Versión válida hasta (opcional)<input type="date" value={content.valid_until ?? ""} onChange={e => edit(c => { c.valid_until = e.target.value || null; })} /></label>
          <label className="work-check"><input type="checkbox" checked={content.request_ownership} onChange={e => edit(c => { c.request_ownership = e.target.checked; })} /> Solicitar participaciones declaradas (propiedad)</label>
          <label className="work-wide">Aviso de propósito que verá la contraparte<textarea required minLength={20} maxLength={4000} rows={3} value={content.purpose_notice} onChange={e => edit(c => { c.purpose_notice = e.target.value; })} /></label>
          <label className="work-wide">Aviso de conservación y uso<textarea required minLength={20} maxLength={2000} rows={2} value={content.retention_notice} onChange={e => edit(c => { c.retention_notice = e.target.value; })} /></label>
          <label className="work-wide">Texto de la declaración que firma la contraparte<textarea required minLength={20} maxLength={2000} rows={2} value={content.attestation_text} onChange={e => edit(c => { c.attestation_text = e.target.value; })} /></label>
          <label className="work-wide">Razón de esta versión<input required minLength={10} maxLength={2000} value={content.change_reason} onChange={e => edit(c => { c.change_reason = e.target.value; })} /></label>
        </div>
        <h3>Datos solicitados</h3>
        {content.fields.map((field, index) => <fieldset className="panel" key={index}><legend>Dato {index + 1}</legend><div className="work-form-grid">
          <label>Identificador interno<input required pattern="[a-z][a-z0-9_]{0,63}" value={field.field_id} onChange={e => edit(c => { c.fields[index]!.field_id = e.target.value; })} /></label>
          <label>Etiqueta<input required maxLength={200} value={field.label} onChange={e => edit(c => { c.fields[index]!.label = e.target.value; })} /></label>
          <label>Tipo<select value={field.kind} onChange={e => edit(c => { const f = c.fields[index]!; f.kind = e.target.value as typeof f.kind; if (f.kind !== "choice") f.choices = []; })}>{Object.entries(fieldKindLabels).map(([k, v]) => <option key={k} value={k}>{v}</option>)}</select></label>
          <label>Longitud máxima<input type="number" min={1} max={4000} value={field.max_length} onChange={e => edit(c => { c.fields[index]!.max_length = Number(e.target.value) || 1; })} /></label>
          {field.kind === "choice" ? <ListInput label="Opciones (separadas por coma)" value={field.choices} limit={30} onChange={choices => edit(c => { c.fields[index]!.choices = choices; })} /> : null}
          <label className="work-wide">Ayuda para la contraparte<input maxLength={500} value={field.help} onChange={e => edit(c => { c.fields[index]!.help = e.target.value; })} /></label>
          <label className="work-check"><input type="checkbox" checked={field.required} onChange={e => edit(c => { c.fields[index]!.required = e.target.checked; })} /> Obligatorio</label>
        </div><ConditionsEditor value={field.when} onChange={value => edit(c => { c.fields[index]!.when = value; })} /><button type="button" className="button button-secondary" onClick={() => edit(c => { c.fields.splice(index, 1); })}>Quitar dato {index + 1}</button></fieldset>)}
        <button type="button" className="button button-secondary" disabled={content.fields.length >= 40} onClick={() => edit(c => { c.fields.push(freshField(c.fields.length)); })}>Añadir dato</button>
        <h3>Documentos solicitados</h3>
        {content.documents.map((document, index) => <fieldset className="panel" key={index}><legend>Documento {index + 1}</legend><div className="work-form-grid">
          <label>Identificador interno<input required pattern="[a-z][a-z0-9_]{0,63}" value={document.document_key} onChange={e => edit(c => { c.documents[index]!.document_key = e.target.value; })} /></label>
          <label>Nombre del documento<input required maxLength={200} value={document.label} onChange={e => edit(c => { c.documents[index]!.label = e.target.value; })} /></label>
          <label>Archivos máximos<input type="number" min={1} max={5} value={document.max_files} onChange={e => edit(c => { c.documents[index]!.max_files = Number(e.target.value) || 1; })} /></label>
          <fieldset className="work-fieldset"><legend>Formatos aceptados</legend>{(Object.keys(mediaLabels) as (keyof typeof mediaLabels)[]).map(type => <label className="work-check" key={type}><input type="checkbox" checked={document.accepted_media_types.includes(type)} onChange={e => edit(c => { const d = c.documents[index]!; d.accepted_media_types = e.target.checked ? [...new Set([...d.accepted_media_types, type])] : d.accepted_media_types.filter(v => v !== type); })} /> {mediaLabels[type]}</label>)}</fieldset>
          <label className="work-wide">Descripción<input maxLength={500} value={document.description} onChange={e => edit(c => { c.documents[index]!.description = e.target.value; })} /></label>
          <label className="work-check"><input type="checkbox" checked={document.required} onChange={e => edit(c => { c.documents[index]!.required = e.target.checked; })} /> Obligatorio</label>
        </div><ConditionsEditor value={document.when} onChange={value => edit(c => { c.documents[index]!.when = value; })} /><button type="button" className="button button-secondary" onClick={() => edit(c => { c.documents.splice(index, 1); })}>Quitar documento {index + 1}</button></fieldset>)}
        <button type="button" className="button button-secondary" disabled={content.documents.length >= 20} onClick={() => edit(c => { c.documents.push(freshDocument(c.documents.length)); })}>Añadir documento</button>
        <div className="action-row"><button className="button button-primary" disabled={!dirty}>Guardar borrador</button>{dirty ? <button type="button" className="button button-secondary" onClick={() => { setContent(selected ? structuredClone(selected.content) : freshTemplate()); setDirty(false); }}>Descartar cambios</button> : null}</div>
      </fieldset></form>
      <section aria-label="Vista previa condicional" className="stack"><h3>Vista previa por contexto del caso</h3>
        <div className="work-form-grid"><label>Relación<input maxLength={300} value={context.relationship} onChange={e => { setContext({ ...context, relationship: e.target.value }); setPreview(null); }} /></label><label>Jurisdicción<input minLength={2} maxLength={100} value={context.jurisdiction} onChange={e => { setContext({ ...context, jurisdiction: e.target.value }); setPreview(null); }} /></label><label>Actividad<input maxLength={300} value={context.activity} onChange={e => { setContext({ ...context, activity: e.target.value }); setPreview(null); }} /></label></div>
        <button type="button" className="button button-secondary" disabled={busy} onClick={() => void operate(async () => { const parsed = templateContentSchema.parse(content); setPreview({ requirements: await previewTemplate(token, parsed, context), sha: await canonicalHash(parsed) }); })}>Previsualizar requisitos</button>
        {preview ? <><ul>{preview.requirements.fields.map(f => <li key={f.field_id}>{f.label} · {fieldKindLabels[f.kind]}{f.required ? " · obligatorio" : ""}</li>)}{preview.requirements.documents.map(d => <li key={d.document_key}>Documento: {d.label} ({d.accepted_media_types.map(t => mediaLabels[t]).join(", ")})</li>)}{preview.requirements.request_ownership ? <li>Participaciones declaradas</li> : null}</ul><p>No aplican en este contexto: {[...preview.requirements.excluded_field_ids, ...preview.requirements.excluded_document_keys].join(", ") || "ninguno"}.</p>
          {manager && selected?.status === "draft" && !dirty ? <button type="button" className="button button-primary" disabled={busy || Boolean(pending)} onClick={() => void operate(publish)}>Publicar exactamente este borrador</button> : <p>Guarda el borrador y previsualízalo para habilitar la publicación.</p>}</> : null}
      </section>
      {selected ? <section aria-label="Versiones"><h3>Versiones conservadas</h3><button type="button" className="button button-secondary" disabled={busy || dirty || !manager} onClick={() => void operate(async () => setHistory(await templateHistory(token, tenant, selected.template_id)))}>Consultar historial</button><ul>{history.map(item => <li key={item.revision}><button type="button" className="button button-secondary" disabled={busy || dirty} onClick={() => opened(item)}>Revisión {item.revision} · {item.status === "published" ? "Publicada" : "Borrador"}</button> {item.content.change_reason}</li>)}</ul><details><summary>Integridad</summary><code className="hash-text">{selected.sha256}</code></details></section> : null}
    </Panel> : null}
  </div>;
}

export function KybTemplateWorkspace() {
  const { session } = usePrivateWorkspace();
  return <><PrivateWorkspaceAccess />{session?.principal.tenant_id ? <TemplateStudio key={JSON.stringify([session.principal.tenant_id, session.principal.principal_id, session.token, session.expiresAt, session.principal.permissions])} token={session.token} tenant={session.principal.tenant_id} actor={session.principal.principal_id} manager={session.principal.permissions.includes("*") || session.principal.permissions.includes("kyb:template")} /> : null}</>;
}
