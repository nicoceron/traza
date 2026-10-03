import { useEffect, useRef, useState } from "react";
import { Link } from "@tanstack/react-router";
import { findingRoutePath } from "../finding-links";
import { findingActions, findingEvidenceRefs, findingsOf, findingSubject, screeningDetail, selectedFinding, type Finding } from "../findings";
import { PrivateRequestError } from "../private-cases";
import { labels, readWork, type Work } from "../workflows";
import { MatchCard } from "./PrivateListCheck";
import { Badge, EmptyState, EvidenceList, LoadingState, Panel } from "./ui";

type View = { state: "loading" } | { state: "ready"; work: Work; head: number } | { state: "failed"; error: unknown };
type Scope = { tenant: string; actor: string; permissions: string[] };

export function FindingReadFailure({ error, retry }: { error: unknown; retry: () => void }) {
  const status = error instanceof PrivateRequestError ? error.status : null;
  return <section className="stack" aria-label="Estado del hallazgo">
    {status === 404 ? <EmptyState title="Caso no disponible" detail="No existe, dejó de estar disponible, la revisión solicitada no existe o tu acceso al caso está restringido. No se distingue entre esas situaciones." /> :
      <p role="alert">{status === 401 ? "La sesión ya no permite consultar este caso. Vuelve a iniciar sesión." : status === 403 ? "Tu acceso actual no permite consultar este caso. No se muestra contenido conservado." : "No se pudo verificar el caso. Un fallo de conexión o integridad no significa que no existan hallazgos."}</p>}
    <button className="button button-secondary" onClick={retry}>Volver a consultar el caso</button>
  </section>;
}

function Facts({ finding }: { finding: Finding }) {
  const check = finding.check;
  const rows: Array<[string, string]> = [
    ["Verificación", `${check.label} (${check.check_id})`],
    ["Requisito", check.required ? "Obligatoria según la política" : "Opcional"],
    ["Ejecución", labels[check.execution] ?? check.execution],
    ["Resultado de la fuente", labels[check.outcome] ?? check.outcome],
    ["Identidad", labels[check.identity] ?? check.identity],
    ["Procedencia", labels[check.provenance] ?? check.provenance],
    ["Procesamiento", labels[check.processing] ?? check.processing],
    ["Revisión de la coincidencia", labels[check.review] ?? check.review],
    ["Evidencia válida hasta", check.valid_until ?? "Sin fecha registrada"],
    ["Recibo de revisión", check.receipt || "Sin recibo registrado"],
    ["Razón registrada", check.rationale || "Sin razón registrada"],
  ];
  return <dl className="detail-grid finding-facts">{rows.map(([label, value]) => <div key={label}><dt>{label}</dt><dd>{value}</dd></div>)}</dl>;
}

function SourceObservations({ work, finding }: { work: Work; finding: Finding }) {
  if (!finding.evidence.length) return <p>Esta verificación no tiene evidencia vinculada en la revisión; no puede respaldar una conclusión.</p>;
  return <>{finding.evidence.map(item => {
    if (item.kind === "private_list") return <MatchCard key={item.evidence_id} evidence={item} use={undefined} />;
    const screening = screeningDetail(item);
    if (item.kind === "screening" && !screening) return <p key={item.evidence_id} role="alert">La observación de {item.source_identity} no cumple el contrato esperado y no se interpreta.</p>;
    return <article className="work-supplier" key={item.evidence_id} aria-label={`Observación ${item.source_identity}`}>
      <h4>{screening?.check.source_id ?? item.source_identity}</h4>
      <p>Revisión fuente {item.source_revision} · observada {new Date(item.observed_at).toLocaleString("es-CO")} · {item.complete ? "captura completa en su alcance" : "captura acotada; una ausencia no prueba eliminación"}{screening?.check.list_version ? ` · versión de la lista ${screening.check.list_version}` : ""}</p>
      {screening ? screening.check.candidates.length ? <div className="table-scroll" tabIndex={0} role="region" aria-label="Candidatos de la fuente"><table className="data-table"><caption className="sr-only">Candidatos publicados por la fuente para {screening.subject_name ?? "el sujeto"}</caption><thead><tr><th scope="col">Identificador en la lista</th><th scope="col">Nombre en la lista</th><th scope="col">Valor coincidente</th><th scope="col">Método</th></tr></thead><tbody>{screening.check.candidates.map(candidate => <tr key={`${candidate.listing_id}:${candidate.matched_name ?? ""}`}><td>{candidate.listing_id}</td><td>{candidate.name}</td><td>{candidate.matched_name ?? "Desconocido"}</td><td>{candidate.method ?? "Desconocido"}</td></tr>)}</tbody></table></div> : <p>La fuente no retuvo candidatos en esta observación.</p> : null}
      {screening?.check.not_checked?.length ? <p>No verificado en esta fuente: {screening.check.not_checked.join(", ")}.</p> : null}
      <p>SHA-256 <code className="private-list-hash">{item.sha256}</code> · caso {work.case_id}</p>
    </article>;
  })}</>;
}

