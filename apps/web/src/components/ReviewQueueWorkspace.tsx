import { useEffect,useRef,useState } from "react";
import { Link } from "@tanstack/react-router";
import { Panel } from "./ui";
import { PrivateWorkspaceAccess,usePrivateWorkspace } from "./PrivateWorkspace";
import { acknowledgeQueueItem,defaultQueueFilters,priorityRuleLabels,reviewQueue,type QueueFilters,type QueueItem,type QueuePage } from "../review-queue";
import { findingRoutePath } from "../finding-links";

const priorities={mandatory_evidence:"Falta evidencia obligatoria vigente",candidate_findings:"Coincidencias candidatas por revisar",routine:"Revisión ordinaria"};
const decisions={pending:"Pendiente",needs_information:"Falta información",conditionally_approved:"Aprobación condicional",approved:"Aprobado",declined:"No continuar",expired:"Vencido"};
export function ReviewQueueWorkspace(){
  const {session}=usePrivateWorkspace(); const principal=session?.principal; const tenant=principal?.tenant_id??"";
  const [filters,setFilters]=useState<QueueFilters>({...defaultQueueFilters});const [applied,setApplied]=useState<QueueFilters>({...defaultQueueFilters});
  const [page,setPage]=useState<QueuePage|null>(null);const [cursors,setCursors]=useState<(string|null)[]>([null]);const [busy,setBusy]=useState(false);const [message,setMessage]=useState("");
  const epoch=useRef(0);const pending=useRef(new Map<string,string>());const identity=principal?`${tenant}:${principal.principal_id}`:"";
  useEffect(()=>{epoch.current+=1;setPage(null);setCursors([null]);setFilters({...defaultQueueFilters});setApplied({...defaultQueueFilters});setMessage("");setBusy(false);pending.current.clear();return()=>{epoch.current+=1;};},[identity]);
  const load=async(selected:QueueFilters,history:(string|null)[])=>{
    if(!session)return false;const attempt=++epoch.current;setBusy(true);setMessage("");
    try{const result=await reviewQueue(session.token,tenant,selected,history.at(-1)??null);if(attempt===epoch.current){setPage(result);setApplied(selected);setCursors(history);return true;}}
    catch(failure){if(attempt===epoch.current)setMessage(failure instanceof Error&&failure.message==="REVIEW_QUEUE_INDEX_PENDING"?"La biblioteca completa todavía se está preparando. La cola se mostrará cuando termine la indexación verificada.":"No se pudo consultar la cola. Si la página venció o el trabajo cambió, actualiza desde el inicio.");}
    finally{if(attempt===epoch.current)setBusy(false);}
    return false;
  };
  const acknowledge=async(item:QueueItem)=>{
    if(!session)return;const attempt=epoch.current;setBusy(true);setMessage("");const identityKey=`${item.case_id}:${item.revision}:${item.attention_sha256}`;
    let key=pending.current.get(identityKey);if(!key){key=crypto.randomUUID();pending.current.set(identityKey,key);}
    try{await acknowledgeQueueItem(session.token,tenant,principal!.principal_id,item,key);if(attempt!==epoch.current)return;pending.current.delete(identityKey);if(await load(applied,[null]))setMessage("Versión marcada como vista. Esto no cambia su decisión; una revisión o un vencimiento nuevo vuelve a requerir atención.");}
    catch{if(attempt===epoch.current)setMessage("No se confirmó el acuse. Reintenta sobre la misma versión o actualiza la cola si cambió el caso o su vigencia.");}
    finally{if(attempt===epoch.current)setBusy(false);}
  };
  if(!session)return <PrivateWorkspaceAccess/>;
  const dirtyFilters=JSON.stringify(filters)!==JSON.stringify(applied);
  const canWrite=principal!.permissions.includes("*")||principal!.permissions.includes("case:write");
  return <Panel title="Pendientes y biblioteca de trabajo">
    <p>Cada caso se ordena con la regla de prioridad de la política publicada que tiene fijada; sin política se usa la regla «{priorityRuleLabels["mandatory_gaps_then_candidate_findings_then_routine/1"].name}». Las tres categorías (evidencia obligatoria faltante o vencida, coincidencias candidatas pendientes y revisión ordinaria) se ordenan según esa regla; los empates muestran primero la revisión guardada más reciente y luego el identificador del caso. Esta prioridad organiza el trabajo: no representa un nivel de riesgo, una identidad confirmada ni una decisión automática.</p>
    <p>Incluye todos los flujos guardados que puedes consultar. Las asignaciones y fechas provienen de las tareas del caso; cambia responsables dentro del caso para conservar su historial.</p>
    <form className="case-search" onSubmit={event=>{event.preventDefault();void load({...filters},[null]);}}>
      <label>Buscar título<input value={filters.query} maxLength={120} onChange={event=>setFilters({...filters,query:event.target.value})}/></label>
      <label>Asignación<select value={filters.assignment} onChange={event=>setFilters({...filters,assignment:event.target.value as QueueFilters["assignment"]})}><option value="mine">Mis casos o tareas</option><option value="owned">Soy responsable del caso</option><option value="assigned">Tengo tareas abiertas</option><option value="all">Toda la biblioteca autorizada</option></select></label>
      <label>Tipo<select value={filters.kind} onChange={event=>setFilters({...filters,kind:event.target.value as QueueFilters["kind"]})}><option value="">Todos</option><option value="opportunity">Oportunidad</option><option value="shortlist">Comparación de proveedores</option><option value="relationship">Relación</option><option value="market">Mercado</option></select></label>
      <label>Responsable exacto (opcional)<input value={filters.owner} maxLength={160} onChange={event=>setFilters({...filters,owner:event.target.value})}/></label>
      <label>Decisión<select value={filters.review_state} onChange={event=>setFilters({...filters,review_state:event.target.value as QueueFilters["review_state"]})}><option value="">Todas</option>{Object.entries(decisions).map(([key,label])=><option key={key} value={key}>{label}</option>)}</select></label>
      <label>Evidencia obligatoria<select value={filters.freshness} onChange={event=>setFilters({...filters,freshness:event.target.value as QueueFilters["freshness"]})}><option value="all">Cualquier estado</option><option value="missing">Falta evidencia</option><option value="stale">Evidencia vencida</option><option value="current">Sin faltantes o vencimientos detectados</option></select></label>
      <label>Acuses personales<select value={filters.acknowledged} onChange={event=>setFilters({...filters,acknowledged:event.target.value as QueueFilters["acknowledged"]})}><option value="hide">Pendientes de ver</option><option value="all">Incluir versiones vistas</option><option value="only">Solo versiones vistas</option></select></label>
      <label><input type="checkbox" checked={filters.overdue} onChange={event=>setFilters({...filters,overdue:event.target.checked})}/>Solo tareas o decisiones vencidas</label>
      <button className="button button-primary" disabled={busy}>Consultar desde el inicio</button>
    </form>
    {dirtyFilters?<p role="status">Los filtros cambiaron. Consulta desde el inicio para mostrar el trabajo correspondiente.</p>:null}
    {page&&!dirtyFilters?<><p>{page.items.length} elementos en esta página · corte de prioridad {new Date(page.as_of).toLocaleString("es-CO")}. Orden: nivel según la regla de cada caso, revisión más reciente e identificador. La consulta no es un total de la organización.</p>{!page.items.length?<p>No hay trabajo que coincida con estos filtros.</p>:<ul>{page.items.map(item=><li key={`${item.case_id}:${item.revision}`}><Link to="/cases/$caseId" params={{caseId:item.case_id}}><strong>{item.title}</strong></Link><p>{priorities[item.priority]} · nivel {item.priority_tier+1} de 3 según «{priorityRuleLabels[item.priority_rule].name}» · revisión {item.revision} · responsable {item.owner}</p><p>Decisión: {decisions[item.review_state]}{item.decision_expired?" (vigencia terminada)":""} · comprobaciones de identidad por revisar: {item.identity_reviews_pending}</p><p>Requisitos sin evidencia vigente: {item.missing_required} · evidencia vencida: {item.stale_required} · coincidencias candidatas por revisar: {item.candidate_findings} · tareas vencidas: {item.overdue_tasks}</p>{item.candidate_findings?<p><Link to={findingRoutePath} params={{workspaceId:item.tenant_id,caseId:item.case_id}} search={{revision:item.revision}}>Revisar {item.candidate_findings===1?"el hallazgo candidato":`los ${item.candidate_findings} hallazgos candidatos`} de esta revisión</Link></p>:null}{item.tasks.length?<details><summary>{item.tasks.length} tareas abiertas{item.assigned_to_me?" · incluye tareas asignadas a ti":""}</summary><ul>{item.tasks.map(task=><li key={task.task_id}>{task.title} · {task.owner}{task.due_date?` · vence ${task.due_date}`:" · sin fecha"}</li>)}</ul></details>:null}{item.acknowledged?<p>Esta versión y sus pendientes actuales ya fueron marcados como vistos por ti.</p>:canWrite?<button disabled={busy} onClick={()=>void acknowledge(item)}>Marcar esta versión como vista</button>:null}</li>)}</ul>}<div className="action-row"><button disabled={busy||cursors.length<2} onClick={()=>void load(applied,cursors.slice(0,-1))}>Anterior</button><button disabled={busy||!page.next_cursor} onClick={()=>void load(applied,[...cursors,page.next_cursor])}>Siguiente</button></div></>:null}
    {message?<p role="status">{message}</p>:null}
  </Panel>;
}
