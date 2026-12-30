import { useState } from "react";
import { currentProcurementYear, procurementYears, classificationLabels, formatCop, outcomeLabels, withheldLabels, type CompanyProcurement } from "../company-procurement";
import type { ReadState } from "../company-overview";
import { formatNumber, shortId } from "../ui-model";
import { Badge, CoverageNotice, EmptyState, ErrorState, LoadingState, Panel, Stat } from "./ui";

const PAGE = 25;
const resolutionLabels: Record<CompanyProcurement["provider_accounts"][number]["resolution"], string> = {
  exact: "Exacta · un solo NIT",
  provider_code_shared_with_another_identifier: "Sin resolver · código con otro identificador",
  provider_code_reverse_lookup_inconsistent: "Sin resolver · verificación inversa incompleta",
  provider_registration_date_missing: "Sin resolver · registro sin fecha",
};
const identityLabels: Record<CompanyProcurement["identity_resolution"], string> = {
  exact: "Identidad SECOP exacta",
  partially_ambiguous: "Identidad SECOP parcialmente ambigua",
  ambiguous: "Identidad SECOP ambigua",
  not_observed: "Sin código de proveedor observado",
  unresolved: "Identidad SECOP sin resolver",
};
const roleLabels: Record<CompanyProcurement["responses"][number]["role"], string> = {
  registry_metadata_before: "Metadatos del registro (antes)",
  contracts_metadata_before: "Metadatos de contratos (antes)",
  provider_registry: "Registro de proveedores por NIT base",
  provider_reverse: "Verificación inversa de códigos",
  contract_groups: "Conteos y suma agregados de la cohorte",
  undated_contract_groups: "Contratos sin fecha de firma",
  contract_rows: "Filas de contratos de la cohorte",
  registry_metadata_after: "Metadatos del registro (después)",
  contracts_metadata_after: "Metadatos de contratos (después)",
};
const errorLabels: Record<string, string> = {
  COMPANY_PROCUREMENT_LICENSE_CHANGED: "La licencia de la fuente requiere revisión. La consulta se ha pausado.",
  COMPANY_PROCUREMENT_PARTITION_UNVERIFIED: "Una fuente cambió o no pudo vincularse durante la lectura. No se muestra un resultado parcial.",
  COMPANY_PROCUREMENT_TIMEOUT: "Las fuentes SECOP II no respondieron dentro del tiempo permitido.",
  ORGANIZATION_FILL_BUSY: "Otra lectura de contratación está en curso. Espera unos segundos.",
  DECISION_QUERY_BUDGET: "Se alcanzó el límite temporal de consultas para esta empresa y año.",
  COMPANY_PROCUREMENT_SCHEMA_CHANGED: "La estructura publicada de la fuente cambió; requiere revisión antes de leerla.",
  CAPABILITY_QUARANTINED: "La fuente SECOP II está en cuarentena operativa.",
};

export function procurementErrorText(code: string): string {
  return errorLabels[code] ?? "La lectura de contratación no se completó o no superó la validación.";
}

function RegisteredValue({ result }: { result: CompanyProcurement }) {
  const value = result.registered_value;
  if (value.status === "computed" && value.amount) {
    return <Stat label="Valor registrado de contratos" value={formatCop(value.amount)} note={`${formatNumber(value.contracts)} contratos vinculados · COP nominales registrados en SECOP II al firmar; no son pagos, facturación ni ingresos.`} />;
  }
  if (value.status === "withheld") {
    return <Stat label="Valor registrado de contratos" value="Retenido" note={value.withheld_reasons.map(reason => withheldLabels[reason]).join(" ")} />;
  }
  return <Stat label="Valor registrado de contratos" value={value.status === "no_matched_contracts" ? "Sin contratos vinculados" : "No aplica"} note={value.status === "no_matched_contracts" ? "No hay un total que mostrar; la ausencia en la cohorte no es un valor de cero." : "No se leyeron contratos porque no hubo un código de proveedor utilizable."} />;
}

