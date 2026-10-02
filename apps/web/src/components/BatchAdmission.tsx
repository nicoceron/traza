import { metricLabels, type usageAdmission } from "../usage";

export function UsageAdmission({ value, kind = "batch" }: { value: Awaited<ReturnType<typeof usageAdmission>>; kind?: "batch" | "screening" }) {
  return <section className="stack" aria-label={kind === "batch" ? "Cuotas y costo antes del lote" : "Cuotas antes de la verificación"}>
    <h3>Cuotas antes de confirmar</h3>
    <p>{value.units} {kind === "batch" ? "revisiones independientes solicitadas" : "unidad lógica solicitada para este caso"} · periodo {value.period} (Bogotá). {value.admitted ? "El alcance cabe en las cuotas consultadas." : "El alcance supera una cuota y no se puede confirmar."}</p>
    <p>Las cuotas se vuelven a comprobar al iniciar {kind === "batch" ? "cada fila" : "esta verificación"}. Esta consulta no reserva unidades; otras ejecuciones pueden consumirlas.</p>
    {value.refusal ? <p role="alert">Cuota insuficiente: {metricLabels[value.refusal.metric]}. Límite {value.refusal.limit}; consumidas {value.refusal.consumed}; reservadas {value.refusal.reserved}; requeridas {value.refusal.required}.</p> : null}
    {value.budgets.length ? <div className="table-scroll"><table className="data-table"><caption>Cuotas aplicables a esta sesión</caption><thead><tr><th>Alcance</th><th>Medida</th><th>Límite</th><th>Consumidas</th><th>Reservadas</th><th>Disponibles</th></tr></thead><tbody>{value.budgets.map(item => <tr key={item.budget.budget_id}><td>{item.budget.scope === "workspace" ? "Organización" : "Cuenta de servicio"}</td><td>{metricLabels[item.budget.metric]}</td><td>{item.budget.limit ?? "Sin límite configurado"}</td><td>{item.consumed}</td><td>{item.reserved}</td><td>{item.remaining ?? "Sin límite configurado"}</td></tr>)}</tbody></table></div> : <p>No hay límites de unidades configurados para esta sesión.</p>}
    <p>Precio monetario no configurado. No se presenta un importe estimado ni se autoriza un proveedor de pago.</p>
  </section>;
}

export function BatchAdmission({ value }: { value: Awaited<ReturnType<typeof usageAdmission>> }) { return <UsageAdmission value={value} />; }
