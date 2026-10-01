import { useCallback, useEffect, useRef, useState } from "react";
import { budgetHistory, budgetIdentifier, currentPeriod, initiatorLabels, metricLabels, outcomeLabels, pendingBudget, reconcileBudget, setBudget, shiftPeriod, usageAdmission, usageAttempts, usageSummary, workflowLabels, type BudgetCommand, type UsageAttempt, type UsageBreakdown, type UsageBudget, type UsageSummary } from "../usage";
import { serviceAccounts, type ServiceAccount } from "../service-accounts";
import { Badge, CoverageNotice, EmptyState, LoadingState, Panel, Stat } from "./ui";
import { OperationsAccess, OperationsError, formatDate, formatInteger, permitted } from "./OperationsCommon";

const months = ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto", "septiembre", "octubre", "noviembre", "diciembre"];
const periodLabel = (value: string) => { const [year, month] = value.split("-"); return `${months[Number(month) - 1]} de ${year}`; };
const stateTone = { within_budget: "success", exhausted: "danger", no_limit: "neutral" } as const;
const stateLabels = { within_budget: "Dentro del límite", exhausted: "Agotado", no_limit: "Sin límite" } as const;

function Breakdown({ title, rows, label, note, calls = true }: { title: string; rows: UsageBreakdown[]; label: (key: string) => string; note?: string | undefined; calls?: boolean }) {
  if (!rows.length) return null;
  return <section aria-label={title}><h3>{title}</h3>{note ? <p className="muted">{note}</p> : null}<div className="table-scroll" role="region" aria-label={title} tabIndex={0}><table className="decision-table"><thead><tr><th scope="col">Grupo</th><th scope="col">Unidades</th><th scope="col">Intentos</th><th scope="col">Reintentos</th><th scope="col">Parciales · fallidos · interrumpidos · cancelados</th><th scope="col">Reutilizados</th><th scope="col">Rechazados</th>{calls ? <th scope="col">Llamadas a fuentes</th> : null}</tr></thead><tbody>{rows.map(row => <tr key={row.key}><th scope="row">{label(row.key)}</th><td>{formatInteger(row.units)}</td><td>{formatInteger(row.attempts)}</td><td>{formatInteger(row.retries)}</td><td>{row.partial} · {row.failed} · {row.interrupted} · {row.cancelled}</td><td>{formatInteger(row.reused)}</td><td>{formatInteger(row.refused)}</td>{calls ? <td>{formatInteger(row.known_source_calls)}{row.unknown_source_call_attempts ? ` + ${row.unknown_source_call_attempts} intento(s) sin conteo` : ""}</td> : null}</tr>)}</tbody></table></div></section>;
}

function initiatorLabel(key: string, accounts: ServiceAccount[]) {
  const [kind, identity] = key.split(/:(.*)/s) as [keyof typeof initiatorLabels, string];
  const account = accounts.find(item => item.api_client_id === identity);
  return `${initiatorLabels[kind] ?? kind}: ${account ? account.display_name : identity}`;
}

export function UsageWorkspace() {
  return <OperationsAccess permission="usage:read" title="Uso y presupuesto" denial="Consultar el consumo requiere un rol de analista, revisor o administrador de la organización.">{session => <UsageContent key={`${session.tenant}:${session.actor}`} {...session} />}</OperationsAccess>;
}

