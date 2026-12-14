import { ManualUN } from "./SourceCredits";
import { useEffect, useRef, useState } from "react";
import { lookupOrganization, organizationCaseDraft, screenOrganization, type Lookup, type Screening } from "../organization";
import { downloadJson } from "../workspace-export";
import { Badge, CoverageNotice, Panel } from "./ui";
import { SavedCasesWorkbench } from "./SavedCasesWorkbench";

const status = { unavailable: "Fuente no disponible", matched: "Coincidencia de nombre · revisar identidad", no_name_candidate: "Sin candidato de nombre en el alcance consultado", partial: "Cobertura parcial · no es un visto bueno" };
const sourceLabels = { OFAC_SDN: "OFAC · SDN", UN_SECURITY_COUNCIL: "Consejo de Seguridad de la ONU" };
export function OrganizationWorkbench({ initialName = "" }: { initialName?: string }) {
  const [kind, setKind] = useState("name"), [value, setValue] = useState("");
  const [lookup, setLookup] = useState<Lookup | null>(null), [screening, setScreening] = useState<Screening | null>(null);
  const [name, setName] = useState(initialName);
  const [busy, setBusy] = useState(false), [error, setError] = useState("");
  const abort = useRef<AbortController | null>(null), epoch = useRef(0);
  useEffect(() => () => { epoch.current++; abort.current?.abort(); }, []);
  const run = async (mode: "lookup" | "screening") => {
    if (busy) return;
    const controller = new AbortController(); abort.current = controller;
    const generation = ++epoch.current;
    setBusy(true); setError("");
    if (mode === "lookup") { setLookup(null); setScreening(null); setName(""); }
    else setScreening(null);
    try {
      const signal = AbortSignal.any([controller.signal, AbortSignal.timeout(mode === "screening" ? 110_000 : 80_000)]);
      if (mode === "lookup") {
        const result = await lookupOrganization(kind, value, signal);
        if (generation === epoch.current) setLookup(result);
      } else {
        const result = await screenOrganization(name, signal);
        if (generation === epoch.current) setScreening(result);
      }
    } catch { if (generation === epoch.current) setError(controller.signal.aborted ? "Consulta cancelada; no equivale a ausencia de resultados." : "La lectura no pudo validarse o la fuente no está disponible. No se emitió una conclusión."); }
    finally { if (generation === epoch.current) setBusy(false); }
  };
  const names = [...new Set(lookup?.observations.map(row => row.name) ?? [])];
  const draft = name && (lookup || screening) ? organizationCaseDraft(lookup, name, screening) : undefined;
  return <div className="stack">
    <Panel title="Consultar organizaciones en la fuente" subtitle="Supersociedades, sin depender de que la empresa ya exista en el índice promovido.">
      <form className="case-search" onSubmit={event => { event.preventDefault(); void run("lookup"); }}>
        <label>Buscar por<select aria-label="Buscar organización por" value={kind} disabled={busy} onChange={event => setKind(event.target.value)}><option value="name">Nombre publicado</option><option value="nit">NIT base de 9 dígitos</option></select></label>
        <label>Empresa o NIT base<input aria-label="Empresa o NIT base" minLength={3} maxLength={120} required value={value} disabled={busy} onChange={event => setValue(event.target.value)} /></label>
        <button className="button button-primary" disabled={busy}>Consultar Supersociedades</button>
        {busy ? <button type="button" className="button button-secondary" onClick={() => abort.current?.abort()}>Cancelar consulta de organización</button> : null}
      </form>
      <p>Máximo 101 filas fuente, 100 observaciones mostradas. No consulta todos los registros mercantiles ni prueba inexistencia si no aparece una empresa.</p>
      {lookup ? <>
        <Badge tone={lookup.truncated ? "warning" : "info"}>{lookup.truncated ? "Límite alcanzado: acota el NIT" : `${lookup.observations.length} observaciones fuente`}</Badge>
        <div className="table-scroll"><table className="decision-table"><thead><tr><th>NIT base</th><th>Nombre publicado</th><th>Año</th><th>Territorio / CIIU literal</th></tr></thead><tbody>{lookup.observations.map((row, index) => <tr key={index}><td>{row.nit}</td><td>{row.name}</td><td>{row.source_year ?? "—"}</td><td>{row.department_label} · {row.municipality_label} · {row.ciiu_literal}</td></tr>)}</tbody></table></div>
        <details><summary>Evidencia de búsqueda · {lookup.cache_status === "reused" ? "reutilizada" : "consultada"}</summary><p>{lookup.evidence.retrieved_at}</p><code>{lookup.evidence.source_body_sha256}</code><p>La exportación conserva la consulta exacta, versión del mapeo y hash de la proyección.</p></details>
      </> : null}
    </Panel>
    <Panel title="Verificar organizaciones en listas oficiales" subtitle="Traza compara el nombre con la lista SDN de OFAC. La fecha de la consulta aparece en el recibo.">
      <CoverageNotice>No se confirma identidad ni se emite un visto bueno. Un nombre similar o igual puede pertenecer a otra organización. No incluye PEP, judiciales, medios, otras listas ni reglas de propiedad.</CoverageNotice>
      <form className="case-search" onSubmit={event => { event.preventDefault(); void run("screening"); }}>
        {names.length ? <label>Elegir una observación fuente<select aria-label="Seleccionar nombre publicado" value={names.includes(name) ? name : ""} disabled={busy} onChange={event => { setName(event.target.value); setScreening(null); }}><option value="">Seleccionar un nombre publicado…</option>{names.map(item => <option key={item} value={item}>{item}</option>)}</select></label> : null}
        <label>Nombre de organización para revisar<input aria-label="Nombre de organización para revisar" list="organization-names" required minLength={3} maxLength={160} value={name} disabled={busy} onChange={event => { setName(event.target.value); setScreening(null); }} /></label>
        <datalist id="organization-names">{names.map(item => <option key={item} value={item} />)}</datalist>
        <button className="button button-secondary" disabled={busy}>Consultar OFAC</button>
      </form>
      <ManualUN />
      {screening ? <>
        {screening.checks.filter(check => !check.errors.includes("UN_MANUAL_REVIEW_REQUIRED")).map(check => <section key={check.source_id} aria-label={sourceLabels[check.source_id]}>
          <h3>{sourceLabels[check.source_id]}</h3><Badge tone={check.status === "no_name_candidate" ? "info" : "warning"}>{status[check.status]}</Badge>
          <p>{check.primary_organizations_checked} nombres principales y {check.strong_aliases_checked} alias fuertes revisados. {check.aliases_complete ? "Alias del alcance recibido." : "Alias incompletos o no disponibles."} {check.cache_status === "reused" ? "Publicación reutilizada." : ""}</p>
          {check.candidates.map((item, index) => <p key={index}>{item.name} · {item.programs} · nombre encontrado: {item.matched_name} · clave fuente {item.source_key ?? item.listing_id}. Requiere confirmar identidad.</p>)}
          {check.errors.length ? <p role="alert">Errores de fuente: {check.errors.join(", ")}</p> : null}
          <details><summary>Recibos y cobertura no consultada · {sourceLabels[check.source_id]}</summary>{check.evidence.map(item => <p key={item.source_url}><a href={item.source_url} target="_blank" rel="noreferrer">Publicación oficial</a> · {item.retrieved_at}<br /><code>{item.source_body_sha256}</code></p>)}<p>{check.not_checked.join(" · ")}</p><p>Revisión: {check.checked_at}. Capturas independientes, no una instantánea atómica. No se buscó por NIT ni por similitud probabilística.</p></details>
        </section>)}
      </> : null}
    </Panel>
    {error ? <p role="alert">{error}</p> : null}
    {draft ? <button className="button button-secondary" onClick={() => downloadJson("organization-review.json", JSON.parse(draft.body))}>Exportar consulta de organización</button> : null}
    <SavedCasesWorkbench draft={draft} />
  </div>;
}
