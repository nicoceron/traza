import { RenewalReviewPanel } from "../components/RenewalReviewPanel";
import { getRouteApi, Link } from "@tanstack/react-router";
import { validCaseId } from "../case-links";
import { opportunityEvidenceSchema } from "../opportunities";
import { labels, type Work } from "../workflows";
import { OpportunityEvidenceView } from "../components/BuyerEvidence";
import { PrivateWorkspaceAccess, usePrivateWorkspace } from "../components/PrivateWorkspace";
import { CommercialAssessmentPanel } from "../components/CommercialAssessmentPanel";
import { WorkflowWorkspace } from "../components/WorkflowWorkspace";
import { Badge, EmptyState, ErrorState, LoadingState, PageIntro, Panel } from "../components/ui";
import { useCaseView } from "./CaseDetailScreen";

const route = getRouteApi("/cases/$caseId/opportunity");
const track = ["discovered", "triage", "qualified", "pursuing"] as const;
const exits = ["won", "lost", "closed", "needs_information", "not_relevant"] as const;
const today = () => new Date().toISOString().slice(0, 10);
const text = (value: string, empty: string) => value.trim() ? <p className="buyer-literal">{value}</p> : <p className="muted">{empty}</p>;

/** S45: a stable read of the qualification; edits go through the versioned case editor. */
export function OpportunityScreen() {
  const { caseId: raw } = route.useParams();
  const caseId = validCaseId(raw);
  const { session } = usePrivateWorkspace();
  const [view, reload] = useCaseView(caseId);
  if (!caseId) return <><PageIntro eyebrow="Oportunidad" title="Identificador no válido" description="La dirección no corresponde a un identificador de caso." /><Link to="/cases">Volver a la biblioteca</Link></>;
  if (!session) return <><PageIntro eyebrow="Oportunidad privada" title="Inicia sesión para abrir esta oportunidad" description="La calificación comercial es privada de tu organización." /><PrivateWorkspaceAccess /></>;
  const intro = <PageIntro eyebrow="Encontrar clientes · oportunidad" title={view.state === "work" ? view.work.title : "Oportunidad"} description="Responsable, etapa, requisitos, evidencia de ajuste, faltantes, tareas y decisión. La observación pública no se modifica." actions={<Link className="button button-secondary" to="/cases/$caseId" params={{ caseId }}>Página del caso</Link>} />;
  if (view.state === "loading") return <>{intro}<LoadingState label="Abriendo la oportunidad y verificando su integridad…" /></>;
  if (view.state === "missing") return <>{intro}<EmptyState title="Oportunidad no disponible" detail="No existe, está restringida o no pertenece a tu organización." /></>;
  if (view.state === "error") return <>{intro}<ErrorState error={new Error(`No se pudo abrir la oportunidad (${view.code}).`)} retry={reload} /></>;
  if (view.state === "opportunity") return <>{intro}<Panel title="Aún sin calificación comercial" subtitle="La evidencia está guardada, pero no hay responsable, etapa ni tareas."><Link className="button button-primary" to="/cases/$caseId" params={{ caseId }}>Iniciar calificación en el caso</Link></Panel><OpportunityEvidenceView evidence={view.evidence} /></>;
  if (view.state !== "work" || view.work.kind !== "opportunity" || !view.work.content.qualification) return <>{intro}<EmptyState title="Este caso no es una oportunidad" detail="Ábrelo desde la página del caso para ver su tipo de trabajo." /></>;
  const retainedKey = JSON.stringify([
    session.token, session.expiresAt, session.principal.permissions,
    view.work.case_id, view.work.revision,
  ]);
  return (
    <>
      {intro}
      <OpportunitySummary work={view.work} actor={session.principal.principal_id} />
      <CommercialAssessmentPanel
        key={retainedKey}
        work={view.work}
        token={session.token}
        tenant={session.principal.tenant_id!}
        actor={session.principal.principal_id}
      />
      <RenewalReviewPanel
        key={retainedKey}
        work={view.work}
        token={session.token}
        tenant={session.principal.tenant_id!}
        actor={session.principal.principal_id}
      />
      <details className="panel">
        <summary>Editar calificación, requisitos y tareas</summary>
        <WorkflowWorkspace
          key={view.work.case_id}
          caseId={view.work.case_id}
          showAccess={false}
          initialTab="qualification"
          onSaved={reload}
        />
      </details>
    </>
  );
}

