import { useEffect, useRef, useState } from "react";
import { CheckCircle2, ListChecks, ShieldAlert } from "lucide-react";
import { buyerChannelLabels, buyerChannelSchema, buyerIndustrySchema } from "../buyer-intent";
import { currentDecisionYear } from "../decision-read";
import { capabilityKeys, dispositionLabels, previewPlan, type CapabilityCatalog, type PlanInput, type PlanPreview } from "../investigations";
import { populationLabels, populations, REVIEWED_CIIU_VERSION, verdictLabels } from "../market-answerability";
import { AnswerabilityCells, IndustryResolutionView } from "./MarketAnswerability";
import { Badge, CoverageNotice, EmptyState, ErrorState, Panel } from "./ui";

const stageLabels = { plans: "Planes anuales (PAA)", processes: "Procesos publicados", contracts: "Contratos registrados" } as const;
const keyLabels: Record<typeof capabilityKeys[number], string> = {
  company_directory_lookup: "Buscar la organización en el directorio", organization_screening: "Verificar OFAC SDN por nombre",
  procurement_stage_lookup: "Buscar la frase en SECOP", "decision:procurement-methods": "Modalidades de contratación pública",
  "decision:procurement-sectors": "Sectores compradores públicos", "decision:public-contracts": "Tipos de contrato público",
  "decision:crop-supply": "Producción agrícola reportada", "decision:tourism-register": "Registros turísticos", consumer_survey_brief: "Acceso digital y uso de IA (DANE)",
  territory_comparison: "Comparar los dos departamentos",
};
const capabilityOf = (key: typeof capabilityKeys[number]): CapabilityCatalog["context"]["available"][number] => key.startsWith("decision:") ? "decision_recipe_read" : key as CapabilityCatalog["context"]["available"][number];
const empty = (question: string): PlanInput => ({ question, subject_name: null, subject_nit: null, department: null, comparator_department: null, year: 2024, procurement_term: null, procurement_stages: [], requested_capabilities: [], excluded_steps: [] });
const megabytes = (bytes: number) => `${(bytes / 1_048_576).toLocaleString("es-CO", { maximumFractionDigits: 1 })} MiB`;
type IndustryDraft = { mode: "" | "unknown" | "declared"; scheme: string; versionMode: string; version: string; code: string };
const industryDraft = (input?: PlanInput): IndustryDraft => {
  const value = input?.buyer_industry;
  if (!value) return { mode: "", scheme: "", versionMode: "", version: "", code: "" };
  if (value.status === "unknown") return { mode: "unknown", scheme: "", versionMode: "", version: "", code: "" };
  const reviewed = value.scheme === "CIIU" && value.version === REVIEWED_CIIU_VERSION;
  return { mode: "declared", scheme: value.scheme, versionMode: value.scheme === "CIIU" ? reviewed ? "reviewed" : "other" : "", version: reviewed ? "" : value.version, code: value.code };
};
/** The private declaration as a closed value, or an explicit validation failure. */
function industryValue(draft: IndustryDraft) {
  if (!draft.mode) return { ok: true as const, value: null };
  if (draft.mode === "unknown") return { ok: true as const, value: { status: "unknown" as const } };
  const parsed = buyerIndustrySchema.safeParse({ status: "declared", scheme: draft.scheme, version: draft.scheme === "CIIU" && draft.versionMode === "reviewed" ? REVIEWED_CIIU_VERSION : draft.version, code: draft.code });
  return parsed.success ? { ok: true as const, value: parsed.data } : { ok: false as const };
}

