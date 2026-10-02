import { execFileSync } from "node:child_process";
import { fileURLToPath } from "node:url";
import { describe, expect, it } from "vitest";
import { featureFilter } from "@maplibre/maplibre-gl-style-spec";
import { currentGeoResult, usableGeoResult, initialCircleSelection, tileFilter, geoCatalogSchema, geoHexbinsSchema, geoSelectionSchema, hexbinFeatures, radiusRange, resolutionForZoom, selectionEdge, selectionParams, selectedGeoLayer, selectionRadius, tileTemplate, totalsOf, unavailableReason, type GeoLayer } from "../src/geo-analytics";

// Real P14 service output over a synthetic, test-only revision (no invented source data in product paths).
const root = fileURLToPath(new URL("../../../", import.meta.url));
const produced = JSON.parse(execFileSync(`${root}/.venv/bin/python`, ["-c", `
import dataclasses, json, tempfile, runpy
from datetime import UTC, datetime, timedelta
from pathlib import Path
from cpdi_contracts.geo_city import GeoAcquisition, GeoCircle
from cpdi_geography import CityGeoService, CityLayerStore, FeatureStager, build_revision, layer_spec
workspace = tempfile.TemporaryDirectory()
# macOS temporary roots may use /var -> /private/var. Canonicalize the trusted
# fixture root once; retained revision/file symlinks must still be rejected.
root = Path(workspace.name).resolve(strict=True)
spec = layer_spec("bogota-census-2018")
features = []
for fid, (lon, lat, persons) in enumerate([(-74.08, 4.61, 120), (-74.079, 4.611, 80)], start=1):
    p = {f.source: 0 for f in spec.fields}; p.update(COD_DANE_A=f"b{fid}", TP27_PERSO=persons, TP34_3_EDA=persons)
    ring = [[lon, lat], [lon + 8e-4, lat], [lon + 8e-4, lat + 8e-4], [lon, lat + 8e-4], [lon, lat]]
    features.append({"id": fid, "properties": p, "geometry": {"type": "Polygon", "coordinates": [ring]}})
now = datetime(2026, 9, 30, 12, tzinfo=UTC)
with FeatureStager(spec, root / "s.parquet") as stager:
    stager.add(features)
manifest, built = build_revision(spec, staging=root / "s.parquet", stager=stager, acquisition=GeoAcquisition(source_metadata_sha256="a"*64, count_before=2, count_after=2, pages=1, page_receipts_sha256="b"*64, retrieved_from=now - timedelta(minutes=1), retrieved_to=now), work=root / "rev", scratch=root / "duck", now=now, memory_limit_mb=256)
CityLayerStore(root / "geo").publish(manifest, built)
# A Medellín revision built from a since-changed specification: listed, never served.
retired = dataclasses.replace(layer_spec("medellin-census-2018"), title="Especificación anterior")
with FeatureStager(retired, root / "m.parquet") as old:
    old.add([dict(features[0], geometry={"type": "Polygon", "coordinates": [[[-75.57, 6.25], [-75.569, 6.25], [-75.569, 6.251], [-75.57, 6.25]]]})])
manifest, built = build_revision(retired, staging=root / "m.parquet", stager=old, acquisition=GeoAcquisition(source_metadata_sha256="a"*64, count_before=1, count_after=1, pages=1, page_receipts_sha256="b"*64, retrieved_from=now - timedelta(minutes=1), retrieved_to=now), work=root / "old", scratch=root / "duck", now=now, memory_limit_mb=256)
CityLayerStore(root / "geo").publish(manifest, built)
service = CityGeoService(root / "geo", scratch=root / "serve", memory_limit_mb=256)
selection = service.selection("bogota-census-2018", GeoCircle(lon=-74.0795, lat=4.6105, radius_m=300), {})
population_helpers = runpy.run_path("${root}/packages/cpdi-geography/tests/test_city_population.py")
population_manifest, population_built = population_helpers["build_population"](root / "population-build")
CityLayerStore(root / "population").publish(population_manifest, population_built)
population_service = CityGeoService(root / "population", scratch=root / "population-serve", memory_limit_mb=256)
print(json.dumps({"catalog": service.catalog().model_dump(mode="json"), "selection": selection.model_dump(mode="json"), "population_catalog": population_service.catalog().model_dump(mode="json"), "population_selection": population_service.selection("bogota-population-upz-2026", None, {}).model_dump(mode="json")}))
workspace.cleanup()
`], { encoding: "utf8" }));

