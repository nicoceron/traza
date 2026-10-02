import { useEffect, useState } from "react";
import { batchSchema, repeatRead, watchSchema, type Batch, type RepeatScope, type Watch } from "../repeated-work";
import { readOccurrence, type WatchOccurrence, type WorkSearch } from "../unfinished-work";
import { RepeatedWorkWorkspace } from "./RepeatedWorkWorkspace";
import { Panel } from "./ui";

export async function readRepeatedSelection(token: string, scope: RepeatScope, selection: WorkSearch, current: () => boolean) {
  if (selection.invalid || selection.tenant !== scope.tenant || !selection.batch && !selection.watch) throw new Error("RUN_SCOPE_MISMATCH");
  const value = selection.batch ? await repeatRead(token, scope, `/v1/batches/${selection.batch}`, batchSchema) : await repeatRead(token, scope, `/v1/watches/${selection.watch}`, watchSchema);
  if (!current()) throw new Error("RUN_SCOPE_CHANGED");
  if (selection.batch ? !("batch_id" in value) || value.batch_id !== selection.batch : !("watch_id" in value) || value.watch_id !== selection.watch) throw new Error("RUN_SCOPE_MISMATCH");
  const occurrence = selection.dispatch ? await readOccurrence(token, scope.tenant, selection.watch!, selection.dispatch) : null;
  if (!current()) throw new Error("RUN_SCOPE_CHANGED");
  if (occurrence && (!("watch_id" in value) || occurrence.case_id !== value.case_id)) throw new Error("RUN_SCOPE_MISMATCH");
  return { record: value, occurrence };
}
const states = { pending: "En cola", running: "En ejecución", completed: "Completada", cancelled: "Cancelada", failed: "Fallida" };
export function OccurrenceContent({ value }: { value: WatchOccurrence }) {
  return <Panel title="Ocurrencia programada seleccionada" subtitle="Estado de esta ejecución exacta; la actividad general de la vigilancia se consulta por separado.">
    <p><strong>{states[value.state]}</strong> · intento {value.attempt}</p><p>Ocurrencia: <code>{value.dispatch_id}</code></p>
    <p>Programada: {new Date(value.due_at).toLocaleString("es-CO")} · responsable registrado: {value.owner_id}</p>
    <p>{value.completed_at ? `Terminada: ${new Date(value.completed_at).toLocaleString("es-CO")}` : "Sin cierre registrado"}. Última actualización intermedia no registrada.</p>
    {!value.configuration_current ? <p>La configuración actual cambió desde esta ocurrencia; su estado conservado no se sustituye por la actividad de la vigilancia.</p> : null}
    {value.error_code ? <p>Código de estado: {value.error_code}</p> : null}
    <p>Las acciones de monitoreo de abajo se aplican a la configuración actual. No reanudan esta ocurrencia histórica.</p>
  </Panel>;
}
export function RepeatedSelection({ token, scope, selection, onOpenCase }: { token: string; scope: RepeatScope; selection: WorkSearch; onOpenCase: (caseId: string) => void }) {
  const [attempt, setAttempt] = useState(0);
  const [result, setResult] = useState<{ request: string; value?: { record: Batch | Watch; occurrence: WatchOccurrence | null }; failed?: boolean } | null>(null);
  const request = JSON.stringify([token, scope, selection, attempt]);
  const shown = result?.request === request ? result : null;
  useEffect(() => { let active = true; void readRepeatedSelection(token, scope, selection, () => active).then(value => { if (active) setResult({ request, value }); }).catch(() => { if (active) setResult({ request, failed: true }); }); return () => { active = false; }; }, [request]);
  if (!shown) return <p role="status">Verificando la ejecución seleccionada…</p>;
  if (shown.failed || !shown.value) return <Panel title="Ejecución no disponible" subtitle="No se pudo verificar el registro con tu acceso actual. No se muestra contenido anterior."><button type="button" className="button button-secondary" onClick={() => setAttempt(v => v + 1)}>Reintentar ejecución seleccionada</button></Panel>;
  return <>{shown.value.occurrence ? <OccurrenceContent value={shown.value.occurrence} /> : null}<RepeatedWorkWorkspace key={request} initialRecord={shown.value.record} initialTab={selection.batch ? "batches" : "watches"} onOpenCase={onOpenCase} /></>;
}
