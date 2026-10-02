import { useCallback, useEffect, useRef, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Play, Plus } from "lucide-react";
import { investigationAccessFailure, investigationRetry, listInvestigations, mutateInvestigation, pendingInvestigation, readCapabilities, readInvestigation, reconcileInvestigation, runStateLabels, type InvestigationCommand, type PlanPreview } from "../investigations";
import { PrivateWorkspaceAccess, usePrivateWorkspace } from "./PrivateWorkspace";
import { InvestigationPlanner, PlanReview } from "./InvestigationPlanner";
import { InvestigationRunView } from "./InvestigationRunView";
import { Badge, EmptyState, ErrorState, LoadingState, Panel } from "./ui";

type Navigate = (next: { investigation?: string; run?: string }) => void;

/** Plan → approve → run → review → attach. Deep links carry only opaque identifiers. */
export function InvestigationWorkspace({ initialQuestion, investigationId, runId, onNavigate }: { initialQuestion: string; investigationId?: string | undefined; runId?: string | undefined; onNavigate: Navigate }) {
  const { session } = usePrivateWorkspace();
  const [verification, setVerification] = useState(0);
  if (!session) return <div className="stack"><Panel title="Investigaciones durables" subtitle="Los planes, ejecuciones y observaciones son privados de tu organización y se conservan en el servidor."><p>Conecta el espacio privado para planear, ejecutar o revisar investigaciones. Mientras tanto, las pestañas de consulta pública siguen disponibles.</p></Panel><PrivateWorkspaceAccess /></div>;
  const tenant = session.principal.tenant_id ?? "";
  return <Workspace key={JSON.stringify([tenant, session.principal.principal_id, session.token, session.expiresAt, investigationId, runId, verification])} onRetryAccess={() => setVerification(value => value + 1)} token={session.token} tenant={tenant} actor={session.principal.principal_id} permissions={session.principal.permissions} initialQuestion={initialQuestion} investigationId={investigationId} runId={runId} onNavigate={onNavigate} />;
}

