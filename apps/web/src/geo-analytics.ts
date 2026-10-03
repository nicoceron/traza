import { z } from "zod";
import { distance } from "@turf/distance";
import { destination } from "@turf/destination";
import { cellToBoundary } from "h3-js";
import type { FeatureCollection, Polygon } from "geojson";
import type { FilterSpecification } from "maplibre-gl";
import { rateLimitedError, rateLimitMessage } from "./rate-limit";

export type Center = [number, number];
export type Bounds = [number, number, number, number];

const finite = z.number();
const count = z.number().int().nonnegative();
const bounds = z.tuple([finite, finite, finite, finite]);
const layerId = z.string().regex(/^[a-z][a-z0-9-]{2,63}$/);
const revisionId = z.string().regex(/^[0-9]{8}T[0-9]{6}Z-[a-f0-9]{12}$/);
const identifier = z.string().regex(/^[a-z][a-z0-9_]{0,62}$/);
const label = z.string().min(1).max(200);
const httpsUrl = z.string().regex(/^https:\/\/\S+$/).max(400);
const analytics = z.enum(["census_blocks", "population_zones", "buildings", "events", "zones", "sites"]);
const theme = z.enum(["population", "buildings", "road_safety", "hazard", "facilities", "land"]);

const city = z.strictObject({ city_id: z.string().regex(/^[a-z][a-z0-9-]{1,31}$/), name: label, divipola: z.string().regex(/^[0-9]{5}$/), bounds, center: z.tuple([finite, finite]) });
const field = z.strictObject({ name: identifier, source_field: z.string().min(1).max(80), label, kind: z.enum(["count", "measure", "category", "date", "hour", "code", "flag"]), unit: z.string().max(40).nullable(), categories: z.record(z.string(), label).nullable() });
const source = z.strictObject({ title: label, publisher: label, service_url: httpsUrl, landing_page: httpsUrl, terms_url: httpsUrl.nullable(), scope_filter: z.string().max(300), content_period: label, content_date: z.string().regex(/^\d{4}-\d{2}-\d{2}$/).nullable() });
const tiles = z.strictObject({ layer_name: z.string().regex(/^[a-z][a-z0-9_]{0,31}$/), min_zoom: z.number().int().min(0).max(20), max_zoom: z.number().int().min(0).max(20), properties: z.array(identifier), tile_count: count, feature_instances: count, max_tile_bytes: count, bytes: count, sha256: z.string().regex(/^[a-f0-9]{64}$/) });
const quality = z.strictObject({ source_rows: count, retained: count, unparseable_geometry: count, wrong_geometry_type: count, collapsed_geometry: count, outside_city_bounds: count, repaired_geometry: count, values_out_of_range: z.record(z.string(), count), values_missing: z.record(z.string(), count) });
const filterDescriptor = z.strictObject({ name: identifier, label, kind: z.enum(["range", "set"]), minimum: finite.nullable(), maximum: finite.nullable(), options: z.record(z.string(), label).nullable(), default: z.string().max(400).nullable() });
const digest = z.string().regex(/^[a-f0-9]{64}$/);
const acquisition = z.strictObject({ source_metadata_sha256: digest, count_before: count, count_after: count, pages: count, page_receipts_sha256: digest, retrieved_from: z.iso.datetime({ offset: true }), retrieved_to: z.iso.datetime({ offset: true }) });
const populationJoin = z.strictObject({
  schema_version: z.literal("sdp-upz-population-join/1"), table_url: httpsUrl, table_sha256: digest,
  table_bytes: z.number().int().positive().max(8 * 1024 * 1024), sheet: z.literal("Hoja1"), projection_year: z.literal(2026),
  population_scope: z.literal("Cabecera Municipal"), input_rows: z.literal(3472), selected_rows: z.literal(112), matched_rows: z.literal(112),
  table_join_field: z.literal("Código UPZ"), boundary_join_field: z.literal("CODIGO_UPZ"), normalization: z.literal("decimal_integer_code"),
  parser: z.literal("P08/spreadsheet/1.0.0"), parser_warnings: z.tuple([z.literal("FORMULAS_USE_CACHED_VALUES")]),
  boundary_source: source, boundary_acquisition: acquisition,
});
export const geoLayerSchema = z.strictObject({
  layer_id: layerId, revision_id: revisionId, city_id: city.shape.city_id, theme, analytics, title: label, description: z.string(),
  geometry_kind: z.enum(["polygon", "point"]), source, retrieved_to: z.iso.datetime({ offset: true }), row_count: count, bounds: bounds.nullable(),
  tiles, fields: z.array(field), quality, method_notes: z.array(z.string()), filters: z.array(filterDescriptor),
  map_field: identifier, map_breaks: z.array(finite), table_join: populationJoin.optional(),
}).superRefine((layer, ctx) => {
  if (layer.analytics === "population_zones") {
    if (!layer.table_join || layer.row_count !== 112 || layer.source.service_url !== layer.table_join.table_url
      || layer.table_join.boundary_acquisition.count_before !== 112 || layer.table_join.boundary_acquisition.count_after !== 112) ctx.addIssue({ code: "custom", message: "GEO_POPULATION_JOIN_INVALID" });
  } else if (layer.table_join) ctx.addIssue({ code: "custom", message: "GEO_POPULATION_JOIN_UNEXPECTED" });
});
const unavailableLayer = z.strictObject({ layer_id: layerId, city_id: city.shape.city_id, title: label, code: z.string().regex(/^[A-Z][A-Z0-9_]{2,80}$/), customer_message: z.string().max(300).nullable().optional() });
export const geoCatalogSchema = z.strictObject({ cities: z.array(city), layers: z.array(geoLayerSchema), unavailable: z.array(unavailableLayer) });
export type GeoLayer = z.infer<typeof geoLayerSchema>;
export type GeoCatalog = z.infer<typeof geoCatalogSchema>;
export type GeoCity = z.infer<typeof city>;
export type GeoUnavailableLayer = z.infer<typeof unavailableLayer>;

