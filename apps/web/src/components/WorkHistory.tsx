import { reopenedLabels, type WorkHistoryItem } from "../workflows";

/** Reopening and routing recorded by one retained revision against the one before it. */
export function HistoryDetail({ item }: { item: WorkHistoryItem }) {
  if (!item.owner_changes.length && !item.reopened_reason) return null;
  return <ul className="work-history-detail">
    {item.reopened_reason ? <li>Revisión reabierta: {reopenedLabels[item.reopened_reason] ?? `motivo ${item.reopened_reason}`}</li> : null}
    {item.owner_changes.map(change => <li key={`${change.scope}:${change.task_id ?? ""}`}>{change.scope === "case" ? "Responsable del caso" : `Responsable de la tarea ${change.task_id}`}: {change.before} → {change.after} · cambio registrado por {item.updated_by}</li>)}
  </ul>;
}
