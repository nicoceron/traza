import { useCallback, useRef, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Play, Plus } from "lucide-react";
import { discardInvestigationMarker, listInvestigations, mutateInvestigation, pendingInvestigation, readCapabilities, readInvestigation, reconcileInvestigation, runStateLabels, type InvestigationCommand, type PlanPreview } from "../investigations";
import { PrivateWorkspaceAccess, usePrivateWorkspace } from "./PrivateWorkspace";
import { InvestigationPlanner, PlanReview } from "./InvestigationPlanner";
import { InvestigationRunView } from "./InvestigationRunView";
import { Badge, EmptyState, ErrorState, LoadingState, Panel } from "./ui";

type Navigate = (next: { investigation?: string; run?: string }) => void;

/** Plan → approve → run → review → attach. Deep links carry only opaque identifiers. */
export function InvestigationWorkspace({ initialQuestion, investigationId, runId, onNavigate }: { initialQuestion: string; investigationId?: string | undefined; runId?: string | undefined; onNavigate: Navigate }) {
  const { session } = usePrivateWorkspace();
  if (!session) return <div className="stack"><Panel title="Investigaciones durables" subtitle="Los planes, ejecuciones y observaciones son privados de tu organización y se conservan en el servidor."><p>Conecta el espacio privado para planear, ejecutar o revisar investigaciones. Mientras tanto, las pestañas de consulta pública siguen disponibles.</p></Panel><PrivateWorkspaceAccess /></div>;
  const tenant = session.principal.tenant_id ?? "";
  return <Workspace key={`${tenant}:${session.principal.principal_id}`} token={session.token} tenant={tenant} actor={session.principal.principal_id} permissions={session.principal.permissions} initialQuestion={initialQuestion} investigationId={investigationId} runId={runId} onNavigate={onNavigate} />;
}