function Workspace({ onRetryAccess, token, tenant, actor, permissions, initialQuestion, investigationId, runId, onNavigate }: { onRetryAccess: () => void; token: string; tenant: string; actor: string; permissions: string[]; initialQuestion: string; investigationId?: string | undefined; runId?: string | undefined; onNavigate: Navigate }) {
  const queryClient = useQueryClient();
  // A fresh opaque cache namespace for every mounted actor/session/route. No credential in cache keys.
  const [queryScope] = useState(() => crypto.randomUUID());
  const alive = useRef(true);
  const [accessFailure, setAccessFailure] = useState<unknown>(null);
  useEffect(() => { alive.current = true; return () => {
    alive.current = false;
    const filters = { predicate: (query: { queryKey: readonly unknown[] }) => query.queryKey[1] === queryScope };
    void queryClient.cancelQueries(filters); queryClient.removeQueries(filters);
  }; }, [queryClient, queryScope]);
  const active = useCallback(() => alive.current, []);
  const canRead = permissions.includes("*") || permissions.includes("investigation:read");
  const canRun = permissions.includes("*") || permissions.includes("investigation:run");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [pending, setPending] = useState(() => pendingInvestigation(tenant, actor));
  const [creating, setCreating] = useState(!investigationId);
  const [revising, setRevising] = useState(false);
  const retry = useRef<InvestigationCommand | null>(null);
  const locked = useRef(false);
  const catalog = useQuery({ queryKey: ["investigation-capabilities", queryScope, tenant], queryFn: () => readCapabilities(token), enabled: canRead && !accessFailure, retry: investigationRetry });
  const list = useQuery({ queryKey: ["investigations", queryScope, tenant], queryFn: () => listInvestigations(token), enabled: canRead && !accessFailure, retry: investigationRetry });
  const detail = useQuery({ queryKey: ["investigation", queryScope, tenant, investigationId], queryFn: () => readInvestigation(token, tenant, investigationId!), enabled: canRead && !accessFailure && Boolean(investigationId), retry: investigationRetry });
  const command = useCallback(async (value: InvestigationCommand) => {
    if (locked.current || !alive.current || accessFailure) return undefined;
    locked.current = true; setBusy(true); setError(null); retry.current = value;
    try {
      const result = await mutateInvestigation(token, tenant, actor, value, active);
      if (!alive.current) return undefined;
      retry.current = null;
      if (result.investigation) { await list.refetch(); if (!alive.current) return undefined; onNavigate({ investigation: result.investigation.investigation_id }); setCreating(false); setRevising(false); await detail.refetch(); }
      if (result.run && value.action.startsWith("start:")) { await detail.refetch(); if (!alive.current) return undefined; onNavigate({ investigation: result.run.investigation_id, run: result.run.run_id }); }
      return result;
    } catch (failure) { if (alive.current) { setError(failure); if (investigationAccessFailure(failure)) setAccessFailure(failure); } return undefined; }
    finally { locked.current = false; if (alive.current) { setBusy(false); setPending(pendingInvestigation(tenant, actor)); } }
  }, [token, tenant, actor, list, detail, onNavigate, active, accessFailure]);
  const refreshRuns = useCallback(() => { void detail.refetch(); void list.refetch(); }, [detail, list]);
  const reconcile = async () => {
    setBusy(true); setError(null);
    try { const result = await reconcileInvestigation(token, tenant, actor, active); if (!alive.current) return; retry.current = null; await list.refetch(); if (!alive.current) return; if (result.investigation) onNavigate({ investigation: result.investigation.investigation_id }); if (result.run) onNavigate({ investigation: result.run.investigation_id, run: result.run.run_id }); }
    catch (failure) { if (alive.current) { setError(failure); if (investigationAccessFailure(failure)) setAccessFailure(failure); } }
    finally { if (alive.current) { setBusy(false); setPending(pendingInvestigation(tenant, actor)); } }
  };
  if (!canRead) return <Panel title="Investigaciones durables"><p>Tu rol no incluye acceso a investigaciones de esta organización.</p></Panel>;
  const unavailable = accessFailure || [catalog.error, list.error, detail.error].find(investigationAccessFailure);
  if (unavailable) return <Panel title="Investigación no disponible"><p role="alert">No se pudo confirmar el acceso actual. No se muestra el plan ni la evidencia conservada en esta sesión.</p><PrivateWorkspaceAccess /><button className="button button-secondary" onClick={onRetryAccess}>Volver a verificar acceso</button></Panel>;
  const approve = (preview: PlanPreview) => void command({ action: "create", body: { input: preview.input, preview_sha256: preview.preview_sha256 } });
  const current = detail.data;
  const latestRun = current?.runs[0];
  return <div className="stack">
    {pending ? <section role="status" className="work-message"><p>Hay una operación de investigación sin confirmar en esta pestaña. Recupera su recibo o reintenta exactamente la misma operación; no se crea una operación nueva.</p><div className="action-row"><button className="button button-secondary" disabled={busy} onClick={() => void reconcile()}>Recuperar recibo</button>{retry.current ? <button className="button button-secondary" disabled={busy} onClick={() => { const value = retry.current; if (value) void command(value); }}>Reintentar la misma operación</button> : null}{!retry.current ? <span>El marcador se conserva hasta verificar el recibo con acceso vigente.</span> : null}</div></section> : null}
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
          {runId && catalog.data ? <InvestigationRunView key={runId} queryScope={queryScope} onUnavailable={setAccessFailure} token={token} tenant={tenant} canRun={canRun} investigation={current} runId={runId} catalog={catalog.data} busy={busy} command={command} onStateChange={refreshRuns} /> : null}
        </> : null) : null}
      </div>
    </div>
  </div>;
}
