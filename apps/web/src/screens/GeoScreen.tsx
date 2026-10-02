import { lazy, Suspense, useEffect, useMemo, useState } from "react";
import { Tabs } from "radix-ui";
import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { getRouteApi } from "@tanstack/react-router";
import { ArrowDownToLine, Building2, CircleDot, Landmark, Layers, MapPinned, RefreshCw, ScanSearch, ShieldAlert, Users } from "lucide-react";
import type { EChartsOption } from "echarts";
import type { ExpressionSpecification } from "maplibre-gl";
import { Badge, PageIntro } from "../components/ui";
import { CityBriefPanel } from "../components/CityBriefPanel";
import { EChart } from "../components/EChart";
import { GeoReviewCatalog } from "../components/GeoReviewCatalog";
import { GeoNewerSources, GeoRoadPublications } from "../components/GeoSourceFreshness";
import type { MapTheme, MapView } from "../components/GeoAnalysisMap";
import { usableGeoResult, geoCatalogSchema, geoHexbinsSchema, geoManifestSchema, geoRead, geoSelectionSchema, hexbinFeatures, initialCircleSelection, initialFilters, radiusRange, resolutionForZoom, selectionParams, selectedGeoLayer, unavailableReason, type Center, type FilterValues, type GeoDistribution, type GeoLayer, type GeoUnavailableLayer } from "../geo-analytics";
import { formatNumber } from "../ui-model";
import "../geo.css";

const Map = lazy(() => import("../components/GeoAnalysisMap").then(module => ({ default: module.GeoAnalysisMap })));
const route = getRouteApi("/geo");
const icons = { population: Users, buildings: Building2, road_safety: Layers, hazard: ShieldAlert, facilities: MapPinned, land: Landmark };
const themeNames = { population: "Población", buildings: "Construcciones", road_safety: "Seguridad vial", land: "Suelo y valor", hazard: "Amenazas", facilities: "Equipamientos" };
const SEQUENTIAL = ["#d7ece9", "#8cc8bf", "#3f9c96", "#df9d48", "#c9663a", "#9b2f2f"];
const CATEGORICAL = ["#247f85", "#df9d48", "#7d8f9c", "#bd4f40", "#58aaa5", "#9fb7a4", "#6b4f9e", "#c9663a"];
const HAZARD: Record<string, string> = { "3": "#b3261e", "2": "#e07b28", "1": "#f2c14e", "13": "#9aa6ad" };
const SEVERITY: Record<string, string> = { "CON MUERTOS": "#8e1b1b", "CON HERIDOS": "#df7c28", "SOLO DANOS": "#7d8f9c" };
const palette = ["#58aaa5", "#247f85", "#df9d48", "#bd4f40", "#7d8f9c", "#9fb7a4", "#c9663a"];
const whole = (value: number | null | undefined) => value === null || value === undefined ? "—" : formatNumber(Math.round(value));
const decimal = (value: number | null | undefined) => value === null || value === undefined ? "—" : value.toLocaleString("es-CO", { maximumFractionDigits: 1 });
const money = (value: number) => value >= 1_000_000 ? `$${decimal(value / 1_000_000)} M` : `$${formatNumber(Math.round(value / 1000))} mil`;
const date = (value: string | null) => value ? new Date(`${value.slice(0, 10)}T12:00:00Z`).toLocaleDateString("es-CO", { day: "numeric", month: "short", year: "numeric" }) : "sin fecha publicada";
function formatValue(value: number | null, unit: string | null) {
  if (value === null) return "—";
  if (unit === "%") return `${decimal(value)} %`;
  if (unit === "COP/m²") return `${money(value)}/m²`;
  if (unit === "ha" || unit === "km²" || unit === "pisos") return `${decimal(value)} ${unit}`;
  if (unit === "m²") return `${whole(value)} m²`;
  return whole(value);
}

function useDebounced<T>(value: T, delay: number): T {
  const [settled, setSettled] = useState(value);
  useEffect(() => { const timer = window.setTimeout(() => setSettled(value), delay); return () => window.clearTimeout(timer); }, [value, delay]);
  return settled;
}

