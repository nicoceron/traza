import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { capabilityLabels } from "../source-capabilities";
import { decideMeaning, decisionStateLabels, originStatusLabel, facetLabels, meaningDetail, meaningPage, pendingSourceOperation, reconcileSourceOperation, servingLabels, type Facet, type MeaningDetail, type MeaningReview } from "../source-operations";
import { Badge, CoverageNotice, EmptyState, LoadingState, Panel } from "./ui";
import { OperationsAccess, OperationsError, formatDate, formatInteger } from "./OperationsCommon";

const stateTone = { undecided: "neutral", approved: "success", rejected: "danger", stale: "warning" } as const;
const kindLabels = { projection_mapping: "Proyección del producto", source_extension: "Extensión de fuente", source_semantic_contract: "Contrato semántico de fuente" } as const;
const facets = Object.keys(facetLabels) as Facet[];

function safeUrl(value: string | null) { if (!value) return null; try { const url = new URL(value); return url.protocol === "https:" && !url.username && !url.password ? url.toString() : null; } catch { return null; } }

export function MeaningReviewWorkspace({ mapping }: { mapping?: string | undefined }) {
  return <OperationsAccess permission="semantics:review" title="Revisión de significado" denial="Esta revisión es exclusiva de custodios de fuentes. Aprobar un significado nunca habilita por sí solo un flujo de cliente.">{session => <MeaningContent key={`${session.tenant}:${session.actor}:${session.token}`} token={session.token} actor={session.actor} initial={mapping} />}</OperationsAccess>;
}

function MeaningContent({ token, actor, initial }: { token: string; actor: string; initial?: string | undefined }) {
  const [items, setItems] = useState<MeaningReview[]>([]), [error, setError] = useState<unknown>(null), [loading, setLoading] = useState(true), [version, setVersion] = useState("");
  const [query, setQuery] = useState(""), [state, setState] = useState("all"), [used, setUsed] = useState("all"), [selected, setSelected] = useState<string | null>(initial ?? null);
  const load = useCallback(async () => { setLoading(true); setError(null); try { const page = await meaningPage(token); setItems(page.items); setVersion(page.ontology_version); } catch (failure) { setError(failure); } finally { setLoading(false); } }, [token]);
  useEffect(() => { void load(); }, [load]);
  const visible = useMemo(() => items.filter(item => (state === "all" || item.decision_state === state) && (used === "all" || (used === "used") === item.contract.used_by.length > 0) && `${item.contract.mapping_id} ${item.contract.source_identity}`.toLowerCase().includes(query.trim().toLowerCase())), [items, state, used, query]);
  return <div className="stack">
    <Panel className="ops-panel" title="Contratos de significado" subtitle="Unidad, granularidad, universo, correspondencias, partición y base temporal de cada contrato del registro verificado. Una muestra nunca aprueba una fuente completa.">
      <form className="work-form-grid" onSubmit={event => event.preventDefault()}>
        <label>Buscar contrato o fuente<input value={query} maxLength={160} onChange={event => setQuery(event.target.value)} /></label>
        <label>Decisión<select value={state} onChange={event => setState(event.target.value)}><option value="all">Todas</option>{Object.entries(decisionStateLabels).map(([key, label]) => <option key={key} value={key}>{label}</option>)}</select></label>
        <label>Uso en el producto<select value={used} onChange={event => setUsed(event.target.value)}><option value="all">Todos</option><option value="used">Usados por una capacidad</option><option value="unused">Sin capacidad que los use</option></select></label>
      </form>
      {error ? <OperationsError error={error} /> : null}
      {loading && !items.length ? <LoadingState label="Leyendo el registro de significado…" /> : null}
      {items.length ? <><p>{visible.length} de {items.length} contratos · registro <code>{version.slice(0, 12)}</code></p>
        <div className="table-scroll" role="region" aria-label="Contratos de significado" tabIndex={0}><table className="decision-table"><thead><tr><th scope="col">Contrato</th><th scope="col">Tipo y estado de origen</th><th scope="col">Usado por</th><th scope="col">Decisión</th><th scope="col"><span className="sr-only">Revisar</span></th></tr></thead><tbody>{visible.map(item => <tr key={item.contract.mapping_id}><th scope="row"><code>{item.contract.mapping_id}</code><br /><small>{item.contract.source_identity}</small></th><td>{kindLabels[item.contract.kind]}<br /><small>{originStatusLabel(item.contract.status)} · <code>{item.contract.status}</code></small></td><td>{item.contract.used_by.map(id => capabilityLabels[id] ?? id).join(", ") || "Ninguna"}</td><td><Badge tone={stateTone[item.decision_state]}>{decisionStateLabels[item.decision_state]}</Badge></td><td><button className="button button-secondary" aria-pressed={selected === item.contract.mapping_id} onClick={() => setSelected(item.contract.mapping_id)}>Revisar</button></td></tr>)}</tbody></table></div></> : loading || error ? null : <EmptyState title="Sin contratos" detail="El registro de ontología no contiene contratos." />}
    </Panel>
    {selected ? <ContractPanel key={selected} token={token} actor={actor} mapping={selected} onDecided={() => void load()} /> : null}
  </div>;
}

