import { z } from "zod";
import { canonicalHash } from "./opportunities";
import { validatePolicy } from "./policies";
import { PrivateRequestError, privateCaseRequest } from "./private-cases";
import { attemptSchema, usageAdmission, verifyAttempt } from "./usage";
import { readWork, validateWork, workPending, type Work, type WorkActor } from "./workflows";

const digest = z.string().regex(/^[a-f0-9]{64}$/);
const markerSchema = z.strictObject({ key: z.string().uuid(), digest });
const operationSchema = z.strictObject({
  schema_version: z.literal("screening-operation/1"), operation_key_sha256: digest, request_sha256: digest,
  case_id: z.string().min(1), expected_revision: z.number().int().positive(),
  state: z.enum(["running", "completed", "partial", "reused", "refused", "failed", "cancelled", "interrupted"]),
  lease_expires_at: z.string().datetime({ offset: true }).nullable(), lease_expired: z.boolean(),
  work_revision: z.number().int().positive().nullable(), work_sha256: digest.nullable(), usage: attemptSchema.nullable(),
});
export type ScreeningScope = WorkActor & { caseId: string };
export type ScreeningOperation = z.infer<typeof operationSchema>;
export type ScreeningResult = { operation: ScreeningOperation; work: Work | null };
export type ScreeningPreview = { scope: string; revision: number; sha256: string; checkedAt: number; sources: string[]; admission: Awaited<ReturnType<typeof usageAdmission>> };
type Marker = z.infer<typeof markerSchema>;
type Current = () => boolean;
const scopeKey = (scope: ScreeningScope) => JSON.stringify([scope.tenant, scope.actor, scope.caseId]);
const storageKey = (scope: ScreeningScope) => `cpdi.screening.operation.v1:${scopeKey(scope)}`;
const current = (isCurrent: Current) => { if (!isCurrent()) throw new Error("SCREENING_SCOPE_CHANGED"); };
const requestHash = (caseId: string, revision: number) => canonicalHash({ action: `screening:${caseId}`, body: { expected_revision: revision } });
const accepted = (state: ScreeningOperation["state"]) => ["completed", "partial", "reused"].includes(state);

/** Session storage contains only an actor/case-scoped key and digest, never evidence or form text. */
export function pendingScreening(scope: ScreeningScope) {
  const raw = sessionStorage.getItem(storageKey(scope));
  return raw ? markerSchema.parse(JSON.parse(raw)) : null;
}
function assertMarker(scope: ScreeningScope, marker: Marker, isCurrent: Current) {
  current(isCurrent);
  const retained = pendingScreening(scope);
  if (!retained || retained.key !== marker.key || retained.digest !== marker.digest) throw new Error("SCREENING_PENDING_CHANGED");
}

export async function screeningSources(work: Work) {
  const evidence = work.evidence.filter(item => item.kind === "policy");
  if (evidence.length > 1) throw new Error("WORK_POLICY_MULTIPLE");
  const policy = evidence[0] ? await validatePolicy(evidence[0].payload, work.tenant_id) : null;
  if (policy && policy.status !== "published") throw new Error("WORK_POLICY_NOT_PUBLISHED");
  const sources = policy ? policy.content.checks.filter(item => item.collection === "existing_reader" && item.requirement !== "not_applicable").map(item => item.source_id) : ["OFAC_SDN", "UN_SECURITY_COUNCIL"];
  if (!sources.length) throw new Error("WORK_POLICY_NO_AUTOMATIC_CHECKS");
  if (new Set(sources).size !== sources.length || sources.some(source => !["OFAC_SDN", "UN_SECURITY_COUNCIL"].includes(source))) throw new Error("WORK_POLICY_SOURCE_SCOPE_INVALID");
  return sources;
}

export async function prepareScreening(token: string, scope: ScreeningScope, work: Work, isCurrent: Current) {
  current(isCurrent);
  if (work.case_id !== scope.caseId || work.kind !== "relationship") throw new Error("WORK_SCREENING_SCOPE_INVALID");
  await validateWork(work, scope.tenant);
  const sources = await screeningSources(work);
  current(isCurrent);
  const admission = await usageAdmission(token, 1, scope.tenant);
  current(isCurrent);
  return { scope: scopeKey(scope), revision: work.revision, sha256: work.sha256, sources, admission, checkedAt: Date.now() } satisfies ScreeningPreview;
}

async function verifyOperation(raw: unknown, scope: ScreeningScope, marker: Marker) {
  const value = operationSchema.parse(raw);
  const running = value.state === "running", retained = accepted(value.state);
  if (
    value.case_id !== scope.caseId || value.request_sha256 !== marker.digest ||
    value.operation_key_sha256 !== await canonicalHash(marker.key) ||
    await requestHash(scope.caseId, value.expected_revision) !== marker.digest ||
    running !== (value.usage === null) || running !== (value.lease_expires_at !== null) ||
    (!running && value.lease_expired) || retained !== (value.work_revision !== null) ||
    retained !== (value.work_sha256 !== null)
  ) throw new Error("SCREENING_RECEIPT_MISMATCH");
  if (value.usage) {
    const usage = await verifyAttempt(value.usage, scope.tenant);
    const unknownCalls = ["failed", "cancelled", "interrupted"].includes(usage.outcome);
    if (
      usage.principal_id !== scope.actor || usage.workflow !== "interactive_screening" ||
      usage.resource_id !== scope.caseId || usage.case_id !== scope.caseId ||
      usage.logical_key !== `screening:${value.operation_key_sha256}` || usage.outcome !== value.state ||
      usage.case_revision !== (value.work_revision ?? value.expected_revision) ||
      usage.units !== Number(usage.outcome === "completed" && !usage.already_billed) ||
      (usage.already_billed && usage.outcome !== "completed") ||
      (usage.outcome === "refused") !== (usage.refusal !== null) ||
      unknownCalls !== (usage.source_calls === null) ||
      (["refused", "reused"].includes(usage.outcome) && usage.source_calls !== 0)
    ) throw new Error("SCREENING_USAGE_MISMATCH");
  }
  return value;
}

