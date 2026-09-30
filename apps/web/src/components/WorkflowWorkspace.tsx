import { Link } from "@tanstack/react-router";
import { useCallback, useEffect, useRef, useState } from "react";
import { z } from "zod";
import { privateCaseRequest } from "../private-cases";
import { canonicalJson } from "../opportunities";
import { contentSchema, downloadWorkReport, initialContent, kindLabels, labels, mutateWork, pageSchema, readWork, reconcileWork, workPending, type CreateDraft, type Work, type WorkContent, type WorkSummary } from "../workflows";
import { PrivateWorkspaceAccess, usePrivateWorkspace } from "./PrivateWorkspace";
import { Badge, EmptyState, Panel } from "./ui";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "./ui/tabs";
import { FeedbackPanel } from "./FeedbackPanel";
import { WorkflowEditor } from "./WorkflowEditor";
import { ScenarioResultView } from "./ScenarioWorkspace";
import { scenarioResultSchema } from "../scenarios";

import { ApplyPolicyPanel } from "./ApplyPolicyPanel";
import { listUseSchema, stateLabels, type ListUse } from "../private-lists";
import { WorkField } from "./WorkFields";
const readinessSchema = z.object({ approval_gaps: z.array(z.string()), quotes: z.object({ comparable: z.boolean(), reasons: z.array(z.string()), ranking: z.array(z.object({ evidence_id: z.string(), total: z.string(), unit_price: z.string() })) }).nullable(), private_lists: z.array(listUseSchema).optional() });
const reportStateSchema = z.object({ report_id: z.string(), status: z.string(), safe_error_code: z.string().nullable().optional(), result: z.object({ artifacts: z.array(z.object({ kind: z.string(), artifact_hash: z.object({ hex_digest: z.string() }) })) }).nullable().optional() });
type Report = { revision: number; state: z.infer<typeof reportStateSchema> };
const errorText: Record<string, string> = {
  FEEDBACK_DRAFT_PENDING: "Envía o descarta la retroalimentación pendiente antes de cambiar de caso, revisión o sección. Después vuelve a abrir la revisión actual.",
  VERSION_CONFLICT: "Otra edición cambió este caso. Tu borrador sigue visible; reabre la revisión actual antes de volver a editar.",
  WORK_RECONCILE_PENDING_OPERATION: "Hay un guardado pendiente. Reconcílialo antes de guardar cambios distintos.",
  WORK_OPERATION_NOT_FOUND: "La operación aún no aparece. Se conserva la clave porque el guardado podría seguir en curso.",
  APPROVAL_REQUIRED_GAPS: "Falta contexto, una revisión obligatoria o evidencia vigente. Registra Requiere información y una tarea.",
  INDEPENDENT_REVIEW_REQUIRED: "La aprobación necesita otro revisor autorizado.",
  QUALIFICATION_TRANSITION_INVALID: "Completa la etapa comercial anterior antes de pasar a esta etapa.",
  QUOTES_NOT_COMPARABLE: "Las cotizaciones tienen bases diferentes, faltan valores o están fuera de vigencia.",
  CASE_REPORT_EXECUTOR_DISABLED: "El ejecutor de informes no está disponible en este entorno; la solicitud permanece guardada.",
  WORK_NOT_FOUND: "Este caso todavía no tiene un flujo de trabajo. Abre su evidencia de oportunidad para iniciarlo.",
};
export function WorkflowWorkspace({ draft, initialCaseId = "", showAccess = true }: { draft?: CreateDraft | undefined; initialCaseId?: string; showAccess?: boolean }) {
  const { session } = usePrivateWorkspace();
  return <section className="stack">{showAccess ? <PrivateWorkspaceAccess /> : null}{session ? <ConnectedWork key={`${session.principal.principal_id}:${draft?.opportunityCaseId ?? draft?.candidateIds?.join() ?? "library"}`} draft={draft} initialCaseId={initialCaseId} token={session.token} tenant={session.principal.tenant_id!} principal={session.principal.principal_id} permissions={session.principal.permissions} /> : null}</section>;
}
function ConnectedWork({ draft, initialCaseId, token, tenant, principal, permissions }: { draft?: CreateDraft | undefined; initialCaseId: string; token: string; tenant: string; principal: string; permissions: string[] }) {
  const [work, setWork] = useState<Work | null>(null);
  const [content, setContent] = useState<WorkContent>(() => initialContent(principal));
  const [title, setTitle] = useState(draft?.title ?? ""); const [tab, setTab] = useState("scope");
  const [items, setItems] = useState<WorkSummary[]>([]); const [cursor, setCursor] = useState<string | null>(null);
  const [query, setQuery] = useState(""); const [kind, setKind] = useState(""); const [caseId, setCaseId] = useState(initialCaseId);
  const [history, setHistory] = useState<WorkSummary[]>([]); const [reports, setReports] = useState<Report[]>([]);
  const [members, setMembers] = useState<string[]>([principal]);
  const [busy, setBusy] = useState(false); const locked = useRef(false); const epoch = useRef(0);
  const [message, setMessage] = useState(""); const [error, setError] = useState(""); const [pending, setPending] = useState(false);
  const [readiness, setReadiness] = useState<{ approval_gaps: string[]; quotes: { comparable: boolean; reasons: string[]; ranking: { evidence_id: string; total: string; unit_price: string }[] } | null; private_lists?: ListUse[] | undefined } | null>(null);
  const [historical, setHistorical] = useState(false);
  const [feedbackDirty, setFeedbackDirty] = useState(false);
  const feedbackGuard = useRef(false);
  const onFeedbackDirty = useCallback((value: boolean) => { feedbackGuard.current = value; setFeedbackDirty(value); }, []);
  const canWrite = permissions.includes("*") || permissions.includes("case:write");
  const canReview = permissions.includes("*") || permissions.includes("case:review");
  const canReport = permissions.includes("*") || permissions.includes("report:create");
  const canScreenLists = permissions.includes("*") || permissions.includes("private_list:screen");
  // Only a pinned published policy selects customer lists; the check is never ad hoc.
  const policyLists = work?.evidence.find(item => item.kind === "policy")?.payload as { content?: { checks?: { collection?: string; requirement?: string }[] } } | undefined;
  const hasPolicyLists = Boolean(policyLists?.content?.checks?.some(check => check.collection === "private_list" && check.requirement !== "not_applicable"));
  const dirty = work && canonicalJson(work.content) !== canonicalJson(content);
  const operate = async (action: () => Promise<void>) => {
    if (locked.current) return; locked.current = true; setBusy(true); setError(""); setMessage(""); const generation = epoch.current;
    try { await action(); } catch (failure) { if (generation === epoch.current) { const code = failure instanceof Error ? failure.message : "PRIVATE_OPERATION_FAILED"; setError(errorText[code] ?? (/^[A-Z_0-9]+$/.test(code) ? code : "Revisa los campos y vuelve a intentar con el mismo contenido.")); } }
    finally { locked.current = false; if (generation === epoch.current) { setBusy(false); try { setPending(Boolean(workPending())); } catch { setError("No se puede verificar la operación pendiente en este navegador."); } } }
  };
  const accept = (next: Work) => { if (feedbackGuard.current) throw new Error("FEEDBACK_DRAFT_PENDING"); setWork(next); setContent(structuredClone(next.content)); setTitle(next.title); setCaseId(next.case_id); setHistory([]); setReports([]); setReadiness(null); setHistorical(false); };
  const list = async (nextCursor?: string) => {
    const params = new URLSearchParams({ limit: "20", query, kind, ...(nextCursor ? { cursor: nextCursor } : {}) });
    const page = pageSchema.parse(await privateCaseRequest(token, `/v1/workflows?${params}`));
    setItems(prior => nextCursor ? [...prior, ...page.items] : page.items); setCursor(page.next_cursor);
  };
  const open = async (id: string, revision?: number) => { if (feedbackGuard.current) throw new Error("FEEDBACK_DRAFT_PENDING"); const next = await readWork(token, tenant, id, revision); accept(next); setHistorical(Boolean(revision)); };
  useEffect(() => {
    void operate(async () => { const result = z.object({ items: z.array(z.object({ principal_id: z.string() })) }).parse(await privateCaseRequest(token, "/v1/workspace/members")); setMembers(result.items.map(m => m.principal_id)); await list(); if (initialCaseId) await open(initialCaseId); });
    return () => { epoch.current++; };
  }, []);
  // A retained private-list match is re-read against the list head as soon as the case opens.
  useEffect(() => {
    if (!work || !work.evidence.some(item => item.kind === "private_list")) return;
    let current = true; const opened = work;
    void privateCaseRequest(token, `/v1/workflows/${opened.case_id}/readiness`).then(raw => { const value = readinessSchema.parse(raw); if (current) setReadiness(prior => prior ?? value); }).catch(() => {});
    return () => { current = false; };
  }, [token, work]);
  const edit = (change: (next: WorkContent) => void) => setContent(prior => { const next = structuredClone(prior); change(next); return next; });
  const save = async () => {
    if (feedbackGuard.current) throw new Error("FEEDBACK_DRAFT_PENDING");
    const parsed = contentSchema.parse(content);
    const next = work ? await mutateWork(token, tenant, `update:${work.case_id}`, `/v1/workflows/${work.case_id}`, { expected_revision: work.revision, content: parsed }) : await mutateWork(token, tenant, "create", "/v1/workflows", { kind: draft!.kind, title, content: parsed, opportunity_case_id: draft?.opportunityCaseId ?? null, candidate_ids: draft?.candidateIds ?? [], market_query: draft?.marketQuery ?? "", market_family: draft?.marketFamily ?? "" });
    accept(next); setMessage(`Revisión ${next.revision} guardada y verificada.`); await list();
  };
  const loadReports = async () => { if (work) setReports(z.object({ items: z.array(z.object({ revision: z.number(), state: reportStateSchema })) }).parse(await privateCaseRequest(token, `/v1/workflows/${work.case_id}/reports`)).items); };
  const issue = async (newAttempt = false) => {
    if (!work) return;
    const keyName = `cpdi.report.operation.${tenant}.${principal}.${work.case_id}.${work.revision}`;
    const key = (newAttempt ? null : sessionStorage.getItem(keyName)) ?? crypto.randomUUID(); sessionStorage.setItem(keyName, key);
    const state = reportStateSchema.parse(await privateCaseRequest(token, `/v1/workflows/${work.case_id}/reports`, { expected_revision: work.revision }, key));
    setMessage("Solicitud guardada. El documento estará disponible después de verificar los archivos."); await loadReports();
    if (state.status === "pending") await privateCaseRequest(token, `/v1/workflows/${work.case_id}/reports/${state.report_id}/execute`, {}, key);
    await loadReports();
  };
  return <>
    {pending ? <Panel title="Guardado pendiente"><p>La operación conserva su clave. Reconciliar recupera el resultado sin crear otro caso.</p><button className="button button-secondary" disabled={busy || feedbackDirty} onClick={() => void operate(async () => { accept(await reconcileWork(token, tenant)); await list(); })}>Reconciliar guardado</button></Panel> : null}
    {!draft ? <Panel title="Trabajo guardado" subtitle="Búsqueda y páginas del espacio privado">
      <form className="case-search" onSubmit={e => { e.preventDefault(); void operate(() => list()); }}><WorkField label="Buscar por título" value={query} onChange={setQuery} /><label>Tipo<select value={kind} onChange={e => setKind(e.target.value)}><option value="">Todos</option>{Object.entries(kindLabels).map(([key, label]) => <option key={key} value={key}>{label}</option>)}</select></label><button className="button button-secondary" disabled={busy}>Buscar casos</button></form>
      {items.length ? <div className="work-list">{items.map(item => <button className="work-list-item" disabled={busy || feedbackDirty || Boolean(dirty)} key={item.case_id} onClick={() => void operate(() => open(item.case_id))}><span><strong>{item.title}</strong><small>{kindLabels[item.kind]} · {item.owner} · revisión {item.revision}</small></span><Badge tone="info">{labels[item.status] ?? item.status}</Badge></button>)}</div> : <EmptyState title="Sin trabajo guardado en este alcance" detail="Crea un caso desde clientes, proveedores, revisión o mercado." />}
      {cursor ? <button className="button button-secondary" disabled={busy} onClick={() => void operate(() => list(cursor))}>Cargar siguientes casos</button> : null}
      <form className="case-search" onSubmit={e => { e.preventDefault(); void operate(() => open(caseId)); }}><WorkField label="Abrir caso por ID" value={caseId} onChange={setCaseId} required /><button className="button button-secondary" disabled={busy || feedbackDirty || Boolean(dirty)}>Abrir</button></form>
    </Panel> : null}
    {error ? <p className="work-message work-error" role="alert">{error}</p> : null}{message ? <p className="work-message" role="status">{message}</p> : null}{busy ? <p role="status">Verificando y guardando el trabajo…</p> : null}
    {work || draft ? <Panel title={work ? work.title : `Guardar ${kindLabels[draft!.kind].toLowerCase()}`} subtitle={work ? `Revisión ${work.revision} · ${work.updated_by} · ${new Date(work.updated_at).toLocaleString("es-CO")}` : "Define el alcance privado y conserva las observaciones seleccionadas."}>
      {work?.kind === "relationship" ? <Link className="button button-secondary" to="/identity" search={{ case_id: work.case_id }} aria-disabled={busy || feedbackDirty || Boolean(dirty)} onClick={event => { if (busy || feedbackGuard.current || dirty) event.preventDefault(); }}>Resolver identidad con observaciones conservadas</Link> : null}
      {work?.reopened_reason ? <p className="work-message">La revisión fue reabierta por cambios de alcance o evidencia. La decisión anterior permanece en el historial.</p> : null}
      {historical ? <p className="work-message">Revisión histórica. <button type="button" disabled={busy || feedbackDirty} onClick={() => void operate(() => open(work!.case_id))}>Abrir revisión actual</button></p> : null}
      {work?.kind === "relationship" && canWrite ? <button className="button button-secondary" disabled={busy || feedbackDirty || Boolean(dirty) || historical} onClick={() => void operate(async () => { const next = await mutateWork(token, tenant, `screening:${work.case_id}`, `/v1/workflows/${work.case_id}/screening`, { expected_revision: work.revision }); accept(next); setTab("review"); setMessage("Verificaciones OFAC y ONU guardadas por fuente. Revisa identidad y alcance antes de decidir."); })}>Consultar OFAC y ONU para esta identidad</button> : null}
      {work?.kind === "relationship" && canWrite && canScreenLists && hasPolicyLists ? <button className="button button-secondary" disabled={busy || feedbackDirty || Boolean(dirty) || historical} onClick={() => void operate(async () => { const next = await mutateWork(token, tenant, `private-lists:${work.case_id}`, `/v1/workflows/${work.case_id}/private-lists`, { expected_revision: work.revision }); accept(next); setTab("review"); setMessage("Listas privadas del cliente verificadas en su versión vigente. Las coincidencias requieren revisión; sin coincidencia no equivale a aprobación."); })}>Verificar listas privadas del cliente</button> : null}
      {work && ["relationship", "shortlist"].includes(work.kind) && canWrite ? <button className="button button-secondary" disabled={busy || feedbackDirty || Boolean(dirty) || historical} onClick={() => void operate(async () => { const next = await mutateWork(token, tenant, `directory:${work.case_id}`, `/v1/workflows/${work.case_id}/directory`, { expected_revision: work.revision }); accept(next); setMessage("Observaciones seleccionadas verificadas y guardadas. Un cambio reabre la revisión; las identidades no se sustituyen automáticamente."); })}>Actualizar observaciones seleccionadas del directorio</button> : null}
      {work?.kind === "relationship" && canWrite ? <ApplyPolicyPanel key={work.case_id} work={work} token={token} tenant={tenant} disabled={busy || feedbackDirty || Boolean(dirty) || historical} onApplied={accept} /> : null}
      <Tabs value={tab} onValueChange={next => { if (feedbackGuard.current) { setError(errorText.FEEDBACK_DRAFT_PENDING!); return; } setTab(next); }}><TabsList className="work-tabs" aria-label="Secciones del caso"><TabsTrigger value="scope">Alcance</TabsTrigger>{content.qualification ? <TabsTrigger value="qualification">Calificación</TabsTrigger> : null}{content.shortlist ? <TabsTrigger value="suppliers">Proveedores</TabsTrigger> : null}<TabsTrigger value="review">Revisión y decisión</TabsTrigger><TabsTrigger value="tasks">Tareas</TabsTrigger>{work ? <><TabsTrigger value="evidence">Evidencia</TabsTrigger><TabsTrigger value="reports">Informes e historial</TabsTrigger></> : null}</TabsList>
      <form onSubmit={e => { e.preventDefault(); void operate(save); }}><fieldset className="work-fieldset" disabled={busy || feedbackDirty || historical || !canWrite}>
        <WorkflowEditor work={work} content={content} edit={edit} title={title} setTitle={setTitle} members={members} canReview={canReview} listUses={readiness?.private_lists ?? null} />
      </fieldset>{tab !== "evidence" && tab !== "reports" && canWrite && !historical ? <div className="work-save"><button className="button button-primary" disabled={busy || feedbackDirty || (!dirty && Boolean(work))} type="submit">{work ? "Guardar nueva revisión" : "Crear caso y verificar"}</button>{dirty ? <><span>Hay cambios sin guardar.</span><button type="button" className="button button-secondary" onClick={() => { setContent(structuredClone(work!.content)); setError(""); }}>Descartar edición</button></> : null}</div> : null}</form>
      <TabsContent value="evidence">{work?.evidence.map(e => <details className="work-supplier" key={e.evidence_id}><summary>{e.kind === "private_list" ? "Lista privada del cliente · registro del cliente" : e.kind} · {e.source_identity}</summary><p>Revisión fuente {e.source_revision} · {e.observed_at} · {e.complete ? "Captura completa en su alcance" : "Captura acotada; ausencia no prueba eliminación"}</p><p>SHA-256: <code>{e.sha256}</code></p>{e.kind === "scenario" ? <ScenarioResultView result={scenarioResultSchema.parse(e.payload)} /> : <pre className="work-json">{JSON.stringify(e.payload, null, 2)}</pre>}</details>)}{work ? <FeedbackPanel key={`${work.case_id}:${work.revision}:${principal}`} work={work} token={token} tenant={tenant} actor={principal} permissions={permissions} disabled={busy} onDirtyChange={onFeedbackDirty} /> : null}</TabsContent>
      <TabsContent value="reports"><div className="stack"><p>El informe fija una revisión y su fecha de corte. La solicitud en cola y el archivo verificado son estados distintos.</p>
        <div className="action-row"><button className="button button-secondary" type="button" disabled={busy} onClick={() => void operate(loadReports)}>Consultar informes</button>{canReport ? <button type="button" className="button button-primary" disabled={busy || feedbackDirty || Boolean(dirty) || content.decision.disposition === "pending"} onClick={() => void operate(() => issue())}>Generar informe de esta revisión</button> : null}<button type="button" className="button button-secondary" disabled={busy} onClick={() => void operate(async () => { const page = pageSchema.parse(await privateCaseRequest(token, `/v1/workflows/${work!.case_id}/history`)); setHistory(page.items); })}>Ver historial</button></div>
        {reports.map(report => <div className="work-supplier" key={report.state.report_id}><p><strong>Revisión {report.revision}</strong> · {report.state.status === "ready_for_review" || report.state.status === "released" ? "Archivos verificados y disponibles" : labels[report.state.status] ?? report.state.status}</p>{report.state.safe_error_code ? <p role="alert">{report.state.safe_error_code}</p> : null}<div className="action-row">{["pending", "running"].includes(report.state.status) && canReport ? <button type="button" className="button button-secondary" disabled={busy} onClick={() => void operate(async () => { await privateCaseRequest(token, `/v1/workflows/${work!.case_id}/reports/${report.state.report_id}/execute`, {}, crypto.randomUUID()); await loadReports(); })}>Ejecutar o recuperar generación</button> : null}{report.state.status === "failed" && canReport && report.revision === work?.revision ? <button type="button" className="button button-secondary" disabled={busy || feedbackDirty || Boolean(dirty)} onClick={() => void operate(() => issue(true))}>Solicitar nuevo intento</button> : null}{report.state.result?.artifacts.filter(a => ["html", "pdf", "input_json", "evidence_json"].includes(a.kind)).map(artifact => <button type="button" key={artifact.kind} className="button button-secondary" disabled={busy} onClick={() => void operate(() => downloadWorkReport(token, report.state.report_id, artifact.kind as "html" | "pdf" | "input_json" | "evidence_json", artifact.artifact_hash.hex_digest))}>Descargar {{ html: "HTML", pdf: "PDF", input_json: "JSON completo", evidence_json: "referencias JSON" }[artifact.kind] ?? artifact.kind}</button>)}</div></div>)}
        {history.map(item => <button key={item.revision} disabled={busy || feedbackDirty || Boolean(dirty)} type="button" className="work-list-item" onClick={() => void operate(() => open(item.case_id, item.revision))}>Revisión {item.revision} · {labels[item.status] ?? item.status} · {item.updated_by} · {new Date(item.updated_at).toLocaleString("es-CO")}</button>)}
      </div></TabsContent></Tabs>
      {work ? <div className="work-readiness"><button type="button" className="button button-secondary" disabled={busy || feedbackDirty || Boolean(dirty)} onClick={() => void operate(async () => { const result = readinessSchema.parse(await privateCaseRequest(token, `/v1/workflows/${work.case_id}/readiness`)); setReadiness(result); })}>Revisar pendientes y comparabilidad</button>{readiness ? <>{readiness.private_lists?.filter(use => use.state !== "current").map(use => <p key={use.check_id} role="status">Lista privada: {stateLabels[use.state]} (versión usada {use.used_version}; vigente {use.current_version}). Vuelve a verificar antes de decidir.</p>)}<p>{readiness.approval_gaps.length ? `Pendientes para aprobar: ${readiness.approval_gaps.join(", ")}` : "Sin pendientes en las verificaciones registradas; requiere decisión del revisor."}</p>{readiness.quotes ? <p>{readiness.quotes.comparable ? `Cotizaciones comparables: ${readiness.quotes.ranking.map(row => `${String(work.evidence.find(e => e.evidence_id === row.evidence_id)?.payload.name ?? row.evidence_id)}: ${row.total} (por unidad: ${row.unit_price})`).join(" · ")}` : `Cotizaciones separadas: ${readiness.quotes.reasons.join(", ")}`}</p> : null}</> : null}</div> : null}
    </Panel> : null}
  </>;
}
