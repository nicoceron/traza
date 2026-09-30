import type { OwnershipTable } from "../documents";

// Shared by the case workspace and the counterparty portal; values stay plain strings
// so declared percentages are never rounded by floating-point conversion.
export function TableEditor({ table, onChange }: { table: OwnershipTable; onChange: (table: OwnershipTable) => void }) {
  const edit = (change: (copy: OwnershipTable) => void) => { const copy = structuredClone(table); change(copy); onChange(copy); };
  const entities = table.parties.filter(p => p.kind === "entity");
  return <fieldset className="work-fieldset stack"><legend>Partes y participaciones</legend>
    {table.parties.map((party, index) => <div className="work-form-grid ownership-row" key={index} role="group" aria-label={`Parte ${index + 1}`}>
      <label>Nombre<input required maxLength={300} value={party.name} onChange={e => edit(c => { c.parties[index]!.name = e.target.value; })} /></label>
      <label>Tipo<select value={party.kind} onChange={e => edit(c => { const p = c.parties[index]!; p.kind = e.target.value as typeof p.kind; p.chain_complete = p.kind === "entity" ? false : null; })}><option value="entity">Entidad</option><option value="natural_person">Persona natural</option></select></label>
      <label>Tipo de identificador<select value={party.identifier_scheme ?? ""} onChange={e => edit(c => { const p = c.parties[index]!; p.identifier_scheme = (e.target.value || null) as typeof p.identifier_scheme; if (!p.identifier_scheme) p.identifier_value = null; })}><option value="">Sin identificador</option><option value="nit">NIT</option><option value="cc">Cédula de ciudadanía</option><option value="ce">Cédula de extranjería</option><option value="passport">Pasaporte</option><option value="foreign_tax_id">Identificación tributaria extranjera</option><option value="other">Otro</option></select></label>
      {party.identifier_scheme ? <label>Identificador<input required maxLength={64} value={party.identifier_value ?? ""} onChange={e => edit(c => { c.parties[index]!.identifier_value = e.target.value || null; })} /></label> : null}
      {party.kind === "entity" ? <label className="work-check"><input type="checkbox" checked={party.chain_complete === true} onChange={e => edit(c => { c.parties[index]!.chain_complete = e.target.checked; })} /> Sus propios titulares están declarados completos</label> : null}
      <button type="button" className="button button-secondary" onClick={() => edit(c => { const removed = c.parties.splice(index, 1)[0]!; c.holdings = c.holdings.filter(h => h.holder !== removed.party_id && h.target !== removed.party_id); })}>Quitar parte</button>
    </div>)}
    <button type="button" className="button button-secondary" disabled={table.parties.length >= 100} onClick={() => edit(c => { c.parties.push({ party_id: `parte_${crypto.randomUUID().replaceAll("-", "").slice(0, 16)}`, kind: "natural_person", name: "", identifier_scheme: null, identifier_value: null, chain_complete: null }); })}>Añadir parte</button>
    {table.holdings.map((holding, index) => <div className="work-form-grid ownership-row" key={index} role="group" aria-label={`Participación ${index + 1}`}>
      <label>Titular<select required value={holding.holder} onChange={e => edit(c => { c.holdings[index]!.holder = e.target.value; })}><option value="">Elige</option>{table.parties.map(p => <option key={p.party_id} value={p.party_id}>{p.name || p.party_id}</option>)}</select></label>
      <label>Participa en<select value={holding.target ?? ""} onChange={e => edit(c => { c.holdings[index]!.target = e.target.value || null; })}><option value="">El sujeto declarado</option>{entities.map(p => <option key={p.party_id} value={p.party_id}>{p.name || p.party_id}</option>)}</select></label>
      <label>Directa o indirecta<select value={holding.directness} onChange={e => edit(c => { c.holdings[index]!.directness = e.target.value as typeof holding.directness; })}><option value="direct">Directa</option><option value="indirect">Indirecta</option></select></label>
      <label>Base<select value={holding.measure} onChange={e => edit(c => { c.holdings[index]!.measure = e.target.value as typeof holding.measure; })}><option value="economic">Económica</option><option value="voting">Derechos de voto</option></select></label>
      <label>Porcentaje<input required inputMode="decimal" pattern="\d{1,3}(\.\d{1,4})?" value={holding.percentage} onChange={e => edit(c => { c.holdings[index]!.percentage = e.target.value.replace(",", "."); })} /></label>
      <button type="button" className="button button-secondary" onClick={() => edit(c => { c.holdings.splice(index, 1); })}>Quitar participación</button>
    </div>)}
    <button type="button" className="button button-secondary" disabled={!table.parties.length || table.holdings.length >= 200} onClick={() => edit(c => { c.holdings.push({ holder: c.parties[0]!.party_id, target: null, directness: "direct", measure: "economic", percentage: "", note: "" }); })}>Añadir participación</button>
  </fieldset>;
}
