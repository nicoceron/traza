import { z } from "zod";
import { centroid } from "@turf/centroid";
import { distance } from "@turf/distance";
import { destination } from "@turf/destination";
import { cellToBoundary, latLngToCell } from "h3-js";
import type { Feature, FeatureCollection, Geometry, Polygon } from "geojson";

export type GeoLayer = "census" | "buildings" | "crashes";
export type Center = [number, number];
export const selectionRadiusMax = (layer: GeoLayer) => layer === "buildings" ? .65 : 1.2;
export function selectionRadius(layer: GeoLayer, center: Center, edge: Center): number {
  const km = distance(center, edge, { units: "kilometers" });
  return Math.round(Math.max(.2, Math.min(selectionRadiusMax(layer), km)) * 20) / 20;
}
export function selectionEdge(center: Center, radius: number): Center {
  return destination(center, radius, 90, { units: "kilometers" }).geometry.coordinates as Center;
}
export type GeoProperties = Record<string, string | number | null>;
export type GeoFeature = Feature<Geometry, GeoProperties>;
export const geoLayers = {
  census: { label: "Censo histórico", detail: "Colombia · observación 2018", center: [-74.063, 4.653] as Center },
  buildings: { label: "Construcciones 3D", detail: "Bogotá · Catastro", center: [-74.055, 4.675] as Center },
  crashes: { label: "Siniestros · H3", detail: "Palmira · registros de 2024", center: [-76.302, 3.532] as Center },
};
const finite = z.number().finite();
const position = z.array(finite).min(2).max(3);
const polygon = z.array(z.array(position).min(4)).min(1);
const geometry = z.discriminatedUnion("type", [
  z.object({ type: z.literal("Point"), coordinates: position }),
  z.object({ type: z.literal("Polygon"), coordinates: polygon }),
  z.object({ type: z.literal("MultiPolygon"), coordinates: z.array(polygon).min(1) }),
]);
export const geoResponseSchema = z.object({
  type: z.literal("FeatureCollection"),
  features: z.array(z.object({ type: z.literal("Feature"), id: z.string(), geometry, properties: z.record(z.string(), z.union([finite, z.string(), z.null()])) })).max(10000),
  source: z.object({ key: z.enum(["census", "buildings", "crashes"]), title: z.string(), publisher: z.string(), url: z.url(), period: z.string(), retrieved_at: z.string(), received: z.number().int().nonnegative(), excluded_geometry: z.number().int().nonnegative(), bbox: z.tuple([finite, finite, finite, finite]).nullable(), complete_retrieval: z.literal(true), review: z.literal("exploratory"), receipt: z.string().regex(/^[a-f0-9]{64}$/) }),
});
export type GeoResponse = z.infer<typeof geoResponseSchema>;
const count = z.number().int().nonnegative();
export const geoManifestSchema = z.object({ total: count, pending_review: count, counts: z.object({ geo_candidates: count, downloaded: count, not_downloaded: count, unconfirmed: count }), catalog_sha256: z.string() });
export const geoCatalogSchema = z.object({
  manifest: geoManifestSchema, total: count, offset: count, next_offset: count.nullable(),
  items: z.array(z.object({ id: z.string(), title: z.string(), kind: z.string(), publisher: z.string(), url: z.string().nullable(), current: z.boolean(), geo_candidate: z.boolean(), signals: z.array(z.string()), topics: z.array(z.string()), download: z.enum(["downloaded", "not_downloaded", "unconfirmed"]), review: z.literal("pending_review"), access: z.string(), fields: z.array(z.string()), field_count: count, gaps: z.array(z.string()), revision: z.string().nullable() })).max(40),
});
const messages: Record<string, string> = {
  GEO_AREA_TOO_LARGE: "Esta zona supera el límite de lectura. Selecciona un área menos densa para continuar; no se muestran resultados parciales.",
  GEO_OUTSIDE_COVERAGE: "La ubicación está fuera de la cobertura de esta capa: Colombia para el censo y Bogotá para construcciones.",
  GEO_INCOMPLETE_RESULT: "La fuente devolvió una lectura incompleta. Reintenta para obtener un conjunto consistente.",
  GEO_SOURCE_CHANGED: "La fuente cambió durante la lectura. Vuelve a cargar el área.",
  GEO_BUSY: "Hay consultas en curso. Reintenta en unos segundos.",
};
export async function geoRead<T>(params: Record<string, string>, schema: z.ZodType<T>, signal?: AbortSignal): Promise<T> {
  const response = await fetch(`/api/cpdi-geo?${new URLSearchParams(params)}`, { ...(signal ? { signal } : {}), credentials: "omit", redirect: "error", headers: { Accept: "application/json" } });
  const data = await response.json();
  if (!response.ok) throw new Error(messages[data?.error?.code] || "No fue posible consultar esta fuente. Puedes reintentar o explorar los recursos pendientes.");
  return schema.parse(data);
}