/** S25: explicit scope → server-compiled bounded plan → explicit approval. Nothing runs on typing. */
export function InvestigationPlanner({ token, catalog, initialQuestion, initialInput, approveLabel, canRun, busy, onApprove }: { token: string; catalog: CapabilityCatalog; initialQuestion: string; initialInput?: PlanInput; approveLabel?: string; canRun: boolean; busy: boolean; onApprove: (preview: PlanPreview) => void }) {
  const [draft, setDraft] = useState<PlanInput>(() => initialInput ?? empty(initialQuestion));
  const [industry, setIndustry] = useState<IndustryDraft>(() => industryDraft(initialInput));
  const [preview, setPreview] = useState<PlanPreview | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const attempt = useRef(0);
  useEffect(() => () => { attempt.current += 1; }, []);
  const departments = Object.entries(catalog.context.departments).sort((a, b) => a[1].localeCompare(b[1], "es"));
  const available = new Set(catalog.context.available);
  // Any scope edit visibly invalidates the reviewed plan until it is previewed again.
  const change = (patch: Partial<PlanInput>) => { attempt.current += 1; setDraft(current => ({ ...current, ...patch })); setPreview(null); setError(null); setLoading(false); };
  const review = async (input: PlanInput) => {
    const current = ++attempt.current; setLoading(true); setError(null);
    try { const value = await previewPlan(token, input); if (current === attempt.current) { setPreview(value); setDraft(value.input); } }
    catch (failure) { if (current === attempt.current) setError(failure); }
    finally { if (current === attempt.current) setLoading(false); }
  };
  const toggle = <T,>(items: T[], item: T, on: boolean) => on ? [...items.filter(value => value !== item), item] : items.filter(value => value !== item);
  const editIndustry = (patch: Partial<IndustryDraft>) => { change({}); setIndustry(current => ({ ...current, ...patch })); };
  const submit = () => {
    const declared = industryValue(industry);
    if (!declared.ok) { setError(new Error("Declara esquema, versión y código de cuatro dígitos de la industria, o elige Desconocida explícitamente.")); return; }
    void review({ ...draft, buyer_industry: declared.value });
  };
  const nullable = (value: string) => value.trim() ? value : null;
  return <div className="stack">
    <Panel title="1. Pregunta y alcance explícito" subtitle="El texto de la pregunta solo activa reglas revisadas; nunca se convierte en SQL, en una fuente o en un filtro. El alcance que indiques es lo único que se consulta.">
      <form className="work-form-grid" onSubmit={event => { event.preventDefault(); submit(); }}>
        <label className="work-wide">Pregunta de investigación<textarea required minLength={8} maxLength={500} rows={3} value={draft.question} onChange={event => change({ question: event.target.value })} placeholder="Ej. ¿Qué contratos de software registra el Estado en Antioquia y la empresa aparece en listas restrictivas?" /></label>
        <label>Organización (nombre literal, opcional)<input maxLength={120} value={draft.subject_name ?? ""} onChange={event => change({ subject_name: nullable(event.target.value) })} placeholder="Razón social" /></label>
        <label>NIT de la organización (opcional)<input inputMode="numeric" pattern="[89][0-9]{8}" maxLength={9} value={draft.subject_nit ?? ""} onChange={event => change({ subject_nit: nullable(event.target.value.replace(/\D/g, "")) })} placeholder="9 dígitos, sin dígito de verificación" /></label>
        <label>Departamento principal<select value={draft.department ?? ""} disabled={!departments.length} onChange={event => change({ department: event.target.value || null, ...(event.target.value === draft.comparator_department || !event.target.value ? { comparator_department: null } : {}) })}><option value="">Sin territorio</option>{departments.map(([code, name]) => <option key={code} value={code}>{name}</option>)}</select></label>
        <label>Departamento comparador<select value={draft.comparator_department ?? ""} disabled={!draft.department} onChange={event => change({ comparator_department: event.target.value || null })}><option value="">Sin comparador</option>{departments.filter(([code]) => code !== draft.department).map(([code, name]) => <option key={code} value={code}>{name}</option>)}</select></label>
        {!departments.length ? <p className="work-wide muted">El catálogo territorial no está configurado en este servidor; no se ofrece un departamento por defecto.</p> : null}
        <label>Año de referencia<select value={draft.year} onChange={event => change({ year: Number(event.target.value) })}>{Array.from({ length: currentDecisionYear() - 2021 }, (_, index) => 2022 + index).map(year => <option key={year} value={year}>{year}</option>)}</select></label>
        <label>Frase pública para SECOP (opcional)<input maxLength={80} value={draft.procurement_term ?? ""} onChange={event => change({ procurement_term: nullable(event.target.value) })} placeholder="Se envía literalmente a la fuente pública" /></label>
        <fieldset className="work-fieldset work-wide"><legend>Población, canal comprador e industria</legend>
          <div className="work-form-grid">
            <label>Población o segmento<select value={draft.population ?? ""} onChange={event => change({ population: event.target.value ? populations.find(item => item === event.target.value) ?? null : null })}><option value="">Sin población declarada</option>{populations.map(item => <option key={item} value={item}>{populationLabels[item]}</option>)}</select></label>
            <label>Canal comprador<select value={draft.buyer_channel ?? ""} onChange={event => { const parsed = buyerChannelSchema.safeParse(event.target.value); change({ buyer_channel: parsed.success ? parsed.data : null }); }}><option value="">Sin canal comprador</option>{buyerChannelSchema.options.map(item => <option key={item} value={item}>{buyerChannelLabels[item]}</option>)}</select></label>
            <label>Industria del comprador<select value={industry.mode} onChange={event => editIndustry({ mode: event.target.value as IndustryDraft["mode"] })}><option value="">No declarada</option><option value="unknown">Desconocida explícitamente</option><option value="declared">Tengo una clasificación declarada</option></select></label>
            {industry.mode === "declared" ? <>
              <label>Esquema<select value={industry.scheme} onChange={event => editIndustry({ scheme: event.target.value, versionMode: "" })}><option value="">Selecciona esquema</option><option value="CIIU">CIIU</option><option value="ISIC">ISIC</option></select></label>
              {industry.scheme === "CIIU" ? <label>Versión de la CIIU<select value={industry.versionMode} onChange={event => editIndustry({ versionMode: event.target.value })}><option value="">Selecciona versión</option><option value="reviewed">{REVIEWED_CIIU_VERSION} · correspondencia revisada</option><option value="other">Otra versión publicada</option></select></label> : null}
              {industry.scheme && (industry.scheme !== "CIIU" || industry.versionMode === "other") ? <label>Versión publicada<input value={industry.version} maxLength={80} onChange={event => editIndustry({ version: event.target.value })} /></label> : null}
              <label>Código de clase<input value={industry.code} inputMode="numeric" maxLength={4} pattern="[0-9]{4}" onChange={event => editIndustry({ code: event.target.value.replace(/\D/g, "") })} /></label>
            </> : null}
          </div>
          <p className="muted">La población fija el denominador y el canal decide qué evidencia responde: las compras públicas nunca se presentan como demanda de hogares o empresas privadas. La industria es una declaración privada; solo una correspondencia revisada selecciona un paquete sectorial.</p>
        </fieldset>
        <fieldset className="work-fieldset work-wide"><legend>Etapas de SECOP que se consultarán</legend><div className="tag-row">{(Object.keys(stageLabels) as (keyof typeof stageLabels)[]).map(stage => <label key={stage} className="work-check"><input type="checkbox" checked={draft.procurement_stages.includes(stage)} onChange={event => change({ procurement_stages: toggle(draft.procurement_stages, stage, event.target.checked) })} />{stageLabels[stage]}</label>)}</div><p className="muted">Planes, procesos y contratos son consultas separadas; no se suman ni se unen.</p></fieldset>
        <fieldset className="work-fieldset work-wide"><legend>Capacidades aprobadas que quieres añadir</legend><div className="investigation-capabilities">{capabilityKeys.map(key => { const on = available.has(capabilityOf(key)); return <label key={key} className="work-check"><input type="checkbox" disabled={!on} checked={draft.requested_capabilities.includes(key)} onChange={event => change({ requested_capabilities: toggle(draft.requested_capabilities, key, event.target.checked) })} />{keyLabels[key]}{on ? null : <small> · no configurada</small>}</label>; })}</div></fieldset>
        <div className="work-wide action-row"><button className="button button-primary" disabled={loading || busy}><ListChecks size={16} />{loading ? "Preparando plan…" : "Revisar plan acotado"}</button><span className="muted">Revisar el plan no consulta ninguna fuente.</span></div>
      </form>
      {error ? <ErrorState error={error} /> : null}
    </Panel>
    {!preview ? <EmptyState title={loading ? "Compilando el plan con las reglas revisadas" : "Todavía no hay un plan revisado"} detail="Verás los pasos aprobados, sus fuentes, límites y unidades de costo, y las preguntas que quedan sin capacidad aprobada." /> : <PlanReview preview={preview} canRun={canRun} busy={busy || loading} {...(approveLabel ? { approveLabel } : {})} onExclude={(stepId, excluded) => void review({ ...preview.input, excluded_steps: toggle(preview.input.excluded_steps, stepId, excluded) })} onApprove={() => onApprove(preview)} />}
  </div>;
}

