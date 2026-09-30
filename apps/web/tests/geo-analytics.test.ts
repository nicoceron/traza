import { describe, expect, it } from "vitest";
import { hexagons, locateFeatures, mapFeatures, selectedFeatures, selectionCovered, selectionRadius, selectionEdge, queryBounds, sumField, type GeoFeature, type GeoFilters } from "../src/geo-analytics";

const point = (lon: number, properties: GeoFeature["properties"] = {}): GeoFeature => ({ type: "Feature", geometry: { type: "Point", coordinates: [lon, 3.532] }, properties });
const filters: GeoFilters = { center: [-76.302, 3.532], radius: .5, selection: false, minFloor: 0, hourStart: 0, hourEnd: 23, dateStart: "", dateEnd: "", category: "" };

describe("linked spatial analysis", () => {
  it("keeps map resizing in the slider range and preserves geodesic distance after moving", () => {
    for (const center of [[-74.055, 4.675], [-75.575, 6.244]] as [number, number][]) {
      expect(selectionRadius("census", center, selectionEdge(center, .5))).toBe(.5);
      expect(selectionRadius("census", center, selectionEdge(center, .724))).toBe(.7);
      expect(selectionRadius("census", center, selectionEdge(center, 5))).toBe(1.2);
      expect(selectionRadius("buildings", center, selectionEdge(center, 5))).toBe(.65);
      expect(selectionRadius("buildings", center, center)).toBe(.2);
    }
  });
  it("preserves every selected record across H3 resolutions and closes GeoJSON rings", () => {
    const rows = [point(-76.302), point(-76.302), point(-76.301), point(-76.29)];
    for (const resolution of [8, 9, 10]) {
      const cells = hexagons(rows, resolution).features;
      expect(cells.reduce((n, f) => n + Number(f.properties.count), 0)).toBe(4);
      for (const cell of cells) {
        const ring = cell.geometry.coordinates[0]!;
        expect(ring[0]).toEqual(ring.at(-1));
        expect(ring[0]![0]).toBeLessThan(-76);
        expect(ring[0]![1]).toBeGreaterThan(3);
      }
    }
  });
  it("composes spatial, date, hour and category filters without treating unknown hours as midnight", () => {
    const rows = locateFeatures([
      point(-76.302, { date: "2024-02-01", hour: 8, category: "CHOQUE" }),
      point(-76.302, { date: "2024-02-01", hour: null, category: "CHOQUE" }),
      point(-76.302, { date: "2024-01-01", hour: 8, category: "CHOQUE" }),
      point(-76.3, { date: "2024-02-01", hour: 8, category: "CAIDA" }),
      point(-76.28, { date: "2024-02-01", hour: 8, category: "CHOQUE" }),
    ]);
    expect(selectedFeatures(rows, "crashes", filters)).toHaveLength(5);
    expect(selectedFeatures(rows, "crashes", { ...filters, selection: true, dateStart: "2024-02-01", dateEnd: "2024-02-01", hourStart: 8, hourEnd: 8, category: "CHOQUE" })).toHaveLength(1);
  });
  it("keeps missing census values distinct from observed zero", () => {
    expect(sumField([point(-76.3, { people: null })], "people")).toEqual({ value: null, missing: 1 });
    expect(sumField([point(-76.3, { people: 0 }), point(-76.3, { people: null })], "people")).toEqual({ value: 0, missing: 1 });
    expect(sumField([], "people").value).toBeNull();
  });
  it("blocks totals for circles extending beyond the loaded envelope", () => {
    expect(selectionCovered([-74.055, 4.675], .5, [-74.062, 4.668, -74.048, 4.682])).toBe(true);
    expect(selectionCovered([-74.049, 4.675], .5, [-74.062, 4.668, -74.048, 4.682])).toBe(false);
  });
  it("a recentered query covers a selection that left the previous area", () => {
    const next: [number, number] = [-74.044, 4.675];
    expect(selectionCovered(next, .5, queryBounds("buildings", [-74.055, 4.675]))).toBe(false);
    expect(selectionCovered(next, .5, queryBounds("buildings", next))).toBe(true);
    expect(selectionCovered([-75.575, 6.244], 1.2, queryBounds("census", [-75.575, 6.244]))).toBe(true);
    expect(queryBounds("crashes", next)).toBeNull();
  });
  it("uses whole polygon centers for selection, with no invented population allocation", () => {
    const polygon: GeoFeature = { type: "Feature", geometry: { type: "Polygon", coordinates: [[[-76.304, 3.53], [-76.3, 3.53], [-76.3, 3.534], [-76.304, 3.534], [-76.304, 3.53]]] }, properties: { TP27_PERSO: 50 } };
    const selected = selectedFeatures(locateFeatures([polygon]), "census", { ...filters, selection: true, radius: .1 });
    expect(sumField(selected, "TP27_PERSO").value).toBe(50);
  });
  it("labels schematic building heights and filters missing floor counts", () => {
    const rows = [point(-74.055, { CONNPISOS: 4, CONALTURA: null }), point(-74.055, { CONNPISOS: 4, CONALTURA: 15 }), point(-74.055, { CONNPISOS: null, CONALTURA: null })];
    const drawn = mapFeatures(rows, "buildings", 9).features;
    expect(drawn[0]!.properties.height).toBe(12);
    expect(drawn[0]!.properties.label).toContain("esquemática");
    expect(drawn[1]!.properties.height).toBe(15);
    expect(selectedFeatures(locateFeatures(rows), "buildings", { ...filters, minFloor: 1 })).toHaveLength(2);
  });
});
