import { z } from "zod";
import { canonicalHash } from "./opportunities";
import { currentDecisionYear, decisionRecordSchema, recipeIds, type DecisionResult } from "./decision-read";
import { privateCaseRequest } from "./private-cases";
import { initialContent, mutateWork, type WorkActor } from "./workflows";

const text = z.string(), digest = text.regex(/^[a-f0-9]{64}$/);
const selector = z.strictObject({ label: text.min(1).max(120), recipe_id: z.enum(recipeIds), department: text.regex(/^\d{2}$/), year: z.number().int().min(2022).refine(value => value <= currentDecisionYear(), "TERRITORY_BRIEF_YEAR_FUTURE"), run_id: text.regex(/^decision-[a-f0-9]{32}$/), retained_result_sha256: digest });
export const departmentBriefRequestSchema = z.strictObject({ kind: z.literal("department"), title: text.min(1).max(200), question: text.min(1).max(1000), period: z.number().int().min(2021).refine(value => value <= currentDecisionYear(), "TERRITORY_BRIEF_YEAR_FUTURE"), group_filter: text.max(200), selections: z.array(selector).min(1).max(2) });
export const departmentBriefSchema = z.strictObject({ schema_version: z.literal("department-brief/1"), tenant_id: text, principal_id: text, request: departmentBriefRequestSchema, snapshots: z.array(z.strictObject({ selector, result_json: text.max(393_216), result_sha256: digest })).min(1).max(2), rows: z.array(z.strictObject({ dimensions: z.array(text.nullable()), label: text, metric: text, unit: text, left: text.nullable(), right: text.nullable(), difference: text.nullable(), status: z.enum(["comparable", "single_selection", "missing_or_ambiguous_group"]) })).max(2000), limitations: z.array(text), sha256: digest });
export type DepartmentBrief = z.infer<typeof departmentBriefSchema>;
export type DepartmentBriefRequest = z.infer<typeof departmentBriefRequestSchema>;
export function departmentBriefSelector(value: DecisionResult, label: string) {
  return selector.parse({ label, recipe_id: value.recipe.recipe_id, department: value.department.code, year: value.year, run_id: value.run_id, retained_result_sha256: value.retained_result_sha256 });
}
export function departmentBriefRecords(brief: DepartmentBrief) { return brief.snapshots.map(item => decisionRecordSchema.parse(JSON.parse(item.result_json))); }
function active(current: () => boolean) { if (!current()) throw new Error("WORK_SCOPE_CHANGED"); }
export async function validateDepartmentBrief(value: unknown, scope: WorkActor, expected?: DepartmentBriefRequest) {
  const parsed = departmentBriefSchema.parse(value), { sha256, ...body } = parsed;
  if (new TextEncoder().encode(JSON.stringify(parsed)).length > 786_432 || parsed.tenant_id !== scope.tenant || parsed.principal_id !== scope.actor || await canonicalHash(body) !== sha256 || expected && await canonicalHash(parsed.request) !== await canonicalHash(expected)) throw new Error("TERRITORY_BRIEF_INTEGRITY_INVALID");
  if (await canonicalHash(parsed.snapshots.map(item => item.selector)) !== await canonicalHash(parsed.request.selections)) throw new Error("TERRITORY_BRIEF_BINDING_INVALID");
  const records = departmentBriefRecords(parsed);
  for (const [index, item] of parsed.snapshots.entries()) {
    const record = records[index]!;
    const actual = Array.from(new Uint8Array(await crypto.subtle.digest("SHA-256", new TextEncoder().encode(item.result_json))), byte => byte.toString(16).padStart(2, "0")).join("");
    if (actual !== item.result_sha256 || record.recipe.recipe_id !== item.selector.recipe_id || record.department.code !== item.selector.department || record.year !== item.selector.year || record.run_id !== item.selector.run_id) throw new Error("TERRITORY_BRIEF_BINDING_INVALID");
  }
  return parsed;
}
export async function previewDepartmentBrief(token: string, scope: WorkActor, body: DepartmentBriefRequest, current: () => boolean) {
  active(current);
  const brief = await validateDepartmentBrief(await privateCaseRequest(token, "/v1/territory-briefs/preview", body, crypto.randomUUID()), scope, body);
  active(current); return brief;
}
export async function saveDepartmentBrief(token: string, scope: WorkActor, brief: DepartmentBrief, current: () => boolean) {
  active(current); await validateDepartmentBrief(brief, scope); active(current);
  const records = departmentBriefRecords(brief), content = initialContent(scope.actor);
  content.scope.question = brief.request.question; content.scope.geography = records.map(record => record.department.name).join(" · ");
  content.scope.as_of = records.map(record => record.created_at.slice(0, 10)).sort().at(-1)!;
  return mutateWork(token, scope, "create", "/v1/territory-briefs", { kind: "market", title: brief.request.title, content, department_brief: brief.request, preview_sha256: brief.sha256, opportunity_case_id: null, candidate_ids: [], market_query: "", market_family: "" }, current);
}