function Workspace({ token, tenant, actor, permissions, initialQuestion, investigationId, runId, onNavigate }: { token: string; tenant: string; actor: string; permissions: string[]; initialQuestion: string; investigationId?: string | undefined; runId?: string | undefined; onNavigate: Navigate }) {
  const canRead = permissions.includes("*") || permissions.includes("investigation:read");
  const canRun = permissions.includes("*") || permissions.includes("investigation:run");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [pending, setPending] = useState(() => pendingInvestigation(tenant, actor));
  const [creating, setCreating] = useState(!investigationId);
  const [revising, setRevising] = useState(false);
  const retry = useRef<InvestigationCommand | null>(null);
  const locked = useRef(false);
  const catalog = useQuery({ queryKey: ["investigation-capabilities", tenant], queryFn: () => readCapabilities(token), enabled: canRead });
  const list = useQuery({ queryKey: ["investigations", tenant], queryFn: () => listInvestigations(token), enabled: canRead });
  const detail = useQuery({ queryKey: ["investigation", tenant, investigationId], queryFn: () => readInvestigation(token, tenant, investigationId!), enabled: canRead && Boolean(investigationId) });
  const command = useCallback(async (value: InvestigationCommand) => {
    if (locked.current) return undefined;
    locked.current = true; setBusy(true); setError(null); retry.current = value;
    try {
      const result = await mutateInvestigation(token, tenant, actor, value);
      retry.current = null;
      if (result.investigation) { await list.refetch(); onNavigate({ investigation: result.investigation.investigation_id }); setCreating(false); setRevising(false); await detail.refetch(); }
      if (result.run && value.action.startsWith("start:")) { await detail.refetch(); onNavigate({ investigation: result.run.investigation_id, run: result.run.run_id }); }
      return result;
    } catch (failure) { setError(failure); return undefined; }
    finally { locked.current = false; setBusy(false); setPending(pendingInvestigation(tenant, actor)); }
  }, [token, tenant, actor, list, detail, onNavigate]);
  const refreshRuns = useCallback(() => { void detail.refetch(); void list.refetch(); }, [detail, list]);
  const reconcile = async () => {
    setBusy(true); setError(null);
    try { const result = await reconcileInvestigation(token, tenant, actor); retry.current = null; await list.refetch(); if (result.investigation) onNavigate({ investigation: result.investigation.investigation_id }); if (result.run) onNavigate({ investigation: result.run.investigation_id, run: result.run.run_id }); }
    catch (failure) { setError(failure); }
    finally { setBusy(false); setPending(pendingInvestigation(tenant, actor)); }
  };
  if (!canRead) return <Panel title="Investigaciones durables"><p>Tu rol no incluye acceso a investigaciones de esta organización.</p></Panel>;
  const approve = (preview: PlanPreview) => void command({ action: "create", body: { input: preview.input, preview_sha256: preview.preview_sha256 } });
  const current = detail.data;
  const latestRun = current?.runs[0];
  return <div className="stack">
    {pending ? <section role="status" className="work-message"><p>Hay una operación de investigación sin confirmar en esta pestaña. Recupera su recibo o reintenta exactamente la misma operación; no se crea una operación nueva.</p><div className="action-row"><button className="button button-secondary" disabled={busy} onClick={() => void reconcile()}>Recuperar recibo</button>{retry.current ? <button className="button button-secondary" disabled={busy} onClick={() => { const value = retry.current; if (value) void command(value); }}>Reintentar la misma operación</button> : null}{!retry.current ? <button className="button button-secondary" disabled={busy} onClick={() => { discardInvestigationMarker(tenant, actor); setPending(null); }}>Olvidar marcador sin recibo</button> : null}</div></section> : null}
    {error ? <ErrorState error={error} /> : null}
    <div className="investigation-layout">
      <Panel title="Investigaciones de la organización" className="investigation-index" action={canRun ? <button className="button button-secondary" disabled={busy} onClick={() => { setCreating(true); onNavigate({}); }}><Plus size={15} />Nueva</button> : null}>
        {list.isLoading ? <LoadingState label="Cargando investigaciones…" /> : list.isError ? <ErrorState error={list.error} retry={() => void list.refetch()} /> : list.data?.items.length ? <div className="work-list">{list.data.items.map(item => <button key={item.investigation_id} className="work-list-item" aria-current={item.investigation_id === investigationId || undefined} onClick={() => { setCreating(false); onNavigate({ investigation: item.investigation_id, ...(item.latest_run ? { run: item.latest_run.run_id } : {}) }); }}><span><strong>{item.title}</strong><small>Plan v{item.latest_plan_version} · {new Date(item.created_at).toLocaleDateString("es-CO")}</small></span>{item.latest_run ? <Badge tone="info">{runStateLabels[item.latest_run.state]}</Badge> : <Badge>Sin ejecutar</Badge>}</button>)}</div> : <EmptyState title="Sin investigaciones guardadas" detail="Formula una pregunta con alcance explícito para crear el primer plan acotado." />}
      </Panel>
      <div className="stack investigation-main">
        {catalog.isError ? <ErrorState error={catalog.error} retry={() => void catalog.refetch()} /> : null}
        {creating || !investigationId ? (catalog.data ? <InvestigationPlanner token={token} catalog={catalog.data} initialQuestion={initialQuestion} canRun={canRun} busy={busy} onApprove={approve} /> : catalog.isLoading ? <LoadingState label="Cargando capacidades aprobadas…" /> : null) : null}
        {!creating && investigationId ? (detail.isLoading ? <LoadingState label="Verificando el plan aprobado…" /> : detail.isError ? <ErrorState error={detail.error} retry={() => void detail.refetch()} /> : current ? <>
          <PlanReview preview={current.plan.plan} canRun={canRun} busy={busy} approvedLabel={`Aprobado v${current.plan.version}`} approvedBy={`${current.plan.approved_by} · ${new Date(current.plan.approved_at).toLocaleString("es-CO")}`} />
          {canRun && catalog.data && (!latestRun || !["queued", "running"].includes(latestRun.state)) ? (revising ? <InvestigationPlanner key={`revise-${current.plan.sha256}`} token={token} catalog={catalog.data} initialQuestion={current.plan.plan.input.question} initialInput={current.plan.plan.input} approveLabel={`Aprobar como versión v${current.plan.version + 1}`} canRun={canRun} busy={busy} onApprove={preview => void command({ action: `revise:${current.investigation_id}`, body: { input: preview.input, preview_sha256: preview.preview_sha256, expected_version: current.plan.version } })} /> : <div className="action-row"><button className="button button-secondary" disabled={busy} onClick={() => setRevising(true)}>Preparar una nueva versión del plan</button><span className="muted">La versión aprobada actual se conserva sin cambios.</span></div>) : null}
          <Panel title="Ejecuciones de este plan" subtitle="Cada ejecución conserva sus propias observaciones; una nueva ejecución vuelve a consultar las fuentes dentro del mismo presupuesto.">
            {current.runs.length ? <div className="work-list">{current.runs.map(item => <button key={item.run_id} className="work-list-item" aria-current={item.run_id === runId || undefined} onClick={() => onNavigate({ investigation: current.investigation_id, run: item.run_id })}><span><strong>Plan v{item.plan_version} · {new Date(item.created_at).toLocaleString("es-CO")}</strong><small>{item.run_id}</small></span><Badge tone="info">{runStateLabels[item.state]}</Badge></button>)}</div> : <EmptyState title="El plan aún no se ha ejecutado" detail="Iniciar la ejecución crea una cola durable de pasos; el progreso proviene de recibos persistidos." />}
            {canRun && (!latestRun || !["queued", "running"].includes(latestRun.state)) ? <div className="action-row"><button className="button button-primary" disabled={busy} onClick={() => void command({ action: `start:${current.investigation_id}`, body: { plan_version: current.plan.version, plan_sha256: current.plan.sha256 } })}><Play size={15} />{latestRun ? "Iniciar una nueva ejecución" : "Iniciar la ejecución aprobada"}</button></div> : null}
          </Panel>
          {runId && catalog.data ? <InvestigationRunView key={runId} token={token} tenant={tenant} canRun={canRun} investigation={current} runId={runId} catalog={catalog.data} busy={busy} command={command} onStateChange={refreshRuns} /> : null}
        </> : null) : null}
      </div>
    </div>
  </div>;
}
