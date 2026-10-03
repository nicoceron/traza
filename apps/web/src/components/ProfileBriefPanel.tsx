import { useLayoutEffect, useRef, useState } from "react";
import { Link } from "@tanstack/react-router";
import { useQuery } from "@tanstack/react-query";
import type { GeographyUnit } from "../models";
import { loadMunicipalities } from "../territory-data";
import {
  previewProfileBrief, profileProjections, profileRequestSchema, readProfileCatalog, saveProfileBrief,
  type ProfileBrief, type ProfileCatalog, type ProfileGroup, type ProfileGroupSelection, type ProfileRequest,
} from "../profile-briefs";
import { reconcileWork, workPending } from "../workflows";
import { PrivateWorkspaceAccess, usePrivateWorkspace } from "./PrivateWorkspace";
import { ProfileBriefDetails } from "./ProfileBriefDetails";
import "../profile-briefs.css";

export function ProfileBriefPanel({ territory, departments }: { territory: GeographyUnit; departments: GeographyUnit[] }) {
  const { session } = usePrivateWorkspace();
  return <section className="panel profile-brief">
    <h2>Conservar perfil económico DANE en un caso</h2>
    <p>Elige medidas, periodos y dimensiones del perfil retenido; opcionalmente compáralo con otro territorio del mismo nivel. Se guardan las filas exactas y sus límites. La exportación local de la comparación pública no es un caso guardado.</p>
    <PrivateWorkspaceAccess />
    {session ? <Actions key={JSON.stringify([session.token, session.expiresAt, session.principal, territory.geography_id])}
      token={session.token} tenant={session.principal.tenant_id!} actor={session.principal.principal_id}
      allowed={["case:create", "geography:read"].every(permission => session.principal.permissions.includes(permission) || session.principal.permissions.includes("*"))}
      territory={territory} departments={departments} /> : null}
  </section>;
}

function GroupFields({ group, other, selected, disabled, onChange }: {
  group: ProfileGroup; other: ProfileGroup | null; selected: ProfileGroupSelection | null; disabled: boolean;
  onChange: (value: ProfileGroupSelection | null) => void;
}) {
  const national = group.serving_scope === "national";
  const ordered = (key: "fields" | "dimensions", values: string[]) => key === "fields"
    ? group.measures.map(item => item.field).filter(field => values.includes(field)) : [...values].sort();
  const toggle = (key: "fields" | "dimensions", value: string, checked: boolean) => {
    if (selected) onChange({ ...selected, [key]: ordered(key, checked ? [...selected[key], value] : selected[key].filter(item => item !== value)) });
  };
  const coverage = national ? `Contexto nacional: ${group.observations.length} observaciones; se conserva una sola vez.`
    : `${group.observations.length ? `${group.observations.length} observaciones en A` : "No publicado para A"}${other ? `; ${other.observations.length ? `${other.observations.length} en B` : "no publicado para B"}` : ""}. Los huecos se conservan como datos ausentes.`;
  return <fieldset disabled={disabled}>
    <legend><label><input type="checkbox" checked={selected !== null} onChange={event => onChange(event.target.checked ? { projection_id: group.projection_id, fields: [], periods: [], dimensions: [] } : null)} />{group.label}</label></legend>
    <p>{coverage}</p>
    {selected ? <>
      <fieldset><legend>Medidas</legend>{group.measures.map(measure => <label key={measure.field}><input type="checkbox" checked={selected.fields.includes(measure.field)} onChange={event => toggle("fields", measure.field, event.target.checked)} />{measure.label} · {measure.unit}</label>)}</fieldset>
      <label>Periodos (selección explícita)<select multiple size={Math.min(6, Math.max(2, group.periods.length))} value={selected.periods} onChange={event => onChange({ ...selected, periods: Array.from(event.target.selectedOptions, option => option.value).sort() })}>{group.periods.map(value => <option key={value} value={value}>{value}</option>)}</select></label>
      <div className="action-row"><button type="button" onClick={() => onChange({ ...selected, periods: [...group.periods] })}>Todos los periodos</button><button type="button" onClick={() => onChange({ ...selected, periods: [] })}>Ningún periodo</button></div>
      <p>Periodos elegidos: {selected.periods.join(", ") || "ninguno"}</p>
      {group.dimensions.length ? <fieldset><legend>Dimensiones</legend>{group.dimensions.map(item => <label key={item.value}><input type="checkbox" checked={selected.dimensions.includes(item.value)} onChange={event => toggle("dimensions", item.value, event.target.checked)} />{item.label}</label>)}</fieldset> : null}
    </> : null}
  </fieldset>;
}

