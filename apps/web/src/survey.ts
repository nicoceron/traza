import { z } from "zod";
import { publicJsonRead } from "./public-json";

const count = z.number().int().nonnegative();
export const surveyRecordIdSchema = z.string().regex(/^(?:[0-9]{1,8}|publication-[a-f0-9]{24})$/);
const studyId = surveyRecordIdSchema;
const sourceUrl = z.string().url().refine(value => {
  const url = new URL(value);
  return url.protocol === "https:" && ["microdatos.dane.gov.co", "www.dane.gov.co"].includes(url.hostname) && !url.port && !url.username && !url.password;
}, "Official study URL required");

// Additive metadata is allowed, but only these validated fields enter the UI.
export const surveyStudySchema = z.object({
  study_id: studyId,
  title: z.string().min(1),
  family: z.string().nullable(),
  study_url: sourceUrl,
  variable_count: count,
  indicator_count: count,
  record_type: z.enum(["anda_study", "official_publication"]).optional(),
  semantic_approved: z.literal(false).optional(),
  access_status: z.string().optional(),
  source_observed_at: z.string().nullable().optional(),
}).refine(study => study.study_id.startsWith("publication-")
  ? study.record_type === "official_publication" && new URL(study.study_url).hostname === "www.dane.gov.co"
  : study.record_type !== "official_publication" && new URL(study.study_url).hostname === "microdatos.dane.gov.co", "Record identity and source type mismatch");
export const surveyListSchema = z.object({
  version: z.literal("survey-discovery/1"),
  total: count,
  anda_study_count: count.optional(),
  offset: count,
  limit: z.number().int().min(1).max(100),
  items: z.array(surveyStudySchema).max(100),
  families: z.array(z.string()),
  registry_revision: z.string().min(1),
}).refine(page => page.items.length <= page.limit && page.items.length <= Math.max(0, page.total - page.offset), "Invalid study pagination");

export type SurveyStudy = z.infer<typeof surveyStudySchema>;
export type SurveyPage = z.infer<typeof surveyListSchema>;

export function surveyRecordLabel(study: SurveyStudy): string {
  return study.record_type === "official_publication" ? "Publicación oficial DANE · sin ID ANDA verificado" : `Estudio ANDA ${study.study_id}`;
}

export const surveyVariableSchema = z.object({
  module_id: z.string().min(1),
  module: z.string().nullable(),
  definition_id: z.string().min(1),
  code: z.string().nullable(),
  label: z.string().nullable(),
  position: count.nullable(),
});
export const surveyDetailSchema = z.object({
  version: z.literal("survey-discovery/1"),
  study: surveyStudySchema.safeExtend({
    observation_unit_claim: z.string().nullable().optional(),
    universe_claim: z.string().nullable().optional(),
    geography_claim: z.object({ geog_coverage: z.string().nullable(), geog_unit: z.string().nullable() }).optional(),
    unresolved: z.array(z.string()).optional(),
    wave_claims: z.object({
      idno: z.string().nullable(), title: z.string().nullable(),
      collection_dates: z.array(z.object({ start: z.string().nullable().optional(), end: z.string().nullable().optional(), cycle: z.string().nullable().optional() })),
      reference_periods: z.array(z.object({ start: z.string().nullable().optional(), end: z.string().nullable().optional(), cycle: z.string().nullable().optional() })),
    }).optional(),
  }),
  variables: z.array(surveyVariableSchema).max(100),
  total: count,
  offset: count,
  limit: z.number().int().min(1).max(100),
  registry_revision: z.string().min(1),
}).refine(page => page.variables.length <= page.limit && page.variables.length <= Math.max(0, page.total - page.offset), "Invalid variable pagination");
export type SurveyDetail = z.infer<typeof surveyDetailSchema>;

const finite = z.number().finite();
const scalar = z.union([z.string(), finite, z.boolean(), z.null()]);
const confidence = z.object({
  lower: finite.nullable(), upper: finite.nullable(),
  level: z.number().gt(0).lte(1).nullable(),
  half_width: finite.nonnegative().nullable().optional(),
  unit: z.string().optional(), method: z.string().optional(),
}).refine(value => (value.lower === null && value.upper === null) || (value.lower !== null && value.upper !== null && value.lower <= value.upper), "Invalid interval bounds");
const indicatorBase = z.object({
  indicator_id: z.string().min(1), study_id: studyId, family: z.string().min(1),
  label: z.string().min(1), period: z.string().min(1),
  geography: z.object({ level: z.string().min(1), code: z.string().nullable(), label: z.string().min(1) }),
  population: z.string().min(1), unit: z.string().min(1), value: finite,
  source_url: z.string().url().refine(value => { const url = new URL(value); return url.protocol === "https:" && url.hostname === "www.dane.gov.co" && !url.username && !url.password; }),
  source_sha256: z.string().regex(/^[a-f0-9]{64}$/),
  confidence_interval: confidence.nullable(),
  cohort: z.record(z.string(), scalar).nullable(),
  record_type: z.enum(["anda_study", "official_publication"]).optional(),
  anda_study_id: z.string().regex(/^[0-9]{1,8}$/).nullable().optional(),
  unbound_anda: z.boolean().optional(),
});
export const surveyIndicatorSchema = z.union([
  indicatorBase.extend({
    method: z.literal("official_published_estimate"),
    source_locator: z.object({ sheet: z.string().min(1), cell: z.string().regex(/^[A-Z]+[1-9]\d*$/), supporting_cells: z.array(z.string()), notes: z.array(z.string()) }),
    reference_period: z.string().min(1).nullable(),
    geographic_scope: z.string().min(1),
    published_value: z.union([z.string(), finite]),
    denominator: z.object({
      kind: z.string().min(1), label: z.string().min(1),
      published_value: finite.nullable().optional(), source_cell: z.string().nullable().optional(),
      unit: z.string().nullable().optional(),
    }),
    coefficient_of_variation_percent: finite.nonnegative().nullable(),
    caveats: z.array(z.string()),
    transformation: z.string().optional(),
  }),
  indicatorBase.extend({
    status: z.literal("verified_published_aggregate_scoped"),
    source_locator: z.object({ worksheet: z.string().min(1), cell: z.string().regex(/^[A-Z]+[1-9]\d*$/), context_cells: z.array(z.string()) }),
    uncertainty: z.object({ method: z.literal("published_annex"), level: z.number().gt(0).lte(1).nullable(), margin: finite.nonnegative().nullable(), coefficient_of_variation_as_published: z.union([finite, z.string()]).nullable(), source_cells: z.record(z.string(), z.string()) }),
    vintage: z.string(), historical: z.boolean(), limitations: z.array(z.string()),
  }),
]).refine(row => row.unit !== "percent" || (row.value >= 0 && row.value <= 100), "Invalid percentage")
  .refine(row => !row.confidence_interval?.unit || row.confidence_interval.unit === row.unit, "Interval unit mismatch");
