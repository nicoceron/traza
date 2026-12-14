import { useSubscription } from "./Subscription";
import { PrivateRelationships } from "./PrivateRelationships";
import { RenewalReviewPanel } from "./RenewalReviewPanel";
import { ReviewEscalationPanel } from "./ReviewEscalationPanel";
import { scenarioSelector } from "../scenario-comparison";
import { pendingDocumentEvidence } from "../documents";
import { readCaseReport, reportStateSchema } from "../unfinished-work";
import { Link } from "@tanstack/react-router";
import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { z } from "zod";
import { privateCaseRequest } from "../private-cases";
import { canonicalJson } from "../opportunities";
import { contentSchema, downloadWorkReport, historyPageSchema, initialContent, kindLabels, labels, mutateWork, readWork, reconcileWork, workPending, type CreateDraft, type Work, type WorkContent, type WorkHistoryItem } from "../workflows";
import { caseTarget, newWorkTarget, type DraftRecord, type DraftTarget, type WorkSelection } from "../drafts";
import { PrivateWorkspaceAccess, usePrivateWorkspace } from "./PrivateWorkspace";
import { Panel } from "./ui";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "./ui/tabs";
import { FeedbackPanel } from "./FeedbackPanel";
import { WorkflowEditor } from "./WorkflowEditor";
import { HistoryDetail } from "./WorkHistory";
import { SavedProfileBrief } from "./ProfileBriefDetails";
import { SavedDepartmentBrief } from "./DepartmentBriefPanel";
import { SavedCityBrief } from "./CityBriefPanel";
import { SavedConsumerCareBrief } from "./ConsumerCareBrief";
import { SavedPublishedBrief } from "./PublishedConsumerBrief";
import { ScenarioResultView } from "./ScenarioWorkspace";
import { scenarioResultSchema } from "../scenarios";
import { ScreeningPanel } from "./ScreeningPanel";
import { ApplyPolicyPanel } from "./ApplyPolicyPanel";
import { stateLabels } from "../private-lists";
import { readWorkReadiness, type WorkReadiness } from "../workflow-readiness";
import { DraftRecoveryPanel, UnsavedChangesGuard, useServerDraft } from "./DraftRecovery";
import { WorkField } from "./WorkFields";
import { DocumentsTab, OwnershipTab, RequestsTab } from "./CaseDocumentsWorkspace";
import { ReportSourceImpact, SourceImpactNotice, useWorkflowSourceImpact } from "./WorkflowSourceImpact";
import { CommercialAssessmentPanel } from "./CommercialAssessmentPanel";
import { RetainedReportsPanel } from "./RetainedReportsPanel";
type Report = { revision: number; state: z.infer<typeof reportStateSchema> };
const errorText: Record<string, string> = {
  FEEDBACK_DRAFT_PENDING: "Envía o descarta la retroalimentación pendiente antes de cambiar de caso, revisión o sección. Después vuelve a abrir la revisión actual.",
  WORK_READINESS_REVISION_MISMATCH: "El caso cambió desde que lo abriste. Abre la revisión actual antes de consultar pendientes o comparar cotizaciones.",
  VERSION_CONFLICT: "Otra edición cambió este caso. Tus cambios siguen en pantalla y en el borrador privado; reabre la revisión actual para compararlos antes de volver a guardar.",
  WORK_PENDING_CHANGED: "Cambió la operación pendiente. Conservamos la clave actual; reconcíliala antes de guardar.",
  WORK_SCOPE_CHANGED: "Cambió la sesión. Vuelve a abrir el caso; cualquier guardado enviado conserva su clave para reconciliarlo.",
  WORK_RECONCILE_PENDING_OPERATION: "Hay un guardado pendiente. Reconcílialo antes de guardar cambios distintos.",
  WORK_OPERATION_NOT_FOUND: "La operación aún no aparece. Se conserva la clave porque el guardado podría seguir en curso.",
  APPROVAL_REQUIRED_GAPS: "Falta contexto, una revisión obligatoria o evidencia vigente. Registra Requiere información y una tarea.",
  INDEPENDENT_REVIEW_REQUIRED: "La aprobación necesita otro revisor autorizado.",
  DECISION_ALTERNATIVES_STRUCTURED_REQUIRED: "Registra cada alternativa descartada con su razón y su motivo de descarte. El texto libre anterior solo se conserva sin cambios.",
  QUALIFICATION_CITED_FIT_REQUIRED: "Para avanzar, registra una evaluación de ajuste sustentada con citas y alcance vigentes.",
  QUALIFICATION_TRANSITION_INVALID: "Completa la etapa comercial anterior antes de pasar a esta etapa.",
  QUOTES_NOT_COMPARABLE: "Las cotizaciones tienen bases diferentes, faltan valores o están fuera de vigencia.",
  CASE_REPORT_EXECUTOR_DISABLED: "El ejecutor de informes no está disponible en este entorno; la solicitud permanece guardada.",
  WORK_NOT_FOUND: "Este caso todavía no tiene un flujo de trabajo. Abre su evidencia de oportunidad para iniciarlo.",
  DRAFT_PENDING_DECISION: "Restaura o descarta el borrador recuperable antes de editar o guardar.",
  KYB_TASK_SUBMISSION_RECEIPT_REQUIRED: "Esta tarea está vinculada a una solicitud documental: complétala solo cuando exista el envío y cita su número de recibo en el campo de recibo.",
  KYB_TASK_REQUEST_OPEN: "Esta tarea está vinculada a una solicitud abierta. Revoca la solicitud antes de cancelar o quitar la tarea.",
};
export const sectionLabels: Record<string, string> = { owner: "responsable", scope: "alcance", qualification: "calificación", shortlist: "proveedores", checks: "verificaciones", decision: "decisión", tasks: "tareas", relationship_assertions: "relaciones privadas", tags: "etiquetas", note: "notas", title: "título" };
export function changedSections(left: Record<string, unknown>, right: Record<string, unknown>) {
  return [...new Set([...Object.keys(left), ...Object.keys(right)])].filter(key => canonicalJson(left[key] ?? null) !== canonicalJson(right[key] ?? null)).map(key => sectionLabels[key] ?? key);
}
const workDraftSchema = z.strictObject({ title: z.string().max(300), content: contentSchema, selection: z.unknown().optional() });

