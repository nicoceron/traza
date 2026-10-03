import { matchLabels, matchSchema, methodLabels, purposes, stateLabels, type ListUse } from "../private-lists";
import type { Work } from "../workflows";
import { Badge } from "./ui";

type Evidence = Work["evidence"][number];
type Check = Work["content"]["checks"][number];
const reasons: Record<string, string> = { PRIVATE_LIST_RETIRED: "la lista fue retirada", PRIVATE_LIST_EXPIRED: "terminó su plazo de retención", PRIVATE_LIST_EMPTY_VERSION: "la lista aún no tiene contenido" };

/** Summary text distinct from public sources: a customer record, scoped to one list version. */
export function privateListSummary(work: Work | null, check: Check) {
  const evidence = work?.evidence.find(item => item.kind === "private_list" && check.evidence_ids.includes(item.evidence_id));
  const match = evidence ? matchSchema.safeParse(evidence.payload) : null;
  if (!match?.success) return null;
  const value = match.data;
  return value.status === "no_match_in_version" ? `Sin coincidencia en la versión ${value.list.version}` : value.status === "unavailable" ? `Lista no disponible: ${reasons[value.reason ?? ""] ?? "sin versión utilizable"}` : `${matchLabels[value.status]} · versión ${value.list.version}`;
}

export function MatchCard({ evidence, use }: { evidence: Evidence; use: ListUse | undefined }) {
  const parsed = matchSchema.safeParse(evidence.payload);
  if (!parsed.success) return <p role="alert">La evidencia de lista privada no cumple su contrato y no se muestra.</p>;
  const match = parsed.data;
  const tone = match.status === "unavailable" ? "danger" : match.candidates.length ? "warning" : "info";
  return <article className="work-supplier private-list-match" aria-label={`Lista privada ${match.list.name}`}>
    <div className="action-row"><Badge tone="info">Registro del cliente</Badge><Badge tone={tone}>{match.status === "no_match_in_version" ? `Sin coincidencia en la versión ${match.list.version}` : matchLabels[match.status]}</Badge>{use ? <Badge tone={use.state === "current" ? "success" : "danger"}>{stateLabels[use.state]}{use.state === "superseded" ? ` (vigente: versión ${use.current_version})` : ""}</Badge> : null}</div>
    <h4>{match.list.name}</h4>
    <p>{purposes[match.list.purpose_code]} · versión {match.list.version} · {match.list.active_entries} entradas activas · consultada {new Date(match.checked_at).toLocaleString("es-CO")}</p>
    <p>Sujeto: {match.subject.name} · NIT {match.subject.identifier_masked}{match.subject.check_digit ? `-${match.subject.check_digit}` : " (la fuente no declara dígito de verificación)"}</p>
    {match.status === "unavailable" ? <p>No se consultó: {reasons[match.reason ?? ""] ?? "sin versión utilizable"}. Sigue pendiente; no equivale a ausencia de coincidencias.</p> : null}
    {match.list.review_overdue ? <p role="status">El responsable no confirmó la revisión de la lista antes del {match.list.review_due_on}; este resultado queda incompleto.</p> : null}
    {match.list.expired_entries_excluded ? <p>{match.list.expired_entries_excluded} entrada(s) coincidente(s) vencida(s) no se consideraron.</p> : null}
    {match.candidates.length ? <div className="table-scroll"><table className="data-table"><caption className="sr-only">Candidatos de la lista privada</caption><thead><tr><th scope="col">Método</th><th scope="col">Valor coincidente</th><th scope="col">Nombre en la lista</th><th scope="col">Categoría</th><th scope="col">NIT en la lista</th><th scope="col">Vigente hasta</th></tr></thead><tbody>{match.candidates.map(candidate => <tr key={candidate.entry_id}><td>{methodLabels[candidate.method]}{candidate.identifier_conflict ? " · NIT distinto" : ""}</td><td>{candidate.matched_value}</td><td>{candidate.primary_name}</td><td>{candidate.category}</td><td>{candidate.identifier_masked ?? "Sin NIT"}</td><td>{candidate.valid_until ?? "Sin fecha"}</td></tr>)}</tbody></table></div> : null}
    {match.truncated ? <p role="status">Se muestran 20 candidatos; la verificación quedó parcial.</p> : null}
    <details><summary>Alcance y trazabilidad</summary><p>Normalización: mayúsculas, tildes y puntuación; sin variantes aproximadas. No verificado: {match.not_checked.join(", ")}.</p><p>Versión {match.list.version} · huella <code className="private-list-hash">{match.list.manifest_sha256 ?? "sin versión"}</code></p><p>Evidencia <code className="private-list-hash">{evidence.sha256}</code></p></details>
  </article>;
}

export function PrivateListEvidence({ work, uses }: { work: Work; uses: ListUse[] | null }) {
  const items = work.evidence.filter(item => item.kind === "private_list");
  if (!items.length) return null;
  const byEvidence = (item: Evidence) => uses?.find(use => work.content.checks.some(check => check.check_id === use.check_id && check.evidence_ids.includes(item.evidence_id)));
  return <section className="stack work-wide" aria-label="Listas privadas del cliente"><h3>Lista privada del cliente</h3>
    <p>Origen: registro del cliente, no una fuente pública. Una coincidencia es un candidato que exige revisión humana; un resultado sin coincidencias describe solo la versión consultada y nunca equivale a aprobación. Descartar una coincidencia vale para esa versión.</p>
    {uses === null ? <p>Consulta los pendientes del caso para saber si la lista cambió desde esta verificación.</p> : null}
    {items.map(item => <MatchCard key={item.evidence_id} evidence={item} use={byEvidence(item)} />)}
  </section>;
}
