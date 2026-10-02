import { createContext, useContext, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { z } from "zod";
import {
  scenarioFormValues, scenarioFromForm, scenarioOriginLabels, scenarioTemplates, scenarioUnitLabels, validateScenarioResult,
  type ScenarioCostSlot, type ScenarioInput, type ScenarioRequest, type ScenarioResult, type ScenarioTemplate,
} from "../scenarios";
import { Badge, CoverageNotice, EmptyState, ErrorState, Panel } from "./ui";

const InitialValues = createContext<Record<string, string | string[]>>({});

function Field({ label, name, type = "text", required = true, maxLength = 1000, children }: {
  label: string; name: string; type?: string; required?: boolean; maxLength?: number; children?: ReactNode;
}) {
  const value = useContext(InitialValues)[name];
  return <label className="work-field"><span>{label}</span>{children ?? <input name={name} type={type} required={required} maxLength={maxLength} autoComplete="off" defaultValue={value} />}</label>;
}

function InputFields({ name, label, unit }: { name: string; label: string; unit: ScenarioInput["unit"] }) {
  const values = useContext(InitialValues);
  const [origin, setOrigin] = useState(String(values[`${name}.origin`] ?? ""));
  return <fieldset className="panel"><legend>{label} · {scenarioUnitLabels[unit]}</legend>
    <div className="work-form-grid">
      <Field label={`${label}: valor`} name={`${name}.value`}><input name={`${name}.value`} required inputMode="decimal" autoComplete="off" maxLength={33} defaultValue={values[`${name}.value`]} onChange={event => { if (values[`${name}.value`] !== undefined && event.target.value !== values[`${name}.value`]) setOrigin(""); }} /></Field>
      <Field label={`${label}: origen`} name={`${name}.origin`}><select name={`${name}.origin`} required value={origin} onChange={event => setOrigin(event.target.value)}><option value="">Selecciona el origen</option>{Object.entries(scenarioOriginLabels).map(([value, text]) => <option key={value} value={value}>{text}</option>)}</select></Field>
      <Field label={`${label}: explicación y elegibilidad`} name={`${name}.explanation`} />
      <Field label={`${label}: referencia o registro del supuesto`} name={`${name}.locator`} />
      <Field label={`${label}: geografía original`} name={`${name}.geography`} />
      <Field label={`${label}: universo original`} name={`${name}.universe`} />
      <Field label={`${label}: válido desde`} name={`${name}.valid_from`} type="date" />
      <Field label={`${label}: válido hasta`} name={`${name}.valid_until`} type="date" />
      {origin === "source_reference" || origin === "proxy" ? <><Field label={`${label}: fuente`} name={`${name}.source_id`} /><Field label={`${label}: revisión de la fuente`} name={`${name}.source_revision`} /></> : null}
    </div>
    {values[`${name}.value`] !== undefined ? <p>Si cambias el valor conservado, selecciona de nuevo su origen. Una referencia anterior no acredita el valor editado; marca como supuesto lo que no provenga del registro citado.</p> : null}
    {origin === "proxy" ? <p>Este valor pertenece a otro alcance. La explicación debe justificar su uso como supuesto; no se convierte en observación del alcance elegido.</p> : null}
    <details><summary>Sensibilidad opcional de {label.toLocaleLowerCase("es-CO")}</summary><p>Cambia solo esta entrada, conservando las demás. Indica ambos límites y abarca el valor base. Esto no produce intervalos de confianza.</p><div className="work-form-grid"><Field label={`${label}: límite inferior`} name={`${name}.low`} required={false} /><Field label={`${label}: límite superior`} name={`${name}.high`} required={false} /></div></details>
  </fieldset>;
}

function SensitivityChart({ result }: { result: ScenarioResult }) {
  const rows = result.sensitivity;
  if (!rows.length) return <p>No se indicó un rango de sensibilidad. No se estimó incertidumbre estadística.</p>;
  const base = Number(result.result);
  const values = rows.flatMap(row => [Number(row.low_result), Number(row.high_result)]).concat(base);
  const min = Math.min(...values); const max = Math.max(...values);
  const x = (value: number) => max === min ? 400 : 160 + (value - min) / (max - min) * 480;
  return <section aria-label="Sensibilidad: una entrada a la vez">
    <h3>Sensibilidad de supuestos</h3><p>Los extremos son resultados calculados al variar una entrada; no son bandas de confianza. La tabla conserva la precisión completa.</p>
    <svg viewBox={`0 0 720 ${60 + rows.length * 42}`} role="img" aria-label="Rangos de resultado al variar individualmente las entradas, con una línea para el resultado base" style={{ display: "block", width: "100%", maxWidth: 900 }}>
      <line x1={x(base)} x2={x(base)} y1={10} y2={rows.length * 42 + 24} stroke="currentColor" strokeDasharray="4 4" />
      <text x={x(base)} y={rows.length * 42 + 47} textAnchor="middle" fill="currentColor" fontSize={12}>Base</text>
      {rows.map((row, index) => <g key={row.input_key}><text x={0} y={index * 42 + 30} fill="currentColor" fontSize={14}>{row.input_key}</text><line x1={x(Number(row.low_result))} x2={x(Number(row.high_result))} y1={index * 42 + 25} y2={index * 42 + 25} stroke="currentColor" strokeWidth={4} /><circle cx={x(Number(row.low_result))} cy={index * 42 + 25} r={5} fill="currentColor" /><circle cx={x(Number(row.high_result))} cy={index * 42 + 25} r={5} fill="currentColor" /></g>)}
    </svg>
    <div className="table-scroll" tabIndex={0} role="region" aria-label="Tabla de sensibilidad del escenario"><table className="data-table"><caption>Una entrada a la vez · resultados en {result.unit}</caption><thead><tr><th>Entrada</th><th>Entrada inferior</th><th>Resultado correspondiente</th><th>Entrada superior</th><th>Resultado correspondiente</th></tr></thead><tbody>{rows.map(row => <tr key={row.input_key}><th>{row.input_key}</th><td>{row.low_input}</td><td>{row.low_result}</td><td>{row.high_input}</td><td>{row.high_result}</td></tr>)}</tbody></table></div>
  </section>;
}

export function ScenarioResultView({ result }: { result: ScenarioResult }) {
  const inputs = Object.entries(result.request.inputs).concat(result.request.template === "delivered_cost" ? result.request.costs.map(cost => [cost.cost_id, cost.amount] as [string, ScenarioInput]) : []);
  return <section className="stack" aria-label="Resultado del escenario">
    <Badge tone="warning">Escenario condicionado · no es demanda observada</Badge>
    <h3>{result.request.title}</h3><p><strong>{result.result} {result.unit}</strong></p>
    <p>{result.request.scope.geography} · {result.request.scope.universe} · {result.request.scope.period_start} a {result.request.scope.period_end} · corte {result.request.scope.as_of}</p>
    <p>Fórmula: <code>{result.formula}</code> · versión {result.formula_version}</p>
    {result.request.template === "paint" ? <p>Base del área: {result.request.area_basis === "measured_existing_surface" ? "Superficie existente medida" : "Alcance de obra especificado"}. Pertinencia y exclusiones: {result.request.area_eligibility}</p> : null}
    {result.request.template === "delivered_cost" ? <><p>Base de entrega: {result.request.delivery_basis} · unidad: {result.request.delivered_unit} · moneda: {result.request.currency}</p><div className="table-scroll" tabIndex={0} role="region" aria-label="Compatibilidad de costos e impuestos"><table className="data-table"><caption>Compatibilidad de costos e impuestos; importes totales antes de dividir por la cantidad entregada.</caption><thead><tr><th>Componente</th><th>Moneda / entrega</th><th>Base tributaria</th><th>Impuesto / costos gravados</th></tr></thead><tbody>{result.request.costs.map(cost => <tr key={cost.cost_id}><th>{cost.cost_id}</th><td>{cost.currency} · {cost.delivery_basis}</td><td>{cost.tax_basis === "included" ? "Incluidos" : cost.tax_basis === "excluded" ? "Excluidos; registrados por separado" : "No aplica"}</td><td>{cost.tax_code ?? "No aplica"} · {cost.applies_to.join(", ") || "No aplica"}</td></tr>)}</tbody></table></div></> : null}
    <div className="table-scroll" tabIndex={0} role="region" aria-label="Entradas y origen del escenario"><table className="data-table"><caption>Valores utilizados y origen declarado; las referencias no acreditan autenticidad por sí solas.</caption><thead><tr><th>Entrada / valor</th><th>Origen</th><th>Alcance original</th><th>Vigencia</th><th>Referencia y explicación</th></tr></thead><tbody>{inputs.map(([key, input]) => <tr key={key}><th>{key}: {input.value} {scenarioUnitLabels[input.unit]}</th><td>{scenarioOriginLabels[input.origin]}</td><td>{input.geography} · {input.universe}</td><td>{input.valid_from} a {input.valid_until}</td><td>{input.explanation}<br />{input.locator}{input.source_id ? <><br />{input.source_id} · {input.source_revision}</> : null}</td></tr>)}</tbody></table></div>
    <SensitivityChart result={result} />
    <ul>{result.limitations.map(item => <li key={item}>{item}</li>)}</ul>
    <details><summary>Integridad del cálculo</summary><p>Precisión: {result.precision}</p><p>Entradas: <code>{result.input_sha256}</code></p><p>Resultado: <code>{result.sha256}</code></p></details>
  </section>;
}

export type ScenarioWorkspaceProps = {
  calculate: (request: ScenarioRequest, signal: AbortSignal) => Promise<unknown>;
  onSave?: (result: ScenarioResult) => Promise<void>;
  initialRequest?: ScenarioRequest;
  onInvalidate?: () => void;
  previewDetail?: ReactNode;
  saveLabel?: string;
  saveEnabled?: boolean;
};

export function ScenarioWorkspace({ calculate, onSave, initialRequest, onInvalidate, previewDetail, saveLabel, saveEnabled = true }: ScenarioWorkspaceProps) {
  const initialValues = useMemo(() => initialRequest ? scenarioFormValues(initialRequest) : {}, [initialRequest]);
  const [template, setTemplate] = useState<ScenarioTemplate>(initialRequest?.template ?? "paint");
  const [costs, setCosts] = useState<ScenarioCostSlot[]>(initialRequest?.template === "delivered_cost" ? initialRequest.costs.map(cost => ({ id: cost.cost_id, kind: cost.kind })) : [{ id: "product_1", kind: "product" }, { id: "freight_1", kind: "freight" }]);
  const [result, setResult] = useState<ScenarioResult | null>(null);
  const [error, setError] = useState<Error | null>(null);
  const [busy, setBusy] = useState(false); const [saving, setSaving] = useState(false); const [saved, setSaved] = useState(false);
  const epoch = useRef(0); const controller = useRef<AbortController | null>(null); const formRef = useRef<HTMLFormElement | null>(null);
  useEffect(() => () => { epoch.current += 1; controller.current?.abort(); }, []);
  const invalidate = () => { epoch.current += 1; controller.current?.abort(); setBusy(false); setResult(null); setError(null); setSaved(false); onInvalidate?.(); };
  async function calculateForm(form: HTMLFormElement) {
    invalidate(); const current = epoch.current; const abort = new AbortController(); controller.current = abort;
    try {
      const request = scenarioFromForm(new FormData(form), template, costs); setBusy(true);
      const calculated = await validateScenarioResult(await calculate(request, abort.signal), request);
      if (current === epoch.current) setResult(calculated);
    } catch (failure) {
      if (current === epoch.current && !abort.signal.aborted) setError(failure instanceof z.ZodError ? new Error("Completa las entradas, fechas y referencias. No se sustituyen campos vacíos por cero. Usa punto decimal y revisa ambos límites de sensibilidad.") : failure instanceof Error ? failure : new Error("No fue posible validar el escenario."));
    } finally { if (current === epoch.current) setBusy(false); }
  }
  async function save() {
    if (!result || !onSave) return; const current = epoch.current; setSaving(true); setError(null);
    try { await onSave(result); if (current === epoch.current) setSaved(true); }
    catch (failure) { if (current === epoch.current) setError(failure instanceof Error ? failure : new Error("No fue posible guardar el escenario.")); }
    finally { setSaving(false); }
  }
  return <InitialValues.Provider value={initialValues}><Panel title={initialRequest ? "Editar el escenario conservado" : "Escenarios con supuestos explícitos"} subtitle="Calcula consecuencias de entradas declaradas y conserva cada origen, unidad y límite. Las entradas privadas no se envían a fuentes públicas.">
    <CoverageNotice>Sin valores de demostración. Las cifras regionales usadas para otro establecimiento o territorio deben identificarse como proxy. La estimación de gasto de hogares permanece deshabilitada hasta validar registros elegibles, diseño muestral, ponderaciones, periodos de recuerdo, denominadores, privacidad e incertidumbre.</CoverageNotice>
    <form ref={formRef} className="stack" onChange={invalidate} onSubmit={event => { event.preventDefault(); void calculateForm(event.currentTarget); }}>
      <fieldset disabled={saving} className="stack">
        <Field name="template" label="Plantilla"><select value={template} disabled={Boolean(initialRequest)} onChange={event => { invalidate(); setTemplate(event.target.value as ScenarioTemplate); }} aria-label="Plantilla">{Object.entries(scenarioTemplates).map(([value, spec]) => <option value={value} key={value}>{spec.label}</option>)}</select></Field>
        <p>{scenarioTemplates[template].formula}</p>
        <div className="work-form-grid"><Field label="Título" name="title" maxLength={200} /><Field label="Pregunta" name="question" /><Field label="Geografía del escenario" name="geography" maxLength={300} /><Field label="Universo del escenario" name="universe" /><Field label="Inicio del periodo" name="period_start" type="date" /><Field label="Fin del periodo" name="period_end" type="date" /><Field label="Fecha de corte" name="as_of" type="date" /></div>
        {template === "paint" ? <div className="work-form-grid"><Field label="Base del área" name="area_basis"><select name="area_basis" required defaultValue={initialValues.area_basis ?? ""}><option value="">Selecciona una base pertinente</option><option value="measured_existing_surface">Superficie existente medida</option><option value="specified_construction_scope">Alcance de obra especificado</option></select></Field><Field label="Por qué esta área y etapa son pertinentes; exclusiones" name="area_eligibility" /></div> : null}
        {template === "delivered_cost" ? <div className="work-form-grid"><Field label="Moneda de entrega (código de tres letras)" name="currency" /><Field label="Unidad entregada" name="delivered_unit" /><Field label="Base de entrega, cantidad e incoterm aplicable" name="delivery_basis" /></div> : null}
        <div key={template} className="stack">{scenarioTemplates[template].inputs.map(([name, label, unit]) => <InputFields key={name} name={name} label={label} unit={unit} />)}</div>
        {template === "delivered_cost" ? <section className="stack" aria-label="Componentes del costo">
          <p>Declara importes totales para la misma cantidad y base de entrega, con moneda e impuestos explícitos. El sistema no convierte monedas ni añade un impuesto que ya esté incluido.</p>
          {costs.map(cost => <div className="panel" key={cost.id}><h3>{cost.id} · {cost.kind === "product" ? "Producto" : cost.kind === "freight" ? "Flete" : cost.kind === "handling" ? "Manejo elegible" : "Impuesto adicional"}</h3>
            <InputFields name={cost.id} label={cost.id} unit="money" />
            <div className="work-form-grid"><Field label={`${cost.id}: moneda`} name={`${cost.id}.currency`} /><Field label={`${cost.id}: base de entrega`} name={`${cost.id}.delivery_basis`} /><Field label={`${cost.id}: impuestos`} name={`${cost.id}.tax_basis`}><select name={`${cost.id}.tax_basis`} required defaultValue={initialValues[`${cost.id}.tax_basis`] ?? ""}><option value="">Selecciona la base tributaria</option><option value="included">Impuestos incluidos</option><option value="excluded">Impuestos excluidos</option><option value="not_applicable">No aplica</option></select></Field>
            {cost.kind === "tax" ? <><Field label={`${cost.id}: identificador del impuesto`} name={`${cost.id}.tax_code`} /><Field label={`${cost.id}: costos gravados`} name={`${cost.id}.applies_to`}><select name={`${cost.id}.applies_to`} multiple required defaultValue={initialValues[`${cost.id}.applies_to`] ?? []}>{costs.filter(item => item.kind !== "tax").map(item => <option key={item.id} value={item.id}>{item.id}</option>)}</select></Field><p>Selecciona “No aplica” para la base tributaria del impuesto: no se admiten impuestos sobre impuestos.</p></> : null}</div>
            {costs.length > 2 ? <button className="button button-secondary" type="button" onClick={() => { invalidate(); setCosts(costs.filter(item => item.id !== cost.id)); }}>Quitar {cost.id}</button> : null}
          </div>)}
          <div className="action-row">{(["product", "freight", "handling", "tax"] as const).map(kind => <button className="button button-secondary" type="button" key={kind} disabled={costs.length >= 20} onClick={() => { invalidate(); let n = 1; while (costs.some(item => item.id === `${kind}_${n}`) || initialRequest?.template === "delivered_cost" && initialRequest.costs.some(item => item.cost_id === `${kind}_${n}`)) n += 1; setCosts([...costs, { id: `${kind}_${n}`, kind }]); }}>Añadir {kind === "product" ? "producto" : kind === "freight" ? "flete" : kind === "handling" ? "manejo" : "impuesto"}</button>)}</div>
        </section> : null}
        <div className="action-row"><button className="button button-primary" type="submit" disabled={busy}>{busy ? "Calculando…" : "Calcular escenario"}</button>{busy ? <button className="button button-secondary" type="button" onClick={invalidate}>Cancelar cálculo</button> : null}</div>
      </fieldset>
    </form>
    {error ? <ErrorState error={error} /> : null}
    {result ? <><ScenarioResultView result={result} />{previewDetail}{onSave ? <button className="button button-primary" type="button" disabled={saving || saved || !saveEnabled} onClick={() => void save()}>{saving ? "Guardando…" : saved ? "Escenario guardado" : saveLabel ?? "Guardar escenario y evidencia en caso privado"}</button> : <p>Vista previa calculada. Todavía no está guardada en un caso.</p>}{saved ? <p role="status">El escenario quedó guardado mediante el flujo privado.</p> : null}</> : <EmptyState title="Sin escenario calculado" detail="Completa el alcance y todas las entradas. Editar una entrada invalida inmediatamente el resultado anterior." />}
  </Panel></InitialValues.Provider>;
}
