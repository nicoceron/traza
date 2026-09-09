import { z } from "zod";
import { publicJsonRead } from "./public-json";

const digest = z.string().regex(/^[a-f0-9]{64}$/);
export const projectionEvidence = z.strictObject({
  source_url: z.string().regex(/^https:\/\/(?:www\.datos\.gov\.co\/resource\/6cat-2gcs\.json|sanctionslistservice\.ofac\.treas\.gov\/api\/PublicationPreview\/exports\/(?:SDN|ALT)\.CSV|scsanctions\.un\.org\/resources\/xml\/en\/consolidated\.xml)$/),
  query: z.array(z.tuple([z.string(), z.string()])), retrieved_at: z.string().datetime({ offset: true }),
  source_body_sha256: digest, source_bytes: z.number().int().nonnegative().max(16 * 1024 * 1024),
  projection_sha256: digest, normalization_version: z.string(), retention: z.literal("organization_projection_only"),
});
export const lookupSchema = z.strictObject({
  version: z.literal("supersoc-organization-lookup/1"), observations: z.array(z.strictObject({
    nit: z.string().regex(/^[1-9][0-9]{8}$/), name: z.string().min(1).max(500),
    department_label: z.string().nullable(), municipality_label: z.string().nullable(), ciiu_literal: z.string().nullable(), source_year: z.number().int().nullable(),
    identifier_scheme: z.literal("NIT_CO_BASE"), identity_status: z.literal("source_observation_not_canonical"),
  })).max(100), source_rows: z.number().int().min(0).max(101), truncated: z.boolean(),
  coverage: z.literal("supersoc_publication_only_not_all_companies"), auto_merge: z.literal(false),
  evidence: projectionEvidence, cache_status: z.enum(["fetched", "reused"]), scratch_removed: z.literal(true),
});
const screeningCandidate = z.strictObject({ listing_id: z.string().regex(/^\d+$/), name: z.string(), programs: z.string(), matched_name: z.string(), method: z.enum(["normalized_primary_name", "normalized_strong_alias"]) });
export const screeningCheckSchema = z.strictObject({
  source_id: z.enum(["OFAC_SDN", "UN_SECURITY_COUNCIL"]),
  normalization_version: z.enum(["ofac-organization-names/1", "unsc-organization-names/3:primary-strong/1"]),
  status: z.enum(["matched", "no_name_candidate", "partial", "unavailable"]),
  candidates: z.array(screeningCandidate.extend({ source_key: z.string().nullable(), listed_on: z.string().nullable(), version_num: z.string().nullable(), alias_quality: z.string().nullable(), alias_type: z.string().nullable() })).max(50),
  evidence: z.array(projectionEvidence).max(2), errors: z.array(z.string()),
  list_version: z.string().regex(/^sha256:[a-f0-9]{64}$/).nullable(), source_updated_at: z.string().nullable(),
  checked_at: z.string().datetime({ offset: true }), cache_status: z.enum(["fetched", "reused", "partial", "unavailable"]),
  aliases_complete: z.boolean(), primary_organizations_checked: z.number().int().nonnegative(), strong_aliases_checked: z.number().int().nonnegative(),
  truncated: z.boolean(), clearance: z.literal(false), auto_merge: z.literal(false), not_checked: z.array(z.string()),
});
export const screeningSchema = z.strictObject({
  version: z.literal("ofac-organization-names/1"), status: z.enum(["unavailable", "candidates_require_review", "no_name_candidate_in_checked_scope"]),
  candidates: z.array(screeningCandidate).max(50),
  evidence: z.array(projectionEvidence).max(2), errors: z.array(z.string()), clearance: z.literal(false), auto_merge: z.literal(false), not_checked: z.array(z.string()), aliases_complete: z.boolean(),
  primary_organizations_checked: z.number().int().nonnegative(), strong_aliases_checked: z.number().int().nonnegative(), truncated: z.boolean(),
  checks: z.tuple([screeningCheckSchema, screeningCheckSchema]).refine(checks => checks[0].source_id === "OFAC_SDN" && checks[1].source_id === "UN_SECURITY_COUNCIL", "Independent ordered source checks are required"),
});
export type Lookup = z.infer<typeof lookupSchema>;
export type Screening = z.infer<typeof screeningSchema>;
export const lookupOrganization = async (kind: string, value: string, signal: AbortSignal) => lookupSchema.parse(await publicJsonRead("/v1/organizations/lookup", { kind, value }, signal));
export const screenOrganization = async (name: string, signal: AbortSignal) => screeningSchema.parse(await publicJsonRead("/v1/organizations/screening", { name }, signal));

export type CaseDraft = { title: string; body: string };
export function organizationCaseDraft(lookup: Lookup | null, name: string, screening: Screening | null): CaseDraft {
  // An analyst-submitted snapshot, not a canonical or certified server report.
  return { title: `Revisión de organización · ${name}`.slice(0, 300), body: JSON.stringify({
    contract: "organization-case-note/1", subject_name: name, classification: "analyst_submitted_snapshot_review_required",
    observations: lookup?.observations.filter(row => row.name === name) ?? [],
    company_evidence: lookup?.evidence ?? null, screening,
    source_identity_confirmed: false, clearance: false,
  }, null, 2) };
}
