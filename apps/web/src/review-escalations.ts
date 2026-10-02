import { canonicalHash, canonicalJson } from "./opportunities";
import { mutateWork, readWork, type Work, type WorkActor } from "./workflows";
import type { Escalation } from "./review-escalation-schema";

type Current = () => boolean;
export type EscalationChange = {
  action: "reassign" | "rebase" | "resolve" | "cancel";
  reason: string;
  assignee?: string;
  due_date?: string;
  review?: "accepted" | "rejected_match" | "needs_information";
  receipt?: string;
};
function active(current: Current) {
  if (!current()) throw new Error("WORK_SCOPE_CHANGED");
}

/** The historical work owner supplies the exact subject, policy and list bytes. */
export async function readEscalationBasis(
  token: string, work: Work, escalation: Escalation, current: Current,
) {
  active(current);
  const basis = escalation.basis;
  if (basis.case_id !== work.case_id || basis.revision >= work.revision) {
    throw new Error("ESCALATION_INTEGRITY");
  }
  const retained = await readWork(token, work.tenant_id, basis.case_id, basis.revision);
  active(current);
  const check = retained.content.checks.find(value => value.check_id === basis.check_id);
  const policy = retained.evidence.find(value => value.kind === "policy")?.payload;
  if (
    retained.sha256 !== basis.work_sha256 || !check || !policy ||
    policy.policy_id !== basis.policy_id || policy.revision !== basis.policy_revision ||
    policy.sha256 !== basis.policy_sha256 || await canonicalHash(check) !== basis.check_sha256
  ) {
    throw new Error("ESCALATION_INTEGRITY");
  }
  active(current);
  const linked = retained.evidence.filter(value =>
    ["directory", "policy"].includes(value.kind) || check.evidence_ids.includes(value.evidence_id),
  ).sort((a, b) => a.evidence_id < b.evidence_id ? -1 : a.evidence_id > b.evidence_id ? 1 : 0);
  const refs = linked.map(({ evidence_id, sha256, source_identity, source_revision }) => ({
    evidence_id, sha256, source_identity, source_revision,
  }));
  const { review: _review, rationale: _rationale, receipt: _receipt, ...sourceCheck } = check;
  const material = await canonicalHash({
    scope: retained.content.scope,
    policy: [basis.policy_id, basis.policy_revision, basis.policy_sha256],
    check: sourceCheck,
    evidence: linked,
  });
  active(current);
  if (canonicalJson(refs) !== canonicalJson(basis.evidence) || material !== basis.material_sha256) {
    throw new Error("ESCALATION_INTEGRITY");
  }
  return retained;
}

export async function requestEscalation(
  token: string,
  scope: WorkActor,
  work: Work,
  input: { check_id: string; assignee: string; due_date: string; reason: string },
  current: Current,
) {
  active(current);
  const check = work.content.checks.find(value => value.check_id === input.check_id);
  if (!check) throw new Error("ESCALATION_CHECK_CHANGED");
  const check_sha256 = await canonicalHash(check);
  active(current);
  return mutateWork(
    token, scope, `escalation.request:${work.case_id}`,
    `/v1/workflows/${encodeURIComponent(work.case_id)}/review-escalations`,
    { ...input, check_sha256, expected_revision: work.revision, expected_sha256: work.sha256 },
    current,
  );
}

export async function changeEscalation(
  token: string,
  scope: WorkActor,
  work: Work,
  taskId: string,
  input: EscalationChange,
  current: Current,
) {
  active(current);
  const task = work.content.tasks.find(value => value.task_id === taskId);
  if (!task?.escalation) throw new Error("ESCALATION_TASK_NOT_OPEN");
  await readEscalationBasis(token, work, task.escalation, current);
  active(current);
  // Defaults are explicit because the server command hash uses the typed body.
  const body = {
    expected_revision: work.revision,
    expected_sha256: work.sha256,
    action: input.action,
    reason: input.reason,
    assignee: input.assignee ?? null,
    due_date: input.due_date ?? null,
    review: input.review ?? null,
    receipt: input.receipt ?? "",
  };
  return mutateWork(
    token, scope, `escalation.change:${work.case_id}:${taskId}`,
    `/v1/workflows/${encodeURIComponent(work.case_id)}/review-escalations/${encodeURIComponent(taskId)}`,
    body, current,
  );
}
