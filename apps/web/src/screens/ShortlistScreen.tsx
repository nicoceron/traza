import { useEffect, useMemo, useState, type CSSProperties } from "react";
import { getRouteApi, Link } from "@tanstack/react-router";
import { validCaseId } from "../case-links";
import { privateCaseRequest } from "../private-cases";
import { readWorkReadiness } from "../workflow-readiness";
import { attributeAssessments, comparisonColumns, comparisonRows, reasonLabels, relationshipHandoff, type Attribution, type ComparisonColumn, type ComparisonRow, type Readiness } from "../shortlist-comparison";
import { historyPageSchema, labels, readWork, type Work } from "../workflows";
import { PrivateWorkspaceAccess, usePrivateWorkspace } from "../components/PrivateWorkspace";
import { CommercialAssessmentPanel } from "../components/CommercialAssessmentPanel";
import { WorkflowWorkspace } from "../components/WorkflowWorkspace";
import { Badge, CoverageNotice, EmptyState, ErrorState, LoadingState, PageIntro, Panel } from "../components/ui";
import { useCaseView } from "./CaseDetailScreen";

const route = getRouteApi("/cases/$caseId/shortlist");
const HISTORY_WINDOW = 10;

/** S46: side-by-side comparison of up to ten explicitly selected candidates. */
export function ShortlistScreen() {
  const { caseId: raw } = route.useParams();
  const caseId = validCaseId(raw);
  const { session } = usePrivateWorkspace();
  const [view, reload] = useCaseView(caseId);
  if (!caseId) return <><PageIntro eyebrow="Lista de proveedores" title="Identificador no válido" description="La dirección no corresponde a un identificador de caso." /><Link to="/cases">Volver a la biblioteca</Link></>;
  if (!session) return <><PageIntro eyebrow="Lista privada" title="Inicia sesión para comparar proveedores" description="Las cotizaciones y evaluaciones son privadas de tu organización." /><PrivateWorkspaceAccess /></>;
  const intro = <PageIntro eyebrow="Buscar proveedores · comparación" title={view.state === "work" ? view.work.title : "Lista de proveedores"} description="Candidatos elegidos explícitamente, evidencia aportada y cotizaciones con su base. Sin precio no es cero y las bases distintas no se ordenan." actions={<Link className="button button-secondary" to="/cases/$caseId" params={{ caseId }}>Página del caso</Link>} />;
  if (view.state === "loading") return <>{intro}<LoadingState label="Abriendo la lista y verificando su integridad…" /></>;
  if (view.state === "missing") return <>{intro}<EmptyState title="Lista no disponible" detail="No existe, está restringida o no pertenece a tu organización." /></>;
  if (view.state === "error") return <>{intro}<ErrorState error={new Error(`No se pudo abrir la lista (${view.code}).`)} retry={reload} /></>;
  if (view.state !== "work" || view.work.kind !== "shortlist" || !view.work.content.shortlist) return <>{intro}<EmptyState title="Este caso no es una lista de proveedores" detail="Ábrelo desde la página del caso para ver su tipo de trabajo." /></>;
  return <>{intro}<Comparison key={`${view.work.case_id}:${view.work.revision}`} work={view.work} token={session.token} tenant={session.principal.tenant_id!} actor={session.principal.principal_id} canWrite={session.principal.permissions.includes("*") || session.principal.permissions.includes("case:write")} /><CommercialAssessmentPanel key={JSON.stringify([session.token, session.expiresAt, session.principal.permissions, view.work.case_id, view.work.revision])} work={view.work} token={session.token} tenant={session.principal.tenant_id!} actor={session.principal.principal_id} /><details className="panel"><summary>Editar evaluación de proveedores y selección</summary><WorkflowWorkspace key={view.work.case_id} caseId={view.work.case_id} showAccess={false} initialTab="suppliers" onSaved={reload} /></details></>;
}

