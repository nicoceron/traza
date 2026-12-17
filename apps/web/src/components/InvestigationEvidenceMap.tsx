import { boundariesCredit } from "./SourceCredits";
import { useEffect, useRef, useState } from "react";
import type { Map as MapLibreMap, MapLayerMouseEvent } from "maplibre-gl";
import "maplibre-gl/dist/maplibre-gl.css";
import workerUrl from "maplibre-gl/dist/maplibre-gl-worker.mjs?worker&url";

type Department = { code: string; name: string; observationIds: string[] };
const paint = (codes: string[], selected: string | null) => ({
  color: ["case", ["==", ["get", "code"], selected ?? ""], "#f0b95a", ["in", ["get", "code"], ["literal", codes]], "#35d6c0", "#1c2c47"],
  opacity: ["case", ["in", ["get", "code"], ["literal", codes]], 0.9, 0.45],
});

/** IGAC geometry via geoBoundaries; only observations with an exact DIVIPOLA code appear. */
export function InvestigationEvidenceMap({ departments, selectedCode, onSelect }: { departments: Department[]; selectedCode: string | null; onSelect: (code: string) => void }) {
  const host = useRef<HTMLDivElement>(null);
  const mapRef = useRef<MapLibreMap | null>(null);
  const latest = useRef({ departments, selectedCode, onSelect });
  const [state, setState] = useState<"loading" | "ready" | "error">("loading");
  latest.current = { departments, selectedCode, onSelect };
  const apply = () => {
    const map = mapRef.current;
    if (!map?.getLayer("investigation-departments")) return;
    const values = paint(latest.current.departments.map(item => item.code), latest.current.selectedCode);
    map.setPaintProperty("investigation-departments", "fill-color", values.color as never);
    map.setPaintProperty("investigation-departments", "fill-opacity", values.opacity as never);
  };
  useEffect(() => {
    let disposed = false, destroy = () => {};
    void import("maplibre-gl").then(maplibregl => {
      if (!host.current || disposed) return;
      maplibregl.setWorkerUrl(workerUrl);
      const map = new maplibregl.Map({
        container: host.current, center: [-73.5, 4.4], zoom: 3.9, minZoom: 3, maxZoom: 8, attributionControl: false,
        style: { version: 8, sources: { departments: { type: "geojson", data: "/data/colombia-departments-igac-2024.geojson" } }, layers: [
          { id: "background", type: "background", paint: { "background-color": "#09111d" } },
          { id: "investigation-departments", type: "fill", source: "departments", paint: { "fill-color": "#1c2c47", "fill-opacity": 0.45 } },
          { id: "investigation-outline", type: "line", source: "departments", paint: { "line-color": "#7890b7", "line-width": 0.8 } },
        ] },
      });
      mapRef.current = map;
      const observer = new ResizeObserver(() => map.resize()); observer.observe(host.current);
      map.on("error", () => { if (!disposed) setState("error"); });
      map.on("load", () => { if (!disposed) { apply(); setState("ready"); } });
      map.addControl(new maplibregl.NavigationControl({ showCompass: false }), "top-right");
      map.addControl(new maplibregl.AttributionControl({ compact: true, customAttribution: boundariesCredit }));
      map.on("click", "investigation-departments", (event: MapLayerMouseEvent) => {
        const code = event.features?.[0]?.properties?.code;
        if (typeof code === "string" && latest.current.departments.some(item => item.code === code)) latest.current.onSelect(code);
      });
      destroy = () => { observer.disconnect(); mapRef.current = null; map.remove(); };
    }).catch(() => { if (!disposed) setState("error"); });
    return () => { disposed = true; destroy(); };
  }, []);
  useEffect(apply, [departments, selectedCode]);
  return <div className="territory-map-container">
    <div ref={host} className="territory-map investigation-map" role="region" aria-label={`Mapa de departamentos con evidencia: ${departments.map(item => item.name).join(", ") || "ninguno"}`} data-map-state={state} />
    {state === "error" ? <p className="map-status" role="alert">No se pudo dibujar el mapa. La lista de departamentos permite la misma selección.</p> : state === "loading" ? <p className="map-status" role="status">Cargando límites departamentales…</p> : null}
  </div>;
}