function chart(distribution: GeoDistribution): EChartsOption {
  const labels = distribution.items.map(item => item.label), values = distribution.items.map(item => item.value);
  if (distribution.kind === "parts" && distribution.items.length <= 4) {
    return { tooltip: { trigger: "item" }, legend: { bottom: 0, textStyle: { fontSize: 10 } }, color: palette, series: [{ type: "pie", radius: ["42%", "66%"], center: ["50%", "43%"], label: { show: false }, data: labels.map((name, i) => ({ name, value: values[i]! })) }] };
  }
  const horizontal = distribution.kind === "category" || labels.some(text => text.length > 12);
  const category = { type: "category" as const, data: labels, axisLabel: { color: "#607281", fontSize: 10, ...(horizontal ? { width: 110, overflow: "truncate" as const } : {}) }, axisTick: { show: false }, axisLine: { show: false } };
  const axis = { type: "value" as const, splitLine: { lineStyle: { color: "#eaf0f1" } }, axisLabel: { fontSize: 10 } };
  return { tooltip: { trigger: "axis" }, grid: { left: horizontal ? 120 : 42, right: 15, top: 12, bottom: 32 }, xAxis: horizontal ? axis : category, yAxis: horizontal ? { ...category, inverse: true } : axis, series: [{ type: "bar", data: values, itemStyle: { color: "#247f85", borderRadius: horizontal ? [0, 3, 3, 0] : [3, 3, 0, 0] }, barMaxWidth: 24 }] };
}

type ThemeOption = { label: string; theme: MapTheme; legend: [string, string][]; extrude: boolean };
function stepLegend(breaks: number[], colors: string[], format: (value: number) => string): [string, string][] {
  return breaks.map((value, i) => [colors[i]!, i === breaks.length - 1 ? `${format(value)}+` : `${format(value)}–${format(breaks[i + 1]!)}`]);
}
/** Map styling follows each layer's declared map field and breaks; nothing is inferred from data. */
function themes(layer: GeoLayer): ThemeOption {
  const field = layer.fields.find(item => item.name === layer.map_field)!;
  const described = (p: Record<string, unknown>) => {
    const raw = p[layer.map_field];
    return raw === undefined || raw === null ? "Sin dato publicado" : field.categories?.[String(raw)] ?? `${field.label}: ${typeof raw === "number" ? decimal(raw) : String(raw)}${field.unit ? ` ${field.unit}` : ""}`;
  };
  const steps = (colors: string[]) => layer.map_breaks.map((b, i) => [b, colors[i]!] as [number, string]);
  if (layer.analytics === "buildings") {
    const offset: ExpressionSpecification = ["max", ["coalesce", ["get", "level_offset"], 0], 0];
    return { label: "Pisos", extrude: true, legend: stepLegend(layer.map_breaks, SEQUENTIAL.slice(1), String), theme: { kind: "step", property: "floors", stops: steps(SEQUENTIAL.slice(1)), missing: "#aab5bb", base: ["*", offset, 3], height: ["*", ["+", offset, ["coalesce", ["get", "floors"], 1]], 3], label: p => `${p.floors ?? "Sin dato de"} pisos${Number(p.level_offset) > 0 ? ` · arranca en el piso ${p.level_offset}` : ""}${p.cantilever === 1 ? " · voladizo" : ""}${p.improvement === 1 ? " · mejora" : ""} · altura 3D esquemática` } };
  }
  if (layer.analytics === "census_blocks") {
    return { label: "Personas por manzana (2018)", extrude: true, legend: stepLegend(layer.map_breaks, SEQUENTIAL, whole), theme: { kind: "step", property: "persons", stops: steps(SEQUENTIAL), missing: "#c7d0d4", height: ["*", ["sqrt", ["coalesce", ["get", "persons"], 0]], 9], label: p => `${typeof p.persons === "number" ? formatNumber(p.persons) : "Sin dato de"} personas (2018)` } };
  }
  if (layer.analytics === "population_zones") {
    return { label: "Población proyectada 2026 por UPZ completa", extrude: false, legend: stepLegend(layer.map_breaks, SEQUENTIAL, whole), theme: { kind: "step", property: "persons", stops: steps(SEQUENTIAL), missing: "#c7d0d4", height: 0, label: p => `${String(p.upz_name ?? "UPZ")} · ${whole(typeof p.persons === "number" ? p.persons : null)} personas proyectadas (2026, UPZ completa)` } };
  }
  if (field.categories) {
    const byLabel: Record<string, string> = {};
    const colors = Object.entries(field.categories).map(([key, text]) => {
      byLabel[text] ??= layer.theme === "hazard" ? HAZARD[key] ?? "#9aa6ad" : layer.analytics === "events" ? SEVERITY[key] ?? "#7d8f9c" : CATEGORICAL[Object.keys(byLabel).length % CATEGORICAL.length]!;
      return [key, byLabel[text]!] as [string, string];
    });
    return { label: field.label, extrude: false, legend: Object.entries(byLabel).map(([text, color]) => [color, text]), theme: { kind: "match", property: field.name, colors, missing: "#c7d0d4", height: 0, label: described } };
  }
  if (field.kind === "measure" || field.kind === "count") {
    const format = field.unit === "COP/m²" ? money : decimal;
    return { label: `${field.label}${field.unit ? ` (${field.unit})` : ""}`, extrude: true, legend: stepLegend(layer.map_breaks, SEQUENTIAL, format), theme: { kind: "step", property: field.name, stops: steps(SEQUENTIAL), missing: "#d0d6d9", height: ["/", ["coalesce", ["get", field.name], 0], 25_000], label: described } };
  }
  return { label: layer.title, extrude: false, legend: [["#247f85", field.label]], theme: { kind: "match", property: field.name, colors: [], missing: "#247f85", height: 0, label: p => String(p[field.name] ?? layer.title) } };
}

