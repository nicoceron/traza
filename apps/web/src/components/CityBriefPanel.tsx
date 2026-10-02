import { useLayoutEffect, useReducer, useRef, useState } from "react";
import { Link } from "@tanstack/react-router";
import { type GeoSelection } from "../geo-analytics";
import { briefRecords, cityBriefReview, cityBriefSchema, cityBriefSelector, previewCityBrief, saveCityBrief, type CityBrief, type CityBriefRequest, type CityBriefSelector } from "../geo-briefs";
import { reconcileWork, workPending } from "../workflows";
import "../geo-briefs.css";
import { PrivateWorkspaceAccess, usePrivateWorkspace } from "./PrivateWorkspace";

const errorMessages: Record<string, string> = {
  GEO_BRIEF_COMPARISON_INCOMPATIBLE: "Las dos selecciones deben compartir capa, revisión, radio, filtros y método. Revisa el lugar A o usa una sola selección.",
  GEO_BRIEF_PREVIEW_CHANGED: "El resultado ya no coincide con la vista revisada. Vuelve a revisar antes de guardar.",
  GEO_BRIEF_INVALID: "El resultado no puede conservarse dentro de los límites de este análisis. Reduce el alcance o revisa las selecciones.",
  GEO_REVISION_UNAVAILABLE: "La revisión elegida ya no está retenida. Actualiza la capa y revisa una nueva selección.",
  GEO_REVISION_RETIRED: "La especificación de esa revisión se retiró. Actualiza la capa y revisa una nueva selección.",
  GEO_LAYER_UNPUBLISHED: "La capa no tiene una revisión publicada disponible.",
  WORK_RECONCILE_PENDING_OPERATION: "Hay otro guardado sin confirmar. Reconcílialo antes de iniciar un análisis diferente.",
  WORK_OPERATION_NOT_FOUND: "Aún no se encontró un recibo autorizado. Conserva el guardado pendiente y vuelve a verificar; esto no confirma que haya fallado.",
  PRIVATE_WRITE_OUTCOME_UNKNOWN: "Se perdió la respuesta del guardado. Usa Reconciliar guardado pendiente para comprobar el resultado sin duplicarlo.",
};
export function CityBriefDetails({ brief }: { brief: CityBrief }) {
  return <section className="geo-brief" aria-label="Análisis geográfico retenido"><h3>{brief.request.title}</h3><p>{brief.request.question}</p>
    {brief.snapshots.map(item => { const { manifest, selection } = briefRecords(item); return <article key={item.selector.label}><h4>{item.selector.label} · {manifest.city.name}</h4><p>{manifest.source.publisher} · {manifest.source.title} · {manifest.source.content_period}</p><p>{selection.circle ? `Centro ${selection.circle.lon}, ${selection.circle.lat}; radio ${selection.circle.radius_m} m` : "Toda la capa publicada"}. {selection.method}</p><p>{selection.count} registros · revisión <code>{selection.revision_id}</code></p><dl>{selection.totals.map(row => <div key={row.name}><dt>{row.label}</dt><dd>{row.value === null ? "Sin dato" : row.value} {row.unit ?? "Unidad no declarada"}</dd></div>)}</dl><details><summary>Método y revisiones relacionadas</summary>{manifest.method_notes.map(note => <p key={note}>{note}</p>)}<p>Filtros: {JSON.stringify(item.selector.filters)}</p>{Object.entries(selection.related_revisions).map(([layer, revision]) => <p key={layer}>{layer}: {revision}</p>)}<p>SHA-256 del resultado: <code>{item.selection_sha256}</code></p></details></article>; })}
    {brief.comparison.length ? <div className="geo-brief-table" role="region" tabIndex={0} aria-label="Comparación desplazable"><table><caption>{brief.request.selections[1]!.label} menos {brief.request.selections[0]!.label}</caption><thead><tr><th>Indicador</th><th>A</th><th>B</th><th>Diferencia B − A</th><th>Unidad</th></tr></thead><tbody>{brief.comparison.map(row => <tr key={row.name}><th>{row.label}</th><td>{row.left ?? "Sin dato"}</td><td>{row.right ?? "Sin dato"}</td><td>{row.status === "comparable" ? row.difference : row.status === "unit_unavailable" ? "Sin unidad comparable" : "Sin dato comparable"}</td><td>{row.unit ?? "No declarada"}</td></tr>)}</tbody></table></div> : null}
    <ul>{brief.limitations.map(item => <li key={item}>{item}</li>)}</ul><p>SHA-256 de la vista revisada: <code>{brief.sha256}</code></p>
  </section>;
}
export function SavedCityBrief({ payload }: { payload: Record<string, unknown> }) {
  const parsed = cityBriefSchema.safeParse(payload);
  if (parsed.success) { try { parsed.data.snapshots.forEach(briefRecords); } catch { return <p role="alert">El análisis retenido no supera la validación de sus registros.</p>; } }
  return parsed.success ? <CityBriefDetails brief={parsed.data} /> : <p role="alert">No se puede interpretar este análisis retenido; su evidencia original permanece en el caso.</p>;
}
export function CityBriefPanel({ selection }: { selection: GeoSelection | undefined }) {
  const { session } = usePrivateWorkspace();
  return <section className="panel"><h2>Guardar análisis en un caso</h2><p>Conserva esta selección o fija un lugar A y mueve el mapa al lugar B. La comparación exige la misma capa, revisión, radio, filtros y método; no calcula demanda ni suma áreas que pueden solaparse.</p><PrivateWorkspaceAccess />
    {session ? <BriefActions key={JSON.stringify([session.principal.tenant_id, session.principal.principal_id, session.token, session.expiresAt, session.principal.permissions])} token={session.token} tenant={session.principal.tenant_id!} actor={session.principal.principal_id} selection={selection} canCreate={session.principal.permissions.includes("case:create") || session.principal.permissions.includes("*")} /> : null}
  </section>;
}
function BriefActions({ token, tenant, actor, selection, canCreate }: { token: string; tenant: string; actor: string; selection: GeoSelection | undefined; canCreate: boolean }) {
  const [first, setFirst] = useState<CityBriefSelector | null>(null), [title, setTitle] = useState(""), [question, setQuestion] = useState("");
  const [review, updateReview] = useReducer(cityBriefReview, { preview: null, savedCase: "" });
  const [error, setError] = useState(""), [busy, setBusy] = useState(false), [, refresh] = useState(0);
  const scope = { tenant, actor }, epoch = useRef(0), locked = useRef(false), requestRef = useRef("");
  const request: CityBriefRequest | null = selection && title.trim() && question.trim() ? { kind: "city", title: title.trim(), question: question.trim(), selections: [...(first ? [first] : []), cityBriefSelector(selection, first ? "Lugar B" : "Lugar A")] } : null;
  const requestKey = JSON.stringify(request); requestRef.current = requestKey;
  useLayoutEffect(() => () => { epoch.current += 1; }, []);
  const reviewed = review.preview?.key === requestKey ? review.preview.brief : null;
  const run = async (action: (current: () => boolean) => Promise<void>, bindSelection = true) => {
    if (locked.current) return; locked.current = true; updateReview({ type: "verify" }); setBusy(true); setError(""); const generation = epoch.current, key = requestKey;
    const current = () => generation === epoch.current && (!bindSelection || key === requestRef.current);
    try { await action(current); } catch (failure) { if (current()) setError(errorMessages[failure instanceof Error ? failure.message : ""] ?? "No se pudo verificar la operación con el acceso y las fuentes actuales. Si hay un guardado pendiente, conserva su clave y reconcílialo antes de cambiar el análisis."); }
    finally { if (generation === epoch.current) { locked.current = false; setBusy(false); refresh(v => v + 1); } }
  };
  return <><label>Título<input value={title} maxLength={200} disabled={busy} onChange={e => setTitle(e.target.value)} /></label><label>Pregunta del análisis<textarea value={question} maxLength={1000} disabled={busy} onChange={e => setQuestion(e.target.value)} /></label>
    <div className="action-row"><button disabled={!selection || busy} onClick={() => { if (selection) { setFirst(cityBriefSelector(selection, "Lugar A")); updateReview({ type: "verify" }); } }}>Fijar selección como lugar A</button>{first ? <><p>A fijado: {first.layer_id} · {first.revision_id}</p><button disabled={busy} onClick={() => { setFirst(null); updateReview({ type: "verify" }); }}>Usar una sola selección</button></> : null}<button disabled={!request || !canCreate || busy} onClick={() => { if (request) void run(async current => { const brief = await previewCityBrief(token, scope, request, current); if (current()) updateReview({ type: "preview", key: requestKey, brief }); }); }}>Revisar análisis antes de guardar</button></div>
    {reviewed ? <><CityBriefDetails brief={reviewed} /><button disabled={busy || !canCreate} onClick={() => void run(async current => { const work = await saveCityBrief(token, scope, reviewed, current); if (current()) updateReview({ type: "saved", caseId: work.case_id }); })}>Guardar revisión exacta en un caso</button></> : null}
    {workPending(scope) ? <p>Hay un guardado sin confirmar. <button disabled={busy} onClick={() => void run(async current => { const work = await reconcileWork(token, scope, current); if (current()) updateReview({ type: "saved", caseId: work.case_id }); }, false)}>Reconciliar guardado pendiente</button></p> : null}
    {review.savedCase ? <p role="status">Caso guardado y lectura verificada. <Link to="/cases/$caseId" params={{ caseId: review.savedCase }}>Abrir caso y preparar informe</Link></p> : null}{error ? <p role="alert">{error}</p> : null}
  </>;
}
