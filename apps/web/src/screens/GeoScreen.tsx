import { lazy, Suspense, useEffect, useMemo, useState } from "react";
import { Tabs } from "radix-ui";
import { useQuery } from "@tanstack/react-query";
import { getRouteApi } from "@tanstack/react-router";
import { ArrowDownToLine, Building2, CircleDot, Layers, MapPinned, RefreshCw, ScanSearch, Users } from "lucide-react";
import type { EChartsOption } from "echarts";
import { Badge, PageIntro } from "../components/ui";
import { EChart } from "../components/EChart";
import { GeoReviewCatalog } from "../components/GeoReviewCatalog";
import { GeoNewerSources, GeoRoadPublications, GeoSourceFreshness } from "../components/GeoSourceFreshness";
import { geoLayers, geoManifestSchema, geoRead, geoResponseSchema, locateFeatures, selectedFeatures, mapFeatures, selectionCovered, queryBounds, sumField, type Center, type GeoFeature, type GeoFilters, type GeoLayer } from "../geo-analytics";
import { formatNumber } from "../ui-model";
import "../geo.css";

const Map = lazy(() => import("../components/GeoAnalysisMap").then(module => ({ default: module.GeoAnalysisMap })));
const route = getRouteApi("/geo");
const icons = { census: Users, buildings: Building2, crashes: Layers };
const number = (value: number | null) => value === null ? "—" : formatNumber(Math.round(value));
const palette = ["#58aaa5", "#247f85", "#df9d48", "#bd4f40"];
function bars(labels: string[], values: (number | null)[], horizontal = false): EChartsOption {
  const category = { type: "category" as const, data: labels, axisLabel: { color: "#607281", fontSize: 10, ...(horizontal ? { width: 82, overflow: "truncate" as const } : {}) }, axisTick: { show: false }, axisLine: { show: false } };
  const value = { type: "value" as const, splitLine: { lineStyle: { color: "#eaf0f1" } }, axisLabel: { fontSize: 10 } };
  return { tooltip: { trigger: "axis" }, grid: { left: horizontal ? 92 : 42, right: 15, top: 15, bottom: 35 }, xAxis: horizontal ? value : category, yAxis: horizontal ? category : value, series: [{ type: "bar", data: values, itemStyle: { color: "#247f85", borderRadius: [3, 3, 0, 0] }, barMaxWidth: 25 }] };
}
function donut(labels: string[], values: (number | null)[]): EChartsOption {
  return { tooltip: { trigger: "item" }, legend: { bottom: 0, textStyle: { fontSize: 10 } }, color: palette, series: [{ type: "pie", radius: ["42%", "66%"], center: ["50%", "43%"], label: { show: false }, data: labels.flatMap((name, i) => values[i] === null ? [] : [{ name, value: values[i]! }]) }] };
}

