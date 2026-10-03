import { z } from "zod";
import { canonicalHash } from "./opportunities";
import { privateCaseRequest, PrivateRequestError } from "./private-cases";

const id = z.string().regex(/^[A-Za-z0-9][A-Za-z0-9._:-]{0,159}$/),
  digest = z.string().regex(/^[a-f0-9]{64}$/);
const stamp = z.string().datetime({ offset: true }),
  number = z.number().int().nonnegative();
const hashRef = z.strictObject({
  algorithm: z.literal("sha256"),
  hex_digest: digest,
});
const artifact = z.strictObject({
  kind: z.enum(["input_json", "evidence_json", "html", "pdf"]),
  artifact_hash: hashRef,
  object: z.strictObject({
    bucket: z.string(),
    key: z.string(),
    sha256: hashRef,
    size_bytes: number,
    content_type: z.string().nullable(),
    etag: z.string().nullable(),
  }),
});
const member = z.strictObject({
  report_id: id,
  report_version: number,
  report_state_sha256: digest,
  request_sha256: digest,
  case_revision: z.number().int().positive(),
  work_sha256: digest,
  derivative_sha256: digest.nullable(),
  parent_report_id: id.nullable(),
  artifacts: z.array(artifact).length(4),
});

export const reportRetentionPlanSchema = z.strictObject({
  schema_version: z.literal("report-retention-plan/1"),
  tenant_id: id,
  principal_id: id,
  case_id: id,
  selected_report_id: id,
  lifecycle_version: number,
  retain_until: stamp.nullable(),
  family: z.array(member).min(1).max(21),
  shares_sha256: digest,
  holds_sha256: digest,
  artifact_count: number.min(4).max(84),
  artifact_bytes: number.max(100_000_000),
  parent_preserved: z.boolean(),
  blockers: z.array(z.string()).max(20),
  sha256: digest,
});
export const reportRemovalAdmissionSchema = z.strictObject({
  schema_version: z.literal("report-removal-admission/1"),
  plan: reportRetentionPlanSchema,
  created_by: id,
  created_at: stamp,
  key_sha256: digest,
  request_sha256: digest,
  reason: z.string().min(10).max(1000),
  sha256: digest,
});
const outcome = z.strictObject({
  admission_sha256: digest,
  report_id: id,
  artifact_kind: artifact.shape.kind,
  object_sha256: digest,
  outcome: z.enum(["deleted", "already_absent", "failed"]),
  safe_code: z.string().regex(/^[A-Z][A-Z0-9_]{1,100}$/).nullable(),
  recorded_at: stamp,
  lease_sha256: digest,
  sha256: digest,
});
export const reportRemovalStatusSchema = z.strictObject({
  admission: reportRemovalAdmissionSchema,
  completed: z.boolean(),
  outcomes: z.array(outcome).max(84),
  sha256: digest,
});
const candidate = z.strictObject({
  report_id: id,
  report_version: number,
  case_revision: z.number().int().positive(),
  template_code: z.string(),
  status: z.string(),
  removal_sha256: digest.nullable(),
});
const page = z.strictObject({
  tenant_id: id,
  case_id: id,
  items: z.array(candidate).max(50),
  next_cursor: id.nullable(),
});

export type ReportRetentionPlan = z.infer<typeof reportRetentionPlanSchema>;
export type ReportRemovalAdmission = z.infer<typeof reportRemovalAdmissionSchema>;
export type ReportRemovalStatus = z.infer<typeof reportRemovalStatusSchema>;
export type ReportRetentionCandidate = z.infer<typeof candidate>;
export type ReportRetentionScope = {
  tenant: string;
  actor: string;
  caseId: string;
};
export type ReportCurrent = () => boolean;

function active(current: ReportCurrent) {
  if (!current()) throw new Error("REPORT_RETENTION_SCOPE_CHANGED");
}

async function hashed<T extends { sha256: string }>(value: T): Promise<T> {
  const { sha256, ...body } = value;
  if (await canonicalHash(body) !== sha256)
    throw new Error("REPORT_RETENTION_INTEGRITY");
  return value;
}