describe("geo client contract", () => {
  it("parses the exact catalog and selection produced by the retained-layer service", () => {
    const catalog = geoCatalogSchema.parse(produced.catalog);
    const layer = catalog.layers[0]!;
    expect(layer.layer_id).toBe("bogota-census-2018");
    expect(layer.tiles.properties).toEqual(["persons"]);
    const selection = geoSelectionSchema.parse(produced.selection);
    expect(selection.feature_ids).toEqual([1, 2]);
    expect(totalsOf(selection).persons).toBe(200);
    const age = selection.distributions.find(item => item.name === "age")!;
    expect(age.items.find(item => item.key === "age_3")!.value).toBe(200);
    expect(tileTemplate(layer)).toBe(`/api/cpdi-geo?view=tile&layer=bogota-census-2018&revision=${layer.revision_id}&delivery=2&z={z}&x={x}&y={y}`);
  });

  it("lists a retired revision with its reviewed title instead of dropping it", () => {
    const catalog = geoCatalogSchema.parse(produced.catalog);
    expect(catalog.layers.map(item => item.layer_id)).toEqual(["bogota-census-2018"]);
    expect(catalog.unavailable).toEqual([{ layer_id: "medellin-census-2018", city_id: "medellin", title: "Población y vivienda por manzana · CNPV 2018", code: "GEO_REVISION_RETIRED" }]);
    expect(catalog.cities.map(item => item.city_id).sort()).toEqual(["bogota", "medellin"]);
    expect(unavailableReason("GEO_REVISION_RETIRED")).toMatch(/reconstruye/);
    expect(unavailableReason("GEO_SOMETHING_NEW")).toMatch(/no se puede servir/);
  });

  it("keeps an explicitly withdrawn layer unavailable instead of substituting another", () => {
    const catalog = geoCatalogSchema.parse(produced.catalog);
    expect(selectedGeoLayer(catalog.layers, catalog.unavailable, "medellin-census-2018")).toBeUndefined();
    expect(selectedGeoLayer(catalog.layers, catalog.unavailable)).toBe(catalog.layers[0]);
    expect(unavailableReason("CAPABILITY_QUARANTINED")).toContain("cuarentena");
  });

  it("rejects responses that drift from the contract instead of rendering them", () => {
    expect(() => geoSelectionSchema.parse({ ...produced.selection, extra: 1 })).toThrow();
    expect(() => geoCatalogSchema.parse({ ...produced.catalog, layers: [{ ...produced.catalog.layers[0], revision_id: "latest" }] })).toThrow();
  });
});

