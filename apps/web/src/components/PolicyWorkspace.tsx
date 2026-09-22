import { useEffect, useRef, useState } from "react";
import { canonicalHash } from "../opportunities";
import { listPolicies, mutatePolicy, pendingPolicy, policyContentSchema, policyHistory, readPolicy, reconcilePolicy, testPolicy, type PolicyContent, type PolicyPreview, type PolicyRevision } from "../policies";
import { usePrivateWorkspace, PrivateWorkspaceAccess } from "./PrivateWorkspace";
import { Badge, CoverageNotice, EmptyState, ErrorState, Panel } from "./ui";

const freshContent = (): PolicyContent => ({ name: "", purpose: "", jurisdiction: "", subject_type: "legal_entity", checks: [], independent_reviewer: true, review_role: "reviewer", priority_rule: "mandatory_gaps_then_candidate_findings_then_routine/1", change_reason: "" });
const requirementLabels = { required: "Obligatoria", optional: "Opcional", not_applicable: "No aplica; exige justificación" };

function PolicyStudio({ token, tenant, actor, manager }: { token: string; tenant: string; actor: string; manager: boolean }) {
  const [items, setItems] = useState<PolicyRevision[]>([]); const [cursor, setCursor] = useState<string | null>(null);
  const [selected, setSelected] = useState<PolicyRevision | null>(null); const [content, setContent] = useState(freshContent);
  const [preview, setPreview] = useState<PolicyPreview | null>(null); const [error, setError] = useState<Error | null>(null);
  const [busy, setBusy] = useState(false); const [dirty, setDirty] = useState(false); const [pending, setPending] = useState(() => pendingPolicy(tenant, actor));
  const [history, setHistory] = useState<PolicyRevision[]>([]); const [historyCursor, setHistoryCursor] = useState<string | null>(null);
  const epoch = useRef(0);
  useEffect(() => { let current = true; void listPolicies(token, tenant, manager).then(page => { if (current) { setItems(page.items); setCursor(page.next_cursor); } }).catch(failure => { if (current) setError(failure instanceof Error ? failure : new Error("No fue posible cargar las políticas.")); }); return () => { current = false; epoch.current += 1; }; }, [token, tenant, manager]);
  useEffect(() => { if (!dirty) return; const warn = (event: BeforeUnloadEvent) => { event.preventDefault(); }; window.addEventListener("beforeunload", warn); return () => window.removeEventListener("beforeunload", warn); }, [dirty]);
  const edit = (change: (copy: PolicyContent) => void) => { const copy = structuredClone(content); change(copy); setContent(copy); setDirty(true); setPreview(null); epoch.current += 1; };
  const opened = (item: PolicyRevision) => { setSelected(item); setContent(item.content); setDirty(false); setPreview(null); setHistory([]); setHistoryCursor(null); };
  async function operate(action: () => Promise<void>) { const current = epoch.current; setBusy(true); setError(null); try { await action(); } catch (failure) { if (current === epoch.current) setError(failure instanceof Error ? failure : new Error("No se pudo completar la operación.")); } finally { if (current === epoch.current) { setBusy(false); setPending(pendingPolicy(tenant, actor)); } } }
  async function save() {
    const parsed = policyContentSchema.parse(content);
    const saved = await mutatePolicy(token, tenant, actor, selected ? { action: `draft:${selected.policy_id}`, body: { expected_revision: selected.revision, content: parsed } } : { action: "create", body: parsed });
    opened(saved); setItems(prior => [saved, ...prior.filter(item => item.policy_id !== saved.policy_id)]);
  }
  async function publish() {
    if (!selected || !preview || dirty || selected.status !== "draft") return;
    if (await canonicalHash(selected.content) !== preview.content_sha256) throw new Error("POLICY_PREVIEW_MISMATCH");
    const published = await mutatePolicy(token, tenant, actor, { action: `publish:${selected.policy_id}`, body: { expected_revision: selected.revision, content_sha256: preview.content_sha256 } });
    opened(published); setItems(prior => [published, ...prior.filter(item => item.policy_id !== published.policy_id)]);
  }
  return <div className="stack">
    <CoverageNotice>Las políticas son reglas de tu organización, no asesoría legal ni acreditación de proveedores. Publicar conserva una versión inmutable. Los casos existentes mantienen su versión; aplicar otra exige nueva revisión.</CoverageNotice>
    {error ? <ErrorState error={error} /> : null}
    {pending ? <Panel title="Operación pendiente de comprobar"><p>Se conserva su clave; una pérdida de conexión no demuestra que el guardado falló. Recupera el resultado antes de cambiar la intención.</p><button className="button button-primary" disabled={busy} onClick={() => void operate(async () => { opened(await reconcilePolicy(token, tenant, actor)); })}>Reconciliar operación</button></Panel> : null}
    <Panel title={manager ? "Políticas del espacio: última revisión" : "Políticas publicadas"}>
      {items.length ? <ul>{items.map(item => <li key={item.policy_id}><button className="button button-secondary" disabled={busy || dirty} onClick={() => void operate(async () => opened(await readPolicy(token, tenant, item.policy_id, item.revision, manager)))}>{item.content.name} · revisión {item.revision} · {item.status === "published" ? "Publicada" : "Borrador"}</button></li>)}</ul> : <EmptyState title="Sin políticas en esta vista" detail={manager ? "Crea una política con propósito y verificaciones explícitos." : "Un administrador debe publicar una política antes de seleccionarla en un caso."} />}
      {cursor ? <button className="button button-secondary" disabled={busy || dirty} onClick={() => void operate(async () => { const page = await listPolicies(token, tenant, manager, cursor); setItems(prior => [...prior, ...page.items]); setCursor(page.next_cursor); })}>Más políticas</button> : null}
      {manager ? <button className="button button-secondary" disabled={busy || dirty || Boolean(pending)} onClick={() => { setSelected(null); setContent(freshContent()); setPreview(null); }}>Nueva política</button> : null}
    </Panel>
    {manager || selected ? <Panel title={selected ? `${selected.content.name} · revisión ${selected.revision}` : "Nueva política"}>
      {selected ? <p>Guardada por {selected.updated_by} · {new Date(selected.updated_at).toLocaleString("es-CO")} · {selected.status === "published" ? "Las modificaciones crean un borrador nuevo; esta publicación permanece intacta." : "Borrador sin aplicar a casos."}</p> : null}
      <form className="stack" onSubmit={event => { event.preventDefault(); void operate(save); }}>
        <fieldset disabled={!manager || busy || Boolean(pending)} className="stack"><div className="work-form-grid">
          {([["name", "Nombre", 200], ["purpose", "Propósito de la revisión", 1000], ["jurisdiction", "Jurisdicción aplicable", 100], ["change_reason", "Razón de esta versión", 1000]] as const).map(([key, label, max]) => <label className="work-field" key={key}>{label}<input required maxLength={max} value={content[key]} onChange={event => edit(copy => { copy[key] = event.target.value; })} /></label>)}
          <label className="work-field">Tipo de sujeto<select value={content.subject_type} onChange={event => edit(copy => { copy.subject_type = event.target.value as PolicyContent["subject_type"]; })}><option value="legal_entity">Persona jurídica</option><option value="establishment">Establecimiento</option><option value="project">Proyecto</option></select></label>
        </div>
        <p>Revisor independiente con permiso vigente. Prioridad: información obligatoria pendiente o vencida → hallazgos candidatos → revisión ordinaria. Esta prioridad no mide probabilidad de riesgo ni decide aprobación.</p>
        {content.checks.map((check, index) => <fieldset className="panel" key={index}><legend>Verificación {index + 1}</legend><div className="work-form-grid">
          <label className="work-field">Nombre de verificación<input required maxLength={200} value={check.label} onChange={event => edit(copy => { copy.checks[index]!.label = event.target.value; })} /></label>
          <label className="work-field">Obtención de evidencia<select value={check.collection} onChange={event => edit(copy => { const item = copy.checks[index]!; item.collection = event.target.value as typeof item.collection; item.source_id = ""; item.check_id = item.collection === "manual_evidence" ? `manual:${crypto.randomUUID()}` : ""; })}><option value="manual_evidence">Evidencia manual; sin conexión automática</option><option value="existing_reader">Lector existente; disponibilidad se verifica al ejecutar</option></select></label>
          {check.collection === "existing_reader" ? <label className="work-field">Fuente<select required value={check.source_id} onChange={event => edit(copy => { copy.checks[index]!.source_id = event.target.value; copy.checks[index]!.check_id = `source-${event.target.value}`; })}><option value="">Elige una fuente</option><option value="OFAC_SDN">OFAC SDN</option><option value="UN_SECURITY_COUNCIL">Consejo de Seguridad ONU</option></select></label> : <label className="work-field">Identificador de evidencia o fuente manual<input required maxLength={160} value={check.source_id} onChange={event => edit(copy => { copy.checks[index]!.source_id = event.target.value; })} /></label>}
          <label className="work-field">Aplicabilidad<select value={check.requirement} onChange={event => edit(copy => { copy.checks[index]!.requirement = event.target.value as typeof check.requirement; })}>{Object.entries(requirementLabels).map(([value, label]) => <option key={value} value={value}>{label}</option>)}</select></label>
          <label className="work-field">Vigencia máxima en horas<input required type="number" min={1} max={8760} value={check.freshness_hours || ""} onChange={event => edit(copy => { copy.checks[index]!.freshness_hours = event.target.value === "" ? 0 : Number(event.target.value); })} /></label>
          <label className="work-field">Justificación y alcance<input required maxLength={1000} value={check.rationale} onChange={event => edit(copy => { copy.checks[index]!.rationale = event.target.value; })} /></label>
        </div><button className="button button-secondary" type="button" onClick={() => edit(copy => { copy.checks.splice(index, 1); })}>Quitar verificación {index + 1}</button></fieldset>)}
        <button className="button button-secondary" type="button" disabled={content.checks.length >= 20} onClick={() => edit(copy => { copy.checks.push({ check_id: `manual:${crypto.randomUUID()}`, source_id: "", label: "", requirement: "required", collection: "manual_evidence", freshness_hours: 0, rationale: "" }); })}>Añadir verificación</button>
        <div className="action-row"><button className="button button-primary" type="submit" disabled={!dirty}>Guardar borrador</button><button className="button button-secondary" type="button" onClick={() => void operate(async () => setPreview(await testPolicy(token, policyContentSchema.parse(content))))}>Probar configuración sin consultar fuentes</button></div>
        </fieldset>
      </form>
      {dirty ? <p role="status">Cambios sin guardar. Guarda antes de cambiar de política; la versión publicada no cambia.</p> : null}
      {dirty && !busy ? <button className="button button-secondary" onClick={() => { setContent(selected?.content ?? freshContent()); setDirty(false); setPreview(null); }}>Descartar cambios sin guardar</button> : null}
      {preview ? <section aria-label="Prueba de configuración"><h3>Prueba de configuración</h3><p>Obligatorias: {preview.required_checks.join(", ")}</p><p>Requieren evidencia manual: {preview.manual_requirements.join(", ") || "Ninguna"}</p><p>Lectores configurados: {preview.readers.join(", ") || "Ninguno"}</p><p>{preview.priority_explanation}</p><ul>{preview.limitations.map(value => <li key={value}>{value}</li>)}</ul>{manager && selected?.status === "draft" && !dirty ? <button className="button button-primary" disabled={busy || Boolean(pending)} onClick={() => void operate(publish)}>Publicar exactamente este borrador</button> : <p>Guarda el borrador y vuelve a probarlo para habilitar su publicación.</p>}</section> : null}
      {selected ? <><details><summary>Integridad de la revisión</summary><code>{selected.sha256}</code><p>Referencia: {selected.policy_id}@{selected.revision}</p><Badge>{selected.status}</Badge></details><section aria-label="Versiones de política"><h3>Versiones conservadas</h3><button className="button button-secondary" disabled={busy || dirty} onClick={() => void operate(async () => { const page = await policyHistory(token, tenant, selected.policy_id, manager); setHistory(page.items); setHistoryCursor(page.next_cursor); })}>Consultar historial</button><ul>{history.map(item => <li key={item.revision}><button className="button button-secondary" disabled={busy || dirty} onClick={() => opened(item)}>Abrir revisión {item.revision} · {item.status === "published" ? "Publicada" : "Borrador"}</button> · {item.updated_by} · {new Date(item.updated_at).toLocaleString("es-CO")} · {item.content.change_reason}</li>)}</ul>{historyCursor ? <button className="button button-secondary" disabled={busy || dirty} onClick={() => void operate(async () => { const page = await policyHistory(token, tenant, selected.policy_id, manager, historyCursor); setHistory(prior => [...prior, ...page.items]); setHistoryCursor(page.next_cursor); })}>Versiones anteriores</button> : null}<p>Una revisión histórica puede consultarse; un guardado con versión antigua se rechaza para no sobrescribir trabajo posterior.</p></section></> : null}
    </Panel> : null}
  </div>;
}

export function PolicyWorkspace() {
  const { session } = usePrivateWorkspace();
  return <><PrivateWorkspaceAccess />{session?.principal.tenant_id ? <PolicyStudio key={`${session.principal.tenant_id}:${session.principal.principal_id}`} token={session.token} tenant={session.principal.tenant_id} actor={session.principal.principal_id} manager={session.principal.permissions.includes("*") || session.principal.permissions.includes("policy:manage")} /> : null}</>;
}
