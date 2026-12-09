import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { Link } from "@tanstack/react-router";
import { compareRetainedScenarios, previewScenarioEdit, readSelectedScenario, reviseScenario, scenarioSelector, type ScenarioComparison, type ScenarioSelection } from "../scenario-comparison";
import { readWork, reconcileWork, workPending, type Work } from "../workflows";
import { type ScenarioResult } from "../scenarios";
import { PrivateRequestError } from "../private-cases";
import { ScenarioResultView, ScenarioWorkspace } from "./ScenarioWorkspace";
import { Panel } from "./ui";

const reasonLabels: Record<string, string> = {
  SCENARIO_FORMULA_DIFFERS: "La fórmula o su versión difieren.", SCENARIO_UNIT_OR_CURRENCY_DIFFERS: "La unidad o la moneda difieren.",
  SCENARIO_QUESTION_DIFFERS: "Las preguntas declaradas difieren.", SCENARIO_GEOGRAPHY_DIFFERS: "Las geografías difieren.", SCENARIO_UNIVERSE_DIFFERS: "Los universos difieren.",
  SCENARIO_PERIOD_START_DIFFERS: "El inicio del periodo difiere.", SCENARIO_PERIOD_END_DIFFERS: "El fin del periodo difiere.", SCENARIO_AS_OF_DIFFERS: "Las fechas de corte difieren.",
  SCENARIO_AREA_SCOPE_DIFFERS: "La base, etapa o exclusiones del área difieren.", SCENARIO_DELIVERY_SCOPE_DIFFERS: "La unidad o la base de entrega difieren.",
};
export function ScenarioComparisonView({ comparison }: { comparison: ScenarioComparison }) {
  const value = comparison.difference;
  return <section className="stack" aria-label="Comparación explícita de escenarios">
    <h3>Base y alternativa</h3><p>Base: revisión {comparison.baseline.revision}. {comparison.candidate ? `Alternativa conservada: revisión ${comparison.candidate.revision}.` : "Alternativa editada, todavía sin guardar."}</p>
    <div className="table-scroll" role="region" tabIndex={0} aria-label="Resultados comparados del escenario"><table className="data-table"><caption>Consecuencias de supuestos declarados; no mide un cambio observado.</caption><thead><tr><th>Versión</th><th>Resultado</th><th>Unidad</th></tr></thead><tbody><tr><th>Base</th><td>{value.baseline.result}</td><td>{value.baseline.unit}</td></tr><tr><th>Alternativa</th><td>{value.candidate.result}</td><td>{value.candidate.unit}</td></tr></tbody></table></div>
    {value.comparable ? <p><strong>Diferencia calculada (alternativa − base): {value.delta} {value.candidate.unit}</strong>. No es una variación de demanda observada ni una probabilidad.</p> : <><p>No se calcula una diferencia: las bases declaradas no son comparables.</p><ul>{value.reasons.map(reason => <li key={reason}>{reasonLabels[reason] ?? reason}</li>)}</ul></>}
    <p>La compatibilidad usa los textos y unidades declarados; no verifica la autenticidad ni equivalencia real de las referencias. No convierte monedas, periodos ni poblaciones.</p>
    <details><summary>Campos cambiados ({value.changed_fields.length})</summary>{value.changed_fields.length ? <ul>{value.changed_fields.map(field => <li key={field}><code>{field}</code></li>)}</ul> : <p>Las entradas declaradas son idénticas.</p>}</details>
    <details><summary>Entradas y límites de la base</summary><ScenarioResultView result={value.baseline} /></details>
    {comparison.candidate ? <details><summary>Entradas y límites de la alternativa conservada</summary><ScenarioResultView result={value.candidate} /></details> : null}
    <p className="work-json">Comparación SHA-256 {comparison.sha256}</p>
  </section>;
}

