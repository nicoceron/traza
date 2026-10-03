import { useLayoutEffect, useRef, useState } from "react";
import {
  renewalOutcomes,
  renewalReasons,
  type RenewalPreview,
  type RenewalReview,
} from "../renewal-review-schema";
import { contractSelections, previewRenewal, renewalRequest, saveRenewal } from "../renewal-reviews";
import { workPending, type Work } from "../workflows";
import { SourceImpactNotice, useWorkflowSourceImpact } from "./WorkflowSourceImpact";
import { WorkField } from "./WorkFields";
import { Panel } from "./ui";

type Props = {
  work: Work;
  token: string;
  tenant: string;
  actor: string;
  disabled?: boolean;
  onSaved?: ((work: Work) => void) | undefined;
  onBusyChange?: ((busy: boolean) => void) | undefined;
};

const errors: Record<string, string> = {
  VERSION_CONFLICT: "El caso cambió. Abre su revisión actual antes de volver a consultar.",
  RENEWAL_WORK_CHANGED: "La revisión seleccionada cambió. Recarga el caso.",
  RENEWAL_IDENTITY_UNRESOLVED: "No se pudo vincular inequívocamente el contrato seleccionado.",
  BUYER_CONTRACT_IDENTITY_UNRESOLVED: "La fuente no devolvió un único contrato con la misma identidad y comprador.",
  BUYER_SOURCE_CHANGED: "La publicación cambió durante la consulta. No se aceptó una hipótesis nueva.",
  WORK_RECONCILE_PENDING_OPERATION: "Hay un guardado pendiente. Usa Reconciliar guardado antes de una nueva consulta.",
};

/** All dates below are source literals or declared calendar dates, without a timezone conversion. */
export function RenewalProofView({ preview }: { preview: RenewalPreview }) {
  const { proof, request, evaluation } = preview;
  return (
    <section className="work-supplier" aria-label="Hipótesis y publicación consultada">
      <h3>{renewalOutcomes[evaluation.outcome]}</h3>
      <p>{renewalReasons[evaluation.reason]}</p>
      <dl>
        <div><dt>Contrato</dt><dd>{proof.row.record_id}</dd></div>
        <div><dt>Comprador publicado</dt><dd>{proof.row.buyer_name} · {proof.row.buyer_identifier}</dd></div>
        <div><dt>Estado literal, sin interpretación</dt><dd>{proof.row.source_status || "Sin dato"}</dd></div>
        <div><dt>Firma publicada</dt><dd>{proof.row.reference_date || "Sin dato"}</dd></div>
        <div><dt>Fin publicado</dt><dd>{proof.row.end_date || "Sin dato"}</dd></div>
        <div><dt>Supuestos del usuario</dt><dd>{request.planning_date} · horizonte de {request.horizon_days} días</dd></div>
        <div><dt>Días entre planificación y fin</dt><dd>{evaluation.days_to_published_end ?? "No calculable"}</dd></div>
      </dl>
      <p>Publicación consultada el {proof.responses[1]!.retrieved_at}. Revisión exportada {proof.source_revision}.</p>
      <p>No establece una oferta abierta, vigencia contractual ni renovación anunciada.</p>
      <ul>{preview.limitations.map(limit => <li key={limit}>{limit}</li>)}</ul>
      <details>
        <summary>Procedencia exacta de esta consulta</summary>
        <p>Fila {proof.row.source_row_id} · actualización publicada {proof.source_updated_at}.</p>
        <p>La actualización de la fila y la revisión exportada no son versiones de las modificaciones del contrato.</p>
        <p className="work-json">Prueba {proof.proof_id}</p>
        <p className="work-json">Fila SHA-256 {proof.row_sha256}</p>
        <p className="work-json">Consulta SHA-256 {proof.query_sha256}</p>
        <p className="work-json">Esquema SHA-256 {proof.schema_sha256}</p>
        {proof.responses.map((response, index) => (
          <p className="work-json" key={index}>
            {index === 1 ? "Proyección del contrato" : "Metadatos de la publicación"}: {response.body_sha256} · {response.size_bytes} bytes
          </p>
        ))}
      </details>
    </section>
  );
}

function SavedReview({ review }: { review: RenewalReview }) {
  return (
    <details className="work-supplier">
      <summary>Hipótesis conservada · contrato {review.preview.proof.identity.record_id} · {review.recorded_at}</summary>
      <p>Resultado histórico del actor {review.preview.principal_id}. No se ha consultado de nuevo por abrir esta revisión.</p>
      <RenewalProofView preview={review.preview} />
      <p>Razón del analista: {review.rationale}</p>
      <p className="work-json">Registro SHA-256 {review.sha256}</p>
    </details>
  );
}

