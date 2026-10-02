import { z } from "zod";
import { buyerObservationSchema, canonicalHash, canonicalJson } from "./opportunities";

const digest = z.string().regex(/^[a-f0-9]{64}$/);
const id = z.string().min(1).max(160);
const proofId = z.string().regex(/^cr-[a-f0-9]{64}$/);
const date = z.string().regex(/^\d{4}-\d{2}-\d{2}$/);
const stamp = z.string().datetime({ offset: true });
export const renewalLimitations = [
  "Hipótesis de planificación sin confirmar; no anuncia renovación ni licitación abierta.",
  "La publicación consultada puede no reflejar las últimas modificaciones en SECOP.",
  "El estado se conserva literalmente; no se interpreta vigencia ni elegibilidad.",
  "Fecha y horizonte son supuestos del usuario; comparación por días, sin plazo legal.",
  "Revisar el contrato oficial, sus modificaciones y futuros avisos antes de perseguirlo.",
];
export const contractIdentitySchema = z.strictObject({
  source_row_id: z.string().min(1).max(150),
  record_id: z.string().min(1).max(300),
  buyer_identifier: z.string().min(1).max(500),
  buyer_name: z.string().min(1).max(500),
});
export const contractProofSchema = z.strictObject({
  schema_version: z.literal("contract-revalidation/1"),
  proof_id: proofId,
  dataset_id: z.literal("jbjy-vk9h"),
  identity: contractIdentitySchema,
  row: buyerObservationSchema,
  row_sha256: digest,
  source_updated_at: stamp,
  source_revision: z.string().regex(/^[0-9]{1,20}$/),
  schema_sha256: digest,
  query_sha256: digest,
  responses: z.array(z.strictObject({
    url: z.string(),
    status: z.literal(200),
    retrieved_at: stamp,
    body_sha256: digest,
    size_bytes: z.number().int().positive().max(2 * 1024 * 1024),
  })).length(3),
});
export const renewalRequestSchema = z.strictObject({
  selection: z.strictObject({
    expected_revision: z.number().int().positive(),
    work_sha256: digest,
    evidence_id: id,
    evidence_sha256: digest,
    observation_id: z.string().regex(/^bo-[a-f0-9]{64}$/),
  }),
  planning_date: date,
  horizon_days: z.number().int().min(1).max(3660),
});
export const renewalEvaluationSchema = z.strictObject({
  rule: z.literal("contract-renewal-review/1"),
  outcome: z.enum(["review_potential_renewal", "outside_planning_window", "insufficient_evidence"]),
  reason: z.enum([
    "end_in_window", "end_before_window", "end_after_window", "end_missing", "end_invalid",
    "signature_missing", "signature_invalid", "status_missing", "end_before_signature",
  ]),
  end_calendar_date: date.nullable(),
  signature_calendar_date: date.nullable(),
  days_to_published_end: z.number().int().nullable(),
  opening: z.literal("not_established"),
  renewal: z.literal("unconfirmed"),
});
export const renewalPreviewSchema = z.strictObject({
  schema_version: z.literal("renewal-review-preview/1"),
  tenant_id: id,
  principal_id: id,
  case_id: id,
  request: renewalRequestSchema,
  proof: contractProofSchema,
  evaluation: renewalEvaluationSchema,
  limitations: z.array(z.string()).min(1).max(10),
  sha256: digest,
});
export const renewalReviewSchema = z.strictObject({
  schema_version: z.literal("renewal-review/1"),
  preview: renewalPreviewSchema,
  rationale: z.string().min(1).max(4000),
  recorded_at: stamp,
  sha256: digest,
});
export const saveRenewalSchema = renewalRequestSchema.extend({
  proof_id: proofId,
  preview_sha256: digest,
  rationale: z.string().trim().min(1).max(4000),
});
export type RenewalRequest = z.infer<typeof renewalRequestSchema>;
export type RenewalPreview = z.infer<typeof renewalPreviewSchema>;
export type RenewalReview = z.infer<typeof renewalReviewSchema>;
export const renewalOutcomes = {
  review_potential_renewal: "Revisar posible renovación — hipótesis sin confirmar",
  outside_planning_window: "Fecha publicada fuera del horizonte declarado",
  insufficient_evidence: "Evidencia insuficiente para la hipótesis",
};
export const renewalReasons = {
  end_in_window: "El fin publicado está dentro de tu horizonte.",
  end_before_window: "El fin publicado precede a tu fecha de planificación.",
  end_after_window: "El fin publicado queda después de tu horizonte.",
  end_missing: "Falta el fin contractual publicado.",
  end_invalid: "El fin publicado no tiene el formato aprobado.",
  signature_missing: "Falta la firma publicada.",
  signature_invalid: "La firma publicada no tiene el formato aprobado.",
  status_missing: "Falta el estado literal de la fuente.",
  end_before_signature: "El fin publicado precede a la firma publicada.",
};

