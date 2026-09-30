import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { ExternalLink, Search } from "lucide-react";
import { geoReviewPageSchema, geoRead, topicLabels, downloadLabels } from "../geo-analytics";
import { Badge } from "./ui";
import { formatNumber } from "../ui-model";

export function GeoReviewCatalog() {
  const [q, setQ] = useState(""), [input, setInput] = useState(""), [scope, setScope] = useState("geo"), [topic, setTopic] = useState("all"), [download, setDownload] = useState("all"), [offset, setOffset] = useState(0);
  const result = useQuery({ queryKey: ["geo-catalog", q, scope, topic, download, offset], queryFn: ({ signal }) => geoRead({ view: "catalog", q, scope, topic, download, offset: String(offset), limit: "25" }, geoReviewPageSchema, signal), retry: false });
  const reset = (action: () => void) => { action(); setOffset(0); };
  return <section className="geo-review" aria-label="Fuentes pendientes de revisión">
    <div className="geo-review-intro"><div><span className="eyebrow">Biblioteca por explorar</span><h2>Pendientes de revisión</h2><p>Incluye fuentes sin descargar, servicios, capas y referencias históricas. Cada recurso conserva su identidad; una descarga no equivale a una revisión.</p></div><Badge tone="warning">Sin aprobación automática</Badge></div>
    <form className="geo-review-filters" onSubmit={event => { event.preventDefault(); reset(() => setQ(input.trim())); }}>
      <label className="geo-search"><span>Buscar en el inventario</span><div><Search size={17} /><input value={input} onChange={event => setInput(event.target.value)} maxLength={160} placeholder="IDEAM, inundación, catastro, coordenadas…" /></div></label>
      <label>Alcance<select value={scope} onChange={event => reset(() => setScope(event.target.value))}><option value="geo">Candidatos geográficos</option><option value="all">Todo el inventario</option></select></label>
      <label>Tema<select value={topic} onChange={event => reset(() => setTopic(event.target.value))}>{Object.entries(topicLabels).map(([key, label]) => <option key={key} value={key}>{label}</option>)}</select></label>
      <label>Descarga<select value={download} onChange={event => reset(() => setDownload(event.target.value))}><option value="all">Todos los estados</option>{Object.entries(downloadLabels).map(([key, label]) => <option key={key} value={key}>{label}</option>)}</select></label>
      <button className="button button-primary">Buscar</button>
    </form>
    {result.isPending ? <p role="status" className="geo-notice">Consultando el inventario completo…</p> : result.isError ? <div className="geo-notice" role="alert"><p>{result.error.message}</p><button className="button button-secondary" onClick={() => void result.refetch()}>Reintentar</button></div> : <>
      <div className="geo-result-count"><strong>{formatNumber(result.data.total)} recursos</strong><span>Mostrando {result.data.items.length ? offset + 1 : 0}–{offset + result.data.items.length}. Los temas son candidatos por revisar.</span></div>
      <div className="geo-review-list">{result.data.items.map(row => <article key={row.id} className="geo-review-row">
        <div><div className="tag-row"><Badge tone="warning">Pendiente de revisión</Badge><Badge>{downloadLabels[row.download]}</Badge>{!row.current ? <Badge>Referencia adicional / histórica</Badge> : null}</div><h3>{row.title}</h3><p className="geo-resource-meta">{row.publisher} · {row.kind}</p><div className="geo-topic-tags">{row.topics.map(t => <span key={t}>{topicLabels[t]}</span>)}</div></div>
        <div className="geo-review-detail"><strong>{row.field_count ? `${formatNumber(row.field_count)} campos identificados` : "Esquema pendiente"}</strong><p>{row.download === "not_downloaded" ? "Revisar acceso, cobertura, fecha y significado antes de incorporar la fuente." : row.download === "downloaded" ? "Verificar la vigencia y el uso geográfico de la descarga registrada." : "Confirmar si existe una descarga y qué alcance tiene."}</p><details><summary>Ver evidencia y siguiente revisión</summary><p>Acceso registrado: {row.access}. Revisar resolución geográfica, variables, unidades, fechas y condiciones de uso.</p>{row.fields.length ? <p>Campos: {row.fields.join(" · ")}{row.field_count > row.fields.length ? " …" : ""}</p> : null}<code>{row.id}</code><p>{row.revision ? `Revisión de referencia: ${row.revision.slice(0, 16)}` : "Revisión de referencia sin confirmar"}</p><p>{row.gaps.length} comprobaciones pendientes en el inventario de origen.</p></details>{row.url && /^https?:\/\//.test(row.url) ? <a href={row.url} target="_blank" rel="noreferrer">Consultar fuente <ExternalLink size={13} /></a> : <span className="muted">Localizador por confirmar</span>}</div>
      </article>)}</div>
      {!result.data.items.length ? <p className="geo-notice">No hay coincidencias con estos filtros. Prueba «Todo el inventario» para incluir recursos sin clasificación geográfica.</p> : null}
      <div className="geo-pagination"><button className="button button-secondary" disabled={offset === 0 || result.isFetching} onClick={() => setOffset(Math.max(0, offset - 25))}>Anterior</button><span>Página {Math.floor(offset / 25) + 1}</span><button className="button button-secondary" disabled={result.data.next_offset === null || result.isFetching} onClick={() => setOffset(result.data.next_offset!)}>Siguiente</button></div>
    </>}
  </section>;
}