/** A withdrawn explicit selection must not silently become a different layer. */
export function selectedGeoLayer(layers: GeoLayer[], unavailable: GeoUnavailableLayer[], requested?: string): GeoLayer | undefined {
  return layers.find(item => item.layer_id === requested) ?? (unavailable.some(item => item.layer_id === requested) ? undefined : layers[0]);
}

/** Why a published layer is not served; the code itself stays visible for support. */
export function unavailableReason(code: string): string {
  if (code === "CAPABILITY_QUARANTINED") return "capa en cuarentena";
  if (code === "CAPABILITY_WITHDRAWN") return "capa retirada del servicio";
  if (code === "CAPABILITY_MEANING_BLOCKED") return "capa bloqueada por revisión de significado";
  if (code === "GEO_REVISION_RETIRED") return "se reconstruye con la especificación revisada";
  if (code === "GEO_LAYER_INTEGRITY") return "la revisión publicada no pasó la verificación de integridad";
  return "la revisión publicada no se puede servir";
}

const circle = z.strictObject({ lon: finite, lat: finite, radius_m: finite });
const value = z.strictObject({ name: z.string(), label, value: finite.nullable(), unit: z.string().nullable() });
const distribution = z.strictObject({ name: z.string(), label, kind: z.enum(["parts", "histogram", "category"]), unit: z.string().nullable(), items: z.array(z.strictObject({ key: z.string(), label, value: finite })), missing: finite.nullable(), note: z.string().max(400).nullable() });
const statistic = z.strictObject({ name: z.string(), label, unit: z.string().nullable(), count, missing: count, minimum: finite.nullable(), maximum: finite.nullable(), mean: finite.nullable(), median: finite.nullable() });
const filters = z.record(z.string(), z.array(z.union([z.string(), finite])));
export const geoSelectionSchema = z.strictObject({
  layer_id: layerId, revision_id: revisionId, circle: circle.nullable(), filters, count, totals: z.array(value), distributions: z.array(distribution),
  statistics: z.array(statistic), feature_ids: z.array(z.number().int().nonnegative()).max(50_000).nullable(), feature_ids_truncated: z.boolean(), method: z.string().min(1).max(600),
  related_revisions: z.record(layerId, revisionId),
});
export type GeoSelection = z.infer<typeof geoSelectionSchema>;
export type GeoDistribution = z.infer<typeof distribution>;
export const geoHexbinsSchema = z.strictObject({
  layer_id: layerId, revision_id: revisionId, resolution: z.number().int().min(5).max(10), bbox: bounds, circle: circle.nullable(), filters,
  cells: z.array(z.tuple([z.string().regex(/^[0-9a-f]{15}$/), count])).max(50_000), total: count, maximum: count, truncated: z.boolean(),
});
export type GeoHexbins = z.infer<typeof geoHexbinsSchema>;

