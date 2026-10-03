import { useLayoutEffect, useState } from "react";
import {
  CAPITAL_IPC, profileProjections, profileRows, profileStateLabels, profileStatusLabels, validateProfileBrief,
  type ProfileBrief, type ProfileGroupSelection, type ProfileGroupSnapshot,
} from "../profile-briefs";
import "../geo-briefs.css";
import "../profile-briefs.css";

type Meaning = { warnings: string[]; provider_caveats: string[]; sources: Array<{ title: string; url: string; body_sha256: string; retrieved_on: string; source_revision_id: string }> };
const unavailable = "Valor no disponible en la fila publicada";

function side(value: string | null, state: keyof typeof profileStateLabels | null) {
  return value ?? (state === "observed" ? unavailable : state ? profileStateLabels[state] : "No aplica");
}
function capitalCity(group: ProfileGroupSnapshot) {
  const row = profileRows(group)[0];
  return row ? `${String(row.city_name)} (${String(row.municipality_code)})` : "sin ciudad capital publicada";
}

function GroupDetails({ brief, selected }: { brief: ProfileBrief; selected: ProfileGroupSelection }) {
  const id = selected.projection_id, spec = profileProjections[id];
  const metadata = brief.snapshots[0]!.catalog.groups.find(item => item.projection_id === id)!;
  const sources = spec.scope === "national" ? [brief.national_context.find(item => item.projection_id === id)!]
    : brief.snapshots.map(item => item.groups.find(group => group.projection_id === id)!);
  const meaning = JSON.parse(sources[0]!.meaning_json) as Meaning;
  const supplement = JSON.parse(sources[0]!.supplement_json) as Record<string, string | number>;
  const pair = sources.length === 2;
  const scope = spec.scope === "national" ? "Contexto nacional o de mercados coincidentes: una sola serie, sin atribución a los territorios."
    : id === CAPITAL_IPC ? `Contexto de la ciudad capital, no del departamento: ${sources.map((group, index) => `${index ? "B" : "A"} = ${capitalCity(group)}`).join("; ")}.`
      : "Observaciones del nivel geográfico seleccionado.";
  const rows = brief.rows.filter(row => row.projection_id === id);
  return <article>
    <h4>{metadata.label}</h4>
    <p>{scope} Alcance estadístico retenido: {metadata.statistical_scope}.</p>
    <div className="geo-brief-table" role="region" tabIndex={0} aria-label={`${metadata.label}: tabla desplazable`}>
      <table><caption>Periodos y dimensiones elegidos; los datos ausentes no se sustituyen</caption>
        <thead><tr><th>Periodo y dimensión</th><th>Medida</th><th>{spec.scope === "national" ? "Contexto" : "A"}</th>{pair ? <><th>B</th><th>A menos B</th></> : null}<th>Unidad y estado</th></tr></thead>
        <tbody>{rows.flatMap(row => row.values.map(value => {
          const measure = metadata.measures.find(item => item.field === value.field)!;
          const dimension = metadata.dimensions.find(item => item.value === row.dimension)?.label;
          return <tr key={JSON.stringify([row.period, row.dimension, value.field])}>
            <th>{row.period}{dimension ? ` · ${dimension}` : ""}</th><td>{measure.label}</td>
            <td>{side(value.left, row.left_state)}</td>
            {pair ? <><td>{side(value.right, row.right_state)}</td><td>{value.difference === null ? "No se calcula" : `${value.difference} ${measure.difference_unit}`}</td></> : null}
            <td>{measure.unit}<br />{profileStatusLabels[value.status]}</td>
          </tr>;
        }))}</tbody>
      </table>
    </div>
    {meaning.warnings.length ? <ul>{meaning.warnings.map(item => <li key={item}>{item}</li>)}</ul> : null}
    <details><summary>Procedencia registrada y contrato exacto</summary>
      {meaning.sources.map(source => <p key={source.url}><a href={source.url} target="_blank" rel="noreferrer">{source.title}</a> · registrada {source.retrieved_on} · revisión {source.source_revision_id}<br />SHA-256 registrado del cuerpo <code>{source.body_sha256}</code></p>)}
      {Object.keys(supplement).length ? <dl>{Object.entries(supplement).map(([key, value]) => <div key={key}><dt>{key}</dt><dd>{String(value)}</dd></div>)}</dl> : null}
      <p>Definición <code>{metadata.definition_sha256}</code> · contrato <code>{metadata.meaning_sha256}</code></p>
    </details>
  </article>;
}

export function ProfileBriefDetails({ brief }: { brief: ProfileBrief }) {
  const first = brief.snapshots[0]!.catalog;
  const caveats = [...new Set([...brief.national_context, ...brief.snapshots.flatMap(item => item.groups)].flatMap(group => (JSON.parse(group.meaning_json) as Meaning).provider_caveats))].sort();
  return <section className="geo-brief profile-brief" aria-label="Perfil económico retenido">
    <h3>{brief.request.title}</h3>
    <p>{brief.request.question}</p>
    <p>{brief.snapshots.map((item, index) => `${index ? "B" : "A"}: ${item.catalog.geography.name} · DIVIPOLA ${item.catalog.geography.code}`).join(" · ")}{brief.snapshots.length === 2 ? ". Las diferencias se muestran como A menos B." : ""}</p>
    {brief.request.groups.map(selected => <GroupDetails key={selected.projection_id} brief={brief} selected={selected} />)}
    <ul>{brief.limitations.map(item => <li key={item}>{item}</li>)}</ul>
    <details><summary>Advertencias del proveedor y huellas</summary>
      <ul>{caveats.map(item => <li key={item}>{item}</li>)}</ul>
      <p>Proyección retenida {first.provider_version} <code>{first.artifact_sha256}</code></p>
      <p>Vista revisada <code>{brief.sha256}</code></p>
    </details>
  </section>;
}

export function SavedProfileBrief({ payload, tenant }: { payload: Record<string, unknown>; tenant: string }) {
  const key = JSON.stringify([tenant, payload]);
  const [state, setState] = useState<{ key: string; brief: ProfileBrief | null } | null>(null);
  useLayoutEffect(() => {
    let current = true;
    setState(null);
    void validateProfileBrief(payload, { tenant })
      .then(brief => { if (current) setState({ key, brief }); })
      .catch(() => { if (current) setState({ key, brief: null }); });
    return () => { current = false; };
  }, [key, tenant]);
  if (state?.key !== key) return <p role="status">Verificando el perfil económico conservado…</p>;
  return state.brief ? <ProfileBriefDetails brief={state.brief} />
    : <p role="alert">El perfil conservado no superó la verificación; su evidencia original permanece en el caso.</p>;
}
