import { HomeUnfinished } from "./HomeUnfinished";
import { HomeInvestigations } from "./HomeInvestigations";
import { changeLink } from "../change-links";
import { useEffect, useState, type ReactNode } from "react";
import { Link } from "@tanstack/react-router";
import { caseLink, defaultLibraryFilters, readLibrary, type LibraryItem } from "../case-library";
import { draftLabel, listDrafts } from "../drafts";
import { repeatLabels } from "../repeated-work";
import { readChangeInbox, defaultChangeFilters } from "../change-inbox";
import { defaultQueueFilters, reviewQueue, type QueueItem } from "../review-queue";
import { kindLabels, labels } from "../workflows";
import { usePrivateWorkspace } from "./PrivateWorkspace";
import { Badge, Panel } from "./ui";

type Load<T> = { state: "loading" } | { state: "ready"; value: T } | { state: "failed" };
function useLoad<T>(read: () => Promise<T>, key: string): [Load<T>, () => void] {
  const [value, setValue] = useState<Load<T>>({ state: "loading" }), [attempt, setAttempt] = useState(0);
  useEffect(() => {
    let active = true; setValue({ state: "loading" });
    void read().then(result => { if (active) setValue({ state: "ready", value: result }); }).catch(() => { if (active) setValue({ state: "failed" }); });
    return () => { active = false; };
  }, [key, attempt]); // The key names the actor and query; read is recreated each render.
  return [value, () => setAttempt(count => count + 1)];
}
const priorities = { mandatory_evidence: "Falta evidencia obligatoria vigente", candidate_findings: "Coincidencias candidatas por revisar", routine: "Revisión ordinaria" };
const when = (value: string) => new Date(value).toLocaleString("es-CO", { dateStyle: "medium", timeStyle: "short" });
const today = () => new Date().toISOString().slice(0, 10);

function Section<T>({ title, subtitle, load, retry, empty, more, children }: { title: string; subtitle: string; load: Load<T>; retry: () => void; empty: (value: T) => boolean; more?: ReactNode; children: (value: T) => ReactNode }) {
  return <Panel title={title} subtitle={subtitle}>
    {load.state === "loading" ? <p role="status">Consultando…</p> : null}
    {load.state === "failed" ? <p role="alert">No se pudo consultar esta sección; eso no significa que esté vacía. <button type="button" className="button button-secondary" onClick={retry}>Reintentar</button></p> : null}
    {load.state === "ready" ? empty(load.value) ? <p>Nada pendiente en esta sección.</p> : children(load.value) : null}
    {more}
  </Panel>;
}

