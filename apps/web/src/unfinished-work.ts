import { z } from "zod";
import { privateCaseRequest } from "./private-cases";
import { readWork } from "./workflows";

const id = z.string().regex(/^[A-Za-z0-9][A-Za-z0-9._:-]{0,159}$/);
const time = z.iso.datetime({ offset: true });
const digest = z.string().regex(/^[a-f0-9]{64}$/);
export const runKinds = ["investigation", "batch", "watch", "case_report"] as const;
export type RunKind = typeof runKinds[number];
export const runKindLabels: Record<RunKind, string> = { investigation: "Investigación", batch: "Lote", watch: "Ocurrencia de vigilancia", case_report: "Informe de caso" };
const common = { resource_id: id, tenant_id: id, title: z.string().min(1).max(500), state: z.enum(["queued", "pending", "running"]), created_at: time, updated_at: time.nullable(), owner_id: id.nullable(), owner_basis: z.enum(["creator", "requester", "occurrence_owner", "not_recorded"]) };
const pendingSchema = z.discriminatedUnion("kind", [
  z.strictObject({ ...common, kind: z.literal("investigation"), investigation_id: id, version: z.number().int().positive(), plan_version: z.number().int().positive(), plan_sha256: digest }),
  z.strictObject({ ...common, kind: z.literal("batch"), version: z.number().int().positive() }),
  z.strictObject({ ...common, kind: z.literal("watch"), watch_id: id, case_id: id, due_at: time, attempt: z.number().int().min(0).max(3), configuration_current: z.boolean() }),
  z.strictObject({ ...common, kind: z.literal("case_report"), case_id: id, revision: z.number().int().positive(), work_sha256: digest, version: z.number().int().nonnegative() }),
]);
const pageSchema = z.strictObject({ items: z.array(pendingSchema).max(50), next_cursor: z.string().max(2000).nullable(), as_of: time, readable_kinds: z.array(z.enum(runKinds)) });
export type PendingRun = z.infer<typeof pendingSchema>;
export type UnfinishedPage = z.infer<typeof pageSchema>;
export type RunScope = { tenant: string; actor: string };
export async function readUnfinished(token: string, scope: RunScope, kind?: RunKind, cursor?: string, limit = 5, signal?: AbortSignal): Promise<UnfinishedPage> {
  if (!id.safeParse(scope.tenant).success || !id.safeParse(scope.actor).success || !Number.isInteger(limit) || limit < 1 || limit > 50) throw new Error("RUN_SCOPE_INVALID");
  const query = new URLSearchParams({ limit: String(limit), ...(kind ? { kind } : {}), ...(cursor ? { cursor } : {}) });
  const page = pageSchema.parse(await privateCaseRequest(token, `/v1/unfinished-work?${query}`, undefined, undefined, signal));
  const unique = new Set(page.items.map(item => `${item.kind}:${item.resource_id}`));
  if (unique.size !== page.items.length || page.items.length > limit || new Set(page.readable_kinds).size !== page.readable_kinds.length || page.items.some(item => item.tenant_id !== scope.tenant || !page.readable_kinds.includes(item.kind) || kind && item.kind !== kind)) throw new Error("RUN_PAGE_SCOPE_MISMATCH");
  return page;
}

export const occurrenceSchema = z.strictObject({ tenant_id: id, dispatch_id: id, watch_id: id, case_id: id, title: z.string(), state: z.enum(["pending", "running", "completed", "cancelled", "failed"]), created_by: id, owner_id: id, due_at: time, created_at: time, completed_at: time.nullable(), attempt: z.number().int().min(0).max(3), lease_until: time.nullable(), configuration_current: z.boolean(), error_code: z.string().nullable() });
export type WatchOccurrence = z.infer<typeof occurrenceSchema>;
export async function readOccurrence(token: string, tenant: string, watch: string, dispatch: string, signal?: AbortSignal) {
  [tenant, watch, dispatch].forEach(value => id.parse(value));
  const result = occurrenceSchema.parse(await privateCaseRequest(token, `/v1/watches/${watch}/occurrences/${dispatch}`, undefined, undefined, signal));
  if (result.tenant_id !== tenant || result.watch_id !== watch || result.dispatch_id !== dispatch) throw new Error("RUN_SCOPE_MISMATCH");
  return result;
}
export const reportStateSchema = z.object({ report_id: id, version: z.number().int().nonnegative(), template_code: z.string(), status: z.enum(["pending", "running", "draft", "ready_for_review", "released", "failed"]), safe_error_code: z.string().nullable().optional(), result: z.object({ artifacts: z.array(z.object({ kind: z.string(), artifact_hash: z.object({ hex_digest: digest }) })) }).nullable().optional() });
const caseReportSchema = z.object({ tenant_id: id, case_id: id, revision: z.number().int().positive(), work_sha256: digest, state: reportStateSchema.extend({ tenant_id: id }) });
export async function readCaseReport(token: string, tenant: string, caseId: string, reportId: string, current: () => boolean = () => true) {
  [tenant, caseId, reportId].forEach(value => id.parse(value));
  const value = caseReportSchema.parse(await privateCaseRequest(token, `/v1/workflows/${caseId}/reports/${reportId}`));
  if (!current()) throw new Error("RUN_SCOPE_CHANGED");
  if (value.tenant_id !== tenant || value.state.tenant_id !== tenant || value.case_id !== caseId || value.state.report_id !== reportId) throw new Error("RUN_SCOPE_MISMATCH");
  const work = await readWork(token, tenant, caseId, value.revision);
  if (!current()) throw new Error("RUN_SCOPE_CHANGED");
  if (work.sha256 !== value.work_sha256) throw new Error("RUN_REPORT_INTEGRITY");
  return { ...value, work };
}

export type WorkSearch = { tab?: "changes" | "batches" | "watches"; tenant?: string; batch?: string; watch?: string; dispatch?: string; invalid?: boolean };
export function workSearch(raw: Record<string, unknown>): WorkSearch {
  const tab = raw.tab === "changes" || raw.tab === "batches" || raw.tab === "watches" ? raw.tab : undefined;
  const selected = ["tenant", "batch", "watch", "dispatch"].some(key => raw[key] !== undefined);
  if (!selected) return tab ? { tab } : {};
  if (!id.safeParse(raw.tenant).success || ["batch", "watch", "dispatch"].some(key => raw[key] !== undefined && !id.safeParse(raw[key]).success) || raw.batch && (raw.watch || raw.dispatch) || raw.dispatch && !raw.watch || (!raw.batch && !raw.watch) || raw.batch && tab !== "batches" || raw.watch && tab !== "watches") return { invalid: true };
  return { tab: tab!, tenant: raw.tenant as string, ...(raw.batch ? { batch: raw.batch as string } : {}), ...(raw.watch ? { watch: raw.watch as string } : {}), ...(raw.dispatch ? { dispatch: raw.dispatch as string } : {}) };
}
export type ReportSearch = { tab?: "relationships"; tenant?: string; report?: string; invalid?: boolean };
export function reportSearch(raw: Record<string, unknown>): ReportSearch {
  if (raw.tab !== undefined) {
    if (raw.tab !== "relationships" || raw.report !== undefined || !id.safeParse(raw.tenant).success) return { invalid: true };
    return { tab: "relationships", tenant: raw.tenant as string };
  }
  if (raw.report === undefined && raw.tenant === undefined) return {};
  return id.safeParse(raw.report).success && id.safeParse(raw.tenant).success ? { report: raw.report as string, tenant: raw.tenant as string } : { invalid: true };
}
