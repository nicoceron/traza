import { z } from "zod";
import { canonicalHash } from "./opportunities";
import { capabilityIds } from "./source-capabilities";

const hash = z.string().regex(/^[a-f0-9]{64}$/);
const layer = z.string().refine(value => capabilityIds.some(id => id === `geo:${value}`));
const revision = z.strictObject({ layer_id: layer, revision_id: z.string().regex(/^[0-9]{8}T[0-9]{6}Z-[a-f0-9]{12}$/), manifest_sha256: hash });
const field = z.string().regex(/^[A-Za-z_][A-Za-z0-9_]{0,63}$/);
const run = z.string().max(97).regex(/^geo-[a-z0-9-]{1,80}-[a-f0-9]{12}$/);
const geometry = z.enum(["esriGeometryPoint", "esriGeometryMultipoint", "esriGeometryPolyline", "esriGeometryPolygon", "esriGeometryEnvelope", "esriGeometryMultipatch"]);
export const geoMetadataObservationSchema = z.strictObject({
  schema_version: z.literal("city-geo-source-structure/1"), run_id: run, layer_id: layer, spec_sha256: hash,
  source_url: z.string().min(1).max(2048), source_layer_id: z.number().int().min(0).max(1_000_000),
  expected: z.strictObject({ required_fields: z.array(field).min(1).max(64), geometry_type: z.enum(["esriGeometryPoint", "esriGeometryPolygon"]) }),
  expected_schema_sha256: hash, observed_schema_sha256: hash, observed_geometry: geometry,
  missing_fields: z.array(field).max(64), response_sha256: hash, response_bytes: z.number().int().min(1).max(2_000_000),
  observed_at: z.string().datetime({ offset: true }), code: z.enum(["GEO_SOURCE_SCHEMA_CHANGED", "GEO_SOURCE_GEOMETRY_CHANGED"]),
});
export const geoRefreshRecordSchema = z.strictObject({
  schema_version: z.literal("city-geo-refresh/1"), run_id: run,
  layer_id: layer, spec_sha256: hash, started_at: z.string().datetime({ offset: true }), recorded_at: z.string().datetime({ offset: true }),
  phase: z.enum(["admitted", "observed", "prepared", "published", "interrupted"]), prior: revision.nullable(), candidate: revision.nullable(),
  previous_sha256: hash.nullable(), code: z.string().regex(/^[A-Z][A-Z0-9_]{1,119}$/).nullable(), sha256: hash,
  source_observation: geoMetadataObservationSchema.optional(),
});
export const geoRefreshSchema = z.strictObject({ accepted: revision.nullable(), attempts: z.array(geoRefreshRecordSchema).max(20) });
export type GeoRefresh = z.infer<typeof geoRefreshSchema>;
export const refreshOutcomeLabel = (record: GeoRefresh["attempts"][number]) => record.phase === "published" ? "Publicada" : record.phase === "interrupted" ? "Interrumpida sin publicación" : "Pendiente de reconciliar";
export async function verifyGeoRefresh(capability: string, value: GeoRefresh | undefined, sources: string[] = []) {
  if (value === undefined) return;
  if (!capability.startsWith("geo:") || (value.accepted && `geo:${value.accepted.layer_id}` !== capability)) throw new Error("GEO_REFRESH_CAPABILITY_BINDING");
  const seen = new Set<string>();
  for (const record of value.attempts) {
    const { sha256, ...body } = record;
    if (await canonicalHash(body) !== sha256 || seen.has(record.run_id) || `geo:${record.layer_id}` !== capability
      || [record.prior, record.candidate].some(ref => ref !== null && ref.layer_id !== record.layer_id)
      || !record.run_id.startsWith(`geo-${record.layer_id}-`)
      || Date.parse(record.recorded_at) < Date.parse(record.started_at)
      || (record.phase === "admitted") !== (record.previous_sha256 === null)
      || (record.phase === "admitted" && (record.candidate !== null || record.code !== null))
      || (record.phase === "prepared" && record.code !== null)
      || (record.candidate !== null && record.prior !== null && record.candidate.revision_id === record.prior.revision_id && record.candidate.manifest_sha256 === record.prior.manifest_sha256)
      || (["prepared", "published"].includes(record.phase) && record.candidate === null)
      || (record.phase === "interrupted" && record.code === null)
      || (record.phase === "observed" && record.source_observation === undefined)) throw new Error("GEO_REFRESH_RECEIPT_INVALID");
    const observation = record.source_observation;
    if (observation) {
      const url = new URL(observation.source_url);
      const ordered = (values: string[]) => JSON.stringify(values) === JSON.stringify([...new Set(values)].sort());
      if (!["observed", "interrupted"].includes(record.phase) || record.candidate !== null
        || observation.run_id !== record.run_id || observation.layer_id !== record.layer_id || observation.spec_sha256 !== record.spec_sha256 || observation.code !== record.code
        || !sources.includes(observation.source_url) || url.protocol !== "https:" || url.username || url.password || url.search || url.hash || url.pathname.split("/").at(-1) !== String(observation.source_layer_id)
        || !ordered(observation.expected.required_fields) || !ordered(observation.missing_fields) || observation.missing_fields.some(name => !observation.expected.required_fields.includes(name))
        || await canonicalHash(observation.expected) !== observation.expected_schema_sha256
        || (!observation.missing_fields.length && observation.observed_geometry === observation.expected.geometry_type)
        || observation.code !== (observation.missing_fields.length ? "GEO_SOURCE_SCHEMA_CHANGED" : "GEO_SOURCE_GEOMETRY_CHANGED")
        || Date.parse(observation.observed_at) < Date.parse(record.started_at) || Date.parse(observation.observed_at) > Date.parse(record.recorded_at)) throw new Error("GEO_REFRESH_OBSERVATION_INVALID");
    }
    seen.add(record.run_id);
  }
}