export function WorkflowWorkspace({ draft, caseId = "", showAccess = true, initialTab = "scope", selectedReportId, onSaved }: { draft?: CreateDraft | undefined; caseId?: string; showAccess?: boolean; initialTab?: string; selectedReportId?: string | undefined; onSaved?: (work: Work) => void }) {
  const { session } = usePrivateWorkspace();
  return <section className="stack">{showAccess ? <PrivateWorkspaceAccess /> : null}{session ? <ConnectedWork key={JSON.stringify([session.principal.tenant_id, session.principal.principal_id, session.token, session.expiresAt, session.principal.permissions, caseId, selectedReportId, draft ? selectionFor(draft) : null])} draft={draft} caseId={caseId} initialTab={initialTab} selectedReportId={selectedReportId} onSaved={onSaved} token={session.token} tenant={session.principal.tenant_id!} principal={session.principal.principal_id} permissions={session.principal.permissions} /> : null}</section>;
}
function selectionFor(draft: CreateDraft): WorkSelection {
  return { kind: draft.kind, candidate_ids: draft.candidateIds ?? [], opportunity_case_id: draft.opportunityCaseId ?? null, market_query: draft.marketQuery ?? "", market_family: draft.marketFamily ?? "" };
}
function ConnectedWork({ draft, caseId, initialTab, selectedReportId, onSaved, token, tenant, principal, permissions }: { draft?: CreateDraft | undefined; caseId: string; initialTab: string; selectedReportId: string | undefined; onSaved?: ((work: Work) => void) | undefined; token: string; tenant: string; principal: string; permissions: string[] }) {
  const seed = useMemo(() => ({ title: draft?.title ?? "", content: structuredClone(draft?.content ?? initialContent(principal)) }), [draft, principal]);
  const [work, setWork] = useState<Work | null>(null);
  const sourceImpact = useWorkflowSourceImpact(token, work);
  const [content, setContent] = useState<WorkContent>(() => structuredClone(seed.content));
  const [title, setTitle] = useState(seed.title); const [tab, setTab] = useState(initialTab);
  const [history, setHistory] = useState<WorkHistoryItem[]>([]); const [reports, setReports] = useState<Report[]>([]);
  const [members, setMembers] = useState<string[]>([principal]);
  const [busy, setBusy] = useState(false); const locked = useRef(false); const epoch = useRef(0);
  const [message, setMessage] = useState(""); const [error, setError] = useState(""); const [pending, setPending] = useState(false);
  const [readiness, setReadiness] = useState<WorkReadiness | null>(null);
  const [documentEvidenceUnverified, setDocumentEvidenceUnverified] = useState(() => pendingDocumentEvidence(tenant, principal));
  const [documentEvidenceRevision, setDocumentEvidenceRevision] = useState(0);
  const documentEvidenceChanging = () => { setDocumentEvidenceUnverified(true); setReadiness(null); };
  const [historical, setHistorical] = useState(false);
  const [screeningLocked, setScreeningLocked] = useState(false);
  const [policyBusy, setPolicyBusy] = useState(false);
  const [loaded, setLoaded] = useState(!caseId);
  const [feedbackDirty, setFeedbackDirty] = useState(false);
  const [relationshipDirty, setRelationshipDirty] = useState(false);
  const relationshipGuard = useRef(false);
  const onRelationshipDraft = useCallback((value: boolean) => { relationshipGuard.current = value; setRelationshipDirty(value); }, []);
  const [target, setTarget] = useState<DraftTarget | null>(null);
  const feedbackGuard = useRef(false);
  const onFeedbackDirty = useCallback((value: boolean) => { feedbackGuard.current = value; setFeedbackDirty(value); }, []);
  const onPolicyBusy = useCallback((value: boolean) => {
    setPolicyBusy(value);
    if (!value) {
      try { setPending(Boolean(workPending({ tenant, actor: principal }))); }
      catch { setError("No se puede verificar la operación pendiente en este navegador."); }
    }
  }, [tenant, principal]);
  const { canEdit } = useSubscription();
  const canWrite = canEdit && (permissions.includes("*") || permissions.includes("case:write"));
  const canReview = canEdit && (permissions.includes("*") || permissions.includes("case:review"));
  const canReport = canEdit && (permissions.includes("*") || permissions.includes("report:create"));
  const canScreenLists = canEdit && (permissions.includes("*") || permissions.includes("private_list:screen"));
  // Only a pinned published policy selects customer lists; the check is never ad hoc.
  const policyLists = work?.evidence.find(item => item.kind === "policy")?.payload as { content?: { checks?: { collection?: string; requirement?: string }[] } } | undefined;
  const hasPolicyLists = Boolean(policyLists?.content?.checks?.some(check => check.collection === "private_list" && check.requirement !== "not_applicable"));
  // A new case is dirty once it differs from its seed; saved work compares with its revision.
  const dirty = work ? canonicalJson(work.content) !== canonicalJson(content) : Boolean(draft) && canonicalJson({ title, content }) !== canonicalJson(seed);
  const selectionKey = draft ? canonicalJson(selectionFor(draft)) : "";
  const workCase = work?.case_id ?? "";
  useEffect(() => {
    let active = true;
    if (workCase && !historical) setTarget(caseTarget(workCase));
    else if (!workCase && selectionKey) void newWorkTarget(JSON.parse(selectionKey) as WorkSelection).then(value => { if (active) setTarget(value); });
    else setTarget(null);
    return () => { active = false; };
  }, [workCase, historical, selectionKey]);
  const payload = useMemo<Record<string, unknown>>(() => work ? { title: work.title, content } : { title, content, selection: draft ? selectionFor(draft) : null }, [work, content, title, draft]);
  const sync = useServerDraft({ token, scope: { tenant, actor: principal }, target, payload, dirty, baseRevision: work?.revision ?? null, enabled: canWrite && !historical && Boolean(target) });
  const blocked = Boolean(sync.existing);
  useLayoutEffect(() => () => { epoch.current += 1; locked.current = false; }, []);
  const operate = async (action: (current: () => boolean) => Promise<void>) => {
    if (locked.current) return; locked.current = true; setBusy(true); setError(""); setMessage(""); const generation = epoch.current;
    try { await action(() => generation === epoch.current); } catch (failure) { if (generation === epoch.current) { const code = failure instanceof Error ? failure.message : "PRIVATE_OPERATION_FAILED"; setError(errorText[code] ?? (/^[A-Z_0-9]+$/.test(code) ? code : "Revisa los campos y vuelve a intentar con el mismo contenido.")); } }
    finally { if (generation === epoch.current) { locked.current = false; setBusy(false); try { setPending(Boolean(workPending({ tenant, actor: principal }))); } catch { setError("No se puede verificar la operación pendiente en este navegador."); } } }
  };
  const accept = (next: Work) => { if (feedbackGuard.current) throw new Error("FEEDBACK_DRAFT_PENDING"); setWork(next); setContent(structuredClone(next.content)); setTitle(next.title); setHistory([]); setReports([]); setReadiness(null); setHistorical(false); };
  const refreshDocumentEvidence = async (current: () => boolean = () => true) => {
    if (!work || pendingDocumentEvidence(tenant, principal)) throw new Error("DOCUMENT_RECONCILE_REQUIRED");
    const next = await readWork(token, tenant, work.case_id);
    if (!current()) return;
    accept(next); setDocumentEvidenceRevision(value => value + 1); setDocumentEvidenceUnverified(false);
  };
  const open = async (id: string, revision?: number, current: () => boolean = () => true) => { if (feedbackGuard.current) throw new Error("FEEDBACK_DRAFT_PENDING"); const next = await readWork(token, tenant, id, revision); if (!current()) return; accept(next); setHistorical(Boolean(revision)); };
  useEffect(() => {
    void operate(async current => {
      try { const result = z.object({ items: z.array(z.object({ principal_id: z.string() })) }).parse(await privateCaseRequest(token, "/v1/workspace/members")); if (!current()) return; setMembers(result.items.map(m => m.principal_id)); if (caseId && selectedReportId) {
        const report = await readCaseReport(token, tenant, caseId, selectedReportId, current);
        if (!current()) return;
        accept(report.work); setHistorical(true); setTab("reports"); setReports([report]);
      } else if (caseId) await open(caseId, undefined, current); }
      finally { if (current()) setLoaded(true); }
    });
  }, []); // Mount-only: the parent keys this component by session, actor and selection.
  // A retained private-list match is re-read against the list head as soon as the case opens.
  useEffect(() => {
    if (!work || historical || !work.evidence.some(item => item.kind === "private_list")) return;
    let current = true; const opened = work;
    void readWorkReadiness(token, opened).then(value => { if (current) setReadiness(prior => prior ?? value); }).catch(failure => { if (current && failure instanceof Error && failure.message === "WORK_READINESS_REVISION_MISMATCH") setError(errorText.WORK_READINESS_REVISION_MISMATCH!); });
    return () => { current = false; };
  }, [token, work, historical]);
  const edit = (change: (next: WorkContent) => void) => setContent(prior => { const next = structuredClone(prior); change(next); return next; });
  const restore = (record: DraftRecord) => {
    const parsed = workDraftSchema.safeParse(record.payload);
    if (!parsed.success) { setError("El borrador no coincide con el formulario actual. Descártalo para continuar."); return; }
    const restored = structuredClone(parsed.data.content);
    // Drafts saved before structured alternatives stored "" for none; only a retained base keeps text.
    if (restored.decision.alternatives === "" && work?.content.decision.alternatives !== "") restored.decision.alternatives = [];
    setContent(restored); if (!work) setTitle(parsed.data.title);
    setMessage("Borrador restaurado en el editor. Revisa los campos antes de guardar una nueva revisión.");
  };
  const save = async (current: () => boolean) => {
    if (screeningLocked || policyBusy) return;
    if (feedbackGuard.current) throw new Error("FEEDBACK_DRAFT_PENDING");
    if (blocked) throw new Error("DRAFT_PENDING_DECISION");
    const parsed = contentSchema.parse(content);
    const next = work ? await mutateWork(token, { tenant, actor: principal }, `update:${work.case_id}`, `/v1/workflows/${work.case_id}`, { expected_revision: work.revision, content: parsed }, current) : await mutateWork(token, { tenant, actor: principal }, "create", "/v1/workflows", { kind: draft!.kind, title, content: parsed, opportunity_case_id: draft?.opportunityCaseId ?? null, candidate_ids: draft?.candidateIds ?? [], market_query: draft?.marketQuery ?? "", market_family: draft?.marketFamily ?? "" }, current);
    // The saved revision now holds these edits; the private scratch copy is explicitly discarded.
    if (!current()) return;
    const cleared = await sync.discard();
    if (!current()) return;
    accept(next); setMessage(`Revisión ${next.revision} guardada y verificada.${cleared ? "" : " El borrador anterior no se pudo descartar; puedes descartarlo al volver a abrir el caso."}`);
    onSaved?.(next);
  };
  const discardEdits = async () => { if (await sync.discard()) { setContent(structuredClone(work ? work.content : seed.content)); if (!work) setTitle(seed.title); setError(""); setMessage("Edición y borrador descartados."); } };
  const loadReports = async (callerCurrent: () => boolean = () => true) => {
    const generation = epoch.current;
    const current = () => generation === epoch.current && callerCurrent();
    if (!work || !current()) return;
    setReports([]);
    try {
      const items = selectedReportId ? [await readCaseReport(token, tenant, work.case_id, selectedReportId, current)] : z.object({ items: z.array(z.object({ revision: z.number(), state: reportStateSchema })) }).parse(await privateCaseRequest(token, `/v1/workflows/${work.case_id}/reports`)).items;
      if (current()) setReports(items);
    } catch (failure) { if (selectedReportId && current()) { setWork(null); setHistory([]); setReadiness(null); } throw failure; }
  };
  const issue = async (current: () => boolean, newAttempt = false) => {
    if (!work || !current()) return;
    const keyName = `cpdi.report.operation.${tenant}.${principal}.${work.case_id}.${work.revision}`;
    const key = (newAttempt ? null : sessionStorage.getItem(keyName)) ?? crypto.randomUUID(); sessionStorage.setItem(keyName, key);
    const state = reportStateSchema.parse(await privateCaseRequest(token, `/v1/workflows/${work.case_id}/reports`, { expected_revision: work.revision }, key));
    if (!current()) return;
    setMessage("Solicitud guardada. El documento estará disponible después de verificar los archivos."); await loadReports(current);
    if (!current()) return;
    if (state.status === "pending") await privateCaseRequest(token, `/v1/workflows/${work.case_id}/reports/${state.report_id}/execute`, {}, key);
    if (current()) await loadReports(current);
  };
  const screeningDisabled = busy || policyBusy || feedbackDirty || Boolean(dirty) || blocked || historical || pending;
  const locking = busy || policyBusy || feedbackDirty || relationshipDirty || Boolean(dirty) || blocked || screeningLocked;
  const differences = sync.existing ? changedSections(workDraftSchema.safeParse(sync.existing.payload).success ? (sync.existing.payload.content as Record<string, unknown>) : {}, content) : undefined;
  return <>
    <UnsavedChangesGuard dirty={Boolean(dirty)} sync={sync} busy={busy} />
    {pending ? <Panel title="Guardado pendiente"><p>La operación conserva su clave. Reconciliar recupera el resultado sin crear otro caso.</p><button className="button button-secondary" disabled={busy || feedbackDirty} onClick={() => void operate(async current => { const next = await reconcileWork(token, { tenant, actor: principal }, current); accept(next); onSaved?.(next); })}>Reconciliar guardado</button></Panel> : null}
    {error ? <p className="work-message work-error" role="alert">{error}{work && error === errorText.WORK_READINESS_REVISION_MISMATCH ? <> <button type="button" className="button button-secondary" disabled={locking} onClick={() => void operate(() => open(work.case_id))}>Abrir revisión actual</button></> : null}</p> : null}{message ? <p className="work-message" role="status">{message}</p> : null}{busy ? <p role="status">Verificando y guardando el trabajo…</p> : null}
    {caseId && loaded && !work && !busy && !error ? <p role="status">No se pudo abrir este caso con tu sesión actual.</p> : null}
    {work || draft ? <Panel title={work ? work.title : `Guardar ${kindLabels[draft!.kind].toLowerCase()}`} subtitle={work ? `Revisión ${work.revision} · ${work.updated_by} · ${new Date(work.updated_at).toLocaleString("es-CO")}` : "Define el alcance privado y conserva las observaciones seleccionadas."}>
      {work ? <nav className="case-links" aria-label="Vistas del caso"><Link to="/cases/$caseId" params={{ caseId: work.case_id }}>Página del caso</Link>{work.kind === "opportunity" ? <Link to="/cases/$caseId/opportunity" params={{ caseId: work.case_id }}>Oportunidad y calificación</Link> : null}{work.kind === "shortlist" ? <Link to="/cases/$caseId/shortlist" params={{ caseId: work.case_id }}>Comparar proveedores</Link> : null}</nav> : null}
      <DraftRecoveryPanel sync={sync} currentRevision={work?.revision ?? null} differences={differences} onRestore={restore} disabled={busy} />
      {work?.kind === "relationship" ? <Link className="button button-secondary" to="/identity" search={{ case_id: work.case_id }} aria-disabled={locking} onClick={event => { if (busy || policyBusy || screeningLocked || feedbackGuard.current || dirty || blocked) event.preventDefault(); }}>Resolver identidad con observaciones conservadas</Link> : null}
      {work?.reopened_reason === "DECISION_EXPIRED" ? <p className="work-message" role="status">La vigencia de la decisión terminó el {work.content.decision.expires_on} y el sistema la registró como vencida. Registra una nueva decisión con evidencia vigente; la aprobación anterior permanece en el historial.</p> : work?.reopened_reason ? <p className="work-message">La revisión fue reabierta por cambios de alcance o evidencia. La decisión anterior permanece en el historial.</p> : null}
      {historical ? <p className="work-message">Revisión histórica. {selectedReportId ? <Link to="/cases/$caseId" params={{ caseId }}>Abrir revisión actual</Link> : <button type="button" disabled={busy || feedbackDirty} onClick={() => void operate(current => open(work!.case_id, undefined, current))}>Abrir revisión actual</button>}</p> : null}
      {work ? <SourceImpactNotice state={sourceImpact.state} revision={work.revision} retry={sourceImpact.retry} /> : null}
      {work?.kind === "relationship" && canWrite ? <ScreeningPanel key={JSON.stringify([tenant, principal, token, work.case_id])} work={work} token={token} tenant={tenant} actor={principal} disabled={screeningDisabled} onLocked={setScreeningLocked} onApplied={next => { accept(next); setTab("review"); }} /> : null}
      {work?.kind === "relationship" && canWrite && canScreenLists && hasPolicyLists ? <button className="button button-secondary" disabled={locking || historical} onClick={() => void operate(async current => { const next = await mutateWork(token, { tenant, actor: principal }, `private-lists:${work.case_id}`, `/v1/workflows/${work.case_id}/private-lists`, { expected_revision: work.revision }, current); accept(next); setTab("review"); setMessage("Listas privadas del cliente verificadas en su versión vigente. Las coincidencias requieren revisión; sin coincidencia no equivale a aprobación."); })}>Verificar listas privadas del cliente</button> : null}
      {work && ["relationship", "shortlist"].includes(work.kind) && canWrite ? <button className="button button-secondary" disabled={locking || historical} onClick={() => void operate(async current => { const next = await mutateWork(token, { tenant, actor: principal }, `directory:${work.case_id}`, `/v1/workflows/${work.case_id}/directory`, { expected_revision: work.revision }, current); accept(next); setMessage("Observaciones seleccionadas verificadas y guardadas. Un cambio reabre la revisión; las identidades no se sustituyen automáticamente."); })}>Actualizar observaciones seleccionadas del directorio</button> : null}
      {work?.kind === "relationship" && canWrite ? <ApplyPolicyPanel key={work.case_id} work={work} token={token} tenant={tenant} actor={principal} disabled={locking || historical} onApplied={accept} onBusyChange={onPolicyBusy} /> : null}
      {work?.kind === "relationship" ? (
        <ReviewEscalationPanel
          key={JSON.stringify([token, principal, work.case_id, work.revision, work.sha256])}
          work={work} token={token} actor={principal} members={members}
          disabled={locking || historical || pending || !canWrite} readDisabled={locking}
          canReview={canReview} operate={operate}
          onSaved={next => { accept(next); onSaved?.(next); }}
        />
      ) : null}
      {work && ["opportunity", "shortlist"].includes(work.kind) ? documentEvidenceUnverified ? <section className="work-message" aria-label="Evaluaciones pendientes de comprobar"><p>La evidencia documental cambió o tiene una operación pendiente. Las evaluaciones conservadas no se presentan como respaldo vigente hasta comprobar el resultado.</p><button type="button" className="button button-secondary" disabled={locking || historical || pendingDocumentEvidence(tenant, principal)} onClick={() => void operate(current => refreshDocumentEvidence(current))}>Volver a comprobar evaluaciones</button></section> : <CommercialAssessmentPanel key={JSON.stringify([tenant, principal, token, work.case_id, work.revision, documentEvidenceRevision])} work={work} token={token} tenant={tenant} actor={principal} disabled={locking || historical || pending} onSaved={canWrite && !historical ? next => { accept(next); onSaved?.(next); } : undefined} onBusyChange={onPolicyBusy} /> : null}
      <Tabs value={tab} onValueChange={next => { if (relationshipGuard.current) { setError("Conserva o descarta la declaración privada antes de cambiar de sección."); return; } if (feedbackGuard.current) { setError(errorText.FEEDBACK_DRAFT_PENDING!); return; } setTab(next); }}><TabsList className="work-tabs" aria-label="Secciones del caso"><TabsTrigger value="scope">Alcance</TabsTrigger>{content.qualification ? <TabsTrigger value="qualification">Calificación</TabsTrigger> : null}{content.shortlist ? <TabsTrigger value="suppliers">Proveedores</TabsTrigger> : null}<TabsTrigger value="review">Revisión y decisión</TabsTrigger><TabsTrigger value="tasks">Tareas</TabsTrigger>{work ? <><TabsTrigger value="evidence">Evidencia</TabsTrigger><TabsTrigger value="reports">Informes e historial</TabsTrigger><TabsTrigger value="documents">Documentos</TabsTrigger><TabsTrigger value="requests">Solicitudes</TabsTrigger><TabsTrigger value="ownership">Propiedad</TabsTrigger>{work && ["relationship", "shortlist"].includes(work.kind) ? <TabsTrigger value="relationships">Relaciones privadas</TabsTrigger> : null}</> : null}</TabsList>
      {work?.kind === "opportunity" ? (
        <RenewalReviewPanel
          key={JSON.stringify([tenant, principal, token, work.case_id, work.revision, work.sha256])}
          work={work}
          token={token}
          tenant={tenant}
          actor={principal}
          disabled={locking || historical || pending}
          onSaved={canWrite && !historical ? next => { accept(next); onSaved?.(next); } : undefined}
          onBusyChange={onPolicyBusy}
        />
      ) : null}
      <form onSubmit={e => { e.preventDefault(); void operate(save); }}><fieldset className="work-fieldset" disabled={busy || policyBusy || screeningLocked || feedbackDirty || relationshipDirty || historical || !canWrite || blocked}>
        <WorkflowEditor work={work} content={content} edit={edit} title={title} setTitle={setTitle} members={members} canReview={canReview} listUses={readiness?.private_lists ?? null} />
      </fieldset>{!["evidence", "reports", "documents", "requests", "ownership", "relationships"].includes(tab) && canWrite && !historical ? <div className="work-save"><button className="button button-primary" disabled={busy || policyBusy || screeningLocked || feedbackDirty || relationshipDirty || blocked || (!dirty && Boolean(work))} type="submit">{work ? "Guardar nueva revisión" : draft?.opportunityCaseId ? "Guardar seguimiento en este caso" : "Crear caso y verificar"}</button>{dirty ? <><span>Hay cambios sin guardar en el caso.</span><button type="button" className="button button-secondary" disabled={busy || sync.busy} onClick={() => void discardEdits()}>Descartar edición</button></> : null}</div> : null}</form>
      <TabsContent value="evidence">{work?.evidence.map(e => <details className="work-supplier" key={e.evidence_id}><summary>{e.kind === "private_list" ? "Lista privada del cliente · registro del cliente" : e.kind} · {e.source_identity}</summary><p>Revisión fuente {e.source_revision} · {e.observed_at} · {e.complete ? "Captura completa en su alcance" : "Captura acotada; ausencia no prueba eliminación"}</p><p>SHA-256: <code>{e.sha256}</code></p><SourceImpactNotice state={sourceImpact.state} revision={work!.revision} evidenceId={e.evidence_id} />{e.kind === "survey" && e.payload.schema_version === "published-consumer-brief/1" ? <SavedPublishedBrief payload={e.payload} tenant={tenant} /> : e.kind === "survey" && e.payload.schema_version === "consumer-care-brief/1" ? <SavedConsumerCareBrief payload={e.payload} tenant={tenant} /> : e.kind === "market" && e.payload.schema_version === "dane-profile-brief/1" ? <SavedProfileBrief payload={e.payload} tenant={tenant} /> : e.kind === "market" && e.payload.schema_version === "department-brief/1" ? <SavedDepartmentBrief payload={e.payload} /> : e.kind === "market" && e.payload.schema_version === "city-brief/1" ? <SavedCityBrief payload={e.payload} /> : e.kind === "scenario" ? <><ScenarioResultView result={scenarioResultSchema.parse(e.payload)} /><Link className="button button-secondary" to="/scenarios" search={{ tenant, case_id: work!.case_id, ...scenarioSelector(work!, e.evidence_id) }} aria-disabled={locking} onClick={event => { if (locking || pending) event.preventDefault(); }}>{historical ? "Comparar escenario conservado" : "Editar o comparar escenario conservado"}</Link></> : <pre className="work-json">{JSON.stringify(e.payload, null, 2)}</pre>}</details>)}{work ? <FeedbackPanel key={`${work.case_id}:${work.revision}:${principal}`} work={work} token={token} tenant={tenant} actor={principal} permissions={permissions} disabled={busy || policyBusy || screeningLocked} onDirtyChange={onFeedbackDirty} /> : null}</TabsContent>
      {work ? <>{(["documents", "requests", "ownership"] as const).map(name => <TabsContent key={name} value={name}>{tab === name ? (() => { const props = { work, token, tenant, principal, permissions, disabled: locking || historical, onCaseChanged: refreshDocumentEvidence, onEvidenceChanging: documentEvidenceChanging }; return name === "documents" ? <DocumentsTab {...props} /> : name === "requests" ? <RequestsTab {...props} /> : <OwnershipTab {...props} />; })() : null}</TabsContent>)}</> : null}
      {work && ["relationship", "shortlist"].includes(work.kind) ? <TabsContent value="relationships">{tab === "relationships" ? documentEvidenceUnverified ? <section className="work-message"><p>La evidencia documental cambió o sigue pendiente. Se ocultan el respaldo y las citas hasta comprobar el resultado.</p><button type="button" disabled={locking || historical || pendingDocumentEvidence(tenant, principal)} onClick={() => void operate(current => refreshDocumentEvidence(current))}>Volver a comprobar respaldo</button></section> : <PrivateRelationships key={JSON.stringify([tenant, principal, token, work.case_id, work.revision, documentEvidenceRevision])} work={work} token={token} tenant={tenant} actor={principal} disabled={busy || policyBusy || feedbackDirty || Boolean(dirty) || blocked || screeningLocked || historical} pending={pending} canWrite={canWrite && !historical} canReview={canReview} operate={operate} onDraftChange={onRelationshipDraft} onSaved={next => { accept(next); onSaved?.(next); }} /> : null}</TabsContent> : null}
      <TabsContent value="reports"><div className="stack">{selectedReportId ? <p>Informe exacto seleccionado: <code>{selectedReportId}</code>. La revisión fijada es histórica; <Link to="/cases/$caseId" params={{ caseId }}>abrir el caso actual</Link>.</p> : null}<p>El informe fija una revisión y su fecha de corte. La solicitud en cola y el archivo verificado son estados distintos.</p>
        <div className="action-row"><button className="button button-secondary" type="button" disabled={busy} onClick={() => void operate(loadReports)}>Consultar informes</button>{canReport && !historical ? <button type="button" className="button button-primary" disabled={locking || content.decision.disposition === "pending"} onClick={() => void operate(current => issue(current))}>Generar informe de esta revisión</button> : null}{!selectedReportId ? <button type="button" className="button button-secondary" disabled={busy} onClick={() => void operate(async current => { const page = historyPageSchema.parse(await privateCaseRequest(token, `/v1/workflows/${work!.case_id}/history`)); if (current()) setHistory(page.items); })}>Ver historial</button> : null}</div>
        {canReport && !historical && (work?.content.decision.disposition === "pending" || content.decision.disposition === "pending") ? <p>Para generar un informe, registra y guarda primero un resultado en «Revisión y decisión»; puede ser «Requiere información» si faltan datos. El estado pendiente no es una decisión guardada.</p> : null}
        {reports.map(report => <div className="work-supplier" key={report.state.report_id}><p><strong>{report.state.template_code === "case_workflow_redacted_v1" ? "Extracto" : "Informe original"} · revisión {report.revision}</strong> · {report.state.status === "ready_for_review" || report.state.status === "released" ? "Archivos verificados y disponibles" : labels[report.state.status] ?? report.state.status}</p><p>Identificador: <code>{report.state.report_id}</code></p>{report.state.safe_error_code ? <p role="alert">{report.state.safe_error_code}</p> : null}<ReportSourceImpact key={`${work!.case_id}:${report.revision}`} token={token} tenant={tenant} caseId={work!.case_id} revision={report.revision} /><div className="action-row">{["pending", "running"].includes(report.state.status) && canReport ? <button type="button" className="button button-secondary" disabled={busy} onClick={() => void operate(async current => { await privateCaseRequest(token, `/v1/workflows/${work!.case_id}/reports/${report.state.report_id}/execute`, {}, crypto.randomUUID()); if (current()) await loadReports(current); })}>Ejecutar o recuperar generación</button> : null}{!historical && report.state.status === "failed" && report.state.template_code !== "case_workflow_redacted_v1" && canReport && report.revision === work?.revision ? <button type="button" className="button button-secondary" disabled={locking} onClick={() => void operate(current => issue(current, true))}>Solicitar nuevo intento</button> : null}{report.state.status === "failed" && report.state.template_code === "case_workflow_redacted_v1" ? <p>El extracto falló. Para un nuevo intento, abre su informe original y confirma una nueva selección; no se generó un informe completo en su lugar.</p> : null}{report.state.result?.artifacts.filter(a => ["html", "pdf", "input_json", "evidence_json"].includes(a.kind)).map(artifact => <button type="button" key={artifact.kind} className="button button-secondary" disabled={busy} onClick={() => void operate(() => downloadWorkReport(token, report.state.report_id, artifact.kind as "html" | "pdf" | "input_json" | "evidence_json", artifact.artifact_hash.hex_digest))}>Descargar {{ html: "HTML", pdf: "PDF", input_json: "entrada JSON de este informe", evidence_json: "referencias JSON" }[artifact.kind] ?? artifact.kind}</button>)}</div></div>)}
        {work && tab === "reports" ? <RetainedReportsPanel key={JSON.stringify([tenant, principal, token, work.case_id])} token={token} scope={{ tenant, actor: principal, caseId: work.case_id }} reports={reports} canCreate={canReport} disabled={locking} onCreated={loadReports} /> : null}
        {history.map(item => <div key={item.revision} className="work-history-item"><button disabled={locking} type="button" className="work-list-item" onClick={() => void operate(current => open(item.case_id, item.revision, current))}>Revisión {item.revision} · {labels[item.status] ?? item.status} · {item.updated_by} · {new Date(item.updated_at).toLocaleString("es-CO")}</button><HistoryDetail item={item} /></div>)}
      </div></TabsContent></Tabs>
      {work ? <div className="work-readiness"><button type="button" className="button button-secondary" disabled={locking || historical} onClick={() => void operate(async () => { setReadiness(null); setReadiness(await readWorkReadiness(token, work)); })}>Revisar pendientes y comparabilidad</button>{readiness ? <>{readiness.private_lists?.filter(use => use.state !== "current").map(use => <p key={use.check_id} role="status">Lista privada: {stateLabels[use.state]} (versión usada {use.used_version}; vigente {use.current_version}). Vuelve a verificar antes de decidir.</p>)}<p>{readiness.approval_gaps.length ? `Pendientes para aprobar: ${readiness.approval_gaps.join(", ")}` : "Sin pendientes en las verificaciones registradas; requiere decisión del revisor."}</p>{readiness.quotes ? <p>{readiness.quotes.comparable ? `Cotizaciones comparables: ${readiness.quotes.ranking.map(row => `${String(work.evidence.find(e => e.evidence_id === row.evidence_id)?.payload.name ?? row.evidence_id)}: ${row.total} (por unidad: ${row.unit_price})`).join(" · ")}` : `Cotizaciones separadas: ${readiness.quotes.reasons.join(", ")}`}</p> : null}</> : null}</div> : null}
    </Panel> : null}
  </>;
}
