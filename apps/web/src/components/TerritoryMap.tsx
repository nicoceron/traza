import { boundariesCredit } from "./SourceCredits";
import { useEffect, useRef, useState } from "react";
import type { Map as MapLibreMap, MapLayerMouseEvent } from "maplibre-gl";
import "maplibre-gl/dist/maplibre-gl.css";
import workerUrl from "maplibre-gl/dist/maplibre-gl-worker.mjs?worker&url";

export function TerritoryMap({ selectedCode, onSelect }: { selectedCode: string; onSelect: (code: string) => void }) {
  const host = useRef<HTMLDivElement>(null);
  const mapRef = useRef<MapLibreMap | null>(null);
  const onSelectRef = useRef(onSelect);
  const selectedCodeRef = useRef(selectedCode);
  const [error, setError] = useState(false);
  const [ready, setReady] = useState(false);
  onSelectRef.current = onSelect;
  selectedCodeRef.current = selectedCode;

  useEffect(() => {
    let disposed = false;
    let destroy: () => void = () => {};
    void import("maplibre-gl").then((maplibregl) => {
      if (!host.current || disposed) return;
      // MapLibre 6 ships a separate module worker. Vite must bundle its imports.
      maplibregl.setWorkerUrl(workerUrl);
      const map = new maplibregl.Map({
        container: host.current,
        center: [-73.5, 4.4],
        zoom: 3.9,
        minZoom: 3,
        maxZoom: 8,
        attributionControl: false,
        style: {
          version: 8,
          sources: {
            departments: {
              type: "geojson",
              data: "/data/colombia-departments-igac-2024.geojson",
            },
          },
          layers: [
            { id: "background", type: "background", paint: { "background-color": "#09111d" } },
            {
              id: "departments-fill",
              type: "fill",
              source: "departments",
              paint: {
                "fill-color": ["case", ["==", ["get", "code"], selectedCode], "#35d6c0", "#1c2c47"],
                "fill-opacity": ["case", ["==", ["get", "code"], selectedCode], 0.9, 0.74],
              },
            },
            {
              id: "departments-outline",
              type: "line",
              source: "departments",
              paint: { "line-color": "#7890b7", "line-width": 0.8, "line-opacity": 0.85 },
            },
          ],
        },
      });
      mapRef.current = map;
      const observer = new ResizeObserver(() => map.resize());
      observer.observe(host.current);
      map.on("error", () => { if (!disposed) setError(true); });
      map.on("load", () => {
        if (disposed) return;
        map.setPaintProperty("departments-fill", "fill-color", ["case", ["==", ["get", "code"], selectedCodeRef.current], "#35d6c0", "#1c2c47"]);
        map.setPaintProperty("departments-fill", "fill-opacity", ["case", ["==", ["get", "code"], selectedCodeRef.current], 0.9, 0.74]);
        setReady(true);
        setError(false);
      });
      map.addControl(new maplibregl.NavigationControl({ showCompass: false }), "top-right");
      map.addControl(new maplibregl.AttributionControl({
        compact: true,
        customAttribution: boundariesCredit,
      }));
      map.on("mouseenter", "departments-fill", () => { map.getCanvas().style.cursor = "pointer"; });
      map.on("mouseleave", "departments-fill", () => { map.getCanvas().style.cursor = ""; });
      map.on("click", "departments-fill", (event: MapLayerMouseEvent) => {
        const code = event.features?.[0]?.properties?.code;
        if (typeof code === "string") onSelectRef.current(code);
      });
      destroy = () => {
        observer.disconnect();
        mapRef.current = null;
        map.remove();
      };
    }).catch(() => { if (!disposed) setError(true); });
    return () => {
      disposed = true;
      destroy();
    };
  }, []);

  useEffect(() => {
    const map = mapRef.current;
    if (!map?.getLayer("departments-fill")) return;
    map.setPaintProperty("departments-fill", "fill-color", ["case", ["==", ["get", "code"], selectedCode], "#35d6c0", "#1c2c47"]);
    map.setPaintProperty("departments-fill", "fill-opacity", ["case", ["==", ["get", "code"], selectedCode], 0.9, 0.74]);
  }, [selectedCode]);

  return <div className="territory-map-container">
    <div ref={host} className="territory-map" role="region" aria-label={`Mapa departamental con departamento ${selectedCode} seleccionado`} data-map-state={error ? "error" : ready ? "ready" : "loading"} />
    {error ? <p className="map-status" role="alert">No se pudo dibujar el mapa. Puedes seguir consultando los indicadores con el selector de departamento.</p> : !ready ? <p className="map-status" role="status">Cargando límites departamentales…</p> : null}
  </div>;
}
