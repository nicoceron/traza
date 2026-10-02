import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { listPolicies, readPolicy, type PolicyRevision } from "../policies";
import { mutateWork, type Work } from "../workflows";
import { ErrorState } from "./ui";

export function ApplyPolicyPanel({ work, token, tenant, actor, disabled, onApplied, onBusyChange }: {
  work: Work; token: string; tenant: string; actor: string; disabled: boolean; onApplied: (work: Work) => void; onBusyChange?: (busy: boolean) => void;
}) {
  const [policies, setPolicies] = useState<PolicyRevision[]>([]); const [cursor, setCursor] = useState<string | null>(null);
  const [selectedId, setSelectedId] = useState(""); const [busy, setBusy] = useState(false); const [error, setError] = useState<Error | null>(null);
  const selected = policies.find(policy => policy.policy_id === selectedId);
  const compatible = selected?.content.subject_type === "legal_entity" && selected.content.jurisdiction === work.content.scope.jurisdiction;
  const generation = useRef(0);
  useEffect(() => { onBusyChange?.(busy); }, [busy, onBusyChange]);
  useEffect(() => () => { onBusyChange?.(false); }, [onBusyChange]);
  useLayoutEffect(() => { generation.current += 1; setBusy(false); setError(null); return () => { generation.current += 1; }; }, [work.case_id, work.revision, tenant, actor, token]);
  useEffect(() => {
    let current = true; setSelectedId(""); setPolicies([]); setCursor(null);
    if (work.kind !== "relationship") return;
    void listPolicies(token, tenant, false).then(page => { if (current) { setPolicies(page.items); setCursor(page.next_cursor); } }).catch(failure => { if (current) setError(failure instanceof Error ? failure : new Error("No se pudo cargar la política.")); });
    return () => { current = false; };
  }, [token, tenant, work.case_id, work.kind]);
  if (work.kind !== "relationship") return null;
  return <section className="panel" aria-label="Política publicada del caso"><h3>Política publicada del caso</h3>
    <p>Aplicar una versión conserva su contenido y reabre la revisión. Las nuevas publicaciones no sustituyen la versión de este caso automáticamente.</p>
    <label className="work-field">Política publicada<select value={selectedId} disabled={disabled || busy} onChange={event => { setSelectedId(event.target.value); setError(null); }}><option value="">Selecciona una versión publicada</option>{policies.map(policy => <option key={policy.policy_id} value={policy.policy_id} disabled={policy.content.subject_type !== "legal_entity" || policy.content.jurisdiction !== work.content.scope.jurisdiction}>{policy.content.name} · revisión {policy.revision} · {policy.content.jurisdiction} · {policy.content.subject_type}</option>)}</select></label>
    {cursor ? <button className="button button-secondary" disabled={disabled || busy} onClick={() => { const current = generation.current; setBusy(true); void listPolicies(token, tenant, false, cursor).then(page => { if (current === generation.current) { setPolicies(prior => [...prior, ...page.items]); setCursor(page.next_cursor); } }).catch(failure => { if (current === generation.current) setError(failure instanceof Error ? failure : new Error("No se pudo cargar la siguiente página.")); }).finally(() => { if (current === generation.current) setBusy(false); }); }}>Más políticas publicadas</button> : null}
    {selected ? <><p>Propósito: {selected.content.purpose}</p><ul>{selected.content.checks.map(check => <li key={check.check_id}>{check.label} · {check.requirement === "required" ? "Obligatoria" : check.requirement === "optional" ? "Opcional" : "No aplica"} · {check.freshness_hours} horas · {check.collection === "manual_evidence" ? "Evidencia manual; sin consulta automática" : check.collection === "private_list" ? "Lista privada del cliente (registro del cliente)" : check.source_id} · {check.rationale}</li>)}</ul><p>Revisión independiente obligatoria. La falta de evidencia sigue siendo una brecha; la política no acredita acceso a fuentes.</p></> : null}
    <button className="button button-primary" disabled={disabled || busy || !selected || !compatible} onClick={() => {
      if (disabled || busy || !selected || !compatible) return; const current = generation.current; setBusy(true); setError(null);
      void (async () => {
        const pinned = await readPolicy(token, tenant, selected.policy_id, selected.revision);
        if (current !== generation.current) return;
        if (pinned.sha256 !== selected.sha256) throw new Error("POLICY_SELECTION_MISMATCH");
        const applied = await mutateWork(token, { tenant, actor }, `policy:${work.case_id}`, `/v1/workflows/${work.case_id}/policy`, { expected_revision: work.revision, policy_id: selected.policy_id, policy_revision: selected.revision, policy_sha256: selected.sha256 }, () => current === generation.current);
        if (current === generation.current) onApplied(applied);
      })().catch(failure => { if (current === generation.current) setError(failure instanceof Error ? failure : new Error("No se pudo aplicar la política.")); }).finally(() => { if (current === generation.current) setBusy(false); });
    }}>Aplicar versión y reiniciar revisión</button>
    {error ? <ErrorState error={error} /> : null}
  </section>;
}
