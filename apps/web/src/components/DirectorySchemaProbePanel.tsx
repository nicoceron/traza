import { useEffect, useRef, useState } from "react";
import { pendingDirectoryProbe, recoverDirectoryProbe, startDirectoryProbe, type DirectoryProbe, type ProbeSession } from "../directory-schema-probe";
import { OperationsError, formatDate } from "./OperationsCommon";
import { Panel } from "./ui";

export function DirectorySchemaProbePanel({ session, onChanged }: { session: ProbeSession; onChanged: () => void }) {
  const alive = useRef(true), locked = useRef(false);
  const [pending, setPending] = useState(() => pendingDirectoryProbe(session)), [receipt, setReceipt] = useState<DirectoryProbe | null>(null), [error, setError] = useState<unknown>(null), [busy, setBusy] = useState(false);
  useEffect(() => { alive.current = true; return () => { alive.current = false; }; }, []);
  async function run(kind: "new" | "recover" | "retry") {
    if (!alive.current || locked.current) return;
    locked.current = true; setBusy(true); setError(null); setReceipt(null);
    try { const result = await (kind === "new" ? startDirectoryProbe(session, () => alive.current) : recoverDirectoryProbe(session, () => alive.current, kind === "retry")); if (alive.current) { setReceipt(result); onChanged(); } }
    catch (failure) { if (alive.current) setError(failure); }
    finally { locked.current = false; if (alive.current) { setBusy(false); setPending(pendingDirectoryProbe(session)); } }
  }
  const result = receipt?.result;
  return <Panel className="ops-panel" title="Verificar esquema del directorio" subtitle="Verificación manual del esquema de Supersociedades (6cat-2gcs). El trabajo automático de actualización conserva su aislamiento y todavía no publica estos incidentes.">
    <p>Una solicitud de metadatos, hasta 2 MB y 45 segundos. Solo una verificación activa; mínimo 60 segundos entre admisiones y máximo 20 por hora para la plataforma. No se descargan filas de empresas.</p>
    <p>Un cambio confirmado del esquema cierra el directorio. Una verificación correcta no restablece, aprueba derechos, adopta datos ni sustituye la decisión del custodio.</p>
    {error ? <OperationsError error={error} /> : null}
    {pending ? <div role="status"><p>Hay una verificación sin confirmar. Recupera el mismo recibo; repetir esta operación no vuelve a consultar la fuente.</p><div className="action-row"><button className="button button-secondary" disabled={busy} onClick={() => void run("recover")}>Recuperar verificación</button><button className="button button-secondary" disabled={busy} onClick={() => void run("retry")}>Reintentar la misma operación</button></div></div> : <button className="button button-secondary" disabled={busy} onClick={() => void run("new")}>{receipt ? "Iniciar otra verificación" : "Verificar el esquema actual"}</button>}
    {busy ? <p role="status">Verificando el recibo de la operación…</p> : null}
    {receipt ? <section aria-label="Recibo de verificación de esquema"><p role="status">{!result ? receipt.lease_expired ? "Interrumpida sin resultado confirmado; recupera el recibo para cerrar el intento." : "Verificación en curso; conserva esta operación." : result.state === "verified" ? "Esquema verificado en este intento. El estado de servicio no cambia." : result.state === "drift" ? "Cambio de esquema confirmado: el directorio permanece en cuarentena." : result.state === "interrupted" ? "Intento interrumpido, sin verificación completa." : "No se pudo verificar el esquema; no equivale a ausencia de cambios."}</p><p>Admitida {formatDate(receipt.admission.admitted_at)}{result ? ` · finalizada ${formatDate(result.completed_at)}` : ""}.</p>{result?.error_code ? <code>{result.error_code}</code> : null}<details><summary>Huella del recibo</summary><code>{result?.sha256 ?? receipt.admission.sha256}</code>{result?.proof ? <p>Respuesta: <code>{result.proof.response_sha256}</code></p> : null}</details></section> : null}
  </Panel>;
}
