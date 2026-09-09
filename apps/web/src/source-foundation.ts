import { z } from "zod";

const count = z.number().int().nonnegative();
const fieldStatusCounts = z.record(z.string(), count);
export const currentRecoverySchema = z.object({
  version: z.literal("source-foundation-current-recovery/1"),
  target_fields: count,
  field_statuses: fieldStatusCounts,
  historical_field_statuses: fieldStatusCounts,
  corrected_fields: count,
  corrections: z.array(z.object({ source_identity: z.string(), source_field_key: z.string(),
    prior_status: z.string(), status: z.literal("non_null_values_profiled"),
    observed_at: z.string(), record_sha256: z.string().regex(/^[a-f0-9]{64}$/) })),
  scope: z.literal("latest_retained_target_evidence_not_current_source_or_semantic_approval"),
  semantic_auto_promoted: z.literal(false),
}).superRefine((value, ctx) => {
  const statuses = {...value.historical_field_statuses};
  const seen = new Set<string>();
  for (const correction of value.corrections) {
    const id = JSON.stringify([correction.source_identity, correction.source_field_key]);
    if (seen.has(id) || !((statuses[correction.prior_status] ?? 0) > 0) || correction.prior_status === correction.status)
      ctx.addIssue({code: "custom", message: "Corrección de campo inválida o duplicada."});
    seen.add(id);
    statuses[correction.prior_status] = (statuses[correction.prior_status] ?? 0) - 1;
    statuses[correction.status] = (statuses[correction.status] ?? 0) + 1;
  }
  if (value.corrected_fields !== value.corrections.length ||
      Object.values(value.field_statuses).reduce((a,b) => a+b, 0) !== value.target_fields ||
      Object.values(value.historical_field_statuses).reduce((a,b) => a+b, 0) !== value.target_fields ||
      [...new Set([...Object.keys(statuses), ...Object.keys(value.field_statuses)])].some(key => (statuses[key] ?? 0) !== (value.field_statuses[key] ?? 0)))
    ctx.addIssue({code: "custom", message: "La recuperación actual no concuerda con sus correcciones."});
});
export const foundationSchema = z.object({
  available: z.literal(true),
  accounting_validation: z.literal("pass"),
  known_resource_records: count,
  current_inventory_records: count,
  exact_api_field_ownerships: count,
  whole_resource_usable: count,
  first_layer_complete: z.boolean(),
  field_evidence_kinds: z.record(z.string(), count),
  current_field_recovery: currentRecoverySchema.nullish(),
  missing_field_recovery: z.object({
    target_fields: count,
    resources_profiled: count,
    resources_failed: count,
    completed_batches: count,
    field_statuses: z.record(z.string(), count),
  }).refine(value => Object.values(value.field_statuses).reduce((sum, n) => sum + n, 0) === value.target_fields,
    "El total de campos no coincide con sus resultados de inspección."),
  source_evidence_enrichments: z.record(z.string(), z.object({
    manifest_sha256: z.string().regex(/^[a-f0-9]{64}$/),
    semantic_auto_promoted: z.literal(false),
    counts: z.record(z.string(), z.unknown()),
  })),
}).superRefine((value, ctx) => {
  const current = value.current_field_recovery;
  if (!current) return;
  const historical = value.missing_field_recovery;
  const keys = new Set([...Object.keys(current.historical_field_statuses), ...Object.keys(historical.field_statuses)]);
  if (current.target_fields !== historical.target_fields ||
      [...keys].some(key => (current.historical_field_statuses[key] ?? 0) !== (historical.field_statuses[key] ?? 0)))
    ctx.addIssue({code: "custom", path: ["current_field_recovery"], message: "La recuperación actual no corresponde a los lotes históricos."});
});

export const fieldEvidenceLabels: Record<string, string> = {
  non_null_values_profiled: "Valores no nulos inspeccionados",
  source_native_zero_non_null_count: "Conteo fuente: sin valores no nulos",
  source_native_empty_non_null_query: "Consulta filtrada sin valores no nulos",
  field_not_in_live_schema: "Declaración histórica ausente del esquema actual",
  absent_in_bounded_sample: "Sin valor observado; lectura pendiente",
  access_failed: "Acceso fallido",
  not_yet_profiled: "Pendiente de inspección",
};