export function RetainedScenarioWorkspace({ token, tenant, actor, selection, canWrite }: { token: string; tenant: string; actor: string; selection: ScenarioSelection; canWrite: boolean }) {
  const [value, setValue] = useState<{ work: Work; result: ScenarioResult; isHead: boolean } | null>(null);
  const [comparison, setComparison] = useState<ScenarioComparison | null>(null), [preview, setPreview] = useState<ScenarioComparison | null>(null);
  const [reviewedInputs, setReviewedInputs] = useState<string[]>([]);
  const [editing, setEditing] = useState(false), [revision, setRevision] = useState("");
  const [error, setError] = useState(""), [busy, setBusy] = useState(false), [saved, setSaved] = useState<Work | null>(null);
  const epoch = useRef(0), locked = useRef(false);
  useLayoutEffect(() => { locked.current = false; return () => { epoch.current += 1; locked.current = true; }; }, []);
  useEffect(() => {
    const generation = epoch.current, current = () => generation === epoch.current;
    void readSelectedScenario(token, tenant, selection, current).then(async opened => {
      if (!current()) return;
      const head = await readWork(token, tenant, selection.case_id);
      if (current()) setValue({ ...opened, isHead: head.sha256 === opened.work.sha256 });
    }).catch(failure => { if (current()) { setValue(null); setError(failure instanceof Error ? failure.message : "No fue posible abrir la selección."); } });
  }, []); // The route owner remounts for the complete selection and session.
  const scope = { tenant, actor };
  const pending = Boolean(workPending(scope));
  const invalidate = () => { epoch.current += 1; setPreview(null); setReviewedInputs([]); setSaved(null); setError(""); };
  async function operate(action: (current: () => boolean) => Promise<void>) {
    if (locked.current) return;
    locked.current = true; setBusy(true); setError(""); setComparison(null); setPreview(null); setSaved(null);
    const generation = ++epoch.current, current = () => generation === epoch.current;
    try { await action(current); }
    catch (failure) { if (current()) { setError(failure instanceof Error ? failure.message : "No fue posible verificar la operación."); setValue(null); } }
    finally { if (current()) { locked.current = false; setBusy(false); } }
  }
  if (selection.tenant !== tenant) return <p role="alert">Esta selección pertenece a otro espacio. No se consultaron sus registros.</p>;
  return <div className="stack">
    {pending ? <Panel title="Guardado pendiente"><p>La operación conserva su clave. Recupera el recibo exacto antes de enviar otro cambio.</p><button type="button" className="button button-secondary" disabled={busy} onClick={() => void operate(async current => { const work = await reconcileWork(token, scope, current); if (current()) setSaved(work); })}>Reconciliar guardado del escenario</button></Panel> : null}
    {error ? <p role="alert">{error}. Recarga para volver a verificar el acceso y la revisión; la operación incierta conserva su clave.</p> : null}
    {saved ? <p role="status">Revisión {saved.revision} guardada y verificada. <Link to="/cases/$caseId" params={{ caseId: saved.case_id }}>Abrir caso y revisar el resultado</Link>. La decisión anterior permanece en su revisión histórica.</p> : null}
    {!value && !error ? <p role="status">Comprobando el escenario conservado…</p> : null}
    {value ? <>
      <Panel title={`Escenario conservado · revisión ${value.work.revision}`}><ScenarioResultView result={value.result} /><p>Este resultado es histórico e inmutable. <Link to="/cases/$caseId" params={{ caseId: value.work.case_id }}>Abrir el caso</Link>.</p></Panel>
      {!editing ? <Panel title="Comparar o editar entradas">
        <form onSubmit={event => { event.preventDefault(); if (!/^[1-9][0-9]*$/.test(revision)) return; void operate(async current => { const next = await compareRetainedScenarios(token, scope, value.work, scenarioSelector(value.work, selection.evidence_id), Number(revision), current); if (current()) setComparison(next); }); }}>
          <label className="work-field">Revisión conservada para comparar<input type="number" min={1} step={1} required value={revision} onChange={event => { epoch.current += 1; setComparison(null); setRevision(event.target.value); }} disabled={busy} /></label><button type="submit" className="button button-secondary" disabled={busy}>Comparar revisiones exactas</button>
        </form>
        {canWrite && value.isHead ? <button type="button" className="button button-primary" disabled={busy || pending} onClick={() => { invalidate(); setComparison(null); setEditing(true); }}>Editar entradas de esta revisión</button> : <p>La revisión histórica puede compararse. Para editar, abre la revisión actual con permiso de escritura.</p>}
      </Panel> : <>
        <p>Editar no sustituye la evidencia ni los informes anteriores. Guardar añade una revisión y vuelve a dejar pendiente la decisión.</p>
        <ScenarioWorkspace initialRequest={value.result.request} onInvalidate={invalidate} saveLabel="Guardar nueva revisión y reabrir revisión del resultado" saveEnabled={Boolean(preview) && preview!.difference.review_input_keys.every(key => reviewedInputs.includes(key))} previewDetail={preview ? <><ScenarioComparisonView comparison={preview} /><fieldset className="panel"><legend>Revisión explícita del origen de las entradas cambiadas</legend><p>Las referencias copiadas son declaraciones. Traza no ha verificado que respalden el valor editado; si no proviene del registro citado, vuelve a editar y marca su origen como supuesto.</p>{preview.difference.review_input_keys.map(key => <label className="work-field" key={key}><span><input type="checkbox" checked={reviewedInputs.includes(key)} onChange={event => setReviewedInputs(prior => event.target.checked ? [...prior, key] : prior.filter(item => item !== key))} /> Revisé el valor, origen, referencia, alcance y vigencia de {key}.</span></label>)}</fieldset></> : null}
          calculate={async (request, signal) => { const generation = epoch.current, current = () => generation === epoch.current && !signal.aborted; try { const result = await previewScenarioEdit(token, scope, value.work, scenarioSelector(value.work, selection.evidence_id), request, signal, current); if (current()) setPreview(result); return result.difference.candidate; } catch (failure) { if (current() && failure instanceof PrivateRequestError && [401, 403, 404].includes(failure.status)) { setValue(null); setPreview(null); setError(failure.message); } throw failure; } }}
          onSave={async result => { const generation = epoch.current, current = () => generation === epoch.current; if (!preview || pending || locked.current) throw new Error("SCENARIO_PREVIEW_REQUIRED"); locked.current = true; setBusy(true); try { const work = await reviseScenario(token, scope, value.work, scenarioSelector(value.work, selection.evidence_id), result.request, preview, current, reviewedInputs); if (current()) { setSaved(work); setEditing(false); setValue({ ...value, isHead: false }); } } catch (failure) { if (current()) { setPreview(null); setValue(null); setError(failure instanceof Error ? failure.message : "No se confirmó el guardado."); } throw failure; } finally { if (current()) { locked.current = false; setBusy(false); } } }} />
        <button type="button" className="button button-secondary" disabled={busy || pending} onClick={() => { invalidate(); setEditing(false); }}>Descartar edición sin guardar</button>
      </>}
      {comparison ? <ScenarioComparisonView comparison={comparison} /> : null}
    </> : null}
  </div>;
}