function scoped(tenant: string, caseId: string, scope: ReportRetentionScope) {
  if (tenant !== scope.tenant || caseId !== scope.caseId)
    throw new Error("REPORT_RETENTION_SCOPE_CHANGED");
}

async function verifyPlan(value: ReportRetentionPlan, scope: ReportRetentionScope) {
  await hashed(value);
  scoped(value.tenant_id, value.case_id, scope);
  const ids = value.family.map(m => m.report_id),
    selected = value.family.find(m => m.report_id === value.selected_report_id);
  if (
    !selected ||
    JSON.stringify(ids) !== JSON.stringify([...new Set(ids)].sort()) ||
    value.parent_preserved !== (selected.parent_report_id !== null)
  )
    throw new Error("REPORT_RETENTION_INTEGRITY");

  let count = 0, bytes = 0;
  for (const m of value.family) {
    if (
      new Set(m.artifacts.map(a => a.kind)).size !== 4 ||
      (m.derivative_sha256 !== null) !== (m.parent_report_id !== null) ||
      m.report_id !== value.selected_report_id &&
        m.parent_report_id !== value.selected_report_id
    )
      throw new Error("REPORT_RETENTION_INTEGRITY");
    for (const a of m.artifacts) {
      if (
        a.artifact_hash.hex_digest !== a.object.sha256.hex_digest ||
        a.object.key !== `reports/${m.report_id}/${a.kind}/${a.artifact_hash.hex_digest}`
      )
        throw new Error("REPORT_RETENTION_INTEGRITY");
      count += 1;
      bytes += a.object.size_bytes;
    }
  }
  if (count !== value.artifact_count || bytes !== value.artifact_bytes)
    throw new Error("REPORT_RETENTION_INTEGRITY");
  return value;
}

function bodyFor(reportId: string, plan: string, reason: string) {
  return { plan_sha256: plan, confirm_report_id: reportId, reason };
}

const requestHash = (reportId: string, body: ReturnType<typeof bodyFor>) =>
  canonicalHash({ action: "report.retention", report_id: reportId, body });

async function verifyAdmission(raw: unknown, scope: ReportRetentionScope) {
  const value = await hashed(reportRemovalAdmissionSchema.parse(raw));
  await verifyPlan(value.plan, scope);
  if (
    value.plan.blockers.length ||
    value.created_by !== value.plan.principal_id ||
    value.request_sha256 !== await requestHash(
      value.plan.selected_report_id,
      bodyFor(value.plan.selected_report_id, value.plan.sha256, value.reason),
    )
  )
    throw new Error("REPORT_RETENTION_INTEGRITY");
  return value;
}

export async function verifyReportRemovalStatus(
  raw: unknown,
  scope: ReportRetentionScope,
  expected: string,
) {
  const value = await hashed(reportRemovalStatusSchema.parse(raw));
  await verifyAdmission(value.admission, scope);
  if (value.admission.sha256 !== expected)
    throw new Error("REPORT_RETENTION_INTEGRITY");
  const keys: string[] = [];
  for (const o of value.outcomes) {
    await hashed(o);
    const expected = value.admission.plan.family
      .find(m => m.report_id === o.report_id)
      ?.artifacts.find(a => a.kind === o.artifact_kind);
    if (
      !expected ||
      o.object_sha256 !== expected.artifact_hash.hex_digest ||
      o.admission_sha256 !== value.admission.sha256 ||
      (o.outcome === "failed") !== (o.safe_code !== null)
    )
      throw new Error("REPORT_RETENTION_INTEGRITY");
    keys.push(`${o.report_id}/${o.artifact_kind}`);
  }
  if (
    JSON.stringify(keys) !== JSON.stringify([...new Set(keys)].sort()) ||
    value.completed !== (
      keys.length === value.admission.plan.artifact_count &&
      value.outcomes.every(o => o.outcome !== "failed")
    )
  )
    throw new Error("REPORT_RETENTION_INTEGRITY");
  return value;
}