function FilterControls({ layer, values, onChange }: { layer: GeoLayer; values: FilterValues; onChange: (values: FilterValues) => void }) {
  return <>{layer.filters.map(filter => {
    if (filter.kind === "range" && filter.minimum !== null && filter.maximum !== null) {
      // Wide ranges (floors 1-150) cap the slider; its top notch means "and above".
      const top = Math.min(filter.maximum, filter.minimum + 60);
      const [low, high] = (values[filter.name] || `${filter.minimum},${filter.maximum}`).split(",").map(Number) as [number, number];
      const full = low === filter.minimum && high === filter.maximum;
      const set = (a: number, b: number) => { const lo = Math.min(a, b), hi = Math.max(a, b); onChange({ ...values, [filter.name]: lo === filter.minimum && hi === filter.maximum ? "" : `${lo},${hi}` }); };
      return <fieldset key={filter.name} className="geo-range"><legend>{filter.label} <strong>{full ? "Todos" : `${low}–${high === filter.maximum && top < filter.maximum ? `${top}+` : high}`}</strong></legend>
        <label>Desde<input aria-label={`${filter.label} desde`} type="range" min={filter.minimum} max={top} value={Math.min(low, top)} onChange={event => set(Number(event.target.value), high)} /></label>
        <label>Hasta<input aria-label={`${filter.label} hasta`} type="range" min={filter.minimum} max={top} value={Math.min(high, top)} onChange={event => { const v = Number(event.target.value); set(low, v === top ? filter.maximum! : v); }} /></label>
      </fieldset>;
    }
    if (filter.kind === "set" && filter.options) {
      const all = Object.keys(filter.options), chosen = new Set((values[filter.name] || "").split(",").filter(Boolean));
      return <fieldset key={filter.name} className="geo-set"><legend>{filter.label}</legend>{all.map(key => <label key={key} className="geo-check"><input type="checkbox" checked={!chosen.size || chosen.has(key)} disabled={chosen.size === 1 && chosen.has(key)} onChange={event => { const next = new Set(chosen.size ? chosen : all); if (event.target.checked) next.add(key); else next.delete(key); onChange({ ...values, [filter.name]: next.size === all.length || !next.size ? "" : [...next].join(",") }); }} /> {filter.options![key]}</label>)}</fieldset>;
    }
    return null;
  })}</>;
}