async function readOperation(token: string, scope: ScreeningScope, marker: Marker, isCurrent: Current) {
  assertMarker(scope, marker, isCurrent);
  const raw = await privateCaseRequest(token, `/v1/screening-operations/${marker.key}?request_sha256=${marker.digest}`);
  const operation = await verifyOperation(raw, scope, marker);
  assertMarker(scope, marker, isCurrent);
  return operation;
}

async function finishReadback(token: string, scope: ScreeningScope, marker: Marker, operation: ScreeningOperation, isCurrent: Current, posted: Work | null = null): Promise<ScreeningResult> {
  let work: Work | null = null;
  if (operation.work_revision !== null) {
    work = await readWork(token, scope.tenant, scope.caseId, operation.work_revision);
    if (work.sha256 !== operation.work_sha256 || work.updated_by !== scope.actor || posted && posted.sha256 !== work.sha256) throw new Error("SCREENING_WORK_READBACK_MISMATCH");
  } else if (posted) throw new Error("SCREENING_WORK_READBACK_MISMATCH");
  assertMarker(scope, marker, isCurrent);
  if (operation.state !== "running") sessionStorage.removeItem(storageKey(scope));
  return { operation, work };
}

// These synchronous validation codes may clear ONLY when the authenticated
// operation read proves no admission. An admitted failure retains a receipt.
const preAdmission = /^(?:REQUEST_VALIDATION_FAILED|WORK_SCREENING_SCOPE_INVALID|WORK_POLICY_NO_AUTOMATIC_CHECKS|WORK_POLICY_SOURCE_SCOPE_INVALID|VERSION_CONFLICT)$/;
export async function executeScreening(token: string, scope: ScreeningScope, work: Work, preview: ScreeningPreview | null, isCurrent: Current): Promise<ScreeningResult> {
  current(isCurrent);
  if (work.case_id !== scope.caseId || work.tenant_id !== scope.tenant || work.kind !== "relationship") throw new Error("WORK_SCREENING_SCOPE_INVALID");
  if (workPending(scope)) throw new Error("WORK_RECONCILE_PENDING_OPERATION");
  const hash = await requestHash(scope.caseId, work.revision);
  current(isCurrent);
  const pending = pendingScreening(scope);
  if (pending && pending.digest !== hash) throw new Error("SCREENING_RECONCILE_REQUIRED");
  if (!pending && (
    !preview || preview.scope !== scopeKey(scope) || preview.sha256 !== work.sha256 ||
    preview.revision !== work.revision || Date.now() - preview.checkedAt > 60_000 ||
    !preview.admission.admitted || preview.admission.units !== 1
  )) throw new Error("SCREENING_ADMISSION_REQUIRED");
  const marker = pending ?? { key: crypto.randomUUID(), digest: hash };
  sessionStorage.setItem(storageKey(scope), JSON.stringify(marker));
  let posted: Work | null = null, failure: unknown = null;
  try {
    assertMarker(scope, marker, isCurrent);
    posted = await validateWork(await privateCaseRequest(token, `/v1/workflows/${scope.caseId}/screening`, { expected_revision: work.revision }, marker.key), scope.tenant);
    if (posted.case_id !== scope.caseId) throw new Error("SCREENING_WORK_READBACK_MISMATCH");
  } catch (error) { failure = error; }
  assertMarker(scope, marker, isCurrent);
  let operation: ScreeningOperation;
  try { operation = await readOperation(token, scope, marker, isCurrent); }
  catch (error) {
    assertMarker(scope, marker, isCurrent);
    if (error instanceof PrivateRequestError && error.status === 404 && error.message === "SCREENING_OPERATION_NOT_FOUND" && failure instanceof Error && preAdmission.test(failure.message)) sessionStorage.removeItem(storageKey(scope));
    throw failure ?? error;
  }
  return finishReadback(token, scope, marker, operation, isCurrent, posted);
}

export async function reconcileScreening(token: string, scope: ScreeningScope, isCurrent: Current, action: "reconcile" | "cancel" = "reconcile") {
  const marker = pendingScreening(scope);
  if (!marker) throw new Error("SCREENING_PENDING_REQUIRED");
  let operation = await readOperation(token, scope, marker, isCurrent);
  if (operation.state === "running") {
    assertMarker(scope, marker, isCurrent);
    operation = await verifyOperation(await privateCaseRequest(token, `/v1/screening-operations/${marker.key}/reconcile`, { request_sha256: marker.digest, action }, marker.key), scope, marker);
  }
  return finishReadback(token, scope, marker, operation, isCurrent);
}
