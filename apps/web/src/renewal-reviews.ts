import { canonicalJson, opportunityEvidenceSchema } from "./opportunities";
import { privateCaseRequest } from "./private-cases";
import { mutateWork, type Work, type WorkActor } from "./workflows";
import {
  contractIdentitySchema, renewalRequestSchema, saveRenewalSchema, verifyRenewalPreview,
  type RenewalPreview, type RenewalRequest,
} from "./renewal-review-schema";

function active(current: () => boolean) {
  if (!current()) throw new Error("WORK_SCOPE_CHANGED");
}
export function contractSelections(work: Work) {
  return work.evidence.flatMap(evidence => {
    if (evidence.kind !== "procurement") return [];
    const parsed = opportunityEvidenceSchema.safeParse(evidence.payload);
    if (!parsed.success || parsed.data.case_id !== work.case_id
      || parsed.data.tenant_id !== work.tenant_id || parsed.data.snapshot.scope.stage !== "contracts") return [];
    return parsed.data.snapshot.rows.filter(row => parsed.data.intent.observation_ids.includes(row.observation_id))
      .map(row => ({ evidence, row }));
  });
}
export function renewalRequest(work: Work, evidenceId: string, observationId: string, planningDate: string, horizon: number) {
  const selected = contractSelections(work).find(item => item.evidence.evidence_id === evidenceId && item.row.observation_id === observationId);
  if (!selected) throw new Error("RENEWAL_SELECTION_INVALID");
  return renewalRequestSchema.parse({
    selection: {
      expected_revision: work.revision, work_sha256: work.sha256,
      evidence_id: evidenceId, evidence_sha256: selected.evidence.sha256, observation_id: observationId,
    },
    planning_date: planningDate, horizon_days: horizon,
  });
}
export async function previewRenewal(token: string, actor: WorkActor, work: Work, request: RenewalRequest, current: () => boolean) {
  active(current);
  const body = renewalRequestSchema.parse(request);
  const selected = contractSelections(work).find(item => item.evidence.evidence_id === body.selection.evidence_id
    && item.row.observation_id === body.selection.observation_id);
  if (!selected || work.tenant_id !== actor.tenant || body.selection.expected_revision !== work.revision
    || body.selection.work_sha256 !== work.sha256 || body.selection.evidence_sha256 !== selected.evidence.sha256) {
    throw new Error("RENEWAL_SELECTION_INVALID");
  }
  const identity = contractIdentitySchema.parse(Object.fromEntries(
    Object.keys(contractIdentitySchema.shape).map(key => [key, selected.row[key as keyof typeof selected.row]]),
  ));
  const value = await verifyRenewalPreview(await privateCaseRequest(token, `/v1/workflows/${work.case_id}/renewal-review/preview`, body, crypto.randomUUID()));
  active(current);
  if (value.tenant_id !== actor.tenant || value.principal_id !== actor.actor || value.case_id !== work.case_id
    || canonicalJson(value.request) !== canonicalJson(body) || canonicalJson(value.proof.identity) !== canonicalJson(identity)) {
    throw new Error("RENEWAL_PREVIEW_SCOPE_INVALID");
  }
  return value;
}
export async function saveRenewal(token: string, actor: WorkActor, work: Work, preview: RenewalPreview, rationale: string, current: () => boolean) {
  active(current);
  const value = await verifyRenewalPreview(preview);
  active(current);
  if (value.tenant_id !== actor.tenant || value.principal_id !== actor.actor || value.case_id !== work.case_id
    || value.request.selection.work_sha256 !== work.sha256 || value.request.selection.expected_revision !== work.revision) {
    throw new Error("RENEWAL_PREVIEW_SCOPE_INVALID");
  }
  const body = saveRenewalSchema.parse({ ...value.request, proof_id: value.proof.proof_id, preview_sha256: value.sha256, rationale });
  return mutateWork(token, actor, `renewal-review:${work.case_id}`, `/v1/workflows/${work.case_id}/renewal-review`, body, current);
}