export async function retentionReports(
  token: string,
  scope: ReportRetentionScope,
  after: string | undefined,
  current: ReportCurrent,
) {
  active(current);
  const query = new URLSearchParams({
    limit: "20",
    ...(after ? { after: id.parse(after) } : {}),
  });
  const value = page.parse(await privateCaseRequest(
    token,
    `/v1/lifecycle/cases/${id.parse(scope.caseId)}/reports?${query}`,
  ));
  scoped(value.tenant_id, value.case_id, scope);
  if (
    value.items.some((m, i) =>
      after && m.report_id <= after ||
      i > 0 && value.items[i - 1]!.report_id >= m.report_id
    ) ||
    value.next_cursor !== null &&
      value.next_cursor !== value.items.at(-1)?.report_id
  )
    throw new Error("REPORT_RETENTION_INTEGRITY");
  active(current);
  return value;
}

export async function previewReportRetention(
  token: string,
  scope: ReportRetentionScope,
  reportId: string,
  current: ReportCurrent,
) {
  active(current);
  const value = await verifyPlan(
    reportRetentionPlanSchema.parse(await privateCaseRequest(
      token,
      `/v1/lifecycle/reports/${id.parse(reportId)}/retention-plan`,
    )),
    scope,
  );
  if (value.selected_report_id !== reportId || value.principal_id !== scope.actor)
    throw new Error("REPORT_RETENTION_SCOPE_CHANGED");
  active(current);
  return value;
}

export async function readReportRemoval(
  token: string,
  scope: ReportRetentionScope,
  admission: string,
  current: ReportCurrent,
) {
  active(current);
  const value = await verifyReportRemovalStatus(
    await privateCaseRequest(
      token,
      `/v1/lifecycle/report-removals/${digest.parse(admission)}`,
    ),
    scope,
    admission,
  );
  active(current);
  return value;
}

const markerSchema = z.strictObject({
  key: z.string().uuid(),
  digest,
  reportId: id,
  plan: digest,
});
type Marker = z.infer<typeof markerSchema>;
const storageKey = (scope: ReportRetentionScope) =>
  `cpdi.report-retention.v1:${JSON.stringify([
    id.parse(scope.tenant),
    id.parse(scope.actor),
    id.parse(scope.caseId),
  ])}`;

export function pendingReportRemoval(scope: ReportRetentionScope): Marker | null {
  const raw = sessionStorage.getItem(storageKey(scope));
  return raw ? markerSchema.parse(JSON.parse(raw)) : null;
}

function unchanged(scope: ReportRetentionScope, marker: Marker) {
  return sessionStorage.getItem(storageKey(scope)) === JSON.stringify(marker);
}

function clear(scope: ReportRetentionScope, marker: Marker) {
  if (unchanged(scope, marker)) sessionStorage.removeItem(storageKey(scope));
}

async function verifiedReceipt(
  raw: unknown,
  scope: ReportRetentionScope,
  marker: Marker,
) {
  const value = await verifyAdmission(raw, scope);
  if (
    value.created_by !== scope.actor ||
    value.key_sha256 !== await canonicalHash(marker.key) ||
    value.request_sha256 !== marker.digest ||
    value.plan.selected_report_id !== marker.reportId ||
    value.plan.sha256 !== marker.plan
  )
    throw new Error("REPORT_RETENTION_RECEIPT_MISMATCH");
  return value;
}

async function recover(
  token: string,
  scope: ReportRetentionScope,
  marker: Marker,
  current: ReportCurrent,
) {
  active(current);
  const receipt = await verifiedReceipt(
    await privateCaseRequest(
      token,
      `/v1/lifecycle/report-operations/${marker.key}?request_sha256=${marker.digest}`,
    ),
    scope,
    marker,
  );
  active(current);
  const status = await readReportRemoval(token, scope, receipt.sha256, current);
  if (status.admission.sha256 !== receipt.sha256)
    throw new Error("REPORT_RETENTION_RECEIPT_MISMATCH");
  active(current);
  clear(scope, marker);
  return status;
}

