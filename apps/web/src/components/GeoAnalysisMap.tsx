import { useEffect, useRef, useState } from "react";
import { circle } from "@turf/circle";
import type { Map as LibreMap, Marker, GeoJSONSource } from "maplibre-gl";
import type { FeatureCollection, Geometry } from "geojson";
import { selectionEdge, selectionRadius, selectionRadiusMax, type Center, type GeoLayer, type GeoProperties } from "../geo-analytics";
import "maplibre-gl/dist/maplibre-gl.css";
import workerUrl from "maplibre-gl/dist/maplibre-gl-worker.mjs?worker&url";

type Props = {
  data: FeatureCollection<Geometry, GeoProperties>; layer: GeoLayer; center: Center; radius: number;
  selection: boolean; threeD: boolean; initialCenter: Center; bbox: [number, number, number, number] | null;
  onCenter: (center: Center) => void; onRadius: (radius: number) => void; onViewport: (center: Center) => void;
};
const empty: FeatureCollection = { type: "FeatureCollection", features: [] };

export function GeoAnalysisMap(props: Props) {
  const host = useRef<HTMLDivElement>(null), mapRef = useRef<LibreMap | null>(null), markerRef = useRef<Marker | null>(null);
  const current = useRef(props); current.current = props;
  const [state, setState] = useState("loading");
  const sync = useRef<() => void>(() => {});
  useEffect(() => {
    let disposed = false;
    let cleanup = () => {};
    void import("maplibre-gl").then(lib => {
      if (!host.current || disposed) return;
      lib.setWorkerUrl(workerUrl);
      const map = new lib.Map({ container: host.current, center: current.current.initialCenter, zoom: current.current.layer === "crashes" ? 12.6 : 14.5, maxZoom: 19, minZoom: 9, pitch: current.current.threeD ? 48 : 0, bearing: -12, attributionControl: false,
        transformRequest: url => ({ url, ...(url.startsWith("https://tile.openstreetmap.org/") ? { referrerPolicy: "strict-origin-when-cross-origin" as ReferrerPolicy } : {}) }),
        style: { version: 8, sources: { basemap: { type: "raster", tiles: ["https://tile.openstreetmap.org/{z}/{x}/{y}.png"], tileSize: 256, maxzoom: 19, attribution: '© <a href="https://www.openstreetmap.org/copyright" target="_blank" rel="noreferrer">OpenStreetMap contributors</a>' } }, layers: [{ id: "background", type: "background", paint: { "background-color": "#edf1f0" } }, { id: "basemap", type: "raster", source: "basemap", paint: { "raster-saturation": -0.85, "raster-opacity": 0.64 } }] },
      });
      mapRef.current = map;
      const observer = new ResizeObserver(() => map.resize()); observer.observe(host.current);
      map.addControl(new lib.NavigationControl({ visualizePitch: true }), "top-right");
      map.addControl(new lib.ScaleControl({ unit: "metric" }), "bottom-right");
      map.addControl(new lib.AttributionControl({ compact: false }), "bottom-right");
      const markerElement = document.createElement("button"); markerElement.type = "button"; markerElement.className = "geo-center-pin"; markerElement.setAttribute("aria-label", "Centro del área. Usa las flechas para mover la selección.");
      markerElement.title = "Arrastra para mover el área";
      markerElement.addEventListener("click", event => event.stopPropagation());
      markerElement.addEventListener("keydown", event => {
        const steps: Record<string, Center> = { ArrowUp: [0, .001], ArrowDown: [0, -.001], ArrowLeft: [-.001, 0], ArrowRight: [.001, 0] };
        const step = steps[event.key]; if (!step) return;
        event.preventDefault(); event.stopPropagation(); const center = current.current.center;
        current.current.onCenter([center[0] + step[0], center[1] + step[1]]);
      });
      const marker = new lib.Marker({ element: markerElement, draggable: true }).setLngLat(current.current.center);
      markerRef.current = marker;
      const edgeElement = document.createElement("button"); edgeElement.type = "button"; edgeElement.className = "geo-radius-pin"; edgeElement.textContent = "↔";
      edgeElement.title = "Arrastra para cambiar el radio";
      edgeElement.addEventListener("click", event => event.stopPropagation());
      edgeElement.addEventListener("keydown", event => {
        const direction = ["ArrowUp", "ArrowRight", "+", "="].includes(event.key) ? 1 : ["ArrowDown", "ArrowLeft", "-"].includes(event.key) ? -1 : 0;
        if (!direction) return;
        event.preventDefault(); event.stopPropagation();
        const p = current.current;
        p.onRadius(Math.round(Math.max(.2, Math.min(selectionRadiusMax(p.layer), p.radius + direction * .05)) * 20) / 20);
      });
      const edgeMarker = new lib.Marker({ element: edgeElement, draggable: true }).setLngLat(selectionEdge(current.current.center, current.current.radius));
      let dragFrame = 0, radiusFrame = 0, dragging = false, resizing = false;
      const publishCenter = () => { const p = marker.getLngLat(); current.current.onCenter([p.lng, p.lat]); };
      marker.on("dragstart", () => { dragging = true; });
      marker.on("drag", () => {
        cancelAnimationFrame(dragFrame);
        dragFrame = requestAnimationFrame(publishCenter);
      });
      marker.on("dragend", () => { cancelAnimationFrame(dragFrame); dragging = false; publishCenter(); });
      const publishRadius = () => {
        const p = current.current, edge = edgeMarker.getLngLat();
        const radius = selectionRadius(p.layer, p.center, [edge.lng, edge.lat]);
        p.onRadius(radius); return radius;
      };
      edgeMarker.on("dragstart", () => { resizing = true; });
      edgeMarker.on("drag", () => { cancelAnimationFrame(radiusFrame); radiusFrame = requestAnimationFrame(publishRadius); });
      edgeMarker.on("dragend", () => {
        cancelAnimationFrame(radiusFrame); resizing = false;
        edgeMarker.setLngLat(selectionEdge(current.current.center, publishRadius()));
      });
      const popup = new lib.Popup({ closeButton: false, closeOnClick: true, offset: 12 });
      const refresh = () => {
        if (!map.getSource("analysis")) return;
        const p = current.current;
        (map.getSource("analysis") as GeoJSONSource).setData(p.data);
        (map.getSource("selection") as GeoJSONSource).setData(p.selection ? circle(p.center, p.radius, { steps: 96, units: "kilometers" }) : empty);
        const b = p.bbox;
        (map.getSource("coverage") as GeoJSONSource).setData(b ? { type: "Feature", properties: {}, geometry: { type: "Polygon", coordinates: [[[b[0], b[1]], [b[2], b[1]], [b[2], b[3]], [b[0], b[3]], [b[0], b[1]]]] } } : empty);
        map.setLayoutProperty("analysis-3d", "visibility", p.threeD ? "visible" : "none");
        map.setLayoutProperty("analysis-fill", "visibility", p.threeD ? "none" : "visible");
        const thresholds: [number, number, number] = p.layer === "buildings" ? [2, 5, 10] : p.layer === "crashes" ? [3, 10, 25] : [50, 150, 400];
        const colors: import("maplibre-gl").ExpressionSpecification = ["case", ["<", ["get", "value"], 0], "#95a2aa", ["step", ["get", "value"], "#58aaa5", thresholds[0], "#247f85", thresholds[1], "#df9d48", thresholds[2], "#bd4f40"]];
        map.setPaintProperty("analysis-3d", "fill-extrusion-color", colors);
        map.setPaintProperty("analysis-fill", "fill-color", colors);
        if (!dragging) marker.setLngLat(p.center);
        if (!resizing) edgeMarker.setLngLat(selectionEdge(p.center, p.radius));
        edgeElement.setAttribute("aria-label", `Cambiar radio del área: ${Math.round(p.radius * 1000)} metros. Arrastra o usa las flechas.`);
        if (p.selection) {
          if (!markerElement.isConnected) marker.addTo(map);
          if (!edgeElement.isConnected) edgeMarker.addTo(map);
        } else { marker.remove(); edgeMarker.remove(); }
      };
      sync.current = refresh;
      map.on("load", () => {
        if (disposed) return;
        map.addSource("analysis", { type: "geojson", data: empty }); map.addSource("selection", { type: "geojson", data: empty }); map.addSource("coverage", { type: "geojson", data: empty });
        map.addLayer({ id: "coverage-line", type: "line", source: "coverage", paint: { "line-color": "#50677b", "line-width": 1.5, "line-dasharray": [4, 3] } });
        map.addLayer({ id: "selection-fill", type: "fill", source: "selection", paint: { "fill-color": "#11766d", "fill-opacity": 0.045 } });
        map.addLayer({ id: "analysis-fill", type: "fill", source: "analysis", paint: { "fill-color": "#247f85", "fill-opacity": 0.85 } });
        map.addLayer({ id: "analysis-3d", type: "fill-extrusion", source: "analysis", paint: { "fill-extrusion-color": "#247f85", "fill-extrusion-height": ["get", "height"], "fill-extrusion-opacity": 0.88, "fill-extrusion-base": 0 } });
        map.addLayer({ id: "selection-line", type: "line", source: "selection", paint: { "line-color": "#07645c", "line-width": 2.5 } });
        refresh(); setState("ready");
      });
      map.on("moveend", () => { const p = map.getCenter(); current.current.onViewport([p.lng, p.lat]); });
      map.on("click", event => {
        if (current.current.selection) current.current.onCenter([event.lngLat.lng, event.lngLat.lat]);
      });
      for (const layer of ["analysis-fill", "analysis-3d"]) {
        map.on("mousemove", layer, event => { const label = event.features?.[0]?.properties?.label; if (typeof label === "string") popup.setLngLat(event.lngLat).setText(label).addTo(map); });
        map.on("mouseleave", layer, () => popup.remove());
      }
      map.on("error", () => { if (!disposed && !map.getSource("analysis")) setState("error"); });
      cleanup = () => { cancelAnimationFrame(dragFrame); cancelAnimationFrame(radiusFrame); observer.disconnect(); popup.remove(); marker.remove(); edgeMarker.remove(); map.remove(); mapRef.current = null; markerRef.current = null; sync.current = () => {}; };
    }).catch(() => { if (!disposed) setState("error"); });
    return () => { disposed = true; cleanup(); };
  }, []);
  useEffect(() => { sync.current(); }, [props.data, props.center, props.radius, props.selection, props.bbox]);
  useEffect(() => { sync.current(); const reduced = window.matchMedia("(prefers-reduced-motion: reduce)").matches; mapRef.current?.easeTo({ pitch: props.threeD ? 48 : 0, duration: reduced ? 0 : 450 }); }, [props.threeD]);
  return <><div ref={host} className="geo-map-canvas" role="region" aria-label="Mapa de análisis geográfico" data-map-state={state} />{state === "error" ? <p className="geo-map-error" role="alert">No se pudo iniciar el mapa. Las estadísticas siguen disponibles.</p> : state === "loading" ? <p className="geo-map-loading" role="status">Preparando el mapa…</p> : null}</>;
}
