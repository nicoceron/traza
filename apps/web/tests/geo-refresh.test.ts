import { describe, expect, it } from "vitest";
import { canonicalHash } from "../src/opportunities";
import { geoRefreshSchema, refreshOutcomeLabel, verifyGeoRefresh } from "../src/geo-refresh";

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
