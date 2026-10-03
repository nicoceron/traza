import { useLayoutEffect, useRef, useState } from "react";
import { Panel } from "./ui";
import { retentionBlockers } from "../document-retention";
import {
  pendingReportRemoval,
  previewReportRetention,
  readReportRemoval,
  recoverReportRemoval,
  resumeReportRemoval,
  retentionReports,
  retireReportFamily,
  retryReportRemoval,
  type ReportCurrent,
  type ReportRemovalStatus,
  type ReportRetentionCandidate,
  type ReportRetentionPlan,
  type ReportRetentionScope,
} from "../report-retention";

export function ReportRetentionPanel({ token, scope, disabled = false }: {
  token: string;
  scope: ReportRetentionScope;
  disabled?: boolean;
}) {
  const [items, setItems] = useState<ReportRetentionCandidate[] | null>(null),
    [next, setNext] = useState<string | null>(null);
  const [plan, setPlan] = useState<ReportRetentionPlan | null>(null),
    [status, setStatus] = useState<ReportRemovalStatus | null>(null);
  const [confirmation, setConfirmation] = useState(""),
    [reason, setReason] = useState(""),
    [message, setMessage] = useState(""),
    [busy, setBusy] = useState(false);
  const marker = () => {
    try {
      return pendingReportRemoval(scope);
    } catch {
      return undefined;
    }
  };
  const [pending, setPending] = useState(marker);
  const epoch = useRef(0), locked = useRef(false);

  useLayoutEffect(() => {
    epoch.current += 1;
    locked.current = false;
    return () => {
      epoch.current += 1;
      locked.current = true;
    };
  }, []);

  async function run(action: (current: ReportCurrent) => Promise<void>) {
    if (locked.current || disabled) return;
    locked.current = true;
    const attempt = epoch.current, current = () => epoch.current === attempt;
    setBusy(true);
    setMessage("");
    setPlan(null);
    setStatus(null);
    setConfirmation("");
    setReason("");
    try {
      await action(current);
    } catch (failure) {
      if (current()) {
        setItems(null);
        setNext(null);
        setMessage(failure instanceof Error
          ? `No se confirmó el estado (${failure.message}). Conserva el recibo original antes de preparar otra operación.`
          : "No se confirmó el estado; consulta el recibo original.");
      }
    } finally {
      if (current()) {
        locked.current = false;
        setBusy(false);
        setPending(marker());
      }
    }
  }

  function load(after?: string) {
    return run(async current => {
      const page = await retentionReports(token, scope, after, current);
      if (current()) {
        setItems(page.items);
        setNext(page.next_cursor);
      }
    });
  }

  async function show(value: Promise<ReportRemovalStatus>, current: ReportCurrent) {
    const receipt = await value;
    if (current()) setStatus(receipt);
  }

  const blocked = busy || disabled;
  return <Panel title="Retención de archivos de informes">
    <p>
      Revisa una familia finita: un informe original y hasta 20 extractos, o un
      extracto individual conservando su original. Se retiran únicamente los cuatro
      archivos administrados de cada informe: entrada JSON, evidencias JSON, HTML
      y PDF. Los registros, hashes, revisiones y citas del caso permanecen. Las
      copias descargadas, temporales de renderizado, respaldos y archivos externos
      no se borran con esta operación.
    </p>
    <p>
      El caso debe estar restringido, con retención vencida y sin conservaciones
      activas. La admisión revoca los enlaces y bloquea permanentemente lectura,
      nuevas ejecuciones y publicación de esos informes; no se cancela al reabrir
      el caso o añadir una conservación posterior. El retiro de los archivos se
      ejecuta y verifica por separado.
    </p>
    <div className="action-row">
      <button disabled={blocked} onClick={() => void load()}>
        Consultar informes del caso
      </button>
      {pending ? <button
        disabled={blocked}
        onClick={() => void run(current =>
          show(recoverReportRemoval(token, scope, current), current)
        )}
      >
        Recuperar recibo de retiro
      </button> : null}
    </div>
    {pending === undefined ? <p role="alert">
      El marcador local no se pudo verificar. No se admite otra operación;
      requiere revisar el recibo original.
    </p> : pending ? <div>
      <p role="status">
        La operación pendiente conserva su clave y huella. Primero recupera su
        recibo. Si no se confirma, puedes reintentar únicamente el mismo comando,
        escribiendo de nuevo su identificador y razón exacta; no se guarda la
        razón en el navegador.
      </p>
      <form onSubmit={event => {
        event.preventDefault();
        const confirmed = confirmation, why = reason;
        void run(current =>
          show(retryReportRemoval(token, scope, confirmed, why, current), current)
        );
      }}>
        <label>
          Identificador original del informe
          <input
            value={confirmation}
            onChange={event => setConfirmation(event.target.value)}
            disabled={blocked}
            required
          />
        </label>
        <label>
          Razón exacta del comando original
          <textarea
            value={reason}
            onChange={event => setReason(event.target.value)}
            disabled={blocked}
            minLength={10}
            maxLength={1000}
            required
          />
        </label>
        <button disabled={
          blocked || confirmation !== pending.reportId || reason.trim().length < 10
        }>
          Reintentar el mismo retiro
        </button>
      </form>
    </div> : null}
    {items?.length === 0 ? <p>
      No hay informes vinculados al caso en esta página.
    </p> : null}
    {items ? <ul>
      {items.map(item => <li key={item.report_id}>
        <code className="hash-text">{item.report_id}</code> · versión {item.report_version} · revisión del caso {item.case_revision} · {item.status}
        {item.removal_sha256 ? <button
          disabled={blocked}
          onClick={() => void run(current =>
            show(readReportRemoval(token, scope, item.removal_sha256!, current), current)
          )}
        >
          Consultar retiro admitido
        </button> : <button
          disabled={blocked || pending !== null}
          onClick={() => void run(async current => {
            const value = await previewReportRetention(token, scope, item.report_id, current);
            if (current()) setPlan(value);
          })}
        >
          Revisar esta familia de archivos
        </button>}
      </li>)}
    </ul> : null}
    {next ? <button disabled={blocked} onClick={() => void load(next)}>
      Siguiente página de informes
    </button> : null}
    {plan ? <div>
      <p>
        {plan.family.length} informes · {plan.artifact_count} archivos · {plan.artifact_bytes} bytes. {plan.parent_preserved
          ? "El informe original permanece fuera de esta eliminación."
          : "La selección incluye los extractos vinculados actualmente."}
      </p>
      <p>
        Retención hasta {plan.retain_until ?? "sin fecha"} · versión de acceso y retención {plan.lifecycle_version} · huella <code className="hash-text">{plan.sha256}</code>
      </p>
      <ul>
        {plan.family.map(member => <li key={member.report_id}>
          <code className="hash-text">{member.report_id}</code> · versión {member.report_version} · revisión del caso {member.case_revision}
          <details>
            <summary>Revisar las huellas exactas</summary>
            <p>
              Informe <code className="hash-text">{member.report_state_sha256}</code> · caso <code className="hash-text">{member.work_sha256}</code>
            </p>
            <ul>
              {member.artifacts.map(a => <li key={a.kind}>
                {a.kind} · {a.object.size_bytes} bytes · <code className="hash-text">{a.artifact_hash.hex_digest}</code>
              </li>)}
            </ul>
          </details>
        </li>)}
      </ul>
      <ul>
        {plan.blockers.map(code => <li key={code}>
          {retentionBlockers[code] ?? code}
        </li>)}
      </ul>
      {!plan.blockers.length ? <form onSubmit={event => {
        event.preventDefault();
        const selected = plan, confirmed = confirmation, why = reason;
        void run(current => show(
          retireReportFamily(token, scope, selected, confirmed, why, current),
          current,
        ));
      }}>
        <label>
          Escribe el identificador del informe seleccionado
          <input
            value={confirmation}
            onChange={event => setConfirmation(event.target.value)}
            disabled={blocked}
            required
          />
        </label>
        <label>
          Razón del retiro de estos archivos
          <textarea
            value={reason}
            onChange={event => setReason(event.target.value)}
            disabled={blocked}
            minLength={10}
            maxLength={1000}
            required
          />
        </label>
        <button disabled={
          blocked ||
          pending !== null ||
          confirmation !== plan.selected_report_id ||
          reason.trim().length < 10
        }>
          Admitir retiro de esta familia
        </button>
      </form> : null}
    </div> : null}
    {status ? <div>
      <p>
        Admisión retenida <code className="hash-text">{status.admission.sha256}</code> · {status.admission.plan.family.length} informes. Estado verificado <code className="hash-text">{status.sha256}</code>.
      </p>
      <p role="status">
        {status.completed
          ? "El almacenamiento confirmó la ausencia de todos los archivos administrados de esta familia."
          : `Retiro pendiente: ${status.outcomes.filter(o => o.outcome !== "failed").length} de ${status.admission.plan.artifact_count} archivos confirmados. No se afirma que todos sus bytes hayan desaparecido.`}
      </p>
      {status.outcomes.some(o => o.outcome === "failed") ? <ul>
        {status.outcomes.filter(o => o.outcome === "failed").map(o =>
          <li key={`${o.report_id}/${o.artifact_kind}`}>
            {o.artifact_kind}: {o.safe_code}. Se conserva el recibo; puede reanudarse.
          </li>
        )}
      </ul> : null}
      <div className="action-row">
        <button
          disabled={blocked}
          onClick={() => void run(current => show(
            readReportRemoval(token, scope, status.admission.sha256, current),
            current,
          ))}
        >
          Actualizar estado del retiro
        </button>
        {!status.completed ? <button
          disabled={blocked}
          onClick={() => void run(current => show(
            resumeReportRemoval(token, scope, status.admission.sha256, current),
            current,
          ))}
        >
          Ejecutar o reanudar retiro admitido
        </button> : null}
      </div>
    </div> : null}
    {message ? <p role="status">{message}</p> : null}
  </Panel>;
}