export function PlanReview({ preview, canRun, busy, onExclude, onApprove, approvedLabel, approvedBy, approveLabel = "Aprobar esta versión del plan" }: { preview: PlanPreview; canRun: boolean; busy: boolean; onExclude?: (stepId: string, excluded: boolean) => void; onApprove?: () => void; approvedLabel?: string; approvedBy?: string; approveLabel?: string }) {
  const { budget } = preview;
  const excluded = preview.unsupported.filter(item => item.disposition === "excluded_by_user");
  return <Panel title={approvedLabel ? "Plan aprobado" : "2. Plan acotado para aprobar"} subtitle={`${budget.steps} pasos secuenciales · reglas ${preview.planner_version} · huella ${preview.preview_sha256.slice(0, 12)}${approvedBy ? ` · aprobado por ${approvedBy}` : ""}`} action={<Badge tone={preview.executable ? "info" : "warning"}>{approvedLabel ?? (preview.executable ? "Revisión pendiente" : "Sin pasos ejecutables")}</Badge>}>
    {preview.answerability ? <PlanAnswerabilityView answerability={preview.answerability} /> : null}
    {preview.topics.length ? <p>Temas reconocidos: {preview.topics.map(topic => `${topic.label} («${topic.matched_text}»)`).join(" · ")}.</p> : <p>No se reconoció un tema; solo se usa el alcance explícito.</p>}
    <div className="table-scroll"><table className="data-table investigation-plan-table"><caption className="sr-only">Pasos del plan con fuentes y límites</caption><thead><tr><th>Paso</th><th>Pregunta</th><th>Fuentes</th><th>Límites</th><th>Costo</th>{onExclude ? <th>Incluir</th> : null}</tr></thead><tbody>
      {preview.steps.map(step => <tr key={step.step_id}><td><strong>{step.ordinal}. {step.title}</strong>{step.depends_on.length ? <small><br />Depende de {step.depends_on.join(", ")}</small> : null}</td><td>{step.subquestion}<details><summary>Límites de interpretación</summary><ul>{step.limitations.map(item => <li key={item}>{item}</li>)}</ul></details></td><td>{step.source_ids.join(", ")}</td><td>≤ {step.limits.max_rows} observaciones · ≤ {megabytes(step.limits.max_bytes)} · ≤ {step.limits.timeout_seconds} s · ≤ {step.limits.max_source_calls} llamadas</td><td>{step.limits.cost_units} u.</td>{onExclude ? <td><label className="work-check"><input type="checkbox" checked disabled={busy} onChange={() => onExclude(step.step_id, true)} aria-label={`Excluir ${step.title}`} />Incluido</label></td> : null}</tr>)}
    </tbody></table></div>
    {!preview.steps.length ? <p role="status">Ningún paso aprobado puede ejecutarse con este alcance.</p> : null}
    <dl className="detail-grid investigation-budget"><div><dt>Presupuesto total</dt><dd>≤ {budget.max_rows} observaciones · ≤ {megabytes(budget.max_bytes)} leídos</dd></div><div><dt>Duración máxima</dt><dd>≤ {budget.max_duration_seconds} s en total; hasta {budget.max_attempts_per_step} intentos por paso</dd></div><div><dt>Llamadas a fuentes</dt><dd>≤ {budget.max_source_calls} (la reutilización de evidencia cuenta cero)</dd></div><div><dt>Unidades internas de costo</dt><dd>{budget.cost_units} u. · sin proveedor de pago autorizado; no es un precio</dd></div></dl>
    {preview.unsupported.length ? <section aria-label="Preguntas sin respuesta en este plan"><h3><ShieldAlert size={16} /> Partes que no se responderán</h3><ul className="investigation-unsupported">{preview.unsupported.map(item => <li key={item.item_id}><Badge tone={item.disposition === "no_approved_capability" || item.disposition === "channel_incompatible" ? "warning" : "neutral"}>{dispositionLabels[item.disposition]}</Badge> <strong>{item.label}</strong>{item.matched_text ? <> («{item.matched_text}»)</> : null}: {item.reason}{onExclude && item.disposition === "excluded_by_user" && excluded.includes(item) && item.item_id.startsWith("excluded-") ? <> <button type="button" className="table-action" disabled={busy} onClick={() => onExclude(item.item_id.slice("excluded-".length), false)}>Volver a incluir</button></> : null}</li>)}</ul></section> : null}
    <CoverageNotice>Aprobar crea una versión inmutable del plan con esta huella. La ejecución es un paso separado; el resultado nunca es una aprobación de cumplimiento ni una recomendación.</CoverageNotice>
    {onApprove ? <div className="action-row"><button className="button button-primary" disabled={!preview.executable || !canRun || busy} onClick={onApprove}><CheckCircle2 size={16} />{approveLabel}</button>{!canRun ? <span className="muted">Tu rol puede revisar planes, pero no aprobarlos ni ejecutarlos.</span> : null}</div> : null}
  </Panel>;
}

function PlanAnswerabilityView({ answerability }: { answerability: NonNullable<PlanPreview["answerability"]> }) {
  const channel = answerability.buyer_channel;
  return <section className="stack" aria-label="Qué se puede responder con este alcance">
    <h3>Qué se puede responder con este alcance</h3>
    <p>Población: {answerability.population ? populationLabels[answerability.population] : "sin declarar"} · Canal: {channel ? buyerChannelLabels[channel] : "sin canal comprador"}{answerability.verdict ? <> · <Badge tone={answerability.verdict === "not_answerable_with_current_sources" ? "warning" : "info"}>{verdictLabels[answerability.verdict]}</Badge></> : null}</p>
    <p>{answerability.summary}</p>
    {answerability.cells.length ? <AnswerabilityCells cells={answerability.cells} caption="Clases de evidencia para el canal declarado" /> : null}
    {answerability.industry ? <IndustryResolutionView resolution={answerability.industry} packsApply={!channel || channel === "private_businesses"} /> : null}
  </section>;
}
