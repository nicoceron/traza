import { useEffect, useRef, useState } from "react";
import { circle } from "@turf/circle";
import type { ExpressionSpecification, GeoJSONSource, Map as LibreMap } from "maplibre-gl";
import type { FeatureCollection, Polygon } from "geojson";
import { radiusRange, selectionEdge, selectionRadius, tileFilter, tileTemplate, type FilterValues, type Bounds, type Center, type GeoLayer } from "../geo-analytics";
import "maplibre-gl/dist/maplibre-gl.css";
import workerUrl from "maplibre-gl/dist/maplibre-gl-worker.mjs?worker&url";

/** Colors either by numeric steps or by exact category keys; heights are declared per layer. */
export type MapTheme = {
  property: string; missing: string; label: (properties: Record<string, unknown>) => string;
  height: ExpressionSpecification | number; base?: ExpressionSpecification;
} & ({ kind: "step"; stops: [number, string][] } | { kind: "match"; colors: [string, string][] });
export type MapView = { bounds: Bounds; zoom: number; center: Center };
type Props = {
  layer: GeoLayer; filters: FilterValues; theme: MapTheme; center: Center; radius: number; selection: boolean; threeD: boolean;
  selectedIds: number[] | null; hexbins: FeatureCollection<Polygon, { cell: string; count: number; share: number }> | null;
  initialZoom: number; onLayerError: () => void; onCenter: (center: Center) => void; onRadius: (radius: number) => void; onView: (view: MapView) => void;
};
const empty: FeatureCollection = { type: "FeatureCollection", features: [] };
const HEX_COLORS: [number, string][] = [[0, "#f1d9a6"], [.25, "#df9d48"], [.5, "#c9663a"], [.75, "#9b2f2f"]];

function colorExpression(theme: MapTheme): ExpressionSpecification {
  if (theme.kind === "match") {
    if (!theme.colors.length) return ["literal", theme.missing] as unknown as ExpressionSpecification;
    return ["match", ["to-string", ["get", theme.property]], ...theme.colors.flat(), theme.missing] as unknown as ExpressionSpecification;
  }
  const steps = theme.stops.flatMap(([value, color], index) => index === 0 ? [color] : [value, color]);
  return ["case", ["==", ["typeof", ["get", theme.property]], "number"], ["step", ["get", theme.property], ...steps] as unknown as ExpressionSpecification, theme.missing];
}