function UsageContent({ token, tenant, actor, permissions }: { token: string; tenant: string; actor: string; permissions: readonly string[] }) {
  const [period, setPeriod] = useState(currentPeriod()), [summary, setSummary] = useState<UsageSummary | null>(null), [error, setError] = useState<unknown>(null), [loading, setLoading] = useState(true);
  const [filter, setFilter] = useState("unsuccessful"), [attempts, setAttempts] = useState<UsageAttempt[]>([]), [cursor, setCursor] = useState<string | null>(null);
  const [accounts, setAccounts] = useState<ServiceAccount[]>([]);
  const epoch = useRef(0);
  const manager = permitted(permissions, "usage:manage"), runner = permitted(permissions, "case:write");
  const load = useCallback(async (month: string, outcome: string) => {
    const attempt = ++epoch.current; setLoading(true); setError(null);
    try {
      const [value, page] = await Promise.all([usageSummary(token, tenant, month), usageAttempts(token, tenant, month, outcome)]);
      if (attempt !== epoch.current) return;
      setSummary(value); setAttempts(page.items); setCursor(page.next_cursor);
    } catch (failure) { if (attempt === epoch.current) { setError(failure); setSummary(null); setAttempts([]); } }
    finally { if (attempt === epoch.current) setLoading(false); }
  }, [token, tenant]);
  useEffect(() => { void load(period, filter); }, [load, period, filter]);
  useEffect(() => { if (permitted(permissions, "service_account:manage")) void serviceAccounts(token, tenant).then(setAccounts).catch(() => setAccounts([])); }, [token, tenant, permissions]);
  const periods = Array.from({ length: 12 }, (_, index) => shiftPeriod(currentPeriod(), -index));
  return <div className="stack">
    <Panel className="ops-panel" title="Periodo" subtitle="Meses calendario en hora de Bogotá. Cambiar el periodo invalida la vista anterior hasta que llegue la nueva lectura.">
      <form className="work-form-grid" onSubmit={event => event.preventDefault()}>
        <label>Mes consultado<select value={period} onChange={event => { setSummary(null); setPeriod(event.target.value); }}>{periods.map(item => <option key={item} value={item}>{periodLabel(item)}</option>)}</select></label>
        <div className="action-row"><button type="button" className="button button-secondary" disabled={loading} onClick={() => void load(period, filter)}>Actualizar medición</button></div>
      </form>
    </Panel>
    {error ? <OperationsError error={error} /> : null}
    {loading && !summary ? <LoadingState label="Leyendo el registro de uso…" /> : null}
    {summary ? <Panel className="ops-panel" title={`Consumo medido · ${periodLabel(summary.period)}`} subtitle={summary.policy}>
      <div className="stat-grid">
        <Stat label="Unidades completadas" value={formatInteger(summary.totals.units)} note="Cada unidad lógica se cuenta una sola vez." />
        <Stat label="Intentos iniciados" value={formatInteger(summary.totals.attempts - summary.totals.refused)} note={`${summary.totals.retries} reintento(s) de unidades ya intentadas`} />
        <Stat label="Rechazados por presupuesto" value={formatInteger(summary.totals.refused)} note="Antes de consultar cualquier fuente" />
        <Stat label="Llamadas a fuentes conocidas" value={formatInteger(summary.totals.known_source_calls)} note={summary.totals.unknown_source_call_attempts ? `${summary.totals.unknown_source_call_attempts} intento(s) fallidos o abandonados sin conteo; no equivale a cero` : "Todas las llamadas quedaron contadas"} />
      </div>
      <CoverageNotice>{summary.pricing.statement} La medición cubre el trabajo repetido (lotes y monitoreos); las consultas interactivas todavía no se miden en este registro.</CoverageNotice>
      {summary.expired_reservations ? <p role="status">{summary.expired_reservations} ejecución(es) quedaron sin reporte al vencer su reserva. Se registrarán como interrumpidas en su próximo intento; no se cuentan como completadas.</p> : null}
      {summary.totals.attempts === 0 ? <EmptyState title="Sin consumo medido en este periodo" detail="No hubo ejecuciones de lotes ni monitoreos. La ausencia de intentos no es un error." /> : <>
        <Breakdown title="Por flujo de trabajo" rows={summary.by_workflow} label={key => workflowLabels[key as keyof typeof workflowLabels] ?? key} />
        <Breakdown title="Por fuente consultada" rows={summary.by_source} calls={false} label={key => key} note="Una verificación puede incluir varias fuentes; por eso la suma por fuente puede superar el total. Las llamadas se registran por intento y no se atribuyen a una sola fuente." />
        <Breakdown title="Por persona, credencial o programación" rows={summary.by_initiator} label={key => initiatorLabel(key, accounts)} note={summary.by_initiator_truncated ? "Se muestran los 200 grupos con más consumo." : undefined} />
      </>}
    </Panel> : null}
    {summary ? <Budgets summary={summary} token={token} tenant={tenant} actor={actor} manager={manager} accounts={accounts} onSaved={() => void load(period, filter)} /> : null}
    {runner ? <Admission token={token} /> : null}
    <Panel className="ops-panel" title="Registro de intentos" subtitle="Recibos inmutables. La traza permite localizar cada intento en una solicitud de soporte.">
      <form className="work-form-grid" onSubmit={event => event.preventDefault()}><label>Resultado<select value={filter} onChange={event => setFilter(event.target.value)}><option value="all">Todos</option><option value="unsuccessful">No exitosos</option>{Object.entries(outcomeLabels).map(([key, label]) => <option key={key} value={key}>{label}</option>)}</select></label></form>
      {attempts.length ? <div className="table-scroll" role="region" aria-label="Intentos recientes" tabIndex={0}><table className="decision-table"><thead><tr><th scope="col">Fecha</th><th scope="col">Flujo</th><th scope="col">Resultado</th><th scope="col">Unidades</th><th scope="col">Llamadas</th><th scope="col">Iniciado por</th><th scope="col">Código y traza</th></tr></thead><tbody>{attempts.map(item => <tr key={item.attempt_id}><td>{formatDate(item.occurred_at)}</td><td>{workflowLabels[item.workflow]}<br /><small>Intento {item.attempt_number} · caso {item.case_id}</small></td><td>{outcomeLabels[item.outcome]}{item.already_billed ? <><br /><small>Unidad ya contabilizada antes</small></> : null}{item.refusal ? <><br /><small>{metricLabels[item.refusal.metric]}: {item.refusal.consumed} usadas + {item.refusal.reserved} en curso de {item.refusal.limit}</small></> : null}</td><td>{item.units}</td><td>{item.source_calls ?? "Sin conteo"}</td><td>{initiatorLabel(`${item.initiator}:${item.credential_id ?? item.principal_id}`, accounts)}</td><td className="ops-trace">{item.error_code ? <code>{item.error_code}</code> : "—"}<br /><code>{item.trace_id}</code></td></tr>)}</tbody></table></div> : loading ? null : <EmptyState title="Sin intentos con este filtro" detail="Cambia el resultado o el periodo para revisar otros recibos." />}
      {cursor ? <button className="button button-secondary" disabled={loading} onClick={() => void usageAttempts(token, tenant, period, filter, cursor).then(page => { setAttempts(prior => [...prior, ...page.items]); setCursor(page.next_cursor); }).catch(setError)}>Más intentos</button> : null}
    </Panel>
  </div>;
}