describe("selection geometry and requests", () => {
  const layer = geoCatalogSchema.parse(produced.catalog).layers[0]!;
  const buildings = { ...layer, analytics: "buildings", tiles: { ...layer.tiles, properties: ["floors"] }, filters: [{ name: "floors", label: "Pisos", kind: "range", minimum: 1, maximum: 150, options: null }] } as GeoLayer;

  it("keeps handle-driven radii inside each layer's server bound", () => {
    expect(radiusRange(layer)).toEqual([.2, 5]);
    expect(radiusRange(buildings)).toEqual([.1, 1.5]);
    for (const center of [[-74.055, 4.675], [-75.575, 6.244]] as [number, number][]) {
      expect(selectionRadius(layer, center, selectionEdge(center, .5))).toBe(.5);
      expect(selectionRadius(layer, center, selectionEdge(center, 9))).toBe(5);
      expect(selectionRadius(buildings, center, selectionEdge(center, 9))).toBe(1.5);
      expect(selectionRadius(buildings, center, center)).toBe(.1);
    }
  });

  it("sends only declared filters and omits the circle for whole-city totals", () => {
    expect(selectionParams(buildings, [-74.0501234, 4.6751234], .4, { floors: "3,10", injected: "1" })).toEqual({ view: "selection", layer: "bogota-census-2018", lon: "-74.050123", lat: "4.675123", radius_m: "400", revision: layer.revision_id, floors: "3,10" });
    expect(selectionParams(buildings, null, .4, {})).toEqual({ view: "selection", layer: "bogota-census-2018", revision: layer.revision_id });
  });

  it("invalidates results immediately when controls change, before a debounced request settles", () => {
    const selection = geoSelectionSchema.parse(produced.selection);
    const params = selectionParams(layer, [-74.0795, 4.6105], .3, {});
    expect(currentGeoResult(selection, params)).toBe(selection);
    expect(currentGeoResult(selection, { ...params, radius_m: "500" })).toBeUndefined();
    expect(currentGeoResult(selection, { ...params, lon: "-74.1" })).toBeUndefined();
    expect(currentGeoResult(selection, selectionParams(layer, null, .3, {}))).toBeUndefined();
    expect(currentGeoResult(selection, { ...params, layer: "medellin-census-2018" })).toBeUndefined();
    expect(currentGeoResult(selection, { ...params, revision: "20261002T120000Z-0123456789ab" })).toBeUndefined();
    expect(currentGeoResult(selection, { ...params, floors: "3,10" })).toBeUndefined();
    const filtered = { ...selection, filters: { floors: [3, 10] } };
    expect(currentGeoResult(filtered, { ...params, floors: "3,10" })).toBe(filtered);
    expect(currentGeoResult(filtered, params)).toBeUndefined();
  });

  it("does not show retained cached results during pending or failed authority revalidation", () => {
    const data = geoSelectionSchema.parse(produced.selection);
    const params = selectionParams(layer, [-74.0795, 4.6105], .3, {});
    expect(usableGeoResult({ data, isFetching: false, isError: false }, params)).toBe(data);
    expect(usableGeoResult({ data, isFetching: true, isError: false }, params)).toBeUndefined();
    expect(usableGeoResult({ data, isFetching: false, isError: true }, params)).toBeUndefined();
  });

  it("withholds a successful selection after a later hex denial until both reads revalidate", () => {
    const data = geoSelectionSchema.parse(produced.selection);
    const params = selectionParams(layer, [-74.0795, 4.6105], .3, {});
    const selection = { data, isFetching: false, isError: false };
    const hex = { isFetching: false, isError: false };
    expect(usableGeoResult(selection, params, hex)).toBe(data);
    expect(usableGeoResult(selection, params, { ...hex, isError: true })).toBeUndefined();
    expect(usableGeoResult(selection, params, { ...hex, isFetching: true })).toBeUndefined();
    expect(usableGeoResult({ ...selection, isFetching: true }, params, hex)).toBeUndefined();
    expect(usableGeoResult(selection, params, hex)).toBe(data);
  });

  it("uses real MapLibre filter evaluation for range, category, missing and pre-refresh tile fields", () => {
    const filter = tileFilter(buildings, { floors: "3,10" });
    const matches = featureFilter(filter ?? undefined, "layers[0].filter").filter;
    expect(matches({ zoom: 15 }, { type: 3, properties: { floors: 3 } })).toBe(true);
    expect(matches({ zoom: 15 }, { type: 3, properties: { floors: 10 } })).toBe(true);
    expect(matches({ zoom: 15 }, { type: 3, properties: { floors: 11 } })).toBe(false);
    expect(matches({ zoom: 15 }, { type: 3, properties: {} })).toBe(false);
    const events = { ...layer, tiles: { ...layer.tiles, properties: ["severity"] }, filters: [{ name: "severity", label: "Gravedad", kind: "set", minimum: null, maximum: null, options: { "CON HERIDOS": "Con heridos", "SOLO DANOS": "Solo daños" }, default: null }] } as GeoLayer;
    const category = featureFilter(tileFilter(events, { severity: "CON HERIDOS" }) ?? undefined, "layers[0].filter").filter;
    expect(category({ zoom: 15 }, { type: 1, properties: { severity: "CON HERIDOS" } })).toBe(true);
    expect(category({ zoom: 15 }, { type: 1, properties: { severity: "SOLO DANOS" } })).toBe(false);
    const unavailable = featureFilter(tileFilter({ ...buildings, tiles: layer.tiles }, { floors: "3,10" }) ?? undefined, "layers[0].filter").filter;
    expect(unavailable({ zoom: 15 }, { type: 3, properties: {} })).toBe(false);
    expect(tileFilter(buildings, {})).toBeNull();
  });

  it("changes H3 resolution with zoom and closes every hexagon ring", () => {
    expect([10, 11.9, 13, 15].map(resolutionForZoom)).toEqual([7, 8, 9, 10]);
    const cells = geoHexbinsSchema.parse({ layer_id: "bogota-crashes", revision_id: "20260930T120000Z-0123456789ab", resolution: 9, bbox: [-74.2, 4.5, -74, 4.7], circle: null, filters: {}, cells: [["89668a2a47bffff", 4], ["89668a2a43bffff", 1]], total: 5, maximum: 4, truncated: false });
    const params = { view: "hexbins", layer: cells.layer_id, revision: cells.revision_id, west: "-74.2", south: "4.5", east: "-74", north: "4.7", resolution: "9" };
    expect(currentGeoResult(cells, params)).toBe(cells);
    expect(currentGeoResult(cells, { ...params, resolution: "10" })).toBeUndefined();
    expect(currentGeoResult(cells, { ...params, west: "-74.3" })).toBeUndefined();
    const features = hexbinFeatures(cells).features;
    expect(features.map(f => f.properties.share)).toEqual([1, .25]);
    for (const feature of features) {
      const ring = feature.geometry.coordinates[0]!;
      expect(ring[0]).toEqual(ring.at(-1));
      expect(ring[0]![0]).toBeLessThan(-74);
    }
  });
});


