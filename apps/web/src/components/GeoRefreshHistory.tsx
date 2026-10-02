import { type GeoRefresh, refreshOutcomeLabel } from "../geo-refresh";

export function GeoRefreshHistory({ value }: { value: GeoRefresh }) {
  return <section aria-label="Actualizaciones geográficas retenidas">
    <h3>Edición retenida verificada</h3>
    {value.accepted ? <p>Revisión <code>{value.accepted.revision_id}</code><br />SHA-256 del manifiesto: <code>{value.accepted.manifest_sha256}</code></p> : <p>No hay una edición retenida verificada disponible.</p>}
    <h3>Intentos de actualización</h3>
    <p>El resultado de un intento no aprueba el servicio, los derechos ni la vigencia de la fuente. La publicación de la capa y el cálculo de exposición son pasos distintos.</p>
    {value.attempts.length ? <ol>{value.attempts.map(attempt => <li key={attempt.run_id}>
      <strong>{refreshOutcomeLabel(attempt)}</strong> · {new Date(attempt.started_at).toLocaleString("es-CO")}
      {attempt.code ? <> · <code>{attempt.code}</code></> : null}
      {attempt.phase === "admitted" || attempt.phase === "prepared" ? <p>El operador debe reconciliar el resultado con el comando de actualización. No se presume que el proceso siga activo y no se vuelve a consultar la fuente.</p> : null}
      <details><summary>Recibo del intento</summary>
        <p>Intento: <code>{attempt.run_id}</code></p>
        <p>Edición anterior: <code>{attempt.prior?.revision_id ?? "Sin publicación anterior"}</code></p>
        <p>Candidata: <code>{attempt.candidate?.revision_id ?? "No preparada"}</code></p>
        <p>SHA-256 del recibo: <code>{attempt.sha256}</code></p>
      </details>
    </li>)}</ol> : <p>Sin intentos registrados. Las publicaciones anteriores a este historial no prueban que no hubiera fallos.</p>}
  </section>;
}