function Actions({ token, tenant, actor, allowed, territory, departments }: {
  token: string; tenant: string; actor: string; allowed: boolean; territory: GeographyUnit; departments: GeographyUnit[];
}) {
  const municipal = territory.level === "municipality";
  const [otherDepartment, setOtherDepartment] = useState("");
  const [otherMunicipality, setOtherMunicipality] = useState("");
  const [catalogs, setCatalogs] = useState<{ key: string; values: ProfileCatalog[] } | null>(null);
  const [groups, setGroups] = useState<ProfileGroupSelection[]>([]);
  const [title, setTitle] = useState("");
  const [question, setQuestion] = useState("");
  const [preview, setPreview] = useState<{ key: string; brief: ProfileBrief } | null>(null);
  const [saved, setSaved] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [, refresh] = useState(0);
  const epoch = useRef(0), locked = useRef(false), requestRef = useRef("");
  const scope = { tenant, actor };
  const municipalities = useQuery({
    queryKey: ["geographies", "municipalities", otherDepartment],
    queryFn: () => loadMunicipalities(otherDepartment), enabled: municipal && Boolean(otherDepartment),
  });
  const other = municipal ? otherMunicipality : otherDepartment;
  const ids = [territory.geography_id, ...(other && other !== territory.geography_id ? [other] : [])];
  const selectionKey = JSON.stringify(ids);
  const available = catalogs?.key === selectionKey ? catalogs.values : null;
  const parsed = available ? profileRequestSchema.safeParse({
    title: title.trim(), question: question.trim(),
    selections: available.map((catalog, index) => ({ label: index ? "Territorio B" : "Territorio A", geography_id: catalog.geography.geography_id, as_of: catalog.as_of, catalog_sha256: catalog.sha256 })),
    groups: available[0]!.groups.flatMap(group => groups.filter(item => item.projection_id === group.projection_id)),
  }) : null;
  const request: ProfileRequest | null = parsed?.success && parsed.data.groups.every(item => item.fields.length && item.periods.length
    && Boolean(item.dimensions.length) === (profileProjections[item.projection_id].dimension !== null)) ? parsed.data : null;
  const requestKey = JSON.stringify([selectionKey, request]);
  requestRef.current = requestKey;
  useLayoutEffect(() => {
    locked.current = false;
    return () => { epoch.current += 1; };
  }, []);
  // Any selection, territory or session change makes an earlier review unusable.
  const reviewed = preview?.key === requestKey ? preview.brief : null;
  const run = async (action: (current: () => boolean) => Promise<void>, bound = true) => {
    if (locked.current) return;
    locked.current = true; setBusy(true); setError(""); setSaved(""); setPreview(null);
    const generation = epoch.current;
    const current = () => generation === epoch.current && (!bound || requestRef.current === requestKey);
    try { await action(current); }
    catch { if (current()) setError("No se pudo verificar el perfil con el acceso y la fuente actuales. Si un guardado quedó pendiente, reconcílialo antes de iniciar otro."); }
    finally { if (generation === epoch.current) { locked.current = false; setBusy(false); refresh(value => value + 1); } }
  };
  const changeTerritory = () => { setCatalogs(null); setGroups([]); setPreview(null); setSaved(""); setError(""); };
  return <>
    <p>Territorio A: {territory.name} · DIVIPOLA {territory.code} · {municipal ? "municipio" : "departamento"}</p>
    {!allowed ? <p>Tu acceso actual no permite preparar y guardar casos con perfiles territoriales.</p> : null}
    <fieldset disabled={busy || !allowed}>
      <legend>Territorio B opcional, del mismo nivel</legend>
      <label>{municipal ? "Departamento del municipio B" : "Departamento B"}<select value={otherDepartment} onChange={event => { changeTerritory(); setOtherDepartment(event.target.value); setOtherMunicipality(""); }}>
        <option value="">Sin segundo territorio</option>
        {departments.filter(item => municipal || item.geography_id !== territory.geography_id).map(item => <option key={item.geography_id} value={item.geography_id}>{item.name} · {item.code}</option>)}
      </select></label>
      {municipal && otherDepartment ? <label>Municipio B<select value={otherMunicipality} disabled={!municipalities.data || municipalities.isFetching || municipalities.isError} onChange={event => { changeTerritory(); setOtherMunicipality(event.target.value); }}>
        <option value="">Selecciona un municipio</option>
        {!municipalities.isError && !municipalities.isFetching ? municipalities.data?.items.filter(item => item.geography_id !== territory.geography_id).map(item => <option key={item.geography_id} value={item.geography_id}>{item.name} · {item.code}</option>) : null}
      </select></label> : null}
      {municipal && otherDepartment && municipalities.isError ? <p role="alert">No se pudo verificar la lista de municipios. <button type="button" onClick={() => void municipalities.refetch()}>Reintentar municipios</button></p> : null}
    </fieldset>
    <button className="button button-secondary" disabled={busy || !allowed || (municipal && Boolean(otherDepartment) && !otherMunicipality)} onClick={() => void run(async current => {
      setCatalogs(null); setGroups([]);
      const values: ProfileCatalog[] = [];
      for (const id of ids) values.push(await readProfileCatalog(token, id, current));
      if (current()) setCatalogs({ key: selectionKey, values });
    })}>Consultar opciones del perfil retenido</button>
    {available ? <>
      <fieldset disabled={busy}>
        <label>Título del caso<input value={title} maxLength={200} onChange={event => { setTitle(event.target.value); setSaved(""); }} /></label>
        <label>Pregunta de tu análisis<textarea value={question} maxLength={1000} onChange={event => { setQuestion(event.target.value); setSaved(""); }} /></label>
      </fieldset>
      <p>Elige cada grupo, medida, periodo y dimensión. El límite es de 2.000 filas fuente y 768 KiB de evidencia; una selección mayor se rechaza sin recortarla.</p>
      {available[0]!.groups.map(group => <GroupFields key={group.projection_id} group={group}
        other={available[1]?.groups.find(item => item.projection_id === group.projection_id) ?? null}
        selected={groups.find(item => item.projection_id === group.projection_id) ?? null} disabled={busy}
        onChange={value => { setSaved(""); setGroups(previous => [...previous.filter(item => item.projection_id !== group.projection_id), ...(value ? [value] : [])]); }} />)}
      <button className="button button-primary" disabled={busy || !request || !allowed || Boolean(workPending(scope))} onClick={() => { if (request) void run(async current => {
        const brief = await previewProfileBrief(token, scope, request, current);
        if (current()) setPreview({ key: requestKey, brief });
      }); }}>Revisar perfil antes de guardar</button>
    </> : null}
    {reviewed ? <>
      <ProfileBriefDetails brief={reviewed} />
      <button className="button button-primary" disabled={busy || !allowed} onClick={() => void run(async current => {
        const work = await saveProfileBrief(token, scope, reviewed, current);
        if (current()) setSaved(work.case_id);
      })}>Guardar revisión exacta en un caso</button>
    </> : null}
    {workPending(scope) ? <p>Hay un guardado sin confirmar. <button disabled={busy} onClick={() => void run(async current => {
      const work = await reconcileWork(token, scope, current);
      if (current()) setSaved(work.case_id);
    }, false)}>Reconciliar guardado pendiente</button></p> : null}
    {saved ? <p role="status">Caso guardado y lectura verificada. <Link to="/cases/$caseId" params={{ caseId: saved }}>Abrir caso y preparar informe</Link></p> : null}
    {error ? <p role="alert">{error}</p> : null}
  </>;
}
