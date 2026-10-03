import { useLayoutEffect, useRef, useState } from "react";
import { PrivateRequestError } from "../private-cases";
import {
  changeEscalation,
  readEscalationBasis,
  requestEscalation,
  type EscalationChange,
} from "../review-escalations";
import { labels, type Work } from "../workflows";
import { WorkField, WorkSelect } from "./WorkFields";

type Current = () => boolean;
type Props = {
  work: Work;
  token: string;
  actor: string;
  members: string[];
  disabled: boolean;
  readDisabled: boolean;
  canReview: boolean;
  operate: (action: (current: Current) => Promise<void>) => Promise<void>;
  onSaved: (work: Work) => void;
};

function invalidatesSelection(error: unknown) {
  if (error instanceof PrivateRequestError && [401, 403, 404].includes(error.status)) return true;
  return error instanceof Error &&
    /^(ESCALATION_(?:WORK_CHANGED|CHECK_CHANGED|INTEGRITY)|WORK_SCOPE_CHANGED)$/.test(error.message);
}

export function ReviewEscalationPanel({
  work, token, actor, members, disabled, readDisabled, canReview, operate, onSaved,
}: Props) {
  const managed = work.content.tasks.filter(task => task.escalation);
  const available = work.content.checks.filter(check => !managed.some(task =>
    task.status === "open" && task.escalation!.basis.check_id === check.check_id,
  ));
  const [selected, setSelected] = useState(available[0]?.check_id ?? "");
  const [assignee, setAssignee] = useState("");
  const [due, setDue] = useState("");
  const [reason, setReason] = useState("");
  const [receipt, setReceipt] = useState("");
  const [review, setReview] = useState<"accepted" | "rejected_match" | "needs_information">("needs_information");
  const [retained, setRetained] = useState<Work | null>(null);
  const [unverified, setUnverified] = useState(false);
  const lifetime = useRef(0);

  useLayoutEffect(() => {
    lifetime.current += 1;
    return () => { lifetime.current += 1; };
  }, []);

  const run = (action: (current: Current) => Promise<void>, mutation = false) => {
    if (mutation ? disabled : readDisabled) return;
    const generation = lifetime.current;
    setRetained(null);
    void operate(async parentCurrent => {
      const current = () => parentCurrent() && generation === lifetime.current;
      try {
        await action(current);
      } catch (error) {
        if (current() && invalidatesSelection(error)) setUnverified(true);
        throw error;
      }
    });
  };
  const send = (taskId: string, input: EscalationChange) => run(async current => {
    const saved = await changeEscalation(
      token, { tenant: work.tenant_id, actor }, work, taskId, input, current,
    );
    if (current()) onSaved(saved);
  }, true);
  const request = () => run(async current => {
    const saved = await requestEscalation(
      token, { tenant: work.tenant_id, actor }, work,
      { check_id: selected, assignee, due_date: due, reason }, current,
    );
    if (current()) onSaved(saved);
  }, true);
  const hasPolicy = work.evidence.some(item => item.kind === "policy");
  const reasonReady = reason.trim().length >= 10;

  return (
    <section className="panel stack" aria-label="Revisión escalada con responsable">
      <h3>Revisión escalada con responsable</h3>
      <p>
        Asigna una revisión de la verificación conservada bajo la política publicada.
        La tarea guarda sujeto, fuentes, versiones, razón y fecha límite. Resolverla
        no aprueba el caso ni convierte una coincidencia en identidad confirmada.
      </p>
      <p>
        El destinatario debe ser otro miembro vigente con acceso al caso y permiso
        de revisión. Aparece en su cola de trabajo; esta acción no envía correo ni
        una notificación externa.
      </p>
      {unverified ? (
        <p role="alert">
          No se pudo volver a verificar esta selección. Abre la revisión actual del
          caso antes de emitir otra acción. Cualquier guardado enviado conserva su
          clave de recuperación.
        </p>
      ) : null}
      <fieldset disabled={disabled || unverified} className="work-fieldset work-form-grid">
        <WorkField
          label="Razón de la solicitud o acción (mínimo 10 caracteres)"
          value={reason} onChange={setReason} multiline
        />
        <label className="work-field">
          Destinatario para solicitar o reasignar
          <select value={assignee} onChange={event => setAssignee(event.target.value)}>
            <option value="">Selecciona un miembro; el servidor verificará su acceso</option>
            {members.filter(value => value !== actor).map(value => (
              <option key={value} value={value}>{value}</option>
            ))}
          </select>
        </label>
        <WorkField label="Fecha límite de la revisión" value={due} type="date" onChange={setDue} />
        {hasPolicy && available.length ? (
          <>
            <label className="work-field">
              Verificación conservada
              <select value={selected} onChange={event => setSelected(event.target.value)}>
                {available.map(check => (
                  <option key={check.check_id} value={check.check_id}>
                    {check.label} · {labels[check.outcome]}
                  </option>
                ))}
              </select>
            </label>
            <button
              type="button" className="button button-secondary"
              disabled={!reasonReady || !assignee || !due || !selected} onClick={request}
            >
              Solicitar revisión escalada
            </button>
          </>
        ) : <p>Aplica una política publicada y selecciona una verificación sin otra tarea abierta.</p>}
        {managed.some(task => task.status === "open" && task.owner === actor) ? (
          <>
            <WorkSelect
              label="Resultado de la revisión asignada" value={review}
              options={["accepted", "rejected_match", "needs_information"]}
              onChange={value => setReview(value as typeof review)}
            />
            <WorkField label="Recibo o sustento de la revisión" value={receipt} onChange={setReceipt} multiline />
          </>
        ) : null}
      </fieldset>
      {managed.map(task => {
        const entry = task.escalation!;
        const inspect = () => run(async current => {
          const value = await readEscalationBasis(token, work, entry, current);
          if (current()) {
            setRetained(value);
          }
        });
        return (
          <article key={task.task_id} id={task.task_id} className="work-supplier stack" aria-label={task.title}>
            <h4>{task.title}</h4>
            <p>{labels[task.status]} · responsable {task.owner} · vence {task.due_date ?? "sin fecha"}</p>
            <p>Solicitada por {entry.requested_by}: {entry.reason}</p>
            <p>
              Base conservada: revisión {entry.basis.revision}, política {entry.basis.policy_id}
              {" "}revisión {entry.basis.policy_revision}. Verificación: {entry.basis.check_id}.
            </p>
            {entry.superseded_by ? (
              <p>Revisión histórica sustituida por la tarea {entry.superseded_by}; no gobierna la revisión actual.</p>
            ) : null}
            {entry.material_changed ? (
              <p role="status">
                El sujeto, alcance, política o evidencia cambió. La base anterior y
                cualquier resolución se conservan. Revisa y fija explícitamente la
                base actual; si la verificación fue retirada, cancela esta tarea y crea otra.
              </p>
            ) : null}
            {entry.resolution ? (
              <p>
                Resolución conservada por {entry.resolution.actor} sobre la revisión
                {" "}{entry.resolution.reviewed_revision}: {labels[entry.resolution.review]}
                {" · "}{entry.resolution.rationale} · recibo {entry.resolution.receipt}
                {entry.material_changed ? " (reabierta; no es una revisión vigente)" : ""}
              </p>
            ) : null}
            {entry.routing_reason ? <p>Última razón registrada: {entry.routing_reason}</p> : null}
            <button type="button" className="button button-secondary" disabled={readDisabled} onClick={inspect}>
              Verificar base conservada
            </button>
            {task.status === "open" ? (
              <fieldset className="work-fieldset" disabled={disabled || unverified || !reasonReady}>
                <button
                  type="button" className="button button-secondary" disabled={!assignee || !due}
                  onClick={() => send(task.task_id, { action: "reassign", reason, assignee, due_date: due })}
                >
                  Reasignar con fecha y razón
                </button>
                {entry.material_changed ? (
                  <button
                    type="button" className="button button-secondary"
                    onClick={() => send(task.task_id, { action: "rebase", reason })}
                  >
                    Fijar la revisión actual como nueva base
                  </button>
                ) : canReview && task.owner === actor ? (
                  <button
                    type="button" className="button button-primary" disabled={!receipt.trim()}
                    onClick={() => send(task.task_id, { action: "resolve", reason, review, receipt })}
                  >
                    Resolver revisión asignada
                  </button>
                ) : null}
                <button
                  type="button" className="button button-secondary"
                  onClick={() => send(task.task_id, { action: "cancel", reason })}
                >
                  Cancelar tarea con razón
                </button>
              </fieldset>
            ) : null}
          </article>
        );
      })}
      {retained ? (
        <section aria-label="Base histórica verificada">
          <h4>Base histórica verificada · revisión {retained.revision}</h4>
          <p>{retained.content.scope.question} · {retained.content.scope.geography}</p>
          <p className="hash-text">SHA-256: {retained.sha256}</p>
          <ul>
            {retained.evidence.filter(value => managed.some(task =>
              task.escalation!.basis.revision === retained.revision &&
              task.escalation!.basis.evidence.some(ref => ref.evidence_id === value.evidence_id),
            )).map(value => (
              <li key={value.evidence_id}>
                {value.source_identity} · versión {value.source_revision}
                <p className="hash-text">{value.sha256}</p>
              </li>
            ))}
          </ul>
        </section>
      ) : null}
    </section>
  );
}
