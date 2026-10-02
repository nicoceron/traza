import { z } from "zod";
import { privateCaseRequest } from "./private-cases";
import type { Work } from "./workflows";

const id = z.string().min(1).max(160).regex(/^[A-Za-z0-9][A-Za-z0-9._:-]*$/);
const capability = z.enum(["organization_lookup", "organization_screening", "company_directory", "buyer_discovery", "decision_reads", "survey_reads"]);
export const sourceImpactSchema = z.strictObject({
  schema_version: z.literal("workflow-source-impact/1"),
  tenant_id: id, case_id: id, revision: z.number().int().positive(),
  work_sha256: z.string().regex(/^[a-f0-9]{64}$/),
  checked_at: z.string().datetime({ offset: true }),
  capabilities: z.array(z.strictObject({
    capability_id: capability, label: z.string().min(1).max(300),
    evidence_ids: z.array(id).min(1).max(40),
    serving_state: z.enum(["active", "quarantined", "withdrawn", "blocked_by_meaning_review"]),
    since: z.string().datetime({ offset: true }).nullable(),
    customer_message: z.string().min(10).max(300).nullable(),
    decision_revision: z.number().int().positive().nullable(),
  })).max(6),
  unassessed_evidence_ids: z.array(id).max(40),
});
export type WorkflowSourceImpact = z.infer<typeof sourceImpactSchema>;

/** An operational check belongs only to these exact retained bytes. */
export function sourceImpactScope(work: Pick<Work, "tenant_id" | "case_id" | "revision" | "sha256">) {
  return JSON.stringify([work.tenant_id, work.case_id, work.revision, work.sha256]);
}

/** In-memory request generation: authentication changes invalidate annotations immediately. */
export function sourceImpactSessionScope(token: string, binding: string) {
  return JSON.stringify([token, binding]);
}

export function validateSourceImpact(payload: unknown, work: Work): WorkflowSourceImpact {
  const result = sourceImpactSchema.parse(payload);
  if (result.tenant_id !== work.tenant_id || result.case_id !== work.case_id || result.revision !== work.revision || result.work_sha256 !== work.sha256) throw new Error("SOURCE_IMPACT_SCOPE_MISMATCH");
  const evidence = new Set(work.evidence.map(item => item.evidence_id));
  const unassessed = new Set(result.unassessed_evidence_ids);
  const checked = new Set<string>();
  const seen = new Set<string>();
  if (unassessed.size !== result.unassessed_evidence_ids.length) throw new Error("SOURCE_IMPACT_EVIDENCE_MISMATCH");
  for (const item of result.capabilities) {
    if (seen.has(item.capability_id) || new Set(item.evidence_ids).size !== item.evidence_ids.length || (item.serving_state !== "active" && !item.customer_message)) throw new Error("SOURCE_IMPACT_CONTRACT_INVALID");
    seen.add(item.capability_id);
    for (const evidenceId of item.evidence_ids) {
      if (!evidence.has(evidenceId) || unassessed.has(evidenceId)) throw new Error("SOURCE_IMPACT_EVIDENCE_MISMATCH");
      checked.add(evidenceId);
    }
  }
  const covered = new Set([...checked, ...unassessed]);
  if (covered.size !== evidence.size || [...covered].some(value => !evidence.has(value))) throw new Error("SOURCE_IMPACT_EVIDENCE_MISMATCH");
  return result;
}

export async function readWorkSourceImpact(token: string, work: Work): Promise<WorkflowSourceImpact> {
  return validateSourceImpact(await privateCaseRequest(token, `/v1/workflows/${encodeURIComponent(work.case_id)}/source-impact?revision=${work.revision}`), work);
}

export type SourceImpactState = { status: "pending" } | { status: "error" } | { status: "ready"; value: WorkflowSourceImpact };

/** Hide old annotations during the render before a changed-scope effect runs. */
export function displayedSourceImpact(state: { scope: string; result: SourceImpactState } | null, scope: string): SourceImpactState {
  return state?.scope === scope ? state.result : { status: "pending" };
}
