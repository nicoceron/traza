import type { CompanyCandidate } from "./CompanyDiscovery";
import type { ReviewState } from "../company-overview";
import { labels, type Work } from "../workflows";
import { PrivateWorkspaceAccess, usePrivateWorkspace } from "./PrivateWorkspace";
import { WorkflowWorkspace } from "./WorkflowWorkspace";
import { EmptyState, ErrorState, LoadingState, Panel } from "./ui";

export type ReviewTarget = { kind: "new" } | { kind: "case"; caseId: string; tab: "review" | "requests" } | null;

/**
 * Start, reopen or request documents for the relationship review of one exact
 * directory observation. Existing reviews are found by that observation's ID,
 * never by a title or name; reopening appends a revision and keeps history.
 */
export function CompanyReviewPanel({ candidate, reviews, target, onTarget, onRetry, onSaved }: {
  candidate: CompanyCandidate;
  reviews: ReviewState;
  target: ReviewTarget;
  onTarget: (target: ReviewTarget) => void;
  onRetry: () => void;
  onSaved: (work: Work) => void;
}) {
  const { session } = usePrivateWorkspace();
  return <Panel title="Revisión de relación" subtitle="Las revisiones, decisiones y solicitudes de documentos se guardan en el espacio privado del cliente y conservan esta observación exacta del directorio.">
    <PrivateWorkspaceAccess />
    {!session ? <p>Conecta el acceso privado para iniciar o reabrir una revisión y solicitar documentos a la contraparte.</p> : null}
    {session && reviews.status === "loading" ? <LoadingState label="Buscando revisiones de esta observación…" /> : null}
    {session && reviews.status === "error" ? <ErrorState error={new Error(`No se pudieron consultar las revisiones (${reviews.code}).`)} retry={onRetry} /> : null}
    {session && reviews.status === "ready" ? <section aria-label="Revisiones de esta observación">
      {reviews.items.length ? <div className="table-scroll" role="region" aria-label="Revisiones guardadas de esta observación" tabIndex={0}><table className="data-table">
        <thead><tr><th scope="col">Revisión</th><th scope="col">Estado</th><th scope="col">Responsable</th><th scope="col">Actualizada</th><th scope="col">Acciones</th></tr></thead>
        <tbody>{reviews.items.map(item => <tr key={item.case_id}>
          <td>{item.title}<small> · revisión {item.revision}</small></td>
          <td>{labels[item.status] ?? item.status}</td>
          <td>{item.owner}</td>
          <td>{new Date(item.updated_at).toLocaleString("es-CO")}</td>
          <td><div className="action-row">
            <button type="button" className="button button-secondary" aria-pressed={target?.kind === "case" && target.caseId === item.case_id && target.tab === "review"} onClick={() => onTarget({ kind: "case", caseId: item.case_id, tab: "review" })}>Reabrir revisión</button>
            <button type="button" className="button button-secondary" aria-pressed={target?.kind === "case" && target.caseId === item.case_id && target.tab === "requests"} onClick={() => onTarget({ kind: "case", caseId: item.case_id, tab: "requests" })}>Solicitar documentos</button>
          </div></td>
        </tr>)}</tbody>
      </table></div> : <EmptyState title="Sin revisión para esta observación" detail="Ningún caso del espacio seleccionó esta observación exacta del directorio. Los casos de otras observaciones con nombre parecido no se muestran." />}
      <div className="action-row"><button type="button" className="button button-primary" aria-pressed={target?.kind === "new"} onClick={() => onTarget({ kind: "new" })}>Iniciar revisión nueva</button></div>
    </section> : null}
    {session && target?.kind === "case" ? <>
      <p role="status">{target.tab === "review"
        ? "Revisión vigente abierta en «Revisión y decisión». Para reabrirla registra «Pendiente» o «Requiere información» y guarda una nueva revisión; la decisión anterior permanece en el historial."
        : "Revisión vigente abierta en «Solicitudes». Una solicitud de documentos tiene destinatario, propósito, vencimiento y recibo de envío."}</p>
      <WorkflowWorkspace key={`${target.caseId}:${target.tab}`} caseId={target.caseId} initialTab={target.tab} showAccess={false} onSaved={onSaved} />
    </> : null}
    {session && target?.kind === "new" ? <WorkflowWorkspace key={`new:${candidate.candidate_id}`} draft={{ kind: "relationship", candidateIds: [candidate.candidate_id], title: `Revisión de ${candidate.name}`.slice(0, 200) }} showAccess={false} onSaved={onSaved} /> : null}
  </Panel>;
}
