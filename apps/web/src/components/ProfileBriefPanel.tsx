import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { Link } from "@tanstack/react-router";
import { useQuery } from "@tanstack/react-query";
import type { GeographyUnit } from "../models";
import { loadMunicipalities } from "../territory-data";
import {
  previewProfileBrief, profileRequestSchema, profileStatusLabels, readProfileCatalog,
  saveProfileBrief, validateProfileBrief, type ProfileBrief, type ProfileCatalog,
  type ProfileGroup, type ProfileGroupSelection, type ProfileRequest,
} from "../profile-briefs";
import { reconcileWork, workPending } from "../workflows";
import { PrivateWorkspaceAccess, usePrivateWorkspace } from "./PrivateWorkspace";
import "../geo-briefs.css";
import "../profile-briefs.css";

export function ProfileBriefDetails({ brief }: { brief: ProfileBrief }) {
  const first = brief.snapshots[0]!;
  return <section className="geo-brief profile-brief" aria-label="Perfil económico retenido">
    <h3>{brief.request.title}</h3>
    <p>{brief.request.question}</p>
    <p>{brief.snapshots.map((snapshot, i) => `${i ? "B" : "A"}: ${snapshot.catalog.geography.name} (${snapshot.catalog.geography.code})`).join(" · ")}</p>
    {brief.request.groups.map(selected => {
      const metadata = first.catalog.groups.find(group => group.projection_id === selected.projection_id)!;
      const source = [...first.groups, ...brief.national_context].find(group => group.projection_id === selected.projection_id)!;
      const meaning = JSON.parse(source.meaning_json) as {
        warnings: string[]; provider_caveats: string[];
        sources: Array<{ title: string; url: string; body_sha256: string; retrieved_on: string }>;
      };
      const national = metadata.serving_scope === "national";
      const rows = brief.rows.filter(row => row.projection_id === selected.projection_id);
      return <article key={selected.projection_id}>
        <h4>{metadata.label}</h4>
        <p>{national ? "Contexto nacional o de mercados coincidentes: una sola serie, sin atribución a los territorios." : metadata.statistical_scope !== metadata.serving_scope ? "Contexto de las ciudades capitales: no representa el departamento completo." : "Observaciones del nivel geográfico seleccionado."}</p>
        <div className="geo-brief-table" role="region" tabIndex={0} aria-label={`${metadata.label}: tabla desplazable`}>
          <table><caption>Periodos y dimensiones elegidos; sin sustitución de datos ausentes</caption>
            <thead><tr><th>Periodo y dimensión</th><th>Medida</th><th>{national ? "Contexto" : "A"}</th>{!national && brief.snapshots.length === 2 ? <><th>B</th><th>A menos B</th></> : null}<th>Unidad y alcance</th></tr></thead>
            <tbody>{rows.flatMap(row => row.values.map(value => {
              const measure = metadata.measures.find(item => item.field === value.field)!;
              const dimension = metadata.dimensions.find(item => item.value === row.dimension)?.label;
              return <tr key={JSON.stringify([row.period, row.dimension, value.field])}>
                <th>{row.period}{dimension ? ` · ${dimension}` : ""}</th><td>{measure.label}</td>
                <td>{value.left ?? "Sin dato"}</td>
                {!national && brief.snapshots.length === 2 ? <><td>{value.right ?? "Sin dato"}</td><td>{value.difference === null ? "No comparable" : `${value.difference} ${measure.difference_unit}`}</td></> : null}
                <td>{measure.unit}<br />{profileStatusLabels[value.status]}</td>
              </tr>;
            }))}</tbody>
          </table>
        </div>
        <ul>{[...meaning.warnings, ...meaning.provider_caveats].map((item, index) => <li key={index}>{item}</li>)}</ul>
        <details><summary>Procedencia registrada y contrato exacto</summary>
          {meaning.sources.map(source => <p key={source.url}><a href={source.url} target="_blank" rel="noreferrer">{source.title}</a> · registro {source.retrieved_on}<br />SHA-256 registrado del cuerpo <code>{source.body_sha256}</code></p>)}
          <p>Contrato <code>{metadata.meaning_sha256}</code></p>
          {source.supplement_json !== "{}" ? <pre className="work-json">{JSON.stringify(JSON.parse(source.supplement_json), null, 2)}</pre> : null}
        </details>
      </article>;
    })}
    <ul>{brief.limitations.map(item => <li key={item}>{item}</li>)}</ul>
    <p>Proyección retenida <code>{first.catalog.artifact_sha256}</code></p>
    <p>Vista revisada <code>{brief.sha256}</code></p>
  </section>;
}

