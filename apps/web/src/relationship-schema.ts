import { z } from "zod";
import { commercialAssessmentSchema, documentCitationSchema } from "./commercial-assessment-schema";

const id = z.string().regex(/^[A-Za-z0-9][A-Za-z0-9._:-]{0,159}$/);
const digest = z.string().regex(/^[a-f0-9]{64}$/);
const date = z.string().regex(/^\d{4}-\d{2}-\d{2}$/);
const reason = z.string().trim().min(10).max(2000);
const citation = commercialAssessmentSchema.shape.citations.element;
export const relationSchema = z.enum(["supplies_to", "operates_at", "participates_in", "uses_brand"]);
export const endpointSchema = z.discriminatedUnion("kind", [
  z.strictObject({ kind: z.literal("directory"), evidence_id: id, evidence_sha256: digest }),
  z.strictObject({ kind: z.literal("document"), entity_kind: z.enum(["company", "site", "project", "brand"]), citation: documentCitationSchema }),
]);
export const relationshipTermsSchema = z.strictObject({
  source: endpointSchema,
  target: endpointSchema,
  relation: relationSchema,
  as_of: date,
  valid_from: date.nullable(),
  valid_to: date.nullable(),
  date_basis: z.literal("reviewer_declared"),
});
const boundEndpoint = z.strictObject({ selection: endpointSchema, label_sha256: digest, citation: citation.nullable() });
export const relationshipAssertionSchema = z.strictObject({
  schema_version: z.literal("private-relationship/1"),
  assertion_id: id,
  version: z.number().int().positive(),
  terms: relationshipTermsSchema,
  source: boundEndpoint,
  target: boundEndpoint,
  citations: z.array(citation).min(1).max(4),
  scope_sha256: digest,
  rationale: reason,
  material_authors: z.array(id).min(1).max(100),
  review: z.enum(["proposed", "accepted", "rejected", "disputed", "withdrawn"]),
  review_reason: z.string().max(2000),
  reviewed_by: id.nullable(),
  reviewed_at: z.string().nullable(),
  updated_by: id,
  updated_at: z.string(),
  previous_sha256: digest.nullable(),
  sha256: digest,
});
export const recordRelationshipSchema = z.strictObject({
  expected_revision: z.number().int().positive(),
  expected_sha256: digest,
  assertion_id: id,
  prior_sha256: digest.nullable(),
  terms: relationshipTermsSchema,
  citations: z.array(documentCitationSchema).min(1).max(4),
  rationale: reason,
});
export const relationshipViewSchema = z.strictObject({
  tenant_id: id,
  case_id: id,
  revision: z.number().int().positive(),
  work_sha256: digest,
  checked_at: z.string(),
  items: z.array(z.strictObject({
    assertion_id: id,
    assertion_sha256: digest,
    evidence_state: z.enum(["current", "assertion_changed", "scope_changed", "evidence_changed", "evidence_unavailable", "withdrawn"]),
    date_coverage: z.enum(["within_declared_interval", "outside_declared_interval", "unknown"]),
    source_label: z.string().nullable(),
    target_label: z.string().nullable(),
    quotes: z.array(z.string()).max(4),
  })).max(20),
});
export type RelationshipAssertion = z.infer<typeof relationshipAssertionSchema>;
export type RelationshipView = z.infer<typeof relationshipViewSchema>;
export type Endpoint = z.infer<typeof endpointSchema>;