export interface LocatedFeature { feature: GeoFeature; center: Center }
export function locateFeatures(features: GeoFeature[]): LocatedFeature[] {
  return features.map(feature => ({ feature, center: (feature.geometry.type === "Point" ? feature.geometry.coordinates : centroid(feature).geometry.coordinates).slice(0, 2) as Center }));
}
export interface GeoFilters { center: Center; radius: number; selection: boolean; minFloor: number; hourStart: number; hourEnd: number; dateStart: string; dateEnd: string; category: string }
export function selectedFeatures(features: LocatedFeature[], layer: GeoLayer, filters: GeoFilters): GeoFeature[] {
  return features.filter(({ feature, center }) => {
    if (filters.selection && distance(center, filters.center, { units: "kilometers" }) > filters.radius) return false;
    const p = feature.properties;
    if (layer === "buildings" && filters.minFloor > 0 && (typeof p.CONNPISOS !== "number" || p.CONNPISOS < filters.minFloor)) return false;
    if (layer === "crashes") {
      if (filters.category && p.category !== filters.category) return false;
      if ((filters.hourStart > 0 || filters.hourEnd < 23) && (typeof p.hour !== "number" || p.hour < filters.hourStart || p.hour > filters.hourEnd)) return false;
      if (filters.dateStart && (typeof p.date !== "string" || p.date < filters.dateStart)) return false;
      if (filters.dateEnd && (typeof p.date !== "string" || p.date > filters.dateEnd)) return false;
    }
    return true;
  }).map(row => row.feature);
}
export function sumField(features: GeoFeature[], key: string) {
  const known = features.flatMap(feature => typeof feature.properties[key] === "number" ? [feature.properties[key] as number] : []);
  return { value: known.length ? known.reduce((a, b) => a + b, 0) : null, missing: features.length - known.length };
}
export function hexagons(features: GeoFeature[], resolution: number): FeatureCollection<Polygon, GeoProperties> {
  const cells = new Map<string, number>();
  for (const feature of features) {
    if (feature.geometry.type !== "Point") continue;
    const [lon, lat] = feature.geometry.coordinates;
    if (lon === undefined || lat === undefined) continue;
    const cell = latLngToCell(lat, lon, resolution);
    cells.set(cell, (cells.get(cell) || 0) + 1);
  }
  const max = Math.max(1, ...cells.values());
  return { type: "FeatureCollection", features: [...cells].map(([id, count]) => ({ type: "Feature", id, geometry: { type: "Polygon", coordinates: [cellToBoundary(id, true)] }, properties: { id, count, value: count, height: 20 + 380 * count / max, label: `${count} registros · H3 ${resolution}` } })) };
}
export function mapFeatures(features: GeoFeature[], layer: GeoLayer, resolution: number): FeatureCollection<Geometry, GeoProperties> {
  if (layer === "crashes") return hexagons(features, resolution);
  return { type: "FeatureCollection", features: features.map(feature => {
    const p = feature.properties;
    const value = layer === "buildings" ? p.CONNPISOS : p.TP27_PERSO;
    // Floors × 3 m is a schematic extrusion, never presented as measured height.
    const height = layer === "buildings" ? (typeof p.CONALTURA === "number" && p.CONALTURA > 0 ? p.CONALTURA : typeof p.CONNPISOS === "number" ? p.CONNPISOS * 3 : 0) : typeof value === "number" ? value * 0.4 : 0;
    return { ...feature, properties: { ...p, value: typeof value === "number" ? value : -1, height, label: layer === "buildings" ? `${p.CONNPISOS ?? "Sin dato"} pisos · ${typeof p.CONALTURA === "number" && p.CONALTURA > 0 ? `${p.CONALTURA} m publicados` : "altura esquemática"}` : `${p.TP27_PERSO ?? "Sin dato"} personas · ${p.TP16_HOG ?? "Sin dato"} hogares` } };
  }) };
}
export function selectionCovered(center: Center, radius: number, bbox: [number, number, number, number] | null): boolean {
  if (!bbox) return true;
  const latitudeDelta = radius / 110.574, longitudeDelta = radius / (111.32 * Math.cos(center[1] * Math.PI / 180));
  return center[0] - longitudeDelta >= bbox[0] && center[0] + longitudeDelta <= bbox[2] && center[1] - latitudeDelta >= bbox[1] && center[1] + latitudeDelta <= bbox[3];
}
export function queryBounds(layer: GeoLayer, center: Center): [number, number, number, number] | null {
  if (layer === "crashes") return null;
  const span = layer === "buildings" ? .007 : .014;
  return [center[0] - span, center[1] - span, center[0] + span, center[1] + span];
}
export const topicLabels: Record<string, string> = { all: "Todos los temas", urban: "Ciudad y población", mobility: "Movilidad", environment: "Ambiente y clima", hazards: "Amenazas y riesgo", land: "Suelo y producción", access: "Equipamientos" };
export const downloadLabels = { downloaded: "Descarga registrada", not_downloaded: "Sin descarga completa", unconfirmed: "Descarga por confirmar" };
