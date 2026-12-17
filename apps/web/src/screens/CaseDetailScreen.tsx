import { useEffect, useRef, useState } from "react";
import { getRouteApi, Link } from "@tanstack/react-router";
import { validCaseId } from "../case-links";
import { caseSchema, privateCaseRequest, type SavedCase } from "../private-cases";
import { readOpportunity, type OpportunityEvidence } from "../opportunities";
import { kindLabels, opportunityInitialContent, readWork, type Work } from "../workflows";
import { OpportunityEvidenceView } from "../components/BuyerEvidence";
import { PrivateWorkspaceAccess, usePrivateWorkspace } from "../components/PrivateWorkspace";
import { WorkflowWorkspace } from "../components/WorkflowWorkspace";
import { EmptyState, ErrorState, LoadingState, PageIntro, Panel } from "../components/ui";

const route = getRouteApi("/cases/$caseId");
export type CaseView = { state: "loading" } | { state: "work"; work: Work } | { state: "opportunity"; evidence: OpportunityEvidence } | { state: "plain"; detail: SavedCase } | { state: "missing" } | { state: "error"; code: string };

/** Resolve one authorized case; an unknown and a foreign case are indistinguishable. */
export function useCaseView(caseId: string | null): [CaseView, () => void] {
  const { session } = usePrivateWorkspace();
  const [view, setView] = useState<CaseView>({ state: "loading" }), [attempt, setAttempt] = useState(0);
  const tenant = session?.principal.tenant_id ?? "", actor = session?.principal.principal_id ?? "";
  const scope = JSON.stringify([tenant, actor, session?.token, session?.expiresAt, caseId]);
  const shown = useRef("");
  useEffect(() => {
    // A refresh of the same case keeps the verified view visible until the new read settles.
    let active = true;
    if (shown.current !== scope) { shown.current = scope; setView({ state: "loading" }); }
    if (!session || !caseId) return;
    const settle = (value: CaseView) => { if (active) setView(value); };
    const missing = (error: unknown) => error instanceof Error && /NOT_FOUND/.test(error.message);
    void (async () => {
      try { settle({ state: "work", work: await readWork(session.token, tenant, caseId) }); return; }
      catch (error) { if (!missing(error)) { settle({ state: "error", code: error instanceof Error ? error.message : "CASE_READ_FAILED" }); return; } }
      try { settle({ state: "opportunity", evidence: await readOpportunity(session.token, tenant, caseId) }); return; }
      catch (error) { if (!missing(error)) { settle({ state: "error", code: error instanceof Error ? error.message : "CASE_READ_FAILED" }); return; } }
      try {
        const detail = caseSchema.parse(await privateCaseRequest(session.token, `/v1/cases/${caseId}`));
        settle(detail.tenant_id === tenant && detail.case_id === caseId ? { state: "plain", detail } : { state: "error", code: "TENANT_SCOPE_MISMATCH" });
      } catch (error) { settle(missing(error) ? { state: "missing" } : { state: "error", code: error instanceof Error ? error.message : "CASE_READ_FAILED" }); }
    })();
    return () => { active = false; };
  }, [scope, session?.token, attempt]); // Reload per case, session or retry.
  // Effects run after rendering: hide the previous private scope immediately.
  return [shown.current === scope ? view : { state: "loading" }, () => setAttempt(value => value + 1)];
}

export function CaseDetailScreen() {
  const { caseId: raw } = route.useParams();
  const caseId = validCaseId(raw);
  const { session } = usePrivateWorkspace();
  const selection = route.useSearch();
  const wrongScope = Boolean(selection.invalid || selection.tenant && selection.tenant !== session?.principal.tenant_id);
  const [view, retry] = useCaseView(wrongScope || selection.report ? null : caseId);
  if (!caseId) return <><PageIntro eyebrow="Caso" title="Identificador no válido" description="La dirección no corresponde a un identificador de caso." /><Link to="/cases">Volver a la biblioteca</Link></>;
  if (!session) return <><PageIntro eyebrow="Caso privado" title="Inicia sesión para abrir este caso" description="El contenido del caso solo se muestra a miembros autorizados de la organización." /><PrivateWorkspaceAccess /></>;
  if (wrongScope) return <p role="alert">La dirección no corresponde a un informe de la organización activa.</p>;
  if (selection.report) return <><PageIntro eyebrow="Informe de caso" title="Informe seleccionado" description="Lectura autorizada de la solicitud exacta y su revisión retenida; no se sustituye por el caso actual." /><WorkflowWorkspace caseId={caseId} showAccess={false} selectedReportId={selection.report} initialTab="reports" /></>;
  return <>
    <PageIntro eyebrow="Caso privado" title={view.state === "work" ? view.work.title : view.state === "opportunity" ? view.evidence.intent.title : view.state === "plain" ? view.detail.title : "Caso"} description={view.state === "work" ? `${kindLabels[view.work.kind]} · dirección estable del caso dentro de tu espacio.` : "Dirección estable del caso dentro de tu espacio."} actions={<Link className="button button-secondary" to="/cases">Biblioteca de casos</Link>} />
    {view.state === "work" && session.principal.tenant_id && session.principal.permissions.some(p => p === "*" || p === "webhook:manage") ? <Link to="/integrations" search={{ caseId, tenant:session.principal.tenant_id }}>Configurar entregas de este caso</Link> : null}
    {view.state === "loading" ? <LoadingState label="Abriendo el caso y verificando su integridad…" /> : null}
    {view.state === "missing" ? <EmptyState title="Caso no disponible" detail="No existe, está restringido o no pertenece a tu organización. No se distingue entre esos casos." /> : null}
    {view.state === "error" ? <ErrorState error={new Error(`No se pudo abrir el caso (${view.code}). Un error no significa que el caso no exista.`)} retry={retry} /> : null}
    {view.state === "work" ? <WorkflowWorkspace key={`${view.work.case_id}:${selection.tab ?? "scope"}`} caseId={view.work.case_id} showAccess={false} selectedReportId={selection.report} initialTab={selection.report ? "reports" : selection.tab ?? "scope"} /> : null}
    {view.state === "opportunity" ? <><OpportunityEvidenceView evidence={view.evidence} /><Panel title="Iniciar calificación comercial" subtitle="Responsable, etapas, requisitos, evidencia de ajuste, tareas y decisión. La observación pública no cambia."><WorkflowWorkspace showAccess={false} draft={{ kind: "opportunity", opportunityCaseId: view.evidence.case_id, title: view.evidence.intent.title, content: opportunityInitialContent(view.evidence, session.principal.principal_id) }} onSaved={retry} /></Panel></> : null}
    {view.state === "plain" ? <Panel title="Notas del caso" subtitle={`Versión ${view.detail.version}. Las notas son aportes del analista, no conclusiones certificadas.`}>{view.detail.recent_notes.length ? view.detail.recent_notes.map(note => <details key={note.note_id}><summary>Nota · {new Date(note.created_at).toLocaleString("es-CO")}</summary><pre className="case-note-receipt">{note.body}</pre></details>) : <p>Sin notas registradas.</p>}</Panel> : null}
  </>;
}