function GeoWorkspace({ layer, city, onRefresh }: { layer: GeoLayer; city: { center: [number, number]; name: string }; onRefresh: () => void }) {
  const [minRadius, maxRadius] = radiusRange(layer);
  const events = layer.analytics === "events", populationZones = layer.analytics === "population_zones";
  const initialZoom = layer.analytics === "buildings" ? 15.5 : events ? 11.3 : 12.5;
  const startRadius = layer.analytics === "buildings" ? .4 : 1;
  const [mapUnavailable, setMapUnavailable] = useState(false);
  const [center, setCenter] = useState<Center>(city.center), [radius, setRadius] = useState(startRadius);
  const [selection, setSelection] = useState(initialCircleSelection(layer)), [threeD, setThreeD] = useState(layer.analytics === "buildings" || events);
  const [filterValues, setFilterValues] = useState<FilterValues>(() => initialFilters(layer)), [view, setView] = useState<MapView | null>(null);
  const option = useMemo(() => themes(layer), [layer]);
  // Debounce the serialized request: a fresh object each render must not restart the timer.
  const desiredParams = selectionParams(layer, selection ? center : null, radius, filterValues);
  const wanted = JSON.stringify(desiredParams);
  const settledKey = useDebounced(wanted, 160);
  const params = useMemo(() => JSON.parse(settledKey) as Record<string, string>, [settledKey]);
  const result = useQuery({ queryKey: ["geo-selection", layer.revision_id, params], queryFn: ({ signal }) => geoRead(params, geoSelectionSchema, signal), placeholderData: keepPreviousData, staleTime: 0, retry: 1 });
  const hexParams = events && view ? { ...params, view: "hexbins", resolution: String(resolutionForZoom(view.zoom)), west: view.bounds[0].toFixed(4), south: view.bounds[1].toFixed(4), east: view.bounds[2].toFixed(4), north: view.bounds[3].toFixed(4) } : null;
  const hexbins = useQuery({ queryKey: ["geo-hexbins", layer.revision_id, hexParams], queryFn: ({ signal }) => geoRead(hexParams!, geoHexbinsSchema, signal), enabled: Boolean(hexParams), placeholderData: keepPreviousData, staleTime: 0, retry: 1 });
  const hexData = !mapUnavailable && hexParams && settledKey === wanted ? usableGeoResult(hexbins, hexParams) : undefined;
  const hexFeatures = useMemo(() => hexData ? hexbinFeatures(hexData) : null, [hexData]);
  const data = mapUnavailable ? undefined : usableGeoResult(result, desiredParams, hexParams ? hexbins : undefined);
  const current = data !== undefined;
  const settling = result.isFetching || settledKey !== wanted || (events && hexbins.isFetching);
  const unavailable = mapUnavailable || result.isError || Boolean(hexParams && hexbins.isError);
  const retryAnalysis = () => { setMapUnavailable(false); void result.refetch(); if (hexParams) void hexbins.refetch(); };
  const reset = () => { setCenter(city.center); setRadius(startRadius); setFilterValues(initialFilters(layer)); setSelection(initialCircleSelection(layer)); };
  const exportSummary = () => {
    if (!data) return;
    const body = { layer: { id: layer.layer_id, revision: layer.revision_id, title: layer.title, city: city.name }, related_revisions: data.related_revisions, source: layer.source, ...(layer.table_join ? { table_join: layer.table_join } : {}), retrieved_to: layer.retrieved_to, selection: data.circle, filters: data.filters, count: data.count, totals: data.totals, distributions: data.distributions, statistics: data.statistics, method: data.method, method_notes: layer.method_notes, quality: layer.quality, exported_at: new Date().toISOString() };
    const url = URL.createObjectURL(new Blob([JSON.stringify(body, null, 2)], { type: "application/json" }));
    const link = document.createElement("a"); link.href = url; link.download = `cpdi-geo-${layer.layer_id}-${layer.revision_id}.json`; link.click(); setTimeout(() => URL.revokeObjectURL(url), 1000);
  };
  const headline = (data?.totals ?? []).slice(0, 4);
  const hexLegend: [string, string][] = [["#f1d9a6", "Menos"], ["#df9d48", ""], ["#c9663a", ""], ["#9b2f2f", `Más (${whole(hexData?.maximum)})`]];
  return <>
    <div className="geo-workspace">
      <aside className="geo-controls">
        <div className="geo-control-title"><CircleDot size={19} /><div><h2>Área de análisis</h2><span>{city.name} · {populationZones ? "Cabecera Municipal" : "capa completa publicada"}</span></div></div>
        <div className="geo-segmented" role="group" aria-label="Alcance"><button aria-pressed={selection} onClick={() => setSelection(true)}>{populationZones ? "UPZ por punto interior" : "Círculo"}</button><button aria-pressed={!selection} onClick={() => setSelection(false)}>{populationZones ? "112 UPZ urbanas" : "Toda la ciudad"}</button></div>
        <label>Radio <strong>{whole(radius * 1000)} m</strong><input aria-label="Radio de selección" type="range" min={minRadius} max={maxRadius} step="0.05" value={radius} disabled={!selection} onChange={event => setRadius(Number(event.target.value))} /></label>
        <p className="geo-control-hint">Arrastra el punto central o haz clic en el mapa para mover el área; usa el control ↔ del borde para cambiar el radio. Los totales se calculan sobre toda la capa retenida, no sobre lo que el mapa haya cargado.</p>
        {populationZones ? <p className="geo-control-hint"><strong>Se suman UPZ completas.</strong> El círculo selecciona sus puntos interiores; el total no estima personas dentro del círculo. La cobertura excluye población rural.</p> : null}
        <FilterControls layer={layer} values={filterValues} onChange={setFilterValues} />
        {option.extrude || events ? <label className="geo-check"><input type="checkbox" checked={threeD} onChange={event => setThreeD(event.target.checked)} /> Visualización 3D</label> : null}
        <button className="button button-secondary" onClick={reset}><RefreshCw size={14} /> Restablecer</button>
        <div className="geo-source-note"><strong>Método</strong><p>{layer.method_notes[0]}</p></div>
      </aside>
      <section className="geo-map-section" aria-label="Mapa y resultados">
        <div className="geo-stats" aria-live="polite" aria-busy={settling}>{(headline.length ? headline : [{ name: "loading", label: unavailable ? "Sin resultado" : "Calculando", value: null, unit: null }]).map(item => <div key={item.name}><span>{item.label}</span><strong>{current ? formatValue(item.value, item.unit) : "—"}</strong></div>)}</div>
        <div className="geo-map-stage">
          {!mapUnavailable && !result.isError && !hexbins.isError ? <Suspense fallback={<p className="geo-map-loading">Preparando el mapa…</p>}><Map layer={layer} filters={filterValues} theme={option.theme} center={center} radius={radius} selection={selection} threeD={threeD && (option.extrude || events)} selectedIds={selection && current ? data.feature_ids : null} hexbins={hexFeatures} initialZoom={initialZoom} onCenter={setCenter} onRadius={setRadius} onView={setView} onLayerError={() => setMapUnavailable(true)} /></Suspense> : null}
          <div className="geo-map-caption"><span className="geo-live-dot" />{layer.title}<span>{threeD ? "3D" : "2D"}</span></div>
          {settling ? <div className="geo-map-notice" role="status"><RefreshCw className="geo-spin" size={16} /> Calculando la selección sobre la capa completa…</div> : null}
          {mapUnavailable ? <div className="geo-map-notice geo-map-notice-error" role="alert"><p>No se pudo verificar la disponibilidad de las teselas. El mapa y el análisis se han ocultado.</p><button onClick={retryAnalysis}>Reintentar</button><button onClick={onRefresh}>Actualizar capas</button></div> : null}
          {result.isError ? <div className="geo-map-notice geo-map-notice-error" role="alert"><p>{result.error.message}</p><button onClick={retryAnalysis}>Reintentar</button><button onClick={onRefresh}>Actualizar capas</button></div> : null}
          {hexParams && hexbins.isError ? <div className="geo-map-notice geo-map-notice-error" role="alert"><p>{hexbins.error.message}</p><button onClick={retryAnalysis}>Reintentar</button><button onClick={onRefresh}>Actualizar capas</button></div> : null}
          {hexData?.truncated ? <div className="geo-map-notice" role="status">La vista muestra {whole(hexData.cells.length)} hexágonos; acerca el mapa para ver el detalle completo. Los totales de selección incluyen todos los registros filtrados.</div> : null}
          {current && data.feature_ids_truncated ? <div className="geo-map-notice" role="status">Los totales incluyen toda la selección; el resaltado del mapa se limita a {whole(data.feature_ids?.length)} elementos.</div> : null}
          {current && !settling && data.count === 0 ? <div className="geo-map-notice" role="status">No hay registros en esta selección. Mueve el área o restablece los filtros.</div> : null}
          <div className="geo-legend"><strong>{events && hexFeatures ? `Siniestros por hexágono · H3 ${hexData?.resolution ?? ""}` : option.label}</strong><div>{(events && hexFeatures ? hexLegend : option.legend).map(([color, text], i) => <span key={`${color}${i}`}><i style={{ background: color }} />{text}</span>)}</div><small>{events ? "Altura y color relativos al hexágono con más registros visibles" : "Gris: sin dato publicado"}</small></div>
        </div>
        <div className="geo-data-footer"><span>{whole(layer.row_count)} registros retenidos · {layer.source.publisher} · actualizado {date(layer.retrieved_to)}</span><button disabled={!current} onClick={exportSummary}><ArrowDownToLine size={14} /> Exportar análisis</button></div>
      </section>
    </div>
    <section className="geo-charts" aria-label="Gráficos de la selección">{(data?.distributions ?? []).map(item => <article className="geo-chart" key={item.name}><h3>{item.label}</h3><p>{item.note ?? (item.unit ? `Unidades: ${item.unit}` : "")}{item.missing ? ` · ${whole(item.missing)} sin dato` : ""}</p>{current && data.count && item.items.some(entry => entry.value > 0) ? <EChart label={item.label} option={chart(item)} height={225} /> : <div className="geo-chart-empty">{result.isError ? "No se pudo calcular la selección" : settling ? "Calculando…" : "Sin resultados para esta selección"}</div>}</article>)}
      {(data?.statistics ?? []).length ? <article className="geo-chart geo-stat-table"><h3>Estadísticas</h3><table><thead><tr><th>Variable</th><th>Con dato</th><th>Sin dato</th><th>Mediana</th><th>Máximo</th></tr></thead><tbody>{data!.statistics.map(stat => <tr key={stat.name}><td>{stat.label}{stat.unit ? ` (${stat.unit})` : ""}</td><td>{whole(stat.count)}</td><td>{whole(stat.missing)}</td><td>{decimal(stat.median)}</td><td>{decimal(stat.maximum)}</td></tr>)}</tbody></table></article> : null}
    </section>
    <CityBriefPanel selection={current && !settling ? data : undefined} />
    <details className="geo-method"><summary>Fuente, cobertura y método</summary>
      <p><a href={layer.source.landing_page} target="_blank" rel="noreferrer">{layer.source.publisher} · {layer.source.title}</a> · {layer.source.content_period}{layer.source.content_date ? ` · contenido fechado ${date(layer.source.content_date)}` : ""}. {layer.source.terms_url ? <a href={layer.source.terms_url} target="_blank" rel="noreferrer">Condiciones de uso</a> : <span>La fuente no declara licencia en su servicio.</span>}</p>
      {layer.table_join ? <div><p><a href={layer.table_join.table_url} target="_blank" rel="noreferrer">Tabla ODS original de población</a> · hoja {layer.table_join.sheet} · {whole(layer.table_join.input_rows)} filas de edición · {layer.table_join.selected_rows} UPZ de {layer.table_join.projection_year}. La tabla publica fórmulas en caché; los componentes se reconciliaron con cada total.</p><p><a href={layer.table_join.boundary_source.service_url} target="_blank" rel="noreferrer">Límites de las UPZ · {layer.table_join.boundary_source.publisher}</a> · {layer.table_join.matched_rows} códigos coincidentes, uno a uno. <a href={layer.table_join.boundary_source.landing_page} target="_blank" rel="noreferrer">Documentación cartográfica</a>. SHA256 de tabla: <code>{layer.table_join.table_sha256}</code>. La exportación incluye ambos recibos de origen.</p></div> : null}
      <p>Revisión {layer.revision_id}: {whole(layer.quality.source_rows)} filas de la fuente, {whole(layer.quality.retained)} retenidas; {whole(layer.quality.unparseable_geometry + layer.quality.wrong_geometry_type + layer.quality.collapsed_geometry)} sin geometría utilizable y {whole(layer.quality.outside_city_bounds)} fuera de la envolvente de la ciudad. {whole(layer.quality.repaired_geometry)} geometrías inválidas fueron reparadas.</p>
      {Object.keys(layer.quality.values_out_of_range).length ? <p>Valores fuera de rango tratados como no publicados: {Object.entries(layer.quality.values_out_of_range).map(([name, n]) => `${layer.fields.find(f => f.name === name)?.label ?? name} (${whole(n)})`).join(", ")}.</p> : null}
      {Object.keys(data?.related_revisions ?? {}).length ? <p>Revisiones relacionadas usadas en este cálculo: {Object.entries(data!.related_revisions).map(([id, revision]) => `${id} ${revision}`).join(" · ")}.</p> : null}
      {layer.method_notes.map(note => <p key={note}>{note}</p>)}
    </details>
  </>;
}

