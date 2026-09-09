import { z } from "zod";
import { publicJsonRead } from "./public-json";
import { surveyIndicatorSchema, surveyRecordIdSchema } from "./survey";

const digest = z.string().regex(/^[a-f0-9]{64}$/);
const count = z.number().int().nonnegative();
const section = z.object({
  section_id: z.string().min(1), question: z.string().min(1), study_id: surveyRecordIdSchema,
  family: z.string().min(1), period: z.string().min(1), population: z.string().min(1),
  unit: z.literal("percent"), expected_count: count, available_count: count,
  missing_indicator_ids: z.array(z.string()), indicator_ids: z.array(z.string()),
}).refine(value => value.available_count + value.missing_indicator_ids.length === value.expected_count && value.indicator_ids.length <= value.available_count, "Invalid section coverage");

export const surveyBriefSchema = z.object({
  version: z.literal("survey-briefs/1"), brief_id: z.literal("digital-access-ai-use/1"),
  title: z.string().min(1), question: z.string().min(1), query: z.string().max(120),
  query_role: z.literal("discovery_only"), family: z.string().max(80),
  status: z.enum(["published_context", "partial_context", "not_materialized", "no_matching_brief"]),
  items: z.array(surveyIndicatorSchema).max(20), total: count.max(12), limit: count.min(1).max(20),
  truncated: z.boolean(), sections: z.array(section).max(2), comparisons: z.array(z.string()).max(0),
  limitations: z.array(z.string()), unanswered_questions: z.array(z.string()),
  registry_revision: digest, source_revisions: z.record(z.string(), digest), result_hash: digest,
}).superRefine((value, context) => {
  const ids = value.items.map(row => row.indicator_id);
  if (new Set(ids).size !== ids.length || value.items.length !== Math.min(value.total, value.limit) || value.truncated !== (value.total > value.limit)) context.addIssue({ code: "custom", message: "Invalid brief page" });
  const bound = value.sections.flatMap(part => part.indicator_ids);
  if (bound.length !== ids.length || new Set(bound).size !== bound.length || bound.some(id => !ids.includes(id))) context.addIssue({ code: "custom", message: "Unbound brief evidence" });
  if (value.sections.reduce((total, part) => total + part.available_count, 0) !== value.total || (value.items.length > 0 && Object.keys(value.source_revisions).length === 0)) context.addIssue({ code: "custom", message: "Invalid source revision or available count" });
  const expectedStatus = !value.sections.length ? "no_matching_brief" : !value.total ? "not_materialized" : value.sections.some(part => part.missing_indicator_ids.length) ? "partial_context" : "published_context";
  if (value.status !== expectedStatus || new Set(value.sections.map(part => part.section_id)).size !== value.sections.length) context.addIssue({ code: "custom", message: "Inconsistent brief status" });
  for (const part of value.sections) {
    if (new Set(part.missing_indicator_ids).size !== part.missing_indicator_ids.length || part.missing_indicator_ids.some(id => part.indicator_ids.includes(id))) context.addIssue({ code: "custom", message: "Invalid missing indicator binding" });
    if (value.items.filter(row => part.indicator_ids.includes(row.indicator_id)).some(row => row.study_id !== part.study_id || row.population !== part.population || row.period !== part.period || row.unit !== part.unit || row.family !== part.family)) context.addIssue({ code: "custom", message: "Incompatible section population or measure" });
  }
});
export type SurveyBrief = z.infer<typeof surveyBriefSchema>;

export async function readSurveyBrief(signal: AbortSignal): Promise<SurveyBrief> {
  const parsed = surveyBriefSchema.safeParse(await publicJsonRead("/v1/survey-briefs", { limit: "20" }, signal));
  if (!parsed.success || parsed.data.query !== "" || parsed.data.family !== "" || parsed.data.limit !== 20) throw new Error("SURVEY_BRIEF_RESPONSE_INVALID");
  return parsed.data;
}
