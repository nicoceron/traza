import { describe, expect, it } from "vitest";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { canonicalHash } from "../src/opportunities";
import { geoRefreshSchema, refreshOutcomeLabel, verifyGeoRefresh } from "../src/geo-refresh";
import { GeoRefreshHistory } from "../src/components/GeoRefreshHistory";

async function receipt() {
  const body = { schema_version: "city-geo-refresh/1" as const, run_id: "geo-bogota-buildings-123456789abc", layer_id: "bogota-buildings",
    spec_sha256: "a".repeat(64), started_at: "2026-10-02T12:00:00Z", recorded_at: "2026-10-02T12:01:00Z", phase: "interrupted" as const,
    prior: { layer_id: "bogota-buildings", revision_id: "20261001T120000Z-123456789abc", manifest_sha256: "b".repeat(64) },
    candidate: null, previous_sha256: "c".repeat(64), code: "GEO_SOURCE_HTTP_INVALID" };
  return { ...body, sha256: await canonicalHash(body) };
}
describe("geographic attempts remain distinct from the accepted edition", () => {
  it("verifies a failed attempt while keeping the older accepted revision", async () => {
    const attempt = await receipt();
    const value = geoRefreshSchema.parse({ accepted: attempt.prior, attempts: [attempt] });
    await verifyGeoRefresh("geo:bogota-buildings", value);
    expect(value.accepted?.revision_id).toBe("20261001T120000Z-123456789abc");
    expect(refreshOutcomeLabel(attempt)).toBe("Interrumpida sin publicación");
    expect(refreshOutcomeLabel({ ...attempt, phase: "prepared" })).toBe("Pendiente de reconciliar");
  });
  it("rejects altered receipts, duplicate IDs and another capability", async () => {
    const item = await receipt();
    await expect(verifyGeoRefresh("geo:bogota-buildings", { accepted: item.prior, attempts: [{ ...item, code: "OTHER_FAILURE" }] })).rejects.toThrow("GEO_REFRESH_RECEIPT_INVALID");
    await expect(verifyGeoRefresh("geo:bogota-buildings", { accepted: item.prior, attempts: [item, item] })).rejects.toThrow("GEO_REFRESH_RECEIPT_INVALID");
    await expect(verifyGeoRefresh("geo:bogota-crashes", { accepted: item.prior, attempts: [item] })).rejects.toThrow("GEO_REFRESH_CAPABILITY_BINDING");
  });
  it("does not invent success from an old manifest or missing history", async () => {
    const item = await receipt();
    await verifyGeoRefresh("geo:bogota-buildings", { accepted: item.prior, attempts: [] });
    expect(geoRefreshSchema.parse({ accepted: item.prior, attempts: [] }).attempts).toEqual([]);
  });
  it("rejects correctly hashed receipts with impossible phase or time bindings", async () => {
    const item = await receipt();
    for (const change of [
      { phase: "admitted" as const, previous_sha256: null },
      { phase: "prepared" as const, candidate: item.prior },
      { phase: "published" as const, candidate: item.prior, code: null },
      { recorded_at: "2026-10-02T11:59:00Z" },
    ]) {
      const { sha256: _ignored, ...body } = { ...item, ...change };
      const invalid = { ...body, sha256: await canonicalHash(body) };
      await expect(verifyGeoRefresh("geo:bogota-buildings", { accepted: item.prior, attempts: [invalid] })).rejects.toThrow("GEO_REFRESH_RECEIPT_INVALID");
    }
  });
});

const metadataSource = "https://services.example.test/FeatureServer/0";
async function structuralReceipt() {
  const legacy = await receipt();
  const expected = { required_fields: ["COUNT", "ID"], geometry_type: "esriGeometryPolygon" as const };
  const observation = {
    schema_version: "city-geo-source-structure/1" as const, run_id: legacy.run_id, layer_id: legacy.layer_id,
    spec_sha256: legacy.spec_sha256, source_url: metadataSource, source_layer_id: 0, expected,
    expected_schema_sha256: await canonicalHash(expected), observed_schema_sha256: "d".repeat(64),
    observed_geometry: "esriGeometryPolygon" as const, missing_fields: ["COUNT"],
    response_sha256: "e".repeat(64), response_bytes: 1234, observed_at: "2026-10-02T12:00:30Z", code: "GEO_SOURCE_SCHEMA_CHANGED" as const,
  };
  const { sha256: _, ...body } = { ...legacy, code: observation.code, source_observation: observation };
  return { ...body, sha256: await canonicalHash(body) };
}

describe("typed structural observations grant no serving authority", () => {
  it("verifies exact response/subject/spec binding and displays failed structure separately", async () => {
    const attempt = await structuralReceipt();
    const value = geoRefreshSchema.parse({ accepted: attempt.prior, attempts: [attempt] });
    await verifyGeoRefresh("geo:bogota-buildings", value, [metadataSource]);
    const html = renderToStaticMarkup(createElement(GeoRefreshHistory, { value }));
    expect(html).toContain("COUNT"); expect(html).toContain("esriGeometryPolygon");
    expect(html).toContain("no cambia la edición aceptada ni el estado de servicio");
    expect(html).toContain(attempt.prior.revision_id); expect(html).toContain(attempt.source_observation.response_sha256);
    const {sha256: _, ...body} = {...attempt, phase: "observed" as const};
    const pending = {...body, sha256: await canonicalHash(body)};
    await verifyGeoRefresh("geo:bogota-buildings", {...value, attempts: [pending]}, [metadataSource]);
    expect(refreshOutcomeLabel(pending)).toBe("Pendiente de reconciliar");
  });

  it("rejects altered metadata and rehashed misbound or impossible observations", async () => {
    const attempt = await structuralReceipt();
    await expect(verifyGeoRefresh("geo:bogota-buildings", {accepted: attempt.prior, attempts: [{...attempt, source_observation: {...attempt.source_observation, response_sha256: "f".repeat(64)}}]}, [metadataSource])).rejects.toThrow("RECEIPT_INVALID");
    for (const change of [
      {run_id: "geo-bogota-buildings-abcdefabcdef"}, {layer_id: "bogota-crashes"}, {spec_sha256: "f".repeat(64)},
      {source_url: "https://wrong.test/0"}, {source_layer_id: 1}, {code: "GEO_SOURCE_GEOMETRY_CHANGED" as const},
      {expected_schema_sha256: "f".repeat(64)}, {missing_fields: []}, {missing_fields: ["UNDECLARED"]},
      {observed_at: "2026-10-02T11:59:00Z"},
    ]) {
      const {sha256: _, ...body} = {...attempt, source_observation: {...attempt.source_observation, ...change}};
      await expect(verifyGeoRefresh("geo:bogota-buildings", {accepted: attempt.prior, attempts: [{...body, sha256: await canonicalHash(body)}]}, [metadataSource])).rejects.toThrow("OBSERVATION_INVALID");
    }
  });
});
