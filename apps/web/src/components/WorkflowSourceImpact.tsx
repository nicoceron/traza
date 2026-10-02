import { useEffect, useState } from "react";
import { displayedSourceImpact, readWorkSourceImpact, sourceImpactScope, sourceImpactSessionScope, type SourceImpactState } from "../workflow-source-impact";
import { readWork, type Work } from "../workflows";

export function useWorkflowSourceImpact(token: string, work: Work | null) {
  const scope = work ? sourceImpactSessionScope(token, sourceImpactScope(work)) : "";
  const [attempt, setAttempt] = useState(0);
  const [state, setState] = useState<{ scope: string; result: SourceImpactState } | null>(null);
  useEffect(() => {
    let current = true;
    setState(null);
    if (work) void readWorkSourceImpact(token, work).then(value => {
      if (current) setState({ scope, result: { status: "ready", value } });
    }).catch(() => { if (current) setState({ scope, result: { status: "error" } }); });
    return () => { current = false; };
  }, [token, scope, attempt]);
  return { state: displayedSourceImpact(state, scope), retry: () => { setState(null); setAttempt(value => value + 1); } };
}

const labels = { quarantined: "En cuarentena", withdrawn: "Retirada", blocked_by_meaning_review: "Bloqueada por revisión del significado" };

export function SourceImpactNotice({ state, revision, evidenceId, retry }: { state: SourceImpactState; revision: number; evidenceId?: string; retry?: (() => void) | undefined }) {
  if (state.status === "pending") return <p role="status">Estado actual de las fuentes de la revisión {revision}: pendiente de verificar.</p>;
  if (state.status === "error") return <p role="alert">No se pudo verificar el estado actual de las fuentes de la revisión {revision}. No se presume que estén disponibles. {retry ? <button type="button" className="button button-secondary" onClick={retry}>Volver a verificar fuentes</button> : null}</p>;
  const result = state.value;
  const checks = evidenceId ? result.capabilities.filter(item => item.evidence_ids.includes(evidenceId)) : result.capabilities;
  const affected = checks.filter(item => item.serving_state !== "active");
  const unassessed = evidenceId ? Number(result.unassessed_evidence_ids.includes(evidenceId)) : result.unassessed_evidence_ids.length;
  return <div className="work-source-impact">
    {affected.map(item => <p className="work-message" key={item.capability_id}><strong>{item.label}: {labels[item.serving_state as keyof typeof labels]}.</strong> {item.customer_message} {!evidenceId ? `Afecta ${item.evidence_ids.length} referencia(s) conservada(s).` : ""}</p>)}
    {checks.length > 0 && !affected.length ? <p>Sin bloqueo operativo registrado en las {checks.length} capacidades consultadas.</p> : null}
    {unassessed > 0 ? <p>{unassessed} referencia(s) sin evaluación de estado: no tienen un vínculo de capacidad definido.</p> : null}
    {!checks.length && !unassessed ? <p>Esta revisión no contiene evidencia para evaluar.</p> : null}
    <p className="muted">Consulta del {new Date(result.checked_at).toLocaleString("es-CO")} para la revisión {revision}. No determina frescura, sustitución de fuentes ni aprobación del caso. La evidencia y los informes conservados mantienen su contenido y fecha de corte.</p>
    {retry ? <button type="button" className="button button-secondary" onClick={retry}>Actualizar estado de fuentes</button> : null}
  </div>;
}

/** Each report resolves its own immutable workflow; current case head is never substituted. */
export function ReportSourceImpact({ token, tenant, caseId, revision }: { token: string; tenant: string; caseId: string; revision: number }) {
  const [attempt, setAttempt] = useState(0);
  const [state, setState] = useState<{ scope: string; result: SourceImpactState } | null>(null);
  const scope = sourceImpactSessionScope(token, JSON.stringify([tenant, caseId, revision]));
  useEffect(() => {
    let current = true;
    setState(null);
    if (attempt) void readWork(token, tenant, caseId, revision).then(work => readWorkSourceImpact(token, work)).then(value => {
      if (current) setState({ scope, result: { status: "ready", value } });
    }).catch(() => { if (current) setState({ scope, result: { status: "error" } }); });
    return () => { current = false; };
  }, [token, scope, attempt]);
  const retry = () => { setState(null); setAttempt(value => value + 1); };
  return <div><SourceImpactNotice state={displayedSourceImpact(state, scope)} revision={revision} retry={attempt ? retry : undefined} />{!attempt ? <button type="button" className="button button-secondary" onClick={retry}>Verificar fuentes de esta revisión del informe</button> : null}</div>;
}
