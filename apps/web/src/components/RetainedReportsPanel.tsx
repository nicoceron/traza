import { useEffect, useRef, useState } from "react";
import { compareRetainedReports, createDerivative, pendingDerivative, previewRedaction, readRetainedReport, recoverDerivative, resendDerivative, type RedactionPreview, type ReportDerivative, type ReportScope, type ReportSelection, type RetainedView } from "../report-views";
import { ReportSourceImpact } from "./WorkflowSourceImpact";

export type RetainedReportOption = { revision: number; state: { report_id: string; version: number; status: string } };
function Value({ value }: { value: unknown }) { return <pre className="work-json">{JSON.stringify(value, null, 2)}</pre>; }
function Binding({ view }: { view: RetainedView }) { return <><p>{view.derivative ? "Extracto de campos seleccionados" : "Informe original"} · revisión {view.binding.case_revision} · corte {new Date(view.binding.cutoff).toLocaleString("es-CO")}</p><p>Informe <code>{view.binding.report_id}</code> · versión {view.binding.report_version}</p><details><summary>Procedencia e integridad</summary><p>Entrada retenida <code>{view.binding.input_sha256}</code></p><p>Revisión privada <code>{view.binding.work_sha256}</code></p><p>Plantilla {view.binding.template_code} / {view.binding.template_version}</p><p>Autor: {view.author} · revisor: {view.reviewer ?? "sin revisor declarado"}</p><ul>{view.caveats.map((text, i) => <li key={i}>{text}</li>)}</ul></details></>; }
const messages: Record<string, string> = {
  REPORT_VIEW_VERSION_CONFLICT: "El estado del informe cambió. Consulta la lista y selecciona su versión vigente; no se sustituyó por otro informe.",
  REPORT_VIEW_NOT_READY: "El informe aún no tiene archivos verificados.",
  REPORT_VIEW_UNSUPPORTED: "La plantilla de este informe no admite esta vista estructurada. Los archivos originales permanecen disponibles.",
  REPORT_REDACTION_PREVIEW_CHANGED: "La vista previa cambió. Revisa de nuevo los campos antes de crear el extracto.",
  REPORT_DERIVATIVE_OPERATION_NOT_FOUND: "No se encontró una solicitud confirmada. Puedes reenviar la misma clave; no se creará una operación distinta.",
  REPORT_RECONCILE_REQUIRED: "Resuelve la solicitud pendiente antes de preparar otro extracto.",
};
/** Mounted with an actor/token/case key so response generations never span sessions. */
export function RetainedReportsPanel({ token, scope, reports, canCreate, disabled, onCreated }: { token: string; scope: ReportScope; reports: RetainedReportOption[]; canCreate: boolean; disabled: boolean; onCreated: () => Promise<void> }) {
  const [leftId, setLeft] = useState(""); const [rightId, setRight] = useState("");
  const [left, setLeftView] = useState<RetainedView | null>(null); const [right, setRightView] = useState<RetainedView | null>(null);
  const [selected, setSelected] = useState<string[]>([]); const [preview, setPreview] = useState<RedactionPreview | null>(null); const [acknowledged, setAcknowledged] = useState(false);
  const [pending, setPending] = useState(() => Boolean(pendingDerivative(scope))); const [receipt, setReceipt] = useState<ReportDerivative | null>(null);
  const [busy, setBusy] = useState(false); const [error, setError] = useState("");
  const generation = useRef(0); const alive = useRef(true);
  useEffect(() => { alive.current = true; return () => { alive.current = false; generation.current += 1; }; }, []);
  const options = reports.filter(item => ["ready_for_review", "released"].includes(item.state.status));
  const choose = (reportId: string): ReportSelection => { const value = options.find(item => item.state.report_id === reportId); if (!value) throw new Error("REPORT_SELECTION_REQUIRED"); return { reportId, version: value.state.version, revision: value.revision }; };
  const run = async (operation: (current: () => boolean) => Promise<void>) => {
    const epoch = ++generation.current; const current = () => alive.current && epoch === generation.current;
    setBusy(true); setError("");
    try { await operation(current); } catch (failure) { if (current()) { const code = failure instanceof Error ? failure.message : ""; setError(messages[code] ?? `No se confirmó el resultado${/^[A-Z_0-9]+$/.test(code) ? ` (${code})` : ""}. Consulta la solicitud pendiente antes de continuar.`); } }
    finally { if (current()) { setBusy(false); setPending(Boolean(pendingDerivative(scope))); } }
  };
  const changeSelection = (side: "left" | "right", value: string) => {
    generation.current += 1; setBusy(false); setError("");
    if (side === "left") { setLeft(value); setLeftView(null); setSelected([]); setPreview(null); setAcknowledged(false); setReceipt(null); }
    else { setRight(value); setRightView(null); }
  };
  const saved = async (value: ReportDerivative, current: () => boolean) => { if (current()) { setReceipt(value); setPreview(null); setAcknowledged(false); await onCreated(); } };
  const rows = left && right && left.binding.report_id !== right.binding.report_id ? compareRetainedReports(left, right) : [];
  return <section className="stack" aria-labelledby="retained-reports-title"><h3 id="retained-reports-title">Comparar informes retenidos y preparar un extracto</h3>
    <p>Selecciona informes concretos. La comparación usa sus entradas conservadas, su revisión y su fecha de corte. Un campo ausente no prueba que desapareció de una fuente; tampoco declara que otro informe lo haya sustituido.</p>
    <div className="action-row"><label>Informe A<select value={leftId} disabled={busy} onChange={event => changeSelection("left", event.target.value)}><option value="">Seleccionar informe</option>{options.map(item => <option key={item.state.report_id} value={item.state.report_id}>Rev. {item.revision} · {item.state.report_id} · v{item.state.version}</option>)}</select></label>
      <button type="button" className="button button-secondary" disabled={busy || !leftId} onClick={() => void run(async current => { const value = await readRetainedReport(token, scope, choose(leftId), current); if (current()) setLeftView(value); })}>Abrir entrada del informe A</button>
      <label>Informe B<select value={rightId} disabled={busy} onChange={event => changeSelection("right", event.target.value)}><option value="">Seleccionar segundo informe</option>{options.filter(item => item.state.report_id !== leftId).map(item => <option key={item.state.report_id} value={item.state.report_id}>Rev. {item.revision} · {item.state.report_id} · v{item.state.version}</option>)}</select></label>
      <button type="button" className="button button-secondary" disabled={busy || !leftId || !rightId || leftId === rightId} onClick={() => void run(async current => { setLeftView(null); setRightView(null); setPreview(null); setAcknowledged(false); const [a, b] = await Promise.all([readRetainedReport(token, scope, choose(leftId), current), readRetainedReport(token, scope, choose(rightId), current)]); if (current()) { setLeftView(a); setRightView(b); } })}>Comparar estas dos entradas</button></div>
    {left ? <section aria-label="Entrada del informe A"><h4>Informe A: {left.title}</h4><Binding view={left} /><ReportSourceImpact token={token} tenant={scope.tenant} caseId={scope.caseId} revision={left.binding.case_revision} /></section> : null}
    {right ? <section aria-label="Entrada del informe B"><h4>Informe B: {right.title}</h4><Binding view={right} /><ReportSourceImpact token={token} tenant={scope.tenant} caseId={scope.caseId} revision={right.binding.case_revision} /></section> : null}
    {left && right && left.binding.report_id !== right.binding.report_id ? <div className="table-scroll"><table><caption>Diferencias de contenido retenido entre A y B</caption><thead><tr><th>Campo o grupo</th><th>Estado</th><th>Informe A</th><th>Informe B</th></tr></thead><tbody>{rows.map(row => <tr key={row.field_id}><th>{row.label}</th><td>{{ same: "Igual", changed: "Valor diferente", only_left: "Solo está en A", only_right: "Solo está en B" }[row.change]}</td><td>{row.before ? <Value value={row.before.value} /> : "No incluido en esta entrada"}</td><td>{row.after ? <Value value={row.after.value} /> : "No incluido en esta entrada"}</td></tr>)}</tbody></table></div> : null}
    {pending ? <div className="work-message" role="status"><p>Hay una solicitud de extracto pendiente de confirmación. Se conserva su clave, su selección y la huella del informe original.</p><button type="button" className="button button-secondary" disabled={busy} onClick={() => void run(async current => saved(await recoverDerivative(token, scope, current), current))}>Recuperar solicitud de extracto</button>{canCreate ? <button type="button" className="button button-secondary" disabled={busy || disabled} onClick={() => void run(async current => saved(await resendDerivative(token, scope, current), current))}>Reenviar la misma solicitud</button> : null}</div> : null}
    {left && canCreate && !left.derivative ? <fieldset disabled={busy || disabled || pending} className="work-fieldset"><legend>Campos del informe A que incluirá el extracto</legend><p>Todo está omitido inicialmente. Cada grupo seleccionado conserva su contenido completo: puede contener nombres, notas privadas, razones o condiciones. Esta selección no anonimiza el contenido. El título y los autores originales no se copian.</p>
      {left.fields.map(item => <details className="work-supplier" key={item.field_id}><summary><label><input type="checkbox" checked={selected.includes(item.field_id)} onChange={event => { setSelected(previous => event.target.checked ? [...previous, item.field_id].sort() : previous.filter(value => value !== item.field_id)); setPreview(null); setAcknowledged(false); }} />{item.label}</label></summary><p>{item.context}</p><Value value={item.value} /></details>)}
      <button type="button" className="button button-secondary" disabled={!selected.length} onClick={() => void run(async current => { setPreview(null); setAcknowledged(false); const value = await previewRedaction(token, scope, left, selected, current); if (current()) setPreview(value); })}>Revisar vista previa del extracto</button>
      {preview ? <div className="stack"><h4>Contenido confirmado por el servidor</h4><p>{preview.fields.length} campos o grupos incluidos · {preview.omitted_fields} omitidos. Se conservan obligatoriamente la revisión, el corte, las huellas de procedencia y estos límites:</p><ul>{preview.mandatory_caveats.map((text, i) => <li key={i}>{text}</li>)}</ul>{preview.fields.map(item => <details key={item.field_id} open><summary>{item.label}</summary><p>{item.context}</p><Value value={item.value} /></details>)}<label><input type="checkbox" checked={acknowledged} onChange={event => setAcknowledged(event.target.checked)} />Revisé los valores completos incluidos y los límites. Autorizo crear este extracto privado.</label><button type="button" className="button button-primary" disabled={!acknowledged} onClick={() => void run(async current => saved(await createDerivative(token, scope, preview, current), current))}>Crear extracto con estos campos</button></div> : null}
    </fieldset> : left?.derivative ? <p>Este informe ya es un extracto. Para otra selección, abre su informe original.</p> : null}
    {receipt ? <p className="work-message" role="status">Solicitud guardada y verificada: <code>{receipt.report_id}</code>. La generación de archivos es un paso separado: usa «Ejecutar o recuperar generación» en la lista. Revisa el PDF o HTML terminado antes de compartir ese identificador.</p> : null}
    {busy ? <p role="status">Verificando la entrada retenida y la solicitud…</p> : null}{error ? <p role="alert" className="work-error">{error}</p> : null}
  </section>;
}
