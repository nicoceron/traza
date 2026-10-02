import { useEffect, useRef, useState } from "react";
import { z } from "zod";
import { assignmentInputSchema, prepareAssignment, previewAssignment, readAssignmentMarker, reconcileAssignment, sendAssignment, type AssignmentMarker, type AssignmentPreview, type AssignmentReceipt, type AssignmentScope, type AssignmentInput } from "../case-assignment";
import { privateCaseRequest } from "../private-cases";

const failures: Record<string, string> = {
  ASSIGNMENT_CASE_CHANGED: "Un caso cambió. Vuelve a consultar la biblioteca y revisa otra vista previa.",
  ASSIGNMENT_PREVIEW_CHANGED: "Cambió la selección o el acceso del responsable. Revisa otra vista previa.",
  ASSIGNMENT_MEMBER_UNAVAILABLE: "El responsable no tiene acceso vigente. Elige un miembro activo.",
  ASSIGNMENT_WORKFLOW_REQUIRED: "Esta asignación admite únicamente casos con flujo de trabajo.",
  ASSIGNMENT_OPERATION_NOT_FOUND: "Todavía no hay un recibo confirmado. Puedes consultar otra vez o reintentar el mismo comando.",
};
export function AssignmentReview({ value }: { value: AssignmentPreview }) {
  return <section className="stack" aria-label="Vista previa de asignación">
    <p>Asignar exactamente {value.items.length} casos a <strong>{value.target_owner}</strong>. Se cambian todos juntos o ninguno. Se conservan las tareas, sus responsables y las decisiones registradas.</p>
    <ul>{value.items.map(item => <li key={item.case_id}><strong>{item.title}</strong><br />{item.case_id} · responsable {item.owner} → {value.target_owner} · revisión {item.revision}<br /><code className="break-all">{item.sha256}</code></li>)}</ul>
    <details><summary>Huella de la vista previa</summary><code className="break-all">{value.sha256}</code></details>
  </section>;
}
export function AssignmentResult({ value }: { value: AssignmentReceipt }) {
  return <section role="status" aria-label="Asignación confirmada"><p>Asignación confirmada de {value.items.length} casos a {value.target_owner}; recibo y revisiones verificados.</p><ul>{value.items.map(item => <li key={item.case_id}>{item.case_id} · revisión {item.revision} <code className="break-all">{item.sha256}</code></li>)}</ul></section>;
}
/** The parent is keyed by tenant, actor and session, so private results never survive a scope change. */
export function CaseAssignmentPanel({ scope, items, onCommitted }: { scope: AssignmentScope; items: AssignmentInput["items"]; onCommitted: () => void }) {
  const [owner, setOwner] = useState("");
  const [members, setMembers] = useState<string[]>([]);
  const [preview, setPreview] = useState<AssignmentPreview | null>(null);
  const [pending, setPending] = useState<AssignmentMarker | null>(null);
  const [receipt, setReceipt] = useState<AssignmentReceipt | null>(null);
  const [busy, setBusy] = useState(false), [loaded, setLoaded] = useState(false), [error, setError] = useState("");
  const generation = useRef(0), alive = useRef(true), commandLock = useRef(false);
  const selection = JSON.stringify(items);
  const currentSelection = useRef(selection); currentSelection.current = selection;
  const reviewed = preview && preview.target_owner === owner && JSON.stringify(preview.items.map(({ case_id, revision, sha256 }) => ({ case_id, revision, sha256 }))) === selection ? preview : null;
  useEffect(() => {
    alive.current = true;
    void readAssignmentMarker(scope).then(value => { if (alive.current) { setPending(value); setLoaded(true); } }).catch(() => { if (alive.current) setError("No se pudo leer el comando pendiente. No se enviará una nueva asignación."); });
    void privateCaseRequest(scope.token, "/v1/workspace/members").then(raw => {
      const result = z.object({ items: z.array(z.object({ principal_id: z.string(), principal_type: z.string() })) }).parse(raw);
      if (alive.current) setMembers(result.items.filter(value => value.principal_type !== "internal_service").map(value => value.principal_id));
    }).catch(() => {});
    return () => { alive.current = false; generation.current++; };
  }, []);
  useEffect(() => { setPreview(null); }, [selection]);
  const problem = (failure: unknown) => { const code = failure instanceof Error ? failure.message : ""; setError(failures[code] ?? "No se pudo confirmar la asignación. Si hay un comando pendiente, consúltalo antes de iniciar otro."); };
  const review = async () => {
    if (commandLock.current) return;
    const attempt = ++generation.current, selected = selection;
    setBusy(true); setError(""); setPreview(null); setReceipt(null);
    try {
      const value = await previewAssignment(scope, assignmentInputSchema.parse({ target_owner: owner, items }));
      if (alive.current && attempt === generation.current && selected === currentSelection.current) setPreview(value);
    } catch (failure) { if (alive.current && attempt === generation.current) problem(failure); }
    finally { if (alive.current) setBusy(false); }
  };
  const run = async (action: "confirm" | "retry" | "reconcile") => {
    if (commandLock.current) return;
    commandLock.current = true;
    const attempt = ++generation.current;
    const active = () => alive.current && attempt === generation.current;
    setBusy(true); setError("");
    try {
      const marker = action === "confirm" && reviewed ? await prepareAssignment(scope, reviewed) : pending;
      if (!marker || !active()) return;
      setPending(marker);
      // The retained command owns recovery; a new command requires a fresh preview.
      setPreview(null);
      const value = action === "reconcile" ? await reconcileAssignment(scope, marker) : await sendAssignment(scope, marker, active);
      if (active()) { setPending(null); setPreview(null); setReceipt(value); onCommitted(); }
    } catch (failure) {
      if (active()) { problem(failure); try { setPending(await readAssignmentMarker(scope)); } catch { /* An unreadable marker continues to block new commands. */ } }
    } finally { commandLock.current = false; if (active()) setBusy(false); }
  };
  return <section className="stack" aria-label="Asignar casos seleccionados">
    <h3>Asignar responsable</h3>
    <p>Selecciona hasta 50 casos de la página actual. No se asignan todos los resultados de la consulta. Los casos sin flujo de trabajo no admiten esta acción.</p>
    {pending ? <div className="stack"><p role="status">Hay una asignación pendiente de verificar: {pending.body.items.length} casos a {pending.body.target_owner}. Se conserva el comando original aunque cambien la página o los filtros.</p><div className="action-row"><button className="button button-secondary" disabled={busy} onClick={() => void run("reconcile")}>Consultar recibo</button><button className="button button-secondary" disabled={busy} onClick={() => void run("retry")}>Reintentar mismo comando</button></div></div> : <>
      <label>Identificador del nuevo responsable<input value={owner} list="assignment-members" maxLength={160} disabled={busy || !loaded} onChange={event => { setOwner(event.target.value.trim()); generation.current++; setPreview(null); }} /></label>
      <datalist id="assignment-members">{members.map(member => <option key={member} value={member} />)}</datalist>
      <p>{items.length} casos seleccionados. El servidor verificará el acceso actual del responsable a cada caso.</p>
      <button className="button button-secondary" disabled={busy || !loaded || !items.length || !owner} onClick={() => void review()}>Revisar asignación</button>
      {reviewed ? <><AssignmentReview value={reviewed} /><button className="button button-primary" disabled={busy} onClick={() => void run("confirm")}>Confirmar asignación de {reviewed.items.length} casos</button></> : null}
    </>}
    {busy ? <p role="status">Verificando la asignación…</p> : null}{error ? <p role="alert">{error}</p> : null}{receipt ? <AssignmentResult value={receipt} /> : null}
  </section>;
}