describe("reviewed population projection zones", () => {
  it("accepts actual P14 join provenance and starts from complete urban scope", () => {
    const layer = geoCatalogSchema.parse(produced.population_catalog).layers[0]!;
    const data = geoSelectionSchema.parse(produced.population_selection);
    expect(layer.analytics).toBe("population_zones");
    expect(layer.table_join?.selected_rows).toBe(112);
    expect(layer.table_join?.parser_warnings).toEqual(["FORMULAS_USE_CACHED_VALUES"]);
    expect(layer.source.service_url).toBe(layer.table_join?.table_url);
    expect(layer.table_join?.boundary_source.service_url).toContain("unidadplaneamientozonal");
    expect(layer.tiles.properties).toEqual(["upz_code", "upz_name", "persons"]);
    expect(initialCircleSelection(layer)).toBe(false);
    expect(data.method).toContain("Cabecera Municipal");
    expect(data.count).toBe(112);
    expect(data.distributions.map(item => item.name)).toEqual(["sex", "age"]);
    expect(data.related_revisions).toEqual({});
  });

  it("refuses missing or wrongly bound population provenance", () => {
    const catalog = structuredClone(produced.population_catalog);
    const join = catalog.layers[0].table_join;
    delete catalog.layers[0].table_join;
    expect(() => geoCatalogSchema.parse(catalog)).toThrow("GEO_POPULATION_JOIN_INVALID");
    catalog.layers[0].table_join = { ...join, table_url: "https://example.test/wrong.ods" };
    expect(() => geoCatalogSchema.parse(catalog)).toThrow("GEO_POPULATION_JOIN_INVALID");
    catalog.layers[0].table_join = { ...join, matched_rows: 111 };
    expect(() => geoCatalogSchema.parse(catalog)).toThrow();
  });
});
