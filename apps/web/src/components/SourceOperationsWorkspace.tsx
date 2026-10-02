import { OperationsRequestError } from "../operations-client";
import { GeoRefreshHistory } from "./GeoRefreshHistory";
import { refreshOutcomeLabel } from "../geo-refresh";
import { useCallback, useEffect, useLayoutEffect, useRef, useState } from "react";
import { Link } from "@tanstack/react-router";
import { actionLabels, readCurrentSource, budgetLabels, capabilityDetail, evidenceLabels, formatBound, originStatusLabel, capabilityPage, decideCapability, gateLabels, gateStateLabels, pendingSourceOperation, reconcileSourceOperation, servingLabels, type CapabilityCommand, type CapabilityDetail, type CapabilityOperations } from "../source-operations";
import { SourceGenerationPanel } from "./SourceGenerationPanel";
import { DirectorySchemaProbePanel } from "./DirectorySchemaProbePanel";
import { Badge, CoverageNotice, EmptyState, LoadingState, Panel } from "./ui";
import { OperationsAccess, OperationsError, formatDate, formatInteger } from "./OperationsCommon";

const gateTone = { passed: "success", attention: "warning", failed: "danger", not_evaluated: "neutral" } as const;
const servingTone = { active: "success", quarantined: "warning", withdrawn: "danger", blocked_by_meaning_review: "danger" } as const;
const allowed: Record<string, CapabilityCommand["action"][]> = { active: ["quarantine", "withdraw"], quarantined: ["withdraw", "restore"], withdrawn: ["restore"], blocked_by_meaning_review: ["quarantine", "withdraw"] };
const labelsById = (items: CapabilityOperations[]) => Object.fromEntries(items.map(item => [item.binding.capability_id, item.binding.label]));

export function Gates({ item }: { item: Pick<CapabilityOperations, "runtime" | "semantic_gate"> }) {
  const gates = [...(item.runtime?.gates ?? []), item.semantic_gate];
  return <ul className="tag-row ops-gates" aria-label="Controles">{gates.map(gate => <li key={gate.gate}><Badge tone={gateTone[gate.state]}>{gateLabels[gate.gate]}: {gateStateLabels[gate.state]}</Badge></li>)}</ul>;
}

export function SourceOperationsWorkspace() {
  return <OperationsAccess permission="source:operate" title="Operación de fuentes" denial="Esta vista es exclusiva de custodios de fuentes de la plataforma. Un administrador de la organización no opera fuentes compartidas.">{session => <OperationsContent key={`${session.tenant}:${session.actor}:${session.token}`} token={session.token} actor={session.actor} tenant={session.tenant} />}</OperationsAccess>;
}

function OperationsContent({ token, actor, tenant }: { token: string; actor: string; tenant: string }) {
  const [detailAttempt, setDetailAttempt] = useState(0);
  const [items, setItems] = useState<CapabilityOperations[]>([]), [indexAvailable, setIndexAvailable] = useState(true), [selected, setSelected] = useState<string | null>(null);
  const [error, setError] = useState<unknown>(null), [loading, setLoading] = useState(true);
  const listEpoch = useRef(0);
  const accessDenied = useCallback((failure: unknown) => { listEpoch.current += 1; setItems([]); setLoading(false); setError(failure); }, []);
  const load = useCallback(async () => { try { await readCurrentSource(listEpoch, () => capabilityPage(token), {
    pending: () => { setItems([]); setLoading(true); setError(null); setIndexAvailable(true); },
    ready: page => { setItems(page.items); setIndexAvailable(page.index_available); setLoading(false); },
    failed: failure => { setError(failure); setLoading(false); },
  }); } catch { /* The current view already contains the error. */ } }, [token]);
  useEffect(() => { void load(); return () => { listEpoch.current += 1; }; }, [load]);
  return <div className="stack">
    <Panel className="ops-panel" title="Capacidades en servicio" subtitle="Cada capacidad agrupa fuentes, límites y contratos derivados del código productor. Una fuente accesible o un control aprobado no promueve nada automáticamente." action={<button className="button button-secondary" disabled={loading} onClick={() => void load()}>Actualizar lista</button>}>
      {!indexAvailable ? <CoverageNotice>El índice operativo no está configurado en este despliegue: se muestran las decisiones y el estado de servicio, pero no las ejecuciones ni los controles.</CoverageNotice> : null}
      {error ? <OperationsError error={error} /> : null}
      {loading && !items.length ? <LoadingState label="Leyendo capacidades y decisiones…" /> : null}
      {items.length ? <div className="table-scroll" role="region" aria-label="Capacidades de servicio" tabIndex={0}><table className="decision-table"><thead><tr><th scope="col">Capacidad</th><th scope="col">Servicio</th><th scope="col">Controles</th><th scope="col">Última ejecución</th><th scope="col"><span className="sr-only">Detalle</span></th></tr></thead><tbody>{items.map(item => <tr key={item.binding.capability_id}><th scope="row">{item.binding.label}<br /><small>{item.binding.description}</small></th><td><Badge tone={servingTone[item.serving.state]}>{servingLabels[item.serving.state]}</Badge>{item.runtime && !item.runtime.configured ? <><br /><small>No configurada en este despliegue</small></> : null}</td><td><Gates item={item} /></td><td>{item.runtime?.geo_refresh ? (item.runtime.geo_refresh.attempts[0] ? `${formatDate(item.runtime.geo_refresh.attempts[0].started_at)} · ${refreshOutcomeLabel(item.runtime.geo_refresh.attempts[0])}` : "Sin intentos registrados") : item.runtime?.runs[0] ? `${formatDate(item.runtime.runs[0].started_at)} · ${item.runtime.runs[0].status === "succeeded" ? "aceptada" : item.runtime.runs[0].status === "running" ? "en curso" : `fallida (${item.runtime.runs[0].code})`}` : item.runtime_error ? "Índice no disponible" : "Sin ejecuciones retenidas"}</td><td><button className="button button-secondary" aria-pressed={selected === item.binding.capability_id} onClick={() => setSelected(item.binding.capability_id)}>Revisar</button></td></tr>)}</tbody></table></div> : loading || error ? null : <EmptyState title="Sin capacidades" detail="No se recibió el registro de capacidades." />}
    </Panel>
    {selected === "company_directory" ? <SourceGenerationPanel key={`${tenant}:${actor}:${token}`} session={{ token, tenant, actor }} /> : null}
    {selected === "company_directory" ? <DirectorySchemaProbePanel key={`probe:${tenant}:${actor}:${token}`} session={{ token, tenant, actor }} onChanged={() => { setDetailAttempt(value => value + 1); void load(); }} /> : null}
    {selected ? <CapabilityPanel key={`${selected}:${detailAttempt}`} token={token} actor={actor} capabilityId={selected} onDenied={accessDenied} indexReady={!loading && !error} labels={labelsById(items)} onChanged={() => void load()} /> : null}
  </div>;
}