/** The parent keys this owner by the full session and exact work revision. */
export function RenewalReviewPanel(props: Props) {
  const { work, token, tenant, actor, disabled = false, onSaved, onBusyChange } = props;
  const choices = contractSelections(work);
  const source = useWorkflowSourceImpact(token, work);
  const [selection, setSelection] = useState("");
  const [planningDate, setPlanningDate] = useState("");
  const [horizon, setHorizon] = useState("");
  const [rationale, setRationale] = useState("");
  const [preview, setPreview] = useState<RenewalPreview | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [withheld, setWithheld] = useState(false);
  const epoch = useRef(0);
  const alive = useRef(false);
  const locked = useRef(false);
  const scope = { tenant, actor };
  const pending = workPending(scope) !== null;
  const available = source.state.status === "ready"
    && source.state.value.capabilities.some(item => item.capability_id === "buyer_discovery"
      && item.serving_state === "active");

  useLayoutEffect(() => {
    alive.current = true;
    locked.current = false;
    return () => {
      alive.current = false;
      locked.current = true;
      epoch.current += 1;
    };
  }, []);

  function edit(change: () => void) {
    epoch.current += 1;
    setPreview(null);
    setError("");
    change();
  }

  async function run(action: (current: () => boolean) => Promise<void>) {
    if (disabled || locked.current || pending || !onSaved) return;
    const ticket = ++epoch.current;
    const current = () => alive.current && ticket === epoch.current;
    locked.current = true;
    setBusy(true);
    setError("");
    setPreview(null);
    setWithheld(true);
    onBusyChange?.(true);
    try {
      await action(current);
    } catch (failure) {
      if (current()) {
        const code = failure instanceof Error ? failure.message : "RENEWAL_REVIEW_FAILED";
        setError(errors[code] ?? `No se pudo verificar la hipótesis. ${code}`);
      }
    } finally {
      if (current()) {
        locked.current = false;
        setBusy(false);
        onBusyChange?.(false);
      }
    }
  }

  function consult() {
    void run(async current => {
      const choice = choices.find(item => JSON.stringify([item.evidence.evidence_id, item.row.observation_id]) === selection);
      if (!choice || !/^[1-9][0-9]{0,3}$/.test(horizon)) throw new Error("RENEWAL_SELECTION_INVALID");
      const request = renewalRequest(work, choice.evidence.evidence_id, choice.row.observation_id, planningDate, Number(horizon));
      const result = await previewRenewal(token, scope, work, request, current);
      if (current()) {
        setPreview(result);
        setWithheld(false);
        source.retry();
      }
    });
  }

  function save() {
    const reviewed = preview;
    if (!reviewed) return;
    void run(async current => {
      const saved = await saveRenewal(token, scope, work, reviewed, rationale, current);
      if (current()) {
        // Accepting the revision remounts this owner. Release the parent lock
        // first; cleanup may invalidate current() before run's finally executes.
        onBusyChange?.(false);
        if (current()) onSaved?.(saved);
      }
    });
  }

  return (
    <Panel title="Revisión de posible renovación" subtitle="Hipótesis de planificación para contratos seleccionados; no es una licitación anunciada.">
      <SourceImpactNotice state={source.state} revision={work.revision} retry={source.retry} />
      {withheld ? <p role="status">La consulta anterior no se presenta como comprobación actual. Un guardado incierto conserva su operación para recuperación.</p> : null}
      {available && !withheld ? (work.content.renewal_reviews ?? []).map(review => (
        <SavedReview key={review.sha256} review={review} />
      )) : null}
      {!choices.length ? <p>Esta revisión no contiene un contrato de compras públicas seleccionado con identidad verificable. Planes y procesos no entran en esta regla.</p> : null}
      {onSaved && choices.length ? (
        <>
          <fieldset className="work-fieldset" disabled={disabled || busy || pending || !available}>
            <label className="work-field">
              Contrato conservado
              <select value={selection} onChange={event => edit(() => setSelection(event.target.value))}>
                <option value="">Selecciona un contrato</option>
                {choices.map(choice => {
                  const key = JSON.stringify([choice.evidence.evidence_id, choice.row.observation_id]);
                  return <option key={key} value={key}>{choice.row.record_id} · {choice.row.buyer_name}</option>;
                })}
              </select>
            </label>
            <WorkField label="Fecha de planificación declarada" type="date" value={planningDate} onChange={value => edit(() => setPlanningDate(value))} />
            <WorkField label="Horizonte declarado en días (1–3660)" type="number" value={horizon} onChange={value => edit(() => setHorizon(value))} />
            <p>Estos valores son supuestos tuyos. La comparación usa días de calendario; no determina un plazo legal.</p>
            <button type="button" className="button button-secondary" disabled={!selection || !planningDate || !horizon} onClick={consult}>
              Consultar de nuevo este contrato
            </button>
            <p>Cada consulta explícita realiza una lectura acotada de la fuente, sujeta a disponibilidad y presupuesto compartido. No reutiliza una consulta antigua como nueva.</p>
            {preview && available ? (
              <>
                <RenewalProofView preview={preview} />
                <WorkField label="Razón para conservar esta revisión" multiline value={rationale} onChange={setRationale} />
                <button type="button" className="button button-primary" disabled={!rationale.trim()} onClick={save}>
                  Conservar hipótesis en una nueva revisión
                </button>
                <p>Guardar mantiene la fecha de consulta mostrada; no vuelve a consultar la fuente.</p>
              </>
            ) : null}
          </fieldset>
          {pending ? <p role="status">Usa Reconciliar guardado en este caso para recuperar la operación original. No se inicia otra consulta mientras siga pendiente.</p> : null}
        </>
      ) : null}
      {busy ? <p role="status">Comprobando la operación seleccionada…</p> : null}
      {error ? <p role="alert">{error}</p> : null}
    </Panel>
  );
}