/** Receipt-backed procurement join for one accepted directory identity. */
export function CompanyProcurementReceipt({ result }: { result: CompanyProcurement }) {
  const [page, setPage] = useState(0);
  const counts = result.counts;
  const card = result.cardinality;
  const pages = Math.max(1, Math.ceil(result.contracts.length / PAGE));
  const current = Math.min(page, pages - 1);
  const visible = result.contracts.slice(current * PAGE, (current + 1) * PAGE);
  const verifiable = (value: number | null | boolean) => value === null ? "No verificable en esta lectura" : typeof value === "boolean" ? (value ? "Sí" : "No") : formatNumber(value);
  const reasonRows: Array<[string, number]> = counts ? [
    ["Vinculados por NIT exacto", counts.matched_records],
    ["Sin vincular · firmados antes del registro del código", counts.unmatched.contract_signed_before_provider_registration],
    ["Sin resolver · código compartido con otro identificador", counts.unresolved.provider_code_shared_with_another_identifier],
    ["Sin resolver · verificación inversa incompleta", counts.unresolved.provider_code_reverse_lookup_inconsistent],
    ["Sin resolver · registro del código sin fecha", counts.unresolved.provider_registration_date_missing],
    ["Sin resolver · cohorte demasiado grande para separar por fecha", counts.unresolved.temporal_split_requires_complete_rows],
  ] : [];
  const unresolved = counts ? Object.values(counts.unresolved).reduce((sum, item) => sum + item, 0) : 0;
  return <div className="stack" aria-label="Recibos de contratación">
    <div className="tag-row">
      <Badge tone={result.outcome === "matched_contracts" ? "info" : result.outcome === "ambiguous_identity" || result.outcome === "provider_code_bound_exceeded" ? "warning" : "neutral"}>{outcomeLabels[result.outcome]}</Badge>
      <Badge tone={result.identity_resolution === "exact" ? "info" : "warning"}>{identityLabels[result.identity_resolution]}</Badge>
      <Badge>{result.cache_status === "reused" ? "Lectura reutilizada (≤ 6 h)" : "Lectura nueva"}</Badge>
    </div>
    <div className="stat-grid">
      <RegisteredValue result={result} />
      <Stat label="Registros vinculados" value={counts ? formatNumber(counts.matched_records) : "No leídos"} note={`Firma entre ${result.cohort.start_inclusive} y ${result.cohort.end_exclusive} (exclusivo)`} />
      <Stat label="Registros sin vincular" value={counts ? formatNumber(counts.unmatched.contract_signed_before_provider_registration + counts.unmatched.contract_signature_date_missing) : "No leídos"} note={counts ? `${formatNumber(counts.unmatched.contract_signature_date_missing)} sin fecha de firma, fuera de toda cohorte` : "Sin código de proveedor"} />
      <Stat label="Registros sin resolver" value={counts ? formatNumber(unresolved) : "No leídos"} note="Identificadores ambiguos: nunca se suman" />
    </div>
    {result.contracts_truncated ? <CoverageNotice>La cohorte supera las 1.000 filas verificables por lectura. Se muestran las primeras 1.000 por fecha de firma; el total queda retenido y los conteos provienen de la fuente.</CoverageNotice> : null}
    {counts ? <Panel title="Conteos por motivo" subtitle="Cada registro de la cohorte queda en exactamente una fila; la tabla es el equivalente textual de los indicadores.">
      <div className="table-scroll" role="region" aria-label="Conteos de la unión por motivo" tabIndex={0}><table className="data-table">
        <thead><tr><th scope="col">Motivo</th><th scope="col">Registros</th></tr></thead>
        <tbody>{reasonRows.map(([label, value]) => <tr key={label}><td>{label}</td><td>{formatNumber(value)}</td></tr>)}<tr><td><strong>Registros de la cohorte (fuente)</strong></td><td><strong>{verifiable(card.contract_records_in_cohort)}</strong></td></tr></tbody>
      </table></div>
    </Panel> : null}
    <Panel title="Cuentas de proveedor SECOP II y cardinalidad" subtitle="Las cuentas son ordinales de esta lectura; los códigos de proveedor no se exponen.">
      {result.provider_accounts.length ? <div className="table-scroll" role="region" aria-label="Cuentas de proveedor de la unión" tabIndex={0}><table className="data-table">
        <thead><tr><th scope="col">Cuenta</th><th scope="col">Resolución</th><th scope="col">Registrada desde</th><th scope="col">Registros en la cohorte</th><th scope="col">Sin fecha de firma</th></tr></thead>
        <tbody>{result.provider_accounts.map(item => <tr key={item.account}><td>Cuenta {item.account}</td><td>{resolutionLabels[item.resolution]}</td><td>{item.registered_on ?? "Sin fecha publicada"}</td><td>{formatNumber(item.records_in_cohort)}</td><td>{formatNumber(item.undated_records)}</td></tr>)}</tbody>
      </table></div> : <EmptyState title="Sin cuentas de proveedor utilizables" detail="El registro SECOP II no devolvió un código de proveedor para el NIT base exacto. No se intentó unir por nombre." />}
      <dl>
        <dt>Filas del registro para el NIT base</dt><dd>{formatNumber(card.provider_registry_rows)} · {formatNumber(card.provider_rows_without_code)} sin código · {formatNumber(card.provider_rows_unsupported_code)} con código no admitido</dd>
        <dt>Códigos de proveedor</dt><dd>{formatNumber(card.provider_codes)} · compartidos con otro identificador: {verifiable(card.provider_codes_shared)} · sin contratos en la cohorte: {verifiable(card.provider_codes_without_contracts_in_cohort)}</dd>
        <dt>Máximo de registros por código</dt><dd>{verifiable(card.max_records_per_provider_code)}</dd>
        <dt>Entidades compradoras distintas (vinculados)</dt><dd>{verifiable(card.matched_buyers)}</dd>
        <dt>Filas leídas completas</dt><dd>{verifiable(card.rows_complete)}</dd>
      </dl>
    </Panel>
    {result.contracts.length ? <Panel title="Contratos de la cohorte" subtitle="Registros publicados en SECOP II (jbjy-vk9h). Solo los vinculados cuentan para el valor registrado.">
      <div className="table-scroll" role="region" aria-label="Contratos de la cohorte" tabIndex={0}><table className="data-table">
        <thead><tr><th scope="col">Contrato</th><th scope="col">Firma</th><th scope="col">Entidad compradora</th><th scope="col">Valor registrado</th><th scope="col">Estado fuente</th><th scope="col">Cuenta</th><th scope="col">Clasificación</th></tr></thead>
        <tbody>{visible.map(item => <tr key={item.source_row_id}>
          <td>{item.contract_id ?? "Sin identificador publicado"}</td>
          <td>{item.signature_date}</td>
          <td>{item.buyer_name ?? "Sin nombre publicado"}<small>{item.buyer_identifier ? ` · NIT entidad ${item.buyer_identifier}` : ""}</small></td>
          <td>{item.registered_value ? formatCop(item.registered_value) : item.value_status === "invalid" ? "Valor no válido en la fuente" : "Sin valor publicado"}</td>
          <td>{item.source_status ?? "No declarado"}</td>
          <td>Cuenta {item.provider_account}</td>
          <td><Badge tone={item.classification === "matched" ? "info" : "warning"}>{classificationLabels[item.classification]}</Badge></td>
        </tr>)}</tbody>
      </table></div>
      <div className="pagination-controls"><span>Página {current + 1} de {pages} · {formatNumber(result.contracts.length)} filas leídas</span><div className="action-row"><button type="button" className="button button-secondary" disabled={current === 0} onClick={() => setPage(current - 1)}>Anterior</button><button type="button" className="button button-secondary" disabled={current + 1 >= pages} onClick={() => setPage(current + 1)}>Siguiente</button></div></div>
    </Panel> : null}
    <details className="panel"><summary>Base de la cohorte, identidad vinculada y prueba de partición</summary>
      <dl>
        <dt>Unión</dt><dd><code>{result.join_id}</code> · sin nombres · sin fusión automática</dd>
        <dt>Cohorte</dt><dd>Fecha de firma (<code>{result.cohort.field}</code>) desde {result.cohort.start_inclusive} hasta antes de {result.cohort.end_exclusive}; instantánea tal como la publica la fuente.</dd>
        <dt>Identidad del directorio</dt><dd>{result.directory_identity.identifier_scheme} {result.directory_identity.identifier_masked} · {result.directory_identity.source_ids.join(" · ")} · revisión <code>{shortId(result.directory_identity.directory_revision_id, 10)}</code> · observada {result.directory_identity.directory_observed_at}</dd>
        <dt>Revisión de datos estable</dt><dd>{Object.entries(result.partition.rows_updated_at).map(([source, value]) => `${source}: ${value}`).join(" · ")} (igual antes y después de la lectura)</dd>
        <dt>Recibo de partición</dt><dd><code>{result.partition.partition_receipt_sha256}</code></dd>
        <dt>Consultada</dt><dd>{result.checked_at}</dd>
      </dl>
      <div className="table-scroll" role="region" aria-label="Respuestas fuente de la unión" tabIndex={0}><table className="data-table">
        <thead><tr><th scope="col">Lectura</th><th scope="col">Recuperada</th><th scope="col">SHA-256 de la respuesta</th><th scope="col">Bytes</th></tr></thead>
        <tbody>{result.responses.map(item => <tr key={`${item.role}-${item.body_sha256}`}><td>{roleLabels[item.role]}</td><td>{item.retrieved_at}</td><td><code>{shortId(item.body_sha256, 10)}</code></td><td>{formatNumber(item.size_bytes)}</td></tr>)}</tbody>
      </table></div>
      <ul>{result.limitations.map(item => <li key={item}>{item}</li>)}</ul>
    </details>
  </div>;
}

