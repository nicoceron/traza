import { useEffect, useState } from "react";
import { Link } from "@tanstack/react-router";
import { investigationLink } from "../investigations";
import { readUnfinished, runKindLabels, runKinds, type PendingRun, type RunKind, type RunScope, type UnfinishedPage } from "../unfinished-work";
import { Badge, Panel } from "./ui";

export type RunLoad = { state: "loading" } | { state: "failed" } | { state: "ready"; page: UnfinishedPage };
const when = (value: string) => new Date(value).toLocaleString("es-CO", { dateStyle: "medium", timeStyle: "short" });
function RunLink({ item }: { item: PendingRun }) {
  if (item.kind === "investigation") return <Link {...investigationLink(item.investigation_id, item.resource_id)}>{item.title}</Link>;
  if (item.kind === "case_report") return <Link to="/cases/$caseId" params={{ caseId: item.case_id }} search={{ tenant: item.tenant_id, report: item.resource_id }}>{item.title}</Link>;
  return <Link to="/work" search={item.kind === "batch" ? { tenant: item.tenant_id, tab: "batches", batch: item.resource_id } : { tenant: item.tenant_id, tab: "watches", watch: item.watch_id, dispatch: item.resource_id }}>{item.title}</Link>;
}
export function HomeUnfinishedContent({ load, kind, first, canRead, onKind, onRefresh, onNext, onFirst }: { load: RunLoad; kind: RunKind | ""; first: boolean; canRead: boolean; onKind: (kind: RunKind | "") => void; onRefresh: () => void; onNext: (cursor: string) => void; onFirst: () => void }) {
  return <Panel title="Ejecuciones pendientes" subtitle="Investigaciones, lotes, ocurrencias programadas e informes de caso accesibles; orden por creación de la ejecución. No incluye trabajos de administración ni agentes temporales.">
    {!canRead ? <p>Tu rol no permite consultar estas ejecuciones.</p> : <>
      <label className="work-field">Tipo de ejecución<select value={kind} onChange={event => onKind(event.target.value as RunKind | "")}><option value="">Todos los tipos accesibles</option>{runKinds.map(value => <option key={value} value={value}>{runKindLabels[value]}</option>)}</select></label>
      {load.state === "loading" ? <p role="status">Verificando ejecuciones pendientes…</p> : null}
      {load.state === "failed" ? <p role="alert">No se pudo verificar esta página. No se conserva contenido anterior; un error no significa que no haya trabajo.</p> : null}
      {load.state === "ready" ? <>{load.page.items.length ? <ul className="home-list">{load.page.items.map(item => <li key={`${item.kind}:${item.resource_id}`}>
        <RunLink item={item} /><Badge tone="info">{item.state === "running" ? "En ejecución" : "En cola"}</Badge>
        <small>{runKindLabels[item.kind]} · creada {when(item.created_at)} · {item.updated_at ? `actualizada ${when(item.updated_at)}` : "actualización no registrada"}</small>
        <small>{item.owner_id ? `${item.owner_basis === "creator" ? "Iniciada por" : item.owner_basis === "requester" ? "Solicitada por" : "Responsable de la ocurrencia"} ${item.owner_id}` : "Responsable único no registrado"} · <code>{item.resource_id}</code></small>
        {item.kind === "watch" ? <small>Programada {when(item.due_at)} · intento {item.attempt}{item.configuration_current ? "" : " · la configuración cambió; consulta el estado de esta ocurrencia"}</small> : null}
        {item.kind === "case_report" ? <small>Revisión exacta del caso: {item.revision}</small> : null}
      </li>)}</ul> : <p>{first ? "No hay ejecuciones pendientes accesibles para este filtro." : "No quedan ejecuciones pendientes accesibles en esta página."}</p>}
        <p className="muted">Cada página verifica estado y acceso actuales; una ejecución puede salir de la lista al terminar. Las nuevas aparecen al volver al inicio. No se presenta un total. Abrir una fila no inicia ni reanuda trabajo.</p>
      </> : null}
      <div className="action-row"><button className="button button-secondary" type="button" disabled={load.state === "loading"} onClick={onRefresh}>Actualizar ejecuciones</button>{!first ? <button className="button button-secondary" type="button" onClick={onFirst}>Volver al inicio</button> : null}{load.state === "ready" && load.page.next_cursor ? <button className="button button-secondary" type="button" onClick={() => onNext(load.page.next_cursor!)}>Siguiente página de ejecuciones</button> : null}</div>
    </>}
  </Panel>;
}
/** Request identity hides an old response during render, before effect cleanup runs. */
export function visibleRunLoad(result: { request: string; load: RunLoad } | null, request: string): RunLoad { return result?.request === request ? result.load : { state: "loading" }; }
export function HomeUnfinished({ token, scope, canRead }: { token: string; scope: RunScope; canRead: boolean }) {
  const [kind, setKind] = useState<RunKind | "">(""), [cursor, setCursor] = useState<string | undefined>(), [attempt, setAttempt] = useState(0);
  const [result, setResult] = useState<{ request: string; load: RunLoad } | null>(null);
  const request = JSON.stringify([token, scope.tenant, scope.actor, canRead, kind, cursor, attempt]);
  useEffect(() => {
    const abort = new AbortController();
    if (canRead) void readUnfinished(token, scope, kind || undefined, cursor, 5, abort.signal).then(page => { if (!abort.signal.aborted) setResult({ request, load: { state: "ready", page } }); }).catch(() => { if (!abort.signal.aborted) setResult({ request, load: { state: "failed" } }); });
    return () => abort.abort();
  }, [request]);
  const refresh = (next = cursor) => { setCursor(next); setAttempt(value => value + 1); };
  return <HomeUnfinishedContent load={visibleRunLoad(result, request)} kind={kind} first={!cursor} canRead={canRead} onKind={value => { setKind(value); setCursor(undefined); setAttempt(v => v + 1); }} onRefresh={() => refresh()} onFirst={() => { setCursor(undefined); setAttempt(v => v + 1); }} onNext={refresh} />;
}