export const surveyIndicatorsSchema = z.object({
  version: z.literal("survey-indicators/1"), study_id: studyId,
  items: z.array(surveyIndicatorSchema).max(100), total: count, offset: count,
  limit: z.number().int().min(1).max(100),
  status: z.enum(["published_estimates", "not_materialized", "no_matching_estimates"]),
  limitations: z.array(z.string()), source_revisions: z.record(z.string(), z.string()).optional(),
}).refine(page => page.items.every(row => row.study_id === page.study_id), "Indicator study mismatch")
  .refine(page => page.items.length <= page.limit && page.items.length <= Math.max(0, page.total - page.offset), "Invalid indicator pagination")
  .refine(page => page.status === "published_estimates" ? page.total > 0 : page.total === 0 && page.items.length === 0, "Indicator availability mismatch");
export type SurveyIndicator = z.infer<typeof surveyIndicatorSchema>;
export type SurveyIndicators = z.infer<typeof surveyIndicatorsSchema>;

export function surveyUnitLabel(unit: string): string {
  const labels: Record<string, string> = {
    percent: "%", books_per_person: "libros por persona",
    minutes_per_participant_day: "minutos por participante al día",
    thousand_COP_per_acquiring_household_month: "miles de COP por hogar adquirente al mes",
    COP_per_person_day: "COP por persona al día", estimated_microbusinesses: "micronegocios estimados",
    estimated_persons_occupied: "personas ocupadas estimadas", thousand_COP_nominal_annual: "miles de COP nominales al año",
  };
  return labels[unit] ?? unit;
}

export async function readSurveys(query: string, family: string, offset: number, signal: AbortSignal): Promise<SurveyPage> {
  const page = surveyListSchema.safeParse(await publicJsonRead("/v1/surveys", { query, family, limit: "20", offset: String(offset) }, signal));
  if (!page.success || page.data.offset !== offset || page.data.limit !== 20) throw new Error("SURVEY_RESPONSE_INVALID");
  return page.data;
}

export async function readSurvey(study: string, query: string, offset: number, signal: AbortSignal): Promise<SurveyDetail> {
  if (!studyId.safeParse(study).success) throw new Error("SURVEY_ID_INVALID");
  const page = surveyDetailSchema.safeParse(await publicJsonRead(`/v1/surveys/${study}`, { query, limit: "100", offset: String(offset) }, signal));
  if (!page.success || page.data.study.study_id !== study || page.data.offset !== offset || page.data.limit !== 100) throw new Error("SURVEY_DETAIL_RESPONSE_INVALID");
  return page.data;
}

export function submitSurveyIndicatorSearch(query: string): { query: string; offset: number } {
  const parsed = z.string().trim().max(120).safeParse(query);
  if (!parsed.success) throw new Error("SURVEY_QUERY_INVALID");
  return { query: parsed.data, offset: 0 };
}

export function surveyIndicatorParameters(offset: number, query = ""): Record<string, string> {
  if (!Number.isSafeInteger(offset) || offset < 0 || offset > 100_000) throw new Error("SURVEY_OFFSET_INVALID");
  return { query: submitSurveyIndicatorSearch(query).query, limit: "100", offset: String(offset) };
}

export async function readSurveyIndicators(study: string, offset: number, signal: AbortSignal, query = ""): Promise<SurveyIndicators> {
  if (!studyId.safeParse(study).success) throw new Error("SURVEY_ID_INVALID");
  const page = surveyIndicatorsSchema.safeParse(await publicJsonRead(`/v1/surveys/${study}/indicators`, surveyIndicatorParameters(offset, query), signal));
  if (!page.success || page.data.study_id !== study || page.data.offset !== offset || page.data.limit !== 100) throw new Error("SURVEY_INDICATORS_RESPONSE_INVALID");
  return page.data;
}
