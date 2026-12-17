import { ManualUN } from "./SourceCredits";
import { useEffect, useRef, useState } from "react";
import { executeScreening, pendingScreening, prepareScreening, reconcileScreening, type ScreeningPreview, type ScreeningResult } from "../screening";
import { outcomeLabels } from "../usage";
import type { Work } from "../workflows";
import { UsageAdmission } from "./BatchAdmission";

const sourceLabels: Record<string, string> = { OFAC_SDN: "OFAC SDN", UN_SECURITY_COUNCIL: "Consejo de Seguridad de la ONU" };
const messages: Record<string, string> = {
  SCREENING_ADMISSION_REQUIRED: "Vuelve a consultar las cuotas de esta revisión antes de iniciar. La consulta previa caduca al minuto.",
  SCREENING_RECONCILE_REQUIRED: "Recupera el recibo pendiente antes de iniciar una verificación distinta.",
  SCREENING_OPERATION_NOT_FOUND: "Todavía no hay un recibo confirmado. Se conserva la clave; puedes consultar de nuevo o reenviar la misma solicitud.",
  WORK_POLICY_NO_AUTOMATIC_CHECKS: "La política de esta revisión no selecciona verificaciones automáticas.",
  WORK_POLICY_SOURCE_SCOPE_INVALID: "La política selecciona fuentes que esta verificación no admite.",
  WORK_POLICY_MULTIPLE: "La revisión contiene más de una política; no se puede determinar qué fuentes consultar.",
  WORK_POLICY_NOT_PUBLISHED: "La política de esta revisión debe estar publicada antes de consultar sus fuentes.",
  VERSION_CONFLICT: "El caso cambió antes de iniciar. Abre su revisión actual y vuelve a consultar las cuotas.",
  WORK_RECONCILE_PENDING_OPERATION: "Reconciliar el guardado pendiente es obligatorio antes de consultar fuentes.",
  PERMISSION_DENIED: "Tu sesión no tiene permiso para esta operación.",
};