function OpportunitySummary({ work, actor }: { work: Work; actor: string }) {
  const qualification = work.content.qualification!;
  const source = work.evidence.find(item => item.kind === "procurement");
  const parsed = source ? opportunityEvidenceSchema.safeParse(source.payload) : null;
  const evidence = parsed?.success ? parsed.data : null;
  const chosen = evidence ? evidence.snapshot.rows.filter(row => evidence.intent.observation_ids.includes(row.observation_id)) : [];
  const open = work.content.tasks.filter(task => task.status === "open"), closed = work.content.tasks.filter(task => task.status !== "open");
  const overdue = (date: string | null) => Boolean(date && date < today());
  const stage = qualification.status, onTrack = (track as readonly string[]).includes(stage);
  return <>
    <Panel title="Etapa de calificación" subtitle={`Revisión ${work.revision} · guardada por ${work.updated_by} · ${new Date(work.updated_at).toLocaleString("es-CO")}`}>
      <ol className="stage-track" aria-label="Etapas comerciales">{track.map(item => <li key={item} aria-current={item === stage ? "step" : undefined} className={item === stage ? "stage-current" : track.indexOf(item) < track.indexOf(stage as typeof track[number]) ? "stage-done" : ""}>{labels[item]}</li>)}</ol>
      {!onTrack ? <p><Badge tone={stage === "won" ? "success" : "warning"}>{labels[stage] ?? stage}</Badge> {(exits as readonly string[]).includes(stage) ? "Salida registrada con su razón; puede reabrirse a evaluación." : null}</p> : null}
      <dl className="summary-list"><dt>Responsable</dt><dd>{work.content.owner}{work.content.owner === actor ? " · a tu cargo" : ""}</dd><dt>Próxima acción</dt><dd>{qualification.next_action || "Sin dato"}</dd><dt>Fecha</dt><dd>{qualification.due_date ? <>{qualification.due_date}{overdue(qualification.due_date) ? <Badge tone="warning">Vencida</Badge> : null}</> : "Sin fecha"}</dd></dl>
    </Panel>
    <div className="workspace-grid">
      <Panel title="Requisitos" subtitle="Especificación privada del cliente y texto publicado de los registros seleccionados; ninguno está verificado como encaje.">
        <h3>Especificación privada</h3>{text(work.content.scope.specification || evidence?.intent.specification || "", "No aportada.")}
        <h3>Registros publicados seleccionados</h3>{chosen.length ? <ul>{chosen.map(row => <li key={row.observation_id}><strong>{row.buyer_name}</strong> · {row.record_id}<p className="buyer-literal">{row.description}</p>{row.classification ? <small>Clasificación publicada: {row.classification}</small> : null}</li>)}</ul> : <p className="muted">{source ? "La evidencia guardada no pudo verificarse; ábrela en la página del caso." : "Sin observación pública guardada."}</p>}
      </Panel>
      <Panel title="Evidencia de ajuste y exclusiones" subtitle="Razones registradas por el equipo; una coincidencia textual no prueba el encaje.">
        <h3>Ajuste</h3>{text(qualification.fit_reasons, "No se registró evidencia de ajuste.")}
        <h3>Exclusiones</h3>{text(qualification.exclusions, "Sin exclusiones registradas.")}
      </Panel>
      <Panel title="Evidencia faltante" subtitle="Lo que falta crea tareas; no se completa con datos generados.">
        {text(qualification.missing_evidence, "No se registró información faltante; eso no prueba que esté completa.")}
        {open.length ? <p>{open.length} tareas abiertas para obtenerla.</p> : null}
      </Panel>
      <Panel title="Decisión" subtitle="La etapa comercial y la decisión del caso son dimensiones distintas.">
        <h3>Razón de la etapa actual</h3>{text(qualification.rationale, "Sin razón registrada.")}
        {stage === "won" ? <><h3>Recibo del cliente</h3>{text(qualification.win_receipt, "Sin recibo.")}</> : null}
        <h3>Decisión del caso</h3><p>{labels[work.content.decision.disposition] ?? work.content.decision.disposition}{work.decision_by ? ` · registrada por ${work.decision_by}` : ""}</p>{work.content.decision.rationale ? text(work.content.decision.rationale, "") : null}
      </Panel>
    </div>
    <Panel title="Tareas" subtitle="Responsables y fechas pertenecen a esta revisión del caso.">
      {work.content.tasks.length ? <div className="table-scroll" role="region" aria-label="Tareas de la oportunidad" tabIndex={0}><table className="data-table"><thead><tr><th scope="col">Tarea</th><th scope="col">Responsable</th><th scope="col">Fecha límite</th><th scope="col">Estado</th><th scope="col">Recibo</th></tr></thead><tbody>{[...open, ...closed].map(task => <tr key={task.task_id}><th scope="row">{task.title || "Sin título"}</th><td>{task.owner}{task.owner === actor ? " · tú" : ""}</td><td>{task.due_date ?? "Sin fecha"}{task.status === "open" && overdue(task.due_date) ? <Badge tone="warning">Vencida</Badge> : null}</td><td>{labels[task.status] ?? task.status}</td><td>{task.receipt || "Sin dato"}</td></tr>)}</tbody></table></div> : <p>No hay tareas registradas.</p>}
    </Panel>
    {evidence ? <details className="panel"><summary>Observación pública guardada y recibos</summary><OpportunityEvidenceView evidence={evidence} /></details> : null}
  </>;
}
