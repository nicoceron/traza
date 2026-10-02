import { useLayoutEffect, useRef, useState } from "react";
import { Link } from "@tanstack/react-router";
import type { DecisionResult } from "../decision-read";
import { departmentBriefRecords, departmentBriefSchema, departmentBriefSelector, previewDepartmentBrief, saveDepartmentBrief, type DepartmentBrief, type DepartmentBriefRequest } from "../territory-briefs";
import { reconcileWork, workPending } from "../workflows";
import { PrivateWorkspaceAccess, usePrivateWorkspace } from "./PrivateWorkspace";
import "../geo-briefs.css";

export function DepartmentBriefDetails({ brief }: { brief: DepartmentBrief }) {
  const records = departmentBriefRecords(brief);
  return <section className="geo-brief" aria-label="Análisis departamental retenido"><h3>{brief.request.title}</h3><p>{brief.request.question}</p><p>Periodo {brief.request.period} · filtro de grupos: {brief.request.group_filter || "Sin filtro"}</p>
    {records.map((record, index) => <article key={record.run_id}><h4>{brief.snapshots[index]!.selector.label} · {record.department.name}</h4><p>{record.recipe.title} · {record.recipe.version}. Captura {record.created_at}.</p><ul>{record.recipe.limitations.map(item => <li key={item}>{item}</li>)}</ul><details><summary>Fuente, consultas y revisiones</summary>{record.evidence.map(receipt => <div key={receipt.year}><p><a href={receipt.source_url} target="_blank" rel="noreferrer">Fuente {receipt.year}</a> · {receipt.retrieved_at} · {receipt.group_count} grupos</p><p>Cuerpo <code>{receipt.body_sha256}</code> · manifiesto <code>{receipt.manifest_sha256}</code></p><pre>{JSON.stringify(receipt.query, null, 2)}</pre></div>)}<p>Resultado retenido <code>{brief.snapshots[index]!.selector.retained_result_sha256}</code></p></details></article>)}
    <div className="geo-brief-table" role="region" tabIndex={0} aria-label="Grupos departamentales desplazables"><table><caption>{brief.rows.length} grupos del periodo y filtro explícitos</caption><thead><tr><th>Grupo</th><th>{records[0]!.department.name}</th>{records[1] ? <><th>{records[1].department.name}</th><th>B menos A</th></> : null}<th>Unidad</th></tr></thead><tbody>{brief.rows.map(row => <tr key={JSON.stringify(row.dimensions)}><th>{row.label}</th><td>{row.left ?? "Sin dato"}</td>{records[1] ? <><td>{row.right ?? "Sin dato"}</td><td>{row.status === "comparable" ? row.difference : "Sin par comparable"}</td></> : null}<td>{row.unit}</td></tr>)}</tbody></table></div>
    {!brief.rows.length ? <p>No hay grupos observados con este filtro y periodo; no equivale a cero.</p> : null}<ul>{brief.limitations.map(item => <li key={item}>{item}</li>)}</ul><p>SHA-256 de la vista revisada <code>{brief.sha256}</code></p>
  </section>;
}
export function SavedDepartmentBrief({ payload }: { payload: Record<string, unknown> }) {
  const parsed = departmentBriefSchema.safeParse(payload);
  if (parsed.success) { try { departmentBriefRecords(parsed.data); } catch { return <p role="alert">Los registros del análisis retenido no superan la validación.</p>; } }
  return parsed.success ? <DepartmentBriefDetails brief={parsed.data} /> : <p role="alert">No se puede interpretar el análisis retenido; su evidencia original permanece en el caso.</p>;
}
export function DepartmentBriefPanel({ results, period, groupFilter }: { results: DecisionResult[]; period: number; groupFilter: string }) {
  const { session } = usePrivateWorkspace();
  return <section className="panel"><h2>Guardar análisis departamental</h2><p>Conserva los resultados originales de la receta, el periodo y el filtro visibles. El contexto DANE cargado por separado no se incluye en este guardado.</p><PrivateWorkspaceAccess />{session ? <Actions key={JSON.stringify([session.token, session.expiresAt, session.principal])} token={session.token} tenant={session.principal.tenant_id!} actor={session.principal.principal_id} canCreate={session.principal.permissions.some(p => p === "case:create" || p === "*")} results={results} period={period} groupFilter={groupFilter} /> : null}</section>;
}
function Actions({ token, tenant, actor, canCreate, results, period, groupFilter }: { token: string; tenant: string; actor: string; canCreate: boolean; results: DecisionResult[]; period: number; groupFilter: string }) {
  const [title, setTitle] = useState(""), [question, setQuestion] = useState(""), [preview, setPreview] = useState<{ key: string; brief: DepartmentBrief } | null>(null), [saved, setSaved] = useState(""), [error, setError] = useState(""), [busy, setBusy] = useState(false), [, refresh] = useState(0);
  const scope = { tenant, actor }, epoch = useRef(0), locked = useRef(false), requestRef = useRef("");
  let request: DepartmentBriefRequest | null = null;
  try { if (title.trim() && question.trim() && results.length && results.length <= 2) request = { kind: "department", title: title.trim(), question: question.trim(), period, group_filter: groupFilter.trim(), selections: results.map((result, index) => departmentBriefSelector(result, index ? "Territorio B" : "Territorio A")) }; } catch { /* Legacy reads cannot select an unknown retained result. */ }
  const key = JSON.stringify(request); requestRef.current = key;
  useLayoutEffect(() => () => { epoch.current += 1; }, []);
  const run = async (action: (current: () => boolean) => Promise<void>, bindSelection = true) => {
    if (locked.current) return; locked.current = true; setPreview(null); setSaved(""); setBusy(true); setError(""); const generation = epoch.current;
    const current = () => generation === epoch.current && (!bindSelection || key === requestRef.current);
    try { await action(current); } catch { if (current()) setError("No se pudo verificar el guardado con el acceso y las fuentes actuales. Conserva cualquier operación pendiente y reconcíliala antes de iniciar un análisis diferente."); }
    finally { if (generation === epoch.current) { locked.current = false; setBusy(false); refresh(v => v + 1); } }
  };
  const reviewed = preview?.key === key ? preview.brief : null;
  return <><label>Título<input maxLength={200} value={title} disabled={busy} onChange={event => setTitle(event.target.value)} /></label><label>Pregunta<textarea maxLength={1000} value={question} disabled={busy} onChange={event => setQuestion(event.target.value)} /></label>
    {results.some(result => !result.retained_result_sha256) ? <p>Esta vista anterior no identifica su objeto retenido exacto. Vuelve a ejecutar la lectura para obtener un recibo de resultado antes de guardarla.</p> : null}
    <button disabled={!request || !canCreate || busy} onClick={() => { if (request) void run(async current => { const brief = await previewDepartmentBrief(token, scope, request, current); if (current()) setPreview({ key, brief }); }); }}>Revisar análisis antes de guardar</button>
    {reviewed ? <><DepartmentBriefDetails brief={reviewed} /><button disabled={busy || !canCreate} onClick={() => void run(async current => { const work = await saveDepartmentBrief(token, scope, reviewed, current); if (current()) setSaved(work.case_id); })}>Guardar revisión exacta en un caso</button></> : null}
    {workPending(scope) ? <p>Hay un guardado sin confirmar. <button disabled={busy} onClick={() => void run(async current => { const work = await reconcileWork(token, scope, current); if (current()) setSaved(work.case_id); }, false)}>Reconciliar guardado pendiente</button></p> : null}
    {saved ? <p role="status">Caso guardado y lectura verificada. <Link to="/cases/$caseId" params={{ caseId: saved }}>Abrir caso y preparar informe</Link></p> : null}{error ? <p role="alert">{error}</p> : null}
  </>;
}