export async function recoverReportRemoval(
  token: string,
  scope: ReportRetentionScope,
  current: ReportCurrent,
) {
  active(current);
  const marker = pendingReportRemoval(scope);
  if (!marker) throw new Error("REPORT_RETENTION_PENDING_REQUIRED");
  return recover(token, scope, marker, current);
}

async function submit(
  token: string,
  scope: ReportRetentionScope,
  marker: Marker,
  body: ReturnType<typeof bodyFor>,
  current: ReportCurrent,
) {
  active(current);
  if (!unchanged(scope, marker))
    throw new Error("REPORT_RETENTION_PENDING_CHANGED");
  try {
    const value = await privateCaseRequest(
      token,
      `/v1/lifecycle/reports/${marker.reportId}/retire`,
      body,
      marker.key,
    );
    await verifiedReceipt(value, scope, marker);
    active(current);
  } catch (error) {
    active(current);
    if (
      error instanceof PrivateRequestError &&
      [400, 409, 422].includes(error.status) &&
      /^(?:REPORT_RETENTION_PLAN_CHANGED|REPORT_RETENTION_BLOCKED|REQUEST_VALIDATION_FAILED)$/.test(error.message)
    ) {
      try {
        return await recover(token, scope, marker, current);
      } catch (readError) {
        active(current);
        if (
          readError instanceof PrivateRequestError &&
          readError.status === 404 &&
          readError.message === "REPORT_REMOVAL_OPERATION_NOT_FOUND"
        )
          clear(scope, marker);
      }
    }
    throw error;
  }
  return recover(token, scope, marker, current);
}

export async function retireReportFamily(
  token: string,
  scope: ReportRetentionScope,
  plan: ReportRetentionPlan,
  confirmation: string,
  reason: string,
  current: ReportCurrent,
) {
  active(current);
  await verifyPlan(reportRetentionPlanSchema.parse(plan), scope);
  active(current);
  if (
    plan.blockers.length ||
    plan.principal_id !== scope.actor ||
    confirmation !== plan.selected_report_id ||
    reason.trim().length < 10 ||
    reason.length > 1000
  )
    throw new Error("REPORT_RETENTION_CONFIRMATION");
  const body = bodyFor(confirmation, plan.sha256, reason),
    digest = await requestHash(confirmation, body);
  active(current);
  if (pendingReportRemoval(scope))
    throw new Error("REPORT_RETENTION_PENDING_REQUIRED");
  const marker = {
    key: crypto.randomUUID(),
    digest,
    reportId: confirmation,
    plan: plan.sha256,
  };
  sessionStorage.setItem(storageKey(scope), JSON.stringify(marker));
  return submit(token, scope, marker, body, current);
}

export async function retryReportRemoval(
  token: string,
  scope: ReportRetentionScope,
  confirmation: string,
  reason: string,
  current: ReportCurrent,
) {
  active(current);
  const marker = pendingReportRemoval(scope);
  if (!marker) throw new Error("REPORT_RETENTION_PENDING_REQUIRED");
  const body = bodyFor(confirmation, marker.plan, reason);
  if (
    confirmation !== marker.reportId ||
    await requestHash(confirmation, body) !== marker.digest
  )
    throw new Error("REPORT_RETENTION_ORIGINAL_COMMAND_REQUIRED");
  active(current);
  return submit(token, scope, marker, body, current);
}

export async function resumeReportRemoval(
  token: string,
  scope: ReportRetentionScope,
  admission: string,
  current: ReportCurrent,
) {
  active(current);
  await readReportRemoval(token, scope, admission, current);
  active(current);
  await verifyReportRemovalStatus(
    await privateCaseRequest(
      token,
      `/v1/lifecycle/report-removals/${digest.parse(admission)}/resume`,
      {},
      crypto.randomUUID(),
    ),
    scope,
    admission,
  );
  active(current);
  return readReportRemoval(token, scope, admission, current);
}
