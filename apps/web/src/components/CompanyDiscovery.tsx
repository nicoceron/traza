import { z } from "zod";
import { publicJsonRead } from "../public-json";
import { lookupSchema, type Lookup } from "../organization";
import { discoveryAnswers } from "../discovery-links";

const digest = z.string().regex(/^[a-f0-9]{64}$/);
const count = z.number().int().nonnegative();
export const companyCandidateSchema = z.object({
  candidate_id: z.string().regex(/^company-candidate-[a-f0-9]{64}$/),
  name: z.string().min(1).max(500),
  identifier_masked: z.string().regex(/^\*{6}\d{3}$/),
  identifier_scheme: z.literal("NIT_CO_BASE"),
  check_digit: z.string().regex(/^\d$/).nullable(),
  check_digit_status: z.enum(["not_declared_by_source", "source_declared_checksum_valid"]),
  source_ids: z.array(z.string().min(1)).min(1),
  source_years: z.array(z.number().int()),
  source_revision_ids: z.array(digest).min(1),
  evidence_page_sha256: z.array(digest).min(1),
  evidence_truncated: z.boolean().optional(),
  observation_count: count,
  literal_name_conflict: z.boolean(),
  match_method: z.enum(["exact_nit", "exact_name", "token_prefix", "typo_suggestion"]),
  match_details: z.object({
    kind: z.enum(["exact_nit", "exact_name", "exact_tokens", "token_prefix", "one_edit_suggestion"]),
    token_edits: count.max(1), extra_tokens: count,
  }).optional(),
  match_rank: z.array(count).max(8).optional(),
  identity_status: z.literal("source_observation_not_canonical"),
}).refine(candidate => candidate.check_digit_status === "not_declared_by_source" ? candidate.check_digit === null : candidate.check_digit !== null, "Check digit declaration mismatch");
const sourceFreshnessSchema = z.object({
  observed_at: z.string().datetime({ offset: true }),
  age_seconds: count,
  status: z.enum(["fresh", "stale"]),
  revision_id: digest,
});
const sourceCoverageSchema = z.object({
  source_id: z.string().min(1),
  status: z.enum(["loaded", "not_loaded", "unavailable"]),
  scope: z.string().min(1),
  source_rows: count.optional(),
  retained_observations: count.optional(),
  candidate_count: count.optional(),
  excluded_rows: count.optional(),
  publication_scan_complete: z.boolean().optional(),
  filtered_scan_complete: z.boolean().optional(),
  reasons: z.array(z.string()).optional(),
});
export const companyDiscoverySchema = z.object({
  version: z.literal("company-discovery/1"),
  query: z.string(),
  kind: z.enum(["nit", "name"]),
  candidates: z.array(companyCandidateSchema).max(100),
  suggestions: z.array(companyCandidateSchema).max(5).optional(),
  partial: z.boolean().optional(),
  search: z.object({
    policy: z.literal("bounded-company-name/1"),
    candidate_pool_per_source: count,
    suggestions_complete: z.literal(false),
  }).optional(),
  truncated: z.boolean(),
  ambiguous: z.boolean(),
  coverage: z.object({
    source_ids: z.array(z.string()).min(1),
    scope: z.enum(["supersoc_largest_companies_publication_only", "retained_corporate_source_observations"]),
    all_companies: z.literal(false),
    source_rows: count,
    retained_observations: count,
    candidate_count: count,
    excluded_rows: count,
    publication_scan_complete: z.boolean(),
    blocked_sources: z.record(z.string(), z.string()),
    per_source: z.array(sourceCoverageSchema).optional(),
  }),
  freshness: sourceFreshnessSchema.extend({
    per_source: z.array(sourceFreshnessSchema.extend({ source_id: z.string().min(1) })).optional(),
  }),
  warnings: z.array(z.string()),
  auto_merge: z.literal(false),
}).superRefine((result, context) => {
  const sources = result.coverage.per_source;
  if (result.coverage.scope === "retained_corporate_source_observations" && !sources?.length) {
    context.addIssue({ code: "custom", message: "Multisource coverage requires per-source states", path: ["coverage", "per_source"] });
  }
  if (sources && new Set(sources.map(source => source.source_id)).size !== sources.length) {
    context.addIssue({ code: "custom", message: "Duplicate source coverage", path: ["coverage", "per_source"] });
  }
  if (result.candidates.some(candidate => candidate.match_method === "typo_suggestion") || result.suggestions?.some(candidate => candidate.match_method !== "typo_suggestion")) {
    context.addIssue({ code: "custom", message: "Suggestions must remain separate from search matches" });
  }
  for (const candidate of [...result.candidates, ...(result.suggestions ?? [])]) {
    if (candidate.source_ids.some(id => !result.coverage.source_ids.includes(id) || (sources && !sources.some(source => source.source_id === id && source.status === "loaded")))) {
      context.addIssue({ code: "custom", message: "Candidate source is not loaded", path: ["candidates"] });
    }
  }
});
export type CompanyCandidate = z.infer<typeof companyCandidateSchema>;
export type CompanyDiscovery = z.infer<typeof companyDiscoverySchema>;

export async function discoverCompanies(query: string, signal: AbortSignal): Promise<CompanyDiscovery> {
  const result = companyDiscoverySchema.safeParse(await publicJsonRead("/v1/organizations/discover", { query, limit: "20" }, signal));
  if (!result.success || result.data.candidates.length > 20) throw new Error("COMPANY_DISCOVERY_RESPONSE_INVALID");
  if (!discoveryAnswers(result.data, query)) throw new Error("DIRECTORY_SCOPE_MISMATCH");
  return result.data;
}

export async function enrichCompanyCandidate(candidateId: string, signal: AbortSignal): Promise<Lookup> {
  if (!/^company-candidate-[a-f0-9]{64}$/.test(candidateId)) throw new Error("COMPANY_CANDIDATE_ID_INVALID");
  const result = lookupSchema.safeParse(await publicJsonRead(`/v1/organizations/candidates/${candidateId}/lookup`, {}, signal));
  if (!result.success) throw new Error("COMPANY_CANDIDATE_RESPONSE_INVALID");
  return result.data;
}
