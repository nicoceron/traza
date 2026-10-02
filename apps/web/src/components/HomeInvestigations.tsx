import { useEffect, useState } from "react";
import { Link } from "@tanstack/react-router";
import { investigationLink, listInvestigations, runStateLabels, type InvestigationPage } from "../investigations";
import { Badge, Panel } from "./ui";

export type HomeInvestigationLoad = { state: "loading" } | { state: "failed" } | { state: "ready"; page: InvestigationPage };
const when = (value: string) => new Date(value).toLocaleString("es-CO", { dateStyle: "medium", timeStyle: "short" });

export function HomeInvestigationContent({ load, canRead, onRefresh, onNext, onFirst, first }: {
  load: HomeInvestigationLoad; canRead: boolean; onRefresh: () => void; onNext: (cursor: string) => void; onFirst: () => void; first: boolean;
}) {
  return <Panel title="Investigaciones guardadas" subtitle="Hasta cinco por página, ordenadas por creación de la investigación. Se muestra su última ejecución guardada; no es una cola global de ejecuciones pendientes.">
    {!canRead ? <p>Tu rol no incluye acceso a investigaciones de esta organización.</p> : <>
      {load.state === "loading" ? <p role="status">Consultando investigaciones guardadas…</p> : null}
      {load.state === "failed" ? <p role="alert">No se pudieron verificar las investigaciones. No se muestra contenido anterior; esto no significa que no haya trabajo guardado.</p> : null}
      {load.state === "ready" ? load.page.items.length ? <ul className="home-list">{load.page.items.map(item => <li key={item.investigation_id}>
        <Link {...investigationLink(item.investigation_id, item.latest_run?.run_id)}>{item.title}</Link>
        <small>Plan v{item.latest_run?.plan_version ?? item.latest_plan_version} · {item.latest_run ? `ejecución iniciada por ${item.latest_run.created_by} · actualizada ${when(item.latest_run.updated_at)}` : `investigación creada por ${item.created_by} · ${when(item.created_at)}`}</small>
        <Badge tone="info">{item.latest_run ? runStateLabels[item.latest_run.state] : "Plan sin ejecutar"}</Badge>
        <small>{item.latest_run ? "Abre la ejecución para verificar su estado actual y los controles disponibles." : "Abre el plan aprobado para revisarlo antes de iniciar una ejecución."}</small>
      </li>)}</ul> : <p>{first ? "No hay investigaciones guardadas accesibles en esta organización." : "No hay más investigaciones accesibles en esta página."}</p> : null}
      <div className="action-row">
        <button type="button" className="button button-secondary" disabled={load.state === "loading"} onClick={onRefresh}>Actualizar investigaciones</button>
        {!first ? <button type="button" className="button button-secondary" onClick={onFirst}>Volver a las más recientes</button> : null}
        {load.state === "ready" && load.page.next_cursor ? <button type="button" className="button button-secondary" onClick={() => onNext(load.page.next_cursor!)}>Siguientes investigaciones</button> : null}
      </div>
    </>}
    <Link to="/investigations" search={{ q: "", tab: "investigation" }}>Abrir investigaciones</Link>
  </Panel>;
}

/** Parent is remounted on actor, token, tenant and session expiry changes. */
export function HomeInvestigations({ token, canRead }: { token: string; canRead: boolean }) {
  const [cursor, setCursor] = useState<string | null>(null), [attempt, setAttempt] = useState(0);
  const request = JSON.stringify([cursor, attempt, canRead]);
  const [result, setResult] = useState<{ request: string; load: HomeInvestigationLoad } | null>(null);
  const load: HomeInvestigationLoad = result?.request === request ? result.load : { state: "loading" };
  useEffect(() => {
    let active = true;
    if (canRead) void listInvestigations(token, cursor, 5).then(page => { if (active) setResult({ request, load: { state: "ready", page } }); }).catch(() => { if (active) setResult({ request, load: { state: "failed" } }); });
    return () => { active = false; };
  }, [token, canRead, cursor, request]);
  const refresh = (next = cursor) => { setCursor(next); setAttempt(value => value + 1); };
  return <HomeInvestigationContent load={load} canRead={canRead} onRefresh={() => refresh()} onNext={refresh} onFirst={() => refresh(null)} first={!cursor} />;
}