function Budgets({ summary, token, tenant, actor, manager, accounts, onSaved }: { summary: UsageSummary; token: string; tenant: string; actor: string; manager: boolean; accounts: ServiceAccount[]; onSaved: () => void }) {
  const [scope, setScope] = useState<BudgetCommand["scope"]>("workspace"), [credential, setCredential] = useState(""), [metric, setMetric] = useState<BudgetCommand["metric"]>("billable_units");
  const [unlimited, setUnlimited] = useState(false), [limit, setLimit] = useState(0), [reason, setReason] = useState("");
  const [busy, setBusy] = useState(false), [error, setError] = useState<unknown>(null), [message, setMessage] = useState(""), [pending, setPending] = useState(() => pendingBudget(tenant, actor));
  const [history, setHistory] = useState<UsageBudget[]>([]);
  const locked = useRef(false);
  const target = budgetIdentifier({ scope, metric, credential_id: scope === "service_account" ? credential || null : null });
  const current = summary.budgets.find(item => item.budget.budget_id === target)?.budget ?? null;
  async function run(action: () => Promise<void>) { if (locked.current) return; locked.current = true; setBusy(true); setError(null); setMessage(""); try { await action(); } catch (failure) { setError(failure); } finally { locked.current = false; setBusy(false); setPending(pendingBudget(tenant, actor)); } }
  return <Panel className="ops-panel" title="Presupuestos y cuotas" subtitle="Se aplican antes de iniciar cada ejecución. Una ejecución rechazada deja el trabajo pendiente y un recibo con la razón.">
    {summary.budgets.length ? <div className="table-scroll" role="region" aria-label="Presupuestos" tabIndex={0}><table className="decision-table"><thead><tr><th scope="col">Alcance</th><th scope="col">Medida</th><th scope="col">Límite mensual</th><th scope="col">Usado</th><th scope="col">En curso</th><th scope="col">Disponible</th><th scope="col">Estado</th></tr></thead><tbody>{summary.budgets.map(item => <tr key={item.budget.budget_id}><th scope="row">{item.budget.scope === "workspace" ? "Toda la organización" : `Cuenta de servicio ${accounts.find(account => account.api_client_id === item.budget.credential_id)?.display_name ?? item.budget.credential_id}`}</th><td>{metricLabels[item.budget.metric]}</td><td>{item.budget.limit === null ? "Sin límite" : formatInteger(item.budget.limit)}</td><td>{formatInteger(item.consumed)}</td><td>{formatInteger(item.reserved)}</td><td>{item.remaining === null ? "Sin límite" : formatInteger(item.remaining)}</td><td><Badge tone={stateTone[item.state]}>{stateLabels[item.state]}</Badge><br /><button className="button button-secondary" disabled={busy} onClick={() => void run(async () => setHistory((await budgetHistory(token, tenant, item.budget.budget_id)).items))}>Ver historial</button></td></tr>)}</tbody></table></div> : <EmptyState title="Sin presupuestos configurados" detail="Sin un límite explícito no se rechaza ninguna ejecución por consumo. Las fuentes mantienen sus propios límites de lectura." />}
    {history.length ? <section aria-label="Historial del presupuesto"><h3>Historial</h3><ol>{history.map(item => <li key={item.revision}>Revisión {item.revision} · {item.limit === null ? "sin límite" : `límite ${item.limit}`} · {item.reason} · {item.updated_by} · {formatDate(item.updated_at)}</li>)}</ol></section> : null}
    {error ? <OperationsError error={error} /> : null}
    {pending ? <div role="status" className="work-message"><p>Hay un cambio de presupuesto sin confirmar. Recupera su recibo antes de intentar otro.</p><button className="button button-secondary" disabled={busy} onClick={() => void run(async () => { const saved = await reconcileBudget(token, tenant, actor); setMessage(`Cambio confirmado: revisión ${saved.revision}.`); onSaved(); })}>Recuperar recibo pendiente</button></div> : null}
    {manager ? <form onSubmit={event => { event.preventDefault(); void run(async () => { const saved = await setBudget(token, tenant, actor, { expected_revision: current?.revision ?? null, scope, credential_id: scope === "service_account" ? credential : null, metric, limit: unlimited ? null : limit, reason }); setReason(""); setMessage(`Presupuesto guardado y releído: revisión ${saved.revision}.`); onSaved(); }); }}><fieldset className="work-fieldset work-form-grid" disabled={busy || Boolean(pending)}>
      <legend className="sr-only">Definir o cambiar un límite</legend>
      <label>Alcance<select value={scope} onChange={event => setScope(event.target.value as BudgetCommand["scope"])}><option value="workspace">Toda la organización</option><option value="service_account">Una cuenta de servicio</option></select></label>
      {scope === "service_account" ? <label>Cuenta de servicio<select required value={credential} onChange={event => setCredential(event.target.value)}><option value="">Selecciona una cuenta</option>{accounts.map(account => <option key={account.api_client_id} value={account.api_client_id}>{account.display_name}{account.usable ? "" : " (inactiva)"}</option>)}</select></label> : null}
      <label>Medida<select value={metric} onChange={event => setMetric(event.target.value as BudgetCommand["metric"])}><option value="billable_units">{metricLabels.billable_units}</option><option value="run_attempts">{metricLabels.run_attempts}</option></select></label>
      <label className="work-check"><input type="checkbox" checked={unlimited} onChange={event => setUnlimited(event.target.checked)} />Retirar el límite (sin límite)</label>
      {unlimited ? null : <label>Límite mensual<input type="number" min={0} max={1000000} step={1} required value={limit} onChange={event => setLimit(Math.max(0, Math.trunc(Number(event.target.value))))} /></label>}
      <label className="work-wide">Razón del cambio<textarea required minLength={10} maxLength={1000} value={reason} onChange={event => setReason(event.target.value)} /></label>
      <p className="work-wide">{current ? `Vigente: ${current.limit === null ? "sin límite" : current.limit} (revisión ${current.revision}).` : "No existe un límite para este alcance y medida."} Un límite de cero detiene toda nueva ejecución del alcance.</p>
      <button className="button button-primary" type="submit" disabled={scope === "service_account" && !credential}>Guardar límite</button>
    </fieldset></form> : <p className="muted">Solo un administrador de la organización puede cambiar presupuestos y cuotas.</p>}
    {message ? <p role="status">{message}</p> : null}
  </Panel>;
}