/** S03 returning-user home: only the actor's authorized, actually retained work. */
export function HomeWork() {
  const { session } = usePrivateWorkspace();
  const principal = session!.principal, token = session!.token, tenant = principal.tenant_id!, actor = principal.principal_id;
  const reviewer = principal.permissions.includes("*") || principal.permissions.includes("case:review");
  const key = `${tenant}:${actor}:${token}`;
  const [recent, retryRecent] = useLoad(() => readLibrary(token, defaultLibraryFilters, null, 5), key);
  const [drafts, retryDrafts] = useLoad(() => listDrafts(token, null, 5), key);
  const [attention, retryAttention] = useLoad(() => reviewQueue(token, tenant, { ...defaultQueueFilters, assignment: "mine" }), key);
  const [assigned, retryAssigned] = useLoad(() => reviewQueue(token, tenant, { ...defaultQueueFilters, assignment: "assigned", acknowledged: "all" }), key);
  const [decisions, retryDecisions] = useLoad(() => reviewer ? reviewQueue(token, tenant, { ...defaultQueueFilters, assignment: "all", review_state: "pending" }) : Promise.resolve(null), `${key}:${reviewer}`);
  const [changes, retryChanges] = useLoad(() => readChangeInbox(token, { tenant, principal: actor }, defaultChangeFilters, undefined, 5), key);
  const firstRun = recent.state === "ready" && !recent.value.items.length && drafts.state === "ready" && !drafts.value.items.length;
  const firstCaseGuide = firstRun ? <Panel title="Aún no hay casos ni borradores" subtitle="Puedes crear tu primer caso y consultar las demás secciones de trabajo guardado.">
    <p>Empieza con una decisión soportada. Cada flujo guarda un caso privado con su alcance, evidencia y responsable.</p>
    <ul className="principle-list">
      <li><Link to="/customers">Encontrar compradores públicos</Link>: planes, procesos o contratos publicados para una frase literal y un año.</li>
      <li><Link to="/suppliers">Buscar proveedores por razón social o NIT</Link> y comparar hasta diez candidatos elegidos.</li>
      <li><Link to="/screening" search={{ q: "", entity: undefined, tab: "overview" }}>Revisar una relación</Link> con verificaciones por fuente y una decisión responsable.</li>
      <li><Link to="/markets" search={{ department: undefined, municipality: undefined }}>Analizar un territorio</Link> con contexto oficial; no es demanda de productos.</li>
    </ul>
  </Panel> : null;
  const tasks = (items: QueueItem[]) => items.flatMap(item => item.tasks.filter(task => task.owner === actor).map(task => ({ item, task }))).sort((a, b) => (a.task.due_date ?? "9999").localeCompare(b.task.due_date ?? "9999")).slice(0, 8);
  return <div className="home-work">
    {firstCaseGuide}
    <HomeUnfinished key={JSON.stringify(principal.permissions)} token={token} scope={{ tenant, actor }} canRead={principal.permissions.some(value => ["*", "case:read", "investigation:read"].includes(value))} />
    <HomeInvestigations token={token} canRead={principal.permissions.includes("*") || principal.permissions.includes("investigation:read")} />
    <Section title="Requiere tu atención" subtitle="Casos a tu cargo o con tareas tuyas, priorizados según la regla de la política de cada caso; no es un nivel de riesgo." load={attention} retry={retryAttention} empty={value => !value.items.length} more={<Link to="/review-queue">Abrir la cola de revisión</Link>}>
      {value => <ul className="home-list">{value.items.slice(0, 5).map(item => <li key={item.case_id}><Link {...caseLink(item)}>{item.title}</Link><small>{priorities[item.priority]} · {kindLabels[item.kind]} · revisión {item.revision}{item.overdue_tasks ? ` · ${item.overdue_tasks} tareas vencidas` : ""}</small></li>)}</ul>}
    </Section>
    <Section title="Tareas asignadas a ti" subtitle="Tareas abiertas de la revisión actual de cada caso." load={assigned} retry={retryAssigned} empty={value => !tasks(value.items).length}>
      {value => <ul className="home-list">{tasks(value.items).map(({ item, task }) => <li key={`${item.case_id}:${task.task_id}`}><Link {...caseLink(item)}>{task.title || "Tarea sin título"}</Link><small>{item.title} · {task.due_date ? `vence ${task.due_date}` : "sin fecha"}</small>{task.due_date && task.due_date < today() ? <Badge tone="warning">Vencida</Badge> : null}</li>)}</ul>}
    </Section>
    {reviewer ? <Section title="Decisiones pendientes" subtitle="Casos de la organización sin decisión registrada; aprobar requiere otro revisor y evidencia vigente." load={decisions} retry={retryDecisions} empty={value => !value?.items.length}>
      {value => <ul className="home-list">{value!.items.slice(0, 5).map(item => <li key={item.case_id}><Link {...caseLink(item)}>{item.title}</Link><small>{priorities[item.priority]} · responsable {item.owner}</small></li>)}</ul>}
    </Section> : null}
    <Section title="Borradores recuperables" subtitle="Cambios sin guardar que se conservan solo para ti durante 7 días." load={drafts} retry={retryDrafts} empty={value => !value.items.length} more={<Link to="/cases">Ver todos los borradores</Link>}>
      {value => <ul className="home-list">{value.items.map(item => <li key={item.draft_id}><Link to="/drafts/$draftId" params={{ draftId: item.draft_id }}>{item.label || draftLabel(item.target)}</Link><small>{draftLabel(item.target)} · guardado {when(item.updated_at)}</small></li>)}</ul>}
    </Section>
    <Section title="Cambios de evidencia sin reconocer" subtitle="Detectados por vigilancias; una fuente no disponible no se registra como cambio." load={changes} retry={retryChanges} empty={value => !value.items.length} more={<Link to="/work" search={{ tab: "changes" }}>Abrir buzón de cambios</Link>}>
      {value => <><ul className="home-list">{value.items.map(item => <li key={item.change_id}><Link {...changeLink(tenant, item.change_id)}>{repeatLabels[item.kind] ?? item.kind}: {item.changed.length + item.added.length + item.removed.length} elementos</Link><small>{when(item.created_at)}{item.unknown.length ? ` · ${item.unknown.length} sin determinar` : ""}</small></li>)}</ul>{value.next_cursor ? <p className="muted">Hay más cambios sin reconocer en Trabajo recurrente.</p> : null}</>}
    </Section>
    <Section title="Casos recientes" subtitle="Últimos casos actualizados en tu organización." load={recent} retry={retryRecent} empty={value => !value.items.length} more={<Link to="/cases">Abrir biblioteca de casos</Link>}>
      {value => <ul className="home-list">{value.items.map((item: LibraryItem) => <li key={item.case_id}><Link {...caseLink(item)}>{item.title}</Link><small>{item.kind === "case" ? "Caso" : kindLabels[item.kind]} · {labels[item.status] ?? item.status}{item.owner === actor ? " · a tu cargo" : ""} · {when(item.updated_at)}</small></li>)}</ul>}
    </Section>
  </div>;
}