export function CompanyProcurementPanel({ year, onYear, state, onRead, disabled }: { year: number; onYear: (year: number) => void; state: ReadState<CompanyProcurement>; onRead: () => void; disabled: boolean }) {
  const currentYear = currentProcurementYear();
  const years = procurementYears();
  return <Panel title="Contratación pública (SECOP II)" subtitle="Unión exacta del NIT base del directorio aceptado al código de proveedor y a sus contratos, con recibos de partición. Sin unión por nombre.">
    <form className="action-row" onSubmit={event => { event.preventDefault(); onRead(); }}>
      <label>Año de firma <select value={year} onChange={event => onYear(Number(event.target.value))} disabled={disabled}>{years.map(item => <option key={item} value={item}>{item}{item === currentYear ? " · en curso" : ""}</option>)}</select></label>
      <button type="submit" className="button button-primary" disabled={disabled}>{state.status === "ready" ? "Volver a consultar" : "Consultar contratos"}</button>
    </form>
    {year === currentYear ? <p>El año en curso puede seguir cambiando; la lectura fija la revisión publicada al consultar.</p> : null}
    {state.status === "idle" ? <EmptyState title="Contratación no consultada" detail="Sin consulta no hay conteos ni valores. Un resultado no consultado no es un resultado vacío." /> : null}
    {state.status === "loading" ? <LoadingState label="Leyendo registro de proveedores y contratos SECOP II…" /> : null}
    {state.status === "error" ? <ErrorState error={new Error(`${state.detail ?? procurementErrorText(state.code)} (${state.code})`)} retry={onRead} /> : null}
    {state.status === "ready" ? <CompanyProcurementReceipt result={state.data} /> : null}
  </Panel>;
}