/** Gregorian arithmetic over calendar components; no provider timezone assumed. */
function calendarDay(value: string): number | null {
  if (!/^\d{4}-\d{2}-\d{2}$/.test(value)) return null;
  const [year, month, day] = value.split("-").map(Number) as [number, number, number];
  const leap = year % 4 === 0 && (year % 100 !== 0 || year % 400 === 0);
  const lengths = [31, leap ? 29 : 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31];
  if (year < 1 || month < 1 || month > 12 || day < 1 || day > lengths[month - 1]!) return null;
  const prior = year - 1;
  return 365 * prior + Math.floor(prior / 4) - Math.floor(prior / 100)
    + Math.floor(prior / 400) + lengths.slice(0, month - 1).reduce((sum, n) => sum + n, 0) + day;
}
function sourceDate(value: string | null): string | null {
  if (!value || !/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,3})?$/.test(value)) return null;
  if (Number(value.slice(11, 13)) > 23 || Number(value.slice(14, 16)) > 59 || Number(value.slice(17, 19)) > 59) return null;
  const day = value.slice(0, 10);
  return calendarDay(day) === null ? null : day;
}
export function renewalEvaluation(row: z.infer<typeof buyerObservationSchema>, request: RenewalRequest) {
  const planning = calendarDay(request.planning_date);
  if (planning === null) throw new Error("RENEWAL_RULE_INPUT_INVALID");
  const end = sourceDate(row.end_date);
  const signature = sourceDate(row.reference_date);
  let reason: z.infer<typeof renewalEvaluationSchema>["reason"] | null = null;
  if (!row.end_date) reason = "end_missing";
  else if (!end) reason = "end_invalid";
  else if (!row.reference_date) reason = "signature_missing";
  else if (!signature) reason = "signature_invalid";
  else if (!row.source_status?.trim()) reason = "status_missing";
  else if (end < signature) reason = "end_before_signature";
  const days = reason ? null : calendarDay(end!)! - planning;
  if (reason === null) {
    if (days! < 0) reason = "end_before_window";
    else if (days! > request.horizon_days) reason = "end_after_window";
    else reason = "end_in_window";
  }
  const outcome = days === null
    ? "insufficient_evidence"
    : reason === "end_in_window" ? "review_potential_renewal" : "outside_planning_window";
  return renewalEvaluationSchema.parse({
    rule: "contract-renewal-review/1", reason,
    outcome,
    end_calendar_date: end, signature_calendar_date: signature,
    days_to_published_end: days, opening: "not_established", renewal: "unconfirmed",
  });
}
export async function verifyRenewalPreview(input: unknown): Promise<RenewalPreview> {
  const value = renewalPreviewSchema.parse(input);
  const { proof_id, ...proof } = value.proof;
  const row = proof.row;
  const identity = Object.fromEntries(Object.keys(proof.identity).map(key => [key, row[key as keyof typeof row]]));
  if (canonicalJson(identity) !== canonicalJson(proof.identity)
    || row.observation_id !== value.request.selection.observation_id
    || row.observation_id !== `bo-${await canonicalHash({ dataset_id: "jbjy-vk9h", source_row_id: row.source_row_id })}`
    || await canonicalHash(row) !== proof.row_sha256
    || proof_id !== `cr-${await canonicalHash(proof)}`) throw new Error("RENEWAL_PROOF_INTEGRITY_INVALID");
  proof.responses.forEach((response, index) => {
    const kind = index === 1 ? "resource" : "api/views";
    if (response.url !== `https://www.datos.gov.co/${kind}/jbjy-vk9h.json`) throw new Error("RENEWAL_PROOF_SOURCE_INVALID");
  });
  const { sha256, ...body } = value;
  if (await canonicalHash(body) !== sha256
    || canonicalJson(value.limitations) !== canonicalJson(renewalLimitations)
    || canonicalJson(value.evaluation) !== canonicalJson(renewalEvaluation(row, value.request))) {
    throw new Error("RENEWAL_PREVIEW_INTEGRITY_INVALID");
  }
  return value;
}
export async function verifyRenewalReview(input: unknown): Promise<RenewalReview> {
  const value = renewalReviewSchema.parse(input);
  await verifyRenewalPreview(value.preview);
  const { sha256, ...body } = value;
  if (await canonicalHash(body) !== sha256) throw new Error("RENEWAL_REVIEW_INTEGRITY_INVALID");
  return value;
}