function GeoWorkspace({ layer }: { layer: GeoLayer }) {
  const initial = geoLayers[layer].center;
  const [loadCenter, setLoadCenter] = useState<Center>(initial), [center, setCenter] = useState<Center>(initial), [viewport, setViewport] = useState<Center>(initial);
  const [radius, setRadius] = useState(.5), [selection, setSelection] = useState(layer !== "crashes"), [threeD, setThreeD] = useState(layer !== "census");
  const [minFloor, setMinFloor] = useState(0), [hourStart, setHourStart] = useState(0), [hourEnd, setHourEnd] = useState(23), [category, setCategory] = useState("");
  const [dateStart, setDateStart] = useState(""), [dateEnd, setDateEnd] = useState(""), [resolution, setResolution] = useState(9);
  const params = { view: "features", layer, ...(layer === "crashes" ? {} : { lon: loadCenter[0].toFixed(5), lat: loadCenter[1].toFixed(5) }) };
  const source = useQuery({ queryKey: ["geo-features", layer, layer === "crashes" ? "all" : params.lon, layer === "crashes" ? "all" : params.lat], queryFn: ({ signal }) => geoRead(params, geoResponseSchema, signal), staleTime: 10 * 60000, retry: false });
  const located = useMemo(() => locateFeatures((source.data?.features || []) as GeoFeature[]), [source.data]);
  const filters: GeoFilters = { center, radius, selection, minFloor, hourStart, hourEnd, dateStart, dateEnd, category };
  const bounds = source.data?.source.bbox || queryBounds(layer, loadCenter);
  const covered = !selection || selectionCovered(center, radius, bounds);
  const target = selection ? center : viewport;
  const needsArea = layer !== "crashes" && !selectionCovered(target, selection ? radius : .2, bounds);
  useEffect(() => {
    if (!needsArea) return;
    const timer = window.setTimeout(() => setLoadCenter(target), 350);
    return () => window.clearTimeout(timer);
  }, [needsArea, target[0], target[1]]);
  const validDates = !dateStart || !dateEnd || dateStart <= dateEnd;
  const selected = useMemo(() => covered && validDates ? selectedFeatures(located, layer, filters) : [], [located, layer, center, radius, selection, minFloor, hourStart, hourEnd, dateStart, dateEnd, category, covered, validDates]);
  const drawn = useMemo(() => mapFeatures(selected, layer, resolution), [selected, layer, resolution]);
  const categories = useMemo(() => [...new Set(located.map(row => String(row.feature.properties.category || "")))].filter(Boolean).sort(), [located]);
  const available = Boolean(source.data) && covered && validDates;
  const statistics = useMemo(() => {
    if (layer === "census") return [{ label: "Personas · 2018", value: sumField(selected, "TP27_PERSO").value }, { label: "Hogares", value: sumField(selected, "TP16_HOG").value }, { label: "Manzanas seleccionadas", value: selected.length }, { label: "Sexo reportado · mujeres", value: sumField(selected, "TP32_2_SEX").value }];
    if (layer === "buildings") { const floors = selected.flatMap(f => typeof f.properties.CONNPISOS === "number" ? [f.properties.CONNPISOS] : []); return [{ label: "Construcciones", value: selected.length }, { label: "Pisos · promedio", value: floors.length ? floors.reduce((a, b) => a + b, 0) / floors.length : null }, { label: "Pisos · máximo", value: floors.length ? Math.max(...floors) : null }, { label: "Sin dato de pisos", value: selected.length - floors.length }]; }
    return [{ label: "Registros seleccionados", value: selected.length }, { label: `Celdas H3 · resolución ${resolution}`, value: drawn.features.length }, { label: "Clases presentes", value: new Set(selected.map(f => f.properties.category)).size }, { label: "Sin hora reportada", value: selected.filter(f => f.properties.hour === null).length }];
  }, [layer, selected, drawn, resolution]);
  const charts = useMemo(() => {
    if (layer === "census") return [
      { title: "Distribución por edad", note: "Conteos por grupos de diez años", option: bars(["0–9", "10–19", "20–29", "30–39", "40–49", "50–59", "60–69", "70–79", "80+"], Array.from({ length: 9 }, (_, i) => sumField(selected, `TP34_${i + 1}_EDA`).value)) },
      { title: "Sexo reportado", note: "Categorías publicadas en el CNPV 2018", option: donut(["Hombres", "Mujeres"], [sumField(selected, "TP32_1_SEX").value, sumField(selected, "TP32_2_SEX").value]) },
      { title: "Tipo de vivienda", note: "Conteos de viviendas en las manzanas", option: bars(["Casa", "Apartamento", "Cuarto", "Trad. indígena", "Trad. étnica", "Otro"], Array.from({ length: 6 }, (_, i) => sumField(selected, `TP14_${i + 1}_TIP`).value), true) },
    ];
    if (layer === "buildings") { const floors = selected.map(f => f.properties.CONNPISOS); return [
      { title: "Distribución de pisos", note: "Cada registro de construcción cuenta una vez", option: bars(["0–2", "3–5", "6–10", "11–20", "21+", "Sin dato"], [floors.filter(x => typeof x === "number" && x <= 2).length, floors.filter(x => typeof x === "number" && x > 2 && x <= 5).length, floors.filter(x => typeof x === "number" && x > 5 && x <= 10).length, floors.filter(x => typeof x === "number" && x > 10 && x <= 20).length, floors.filter(x => typeof x === "number" && x > 20).length, floors.filter(x => x === null).length]) },
      { title: "Disponibilidad de altura", note: "Altura positiva publicada por la fuente", option: donut(["Con altura", "Sin altura positiva"], [selected.filter(f => typeof f.properties.CONALTURA === "number" && f.properties.CONALTURA > 0).length, selected.filter(f => typeof f.properties.CONALTURA !== "number" || f.properties.CONALTURA <= 0).length]) },
    ]; }
    const rankedClasses = categories.map(name => ({ name, count: selected.filter(f => f.properties.category === name).length })).filter(row => row.count > 0).sort((a, b) => b.count - a.count);
    const leadingClasses = rankedClasses.slice(0, 5);
    if (rankedClasses.length > 5) leadingClasses.push({ name: "Otras clases", count: rankedClasses.slice(5).reduce((sum, row) => sum + row.count, 0) });
    return [
      { title: "Distribución por hora", note: "Las horas sin dato se muestran en el indicador", option: bars(Array.from({ length: 24 }, (_, i) => String(i)), Array.from({ length: 24 }, (_, hour) => selected.filter(f => f.properties.hour === hour).length)) },
      { title: "Clase de siniestro", note: "Cinco clases más frecuentes y el resto · registros", option: bars(leadingClasses.map(row => row.name), leadingClasses.map(row => row.count), true) },
      { title: "Distribución mensual", note: "Fecha reportada en la fuente", option: bars(["Ene", "Feb", "Mar", "Abr", "May", "Jun", "Jul", "Ago", "Sep", "Oct", "Nov", "Dic"], Array.from({ length: 12 }, (_, month) => selected.filter(f => typeof f.properties.date === "string" && Number(f.properties.date.slice(5, 7)) === month + 1).length)) },
    ];
  }, [layer, selected, categories]);
  const reset = () => { setMinFloor(0); setHourStart(0); setHourEnd(23); setCategory(""); setDateStart(""); setDateEnd(""); setResolution(9); setRadius(.5); setCenter(loadCenter); setSelection(layer !== "crashes"); };
  const loadAt = (point: Center) => { setCenter(point); setLoadCenter(point); };
  const exportSummary = () => {
    const body = { source: source.data?.source, filters, h3_resolution: layer === "crashes" ? resolution : null, statistics, selected_features: selected.length, method: layer === "crashes" ? "Registros de la fuente agregados en H3; no equivale a eventos únicos." : "Selección por centro calculado (media de vértices); totales completos de los polígonos seleccionados.", exported_at: new Date().toISOString() };
    const url = URL.createObjectURL(new Blob([JSON.stringify(body, null, 2)], { type: "application/json" }));
    const link = document.createElement("a"); link.href = url; link.download = `cpdi-geo-${layer}.json`; link.click(); setTimeout(() => URL.revokeObjectURL(url), 1000);
  };
  const legends = layer === "buildings" ? ["0–1", "2–4", "5–9", "10+"] : layer === "crashes" ? ["1–2", "3–9", "10–24", "25+"] : ["0–49", "50–149", "150–399", "400+"];
  return <>
    <div className="geo-workspace">
      <aside className="geo-controls">
        <div className="geo-control-title"><CircleDot size={19} /><div><h2>Área de análisis</h2><span>{geoLayers[layer].detail}</span></div></div>
        <label className="geo-check"><input type="checkbox" checked={selection} onChange={event => setSelection(event.target.checked)} /> Seleccionar con un círculo</label>
        <label>Radio <strong>{number(radius * 1000)} m</strong><input aria-label="Radio de selección" type="range" min="0.2" max={layer === "buildings" ? "0.65" : "1.2"} step="0.05" value={radius} disabled={!selection} onChange={event => setRadius(Number(event.target.value))} /></label>
        <p className="geo-control-hint">Arrastra el punto central para mover el área y el control ↔ del borde para cambiar su radio. También puedes hacer clic en el mapa. Los datos de la nueva zona se cargan automáticamente.</p>
        {layer === "buildings" ? <label>Pisos mínimos <strong>{minFloor || "Todos"}</strong><input aria-label="Pisos mínimos" type="range" min="0" max="30" value={minFloor} onChange={event => setMinFloor(Number(event.target.value))} /></label> : null}
        {layer === "crashes" ? <>
          <label>Clase<select aria-label="Clase de siniestro" value={category} onChange={event => setCategory(event.target.value)}><option value="">Todas las clases</option>{categories.map(c => <option key={c}>{c}</option>)}</select></label>
          <div className="geo-date-pair"><label>Desde<input aria-label="Fecha inicial" type="date" min="2024-01-01" max="2024-12-31" value={dateStart} onChange={event => setDateStart(event.target.value)} /></label><label>Hasta<input aria-label="Fecha final" type="date" min="2024-01-01" max="2024-12-31" value={dateEnd} onChange={event => setDateEnd(event.target.value)} /></label></div>
          <label>Hora inicial <strong>{hourStart}:00</strong><input aria-label="Hora inicial" type="range" min="0" max="23" value={hourStart} onChange={event => { const v = Number(event.target.value); setHourStart(v); if (v > hourEnd) setHourEnd(v); }} /></label>
          <label>Hora final <strong>{hourEnd}:59</strong><input aria-label="Hora final" type="range" min="0" max="23" value={hourEnd} onChange={event => { const v = Number(event.target.value); setHourEnd(v); if (v < hourStart) setHourStart(v); }} /></label>
          <label>Detalle de los hexágonos<select aria-label="Resolución H3" value={resolution} onChange={event => setResolution(Number(event.target.value))}>{[8, 9, 10].map(r => <option key={r} value={r}>Resolución {r}</option>)}</select></label>
        </> : null}
        <label className="geo-check"><input type="checkbox" checked={threeD} onChange={event => setThreeD(event.target.checked)} /> Visualización 3D</label>
        <button className="button button-secondary" onClick={reset}><RefreshCw size={14} /> Restablecer filtros</button>
        {layer !== "crashes" ? <button className="button button-primary" disabled={source.isFetching} onClick={() => loadAt(viewport)}><ScanSearch size={15} /> Cargar vista del mapa</button> : null}
        <div className="geo-source-note"><strong>{layer === "census" ? "Totales de manzanas completas" : layer === "buildings" ? "Geometría catastral publicada" : "Registros de la fuente"}</strong><p>{layer === "census" ? "Se incluyen las manzanas cuyo centro calculado cae en el círculo. No es una estimación exacta de habitantes dentro del radio." : layer === "buildings" ? "Sin altura positiva, la extrusión usa 3 m por piso y se identifica como esquemática." : "La fuente puede contener varias filas por evento. Las alturas y colores representan registros, no riesgo ni víctimas únicas."}</p></div>
      </aside>
      <section className="geo-map-section" aria-label="Mapa y resultados">
        <div className="geo-stats" aria-live="polite">{statistics.map(stat => <div key={stat.label}><span>{stat.label}</span><strong>{available ? stat.label.includes("promedio") && stat.value !== null ? stat.value.toFixed(1) : number(stat.value) : "—"}</strong></div>)}</div>
        <div className="geo-map-stage">
          <Suspense fallback={<p className="geo-map-loading">Preparando el mapa…</p>}><Map data={drawn} layer={layer} center={center} radius={radius} selection={selection} threeD={threeD} initialCenter={initial} bbox={source.data?.source.bbox || null} onCenter={setCenter} onRadius={setRadius} onViewport={setViewport} /></Suspense>
          <div className="geo-map-caption"><span className="geo-live-dot" />{geoLayers[layer].detail}<span>{threeD ? "3D" : "2D"}</span></div>
          {source.isFetching ? <div className="geo-map-notice" role="status"><RefreshCw className="geo-spin" size={16} /> Leyendo geometrías y variables de la fuente…</div> : null}
          {source.isError ? <div className="geo-map-notice geo-map-notice-error" role="alert"><p>{source.error.message}</p><button onClick={() => void source.refetch()}>Reintentar lectura</button></div> : null}
          {!covered && source.data && !source.isFetching ? <div className="geo-map-notice" role="status"><p>Consultando la nueva selección para calcular totales completos…</p></div> : null}
          {!validDates ? <div className="geo-map-notice" role="alert">La fecha inicial debe ser anterior o igual a la final.</div> : null}
          {available && !selected.length ? <div className="geo-map-notice" role="status">No hay registros para esta selección. Cambia el área o restablece los filtros.</div> : null}
          <div className="geo-legend"><strong>{layer === "buildings" ? "Número de pisos" : layer === "crashes" ? "Registros por hexágono" : "Personas por manzana"}</strong><div>{legends.map((text, i) => <span key={text}><i style={{ background: palette[i] }} />{text}</span>)}</div><small>{layer === "crashes" ? "Altura relativa al máximo visible" : "Gris: sin dato publicado"}</small></div>
        </div>
        <div className="geo-data-footer"><span>{source.data ? `${number(source.data.source.received)} registros leídos · ${number(source.data.source.excluded_geometry)} sin geometría válida · Consultado ${source.data.source.retrieved_at.slice(0, 10)}` : "Consulta acotada a la fuente oficial"}</span><button disabled={!available} onClick={exportSummary}><ArrowDownToLine size={14} /> Exportar análisis</button></div>
      </section>
    </div>
    <section className="geo-charts" aria-label="Gráficos de la selección">{charts.map(chart => <article className="geo-chart" key={chart.title}><h3>{chart.title}</h3><p>{chart.note}</p>{available && selected.length ? <EChart label={chart.title} option={chart.option} height={225} /> : <div className="geo-chart-empty">{source.isFetching || !covered ? "Esperando datos completos de la selección…" : source.isError ? "No se pudo consultar la fuente" : "Sin resultados para esta selección"}</div>}</article>)}</section>
    {source.data ? <details className="geo-method"><summary>Fuente, alcance y método del análisis</summary><p><a href={source.data.source.url} target="_blank" rel="noreferrer">{source.data.source.publisher} · {source.data.source.title}</a> · {source.data.source.period}.</p><p>La selección usa el centro de los polígonos calculado como media de sus vértices. Las variables nulas o negativas se conservan como faltantes, no como ceros. Los totales suman únicamente valores disponibles. La lectura acotada no aprueba la fuente completa ni actualiza su fecha de observación.</p><p>Fecha de consulta: {source.data.source.retrieved_at}. Recibo: {source.data.source.receipt.slice(0, 20)}.</p>{layer === "census" ? <p>{sumField(selected, "TP27_PERSO").missing} manzanas seleccionadas sin población disponible.</p> : null}</details> : null}
  </>;
}