export function ScreeningPanel({ work, token, tenant, actor, disabled, onApplied, onLocked }: {
  work: Work; token: string; tenant: string; actor: string; disabled: boolean;
  onApplied: (work: Work) => void; onLocked: (locked: boolean) => void;
}) {
  const scope = { tenant, actor, caseId: work.case_id };
  const [preview, setPreview] = useState<ScreeningPreview | null>(null);
  const [result, setResult] = useState<ScreeningResult | null>(null);
  const [busy, setBusy] = useState(false);
  const [pending, setPending] = useState(false);
  const [error, setError] = useState("");
  const locked = useRef<symbol | null>(null), mounted = useRef(true);
  const scopeId = JSON.stringify([tenant, actor, token, work.case_id, work.revision, work.sha256]);
  const liveScope = useRef(scopeId); liveScope.current = scopeId;
  useEffect(() => { mounted.current = true; return () => { mounted.current = false; }; }, []);
  useEffect(() => {
    setPreview(null); setResult(null); setError(""); setBusy(false); locked.current = null;
    try { setPending(Boolean(pendingScreening(scope))); }
    catch { setPending(true); setError("No se puede verificar el recibo pendiente en este navegador."); }
  }, [tenant, actor, token, work.case_id]);
  useEffect(() => { setPreview(null); }, [work.revision, work.sha256]);
  useEffect(() => { onLocked(busy || pending); }, [busy, pending, onLocked]);
  useEffect(() => () => { onLocked(false); }, [onLocked]);

  async function run(action: (isCurrent: () => boolean) => Promise<void>) {
    if (locked.current || disabled) return;
    const command = Symbol("screening");
    locked.current = command; setBusy(true); setError("");
    const isCurrent = () => mounted.current && liveScope.current === scopeId;
    try { await action(isCurrent); }
    catch (failure) {
      if (isCurrent()) {
        const code = failure instanceof Error ? failure.message : "SCREENING_REQUEST_FAILED";
        setError(messages[code] ?? (/^[A-Z_0-9]+$/.test(code) ? `No se confirmó la verificación (${code}). Conserva la clave y recupera el recibo pendiente.` : "No se confirmó la respuesta. Conserva la clave y recupera el recibo antes de iniciar otra verificación."));
      }
    } finally {
      if (locked.current === command) locked.current = null;
      if (mounted.current && liveScope.current === scopeId) {
        setBusy(false);
        try { setPending(Boolean(pendingScreening(scope))); }
        catch { setPending(true); setError("No se puede verificar el recibo pendiente en este navegador."); }
      }
    }
  }
  function accept(value: ScreeningResult) {
    setResult(value); setPreview(null); setPending(value.operation.state === "running");
    // Release the UI lock before the parent displays the verified new revision.
    setBusy(false);
    if (value.work) onApplied(value.work);
  }
  return <section className="panel stack" aria-label="Verificación individual y consumo">
    <h3>Verificar las fuentes de esta revisión</h3>
    <ManualUN />
    <p>Una verificación completa y aceptada consume como máximo una unidad lógica. La reutilización, el resultado parcial, el fallo, la cancelación, la interrupción y el rechazo consumen cero unidades. Los intentos iniciados tienen una cuota independiente.</p>
    <p>Una consulta sin coincidencias no acredita identidad, ausencia de riesgo ni aprobación de la relación.</p>
    {pending ? <div role="status"><p>Hay una verificación pendiente de confirmar. La clave se conserva; recuperar o reenviar usa la misma operación.</p>
      <div className="action-row"><button className="button button-secondary" disabled={disabled || busy} onClick={() => void run(async current => { const value = await reconcileScreening(token, scope, current); if (current()) accept(value); })}>Recuperar estado y recibo</button>
        <button className="button button-secondary" disabled={disabled || busy} onClick={() => void run(async current => { const value = await executeScreening(token, scope, work, null, current); if (current()) accept(value); })}>Reenviar la misma solicitud</button>
        <button className="button button-secondary" disabled={disabled || busy} onClick={() => void run(async current => { const value = await reconcileScreening(token, scope, current, "cancel"); if (current()) accept(value); })}>Cancelar la operación pendiente</button></div>
      <p>Cancelar confirma el estado guardado e impide aceptar una respuesta tardía; no garantiza detener una consulta ya enviada a la fuente.</p></div> : <button className="button button-secondary" disabled={disabled || busy} onClick={() => void run(async current => { const value = await prepareScreening(token, scope, work, current); if (current()) setPreview(value); })}>Revisar fuentes y cuotas antes de consultar</button>}
    {preview && preview.sha256 === work.sha256 ? <>
      <p>Revisión {preview.revision}. Fuentes seleccionadas: {preview.sources.map(id => sourceLabels[id] ?? id).join(" · ")}. Como máximo {preview.sources.length} verificaciones de fuente requieren datos nuevos. Este contador no mide intentos HTTP ni costos del proveedor.</p>
      <UsageAdmission value={preview.admission} kind="screening" />
      <button className="button button-primary" disabled={disabled || busy || pending || !preview.admission.admitted} onClick={() => void run(async current => { const value = await executeScreening(token, scope, work, preview, current); if (current()) accept(value); })}>{result ? "Iniciar una nueva verificación" : "Consultar las fuentes seleccionadas"}</button>
    </> : null}
    {busy ? <p role="status">Comprobando cuotas, fuentes o recibo de la operación…</p> : null}
    {result ? <ScreeningOutcome result={result} /> : null}
    {error ? <p role="alert" className="work-error">{error}</p> : null}
  </section>;
}

export function ScreeningOutcome({ result }: { result: ScreeningResult }) {
  return <div role="status"><p><strong>{result.operation.state === "running" ? result.operation.lease_expired ? "Pendiente con plazo vencido: recupera para registrar la interrupción" : "Pendiente: todavía no hay un resultado confirmado" : outcomeLabels[result.operation.state]}</strong>{result.work ? ` · revisión ${result.work.revision} guardada y verificada.` : "."}</p>
      {result.operation.usage ? <><p>Unidades: {result.operation.usage.units}. Verificaciones con datos nuevos: {result.operation.usage.source_calls ?? "desconocidas"}. Traza: <code>{result.operation.usage.trace_id}</code>.</p>{result.operation.usage.refusal ? <p role="alert">Cuota insuficiente. Límite {result.operation.usage.refusal.limit}; consumidas {result.operation.usage.refusal.consumed}; reservadas {result.operation.usage.refusal.reserved}; requeridas {result.operation.usage.refusal.required}.</p> : null}{result.operation.usage.error_code ? <p>Código del recibo: <code>{result.operation.usage.error_code}</code>.</p> : null}</> : null}
      <p>Revisa la evidencia por fuente y sus límites antes de decidir. Una nueva consulta requiere otra acción explícita.</p></div>;
}
