import { useEffect, useRef } from "react";
import type { Map as MapLibreMap, MapLayerMouseEvent } from "maplibre-gl";
import "maplibre-gl/dist/maplibre-gl.css";

export function TerritoryMap({ selectedCode, onSelect }: { selectedCode: string; onSelect: (code: string) => void }) {
  const host = useRef<HTMLDivElement>(null);
  const mapRef = useRef<MapLibreMap | null>(null);
  const onSelectRef = useRef(onSelect);
  onSelectRef.current = onSelect;

  useEffect(() => {
    let disposed = false;
    let destroy: () => void = () => {};
    void import("maplibre-gl").then((maplibregl) => {
      if (!host.current || disposed) return;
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
              data: "/api/dane-department-boundaries",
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
      map.addControl(new maplibregl.NavigationControl({ showCompass: false }), "top-right");
      map.addControl(new maplibregl.AttributionControl({
        compact: true,
        customAttribution: "Límites: DANE · DIVIPOLA MGN 2025",
      }));
      map.on("mouseenter", "departments-fill", () => { map.getCanvas().style.cursor = "pointer"; });
      map.on("mouseleave", "departments-fill", () => { map.getCanvas().style.cursor = ""; });
      map.on("click", "departments-fill", (event: MapLayerMouseEvent) => {
        const code = event.features?.[0]?.properties?.code;
        if (typeof code === "string") onSelectRef.current(code);
      });
      destroy = () => {
        mapRef.current = null;
        map.remove();
      };
    });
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

  return <div ref={host} className="territory-map" role="img" aria-label={`Mapa oficial DANE con departamento ${selectedCode} seleccionado`} />;
}