export const geoManifestSchema = z.object({ total: count, pending_review: count, counts: z.object({ geo_candidates: count, downloaded: count, not_downloaded: count, unconfirmed: count }), catalog_sha256: z.string() });
export const geoReviewPageSchema = z.object({
  manifest: geoManifestSchema, total: count, offset: count, next_offset: count.nullable(),
  items: z.array(z.object({ id: z.string(), title: z.string(), kind: z.string(), publisher: z.string(), url: z.string().nullable(), current: z.boolean(), geo_candidate: z.boolean(), signals: z.array(z.string()), topics: z.array(z.string()), download: z.enum(["downloaded", "not_downloaded", "unconfirmed"]), review: z.literal("pending_review"), access: z.string(), fields: z.array(z.string()), field_count: count, gaps: z.array(z.string()), revision: z.string().nullable() })).max(40),
});

const messages: Record<string, string> = {
  CAPABILITY_QUARANTINED: "Esta capa está en cuarentena. Sus análisis no están disponibles.",
  CAPABILITY_WITHDRAWN: "Esta capa fue retirada del servicio.",
  CAPABILITY_MEANING_BLOCKED: "Esta capa está bloqueada mientras se revisa el significado de sus datos.",
  CAPABILITY_STATE_UNAVAILABLE: "No se pudo verificar la disponibilidad actual de esta capa.",
  GEO_LAYERS_UNAVAILABLE: "El servicio de capas geográficas no está disponible en este momento. Puedes reintentar o revisar las fuentes pendientes.",
  GEO_LAYERS_DISABLED: "Las capas geográficas aún no están configuradas en este entorno.",
  GEO_LAYER_UNPUBLISHED: "Esta capa todavía no tiene una revisión completa publicada.",
  GEO_REVISION_RETIRED: "La especificación de esta capa cambió. Actualiza las capas para consultar la revisión disponible.",
  GEO_REVISION_UNAVAILABLE: "Esta revisión ya no está retenida. Actualiza las capas para consultar la revisión disponible.",
  GEO_RADIUS_TOO_LARGE: "El radio supera el máximo de esta capa. Reduce el área seleccionada.",
  GEO_BBOX_TOO_LARGE: "La vista es demasiado amplia para calcular hexágonos. Acerca el mapa.",
  GEO_FILTER_INVALID: "Revisa los filtros: hay un valor fuera del rango permitido.",
  GEO_LAYER_INTEGRITY: "La revisión publicada no superó la verificación de integridad y no se muestra.",
  GEO_QUERY_BUSY: "El análisis geográfico está atendiendo otra consulta. Reintenta en unos segundos.",
  GEO_QUERY_RESOURCE_LIMIT: "La consulta superó el presupuesto de memoria del servicio. Reduce el radio o ajusta los filtros.",
};
export async function geoRead<T>(params: Record<string, string>, schema: z.ZodType<T>, signal?: AbortSignal): Promise<T> {
  const response = await fetch(`/api/cpdi-geo?${new URLSearchParams({ ...params, ...(["layers", "selection", "hexbins"].includes(params.view ?? "") ? { delivery: "2" } : {}) })}`, { cache: "no-store", ...(signal ? { signal } : {}), credentials: "omit", redirect: "error", headers: { Accept: "application/json" } });
  const limited = rateLimitedError(response);
  if (limited) throw new Error(rateLimitMessage(limited.retryAfterSeconds));
  const data = await response.json().catch(() => null);
  if (!response.ok) throw new Error(messages[data?.error?.code] || "No fue posible completar la consulta geográfica. Puedes reintentar.");
  return schema.parse(data);
}

export function tileTemplate(layer: GeoLayer): string {
  return `/api/cpdi-geo?${new URLSearchParams({ view: "tile", layer: layer.layer_id, revision: layer.revision_id, delivery: "2" })}&z={z}&x={x}&y={y}`;
}

export type FilterValues = Record<string, string>;
const queryOnlyFields = new Set(["view", "layer", "revision", "lon", "lat", "radius_m", "west", "south", "east", "north", "resolution"]);
export function selectionParams(layer: GeoLayer, center: Center | null, radiusKm: number, filterValues: FilterValues): Record<string, string> {
  const params: Record<string, string> = { view: "selection", layer: layer.layer_id, revision: layer.revision_id };
  if (center) Object.assign(params, { lon: center[0].toFixed(6), lat: center[1].toFixed(6), radius_m: String(Math.round(radiusKm * 1000)) });
  for (const descriptor of layer.filters) if (filterValues[descriptor.name]) params[descriptor.name] = filterValues[descriptor.name]!;
  return params;
}