export function SavedProfileBrief({ payload, tenant }: { payload: Record<string, unknown>; tenant: string }) {
  const [verified, setVerified] = useState<{ payload: unknown; tenant: string; value: ProfileBrief } | null>(null);
  const [error, setError] = useState(false);
  useEffect(() => {
    let current = true;
    setVerified(null); setError(false);
    void validateProfileBrief(payload, { tenant }).then(value => {
      if (current) setVerified({ payload, tenant, value });
    }).catch(() => { if (current) setError(true); });
    return () => { current = false; };
  }, [payload, tenant]);
  return verified?.payload === payload && verified.tenant === tenant
    ? <ProfileBriefDetails brief={verified.value} />
    : <p role={error ? "alert" : "status"}>{error ? "El perfil retenido no superó la verificación; la evidencia original permanece en el caso." : "Verificando perfil económico retenido…"}</p>;
}

export function ProfileBriefPanel({ selected, departments }: { selected?: GeographyUnit; departments: GeographyUnit[] }) {
  const { session } = usePrivateWorkspace();
  return <section className="panel profile-brief">
    <h2>Conservar perfil económico y comparación</h2>
    <p>Elige medidas, periodos y dimensiones de los perfiles publicados. Se guardan los registros exactos y sus límites en un caso; las series nacionales quedan separadas.</p>
    <PrivateWorkspaceAccess />
    {session ? <Actions key={JSON.stringify([session.token, session.principal, selected?.geography_id])}
      token={session.token} tenant={session.principal.tenant_id!} actor={session.principal.principal_id}
      canCreate={session.principal.permissions.some(permission => permission === "case:create" || permission === "*")}
      selected={selected} departments={departments} /> : null}
  </section>;
}
function GroupFields({ group, selected, disabled, onChange }: {
  group: ProfileGroup; selected?: ProfileGroupSelection; disabled: boolean;
  onChange: (value: ProfileGroupSelection | undefined) => void;
}) {
  const toggle = (key: "fields" | "periods" | "dimensions", value: string, checked: boolean) => {
    if (!selected) return;
    onChange({ ...selected, [key]: checked ? [...selected[key], value] : selected[key].filter(item => item !== value) });
  };
  return <fieldset disabled={disabled}>
    <legend><label><input type="checkbox" checked={Boolean(selected)} onChange={event => onChange(event.target.checked ? { projection_id: group.projection_id, fields: [], periods: [], dimensions: [] } : undefined)} />{group.label}</label></legend>
    <p>{group.available_rows} filas retenidas en A; los huecos se conservan como «Sin dato».</p>
    {selected ? <>
      <fieldset><legend>Medidas explícitas</legend>{group.measures.map(measure => <label key={measure.field}><input type="checkbox" checked={selected.fields.includes(measure.field)} onChange={event => toggle("fields", measure.field, event.target.checked)} />{measure.label} · {measure.unit}</label>)}</fieldset>
      <label>Periodos (selección múltiple explícita)<select multiple size={Math.min(6, Math.max(2, group.periods.length))} value={selected.periods} onChange={event => onChange({ ...selected, periods: Array.from(event.target.selectedOptions, option => option.value) })}>{group.periods.map(value => <option key={value} value={value}>{value}</option>)}</select></label>
      <p>Periodos seleccionados: {selected.periods.join(", ") || "Ninguno"}</p>
      {group.dimensions.length ? <fieldset><legend>Dimensiones explícitas</legend>{group.dimensions.map(dimension => <label key={dimension.value}><input type="checkbox" checked={selected.dimensions.includes(dimension.value)} onChange={event => toggle("dimensions", dimension.value, event.target.checked)} />{dimension.label}</label>)}</fieldset> : null}
    </> : null}
  </fieldset>;
}
function Actions({ token, tenant, actor, canCreate, selected, departments }: {
  token: string; tenant: string; actor: string; canCreate: boolean;
  selected?: GeographyUnit; departments: GeographyUnit[];
}) {
  const [otherDepartment, setOtherDepartment] = useState("");
  const [otherMunicipality, setOtherMunicipality] = useState("");
  const [catalogs, setCatalogs] = useState<{ key: string; values: ProfileCatalog[] } | null>(null);
  const [groups, setGroups] = useState<ProfileGroupSelection[]>([]);
  const [title, setTitle] = useState("");
  const [question, setQuestion] = useState("");
  const [preview, setPreview] = useState<{ key: string; value: ProfileBrief } | null>(null);
  const [saved, setSaved] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [, redraw] = useState(0);
  const epoch = useRef(0), lock = useRef(false), currentKey = useRef("");
  const municipal = selected?.level === "municipality";
  const municipalityQuery = useQuery({
    queryKey: ["geographies", "municipalities", otherDepartment],
    queryFn: () => loadMunicipalities(otherDepartment), enabled: municipal && Boolean(otherDepartment),
  });
  const other = municipal ? otherMunicipality : otherDepartment;
  const ids = selected ? [selected.geography_id, ...(other && other !== selected.geography_id ? [other] : [])] : [];
  const selectionKey = JSON.stringify(ids);
  const available = catalogs?.key === selectionKey ? catalogs.values : null;
  let request: ProfileRequest | null = null;
  if (available) {
    const parsed = profileRequestSchema.safeParse({
      title: title.trim(), question: question.trim(), groups,
      selections: available.map((catalog, i) => ({
        label: i ? "Territorio B" : "Territorio A", geography_id: catalog.geography.geography_id,
        as_of: catalog.as_of, catalog_sha256: catalog.sha256,
      })),
    });
    if (parsed.success && parsed.data.groups.every(group => {
      const metadata = available[0]!.groups.find(item => item.projection_id === group.projection_id);
      return metadata && Boolean(metadata.dimensions.length) === Boolean(group.dimensions.length);
    })) request = parsed.data;
  }
  const requestKey = JSON.stringify([selectionKey, request]);
  currentKey.current = requestKey;
  useLayoutEffect(() => {
    lock.current = false;
    return () => { epoch.current += 1; lock.current = true; };
  }, []);
  const run = async (action: (current: () => boolean) => Promise<void>, bound = true) => {
    if (lock.current) return;
    lock.current = true; setBusy(true); setError(""); setSaved(""); setPreview(null);
    const generation = epoch.current;
    const current = () => generation === epoch.current && (!bound || currentKey.current === requestKey);
    try { await action(current); }
    catch { if (current()) { setCatalogs(null); setError("No se pudo verificar el perfil con las fuentes y el acceso actuales. Si un guardado quedó pendiente, recupera su recibo antes de repetirlo."); } }
    finally { if (generation === epoch.current) { lock.current = false; setBusy(false); redraw(value => value + 1); } }
  };
  const changeTerritory = () => { setCatalogs(null); setGroups([]); setPreview(null); setSaved(""); };
  const reviewed = preview?.key === requestKey ? preview.value : null;
  const scope = { tenant, actor };
  return <>
    {selected ? <p>Territorio A: {selected.name} · {selected.code} · {municipal ? "municipio" : "departamento"}</p> : <p>Selecciona primero un departamento o municipio en los controles territoriales.</p>}
    <fieldset disabled={busy || !selected}>
      <legend>Territorio B opcional, del mismo nivel</legend>
      <label>{municipal ? "Departamento del municipio B" : "Departamento B"}<select value={otherDepartment} onChange={event => { changeTerritory(); setOtherDepartment(event.target.value); setOtherMunicipality(""); }}><option value="">Sin segundo territorio</option>{departments.filter(item => municipal || item.geography_id !== selected?.geography_id).map(item => <option key={item.geography_id} value={item.geography_id}>{item.name}</option>)}</select></label>
      {municipal && otherDepartment ? <label>Municipio B<select value={otherMunicipality} disabled={municipalityQuery.isPending || municipalityQuery.isError} onChange={event => { changeTerritory(); setOtherMunicipality(event.target.value); }}><option value="">Selecciona un municipio</option>{!municipalityQuery.isError ? municipalityQuery.data?.items.filter(item => item.geography_id !== selected?.geography_id).map(item => <option key={item.geography_id} value={item.geography_id}>{item.name}</option>) : null}</select></label> : null}
      {municipalityQuery.isError && municipal && otherDepartment ? <p role="alert">No se pudo verificar la lista de municipios. <button onClick={() => void municipalityQuery.refetch()}>Reintentar municipios</button></p> : null}
    </fieldset>
    <button disabled={busy || !ids.length || municipal && Boolean(otherDepartment) && !otherMunicipality} onClick={() => void run(async current => {
      setCatalogs(null); setGroups([]);
      const values: ProfileCatalog[] = [];
      for (const id of ids) values.push(await readProfileCatalog(token, id, current));
      if (current()) setCatalogs({ key: selectionKey, values });
    })}>Verificar opciones del perfil retenido</button>
    {available ? <>
      <label>Título<input value={title} maxLength={200} disabled={busy} onChange={event => setTitle(event.target.value)} /></label>
      <label>Pregunta<textarea value={question} maxLength={1000} disabled={busy} onChange={event => setQuestion(event.target.value)} /></label>
      <p>Elige cada medida, periodo y dimensión. Máximo 2.000 filas fuente y 768 KiB de evidencia completa; una selección que exceda el límite se rechaza sin guardar.</p>
      {available[0]!.groups.map(group => <GroupFields key={group.projection_id} group={group} selected={groups.find(item => item.projection_id === group.projection_id)} disabled={busy} onChange={value => {
        setGroups(previous => value ? [...previous.filter(item => item.projection_id !== group.projection_id), value] : previous.filter(item => item.projection_id !== group.projection_id));
      }} />)}
      <button disabled={busy || !request || !canCreate || Boolean(workPending(scope))} onClick={() => { if (request) void run(async current => {
        const value = await previewProfileBrief(token, scope, request, current);
        if (current()) setPreview({ key: requestKey, value });
      }); }}>Revisar perfil antes de guardar</button>
    </> : null}
    {reviewed ? <><ProfileBriefDetails brief={reviewed} /><button disabled={busy || !canCreate || Boolean(workPending(scope))} onClick={() => void run(async current => {
      const work = await saveProfileBrief(token, scope, reviewed, current);
      if (current()) setSaved(work.case_id);
    })}>Guardar revisión exacta en un caso</button></> : null}
    {workPending(scope) ? <p>Hay un guardado pendiente. <button disabled={busy} onClick={() => void run(async current => {
      const work = await reconcileWork(token, scope, current);
      if (current()) setSaved(work.case_id);
    }, false)}>Recuperar recibo del guardado</button></p> : null}
    {saved ? <p role="status">Caso y revisión verificados. <Link to="/cases/$caseId" params={{ caseId: saved }}>Abrir caso y preparar informe</Link></p> : null}
    {error ? <p role="alert">{error}</p> : null}
  </>;
}
