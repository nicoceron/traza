import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Link } from "@tanstack/react-router";
import { Ban, Paperclip, Play, RotateCcw } from "lucide-react";
import { activeRun, errorLabel, executeNextStep, investigationAccessFailure, investigationRetry, interruptedStep, listCases, readAttachments, readObservations, readInvestigationRun, readSummary, runStateLabels, stepStateLabels, type CapabilityCatalog, type Investigation, type InvestigationCommand, type InvestigationRun } from "../investigations";
import { InvestigationEvidence } from "./InvestigationEvidence";
import { Badge, CoverageNotice, EmptyState, ErrorState, LoadingState, Panel } from "./ui";

const tone = (state: string) => state === "succeeded" ? "success" : state === "failed" ? "danger" : state === "partial" || state === "cancelled" || state === "skipped" ? "warning" : "info";

/** S26: persisted stage receipts, live polling with reconnect, verified claims and attachment. */
export function InvestigationRunView({ queryScope, onUnavailable, token, tenant, canRun, investigation, runId, catalog, busy, command, onStateChange }: {
  queryScope: string; onUnavailable: (error: unknown) => void; token: string; tenant: string; canRun: boolean; investigation: Investigation; runId: string; catalog: CapabilityCatalog; busy: boolean;
  command: (value: InvestigationCommand) => Promise<{ run?: InvestigationRun } | undefined>; onStateChange: () => void;
}) {
  const [drive, setDrive] = useState(false);
  const [driveError, setDriveError] = useState<unknown>(null);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [checked, setChecked] = useState<Set<string>>(new Set());
  const [caseId, setCaseId] = useState("");
  const [notice, setNotice] = useState("");
  const driving = useRef(false);
  const alive = useRef(true);
  useEffect(() => { alive.current = true; return () => { alive.current = false; }; }, []);
  const run = useQuery({
    queryKey: ["investigation-run", queryScope, tenant, runId], queryFn: () => readInvestigationRun(token, tenant, runId, investigation),
    // Progress comes only from persisted receipts; polling stops once the run is terminal.
    refetchInterval: query => !query.state.error && activeRun(query.state.data) ? 2_000 : false,
    retry: investigationRetry, retryDelay: attempt => Math.min(1_000 * 2 ** attempt, 15_000),
  });
  const value = run.isError ? undefined : run.data;
  const observations = useQuery({ queryKey: ["investigation-observations", queryScope, tenant, runId, value?.observation_count], queryFn: ({ signal }) => readObservations(token, tenant, runId, signal), retry: investigationRetry, enabled: Boolean(value) });
  const summary = useQuery({ queryKey: ["investigation-summary", queryScope, tenant, runId, value?.state, value?.observation_count, observations.data?.length], queryFn: () => readSummary(token, runId, observations.data ?? []), retry: investigationRetry, enabled: Boolean(value && !observations.isError && observations.data) });
  const attachments = useQuery({ queryKey: ["investigation-attachments", queryScope, tenant, runId, value?.events.at(-1)?.sequence], queryFn: () => readAttachments(token, runId), retry: investigationRetry, enabled: Boolean(value) });
  const cases = useQuery({ queryKey: ["investigation-cases", queryScope, tenant], queryFn: () => listCases(token), retry: investigationRetry, enabled: canRun && Boolean(value) });
  const unavailable = [run.error, observations.error, summary.error, attachments.error, cases.error, driveError].find(investigationAccessFailure);
  useEffect(() => { if (unavailable) { setDrive(false); setSelectedId(null); setChecked(new Set()); setCaseId(""); setNotice(""); onUnavailable(unavailable); } }, [unavailable, onUnavailable]);
  useEffect(() => { setDrive(false); setSelectedId(null); setChecked(new Set()); setNotice(""); }, [runId]);
  // Foreground execution: at most one step per request, sequentially, under P05 leases.
  useEffect(() => {
    if (unavailable || !drive || !value || !activeRun(value) || driving.current || value.steps.some(step => step.state === "running" && !step.lease_expired)) return;
    driving.current = true; setDriveError(null);
    void executeNextStep(token, tenant, runId).then(() => { if (alive.current) return run.refetch(); }).catch(failure => { if (alive.current) { setDriveError(failure); setDrive(false); } }).finally(() => { driving.current = false; });
  }, [drive, value, token, tenant, runId, run, unavailable]);
  useEffect(() => { if (value && !activeRun(value)) setDrive(false); }, [value]);
  // Keep run lists and plan summaries consistent with the persisted run state.
  const lastState = useRef<string | null>(null);
  useEffect(() => { if (value && lastState.current !== null && lastState.current !== value.state) onStateChange(); lastState.current = value?.state ?? null; }, [value, onStateChange]);
  const attachedMap = useMemo(() => new Map((attachments.data ?? []).map(item => [item.observation_id, `${item.case_id} rev. ${item.case_revision}`])), [attachments.data]);
  const onCheck = useCallback((id: string, on: boolean) => setChecked(current => { const next = new Set(current); if (on) next.add(id); else next.delete(id); return next; }), []);
  if (unavailable) return <ErrorState error={unavailable} />;
  if (run.isLoading) return <LoadingState label="Leyendo el estado persistido de la ejecución…" />;
  if (!value) return <ErrorState error={run.error} retry={() => void run.refetch()} />;
  const interrupted = interruptedStep(value);
  const selectedCase = cases.data?.find(item => item.case_id === caseId);
  const byId = new Map((observations.data ?? []).map(item => [item.observation_id, item]));
  const reviewed = catalog.relation_types.filter(item => item.review === "reviewed_source_field_binding").map(item => item.relation_type);
  const attach = async () => {
    if (!selectedCase || !checked.size) return;
    const ids = [...checked].slice(0, 20);
    const result = await command({ action: `attach:${runId}`, body: { case_id: selectedCase.case_id, expected_case_revision: selectedCase.revision, observation_ids: ids } });
    if (result && alive.current) { setChecked(new Set()); setNotice(`Se adjuntaron ${ids.length} observaciones como evidencia inmutable del caso «${selectedCase.title}».`); void cases.refetch(); void attachments.refetch(); }
  };
  return <div className="stack">
    <Panel title={`Ejecución · plan v${value.plan_version}`} subtitle={`Iniciada ${new Date(value.created_at).toLocaleString("es-CO")} por ${value.created_by} · actualizada ${new Date(value.updated_at).toLocaleString("es-CO")}`} action={<Badge tone={tone(value.state)}>{runStateLabels[value.state]}</Badge>}>
      {interrupted ? <p role="status" className="work-message">El paso «{interrupted.title}» quedó interrumpido (su arrendamiento venció). Se retomará sin repetir los pasos completados: intento {interrupted.attempts} de 3.</p> : null}
      <ol className="investigation-steps" aria-label="Estado persistido de cada paso">{value.steps.map(step => <li key={step.step_id} data-state={step.state}>
        <span className="investigation-step-index">{step.ordinal}</span>
        <div><strong>{step.title}</strong><small>{stepStateLabels[step.state]}{step.attempts ? ` · intento ${step.attempts}` : ""}{step.generation > 1 ? ` · reanudación ${step.generation - 1}` : ""}{step.executor ? ` · ${step.executor === "p21_dagster" ? "ejecutor programado" : "esta sesión"}` : ""}{step.observation_count ? ` · ${step.observation_count} observaciones` : ""}</small>{step.error_code ? <small className="investigation-step-error">{errorLabel(step.error_code)}</small> : null}{step.heartbeat_at && step.state === "running" ? <small>Último latido {new Date(step.heartbeat_at).toLocaleTimeString("es-CO")}</small> : null}</div>
        <Badge tone={tone(step.state)}>{stepStateLabels[step.state]}</Badge>
      </li>)}</ol>
      <dl className="detail-grid investigation-budget"><div><dt>Llamadas a fuentes</dt><dd>{value.used.source_calls} de ≤ {value.budget.max_source_calls}</dd></div><div><dt>Unidades de costo</dt><dd>{value.used.cost_units} de ≤ {value.budget.cost_units}</dd></div><div><dt>Observaciones retenidas</dt><dd>{value.observation_count} de ≤ {value.budget.max_rows}</dd></div><div><dt>Bytes leídos</dt><dd>{value.used.bytes_read.toLocaleString("es-CO")}</dd></div></dl>
      <div className="action-row">
        {canRun && activeRun(value) ? <button className="button button-primary" disabled={busy || drive} onClick={() => setDrive(true)}><Play size={15} />{drive ? "Ejecutando en esta sesión…" : value.steps.some(step => step.state !== "queued") ? "Continuar en esta sesión" : "Ejecutar en esta sesión"}</button> : null}
        {canRun && drive ? <button className="button button-secondary" onClick={() => setDrive(false)}>Pausar esta sesión</button> : null}
        {canRun && activeRun(value) ? <button className="button button-secondary" disabled={busy} onClick={() => void command({ action: `cancel:${runId}`, body: { expected_control_version: value.control_version } }).then(result => { if (result && alive.current) return run.refetch(); })}><Ban size={15} />Cancelar pasos pendientes</button> : null}
        {canRun && ["failed", "partial", "cancelled"].includes(value.state) && value.steps.some(step => ["failed", "cancelled", "skipped"].includes(step.state)) && value.plan_version === investigation.latest_plan_version ? <button className="button button-secondary" disabled={busy} onClick={() => void command({ action: `resume:${runId}`, body: { expected_control_version: value.control_version } }).then(result => { if (result && alive.current) return run.refetch(); })}><RotateCcw size={15} />Reanudar pasos fallidos o cancelados</button> : null}
      </div>
      <p className="muted">Pausar solo detiene esta pestaña. Si el ejecutor programado está activo en el servidor, también puede tomar los pasos; un arrendamiento por paso impide duplicados. Cancelar no borra la evidencia ya retenida.</p>
      {driveError ? <ErrorState error={driveError} retry={() => { setDriveError(null); setDrive(true); }} /> : null}
      <details><summary>Recibos de la ejecución ({value.events.length})</summary><ol>{value.events.map(event => <li key={event.sequence}>{new Date(event.at).toLocaleString("es-CO")} · {event.event_type}{event.step_id ? ` · ${event.step_id}` : ""} · {Object.entries(event.detail).map(([key, detail]) => `${key}: ${detail ?? "—"}`).join(", ")}</li>)}</ol></details>
    </Panel>
    <Panel title="Respuesta verificada" subtitle="Solo afirmaciones con soporte exacto en observaciones retenidas. Lo demás aparece como sin respuesta.">
      {summary.isError ? <ErrorState error={summary.error} retry={() => void summary.refetch()} /> : null}
      {!summary.isError && summary.data ? <>
        {summary.data.claims.length ? <ul className="investigation-claims">{summary.data.claims.map(claim => <li key={claim.claim_id}><p>{claim.text}</p><div className="tag-row">{claim.observation_ids.map(id => <button key={id} type="button" className="table-action" aria-pressed={selectedId === id} onClick={() => setSelectedId(id)}>Ver evidencia: {byId.get(id)?.label ?? id}</button>)}</div></li>)}</ul> : <EmptyState title="Sin afirmaciones verificables todavía" detail={activeRun(value) ? "Las afirmaciones aparecen a medida que cada paso retiene observaciones." : "Ningún paso produjo observaciones que respalden una afirmación."} />}
        {summary.data.removed_claims || summary.data.locallyRemoved.length ? <p role="status" className="work-message work-error">Se retiraron {summary.data.removed_claims + summary.data.locallyRemoved.length} afirmaciones sin soporte exacto; sus preguntas se muestran sin respuesta.</p> : null}
        <h3>Sin respuesta o sin capacidad aprobada</h3>
        <ul className="investigation-unsupported">{[...summary.data.unanswered, ...summary.data.locallyRemoved.map(claim => ({ item_id: `local-${claim.claim_id}`, subquestion: claim.text, status: "sin_respuesta" as const, reason: "El navegador no pudo verificar esta afirmación contra su evidencia." }))].map(item => <li key={item.item_id}><Badge tone={item.status === "pendiente" ? "info" : "warning"}>{item.status === "sin_capacidad_aprobada" ? "Sin capacidad aprobada" : item.status === "pendiente" ? "Pendiente" : "Sin respuesta"}</Badge> <strong>{item.subquestion}</strong>: {item.reason}</li>)}</ul>
        <CoverageNotice>Conclusión: requiere revisión humana. No es un certificado de cumplimiento, una identidad confirmada ni una recomendación.</CoverageNotice>
      </> : summary.isLoading ? <LoadingState label="Verificando afirmaciones contra la evidencia…" /> : null}
    </Panel>
    {observations.isError ? <ErrorState error={observations.error} retry={() => void observations.refetch()} /> : null}
    {!observations.isError && observations.data ? <InvestigationEvidence observations={observations.data} steps={value.steps} reviewedRelations={reviewed} selectedId={selectedId} onSelect={setSelectedId} checked={checked} onCheck={onCheck} attached={attachedMap} /> : observations.isLoading ? <LoadingState label="Leyendo y verificando observaciones retenidas…" /> : null}
    <Panel title="Adjuntar evidencia a un caso" subtitle="Se agregan referencias inmutables a las observaciones elegidas en una nueva revisión del caso. Una decisión ya registrada vuelve a quedar pendiente de revisión.">
      {!canRun ? <p className="muted">Tu rol no puede modificar casos.</p> : cases.isError ? <ErrorState error={cases.error} retry={() => void cases.refetch()} /> : <form className="work-form-grid" onSubmit={event => { event.preventDefault(); void attach(); }}>
        <label>Caso de destino<select value={caseId} onChange={event => setCaseId(event.target.value)}><option value="">Selecciona un caso guardado</option>{cases.data?.map(item => <option key={item.case_id} value={item.case_id}>{item.title} · revisión {item.revision}</option>)}</select></label>
        <p>{checked.size} observaciones marcadas en la tabla{checked.size > 20 ? " (máximo 20 por operación)" : ""}.</p>
        <div className="work-wide action-row"><button className="button button-primary" disabled={busy || !selectedCase || !checked.size || checked.size > 20}><Paperclip size={15} />Adjuntar al caso</button>{selectedCase ? <Link to="/cases" search={{ case: selectedCase.case_id }}>Abrir el caso</Link> : null}</div>
        {cases.data && !cases.data.length ? <p className="work-wide muted">No hay casos guardados. Crea uno desde clientes, proveedores, revisión o mercado.</p> : null}
      </form>}
      {notice ? <p role="status" className="work-message">{notice}</p> : null}
    </Panel>
  </div>;
}
