import { z } from "zod";

export const sourceSemanticsSchema = z.object({
  mapping_id: z.string().min(1),
  source_identity: z.string().min(1),
  status: z.enum(["validated_source_scope", "blocked", "review_only", "rejected"]),
  grain: z.string().min(1),
  whole_resource_usable: z.literal(false),
  current_source_verified: z.literal(false),
  product_workflow_enabled: z.literal(false),
  fields: z.array(z.object({ source: z.string(), target: z.string(), rule: z.string(), unit: z.string().nullable().optional() })),
  warnings: z.array(z.string()),
});

export const sourceSemanticsLabels: Record<z.infer<typeof sourceSemanticsSchema>["status"], string> = {
  validated_source_scope: "Reglas de fuente validadas en un alcance",
  blocked: "Uso bloqueado: faltan pruebas",
  review_only: "Conexión pendiente de revisión",
  rejected: "Conexión rechazada",
};