function Freshness({ layer, onReview }: { layer: GeoLayer; onReview: () => void }) {
  const historical = layer.source.content_date !== null && Number(layer.source.content_date.slice(0, 4)) < new Date().getFullYear() - 2;
  return <aside className="geo-freshness" aria-label="Vigencia de los datos"><div><strong>{layer.source.content_period}{layer.source.content_date ? ` · ${date(layer.source.content_date)}` : ""}{historical ? " · histórico" : ""}</strong><p>{layer.description} Consultado de la fuente el {date(layer.retrieved_to)}; la fecha de consulta no cambia la fecha del dato.</p></div><div className="geo-freshness-actions"><a href={layer.source.landing_page} target="_blank" rel="noreferrer">Fuente oficial</a><button onClick={onReview}>Ver fuentes por incorporar</button></div></aside>;
}

function Unavailable({ items }: { items: GeoUnavailableLayer[] }) {
  return <aside className="geo-unavailable" aria-label="Capas no disponibles"><strong>No disponibles en este momento</strong><ul>{items.map(item => <li key={item.layer_id}><span>{item.title}</span> — {item.customer_message ?? unavailableReason(item.code)} <code>{item.code}</code></li>)}</ul></aside>;
}

export function GeoScreen() {
  const search = route.useSearch(), navigate = route.useNavigate();
  const manifest = useQuery({ queryKey: ["geo-manifest"], queryFn: ({ signal }) => geoRead({ view: "manifest" }, geoManifestSchema, signal), staleTime: 600000, retry: false });
  const catalog = useQuery({ queryKey: ["geo-layers"], queryFn: ({ signal }) => geoRead({ view: "layers" }, geoCatalogSchema, signal), staleTime: 0, retry: 1 });
  const cities = catalog.data?.cities ?? [];
  const city = cities.find(item => item.city_id === search.city) ?? cities.find(item => item.city_id === "bogota") ?? cities[0];
  const layers = (catalog.data?.layers ?? []).filter(item => item.city_id === city?.city_id);
  const missing = (catalog.data?.unavailable ?? []).filter(item => item.city_id === city?.city_id);
  const layer = selectedGeoLayer(layers, missing, search.layer);
  const groups = Object.entries(themeNames).map(([key, name]) => [name, layers.filter(item => item.theme === key)] as const).filter(([, items]) => items.length);
  const review = () => void navigate({ search: { ...search, tab: "review" } });
  return <div className="geo-screen">
    <PageIntro eyebrow="Geo Analytics" title="Explora la ciudad completa." description="Capas urbanas retenidas completas: selecciona un área o toda la ciudad, filtra y compara. Las fuentes por incorporar tienen su propio espacio de revisión." actions={<Badge tone="warning">Servicio en revisión</Badge>} />
    <Tabs.Root value={search.tab} onValueChange={tab => void navigate({ search: { ...search, tab: tab === "review" ? "review" : "map" } })}><Tabs.List className="geo-tabs" aria-label="Espacios de Geo Analytics"><Tabs.Trigger value="map"><MapPinned size={16} /> Explorar mapa</Tabs.Trigger><Tabs.Trigger value="review"><ScanSearch size={16} /> Pendientes de revisión {manifest.data ? <span>{formatNumber(manifest.data.counts.geo_candidates)}</span> : null}</Tabs.Trigger></Tabs.List>
    {search.tab === "map" ? <Tabs.Content value="map">
      {catalog.isPending ? <p className="geo-notice" role="status">Consultando las capas publicadas…</p>
        : catalog.isError ? <div className="geo-notice" role="alert"><p>{catalog.error.message}</p><button className="button button-secondary" onClick={() => void catalog.refetch()}>Reintentar</button></div>
        : !city ? <div className="geo-notice" role="status"><p>Aún no hay capas completas publicadas en este entorno. Las fuentes identificadas siguen disponibles en «Pendientes de revisión».</p><button className="button button-secondary" onClick={review}>Ver fuentes</button></div>
        : <>
          <div className="geo-city-bar">{cities.length > 1 ? <label>Ciudad<select value={city.city_id} onChange={event => void navigate({ search: { tab: search.tab, city: event.target.value } })}>{cities.map(item => <option key={item.city_id} value={item.city_id}>{item.name}</option>)}</select></label> : <strong>{city.name}</strong>}<span>{layers.length} capas disponibles</span></div>
          {layers.length ? <nav className="geo-layer-groups" aria-label="Capas publicadas">{groups.map(([name, items]) => <div key={name} className="geo-layer-group"><span className="geo-layer-group-name">{name}</span><div className="geo-layer-picker">{items.map(item => { const Icon = icons[item.theme]; return <button key={item.layer_id} aria-pressed={item.layer_id === layer?.layer_id} onClick={() => void navigate({ search: { ...search, city: city.city_id, layer: item.layer_id } })}><Icon size={19} /><span><strong>{item.title}</strong><small>{formatNumber(item.row_count)} registros · {item.source.content_period}</small></span></button>; })}</div></div>)}</nav> : null}
          {missing.length ? <Unavailable items={missing} /> : null}
          {layer ? <>
            <Freshness layer={layer} onReview={review} />
            <GeoWorkspace key={`${layer.layer_id}:${layer.revision_id}`} layer={layer} city={{ center: city.center, name: city.name }} onRefresh={() => void catalog.refetch()} />
          </> : <div className="geo-notice" role="status"><p>{layers.length ? "La capa seleccionada no está disponible. Elige otra capa para continuar." : `${city.name} no tiene capas servibles en este momento.`}</p></div>}
        </>}
    </Tabs.Content> : <Tabs.Content value="review">{manifest.data ? <div className="geo-inventory-summary"><div><strong>{formatNumber(manifest.data.total)}</strong><span>Recursos en el inventario completo</span></div><div><strong>{formatNumber(manifest.data.counts.geo_candidates)}</strong><span>Candidatos geográficos por revisar</span></div><div><strong>{formatNumber(manifest.data.counts.not_downloaded)}</strong><span>Sin descarga completa registrada</span></div><div><strong>{formatNumber(manifest.data.counts.unconfirmed)}</strong><span>Descarga aún por confirmar</span></div></div> : null}<GeoRoadPublications /><GeoNewerSources /><GeoReviewCatalog /></Tabs.Content>}
    </Tabs.Root>
  </div>;
}