function CapabilityPanel({ token, actor, capabilityId, indexReady, labels, onChanged, onDenied }: { token: string; actor: string; capabilityId: string; indexReady: boolean; labels: Record<string, string>; onChanged: () => void; onDenied: (error: unknown) => void }) {
  const [detail, setDetail] = useState<CapabilityDetail | null>(null), [error, setError] = useState<unknown>(null), [busy, setBusy] = useState(false), [message, setMessage] = useState("");
  const [action, setAction] = useState<CapabilityCommand["action"] | "">(""), [reason, setReason] = useState(""), [customer, setCustomer] = useState("");
  const [pending, setPending] = useState(() => pendingSourceOperation(actor));
  const locked = useRef(false), heading = useRef<HTMLHeadingElement>(null);
  const detailEpoch = useRef(0);
  const load = useCallback(() => readCurrentSource(detailEpoch, () => capabilityDetail(token, capabilityId), {
    pending: () => { setDetail(null); setError(null); }, ready: setDetail, failed: failure => { setError(failure); if (failure instanceof OperationsRequestError && [401, 403].includes(failure.status)) onDenied(failure); },
  }), [token, capabilityId, onDenied]);
  useEffect(() => { if (indexReady) void load().then(current => { if (current) heading.current?.focus(); }).catch(() => {}); else { detailEpoch.current += 1; setDetail(null); } return () => { detailEpoch.current += 1; }; }, [load, indexReady]);
  const lifetime = useRef(0);
  useLayoutEffect(() => () => { lifetime.current += 1; }, []);
  async function run(task: (isCurrent: () => boolean) => Promise<void>) { if (locked.current) return; const generation = lifetime.current; const isCurrent = () => lifetime.current === generation; locked.current = true; setBusy(true); setError(null); setMessage(""); try { await task(isCurrent); } catch (failure) { if (isCurrent()) setError(failure); } finally { locked.current = false; if (isCurrent()) { setBusy(false); setPending(pendingSourceOperation(actor)); } } }
  const reload = <button className="button button-secondary" disabled={busy} onClick={() => void run(async isCurrent => { if (await load() && isCurrent()) { onChanged(); setMessage("Detalle actualizado. El borrador de decisión se conserva; revisa el estado antes de enviarlo."); } })}>Actualizar detalle</button>;
  if (!indexReady) return <Panel className="ops-panel" title="Detalle de capacidad"><p>El detalle requiere una lista de capacidades verificada. Actualiza la lista para continuar; el borrador de decisión se conserva.</p></Panel>;
  if (!detail) return <Panel className="ops-panel" title={labels[capabilityId] ?? "Detalle de capacidad"} action={reload}>{error ? <OperationsError error={error} /> : <LoadingState label="Leyendo la capacidad…" />}</Panel>;
  const runtime = detail.runtime, impact = detail.impact, options = allowed[detail.serving.state] ?? [];
  return <Panel className="ops-panel" title={detail.binding.label} subtitle={`${detail.binding.description} Estado: ${servingLabels[detail.serving.state]}.`} action={reload}>
    <h3 ref={heading} tabIndex={-1} className="sr-only">Detalle de {detail.binding.label}</h3>
    {detail.serving.state !== "active" ? <CoverageNotice>{detail.serving.customer_message} Desde {formatDate(detail.serving.since)}.{detail.serving.blocking_contracts.length ? ` Contratos rechazados: ${detail.serving.blocking_contracts.join(", ")}.` : ""}</CoverageNotice> : null}
    <Gates item={detail} />
    <ul>{[...(runtime?.gates ?? []), detail.semantic_gate].map(gate => <li key={gate.gate}><strong>{gateLabels[gate.gate]}</strong>: {gate.detail} <code>{gate.code}</code></li>)}</ul>
    {runtime ? <>
      <h3>Fuentes</h3>
      <div className="table-scroll" role="region" aria-label="Fuentes y versiones del productor" tabIndex={0}><table className="decision-table"><thead><tr><th scope="col">Fuente</th><th scope="col">Uso</th><th scope="col">Versión del productor</th></tr></thead><tbody>{runtime.sources.map(source => <tr key={source.source_identity}><td><code>{source.source_identity}</code></td><td>{source.role}</td><td><code>{source.version ?? "Sin versión"}</code></td></tr>)}</tbody></table></div>
      <h3>Límites de ejecución</h3>
      <ul>{runtime.budgets.map(item => <li key={item.name}>{budgetLabels[item.name] ?? item.name}: {formatBound(item.value, item.unit)}</li>)}</ul>
      {runtime.geo_refresh ? <GeoRefreshHistory value={runtime.geo_refresh} /> : <>
      <h3>Ejecuciones retenidas</h3>
      {runtime.run_store_shared_with.length ? <p className="muted">Historial compartido con {runtime.run_store_shared_with.map(item => labels[item] ?? item).join(", ")}: el registro de la fuente no distingue la capacidad que originó cada lectura.</p> : null}
      {runtime.runs.length ? <div className="table-scroll" role="region" aria-label="Ejecuciones recientes" tabIndex={0}><table className="decision-table"><thead><tr><th scope="col">Inicio</th><th scope="col">Resultado</th><th scope="col">Bytes retenidos</th><th scope="col">Ejecución</th></tr></thead><tbody>{runtime.runs.map(run => <tr key={run.run_id}><td>{formatDate(run.started_at)}</td><td>{run.status === "succeeded" ? "Aceptada" : run.status === "running" ? "En curso" : <>Fallida · <code>{run.code}</code></>}</td><td>{formatInteger(run.retained_bytes)}</td><td><code>{run.run_id}</code></td></tr>)}</tbody></table></div> : <p>Sin ejecuciones retenidas.</p>}
      </>}
      <h3>Contratos de significado</h3>
      {runtime.contracts.length ? <ul>{runtime.contracts.map(contract => <li key={contract.mapping_id}><code>{contract.mapping_id}</code> · {contract.used ? "usado por esta capacidad" : "relacionado por la misma fuente, no usado"} · {originStatusLabel(contract.status)} (<code>{contract.status}</code>) · <Link to="/meaning-review" search={{ mapping: contract.mapping_id }}>Revisar significado</Link></li>)}</ul> : <p>Sin contratos del registro de ontología para estas fuentes.</p>}
      <details><summary>Huella del índice</summary><code>{runtime.index_sha256}</code><p>Observado {formatDate(runtime.observed_at)}. La decisión conserva esta huella y los controles vigentes al decidir.</p></details>
    </> : <OperationsError error={new Error(detail.runtime_error ?? "SOURCE_INDEX_UNAVAILABLE")} />}
    <h3>Impacto en el producto</h3>
    <p>Superficies: {impact.surfaces.join(", ")}. Evidencia producida: {impact.evidence_kinds.length ? impact.evidence_kinds.map(kind => evidenceLabels[kind] ?? kind).join(", ") : "no se guarda como evidencia de caso"}.{impact.watches_depend ? " Los monitoreos activos dependen de esta capacidad." : ""}</p>
    <p>Siguen disponibles: {impact.unaffected_capabilities.map(item => labels[item] ?? item).join(", ")}. Los casos e informes existentes conservan su evidencia original.</p>
    {impact.tenant_work === "visible" ? <p>En tu organización dependen {formatInteger(impact.tenant_cases)} caso(s), {formatInteger(impact.tenant_reports)} informe(s) y {formatInteger(impact.tenant_watches)} monitoreo(s){impact.tenant_counts_capped ? " (conteo parcial: se alcanzó el límite de revisión)" : ""}. Cada organización ve su propio trabajo afectado en Soporte y estado; esta vista no revela trabajo privado de otras organizaciones.</p> : <p className="muted">Tu rol no permite leer casos; el trabajo privado afectado no se muestra aquí. Cada organización lo ve en Soporte y estado.</p>}
    {detail.schema_incidents.length ? <section aria-label="Incidentes de fuente pendientes"><h3>Incidentes pendientes de revisión</h3><p>Estas observaciones detienen esta capacidad. Restablecer verifica de nuevo los esquemas o archivos exactos afectados y rechaza cambios ocurridos durante la verificación.</p><ul>{detail.schema_incidents.map(item => <li key={item.incident.incident_id}><code>{item.incident.first_observation.source_id}</code> · {item.incident.first_observation.producer_version} · detectado {formatDate(item.incident.recorded_at)}<details><summary>Recibo del incidente</summary><code>{item.incident.incident_id}</code>{item.latest_observation.category === "retained_artifact_integrity" ? <><p>Archivo retenido: <code>{item.latest_observation.evidence.artifact}</code> · revisión <code>{item.latest_observation.revision_id}</code></p><p>SHA-256 esperado: <code>{item.latest_observation.evidence.expected_sha256}</code></p><p>SHA-256 observado: <code>{item.latest_observation.evidence.observed_sha256}</code></p><p>La verificación detectó bytes distintos. No es una conclusión sobre cambios de significado en la fuente.</p></> : <><p>Esquema esperado: <code>{item.incident.first_observation.expected_schema_sha256}</code></p><p>Esquema observado: <code>{item.latest_observation.observed_schema_sha256}</code></p></>}</details></li>)}</ul></section> : null}
    <h3>Decisiones registradas</h3>
    {detail.decisions.length ? <ol>{detail.decisions.map(item => <li key={item.revision}>Revisión {item.revision}: {actionLabels[item.action]} · {item.decided_by} ({item.decided_by_tenant}) · {formatDate(item.decided_at)}<p>{item.reason}</p><p className="muted">Mensaje al cliente: {item.customer_message}</p></li>)}</ol> : <p>Sin decisiones humanas registradas; consulta el estado operativo actual.</p>}
    {error ? <OperationsError error={error} /> : null}
    {pending ? <div role="status" className="work-message"><p>Hay una decisión de operación sin confirmar. Recupera su recibo antes de decidir otra vez.</p><button className="button button-secondary" disabled={busy} onClick={() => void run(async isCurrent => { await reconcileSourceOperation(token, actor, isCurrent); if (!isCurrent()) return; await load(); if (!isCurrent()) return; onChanged(); setMessage("Recibo recuperado."); })}>Recuperar recibo</button></div> : null}
    <form onSubmit={event => { event.preventDefault(); if (!action || !options.includes(action)) return; void run(async isCurrent => { const saved = await decideCapability(token, actor, capabilityId, { expected_revision: detail.decisions[0]?.revision ?? null, action, reason, customer_message: customer, ...(action === "restore" && detail.schema_incidents.length > 0 && detail.schema_incident_snapshot_sha256 ? { incident_snapshot_sha256: detail.schema_incident_snapshot_sha256 } : {}) }, isCurrent); if (!isCurrent()) return; setReason(""); setCustomer(""); setAction(""); await load(); if (!isCurrent()) return; onChanged(); setMessage(`Decisión registrada: revisión ${saved.revision} · ${actionLabels[saved.action]}.`); }); }}><fieldset className="work-fieldset work-form-grid" disabled={busy || Boolean(pending)}>
      <legend>Registrar una decisión de operación</legend>
      <label>Acción<select required value={action} onChange={event => setAction(event.target.value as CapabilityCommand["action"])}><option value="">Selecciona una acción</option>{options.map(item => <option key={item} value={item}>{actionLabels[item]}</option>)}</select></label>
      <label className="work-wide">Razón interna (obligatoria)<textarea required minLength={10} maxLength={2000} value={reason} onChange={event => setReason(event.target.value)} /></label>
      <label className="work-wide">Mensaje para clientes, sin detalles internos<textarea required minLength={10} maxLength={300} value={customer} onChange={event => setCustomer(event.target.value)} /></label>
      <p className="work-wide muted">La cuarentena y el retiro detienen de inmediato nuevas consultas, lotes y monitoreos de esta capacidad en todas las organizaciones. Restablecer exige evidencia actual sin fallas de esquema ni de significado.</p>
      <button className="button button-primary" type="submit" disabled={!action || !options.includes(action)}>Registrar decisión</button>
    </fieldset></form>
    {message ? <p role="status">{message}</p> : null}
  </Panel>;
}