export function GeoAnalysisMap(props: Props) {
  const host = useRef<HTMLDivElement>(null), mapRef = useRef<LibreMap | null>(null);
  const current = useRef(props); current.current = props;
  const [state, setState] = useState<"loading" | "ready" | "error">("loading");
  const [zoom, setZoom] = useState(props.initialZoom);
  const sync = useRef<() => void>(() => {});
  const highlighted = useRef<number[]>([]);
  useEffect(() => {
    let disposed = false, cleanup = () => {};
    void import("maplibre-gl").then(lib => {
      if (!host.current || disposed) return;
      lib.setWorkerUrl(workerUrl);
      const p = current.current, sourceLayer = p.layer.tiles.layer_name;
      const map = new lib.Map({
        container: host.current, center: p.center, zoom: p.initialZoom, maxZoom: 19, minZoom: 9, pitch: p.threeD ? 50 : 0, bearing: -12, attributionControl: false,
        maxBounds: [[p.layer.bounds?.[0] ?? -82, (p.layer.bounds?.[1] ?? -5) - .15], [(p.layer.bounds?.[2] ?? -66) + .15, (p.layer.bounds?.[3] ?? 14) + .15]],
        transformRequest: url => ({ url, ...(url.startsWith("https://tile.openstreetmap.org/") ? { referrerPolicy: "strict-origin-when-cross-origin" as ReferrerPolicy } : {}) }),
        style: { version: 8, sources: { basemap: { type: "raster", tiles: ["https://tile.openstreetmap.org/{z}/{x}/{y}.png"], tileSize: 256, maxzoom: 19, attribution: '© <a href="https://www.openstreetmap.org/copyright" target="_blank" rel="noreferrer">OpenStreetMap contributors</a>' } }, layers: [{ id: "background", type: "background", paint: { "background-color": "#edf1f0" } }, { id: "basemap", type: "raster", source: "basemap", paint: { "raster-saturation": -0.85, "raster-opacity": 0.6 } }] },
      });
      mapRef.current = map;
      const observer = new ResizeObserver(() => map.resize()); observer.observe(host.current);
      map.addControl(new lib.NavigationControl({ visualizePitch: true }), "top-right");
      map.addControl(new lib.ScaleControl({ unit: "metric" }), "bottom-right");
      map.addControl(new lib.AttributionControl({ compact: false, customAttribution: `${p.layer.source.publisher} · ${p.layer.source.content_period}` }), "bottom-right");

      const pin = document.createElement("button"); pin.type = "button"; pin.className = "geo-center-pin";
      pin.setAttribute("aria-label", "Centro del área. Usa las flechas para mover la selección."); pin.title = "Arrastra para mover el área";
      pin.addEventListener("click", event => event.stopPropagation());
      pin.addEventListener("keydown", event => {
        const step = ({ ArrowUp: [0, .001], ArrowDown: [0, -.001], ArrowLeft: [-.001, 0], ArrowRight: [.001, 0] } as Record<string, Center>)[event.key];
        if (!step) return;
        event.preventDefault(); event.stopPropagation();
        const c = current.current.center; current.current.onCenter([c[0] + step[0], c[1] + step[1]]);
      });
      const edge = document.createElement("button"); edge.type = "button"; edge.className = "geo-radius-pin"; edge.textContent = "↔"; edge.title = "Arrastra para cambiar el radio";
      edge.addEventListener("click", event => event.stopPropagation());
      edge.addEventListener("keydown", event => {
        const direction = ["ArrowUp", "ArrowRight", "+", "="].includes(event.key) ? 1 : ["ArrowDown", "ArrowLeft", "-"].includes(event.key) ? -1 : 0;
        if (!direction) return;
        event.preventDefault(); event.stopPropagation();
        const [low, high] = radiusRange(current.current.layer), r = current.current.radius;
        current.current.onRadius(Math.round(Math.max(low, Math.min(high, r + direction * .05)) * 20) / 20);
      });
      const marker = new lib.Marker({ element: pin, draggable: true }).setLngLat(p.center);
      const edgeMarker = new lib.Marker({ element: edge, draggable: true }).setLngLat(selectionEdge(p.center, p.radius));
      let moving = false, resizing = false, frame = 0;
      const publishCenter = () => { const at = marker.getLngLat(); current.current.onCenter([at.lng, at.lat]); };
      const publishRadius = () => { const at = edgeMarker.getLngLat(), q = current.current; const radius = selectionRadius(q.layer, q.center, [at.lng, at.lat]); q.onRadius(radius); return radius; };
      marker.on("dragstart", () => { moving = true; });
      marker.on("drag", () => { cancelAnimationFrame(frame); frame = requestAnimationFrame(publishCenter); });
      marker.on("dragend", () => { cancelAnimationFrame(frame); moving = false; publishCenter(); });
      edgeMarker.on("dragstart", () => { resizing = true; });
      edgeMarker.on("drag", () => { cancelAnimationFrame(frame); frame = requestAnimationFrame(publishRadius); });
      edgeMarker.on("dragend", () => { cancelAnimationFrame(frame); resizing = false; edgeMarker.setLngLat(selectionEdge(current.current.center, publishRadius())); });

      const popup = new lib.Popup({ closeButton: false, closeOnClick: true, offset: 12 });
      const refresh = () => {
        if (!map.getSource("layer")) return;
        const q = current.current, active = q.selection && q.selectedIds !== null;
        (map.getSource("selection") as GeoJSONSource).setData(q.selection ? circle(q.center, q.radius, { steps: 96, units: "kilometers" }) : empty);
        (map.getSource("hexbins") as GeoJSONSource).setData(q.hexbins ?? empty);
        const base = colorExpression(q.theme);
        const filter = tileFilter(q.layer, q.filters);
        for (const id of ["layer-fill", "layer-extrusion", "layer-points"]) if (map.getLayer(id)) map.setFilter(id, filter);
        const color: ExpressionSpecification = active ? ["case", ["boolean", ["feature-state", "selected"], false], base, "#c9d2d6"] : base;
        for (const id of ["layer-fill", "layer-extrusion"]) {
          if (!map.getLayer(id)) continue;
          map.setPaintProperty(id, id === "layer-fill" ? "fill-color" : "fill-extrusion-color", color);
        }
        if (map.getLayer("layer-points")) map.setPaintProperty("layer-points", "circle-color", color);
        if (map.getLayer("layer-extrusion")) {
          map.setPaintProperty("layer-extrusion", "fill-extrusion-height", q.theme.height);
          map.setPaintProperty("layer-extrusion", "fill-extrusion-base", q.theme.base ?? 0);
        }
        const polygons = q.layer.geometry_kind === "polygon";
        const hexes = Boolean(q.hexbins);
        if (polygons) {
          map.setLayoutProperty("layer-extrusion", "visibility", q.threeD ? "visible" : "none");
          map.setLayoutProperty("layer-fill", "visibility", q.threeD ? "none" : "visible");
        }
        map.setLayoutProperty("hex-extrusion", "visibility", hexes && q.threeD ? "visible" : "none");
        map.setLayoutProperty("hex-fill", "visibility", hexes && !q.threeD ? "visible" : "none");
        // Tiles carry the retained feature id as the MVT feature id; feature state is keyed
        // by that id per source, independent of which tiles are currently loaded.
        const next = active ? q.selectedIds! : [];
        if (next !== highlighted.current) {
          map.removeFeatureState({ source: "layer", sourceLayer });
          for (const fid of next) map.setFeatureState({ source: "layer", sourceLayer, id: fid }, { selected: true });
          highlighted.current = next;
        }
        if (!moving) marker.setLngLat(q.center);
        if (!resizing) edgeMarker.setLngLat(selectionEdge(q.center, q.radius));
        edge.setAttribute("aria-label", `Cambiar radio del área: ${Math.round(q.radius * 1000)} metros. Arrastra o usa las flechas.`);
        if (q.selection) { if (!pin.isConnected) marker.addTo(map); if (!edge.isConnected) edgeMarker.addTo(map); }
        else { marker.remove(); edgeMarker.remove(); }
      };
      sync.current = refresh;
      const publishView = () => {
        const b = map.getBounds(), c = map.getCenter();
        setZoom(map.getZoom());
        current.current.onView({ bounds: [b.getWest(), b.getSouth(), b.getEast(), b.getNorth()], zoom: map.getZoom(), center: [c.lng, c.lat] });
      };
      map.on("load", () => {
        if (disposed) return;
        const q = current.current;
        map.addSource("layer", { type: "vector", tiles: [`${window.location.origin}${tileTemplate(q.layer)}`], minzoom: q.layer.tiles.min_zoom, maxzoom: q.layer.tiles.max_zoom, ...(q.layer.bounds ? { bounds: q.layer.bounds } : {}) });
        map.addSource("selection", { type: "geojson", data: empty });
        map.addSource("hexbins", { type: "geojson", data: empty });
        const hexColor: ExpressionSpecification = ["step", ["get", "share"], ...HEX_COLORS.flatMap(([v, c], i) => i === 0 ? [c] : [v, c])] as unknown as ExpressionSpecification;
        map.addLayer({ id: "selection-fill", type: "fill", source: "selection", paint: { "fill-color": "#11766d", "fill-opacity": 0.05 } });
        if (q.layer.geometry_kind === "polygon") {
          map.addLayer({ id: "layer-fill", type: "fill", source: "layer", "source-layer": q.layer.tiles.layer_name, paint: { "fill-color": "#247f85", "fill-opacity": 0.82, "fill-outline-color": "rgba(255,255,255,0.35)" } });
          map.addLayer({ id: "layer-extrusion", type: "fill-extrusion", source: "layer", "source-layer": q.layer.tiles.layer_name, paint: { "fill-extrusion-color": "#247f85", "fill-extrusion-height": q.theme.height, "fill-extrusion-opacity": 0.9, "fill-extrusion-base": 0 } });
        } else {
          // Individual records appear only close in; aggregated cells carry the overview.
          map.addLayer({ id: "layer-points", type: "circle", source: "layer", "source-layer": q.layer.tiles.layer_name, minzoom: q.layer.tiles.min_zoom, paint: { "circle-radius": ["interpolate", ["linear"], ["zoom"], 12, 1.5, 17, 5], "circle-color": "#247f85", "circle-opacity": 0.8 } });
        }
        map.addLayer({ id: "hex-fill", type: "fill", source: "hexbins", paint: { "fill-color": hexColor, "fill-opacity": 0.78, "fill-outline-color": "rgba(255,255,255,0.5)" } });
        map.addLayer({ id: "hex-extrusion", type: "fill-extrusion", source: "hexbins", paint: { "fill-extrusion-color": hexColor, "fill-extrusion-height": ["*", ["get", "share"], 1400], "fill-extrusion-opacity": 0.86 } });
        map.addLayer({ id: "selection-line", type: "line", source: "selection", paint: { "line-color": "#07645c", "line-width": 2.5 } });
        refresh(); setState("ready"); publishView();
      });
      map.on("moveend", publishView);
      map.on("click", event => { if (current.current.selection) current.current.onCenter([event.lngLat.lng, event.lngLat.lat]); });
      for (const id of ["layer-fill", "layer-extrusion", "layer-points", "hex-fill", "hex-extrusion"]) {
        map.on("mousemove", id, event => {
          const properties = event.features?.[0]?.properties;
          if (!properties) return;
          const text = id.startsWith("hex") ? `${properties.count} registros en esta celda` : current.current.theme.label(properties);
          popup.setLngLat(event.lngLat).setText(text).addTo(map);
        });
        map.on("mouseleave", id, () => popup.remove());
      }
      let layerErrorReported = false;
      map.on("error", event => {
        if (disposed) return;
        if ("sourceId" in event && event.sourceId === "layer" && !layerErrorReported) {
          layerErrorReported = true;
          current.current.onLayerError();
        } else if (!map.getSource("layer")) setState("error");
      });
      cleanup = () => { cancelAnimationFrame(frame); observer.disconnect(); popup.remove(); marker.remove(); edgeMarker.remove(); map.remove(); mapRef.current = null; sync.current = () => {}; };
    }).catch(() => { if (!disposed) setState("error"); });
    return () => { disposed = true; cleanup(); };
  }, []);
  useEffect(() => { sync.current(); }, [props.center, props.radius, props.selection, props.selectedIds, props.hexbins, props.theme, props.filters]);
  useEffect(() => { sync.current(); const reduced = window.matchMedia("(prefers-reduced-motion: reduce)").matches; mapRef.current?.easeTo({ pitch: props.threeD ? 50 : 0, duration: reduced ? 0 : 450 }); }, [props.threeD]);
  const belowTiles = zoom < props.layer.tiles.min_zoom;
  return <>
    <div ref={host} className="geo-map-canvas" role="region" aria-label={`Mapa: ${props.layer.title}`} data-map-state={state} />
    {state === "error" ? <p className="geo-map-error" role="alert">No se pudo iniciar el mapa. Las estadísticas siguen disponibles.</p> : state === "loading" ? <p className="geo-map-loading" role="status">Preparando el mapa…</p> : null}
    {state === "ready" && belowTiles && !props.hexbins ? <p className="geo-map-zoom-hint" role="status">Acerca el mapa para dibujar esta capa. Los totales ya incluyen toda la selección.</p> : null}
  </>;
}
