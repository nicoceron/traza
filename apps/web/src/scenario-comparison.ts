import { z } from "zod";
import { canonicalHash } from "./opportunities";
import { privateCaseRequest } from "./private-cases";
import { canonicalScenarioRequest, scenarioResultSchema, validateScenarioResult, type ScenarioRequest, type ScenarioResult } from "./scenarios";
import { mutateWork, readWork, type Work, type WorkActor } from "./workflows";

const id = z.string().regex(/^[\w.:-]{1,160}$/), digest = z.string().regex(/^[a-f0-9]{64}$/);
export const scenarioSelectorSchema = z.strictObject({ revision: z.number().int().positive(), work_sha256: digest, evidence_id: id, evidence_sha256: digest });
export type ScenarioSelector = z.infer<typeof scenarioSelectorSchema>;
const selectionSchema = z.strictObject({ tenant: id, case_id: id, revision: z.coerce.number().int().positive(), work_sha256: digest, evidence_id: id, evidence_sha256: digest });
export type ScenarioSelection = z.infer<typeof selectionSchema>;
export function scenarioSearch(value: Record<string, unknown>): Partial<ScenarioSelection> & { invalid?: boolean } {
  if (!Object.keys(value).length) return {};
  const parsed = selectionSchema.safeParse(value);
  return parsed.success ? parsed.data : { invalid: true };
}
export function scenarioSelector(work: Work, evidenceId?: string): ScenarioSelector {
  const items = work.evidence.filter(e => e.kind === "scenario" && (!evidenceId || e.evidence_id === evidenceId));
  if (items.length !== 1) throw new Error("SCENARIO_SELECTION_INVALID");
  return { revision: work.revision, work_sha256: work.sha256, evidence_id: items[0]!.evidence_id, evidence_sha256: items[0]!.sha256 };
}
export const scenarioComparisonSchema = z.strictObject({
  schema_version: z.literal("retained-scenario-comparison/1"), tenant_id: id, principal_id: id, case_id: id,
  baseline: scenarioSelectorSchema, candidate: scenarioSelectorSchema.nullable(),
  difference: z.strictObject({ schema_version: z.literal("scenario-difference/1"), baseline: scenarioResultSchema, candidate: scenarioResultSchema,
    comparable: z.boolean(), reasons: z.array(z.string()).max(12), changed_fields: z.array(z.string()).max(1000), review_input_keys: z.array(z.string()).max(30), delta: z.string().regex(/^-?\d+(?:\.\d+)?$/).nullable(),
    interpretation: z.literal("candidate_minus_baseline_not_observed_change"), precision: z.literal("28 significant decimal digits; ROUND_HALF_EVEN"),
  }), sha256: digest,
});
export type ScenarioComparison = z.infer<typeof scenarioComparisonSchema>;
function currentScope(current: () => boolean) { if (!current()) throw new Error("WORK_SCOPE_CHANGED"); }
export async function selectedScenario(work: Work, selected: ScenarioSelector): Promise<ScenarioResult> {
  if (await canonicalHash(scenarioSelector(work, selected.evidence_id)) !== await canonicalHash(selected)) throw new Error("SCENARIO_SELECTION_CHANGED");
  const evidence = work.evidence.find(e => e.evidence_id === selected.evidence_id)!;
  const result = await validateScenarioResult(evidence.payload);
  if (evidence.sha256 !== await canonicalHash(evidence.payload) || evidence.source_identity !== `scenario:${result.request.template}` || evidence.source_revision !== result.input_sha256 || evidence.evidence_id !== `scenario-${result.sha256}` || !evidence.complete) throw new Error("SCENARIO_INTEGRITY");
  return result;
}
export async function readSelectedScenario(token: string, tenant: string, selection: ScenarioSelection, current: () => boolean) {
  currentScope(current);
  if (selection.tenant !== tenant) throw new Error("SCENARIO_TENANT_MISMATCH");
  const work = await readWork(token, tenant, selection.case_id, selection.revision); currentScope(current);
  const result = await selectedScenario(work, scenarioSelectorSchema.parse({ revision: selection.revision, work_sha256: selection.work_sha256, evidence_id: selection.evidence_id, evidence_sha256: selection.evidence_sha256 })); currentScope(current);
  return { work, result };
}
export async function verifyScenarioComparison(value: unknown, scope: WorkActor, work: Work, baseline: ScenarioSelector, candidate: ScenarioRequest | { work: Work; selector: ScenarioSelector }, current: () => boolean = () => true): Promise<ScenarioComparison> {
  const result = scenarioComparisonSchema.parse(value); currentScope(current);
  const { sha256, ...payload } = result;
  if (result.tenant_id !== scope.tenant || result.principal_id !== scope.actor || result.case_id !== work.case_id || await canonicalHash(payload) !== sha256 || await canonicalHash(result.baseline) !== await canonicalHash(baseline)) throw new Error("SCENARIO_COMPARISON_SCOPE");
  const original = await selectedScenario(work, baseline); currentScope(current);
  const returnedBaseline = await validateScenarioResult(result.difference.baseline); currentScope(current);
  if (returnedBaseline.sha256 !== original.sha256) throw new Error("SCENARIO_COMPARISON_SCOPE");
  const retained = "work" in candidate;
  const retainedCandidate = retained ? await selectedScenario(candidate.work, candidate.selector) : null;
  const expected = retainedCandidate ? retainedCandidate.request : candidate as ScenarioRequest;
  const returnedCandidate = await validateScenarioResult(result.difference.candidate, expected); currentScope(current);
  if (retainedCandidate && returnedCandidate.sha256 !== retainedCandidate.sha256) throw new Error("SCENARIO_COMPARISON_SCOPE");
  if (retained ? candidate.work.case_id !== work.case_id || await canonicalHash(result.candidate) !== await canonicalHash(candidate.selector) : result.candidate !== null) throw new Error("SCENARIO_COMPARISON_SCOPE");
  if (result.difference.comparable !== (result.difference.reasons.length === 0) || result.difference.comparable !== (result.difference.delta !== null)) throw new Error("SCENARIO_COMPARISON_INVALID");
  currentScope(current); return result;
}
export async function previewScenarioEdit(token: string, scope: WorkActor, work: Work, baseline: ScenarioSelector, request: ScenarioRequest, signal: AbortSignal, current: () => boolean) {
  currentScope(current);
  const value = await privateCaseRequest(token, `/v1/workflows/${work.case_id}/scenario-preview`, { baseline, scenario: canonicalScenarioRequest(request) }, crypto.randomUUID(), signal); currentScope(current);
  return verifyScenarioComparison(value, scope, work, baseline, request, current);
}
export async function compareRetainedScenarios(token: string, scope: WorkActor, baselineWork: Work, baseline: ScenarioSelector, candidateRevision: number, current: () => boolean) {
  currentScope(current);
  const candidate = await readWork(token, scope.tenant, baselineWork.case_id, candidateRevision); currentScope(current);
  const selector = scenarioSelector(candidate);
  const value = await privateCaseRequest(token, `/v1/workflows/${baselineWork.case_id}/scenario-comparison`, { baseline, candidate: selector }, crypto.randomUUID()); currentScope(current);
  return verifyScenarioComparison(value, scope, baselineWork, baseline, { work: candidate, selector }, current);
}
export async function reviseScenario(token: string, scope: WorkActor, work: Work, baseline: ScenarioSelector, request: ScenarioRequest, preview: ScenarioComparison, current: () => boolean, reviewedInputs: string[] = []) {
  await verifyScenarioComparison(preview, scope, work, baseline, request, current); currentScope(current);
  const result = await mutateWork(token, scope, `scenario:${work.case_id}`, `/v1/workflows/${work.case_id}/scenario`, { baseline, scenario: canonicalScenarioRequest(request), preview_sha256: preview.sha256, reviewed_input_keys: [...reviewedInputs].sort() }, current);
  currentScope(current); return result;
}