export function GeoScreen() {
  const search = route.useSearch(), navigate = route.useNavigate();
  const manifest = useQuery({ queryKey: ["geo-manifest"], queryFn: ({ signal }) => geoRead({ view: "manifest" }, geoManifestSchema, signal), staleTime: 600000, retry: false });
  return <div className="geo-screen">
    <PageIntro eyebrow="Geo Analytics" title="Explora el territorio." description="Selecciona un área, cruza filtros y observa cómo cambian sus indicadores. Las fuentes por incorporar tienen su propio espacio de revisión." actions={<Badge tone="warning">Servicio en revisión</Badge>} />
    <Tabs.Root value={search.tab} onValueChange={tab => void navigate({ search: { ...search, tab: tab === "review" ? "review" : "map" } })}><Tabs.List className="geo-tabs" aria-label="Espacios de Geo Analytics"><Tabs.Trigger value="map"><MapPinned size={16} /> Explorar mapa</Tabs.Trigger><Tabs.Trigger value="review"><ScanSearch size={16} /> Pendientes de revisión {manifest.data ? <span>{formatNumber(manifest.data.counts.geo_candidates)}</span> : null}</Tabs.Trigger></Tabs.List>
    {search.tab === "map" ? <Tabs.Content value="map"><div className="geo-layer-picker">{(Object.keys(geoLayers) as GeoLayer[]).map(key => { const Icon = icons[key]; return <button key={key} aria-pressed={search.layer === key} onClick={() => void navigate({ search: { ...search, layer: key } })}><Icon size={19} /><span><strong>{geoLayers[key].label}</strong><small>{geoLayers[key].detail}</small></span></button>; })}</div><GeoSourceFreshness layer={search.layer} onReview={() => void navigate({ search: { ...search, tab: "review" } })} /><GeoWorkspace key={search.layer} layer={search.layer} /></Tabs.Content> : <Tabs.Content value="review">{manifest.data ? <div className="geo-inventory-summary"><div><strong>{formatNumber(manifest.data.total)}</strong><span>Recursos en el inventario completo</span></div><div><strong>{formatNumber(manifest.data.counts.geo_candidates)}</strong><span>Candidatos geográficos por revisar</span></div><div><strong>{formatNumber(manifest.data.counts.not_downloaded)}</strong><span>Sin descarga completa registrada</span></div><div><strong>{formatNumber(manifest.data.counts.unconfirmed)}</strong><span>Descarga aún por confirmar</span></div></div> : null}<GeoRoadPublications /><GeoNewerSources /><GeoReviewCatalog /></Tabs.Content>}
    </Tabs.Root>
  </div>;
}
