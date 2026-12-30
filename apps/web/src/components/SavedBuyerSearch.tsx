import { useEffect, useRef, useState } from "react";
import { canonicalJson, readBuyers, stageLabels, type BuyerResult, type BuyerSnapshot } from "../opportunities";
import { downloadBuyerPage } from "../buyer-export";

export function SavedBuyerSearch({ original }: { original: BuyerSnapshot }) {
  const [comparison, setComparison] = useState<BuyerResult | null>(null);
  const [busy, setBusy] = useState(false);
  const [progress, setProgress] = useState("");
  const [error, setError] = useState("");
  const pending = useRef<AbortController | null>(null);
  useEffect(() => () => pending.current?.abort(), []);
  const {page, revision: _oldRevision, ...filters} = original.scope;
  async function compare() {
    pending.current?.abort();
    const current = new AbortController();
    pending.current = current;
    setComparison(null);
    setProgress("");
    setError("");
    setBusy(true);
    try {
      const signal = AbortSignal.any([current.signal, AbortSignal.timeout(60000)]);
      const onProgress = (message: string) => { if (!current.signal.aborted) setProgress(message); };
      const first = await readBuyers(filters, signal, "public_institutions", onProgress);
      const result = page ? await readBuyers({...filters, page, revision:first.snapshot.source_revision}, signal, "public_institutions", onProgress) : first;
      if (!current.signal.aborted) setComparison(result);
    } catch {
      if (!current.signal.aborted) setError("No se pudo comparar la misma página. La evidencia guardada se conserva. Inténtalo de nuevo.");
    } finally {
      if (!current.signal.aborted) {
        setProgress("");
        setBusy(false);
      }
    }
  }
  const baseline = new Map(original.rows.map(row => [row.observation_id,row]));
  const latest = comparison?.snapshot;
  const rows = latest?.rows.map(row => {
    const before = baseline.get(row.observation_id);
    const changed = before && canonicalJson(row) !== canonicalJson(before);
    return {row, before, kind: !before ? "Aparece en la página" : changed ? "Cambió" : "Sin cambios"};
  }) ?? [];
  const missing = original.rows.filter(old => !rows.some(entry => entry.row.observation_id === old.observation_id));
  return <section aria-label="Búsqueda guardada" className="saved-buyers">
    <h3>Búsqueda guardada</h3>
    <p>«{filters.term}» · {stageLabels[filters.stage]} · {filters.year} · {filters.department ? "Departamento " + filters.department : "Nacional"} · Página {page ?? 1}
      {filters.window_start ? " · 90 días desde " + filters.window_start : ""}</p>
    <p>Se consultarán solo los filtros públicos. Se conserva el período original. Los resultados pueden reutilizar una consulta de las últimas seis horas.</p>
    <button type="button" className="button button-secondary" disabled={busy} onClick={()=>void compare()}>{busy ? "Consultando…" : "Comparar con la búsqueda guardada"}</button>
    {progress && <p role="status">{progress}</p>}
    {error && <p role="alert">{error}</p>}
    {latest && <>
      <p role="status">Comparación de la página {page ?? 1} · {rows.filter(item=>!item.before).length} aparecen · {rows.filter(item=>item.kind==="Cambió").length} cambiaron · {missing.length} dejaron de aparecer</p>
      <p>Captura original del {new Date(original.observed_at).toLocaleString("es-CO")}. Consulta del {new Date(latest.observed_at).toLocaleString("es-CO")}. {original.snapshot_id===latest.snapshot_id && "La fuente devolvió la misma captura."} Una fila puede cambiar de posición. Su ausencia en esta página no indica que haya sido retirada.</p>
      {rows.filter(item=>item.kind!=="Sin cambios").map(({row,before,kind})=><details key={row.observation_id}>
        <summary>{kind} · {row.buyer_name} · {row.record_id}</summary>
        {before && <p>Anterior · {before.source_status || "Sin estado"} · {before.end_date || "Sin fecha final"}</p>}
        <p>Actual · {row.source_status || "Sin estado"} · {row.end_date || "Sin fecha final"}</p>
        <p>{row.description}</p>
        {row.source_url && <a href={row.source_url} target="_blank" rel="noreferrer">Consultar registro oficial</a>}
      </details>)}
      {missing.length>0 && <details><summary>Fuera de esta página</summary><ul>{missing.map(row=><li key={row.observation_id}>{row.buyer_name} · {row.record_id}</li>)}</ul></details>}
      {rows.length>0 && <button className="button button-secondary" type="button" onClick={()=>void downloadBuyerPage(latest,[]).catch(()=>setError("No se pudo verificar el archivo."))}>Descargar página actual en CSV</button>}
    </>}
  </section>;
}