function Reviewer({ work, finding }: { work: Work; finding: Finding }) {
  const task = finding.escalation, escalation = task?.escalation;
  if (!task || !escalation) return <p>La revisión de esta verificación no registra un revisor individual. La revisión {work.revision} del caso fue guardada por {work.updated_by} el {new Date(work.updated_at).toLocaleString("es-CO")}.</p>;
  return <p>Escalada por {escalation.requested_by} el {new Date(escalation.requested_at).toLocaleString("es-CO")} a {task.owner}{task.due_date ? `, con plazo ${task.due_date}` : ""} · tarea {labels[task.status] ?? task.status}.{escalation.resolution ? ` Resuelta por ${escalation.resolution.actor} el ${new Date(escalation.resolution.recorded_at).toLocaleString("es-CO")}: ${labels[escalation.resolution.review] ?? escalation.resolution.review}.` : ""}{escalation.material_changed ? " La base cambió después de la escalada; la resolución anterior queda como histórica." : ""}</p>;
}

/** Pure view of one verified retained revision; the loader owns reads and freshness. */
export function FindingDetail({ work, head, checkId, onSelect, scope }: { work: Work; head: number; checkId: string | undefined; onSelect: (checkId: string) => void; scope: Scope }) {
  const findings = findingsOf(work), finding = selectedFinding(findings, checkId), subject = findingSubject(work);
  const current = work.revision === head;
  return <>
    <Panel title={work.title} subtitle={`Revisión ${work.revision} · guardada por ${work.updated_by} · ${new Date(work.updated_at).toLocaleString("es-CO")}`}>
      {!current ? <p role="status">Revisión histórica. La revisión actual del caso es la {head}; sus hallazgos pueden haber cambiado.</p> : null}
      <p>Sujeto seleccionado: {subject ? `${subject.name}${subject.identifier_masked ? ` · ${subject.identifier_scheme ?? "Identificador"} ${subject.identifier_masked}` : ""} · revisión fuente ${subject.source_revision}` : "sin un único sujeto de directorio retenido"}. Observación de fuente; no es una identidad canónica.</p>
      <p>Un hallazgo candidato es una observación de la fuente que requiere revisión humana: no confirma identidad, no equivale a una sanción y no decide la relación.</p>
      {findings.length ? <nav aria-label="Hallazgos de esta revisión"><ul className="finding-list">{findings.map(item => <li key={item.check.check_id}><button type="button" className="work-list-item" aria-pressed={item.check.check_id === finding?.check.check_id} onClick={() => onSelect(item.check.check_id)}>{item.check.label} · {labels[item.check.review] ?? item.check.review} <Badge tone={item.pending ? "warning" : "info"}>{item.pending ? "Pendiente de revisión" : "Revisado"}</Badge></button></li>)}</ul></nav> : <EmptyState title="Sin hallazgos candidatos en esta revisión" detail="Ninguna verificación de esta revisión tiene un resultado de hallazgo candidato. Las verificaciones no ejecutadas o no disponibles siguen pendientes y no equivalen a ausencia de coincidencias." />}
    </Panel>
    {finding ? <>
      <Panel title={`Hallazgo: ${finding.check.label}`} subtitle="Resultado de la fuente, identidad, revisión y decisión se registran por separado.">
        <Facts finding={finding} />
        <h3>Revisor</h3>
        <Reviewer work={work} finding={finding} />
        <h3>Observaciones de la fuente</h3>
        <SourceObservations work={work} finding={finding} />
      </Panel>
      {finding.evidence.length ? <EvidenceList evidence={findingEvidenceRefs(work, finding)} title="Evidencia retenida del hallazgo" /> : null}
      <Panel title="Acciones disponibles" subtitle="Cada acción se registra en el caso con su versión, actor y razón.">
        <ul className="finding-actions">{findingActions(work, finding, { actor: scope.actor, permissions: scope.permissions, current }).map(action => <li key={action.id}>
          {action.available ? action.id === "current" ? <Link to={findingRoutePath} params={{ workspaceId: scope.tenant, caseId: work.case_id }} search={{ revision: head, check: finding.check.check_id }}>{action.label}</Link> : <Link to="/cases/$caseId" params={{ caseId: work.case_id }}>{action.label}</Link> : <strong>{action.label}</strong>}
          <span> · {action.available ? "Disponible. " : "No disponible. "}{action.reason}</span>
        </li>)}</ul>
      </Panel>
    </> : null}
  </>;
}

/** The route owner keys this component by tenant, actor, credential, expiry and address. */
export function FindingWorkspace({ token, scope, caseId, revision, checkId }: { token: string; scope: Scope; caseId: string; revision: number | undefined; checkId: string | undefined }) {
  const [view, setView] = useState<View>({ state: "loading" });
  const [selected, setSelected] = useState(checkId);
  const alive = useRef(true);
  const load = async () => {
    setView({ state: "loading" });
    try {
      // The head decides whether the requested revision is current; both are hash-verified.
      const head = await readWork(token, scope.tenant, caseId);
      const work = revision && revision !== head.revision ? await readWork(token, scope.tenant, caseId, revision) : head;
      if (alive.current) setView({ state: "ready", work, head: head.revision });
    } catch (error) { if (alive.current) setView({ state: "failed", error }); }
  };
  useEffect(() => { alive.current = true; void load(); return () => { alive.current = false; }; }, []);
  if (view.state === "loading") return <LoadingState label="Verificando el caso y sus hallazgos…" />;
  if (view.state === "failed") return <FindingReadFailure error={view.error} retry={() => void load()} />;
  return <FindingDetail work={view.work} head={view.head} checkId={selected} onSelect={setSelected} scope={scope} />;
}
