import { z } from "zod";
import { canonicalHash } from "./opportunities";
import { capabilityIds } from "./source-capabilities";

const hash = z.string().regex(/^[a-f0-9]{64}$/);
const layer = z.string().refine(value => capabilityIds.some(id => id === `geo:${value}`));
const revision = z.strictObject({ layer_id: layer, revision_id: z.string().regex(/^[0-9]{8}T[0-9]{6}Z-[a-f0-9]{12}$/), manifest_sha256: hash });
export const geoRefreshRecordSchema = z.strictObject({
  schema_version: z.literal("city-geo-refresh/1"), run_id: z.string().max(97).regex(/^geo-[a-z0-9-]{1,80}-[a-f0-9]{12}$/),
  layer_id: layer, spec_sha256: hash, started_at: z.string().datetime({ offset: true }), recorded_at: z.string().datetime({ offset: true }),
  phase: z.enum(["admitted", "prepared", "published", "interrupted"]), prior: revision.nullable(), candidate: revision.nullable(),
  previous_sha256: hash.nullable(), code: z.string().regex(/^[A-Z][A-Z0-9_]{1,119}$/).nullable(), sha256: hash,
});
export const geoRefreshSchema = z.strictObject({ accepted: revision.nullable(), attempts: z.array(geoRefreshRecordSchema).max(20) });
export type GeoRefresh = z.infer<typeof geoRefreshSchema>;
export const refreshOutcomeLabel = (record: GeoRefresh["attempts"][number]) => record.phase === "published" ? "Publicada" : record.phase === "interrupted" ? "Interrumpida sin publicación" : "Pendiente de reconciliar";
export async function verifyGeoRefresh(capability: string, value: GeoRefresh | undefined) {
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
      || (record.phase === "interrupted" && record.code === null)) throw new Error("GEO_REFRESH_RECEIPT_INVALID");
    seen.add(record.run_id);
  }
}