function List({ title, values }: { title: string; values: string[] }) {
  return <div><h4>{title}</h4>{values.length ? <ul>{values.map(value => <li key={value}>{value}</li>)}</ul> : <p className="muted">Sin evidencia declarada en el contrato; no se infiere.</p>}</div>;
}

function ContractPanel({ token, actor, mapping, onDecided }: { token: string; actor: string; mapping: string; onDecided: () => void }) {
  const [detail, setDetail] = useState<MeaningDetail | null>(null), [error, setError] = useState<unknown>(null), [busy, setBusy] = useState(false), [message, setMessage] = useState("");
  const [decision, setDecision] = useState<"approve" | "reject" | "">(""), [checked, setChecked] = useState<Facet[]>([]), [rationale, setRationale] = useState("");
  const [pending, setPending] = useState(() => pendingSourceOperation(actor));
  const locked = useRef(false), heading = useRef<HTMLHeadingElement>(null);
  const load = useCallback(async () => { setDetail(await meaningDetail(token, mapping)); }, [token, mapping]);
  useEffect(() => { void load().then(() => heading.current?.focus()).catch(setError); }, [load]);
  const lifetime = useRef(0);
  useLayoutEffect(() => () => { lifetime.current += 1; }, []);
  async function run(task: (isCurrent: () => boolean) => Promise<void>) { if (locked.current) return; const generation = lifetime.current; const isCurrent = () => lifetime.current === generation; locked.current = true; setBusy(true); setError(null); setMessage(""); try { await task(isCurrent); } catch (failure) { if (isCurrent()) setError(failure); } finally { locked.current = false; if (isCurrent()) { setBusy(false); setPending(pendingSourceOperation(actor)); } } }
  if (!detail) return error ? <OperationsError error={error} /> : <LoadingState label="Leyendo el contrato…" />;
  const { contract, impact } = detail, view = contract.facets;
  return <Panel className="ops-panel" title={contract.mapping_id} subtitle={`${kindLabels[contract.kind]} · ${originStatusLabel(contract.status)} · ${contract.source_identity} · ${decisionStateLabels[detail.decision_state]}`}>
    <h3 ref={heading} tabIndex={-1} className="sr-only">Revisión de {contract.mapping_id}</h3>
    {detail.decision_state === "stale" ? <CoverageNotice>El contenido cambió desde la última decisión. {detail.decision?.decision === "reject" ? "El rechazo sigue bloqueando las capacidades que lo usan hasta aprobar el contenido actual." : "Revisa de nuevo el contenido actual."}</CoverageNotice> : null}
    <h4>Granularidad</h4><p>{view.grain ?? "No declarada; no se infiere."}</p>
    <h4>Unidades y campos</h4>
    {view.units.length ? <div className="table-scroll" role="region" aria-label="Unidades interpretadas" tabIndex={0}><table className="decision-table"><thead><tr><th scope="col">Campo fuente</th><th scope="col">Interpretación</th><th scope="col">Unidad</th></tr></thead><tbody>{view.units.map(item => <tr key={`${item.field}:${item.target}`}><td><code>{item.field}</code></td><td>{item.target}</td><td>{item.unit ?? "Sin unidad declarada"}</td></tr>)}</tbody></table></div> : <p className="muted">Sin campos declarados.</p>}
    <List title="Universo" values={view.universe} /><List title="Correspondencias y cruces" values={view.crosswalk} /><List title="Partición" values={view.partition} /><List title="Base temporal" values={view.time_basis} />
    <h4>Evidencia citada</h4>
    {view.evidence.length ? <ul>{view.evidence.map(item => <li key={`${item.label}:${item.url}`}>{safeUrl(item.url) ? <a href={safeUrl(item.url)!} target="_blank" rel="noreferrer">{item.label}</a> : item.label}{item.sha256 ? <> · <code>{item.sha256.slice(0, 16)}</code></> : null}</li>)}</ul> : <p className="muted">El contrato no cita documentos.</p>}
    {view.warnings.length ? <details><summary>{view.warnings.length} advertencias y límites del contrato</summary><ul>{view.warnings.map(item => <li key={item}>{item}</li>)}</ul></details> : null}
    <details><summary>Contrato completo (texto de origen, no instrucciones)</summary><pre className="work-json">{JSON.stringify(detail.raw_contract, null, 2)}</pre><p>Huella: <code>{contract.contract_sha256}</code></p></details>
    <h3>Impacto previsto</h3>
    {impact.used_by.length ? <><p>Rechazar este contrato bloquea de inmediato: {impact.reject_blocks.map(id => capabilityLabels[id] ?? id).join(", ")}. Aprobar no desbloquea una capacidad en cuarentena ni retirada.</p><ul>{impact.serving.map(item => <li key={item.capability_id}>{capabilityLabels[item.capability_id] ?? item.capability_id}: {servingLabels[item.state]}</li>)}</ul>
      {impact.tenant_work === "visible" ? <p>En tu organización dependen {formatInteger(impact.tenant_cases)} caso(s), {formatInteger(impact.tenant_reports)} informe(s) y {formatInteger(impact.tenant_watches)} monitoreo(s){impact.tenant_counts_capped ? " (conteo parcial)" : ""}.</p> : <p className="muted">Tu rol no permite leer casos; el trabajo privado afectado no se muestra.</p>}</> : <p>Ninguna capacidad en servicio usa este contrato; una decisión no cambia el servicio.</p>}
    <h3>Historial</h3>
    {detail.history.length ? <ol>{detail.history.map(item => <li key={item.revision}>Revisión {item.revision}: {item.decision === "approve" ? "Aprobado" : "Rechazado"} · {item.decided_by} · {formatDate(item.decided_at)} · revisado: {item.evidence_checked.map(key => facetLabels[key]).join(", ")}<p>{item.rationale}</p><small>Contenido <code>{item.contract_sha256.slice(0, 16)}</code></small></li>)}</ol> : <p>Sin decisiones de custodio.</p>}
    {error ? <OperationsError error={error} /> : null}
    {pending ? <div role="status" className="work-message"><p>Hay una decisión sin confirmar. Recupera su recibo antes de decidir otra vez.</p><button className="button button-secondary" disabled={busy} onClick={() => void run(async isCurrent => { await reconcileSourceOperation(token, actor, isCurrent); if (!isCurrent()) return; await load(); if (!isCurrent()) return; onDecided(); setMessage("Recibo recuperado."); })}>Recuperar recibo</button></div> : null}
    <form onSubmit={event => { event.preventDefault(); if (!decision) return; void run(async isCurrent => { const saved = await decideMeaning(token, actor, { mapping_id: contract.mapping_id, contract_sha256: contract.contract_sha256, expected_revision: detail.history[0]?.revision ?? null, decision, rationale, evidence_checked: checked }, isCurrent); if (!isCurrent()) return; setRationale(""); setChecked([]); setDecision(""); await load(); if (!isCurrent()) return; onDecided(); setMessage(`Decisión registrada: revisión ${saved.revision}.`); }); }}><fieldset className="work-fieldset work-form-grid" disabled={busy || Boolean(pending)}>
      <legend>Decidir sobre este contenido exacto</legend>
      <fieldset className="work-wide work-fieldset"><legend>Resultado</legend><label className="work-check"><input type="radio" name="decision" checked={decision === "approve"} onChange={() => setDecision("approve")} />Aprobar el significado en este alcance</label><label className="work-check"><input type="radio" name="decision" checked={decision === "reject"} onChange={() => setDecision("reject")} />Rechazar y bloquear las capacidades que lo usan</label></fieldset>
      <fieldset className="work-wide work-fieldset"><legend>Evidencia que revisaste</legend>{facets.map(key => <label key={key} className="work-check"><input type="checkbox" checked={checked.includes(key)} onChange={event => setChecked(event.target.checked ? [...checked, key] : checked.filter(item => item !== key))} />{facetLabels[key]}</label>)}</fieldset>
      <label className="work-wide">Fundamento<textarea required minLength={10} maxLength={2000} value={rationale} onChange={event => setRationale(event.target.value)} /></label>
      <p className="work-wide muted">La decisión queda ligada a la huella {contract.contract_sha256.slice(0, 16)}. No aprueba la fuente completa ni habilita flujos de cliente.</p>
      <button className="button button-primary" type="submit" disabled={!decision || !checked.length}>Registrar decisión</button>
    </fieldset></form>
    {message ? <p role="status">{message}</p> : null}
  </Panel>;
}