function Admission({ token }: { token: string }) {
  const [units, setUnits] = useState(1), [result, setResult] = useState<Awaited<ReturnType<typeof usageAdmission>> | null>(null), [error, setError] = useState<unknown>(null), [busy, setBusy] = useState(false);
  return <Panel className="ops-panel" title="Antes de ejecutar" subtitle="Vista previa para tu propia credencial. La ejecución vuelve a comprobar el presupuesto de forma atómica al iniciar.">
    <form className="work-form-grid" onSubmit={event => { event.preventDefault(); setBusy(true); setError(null); void usageAdmission(token, units).then(setResult).catch(failure => { setResult(null); setError(failure); }).finally(() => setBusy(false)); }}>
      <label>Unidades que planeas ejecutar<input type="number" min={1} max={100} value={units} onChange={event => { setResult(null); setUnits(Math.min(100, Math.max(1, Math.trunc(Number(event.target.value))))); }} /></label>
      <div className="action-row"><button className="button button-secondary" disabled={busy}>Comprobar disponibilidad</button></div>
    </form>
    {error ? <OperationsError error={error} /> : null}
    {result ? result.admitted ? <p role="status">Se admitirían {result.units} unidad(es) ahora en {periodLabel(result.period)}.</p> : <p role="status">No se admitirían: {metricLabels[result.refusal!.metric]} con {result.refusal!.consumed} usadas y {result.refusal!.reserved} en curso de un límite de {result.refusal!.limit}.</p> : null}
  </Panel>;
}