/** A response is usable only for the exact scope currently shown in the controls. */
export function currentGeoResult<T extends GeoSelection | GeoHexbins>(result: T | undefined, params: Record<string, string>): T | undefined {
  if (!result || result.layer_id !== params.layer || result.revision_id !== params.revision) return undefined;
  if (params.lon === undefined) {
    if (result.circle !== null) return undefined;
  } else if (!result.circle
    || result.circle.lon !== Number(params.lon)
    || result.circle.lat !== Number(params.lat)
    || result.circle.radius_m !== Number(params.radius_m)) return undefined;
  const expected = Object.entries(params).filter(([key]) => !queryOnlyFields.has(key));
  if (expected.length !== Object.keys(result.filters).length
    || expected.some(([key, value]) => result.filters[key]?.map(String).join(",") !== value)) return undefined;
  if ("cells" in result) {
    const bbox = [params.west, params.south, params.east, params.north].map(Number);
    if (result.resolution !== Number(params.resolution)
      || result.bbox.some((value, i) => value !== bbox[i])) return undefined;
  }
  return result;
}

/** Any active layer read can invalidate an earlier successful analytical result. */
export function usableGeoResult<T extends GeoSelection | GeoHexbins>(query: { data: T | undefined; isFetching: boolean; isError: boolean }, params: Record<string, string>, relatedRead?: { isFetching: boolean; isError: boolean }): T | undefined {
  return query.isFetching || query.isError || relatedRead?.isFetching || relatedRead?.isError ? undefined : currentGeoResult(query.data, params);
}

/** Apply the same declared analytical filters to the retained vector tile features. */
export function tileFilter(layer: GeoLayer, values: FilterValues): FilterSpecification | null {
  const clauses: unknown[] = [];
  for (const descriptor of layer.filters) {
    const value = values[descriptor.name];
    if (!value) continue;
    // A pre-refresh tile schema cannot faithfully render the active filter.
    if (!layer.tiles.properties.includes(descriptor.name)) return ["literal", false];
    if (descriptor.kind === "range") {
      const [low, high] = value.split(",").map(Number);
      clauses.push(["has", descriptor.name], [">=", ["get", descriptor.name], low], ["<=", ["get", descriptor.name], high]);
    } else clauses.push(["in", ["to-string", ["get", descriptor.name]], ["literal", value.split(",")]]);
  }
  return clauses.length ? ["all", ...clauses] as FilterSpecification : null;
}

/** Selection radius limits in km, matching each analytics profile's server bound. */
export const radiusRange = (layer: GeoLayer): [number, number] => layer.analytics === "buildings" ? [.1, 1.5] : layer.analytics === "events" ? [.2, 3] : [.2, 5];
export const initialFilters = (layer: GeoLayer): FilterValues => Object.fromEntries(layer.filters.flatMap(filter => filter.default ? [[filter.name, filter.default]] : []));
export function selectionRadius(layer: GeoLayer, center: Center, edge: Center): number {
  const [low, high] = radiusRange(layer);
  const km = distance(center, edge, { units: "kilometers" });
  return Math.round(Math.max(low, Math.min(high, km)) * 20) / 20;
}
export function selectionEdge(center: Center, radiusKm: number): Center {
  return destination(center, radiusKm, 90, { units: "kilometers" }).geometry.coordinates as Center;
}

/** H3 resolution per zoom, so cells stay legible as the user zooms (reference behaviour). */
export const resolutionForZoom = (zoom: number) => zoom < 11 ? 7 : zoom < 12.5 ? 8 : zoom < 14 ? 9 : 10;

export function hexbinFeatures(result: GeoHexbins): FeatureCollection<Polygon, { cell: string; count: number; share: number }> {
  const maximum = Math.max(1, result.maximum);
  return { type: "FeatureCollection", features: result.cells.map(([cell, total]) => ({ type: "Feature", id: cell, geometry: { type: "Polygon", coordinates: [cellToBoundary(cell, true)] }, properties: { cell, count: total, share: total / maximum } })) };
}

export function totalsOf(selection: GeoSelection | undefined): Record<string, number | null> {
  return Object.fromEntries((selection?.totals ?? []).map(item => [item.name, item.value]));
}

export const topicLabels: Record<string, string> = { all: "Todos los temas", urban: "Ciudad y población", mobility: "Movilidad", environment: "Ambiente y clima", hazards: "Amenazas y riesgo", land: "Suelo y producción", access: "Equipamientos" };
export const downloadLabels = { downloaded: "Descarga registrada", not_downloaded: "Sin descarga completa", unconfirmed: "Descarga por confirmar" };

/** Coarse projected zones start at their complete published urban scope. */
export const initialCircleSelection = (layer: GeoLayer) => layer.analytics !== "events" && layer.analytics !== "population_zones";