function Comparison({ work, token, tenant, actor, canWrite }: { work: Work; token: string; tenant: string; actor: string; canWrite: boolean }) {
  const [readiness, setReadiness] = useState<Readiness | undefined>(undefined), [readinessError, setReadinessError] = useState(false);
  const [reviewers, setReviewers] = useState<Map<string, Attribution> | null>(null), [reviewersError, setReviewersError] = useState(false);
  const [layout, setLayout] = useState<"table" | "list">("table"), [handoff, setHandoff] = useState(false);
  useEffect(() => {
    let active = true;
    void readWorkReadiness(token, work).then(result => { if (active) setReadiness(result.quotes); }).catch(() => { if (active) { setReadiness(null); setReadinessError(true); } });
    // Bounded attribution: the latest revisions only, each verified before use.
    void (async () => {
      const page = historyPageSchema.parse(await privateCaseRequest(token, `/v1/workflows/${work.case_id}/history?limit=${HISTORY_WINDOW}`));
      const revisions = await Promise.all(page.items.filter(item => item.revision <= work.revision).map(item => item.revision === work.revision ? Promise.resolve(work) : readWork(token, tenant, work.case_id, item.revision)));
      if (active) setReviewers(attributeAssessments(revisions.sort((a, b) => b.revision - a.revision)));
    })().catch(() => { if (active) setReviewersError(true); });
    return () => { active = false; };
  }, [work, token, tenant]);
  const columns = useMemo(() => comparisonColumns(work), [work]);
  const rows = useMemo(() => comparisonRows(work, columns, readiness ?? null, reviewers), [work, columns, readiness, reviewers]);
  const shortlist = work.content.shortlist!;
  const selected = columns.find(column => column.selected);
  const draft = useMemo(() => { try { return relationshipHandoff(work, actor, new Date().toISOString().slice(0, 10)); } catch { return null; } }, [work, actor]);
  if (!columns.length) return <EmptyState title="La lista no tiene candidatos" detail="Agrega identidades explícitas desde Buscar proveedores; no se preseleccionan empresas." />;
  return <>
    <Panel title={`${columns.length} candidatos · ${labels[shortlist.status] ?? shortlist.status}`} subtitle={`Revisión ${work.revision} · fecha de corte ${work.content.scope.as_of} · ${work.content.scope.geography}`}>
      {readiness === undefined && !readinessError ? <p role="status">Comprobando comparabilidad de cotizaciones…</p> : null}
      {readinessError ? <CoverageNotice>La comprobación de comparabilidad no está disponible para esta revisión. Vuelve a abrir la lista si otro usuario la cambió. Ningún candidato se ordena por precio.</CoverageNotice> : null}
      {readiness && !readiness.comparable ? <p>Las cotizaciones no se ordenan: {readiness.reasons.map(reason => reasonLabels[reason] ?? reason).join("; ")}.</p> : null}
      {readiness?.comparable ? <p>Todas las cotizaciones comparten moneda, cantidad, unidad, impuestos y entrega, y están vigentes: el orden por valor total es comparable.</p> : null}
      {reviewersError ? <p className="muted">No se pudo consultar el historial para atribuir cada evaluación.</p> : null}
      <div className="action-row" role="group" aria-label="Formato de la comparación">
        <button type="button" className="button button-secondary" aria-pressed={layout === "table"} onClick={() => setLayout("table")}>Tabla comparativa</button>
        <button type="button" className="button button-secondary" aria-pressed={layout === "list"} onClick={() => setLayout("list")}>Lista por proveedor</button>
      </div>
      {layout === "table" ? <ComparisonTable columns={columns} rows={rows} /> : <ComparisonList columns={columns} rows={rows} />}
      <p className="muted">Las notas de capacidad y certificado de esta tabla son declaraciones sin vínculo verificable. Las evaluaciones con referencias exactas aparecen en «Alcance de certificados por proveedor», más abajo. Capacidades, certificados, entregas y cotizaciones son registros aportados por el cliente, no hechos oficiales. Un precio observado públicamente, una cotización y un costo entregado modelado son valores distintos.</p>
    </Panel>
    <Panel title="Continuar a revisión de relación" subtitle="Seleccionar un proveedor no aprueba la relación ni su cumplimiento.">
      {!draft ? <p>{shortlist.selected_id ? "Marca la lista como «Seleccionado» con la razón de la selección para continuar." : "Elige un proveedor y registra la razón de la selección en «Editar evaluación de proveedores y selección»."}</p> : !canWrite ? <p>Tu acceso permite consultar la lista, no iniciar revisiones.</p> : <>
        <p>Se transfieren solo la identidad fuente de <strong>{selected?.name}</strong>, el alcance de la lista y su propia cotización. Los demás candidatos y sus cotizaciones privadas no salen de esta lista.</p>
        {handoff ? <WorkflowWorkspace showAccess={false} draft={draft} /> : <button type="button" className="button button-primary" onClick={() => setHandoff(true)}>Preparar revisión de {selected?.name}</button>}
      </>}
    </Panel>
  </>;
}

function Value({ cell }: { cell: ComparisonRow["cells"][number] }) {
  return <><span className={`comparison-value comparison-${cell.tone}`}>{cell.text}</span>{cell.detail ? <small>{cell.detail}</small> : null}</>;
}
function ColumnHeading({ column }: { column: ComparisonColumn }) {
  return <><strong>{column.name}</strong><small>{column.identifier ? `NIT ${column.identifier}` : "Sin NIT visible"}</small>{column.selected ? <Badge tone="info">Seleccionado</Badge> : null}</>;
}
/** Wide layout: sticky row headers and deliberate horizontal scrolling on narrow screens. */
function ComparisonTable({ columns, rows }: { columns: ComparisonColumn[]; rows: ComparisonRow[] }) {
  return <div className="table-scroll comparison-scroll" role="region" aria-label="Comparación lado a lado; desplázate horizontalmente para ver todos los candidatos" tabIndex={0}>
    <table className="data-table comparison-table" style={{ "--columns": columns.length } as CSSProperties}>
      <caption className="sr-only">Comparación de {columns.length} candidatos seleccionados por criterio</caption>
      <thead><tr><th scope="col" className="comparison-corner">Criterio</th>{columns.map(column => <th scope="col" key={column.evidenceId}><ColumnHeading column={column} /></th>)}</tr></thead>
      <tbody>{rows.map(row => <tr key={row.key}><th scope="row">{row.label}</th>{row.cells.map((cell, index) => <td key={columns[index]!.evidenceId}><Value cell={cell} /></td>)}</tr>)}</tbody>
    </table>
  </div>;
}
/** Equivalent linear reading order: one candidate at a time, the same criteria and values. */
function ComparisonList({ columns, rows }: { columns: ComparisonColumn[]; rows: ComparisonRow[] }) {
  return <div className="comparison-list">{columns.map((column, index) => <section key={column.evidenceId} aria-label={column.name}><h3><ColumnHeading column={column} /></h3><dl>{rows.map(row => <div key={row.key}><dt>{row.label}</dt><dd><Value cell={row.cells[index]!} /></dd></div>)}</dl></section>)}</div>;
}
